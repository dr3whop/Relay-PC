"""Local capabilities, read-only snapshots and device provider manifests."""
from contextlib import contextmanager, suppress
from http.client import HTTPException
from importlib.util import find_spec
import json
import os
import re
import secrets
import time
import unicodedata

from desk import check, safe_name
import snapshots


MAX_CONNECTIONS = 20
MAX_CACHED_BYTES = 2 * 1024 * 1024
_ID = re.compile(r"[0-9a-f]{24}")
_FIELDS = ("id,project,kind,format,target,capability,imported,last_access,revision,"
           "entry_count AS count,truncated")
_MISSING = "This connection is unavailable. Refresh Connections."
_CHANGED = "This connection changed. Refresh Connections and try again."

_OPTIONAL_TOOLS = {
    "markitdown": "MarkItDown",
    "pyperclip": "pyperclip",
    "faster_whisper": "Faster-Whisper",
    "chromadb": "ChromaDB",
    "playwright": "Playwright",
    "psutil": "psutil",
}
_PROBE_TIMEOUT = .25
_PROBE_ERRORS = (ValueError, OSError, HTTPException, RecursionError)


def _package_status(module, label):
    try:
        installed = find_spec(module) is not None
    except (ImportError, OSError, ValueError):
        installed = None
    status = {True: "installed", False: "installable", None: "unknown"}[installed]
    return dict(label=label, installed=installed, active=None,
                ready=False if installed is False else None, status=status)


def _service_status(label, detect_install, probe, *, enabled=True):
    installed = False
    with suppress(*_PROBE_ERRORS):
        installed = bool(detect_install())
    active, ready = False, False
    if enabled:
        with suppress(*_PROBE_ERRORS):
            active, ready = probe()
    status = ("disabled" if not enabled else "active" if active else
              "installed" if installed else "unavailable")
    return dict(label=label, installed=installed or active, active=active,
                ready=ready, status=status)


def get_capability_status_report(core):
    """On-demand PC inventory. Packages are discovered without importing them.

    Service probes use read-only loopback requests with short socket timeouts.
    Readiness describes the service, and does not verify a generation job.
    Call outside the worker lock. Nothing is stored, launched or provisioned.
    """
    import ace_music
    import comfy_runtime
    import model_choices

    def comfy_probe():
        comfy_runtime._probe(_PROBE_TIMEOUT)
        return True, True

    def ace_probe():
        if not ace_music._identity(_PROBE_TIMEOUT):
            return False, False
        with suppress(*_PROBE_ERRORS):
            config = ace_music._call("service/config", timeout=_PROBE_TIMEOUT)
            if config.get("model") == "flash" and not (config.get("audiocpp") or config.get("upstream-port")):
                info = ace_music._call("info", timeout=_PROBE_TIMEOUT)
                return True, info.get("readiness") == "ready" and not (info.get("busy") or info.get("queued"))
        return True, False

    media_enabled = not (core.offline or os.getenv("RELAY_OFFLINE") == "1")
    return {
        "tools": {module: _package_status(module, label) for module, label in _OPTIONAL_TOOLS.items()},
        "services": {
            "lm_studio": _service_status("LM Studio", model_choices.studio_installed,
                                         lambda: model_choices.studio_readiness(core.studio, _PROBE_TIMEOUT)),
            "comfyui": _service_status("ComfyUI", lambda: comfy_runtime.interpreter(comfy_runtime.root()),
                                       comfy_probe, enabled=media_enabled),
            "ace_music": _service_status("ACE Music", ace_music._executable, ace_probe,
                                         enabled=media_enabled),
        },
    }


def migrate(db):
    """One atomic table creation, independent of the project schema version."""
    # Keep records in the same row as their grant so one DELETE removes both.
    # AUTOINCREMENT prevents a disconnected revision from being reused.
    db.execute("""CREATE TABLE IF NOT EXISTS snapshot_connections (
        revision INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT UNIQUE NOT NULL, project TEXT NOT NULL, target TEXT NOT NULL,
        normalized TEXT NOT NULL, kind TEXT NOT NULL, format TEXT NOT NULL,
        capability TEXT NOT NULL, imported REAL NOT NULL, last_access REAL NOT NULL,
        entry_count INTEGER NOT NULL, truncated INTEGER NOT NULL, entries TEXT NOT NULL,
        UNIQUE(project, normalized))""")


def _authorize(core, session):
    actor = session.get("id") if isinstance(session, dict) else None
    check(isinstance(actor, str) and _ID.fullmatch(actor) and core.desktop_session(actor),
          "Use Connections from a signed-in PC.")


@contextmanager
def _transaction(core, session):
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        _authorize(core, session)
        yield


def _metadata(row):
    return dict(row, truncated=bool(row["truncated"]))


def _lookup(core, connection_id, revision):
    check(isinstance(connection_id, str) and _ID.fullmatch(connection_id), _MISSING)
    row = core.one(f"""SELECT {_FIELDS} FROM snapshot_connections
                       WHERE id=? AND project='owner' AND capability='read'""", connection_id)
    check(row, _MISSING)
    check(revision is None or (type(revision) is int and revision == row["revision"]), _CHANGED)
    return _metadata(row)


def import_snapshot(core, session, filename, raw):
    """Accept one authenticated upload and return only its connection metadata."""
    with core.lock:
        _authorize(core, session)
        target = safe_name(filename, {".eml", ".mbox", ".ics"})
        check(target.isprintable(), "Remove invisible characters from the filename.")
        normalized = unicodedata.normalize("NFC", target).casefold()
        before = core.one("""SELECT revision FROM snapshot_connections
                             WHERE project='owner' AND normalized=?""", normalized)

    # Bound and parse the upload outside the worker lock. Recheck both the
    # session and the original grant before committing anything.
    snapshot = snapshots.parse_snapshot(target, raw)
    entries = json.dumps(snapshot["entries"], ensure_ascii=False, separators=(",", ":"))
    with _transaction(core, session):
        current = core.one(f"""SELECT {_FIELDS},entries FROM snapshot_connections
                               WHERE project='owner' AND normalized=?""", normalized)
        check(not before or before["revision"] == current.get("revision"), _CHANGED)
        if current:
            check(current["capability"] == "read", _MISSING)
            check(current.pop("entries") == entries and current["truncated"] == snapshot["truncated"],
                  "This filename is already connected. Disconnect it or rename the new export.")
            return _metadata(current)

        used = core.one("""SELECT count(*) AS n,
                           coalesce(sum(length(CAST(entries AS BLOB))),0) AS size
                           FROM snapshot_connections WHERE project='owner'""")
        check(used["n"] < MAX_CONNECTIONS and used["size"] + len(entries.encode()) <= MAX_CACHED_BYTES,
              "The local snapshot limit is full. Disconnect an older import first.")
        connection_id = secrets.token_hex(12)
        now = time.time()
        core.sql("""INSERT INTO snapshot_connections
                    (id,project,target,normalized,kind,format,capability,imported,last_access,
                     entry_count,truncated,entries)
                    VALUES(?,'owner',?,?,?,?,'read',?,?,?,?,?)""",
                 connection_id, target, normalized, snapshot["kind"], snapshot["format"],
                 now, now, len(snapshot["entries"]), snapshot["truncated"], entries)
        return _lookup(core, connection_id, None)


def list_snapshots(core, session):
    """List metadata only, newest import first. Listing is not a content read."""
    with core.lock:
        _authorize(core, session)
        return [_metadata(row) for row in core.many(
            f"""SELECT {_FIELDS} FROM snapshot_connections
                WHERE project='owner' AND capability='read' ORDER BY revision DESC""")]


def preview(core, session, connection_id, revision=None):
    """Return a fresh copy of the already bounded, untrusted entries."""
    with _transaction(core, session):
        row = _lookup(core, connection_id, revision)
        saved = core.one("""SELECT entries FROM snapshot_connections
                            WHERE id=? AND project='owner' AND capability='read'""", connection_id)
        row["entries"] = json.loads(saved["entries"])
        row["last_access"] = time.time()
        core.sql("UPDATE snapshot_connections SET last_access=? WHERE revision=?",
                 row["last_access"], row["revision"])
        return row


def disconnect(core, session, connection_id, revision=None):
    """Revoke this import for every signed-in PC browser and delete its cache."""
    with _transaction(core, session):
        row = _lookup(core, connection_id, revision)
        deleted = core.sql("""DELETE FROM snapshot_connections
                              WHERE project='owner' AND id=? AND revision=?""",
                           connection_id, row["revision"])
        check(deleted.rowcount == 1, _CHANGED)
        return {"id": connection_id, "disconnected": True}

# Device providers are independent of the older file and snapshot connections.
# Only the public descriptor crosses the API boundary.
def field(key, label, kind, placeholder, help_hint, required=True):
    return dict(key=key, label=label, type=kind, placeholder=placeholder,
                required=required, help_hint=help_hint)


def _bambu_discovery():
    import network_scanner
    neighbors = network_scanner.read_arp_neighbors()[:16]
    return [{"label": str(host.host), "values": {"ip": str(host.host)}}
            for host in network_scanner.scan_hosts(neighbors, ports=(8883, 990))
            if 8883 in host.open_ports]


def _ha_discovery():
    from api_workbench import probe_local_endpoint
    urls = ("http://homeassistant.local:8123", "http://127.0.0.1:8123")
    return [{"label": url, "values": {"home_assistant_url": url}}
            for url in urls if probe_local_endpoint(url+"/api/", timeout_s=1)["status"] in (200, 401)]


def _bambu(config):
    from bambu_printer_bridge import BambuPrinterBridge
    check(re.fullmatch(r"[0-9]{8}", config.get("access_code", "")), "Enter the eight-digit LAN access code.")
    snapshot = BambuPrinterBridge(**config, timeout=5).get_status()
    state = str(snapshot.get("print_state") or "").upper()
    details = {"Printer": state if state in {"IDLE", "RUNNING", "PAUSE", "FINISH", "FAILED", "PREPARE"} else "Responded"}
    for name, key in (("Nozzle °C", "nozzle_temp_c"), ("Bed °C", "bed_temp_c"), ("Progress %", "progress_percent")):
        value = snapshot.get(key)
        if type(value) in (int, float):
            details[name] = value
    return details


def _home_assistant(config):
    from google_home_bridge import GoogleHomeBridge
    rows = GoogleHomeBridge(**config, timeout=5).list_entities()
    return {"Readable entities": len(rows)}


def _http(config):
    from api_workbench import probe_local_endpoint
    _connection_url(config["url"])
    result = probe_local_endpoint(config["url"])
    check(result["ok"], "The service did not return a successful response. Check its URL and network.")
    return {"HTTP status": result["status"]}


def _connection_url(url):
    from google_home_bridge import _check_url
    return _check_url(url)


def _octoprint(config):
    from google_home_bridge import _local_addresses, _local_opener
    from urllib.request import Request
    parts = _connection_url(config["url"])
    url = config["url"].rstrip("/")+"/api/version"
    with _local_opener(_local_addresses(parts)).open(
            Request(url, headers={"X-Api-Key":config["api_key"]}), timeout=5) as response:
        data = json.loads(response.read(8193))
        check(isinstance(data,dict) and isinstance(data.get("api"),str), "Unexpected OctoPrint response.")
    return {"API": "OctoPrint version endpoint verified"}


def _moonraker(config):
    return _http({"url":config["url"].rstrip("/")+"/server/info"})


def _manual():
    return []


def provider(id, name, category, summary, fields, test_connection, capabilities, *, discovery_probe=_manual, bridge=None):
    return dict(id=id, name=name, category=category, summary=summary, fields=fields,
                test_connection=test_connection, capabilities=capabilities,
                discovery_probe=discovery_probe, bridge=bridge)


DEVICE_PROVIDERS = {item["id"]:item for item in (
    provider("bambu", "Bambu Lab P1S / X1 / A1", "3d_printers", "Read LAN printer telemetry.",
             [field("ip","Printer IP","text","192.168.1.40","On the printer, open Settings → WLAN and note its IP address."),
              field("access_code","LAN access code","password","","On the P1S, open Settings → WLAN → LAN Only Mode and copy the eight-digit code. On other models, find LAN Only Mode in Settings."),
              field("serial","Serial number","text","","On the printer, open Settings → Device Info and copy the serial number."),
              field("cert_sha256","Certificate fingerprint","text","","Optional SHA-256 pin for the printer’s LAN certificate.",False)],
             _bambu, ["Read printer telemetry"], discovery_probe=_bambu_discovery, bridge="bambu_printer_bridge"),
    provider("home-assistant","Google Home via Home Assistant","smart_home","Verify access to Home Assistant entities.",
             [field("home_assistant_url","Home Assistant URL","url","http://homeassistant.local:8123","Open Home Assistant on your LAN and copy its base address."),
              field("home_assistant_token","Long-lived access token","password","","Open Profile → Security → Long-Lived Access Tokens and create a token for Relay.")],
             _home_assistant, ["Count readable entities"], discovery_probe=_ha_discovery, bridge="google_home_bridge"),
    provider("octoprint","OctoPrint","3d_printers","Verify the OctoPrint API.",
             [field("url","OctoPrint URL","url","http://octopi.local","Copy the base URL from your OctoPrint dashboard."),
              field("api_key","Application key","password","","Open Settings → Application Keys and grant Relay a key.")],
             _octoprint, ["Verify API version"]),
    provider("moonraker","Klipper / Moonraker","3d_printers","Check the Moonraker server info endpoint.",
             [field("url","Moonraker URL","url","http://printer.local:7125","Use the local Moonraker address from your Klipper installation.")],
             _moonraker, ["Check server health"]),
    provider("local-http","Custom webhook / local HTTP service","developer","Verify a read-only local health endpoint.",
             [field("url","Health URL","url","http://127.0.0.1:8080/health","Choose a GET endpoint that does not trigger an action.")],
             _http, ["Check HTTP health"]),
    provider("comfyui","ComfyUI","ai_media","Check the local ComfyUI server.",
             [field("url","Health URL","url","http://127.0.0.1:8188/system_stats","Use the local ComfyUI port and its /system_stats endpoint.")],
             _http, ["Check HTTP health"]),
)}
_DEVICE_API = re.compile(r"connections/([a-z0-9-]+)/(discover|test|save|disconnect)")


def _device_pref(id):
    return "device_provider." + id


def device_bridge_config(core, bridge):
    """None means use the existing configuration. Empty means disconnected."""
    import base64
    from access import protect_device_settings
    item = next((p for p in DEVICE_PROVIDERS.values() if p["bridge"] == bridge), None)
    if not item or not (raw := core.pref(_device_pref(item["id"]))):
        return None
    encrypted = json.loads(raw).get("config")
    return json.loads(protect_device_settings(base64.b64decode(encrypted), decrypt=True)) if encrypted else {}


def device_cards(core, *, pc=False):
    with core.lock:
        cards = []
        for item in DEVICE_PROVIDERS.values():
            record = json.loads(core.pref(_device_pref(item["id"])) or "{}")
            info = {key:item[key] for key in ("id","name","category","summary","capabilities")}
            info.update(status=record.get("status","needs_setup"), checked=record.get("checked"))
            if pc:
                info.update(fields=item["fields"], details=record.get("details",{}))
            cards.append(info)
        return cards


def _device_config(item, raw):
    check(type(raw) is dict and raw.keys() <= {f["key"] for f in item["fields"]}, "Check the setup fields.")
    output = {}
    for spec in item["fields"]:
        key = spec["key"]
        value = raw.get(key, "")
        check(type(value) is str and len(value)<=4096 and not any(ord(c)<32 for c in value),
              "Use a single line of text for each setup field.")
        value = value.strip()
        check(value or not spec["required"], "Complete the required setup fields.")
        if value:
            if spec["type"] == "url":
                _connection_url(value)
            output[key] = value
    return output


def devices(core, session, scope, name, data):
    import base64
    import project_spaces
    from access import protect_device_settings
    from google_home_bridge import GoogleHomeError
    from bambu_printer_bridge import BambuPrinterError
    from subprocess import SubprocessError

    pc = scope == "desktop"
    if name == "connections/providers":
        check(not data, "Connection status takes no settings.")
        return {"providers":device_cards(core, pc=pc and session.get("_space","owner")=="owner"),
                "manage":pc and session.get("_space","owner")=="owner" and not core.offline}
    route = _DEVICE_API.fullmatch(name)
    check(route is not None and route[1] in DEVICE_PROVIDERS,"Unknown device connection.")
    check(pc and not core.offline,"Manage credentials on PC.")
    item, op = DEVICE_PROVIDERS[route[1]], route[2]
    key = _device_pref(item["id"])

    def authorize():
        project_spaces.require_current(core, session, "owner", session.get("_version",0))
        check(not core.stopping.is_set(),"Relay is restarting.")

    with core.lock:
        authorize()
        before = core.pref(key)
        record = json.loads(before or "{}")
        if op == "disconnect":
            check(not data,"Disconnect takes no settings.")
            core.persist(key, "{}")
            if item["bridge"] == "bambu_printer_bridge":
                core.print_watchdog.reset()
            return {"saved":True}
    if op == "discover":
        check(not data,"Discovery takes no settings.")
        try:
            candidates = item["discovery_probe"]()
        except (OSError, ValueError, SubprocessError):
            candidates = []
        with core.lock:
            authorize()
        return {"candidates":candidates}
    saved_test = op=="test" and data=={"saved":True}
    if saved_test:
        check(record.get("config"),"Save a connection before testing its stored settings.")
        config = json.loads(protect_device_settings(base64.b64decode(record["config"]),decrypt=True))
    else:
        try:
            config = _device_config(item,data)
        except GoogleHomeError:
            raise ValueError("Use a valid local URL without embedded credentials.") from None
    try:
        details = item["test_connection"](config)
    except (ValueError, OSError, HTTPException, GoogleHomeError, BambuPrinterError):
        details = None
    with core.lock:
        authorize()
        check(core.pref(key)==before,"This connection changed. Refresh and try again.")
        if details is None:
            if saved_test:
                core.persist(key, json.dumps(record | {"status":"offline","checked":time.time(),"details":{}}))
            return {"ok":False,"message":"Could not verify the device. Check its network, settings, and credentials."}
        result = {"status":"connected","checked":time.time(),"details":details}
        if op=="save":
            sealed = protect_device_settings(json.dumps(config).encode())
            core.persist(key,json.dumps(result | {"config":base64.b64encode(sealed).decode("ascii")}))
            if item["bridge"]=="bambu_printer_bridge":
                core.print_watchdog.reset()
        if saved_test:
            core.persist(key,json.dumps(record | result))
    return {"ok":True,"details":details}
