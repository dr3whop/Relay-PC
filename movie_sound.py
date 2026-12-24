"""Explicit online soundtrack for a Personal film. No agent turns or model-chosen tools."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler

from desk import check, SIZES
import movie_edit
import movie_plan
import operations
import workspace_files as files


_VOICE = "voice_vc_e73ffe29789c_46cff0d9a19d47199fcf55ee538cdd97"
_TOOLS = ("sound.extend_audio", "sound.generate_audio", "sound.get_audio_result")
_CONNECT = "Check the signed-in Codex app server and Sound plugin on this PC."
_UNKNOWN = "Could not confirm the Sound request. Check Sound history. Relay will not submit another take."
_FILE = "Sound returned an incomplete or changed recording. Check the original in Sound."
_STOP = "Stopped. A submitted recording may still finish in Sound."
_ID = re.compile(r"\baudiogen_[a-zA-Z0-9_-]{12,96}\b")


def _executable():
    name = os.getenv("RELAY_CODEX_EXE")
    if not name and os.name == "nt":
        # Explorer launches do not inherit the packaged app's PATH. Resolve its current version.
        shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        try:
            package = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command",
                                      "Get-AppxPackage -Name OpenAI.Codex | Select-Object -ExpandProperty InstallLocation"],
                                     stdin=subprocess.DEVNULL, capture_output=True, timeout=12,
                                     creationflags=subprocess.CREATE_NO_WINDOW, check=True).stdout.decode().strip()
            folder = Path(package)
            if (folder.is_absolute() and folder.name.startswith("OpenAI.Codex_")
                    and folder.name.endswith("__2p2nqsd0c76g0") and folder.parent.name == "WindowsApps"):
                name = str(folder / "app/resources/codex.exe")
        except (OSError, UnicodeError, subprocess.SubprocessError):
            pass
    name = name or shutil.which("codex.exe" if os.name == "nt" else "codex")
    check(name and Path(name).is_absolute() and Path(name).is_file()
          and Path(name).name.lower() in ("codex.exe", "codex")
          and Path(name).resolve().parent != Path.cwd().resolve(), _CONNECT)
    return name


def _reader(stream, messages):
    try:
        while line := stream.readline(8*1024*1024):
            if not line.endswith(b"\n"):
                break
            item = json.loads(line)
            if "id" in item:
                messages.put(item)
    except (ValueError, OSError, RecursionError, TypeError):
        pass
    finally:
        messages.put(None)


@contextmanager
def _connection(folder, stopped):
    """Use the installed CLI's typed app-server protocol in a fresh, empty working directory."""
    process = None
    try:
        process = subprocess.Popen([_executable(), "app-server", "--listen", "stdio://"],
                                   cwd=str(folder), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        inbox = Queue()
        threading.Thread(target=_reader, args=(process.stdout, inbox), daemon=True).start()
        counter = 0

        def rpc(method, params, *, notify=False, timeout=45):
            nonlocal counter
            counter += 1
            check(not stopped(), _STOP)
            message = dict(jsonrpc="2.0", method=method, params=params)
            if not notify:
                message["id"] = counter
            process.stdin.write((json.dumps(message)+"\n").encode())
            process.stdin.flush()
            if notify:
                return
            end = time.monotonic()+timeout
            while time.monotonic() < end:
                check(not stopped(), _STOP)
                try:
                    event = inbox.get(timeout=.25)
                except Empty:
                    continue
                check(isinstance(event, dict) and event.get("id") == counter and "method" not in event
                      and isinstance(event.get("result"), dict), _CONNECT)
                return event["result"]
            raise ValueError(_UNKNOWN)

        rpc("initialize", dict(clientInfo=dict(name="relay_sound", title="Relay Sound", version="1.0"),
                               capabilities=dict(experimentalApi=True)))
        rpc("initialized", {}, notify=True)
        thread = rpc("thread/start", dict(ephemeral=True, cwd=str(folder), approvalPolicy="never",
                                          sandbox="read-only"))["thread"]["id"]
        servers = rpc("mcpServerStatus/list", dict(serverName="codex_apps", threadId=thread,
                                                   detail="toolsAndAuthOnly"))["data"]
        tools = next((row["tools"] for row in servers if row["name"] == "codex_apps"), {})
        check(all(tools.get(k, {}).get("_meta", {}).get("connector_id") == "connector_openai_audiogen"
                  for k in _TOOLS), _CONNECT)

        def invoke(tool, args):
            check(tool in _TOOLS, _CONNECT)
            return rpc("mcpServer/tool/call", dict(server="codex_apps", threadId=thread, tool=tool,
                                                   arguments=args), timeout=240)
        yield invoke
    except (OSError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        raise ValueError(_CONNECT) from None
    finally:
        if process is not None:
            try:
                process.stdin.close()
                process.wait(timeout=4)
            except (OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait()
            process.stdout.close()


def preflight(stopped):
    with tempfile.TemporaryDirectory(prefix="relay-sound-") as folder:
        with _connection(folder, stopped):
            pass


def _brief(direction):
    voice = dict(seconds=30, voice_id=_VOICE,
                 caption=dict(language="English", description=(
                     "Solo dry, intimate close-miked film trailer narration. Measured, natural and quietly intense. "
                     "Give each line room to breathe. Pause before the final revelation, then let it land. "
                     "Clean studio silence between phrases. No other voices, effects or music.")),
                 transcript=[dict(start=start, end=end, text=line) for line, (start, end) in
                             zip(direction["narration"], [(1.0, 7.8), (9.2, 16.0), (18.0, 24.7)])])
    score = dict(seconds=30, caption=dict(description=(
        "An original cinematic instrumental trailer score. " + direction["music"] +
        ". Spacious opening, evolving pulse, build through the chase, a powerful title accent at 25 seconds "
        "and a natural release by 30 seconds. Leave space for a narrator. Music only, no voices.")))
    return [("voice", _TOOLS[0], voice), ("music", _TOOLS[1], score)]


class _Direct(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise ValueError(_FILE)


def _download(block, guard):
    url = block.get("_meta", {}).get("openai/downloadUrl", "")
    link = urlsplit(url)
    check(link.scheme == "https" and re.fullmatch(r"[a-z0-9-]+\.oaiusercontent\.com", link.netloc)
          and type(block.get("size")) is int and 0 < block["size"] <= SIZES, _FILE)
    guard()
    try:
        with build_opener(_Direct()).open(url, timeout=30) as response:
            data = response.read(block["size"]+1)
    except (OSError, ValueError):
        raise ValueError(_FILE) from None
    guard()
    check(len(data) == block["size"], _FILE)
    return data


def _take(invoke, tool, args, row, save, guard):
    """Save intent and receipt separately. On interruption, resume by ID only."""
    digest = sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()
    if row:
        check(row.get("request") == digest and _ID.fullmatch(row.get("id", "")) and not row.get("blocked"), _UNKNOWN)
        request, params = _TOOLS[2], dict(task_id=row["id"])
    else:
        row["request"] = digest
        save()
        request, params = tool, args
    deadline = time.monotonic()+960
    recovered = checked = False
    while True:
        guard()
        reply = invoke(request, params)
        content = reply.get("content", [])
        message = "\n".join(part.get("text", "") for part in content if part.get("type") == "text")
        state = reply.get("structuredContent") or {}
        receipt = _ID.search(message + " " + str(state.get("task_id", "")))
        if receipt:
            check(receipt.group() == row.get("id", receipt.group()), _FILE)
            row["id"] = receipt.group()
            save(ack=True)
        if "moderation_blocked" in message or state.get("status") == "moderation_blocked":
            row["blocked"] = True
            save(ack=True)
            raise ValueError("Sound blocked this clip.")
        guard()
        check(not reply.get("isError") and row.get("id"), _UNKNOWN)
        links = [p for p in content if p.get("type") == "resource_link"]
        if len(links) == 2:
            return links
        status = str(state.get("status", "")).lower()
        if not status:
            match = re.search(r"\b(pending|unconfirmed|unknown)\b", message, re.I)
            status = match[1].lower() if match else ""
        if status == "unconfirmed" and not recovered and request == tool:
            recovered = True
            params = dict(args, retry_task_id=row["id"])
            continue
        check(status == "pending" or (not checked and (status == "unknown" or links)), _UNKNOWN)
        checked = True
        request, params = _TOOLS[2], dict(task_id=row["id"])
        if status == "pending":
            wait = re.search(r"(\d{1,4})\s*(?:seconds?|s\b)", message, re.I)
            delay = max(1, int(state.get("retry_after_seconds") or (wait[1] if wait else 15)))
            until = time.monotonic()+delay
            check(until <= deadline, "Sound is still processing this recording. Resume the movie later.")
            while time.monotonic() < until:
                guard()
                time.sleep(.5)


def _recording(links, row, path, guard):
    for ext, mime in ((".wav", "audio/wav"), (".dat", "application/octet-stream")):
        matches = [p for p in links if p.get("mimeType") == mime and p.get("name", "").endswith(ext)]
        check(len(matches) == 1, _FILE)
        data = _download(matches[0], guard)
        if ext == ".wav":
            movie_edit.validate_wav(data)
        digest = sha256(data).hexdigest()
        check(row.get(ext, digest) == digest, _FILE)
        row[ext] = digest
        with path.with_suffix(ext).open("xb") as stream:
            files._write(stream, data)


def _cache(archive, root, name, row, args, guard, *, publish=False):
    """Bind both private originals to the take. Never replace an unrelated file."""
    if archive is None:
        return False
    if not publish and not all(row.get(ext) for ext in (".wav", ".dat")):
        return False
    check(row.get("request") == sha256(json.dumps(args, sort_keys=True).encode()).hexdigest()
          and _ID.fullmatch(row.get("id", "")) and not row.get("blocked"), _FILE)
    with files._folder(archive, create=True) as folder:
        pair = [folder / (name+ext) for ext in (".wav", ".dat")]
        if not publish and any(not os.path.lexists(path) for path in pair):
            return False
        for path in pair:
            guard()
            if publish and not os.path.lexists(path):
                stream = tempfile.NamedTemporaryFile(dir=folder, prefix=".relay-", suffix=".tmp", delete=False)
                source = Path(stream.name)
                try:
                    with stream:
                        files._write(stream, (root / path.name).read_bytes())
                    guard()
                    operations._publish(source, path)
                finally:
                    source.unlink(missing_ok=True)
            data = files._read(path, SIZES, full=True)[0]
            check(sha256(data).hexdigest() == row[path.suffix], _FILE)
            if not publish:
                with (root / path.name).open("xb") as stream:
                    files._write(stream, data)
    return True


def create(python, root, movie, save, guard, stage, stopped, *, archive=None):
    direction = movie_plan.validate_direction(movie["direction"])
    check(direction["plan"] == movie["plan"], _FILE)
    records = movie.setdefault("sound", {})
    work = root / "sound"
    work.mkdir()
    stage("Connecting to the Sound plugin for narration and original music")
    guard()
    with _connection(work, stopped) as invoke:
        for name, tool, args in _brief(direction):
            stage("Recording trailer narration" if name == "voice" else "Creating the original instrumental score")
            row = records.setdefault(name, {})
            if _cache(archive, root, name, row, args, guard):
                continue
            links = _take(invoke, tool, args, row, save, guard)
            _recording(links, row, root / name, guard)
            save()
            _cache(archive, root, name, row, args, guard, publish=True)
    guard()
    stage("Mixing the voice with the score and checking levels")
    target = root / "soundtrack.wav"
    movie_edit.mix(python, root / "voice.wav", root / "music.wav", target, stopped=stopped)
    return target
