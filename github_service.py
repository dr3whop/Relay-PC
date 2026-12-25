"""Optional PC host for the online-only GitHub reader.

Only a configured, authenticated begin starts a process. The helper receives
no Relay token, path, chat data or database access through the protocol.
Use a non-caching PC response and never log the private begin result.
"""
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time


_OFF = "Use the optional GitHub reader from Personal on this signed-in online PC."
_SETUP = "Configure the public GitHub App ID and client ID before connecting."
_STALE = "The local GitHub connection ended. Check its status before signing in again."
_BUSY = "Wait for the current GitHub request to finish or disconnect."
_INVALID = "Choose a supported operation and one GitHub repository."
_VERIFY = "https://github.com/login/device"
_TIMEOUT = 40


def _require(ok, message=_STALE):
    if not ok:
        raise ValueError(message)


def _public_issue(issue):
    fields = {"number", "title", "state", "updated"}
    if type(issue) is not dict:
        return False
    if set(issue) == fields:
        return True
    triage = issue.get("triage")
    return (set(issue) == fields | {"triage"} and issue["state"] == "open"
            and type(triage) is dict and set(triage) == {"priority", "subsystems", "files"}
            and triage["priority"] in ("quick-win", "multi-file", "needs-review")
            and all(type(triage[key]) is list and len(triage[key]) <= 100
                    and all(isinstance(value, str) and re.fullmatch(pattern, value)
                            for value in triage[key])
                    for key, pattern in (("subsystems", r"[a-z ]{1,32}"),
                                         ("files", r"(?:web/)?[a-zA-Z0-9_-]+\.(?:py|js|html|css|cmd)"))))


def _read(stream):
    raw = stream.readline(65537)
    if not raw:
        raise EOFError
    _require(len(raw) <= 65536 and raw.endswith(b"\n"))
    packet = json.loads(raw)
    _require(type(packet) is dict)
    return packet


def _write(stream, packet):
    raw = json.dumps(packet, separators=(",",":"), allow_nan=False).encode()+b"\n"
    _require(len(raw) <= 65536 and stream.write(raw) == len(raw))
    stream.flush()


def _serve():
    """Helper side. Only fixed outbound actions in github_reader may contact GitHub."""
    _require(os.environ.get("RELAY_ENABLE_GITHUB") == "1" and os.getenv("RELAY_OFFLINE","0") == "0", _OFF)
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    _require(not stdin.isatty() and not stdout.isatty(), _OFF)
    import github_reader as reader
    config = _read(stdin)
    notice = {}

    def authorize():
        _write(stdout, {"check":True})
        grant = _read(stdin)
        # Only one identity is ever permitted in a child. No real PC session
        # identifier needs to cross this pipe.
        return reader.DesktopGrant("pc","owner",grant["version"],grant["expires"],True,False)

    def display(uri, code):
        notice.update(verificationUri=uri, userCode=code)

    client = reader.GitHubReader(authorize, enabled=True, app_id=config["app"],
                                 client_id=config["client"], display_code=display)
    try:
        while True:
            command = _read(stdin)
            try:
                result = client.dispatch(command)
                if command.get("op") == "begin" and result["state"] == "pending":
                    result.update(notice)
                _write(stdout, {"result":result})
                del result
            except reader.ReaderError as error:
                reason = "scope" if str(error)==reader._DENIED else "unavailable"
                _write(stdout, {"error":reason})
            finally:
                notice.clear()
    finally:
        client.close()


def _command():
    return [sys.executable, "-I", "-S", "-B", "-u", str(Path(__file__).resolve()), "--reader"]


class _Child:
    def __init__(self, version, request, config):
        self.version, self.request, self.config = version, dict(request), config
        self.identifier = self.timer = None
        self.connected = self.busy = False
        self.deadline = math.inf
        env = {k:os.environ[k] for k in ("SystemRoot","WINDIR","SystemDrive") if k in os.environ}
        env.update(RELAY_ENABLE_GITHUB=os.getenv("RELAY_ENABLE_GITHUB","0"),
                   RELAY_OFFLINE=os.getenv("RELAY_OFFLINE","0"))
        self.process = subprocess.Popen(_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, close_fds=True, env=env, cwd=Path(__file__).resolve().parent,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))

    def stop(self):
        if self.timer:
            self.timer.cancel()
        p = self.process
        try:
            if self.busy and p.poll() is None:
                p.kill()
            p.stdin.close()
            p.wait(timeout=0.4)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait(timeout=1)
        finally:
            p.stdout.close()


class GitHubService:
    """One bounded, private helper per initiating PC sign-in, with no background sync."""
    def __init__(self, core):
        self.core = core
        self._lock = threading.RLock()
        self._children = {}
        self._cancelled = {}
        self._closed = False

    def _grant(self, actor, version):
        # Never enter core.lock under the service lock. Logout may call revoke
        # while holding the Relay lock, even during a provider request.
        import project_spaces
        core = self.core
        with core.lock:
            _require(not core.offline and not core.desk.offline and not core.stopping.is_set()
                     and os.getenv("RELAY_OFFLINE","0") == "0" and os.getenv("RELAY_ENABLE_GITHUB") == "1", _OFF)
            project_spaces.require_current(core, {"id":actor}, "owner", version)
            row = core.one("""SELECT expires FROM sessions WHERE id=? AND scope='desktop'
                              AND expires>?""", actor, time.time())
            _require(row and math.isfinite(row["expires"]), _OFF)
            return dict(version=version, expires=row["expires"])

    @staticmethod
    def _config():
        app, client = os.getenv("RELAY_GITHUB_APP_ID",""), os.getenv("RELAY_GITHUB_CLIENT_ID","")
        _require(re.fullmatch("[1-9][0-9]{0,15}",app) and int(app) < 2**53
                 and re.fullmatch("[A-Za-z0-9.]{12,40}",client), _SETUP)
        return {"app":int(app), "client":client}

    def _drop(self, actor):
        child = self._children.pop(actor, None)
        if child:
            child.stop()

    def revoke(self, actor):
        with self._lock:
            self._drop(actor)
            self._cancelled = {k:v for k,v in self._cancelled.items() if k[0] != actor}

    def close(self):
        with self._lock:
            self._closed = True
            for actor in list(self._children):
                self._drop(actor)
            self._cancelled.clear()

    def _arm(self, actor, child, deadline):
        if child.timer:
            child.timer.cancel()
        def expire():
            with self._lock:
                if self._children.get(actor) is child and child.timer is timer:
                    self._drop(actor)
        timer = child.timer = threading.Timer(max(0,deadline-time.time()),expire)
        timer.daemon = True
        try:
            timer.start()
        except RuntimeError:
            self._drop(actor)
            raise ValueError(_STALE) from None

    def _exchange(self, actor, child, command):
        process = child.process
        _write(process.stdin, command)
        for _ in range(32):
            reply = _read(process.stdout)
            if reply != {"check":True}:
                return reply
            grant = self._grant(actor, child.version)
            with self._lock:
                _require(self._children.get(actor) is child and child.config == self._config())
            _write(process.stdin, grant)
        raise ValueError(_STALE)

    @staticmethod
    def _public(child, result, op):
        fields = {"id","state","repository","repositoryId","account","expires","readOnly","lastRead","retryAfter"}
        if op=="begin" and child.identifier is None:
            fields.update(("verificationUri","userCode"))
            _require(result["state"]=="pending" and result["verificationUri"]==_VERIFY
                     and re.fullmatch("[A-Z0-9]{4}-[A-Z0-9]{4}",result["userCode"]))
        if op in ("issues","triage"):
            fields.update(("issues","truncated"))
            _require(type(result["issues"]) is list and len(result["issues"])<=12
                     and all(_public_issue(r) and (op!="triage" or "triage" in r)
                             for r in result["issues"]))
        _require(set(result)==fields and result["state"] in ("pending","connected")
                 and result["readOnly"] is True and re.fullmatch("[0-9a-f]{24}",result["id"])
                 and child.identifier in (None,result["id"])
                 and result["repository"]==child.request["repository"]
                 and result["repositoryId"]==child.request["repositoryId"]
                 and time.time()<result["expires"]<=time.time()+28800)
        return dict(result,appId=child.config["app"])

    @staticmethod
    def _validate(data):
        _require(type(data) is dict, _INVALID)
        op = data.get("op")
        if op == "status":
            _require(set(data) == {"op"}, _INVALID)
        elif op in ("begin","cancel"):
            _require(isinstance(data.get("requestId"), str)
                     and re.fullmatch("[0-9a-f]{32}", data["requestId"]), _INVALID)
            if op == "begin":
                _require(set(data) == {"op","requestId","repository","repositoryId"}
                         and isinstance(data["repository"], str)
                         and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}",data["repository"])
                         and data["repository"].split("/")[1] not in (".","..")
                         and not data["repository"].lower().endswith(".git")
                         and type(data["repositoryId"]) is int and 0 < data["repositoryId"] < 2**53, _INVALID)
            else:
                _require(set(data) == {"op","requestId"}, _INVALID)
        else:
            _require(op in ("poll","issues","triage","clear","disconnect") and set(data) == {"op","id"}
                     and isinstance(data["id"], str) and re.fullmatch("[0-9a-f]{24}", data["id"]), _INVALID)
        return op

    def dispatch(self, session, data):
        op = self._validate(data)
        _require(type(session) is dict and isinstance(session.get("id"), str)
                 and session.get("_space","owner") == "owner", _OFF)
        actor, version = session["id"], session.get("_version",0)
        try:
            grant = self._grant(actor, version)
        except Exception:
            self.revoke(actor)
            raise ValueError(_OFF) from None
        try:
            config = self._config()
        except ValueError:
            self.revoke(actor)
            raise
        disconnected = dict(state="disconnected", appId=config["app"])
        with self._lock:
            _require(not self._closed, _OFF)
            child = self._children.get(actor)
            if child and (child.version != version or child.config != config or child.deadline <= time.time()
                          or child.process.poll() is not None):
                self._drop(actor)
                child = None
            if op == "cancel":
                # A browser can cancel a pending login before its begin response
                # arrives, including a begin that has not reached the worker yet.
                if child:
                    _require(not child.connected and data["requestId"] == child.request["requestId"])
                    self._drop(actor)
                now = time.time()
                self._cancelled = {k:v for k,v in self._cancelled.items() if v>now}
                _require(len(self._cancelled)<128, _BUSY)
                self._cancelled[actor,data["requestId"]] = now+120
                return disconnected
            if op == "disconnect":
                if child:
                    _require(data["id"] == child.identifier)
                    self._drop(actor)
                return disconnected
            if not child and op == "status":
                return disconnected
            if not child:
                _require(op == "begin" and self._cancelled.get((actor,data["requestId"]),0) <= time.time())
                _require(len(self._children)<6, _BUSY)
                try:
                    child = _Child(version,data,config)
                    self._children[actor] = child
                    _write(child.process.stdin, config)
                except Exception:
                    self._drop(actor)
                    raise ValueError("Could not start the isolated GitHub reader.") from None
            _require(not child.busy, _BUSY)
            if op == "begin":
                _require(data == child.request, "Disconnect the current GitHub reader first.")
            elif op != "status":
                _require(data["id"] == child.identifier)
                _require(op not in ("issues","triage") or child.connected, "Finish GitHub sign-in first.")
                _require(op != "triage" or child.request["repository"].casefold() == "dr3whop/relay-pc", _INVALID)
            child.busy = True
            self._arm(actor,child,min(child.deadline,grant["expires"],time.time()+_TIMEOUT))
        try:
            reply = self._exchange(actor,child,data)
            grant = self._grant(actor,version)
            with self._lock:
                _require(self._children.get(actor) is child and self._config()==child.config)
                if set(reply) == {"error"}:
                    message = ("Check the GitHub App and its read-only access to just this repository."
                               if reply["error"]=="scope" else _STALE)
                else:
                    result = self._public(child,reply["result"],op)
                    child.identifier = result["id"]
                    child.connected = result["state"] == "connected"
                    child.deadline = min(grant["expires"],result["expires"])
                    child.busy = False
                    self._arm(actor,child,child.deadline)
                    return result
        except Exception:
            message = _STALE
        with self._lock:
            if self._children.get(actor) is child:
                self._drop(actor)
        raise ValueError(message)


def chat_triage(core, session):
    """Return only sanitized issue data to the originating Personal chat."""
    import project_spaces
    from github_reader import public_relay_triage

    def guard():
        with core.lock:
            _require(not core.offline and not core.desk.offline and not core.stopping.is_set()
                     and os.getenv("RELAY_OFFLINE","0") == "0"
                     and core.desktop_session(session["id"]), _OFF)
            project_spaces.require_current(core, session, "owner", session.get("_version",0))

    guard()
    if core.github:
        try:
            status = core.github.dispatch(session, {"op":"status"})
            if status.get("state") == "connected" and status["repository"].casefold() == "dr3whop/relay-pc":
                result = core.github.dispatch(session, {"op":"triage","id":status["id"]})
                guard()
                return {key:result[key] for key in ("issues","truncated")}
        except ValueError:
            guard()
    try:
        result = public_relay_triage()
    except (OSError, ValueError):
        raise ValueError("GitHub did not return a verified list of open Relay-PC issues.") from None
    guard()
    return result


if __name__ == "__main__" and sys.argv[1:] == ["--reader"]:
    sys.path.append(str(Path(__file__).resolve().parent))
    try:
        _serve()
    except EOFError:
        pass
    except Exception:
        sys.exit(1)
