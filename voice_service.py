"""Local, cancellable text editing for dictation. No access to the chat worker or its tools."""
import asyncio
import secrets
import threading

from starlette.concurrency import run_in_threadpool

from dictation_format import format_dictation, validate_dictation
from model import Studio, Stopped
from gpu_queue import GPUQueue
from vision_models import _records


def editor_model(client, default):
    """Prefer the configured model's loaded ID. Never start a second helper."""
    if not default or getattr(client, "offline", False) is True or client.port != 1234:
        return default
    try:
        catalog = _records(client, "/api/v1/models", "models")
    except (OSError, ValueError):
        return default
    for row in catalog:
        if row.get("key") == default:
            for instance in row.get("loaded_instances") or []:
                if isinstance(instance, dict) and isinstance(instance.get("id"), str) and instance["id"]:
                    return instance["id"]
    return default


class VoiceService:
    def __init__(self, queue=None):
        self.gpu = queue if queue is not None else GPUQueue()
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
                # The worker, not the HTTP task, owns this slot until cleanup.
                with self.gpu.reserve(secrets.token_hex(12), "voice", cancelled=cancelled, blocking=False):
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
