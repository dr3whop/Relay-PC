"""Optional online-only GitHub App device flow. Never import from the offline kit.

Host in a separately enabled PC service. The host supplies an authority check
and a private display for the short user code. No listener, app registration,
background work, filesystem cache or model integration is installed here.
"""
from dataclasses import dataclass
import ctypes as c
from http.client import HTTPException, HTTPSConnection
import json
import math
import os
import re
import secrets
import ssl
from threading import RLock
import time
from urllib.parse import urlencode


VERIFY = "https://github.com/login/device"
_DEVICE = "/login/device/code"
_POLL = "/login/oauth/access_token"
_INSTALL = "/user/installations?per_page=2"
_REPO = r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}/[a-zA-Z0-9_.-]{1,100}"
_QUERY = "?state=all&sort=updated&direction=desc&per_page=8&page="
_OPEN_ISSUES = "/repos/dr3whop/Relay-PC/issues" + _QUERY.replace("state=all", "state=open")
_ENDPOINT = re.compile(r"/user/installations/[1-9][0-9]{0,15}/repositories\?per_page=2"
                       r"|/repos/"+_REPO+r"/issues"+re.escape(_QUERY)+r"[123]")
_SCOPE = "Enable the separate GitHub reader for Personal on the signed-in online PC."
_DENIED = "Check the GitHub App, account and read-only access to just this repository."
_OFF = "This connection ended or expired. Start a new GitHub sign-in."
_INVALID = "Choose a supported GitHub reader operation and one repository."
_FAILED = "GitHub did not return a verified result. Local sign-in and cached activity were cleared."
_WAIT = "Wait for the current request to finish."
_OTHER = "Disconnect the current repository before starting another sign-in."
_SIGN_IN = "Finish GitHub sign-in first."
_PROTECT = "Windows user credential protection is required."
_SAFE = (_SCOPE, _DENIED, _OFF, _INVALID, _FAILED, _WAIT, _OTHER, _SIGN_IN, _PROTECT)

_RELAY_REPO = "dr3whop/relay-pc"
# Primary implementation files from Relay's subsystem router. The words are
# used when the issue does not name a recognized implementation or test file.
_SUBSYSTEMS = {
    "desktop": ("desktop.py desktop_plan.py desktop_navigation.py desktop_apps.py desktop_browser.py desktop_model.py desktop_sequences.py desktop_stop.py desktop_smoke.py", r"desktop automation|desktop plan|desktop click|app launch"),
    "desktop talk": ("desktop_talk.py desktop_learning.py", r"desktop talk|learned actions?"),
    "live desktop": ("live_desktop.py live_overlay.py", r"live desktop|physical takeover|live overlay"),
    "form filling": ("form_control.py", r"form fill(?:ing)?|field readback"),
    "live game": ("live_game.py live_game_control.py", r"live game(?:play)?|game capture"),
    "image and video": ("comfy_jobs.py comfy_receipts.py comfy_runtime.py comfy_assets.py comfy_auto.py ltx_auto.py", r"comfyui|ltx video|workflow graph"),
    "movies": ("movie_jobs.py movie_plan.py movie_edit.py movie_sound.py movie_voice.py", r"movie jobs?|movie edit(?:ing)?|movie narration"),
    "music": ("music_jobs.py ace_music.py", r"ace music|music jobs?"),
    "speech": ("local_speech.py neural_voice.py", r"local speech|dictation|faster.whisper|neural voices?"),
    "routing": ("orchestrator.py conversations.py operations.py checked_planning.py model_handoff.py model_choices.py", r"request routing|checked planning|model handoffs?"),
    "model": ("model.py model_results.py", r"model recovery|model generation"),
    "code execution": ("bootstrap.py code_worker.py approved_code.py repository_coding.py", r"code workers?|approved code|optional python tools"),
    "gpu queue": ("gpu_queue.py", r"gpu queue|gpu schedul(?:e|ing)"),
    "documents": ("document_operations.py", r"document jobs?|office publishing|docx exports?"),
    "research papers": ("paper_dialog.py talk_session.py paper_export.py", r"research papers?|paper exports?"),
    "spreadsheets": ("spreadsheet_export.py", r"spreadsheets?|xlsx exports?"),
    "presentations": ("presentation_design.py presentation_export.py presentation_media.py", r"slide layouts?|pptx|presentations?"),
    "pdf": ("pdf_copy.py", r"pdf render(?:ing)?|pdf cop(?:y|ies)"),
    "library": ("library_ocr.py ocr_worker.py", r"library ocr|ocr workers?"),
    "analysis": ("analysis_exports.py", r"analysis exports?"),
    "github": ("git_connection.py github_reader.py github_service.py connections.py web/github-issues.js web/connections.js", r"github|pull requests?|branch preview"),
    "web shell": ("web/index.html web/app.js web/style.css", r"web shell|accessibility|chat layout"),
    "startup": ("relay.py Start.cmd", r"startup|offline launch(?:er)?"),
}
_SHARED_HUBS = {"orchestrator.py", "conversations.py", "operations.py", "checked_planning.py",
                "model.py", "relay.py", "web/app.js"}
_FILE_REFERENCE = re.compile(r"(?<![\w.-])(?:test_)?[\w-]+\.(?:py|js|html|css|cmd)(?![\w.-])")
_TRIAGE_ORDER = {"quick-win": 0, "multi-file": 1, "needs-review": 2}


def triage_issue(title, body=None):
    """Estimate Relay file impact from bounded issue text using the local router."""
    body = body[:16384] if isinstance(body, str) else ""
    issue_text = f"{title[:256]}\n{body}".casefold()
    references = {match.removeprefix("test_") for match in _FILE_REFERENCE.findall(issue_text)}
    explicit, inferred = {}, {}
    for subsystem, (file_list, keywords) in _SUBSYSTEMS.items():
        files = file_list.split()
        matches = [path for path in files if path.rsplit("/", 1)[-1].casefold() in references]
        if matches:
            explicit[subsystem] = matches
        if re.search(r"\b(?:" + keywords + r")\b", issue_text):
            inferred[subsystem] = files
    impact = explicit or inferred
    files = sorted({path for paths in impact.values() for path in paths})
    if len(files) > 1:
        priority = "multi-file"
    elif len(files) == 1 and files[0] not in _SHARED_HUBS:
        priority = "quick-win"
    else:
        priority = "needs-review"
    return dict(priority=priority, subsystems=sorted(impact), files=files)


class ReaderError(ValueError):
    """Only locally authored errors cross the service boundary."""


def _check(ok, message=_DENIED):
    if not ok:
        raise ReaderError(message)


def _positive(n):
    return type(n) is int and 0 < n < 2**53


@dataclass(frozen=True, repr=False)
class DesktopGrant:
    """Trusted service callback output. Never deserialize this from a browser request."""
    actor: str
    project: str
    version: int
    expires: float
    pc: bool
    offline: bool


class _Blob(c.Structure):
    _fields_ = [("length", c.c_uint32), ("data", c.c_void_p)]


class _Vault:
    """Process-only opaque handles to DPAPI ciphertext under the current Windows user."""
    def __init__(self):
        self._entries = {}

    @staticmethod
    def _transform(value, protect):
        _check(os.name == "nt", _PROTECT)
        crypt, kernel = c.WinDLL("crypt32"), c.WinDLL("kernel32")
        fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
        fn.argtypes = [c.POINTER(_Blob), c.c_void_p, c.c_void_p, c.c_void_p,
                       c.c_void_p, c.c_uint32, c.POINTER(_Blob)]
        fn.restype = c.c_int
        kernel.LocalFree.argtypes = [c.c_void_p]
        kernel.LocalFree.restype = c.c_void_p
        buf = c.create_string_buffer(value, len(value))
        src, out = _Blob(len(value), c.addressof(buf)), _Blob()
        try:
            # UI_FORBIDDEN only. Never request machine-wide protection.
            _check(fn(c.byref(src), None, None, None, None, 1, c.byref(out))
                   and out.data and 0 < out.length <= 65536, _PROTECT)
            return c.string_at(out.data, out.length)
        finally:
            c.memset(buf, 0, len(buf))
            if out.data:
                c.memset(out.data, 0, out.length)
                kernel.LocalFree(out.data)

    def put(self, secret):
        handle = secrets.token_hex(16)
        self._entries[handle] = self._transform(secret.encode("ascii"), True)
        return handle

    def get(self, handle):
        return self._transform(self._entries[handle], False).decode("ascii")

    def drop(self, handle):
        self._entries.pop(handle, None)


def _https(path, form, token, timeout):
    """One verified HTTPS hop. No redirects, cookies, environment proxies, Link URLs or response logging."""
    if path in (_DEVICE, _POLL):
        _check(form and not token)
        host, method, payload = "github.com", "POST", urlencode(form).encode("ascii")
        headers = {"Accept":"application/json", "Content-Type":"application/x-www-form-urlencoded"}
    else:
        relay_issues = path in tuple(_OPEN_ISSUES + str(page) for page in (1, 2, 3))
        _check(form is None and (relay_issues or
                                 (token and (path in ("/user", _INSTALL) or _ENDPOINT.fullmatch(path)))))
        host, method, payload = "api.github.com", "GET", None
        headers = {"Accept":"application/vnd.github+json", "X-GitHub-Api-Version":"2026-03-10"}
        if token:
            headers["Authorization"] = "Bearer "+token
    headers["User-Agent"] = "Relay-PC-Issue-Reader"
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_default_certs()
    conn = HTTPSConnection(host, timeout=timeout, context=tls)
    conn.set_debuglevel(0)
    try:
        conn.request(method, path, payload, headers)
        response = conn.getresponse()
        _check(response.status == 200, _DENIED if response.status in (401,403,404) else _FAILED)
        _check(response.getheader("Content-Type", "").split(";")[0].strip().lower() == "application/json",
               _FAILED)
        limit = 16384 if form else 1024*1024
        body = response.read(limit+1)
        _check(len(body) <= limit, _FAILED)
        return json.loads(body.decode("utf-8"))
    finally:
        conn.close()


def _issue_rows(repository, read, *, open_only=False):
    items, seen = [], set()
    path = "/repos/"+repository
    query = _OPEN_ISSUES if open_only else path+"/issues"+_QUERY
    truncated = False
    for page in (1,2,3):
        rows = read(query+str(page))
        _check(type(rows) is list and len(rows) <= 8)
        for row in rows:
            _check(row["repository_url"].lower() == "https://api.github.com"+path.lower())
            if "pull_request" in row or (open_only and row["state"] != "open"):
                continue
            n, title = row["number"], row["title"]
            _check(_positive(n) and row["state"] in ("open","closed") and isinstance(title,str)
                   and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["updated_at"]))
            if n in seen:
                continue
            seen.add(n)
            # No author data, bodies, links, HTML, labels or raw provider errors.
            title = "".join(ch if ch.isprintable() else " " for ch in title[:256])
            title = re.sub(r"(?:gh[psuor]_|github_pat_)[\w-]+", "[redacted]", title)
            issue = dict(number=n, title=title, state=row["state"], updated=row["updated_at"])
            if issue["state"] == "open" and repository.casefold() == _RELAY_REPO:
                issue["triage"] = triage_issue(title, row.get("body"))
            items.append(issue)
        truncated = len(rows) == 8
        if not truncated or (not open_only and len(items) >= 12):
            break
    if repository.casefold() == _RELAY_REPO:
        items.sort(key=lambda issue: _TRIAGE_ORDER.get(issue.get("triage", {}).get("priority"), 3))
    return dict(issues=items[:12], truncated=truncated or len(items)>12)

def public_relay_triage():
    """Use the same bounded triage for Relay-PC's public issues without credentials."""
    _check(os.getenv("RELAY_OFFLINE", "0") == "0", _SCOPE)
    try:
        return _issue_rows("dr3whop/Relay-PC", lambda path: _https(path, None, None, 8), open_only=True)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        raise ReaderError(_FAILED) from None


@dataclass(repr=False)
class _Session:
    id: str
    actor: str
    version: int
    repository: str
    repository_id: int
    request: str
    expires: float
    deadline: float
    secret: str = ""
    interval: int = 5
    next_poll: float = 0
    identity: tuple = ()
    last_read: float | None = None


class GitHubReader:
    """One installation and one desktop identity. All network operations are explicit."""
    def __init__(self, authorize, *, enabled=False, client_id="", app_id=0, display_code=None,
                 transport=None, vault=None):
        self._authorize, self._display = authorize, display_code
        self._enabled = enabled is True
        self._client, self._app = client_id, app_id
        self._transport = transport or _https
        self._vault = vault or _Vault()
        self._lock = RLock()
        self._session = None
        self._busy = False

    def _clear(self):
        old, self._session = self._session, None
        if old:
            self._vault.drop(old.secret)
            old.secret, old.identity, old.last_read = "", (), None

    def close(self):
        """Local teardown, also valid during sign-out, profile changes and offline startup."""
        with self._lock:
            self._clear()

    def _guard(self, s=None):
        _check(self._enabled and os.getenv("RELAY_OFFLINE","0") == "0", _SCOPE)
        a = self._authorize()
        _check(type(a) is DesktopGrant and a.pc is True and a.offline is False
               and a.project == "owner" and type(a.version) is int and a.version >= 0
               and isinstance(a.actor,str) and a.actor and type(a.expires) in (int,float)
               and math.isfinite(a.expires) and a.expires > time.time(), _SCOPE)
        if s:
            _check(self._session is s and (a.actor,a.version) == (s.actor,s.version)
                   and time.time() < s.expires and time.monotonic() < s.deadline, _OFF)
        return a

    def _call(self, s, path, form=None):
        with self._lock:
            grant = self._guard(s)
            remaining = min(8, s.deadline-time.monotonic(), grant.expires-time.time(),
                            self._until-time.monotonic())
            _check(remaining > 0, _OFF)
            if path == _POLL:
                form["device_code"] = self._vault.get(s.secret)
            token = None if form else self._vault.get(s.secret)
        # Never keep the service lock across a network wait. Disconnect drops
        # the handle immediately and invalidates every in-flight result.
        response = self._transport(path, form, token, remaining)
        with self._lock:
            self._guard(s)
            _check(time.monotonic() < self._until, _FAILED)
        return response

    def _protect(self, s, value, ttl):
        grant = self._guard(s)
        self._vault.drop(s.secret)
        s.secret = self._vault.put(value)
        ttl = min(ttl, grant.expires-time.time())
        s.expires, s.deadline = time.time()+ttl, time.monotonic()+ttl

    @staticmethod
    def _status(s):
        if not s:
            return {"state":"disconnected"}
        return dict(id=s.id, state="connected" if s.identity else "pending",
                    repository=s.repository, repositoryId=s.repository_id,
                    account=s.identity[1] if s.identity else None, expires=s.expires,
                    readOnly=True, lastRead=s.last_read,
                    retryAfter=0 if s.identity else max(0, math.ceil(s.next_poll-time.monotonic())))

    def _begin(self, s):
        temporary = self._vault.put("probe")
        self._vault.drop(temporary)
        r = self._call(s, _DEVICE, {"client_id":self._client})
        _check(r.get("verification_uri") == VERIFY
               and re.fullmatch("[A-Z0-9]{4}-[A-Z0-9]{4}", r["user_code"])
               and re.fullmatch("[a-zA-Z0-9_-]{40}", r["device_code"])
               and _positive(r["expires_in"]) and r["expires_in"] <= 900
               and _positive(r["interval"]) and r["interval"] <= 900)
        with self._lock:
            self._protect(s, r["device_code"], r["expires_in"])
            s.interval = max(5, r["interval"])
            s.next_poll = time.monotonic() + s.interval
            # Only the host's private PC dialog receives this short-lived code.
            self._display(VERIFY, r["user_code"])

    def _verify(self, s):
        user = self._call(s, "/user")
        _check(_positive(user["id"]) and re.fullmatch("[a-zA-Z0-9-]{1,39}", user["login"]))
        _check(not s.identity or s.identity[:2] == (user["id"],user["login"]))
        installs = self._call(s, _INSTALL)
        _check(type(installs["total_count"]) is int and installs["total_count"] == 1
               and len(installs["installations"]) == 1)
        app = installs["installations"][0]
        _check(_positive(app["id"]) and _positive(app["app_id"]) and app["app_id"] == self._app
               and app["suspended_at"] is None
               and app["permissions"] == {"issues":"read","metadata":"read"}
               and app["repository_selection"] == "selected"
               and app["account"]["login"].lower() == s.repository.split("/")[0].lower())
        identity = (user["id"], user["login"], app["id"])
        _check(not s.identity or s.identity == identity)
        repos = self._call(s, f"/user/installations/{app['id']}/repositories?per_page=2")
        _check(type(repos["total_count"]) is int and repos["total_count"] == 1
               and len(repos["repositories"]) == 1)
        repo = repos["repositories"][0]
        _check(_positive(repo["id"]) and repo["id"] == s.repository_id
               and repo["full_name"].lower() == s.repository.lower()
               and repo["has_issues"] is True)
        return identity

    def _poll(self, s):
        if s.identity or time.monotonic() < s.next_poll:
            return
        result = self._call(s, _POLL, dict(client_id=self._client,
            grant_type="urn:ietf:params:oauth:grant-type:device_code", repository_id=s.repository_id))
        error = result.get("error")
        if error in ("authorization_pending", "slow_down"):
            if error == "slow_down":
                interval = result.get("interval",s.interval+5)
                _check(_positive(interval) and interval <= 900)
                s.interval = max(s.interval+5, interval)
            s.next_poll = time.monotonic() + s.interval
            return
        _check(not error and result["token_type"].lower() == "bearer" and result["scope"] == ""
               and _positive(result["expires_in"]) and result["expires_in"] <= 28800
               and re.fullmatch("ghu_[a-zA-Z0-9_-]{20,512}", result["access_token"]))
        with self._lock:
            self._protect(s, result["access_token"], result["expires_in"])
        del result  # Do not retain or exchange refresh tokens.
        identity = self._verify(s)
        with self._lock:
            self._guard(s)
            s.identity = identity

    def _issues(self, s, *, open_only=False):
        self._verify(s)
        _check(not open_only or s.repository.casefold() == _RELAY_REPO, _INVALID)
        result = _issue_rows(s.repository, lambda path: self._call(s, path), open_only=open_only)
        # Never release results if the installation or repository changed during the read.
        self._verify(s)
        return result

    def dispatch(self, data):
        """Only this typed interface should be reachable from the authenticated PC host."""
        message = _FAILED
        try:
            return self._dispatch(data)
        except ReaderError as error:
            if str(error) in _SAFE:
                message = str(error)
        except Exception:
            pass
        # Raise outside the handler. Do not retain provider exceptions, tracebacks
        # or callback frames that could contain a credential or a response body.
        raise ReaderError(message)

    def _dispatch(self, data):
        _check(type(data) is dict, _INVALID)
        op = data.get("op")
        with self._lock:
            s = self._session
            if not self._enabled and data == {"op":"status"}:
                return {"state":"disabled"}
            try:
                a = self._guard(s)
            except Exception:
                self._clear()
                raise
            if data == {"op":"status"}:
                return self._status(s)
            if op == "begin":
                _check(set(data) == {"op","repository","repositoryId","requestId"}
                       and isinstance(data["repository"],str) and re.fullmatch(_REPO,data["repository"])
                       and data["repository"].split("/")[1] not in (".","..")
                       and not data["repository"].lower().endswith(".git")
                       and _positive(data["repositoryId"]) and isinstance(data["requestId"],str)
                       and re.fullmatch("[a-f0-9]{32}",data["requestId"]), _INVALID)
                if s:
                    _check((s.repository,s.repository_id,s.request) ==
                           (data["repository"],data["repositoryId"],data["requestId"]),
                           _OTHER)
                    return self._status(s)
                _check(callable(self._display) and _positive(self._app)
                       and re.fullmatch("[a-zA-Z0-9.]{12,40}",self._client), _SCOPE)
                _check(not self._busy, _WAIT)
                self._session = s = _Session(secrets.token_hex(12), a.actor, a.version,
                    data["repository"], data["repositoryId"], data["requestId"], time.time()+60,
                    time.monotonic()+60)
            else:
                _check(set(data) == {"op","id"} and op in ("poll","issues","triage","clear","disconnect"), _INVALID)
                _check(s and data["id"] == s.id, _OFF)
                if op == "disconnect":
                    self._clear()
                    return self._status(None)
                _check(not self._busy, _WAIT)
                if op == "clear":
                    s.last_read = None
                    return self._status(s)
                _check(op not in ("issues","triage") or s.identity, _SIGN_IN)
            self._busy = True
            self._until = time.monotonic()+35
        try:
            output = {}
            if op == "begin":
                self._begin(s)
            elif op == "poll":
                self._poll(s)
            else:
                output = self._issues(s, open_only=op=="triage")
            with self._lock:
                self._guard(s)
                if op in ("issues","triage"):
                    s.last_read = time.time()
                return self._status(s) | output
        except Exception:
            with self._lock:
                if s is self._session:
                    self._clear()
            raise
        finally:
            with self._lock:
                self._busy = False
