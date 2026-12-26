"""Inspect local worker pressure and reclaim only verified idle Relay caches."""
from http.client import HTTPException

import ace_music
import comfy_runtime
from gpu_queue import Busy
from qwen_runtime import ORA, resident
from system_watchdog import collect_system_health_snapshot


def _ora(studio):
    result = {"loaded": None, "context_limit_tokens": None, "active_context_tokens": None}
    try:
        rows = studio._model_management().get("models")
        if isinstance(rows, list):
            result["loaded"] = False
            if resident(rows, allow_unloaded=True) == ORA:
                instance = next(row for row in rows if row["key"] == ORA)["loaded_instances"][0]
                limit = instance.get("config", {}).get("context_length")
                result.update(loaded=True, context_limit_tokens=limit if type(limit) is int else None)
    except (OSError, HTTPException, ValueError, AttributeError):
        pass
    return result


def report(core, job, action, *, cancelled=lambda: False):
    if action not in ("status", "cleanup"):
        raise ValueError("Choose a VRAM status report or explicit idle cleanup.")
    result = {}
    if action == "cleanup":
        try:
            with core.gpu.reserve(job["id"], "idle media cleanup", blocking=False,
                                  idle=True, cancelled=cancelled) as lease:
                if lease.cancelled() or core.gpu.status()["waiting"]:
                    raise Busy()
                result["cleanup"] = {"comfyui_cache_release_requested": comfy_runtime.release_idle(),
                                     "ace_music_worker_stopped": not lease.cancelled()
                                     and not core.gpu.status()["waiting"] and ace_music.release_idle_owned()}
        except Busy:
            result["cleanup"] = "The GPU is doing or waiting for other work. Try when idle."
    snapshot = collect_system_health_snapshot()
    ora = _ora(core.studio)
    if core.routing_audit:
        rows = core.routing_audit.recent(job["actor"])
        tokens = next((attempt["prompt_tokens"] for row in rows for attempt in reversed(row["attempts"])
                       if attempt["prompt_tokens"] is not None), None)
        if tokens is not None and ora["context_limit_tokens"]:
            ora["recent_route_prompt_tokens"] = tokens
            ora["recent_route_context_percent"] = round(100 * tokens / ora["context_limit_tokens"], 1)
    result.update(gpus=[{key: row[key] for key in ("name", "vram_used_mib", "vram_total_mib",
                                                  "vram_used_percent")} for row in snapshot["gpus"]],
                  ora=ora, queue=core.gpu.status(), comfyui=comfy_runtime.worker_status(),
                  ace_music=ace_music.worker_status(),
                  context_note="Recent routing prompt usage is shown when LM Studio supplies it. Live occupancy is unavailable.")
    if any((row["vram_used_percent"] or 0) >= 90 for row in result["gpus"]):
        result["advice"] = "VRAM is nearly full. Let active jobs finish, then request idle media cleanup."
    return result
