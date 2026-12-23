"""Local, cancellable text editing for dictation. No access to the chat worker or its tools."""
import asyncio
import subprocess
import sys
import threading
from pathlib import Path

from starlette.concurrency import run_in_threadpool

from dictation_format import format_dictation, validate_dictation
from model import Studio, Stopped
from vision_models import _records

# Smaller model already installed on this PC. A separate slot lets the user
# dictate steering instructions even when the main model has parallelism = 1.
_HELPER = "p-e-w_qwen3-4b-instruct-2507-heretic"


def editor_model(client, default):
    if getattr(client, "offline", False) is True:
        return default
    if sys.platform != "win32" or client.port != 1234:
        return default
    rows = _records(client, "/api/v1/models", "models")
    helper = next((row for row in rows if row.get("key") == _HELPER), None)
    if not helper:
        return default
    for loaded in helper.get("loaded_instances") or []:
        if isinstance(loaded, dict) and loaded.get("id"):
            return loaded["id"]
    cli = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    try:
        subprocess.run([str(cli), "load", _HELPER, "--context-length", "6144",
                        "--gpu", "0.25", "--parallel", "1", "--ttl", "600", "--yes"],
                       cwd=str(cli.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError):
        return default
    return _HELPER


class VoiceService:
    def __init__(self):
        self.lock = threading.Lock()

    async def format(self, request, data, studio, default, stopping):
        mode = data.get("mode")
        text = data.get("text")
        target = data.get("target", "message")
        instructions = data.get("instructions", "")
        validate_dictation(text, mode, instructions, target)
        if mode == "verbatim":
            return {"text":text}
        client = Studio(studio.port)
        client.token = studio.token
        aborted = threading.Event()

        def cancelled():
            return aborted.is_set() or stopping.is_set()

        def rewrite():
            if not self.lock.acquire(blocking=False):
                raise ValueError("Another dictation is being formatted.")
            try:
                if cancelled():
                    raise Stopped()
                model = editor_model(client, default)
                return format_dictation(client, model, text, mode, instructions, target, cancelled)
            finally:
                self.lock.release()

        # The JSON body has already been read. The only further ASGI request event
        # is a disconnect (Cancel, Use original, or leaving the page).
        disconnected = asyncio.create_task(request.receive())
        worker = asyncio.create_task(run_in_threadpool(rewrite))
        try:
            done, _ = await asyncio.wait([worker, disconnected], timeout=25 if target=="steer" else 45,
                                         return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                return {"text":worker.result()}
            raise ValueError("Dictation formatting stopped before it could finish.")
        except Exception:
            # LM Studio errors may echo input. Keep transcripts out of error messages.
            raise ValueError("Local formatting unavailable. Use the original transcript.") from None
        finally:
            disconnected.cancel()
            if not worker.done():
                aborted.set()
                client.interrupt()
                worker.cancel()
