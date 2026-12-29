"""Wake local services and accept write-only, explicitly granted phone deliveries."""
from io import BytesIO
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import socket
from subprocess import SubprocessError
import time
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

from model import Stopped

from access import active_paired_session
from desk import check, verify_zip
from gpu_queue import Busy, Cancelled
import operations
import project_spaces
import projects
import space_files
from vision_images import IMAGE_TYPES

_GRANTS = "quick_share_destinations"
_NODES = "mesh_lan_nodes"
_NETWORKS = ("10.", "192.168.")
_EXTENSIONS = frozenset(IMAGE_TYPES) | {".stl", ".3mf"}


def _settings(core, key):
    value = json.loads(core.pref(key) or "{}")
    check(isinstance(value, dict), "Connection settings are unavailable.")
    return value


def _pc(core, session):
    project_spaces.require_current(core, session, projects.OWNER, session.get("_version", 0))


def _project(core, destination):
    check(isinstance(destination, str), "Choose a Quick Share destination.")
    if destination == "clipboard":
        return "Windows clipboard (links)"
    row = core.one("SELECT name FROM project_spaces WHERE id=? AND id!='owner'", destination)
    check(row, "Choose an available named project.")
    return row["name"]


def _grants(core, actor):
    return _settings(core, _GRANTS).get(actor, [])


def _destinations(core, actor):
    return [{"id": key, "label": _project(core, key)} for key in _grants(core, actor)
            if key == "clipboard" or core.one("SELECT 1 FROM project_spaces WHERE id=?", key)]


def quick_settings(core, session, scope, data):
    with core.lock:
        actor = session["id"]
        op = data.get("op")
        if scope != "desktop":
            check(op == "list" and data.keys() == {"op"} and active_paired_session(core, actor),
                  "Manage Quick Share destinations on your PC.")
            return {"destinations": _destinations(core, actor)}
        _pc(core, session)
        if op == "list" and data.keys() == {"op"}:
            devices = core.many("SELECT id,created FROM sessions WHERE scope!='desktop' AND expires>? ORDER BY created DESC",
                                time.time())
            return {"devices": [dict(row, destinations=_destinations(core, row["id"])) for row in devices],
                    "destinations": [{"id": "clipboard", "label": _project(core, "clipboard")}]
                    + core.many("SELECT id,name AS label FROM project_spaces WHERE id!='owner' ORDER BY normalized")}
        check(op in {"grant", "revoke"} and data.keys() == {"op", "device", "destination"},
              "Choose a paired browser and destination.")
        actor, destination = data["device"], data["destination"]
        check(isinstance(actor, str) and active_paired_session(core, actor), "This paired browser has expired.")
        _project(core, destination)
        grants = _settings(core, _GRANTS)
        grants = {key: value for key, value in grants.items() if active_paired_session(core, key)}
        allowed = set(grants.get(actor, []))
        if op == "grant":
            allowed.add(destination)
        else:
            allowed.discard(destination)
        grants[actor] = sorted(allowed)
        core.persist(_GRANTS, json.dumps(grants))
        return {"destinations": _destinations(core, actor)}


def _link(content):
    try:
        value = content.decode("utf-8").strip() if len(content) <= 4096 else ""
        url = urlsplit(value)
        valid = (value.isprintable() and not any(char.isspace() for char in value)
                 and "\\" not in value and url.scheme in {"http", "https"}
                 and url.hostname and not url.username and not url.password)
    except (ValueError, UnicodeError):
        valid = False
    check(valid, "Enter an HTTP or HTTPS link without embedded credentials.")
    return value


def quick_share(core, session, scope, destination, filename, content):
    check(scope != "desktop" and not core.offline, "Quick Share is available on a paired browser.")
    actor = session["id"]

    def grant():
        check(not core.stopping.is_set() and active_paired_session(core, actor)
              and destination in _grants(core, actor), "This Quick Share destination is unavailable.")
        _project(core, destination)

    with core.lock:
        grant()
        if not filename:
            link = _link(content)
            if destination == "clipboard":
                operations.write_clipboard(None, link)
                return {"delivered": True}
            filename, content = "Shared link.txt", (link + "\n").encode()
        else:
            ext = Path(filename).suffix.lower()
            check(destination != "clipboard" and ext in _EXTENSIONS,
                  "Share links to the clipboard. Choose a project for an image, STL, or 3MF.")
            if ext == ".3mf":
                try:
                    verify_zip(content)
                    with ZipFile(BytesIO(content)) as package:
                        check(any(name.lower().startswith("3d/") and name.lower().endswith(".model")
                                  for name in package.namelist()), "Choose a valid 3MF model.")
                except (BadZipFile, ValueError, OSError, RuntimeError) as exc:
                    raise ValueError("Choose a valid 3MF model.") from exc
        saved = space_files._receive(core, destination, grant, filename, content)
        return {"delivered": True, "name": saved}


def _lan_node(address, mac):
    try:
        ip = IPv4Address(address)
    except (ValueError, TypeError):
        raise ValueError("Enter a broadcast address for a private IPv4 LAN.") from None
    check(str(ip).startswith(_NETWORKS) or int(ip) >> 20 == 0xAC1, "Enter a private IPv4 LAN address.")
    check(isinstance(mac, str) and re.fullmatch(r"(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}", mac),
          "Enter the registered PC's six-byte Ethernet MAC address.")
    cleaned = bytes.fromhex(mac.replace(":", "").replace("-", ""))
    check(not cleaned[0] & 1 and any(cleaned), "Enter a unicast Ethernet MAC address.")
    return str(ip), cleaned.hex()


def _wake_packet(address, mac):
    payload = b"\xff" * 6 + bytes.fromhex(mac) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link:
        link.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        link.sendto(payload, (address, 9))


def service_wake(core, session, scope, data):
    check(not core.offline, "Service wake is unavailable in offline mode.")
    op = data.get("op")
    if op in {"nodes", "register", "remove", "wol"}:
        with core.lock:
            check(scope == "desktop", "Manage and wake LAN nodes from your PC.")
            _pc(core, session)
            settings = _settings(core, _NODES)
            if op == "nodes" and data.keys() == {"op"}:
                return {"nodes": sorted(settings)}
            label = data.get("node")
            check(isinstance(label, str) and label.isprintable() and 0 < len(label) <= 48,
                  "Choose a LAN node name.")
            if op == "register" and data.keys() == {"op", "node", "broadcast", "mac"}:
                check(label in settings or len(settings) < 12, "Remove a LAN node before adding another.")
                settings[label] = _lan_node(data["broadcast"], data["mac"])
            elif op == "remove" and data.keys() == {"op", "node"}:
                settings.pop(label, None)
            elif op == "wol" and data.keys() == {"op", "node"}:
                check(label in settings, "Register this LAN node on the PC first.")
                try:
                    _wake_packet(*settings[label])
                except OSError:
                    raise ValueError("Windows could not send the wake packet on this LAN.") from None
                return {"sent": True}
            else:
                raise ValueError("Choose a LAN node action.")
            core.persist(_NODES, json.dumps(settings))
            return {"nodes": sorted(settings)}

    service = data.get("service")
    check(data.keys() == {"service"} and service in ("lm_studio", "comfyui"), "Choose an installed local service.")

    def stopped():
        with core.lock:
            actor = session["id"]
            return core.stopping.is_set() or not (core.desktop_session(actor) if scope == "desktop"
                                                  else active_paired_session(core, actor))

    def guard():
        check(not stopped(), "The session ended before the service was ready.")

    def stage(_):
        guard()

    try:
        with core.gpu.reserve("wake:" + session["id"], "maintenance", cancelled=stopped, blocking=False):
            guard()
            if service == "comfyui":
                from comfy_runtime import ready
                ready(guard, stage)
            else:
                from qwen_runtime import ensure_resident, start_server
                check(core.studio.manage_ora, "Configure the installed PC LM Studio service first.")
                start_server(core.studio, stopped, stage)
                ensure_resident(core.studio, stopped, stage)
            guard()
    except Busy:
        return {"state": "busy", "service": service}
    except (Cancelled, Stopped, SubprocessError):
        raise ValueError("Could not wake the local service. Check Settings → Connections.") from None
    return {"state": "ready", "service": service}
