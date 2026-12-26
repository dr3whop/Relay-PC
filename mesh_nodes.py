"""Scoped satellite access through the existing private Tailscale Serve proxy."""

from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
import re
from secrets import compare_digest, token_hex, token_urlsafe
import subprocess
from time import monotonic

from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from desk import check
import project_spaces
import projects
from security import private_proxy_identity


SCOPES = frozenset({"inference", "library", "video", "music"})
_TAILNET = (ip_network("100.64.0.0/10"), ip_network("fd7a:115c:a1e0::/48"))
_HOST = re.compile(r"https://[a-z0-9][a-z0-9.-]{1,250}\.ts\.net")
_JOB = re.compile(r"/v1/mesh/jobs/([0-9a-f]{24})(/artifact)?")
_EXPIRES = 8 * 60 * 60


@dataclass
class Grant:
    id: str
    peer: str
    login: str
    addresses: tuple
    origin: str
    scopes: frozenset
    session: dict
    digest: str
    expires: float
    jobs: dict = field(default_factory=dict)


def _address(value):
    ip = ip_address(value)
    check(any(ip in subnet for subnet in _TAILNET), "Choose a Tailscale peer address.")
    return str(ip)


def _command(*args):
    executable = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
    if not executable.is_file():
        raise ValueError("Install and connect Tailscale on this PC.")
    try:
        result = subprocess.run([str(executable), *args], capture_output=True, check=True, timeout=5,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        check(len(result.stdout) < 2_000_000, "Tailscale returned an oversized status.")
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise ValueError("Could not verify Tailscale status on the PC.") from None


def discover(port):
    status = _command("status", "--json")
    serve = _command("serve", "status", "--json") or {}
    host = status.get("Self", {}).get("DNSName", "").rstrip(".").lower()
    origin = "https://" + host
    name = host + ":443"
    handlers = serve.get("Web", {}).get(name, {}).get("Handlers", {})
    target = f"http://127.0.0.1:{port}"
    proxy = handlers.get("/", {}).get("Proxy", "").rstrip("/")
    check(status.get("BackendState") == "Running" and _HOST.fullmatch(origin) and proxy == target
          and not serve.get("AllowFunnel", {}).get(name), "Use private Tailscale Serve on the Relay HTTPS address with Funnel disabled.")
    peers = {}
    users = status.get("User") or {}
    for peer in (status.get("Peer") or {}).values():
        identity = peer.get("ID")
        label = peer.get("HostName")
        user = users.get(str(peer.get("UserID")), {})
        login = user.get("LoginName")
        if not (isinstance(identity, str) and 0 < len(identity) <= 100 and isinstance(label, str)
                and label.strip() and isinstance(login, str) and login and not peer.get("Tags")
                and peer.get("InNetworkMap", True)):
            continue
        try:
            addresses = tuple(_address(ip) for ip in peer.get("TailscaleIPs", ()))
        except (TypeError, ValueError):
            continue
        if addresses:
            peers[identity] = (label[:80], login, addresses)
        if len(peers) >= 50:
            break
    return origin, peers


class MeshNodes:
    def __init__(self):
        self.grants = {}

    def active(self):
        return [grant for grant in self.grants.values() if grant.expires > monotonic()]

    def settings(self, core, session, request, port):
        check(core.desktop_session(session["id"]) and not core.offline, "Use Personal on this PC.")
        version = session.get("_version", 0)
        project_spaces.require_current(core, session, projects.OWNER, version)
        op = request.get("op")
        if op == "list" and request.keys() == {"op"}:
            origin, peers = discover(port)
            with core.lock:
                project_spaces.require_current(core, session, projects.OWNER, version)
                return dict(origin=origin, peers=[{"id": key, "label": value[0]} for key,value in peers.items()],
                            nodes=[{"id": grant.id, "label": grant.peer, "scopes": sorted(grant.scopes)}
                                   for grant in self.active()])
        if op == "grant" and request.keys() == {"op", "peer", "scopes"}:
            scopes = request["scopes"]
            check(isinstance(request["peer"], str) and type(scopes) is list and 0 < len(scopes) <= len(SCOPES)
                  and all(isinstance(scope, str) and scope in SCOPES for scope in scopes),
                  "Choose a peer and at least one scope.")
            origin, peers = discover(port)
            peer = peers.get(request["peer"])
            check(peer is not None, "Select an untagged peer in this tailnet.")
            label, login, addresses = peer
            key = token_urlsafe(32)
            grant = Grant(token_hex(12), label, login, addresses, origin, frozenset(scopes), dict(session),
                          sha256(key.encode()).hexdigest(), monotonic() + _EXPIRES)
            with core.lock:
                project_spaces.require_current(core, session, projects.OWNER, version)
                self.grants = {item.id: item for item in self.active()}
                check(len(self.grants) < 12, "Revoke an existing node before granting another key.")
                self.grants[grant.id] = grant
            return dict(id=grant.id, endpoint=origin + "/v1", key=key, expiresHours=8, scopes=sorted(grant.scopes))
        if op == "revoke" and request.keys() == {"op", "id"} and isinstance(request["id"], str):
            with core.lock:
                project_spaces.require_current(core, session, projects.OWNER, version)
                revoked = self.grants.pop(request["id"], None)
                if revoked:
                    for jid in revoked.jobs:
                        row = core.one("SELECT state FROM jobs WHERE id=?", jid)
                        if row.get("state") in {"queued", "running"}:
                            core.cancel_task(jid)
            return {"revoked": bool(revoked)}
        raise ValueError("Choose a node action.")

    def authenticate(self, core, request, scope, port):
        from local_api_gateway import GatewayError

        headers = request.headers
        identity = private_proxy_identity(request, port, _HOST)
        if core.offline or core.stopping.is_set() or identity is None:
            raise GatewayError(403, "Use the private Tailscale Serve HTTPS endpoint.", "tailnet_only")
        origin, login = identity
        try:
            address = _address(headers.get("x-forwarded-for", ""))
        except ValueError:
            raise GatewayError(403, "The request is missing its Tailscale peer address.", "tailnet_only") from None
        scheme, _, key = headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
            raise GatewayError(401, "Use the satellite's scoped access key.", "invalid_api_key")
        digest = sha256(key.encode()).hexdigest()
        with core.lock:
            grant = next((item for item in self.active() if compare_digest(item.digest, digest)), None)
            if grant is None or grant.origin != origin or grant.login != login or address not in grant.addresses:
                raise GatewayError(401, "The access key does not match this satellite.", "invalid_api_key")
            if scope not in grant.scopes:
                raise GatewayError(403, "This satellite lacks the requested scope.", "scope_denied")
            try:
                project_spaces.require_current(core, grant.session, projects.OWNER, grant.session.get("_version", 0))
            except ValueError:
                raise GatewayError(403, "Restore the granting PC's Personal session.", "workspace_changed") from None
            return grant


async def respond(core, request, bounded, port):
    from local_api_gateway import GatewayError, _error

    async def body():
        if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
            raise GatewayError(415, "Send a JSON request.")
        try:
            value = json.loads(await bounded(request, 12000))
        except (ValueError, RecursionError):
            raise GatewayError(400, "Send a valid JSON object.") from None
        if not isinstance(value, dict):
            raise GatewayError(400, "Send a JSON object.")
        return value

    def authorized(scope):
        return core.mesh.authenticate(core, request, scope, port)

    def library(grant, query):
        from library_index import search

        results = search(core, grant.session, projects.OWNER, grant.session.get("_version", 0), query, limit=4)
        authorized("library")
        return results

    try:
        if private_proxy_identity(request, port, _HOST) is None:
            raise GatewayError(403, "Use the private Tailscale Serve HTTPS endpoint.", "tailnet_only")
        path = request.url.path
        if path == "/v1/mesh/library/search" and request.method == "POST":
            grant = authorized("library")
            data = await body()
            check(data.keys() == {"query"} and isinstance(data["query"], str), "Provide a Library query.")
            return JSONResponse(await run_in_threadpool(library, grant, data["query"]))
        if path == "/v1/mesh/mcp" and request.method in {"GET", "POST"}:
            grant = authorized("library")
            if request.method == "GET":
                return Response(status_code=405, headers={"allow": "POST"})
            data = await body()
            from mcp_bridge import satellite_rpc
            reply = await run_in_threadpool(satellite_rpc, data, lambda query: library(grant, query))
            return JSONResponse(reply) if reply is not None else Response(status_code=202)
        if path == "/v1/mesh/jobs" and request.method == "POST":
            data = await body()
            kind = data.get("kind")
            check(kind in ("video", "music") and data.keys() <= {"kind", "prompt", "seconds"}
                  and isinstance(data.get("prompt"), str) and 0 < len(data["prompt"].strip()) <= 3000,
                  "Provide a video or music request and a short prompt.")
            grant = authorized(kind)
            seconds = data.get("seconds", 5 if kind == "video" else 30)
            check(type(seconds) is int and (seconds in (1, 5, 10) if kind == "video" else 5 <= seconds <= 60),
                  "Choose video at 1, 5 or 10 seconds, or music from 5 to 60 seconds.")
            with core.lock:
                check(authorized(kind) is grant, "This grant changed.")
                active = sum(core.one("SELECT state FROM jobs WHERE id=?", jid).get("state") in {"queued", "running", "applying"}
                             for jid in grant.jobs)
                check(not active and len(grant.jobs) < 12, "Wait for the current render or renew the node grant.")
                payload = {"mode": "comfy", "option": "auto-video", "videoSeconds": seconds} if kind == "video" else {
                    "mode": "music", "musicSeconds": seconds}
                job = core.submit(payload | {"prompt": data["prompt"]}, grant.session, setting=True)
                grant.jobs[job["id"]] = kind
            return JSONResponse({"id": job["id"], "state": "queued"}, status_code=202)
        if match := _JOB.fullmatch(path):
            if request.method != "GET":
                return Response(status_code=405, headers={"allow": "GET"})
            identifier = match[1]
            # Ownership comes only from a currently authorized grant, never a caller-supplied scope.
            grant = None
            for scope in ("video", "music"):
                try:
                    candidate = authorized(scope)
                except GatewayError as error:
                    if error.code != "scope_denied":
                        raise
                    continue
                if candidate.jobs.get(identifier) == scope:
                    grant = candidate
                    break
            if not grant:
                raise GatewayError(404, "That render is unavailable on this satellite.", "job_not_found")
            kind = grant.jobs[identifier]
            row = core.job(identifier)
            if not match[2]:
                return JSONResponse({"id": identifier, "state": row["state"],
                                     "artifact": bool(row["state"] == "done" and row["output"])})
            if row["state"] != "done" or not row["output"]:
                raise GatewayError(409, "Wait for a completed render.", "not_ready")
            name = row["output"]
            if kind == "music":
                from music_jobs import download
                raw = await run_in_threadpool(download, core, name)
                content_type = "audio/wav"
            else:
                from media_files import download_personal_video
                raw = await run_in_threadpool(download_personal_video, core, name)
                content_type = "video/mp4"
            authorized(kind)
            return Response(raw, media_type=content_type,
                            headers={"Content-Disposition": f'attachment; filename="relay-{identifier}.{"wav" if kind=="music" else "mp4"}"'})
        raise GatewayError(404, "Choose a supported satellite endpoint.")
    except GatewayError as error:
        return _error(error)
    except (ValueError, OSError):
        return _error(GatewayError(400, "Check the satellite request and the corresponding PC capability."))


def chat_status(core, job, arguments):
    with core.lock:
        nodes = core.mesh.active()
        counts = ", ".join(f"{scope} {sum(scope in node.scopes for node in nodes)}" for scope in sorted(SCOPES))
    return f"Mesh Satellites has {len(nodes)} active node key(s). Scoped keys: {counts}. Manage access in Connections.", None
