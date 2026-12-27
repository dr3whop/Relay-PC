"""Profile model choices and routing for loaded LM Studio instances."""
import base64
import io
import json
import os
import re
import secrets
from pathlib import Path
from time import monotonic

from desk import check
from model_handoff import _id, _reasoning, reasoning_models
from vision_models import vision_models
import role_registry
import review


ROLES = tuple(role_registry.ROLES.values())

_CODER = re.compile(
    r"\b(?:coder|codestral|devstral|starcoder\d*|codegemma|codellama|codegeex\d*)\b", re.I)


def pick_loaded(rows, current, task, *, tools=False, min_context=0):
    """Return a compatible resident alias, or keep the caller's active model."""
    candidates = []
    keys = {}
    instances = {}
    for row in rows:
        if not isinstance(row, dict) or not _id(key := row.get("key")):
            continue
        keys[key] = keys.get(key, 0) + 1
        loaded = row.get("loaded_instances")
        if not isinstance(loaded, list):
            continue
        for item in loaded:
            if not isinstance(item, dict) or not _id(alias := item.get("id")):
                continue
            instances[alias] = instances.get(alias, 0) + 1
            if row.get("type") == "llm" and row.get("format") == "gguf":
                candidates.append((row, item))

    ranked = []
    for row, item in candidates:
        key, alias = row["key"], item["id"]
        if keys[key] != 1 or instances[alias] != 1 or (alias != key and alias in keys):
            continue
        caps = row.get("capabilities")
        if not isinstance(caps, dict) or (tools and caps.get("trained_for_tool_use") is not True):
            continue
        config = item.get("config")
        context = config.get("context_length") if isinstance(config, dict) else None
        context = context if type(context) is int and context > 0 else 0
        if context and context < min_context and alias != current:
            continue
        size = row.get("size_bytes")
        size = size if type(size) is int and size > 0 else 0
        coding = bool(_CODER.search(key.rsplit("/", 1)[-1].replace("_", "-")))
        active = current in (alias, key)
        if task == "vision" and caps.get("vision") is True:
            score = (not context or context >= min_context, active, context, size)
        elif task == "code" and coding:
            score = (not context or context >= min_context, size, context, active)
        elif task == "quick chat" and size and not coding and not _reasoning(row)[1]:
            score = (not context or context >= min_context, -size, active, context)
        else:
            continue
        target = key if current == key and len(row["loaded_instances"]) == 1 and key not in instances else alias
        ranked.append((score, target))

    if not ranked:
        return current
    return max(ranked)[1]


def studio_installed():
    """Look in the standard Windows application directories for LM Studio."""
    for variable, folder in (("LOCALAPPDATA", "Programs/LM Studio"), ("ProgramFiles", "LM Studio")):
        base = Path(os.getenv(variable, ""))
        if (base.is_absolute() and not str(base).startswith("\\")
                and (base / folder / "LM Studio.exe").is_file()):
            return True
    return False


def studio_readiness(studio, timeout):
    """Check the configured loopback catalog without loading a model."""
    route = "/api/v1/models" if studio.offline else "/v1/models"
    conn, response = studio.http(route, timeout=timeout)
    try:
        with response:
            raw = response.read(2_000_001)
    finally:
        conn.close()
    check(len(raw) <= 2_000_000, "LM Studio returned too much model metadata.")
    catalog = json.loads(raw)
    rows = catalog.get("models" if studio.offline else "data") if isinstance(catalog, dict) else None
    check(isinstance(rows, list), "LM Studio returned an invalid model catalog.")
    if studio.offline:
        allowed = json.loads(os.getenv("RELAY_OFFLINE_MODELS", "[]"))
        return True, isinstance(allowed, list) and any(
            isinstance(row, dict) and row.get("key") in allowed and row.get("type") == "llm"
            and row.get("format") == "gguf" and isinstance(row.get("loaded_instances"), list)
            and any(isinstance(instance, dict) and instance.get("id") for instance in row["loaded_instances"])
            for row in rows)
    return True, any(isinstance(row, dict) and isinstance(row.get("id"), str)
                     and row["id"] and "embedding" not in row["id"].lower() for row in rows)


def _key(core, role):
    # pref_key namespaces the live settings. Use the same namespace for history.
    return "previous." + core.pref_key(role)


def previous(core):
    with core.lock:
        # Empty is a real choice for Agent and Vision. Missing means no rollback.
        return {role: row["v"] for role in ROLES
                if (row := core.one("SELECT v FROM prefs WHERE k=?", _key(core, role)))}


def _validate(studio, choices):
    for role, value in choices.items():
        check(role in ROLES and isinstance(value, str) and (value or role != "model"),
              "Select an available model and try again.")
    if any(choices.get(key) for key in ("model", "agent_model")):
        available = studio.models()
        for role in ("model", "agent_model"):
            check(not choices.get(role) or choices[role] in available,
                  "Select an available model and try again.")
    if choices.get("reasoning_model"):
        check(choices["reasoning_model"] in reasoning_models(studio),
              "Select an available model and try again.")
    if choices.get("vision_model"):
        check(choices["vision_model"] in vision_models(studio),
              "Choose an available vision model or Automatic.")


def _profile_key(model):
    return "model.calibration." + model


def apply_hardware(core, override=None):
    from model import Studio
    from system_watchdog import HARDWARE_TIERS, hardware_profile

    if override is not None:
        check(override=="auto" or isinstance(override,str) and override in HARDWARE_TIERS, "Choose a hardware tier.")
        with core.lock, core.db:
            check(not core.gpu.status()["busy"], "Wait for the current task before changing the hardware tier.")
            core.persist("hardware_tier",override)
    profile = hardware_profile(core.pref("hardware_tier") or "auto")
    if isinstance(core.studio, Studio) and not core.offline:
        core.studio.hardware_limits = profile
    return profile


def load_primary(core):
    """Apply a persisted verified choice, with Ora as the regular default."""
    from model import Studio
    from qwen_runtime import ORA

    if core.offline or not isinstance(core.studio, Studio):
        return
    model = core.pref("model")
    raw = core.pref(_profile_key(model)) if model else ""
    try:
        profile = json.loads(raw) if raw else {}
    except ValueError:
        profile = {}
    if not isinstance(profile, dict) or profile.get("verified") is not True:
        model, profile = ORA, {}
    changed = core.studio.primary_model != model
    core.studio.primary_model = model
    core.studio.primary_profile = profile
    if changed and getattr(core,"shadow_eval",None):
        core.shadow_eval.model_changed()


def _probe(client, model, rows, cancelled):
    from checked_planning import select_tools
    from model import _GenerationError, visible
    from qwen_runtime import loaded_primary

    row, instance = loaded_primary(rows, model)
    config = instance.get("config") or {}
    context = config.get("context_length") if isinstance(config, dict) else None
    maximum = row.get("max_context_length")
    check(type(context) is int and context >= 4096,
          "Load this model with at least 4,096 context tokens before calibration.")
    if type(maximum) is int and maximum >= 4096:
        context = min(context, maximum)
    profile = dict(context=context, structured=False, reasoning="none", vision=False, verified=False)
    fmt = {"type":"json_schema","json_schema":{"name":"relay_calibration","schema":{
        "type":"object","properties":{"ready":{"type":"boolean"}},
        "required":["ready"],"additionalProperties":False}}}

    def complete(content, response_format=None, quick_reasoning=False):
        payload = dict(model=model, stream=False, temperature=0, max_tokens=384,
                       messages=[dict(role="user", content=content)])
        if quick_reasoning:
            payload["reasoning_effort"] = "none"
        if response_format:
            payload["response_format"] = response_format
        reply = client._intent_response("/v1/chat/completions", payload, cancelled, monotonic()+20)
        choice = reply["choices"][0]
        check(choice["finish_reason"]=="stop" and isinstance(choice["message"].get("content"),str),
              "The model did not return a complete calibration answer.")
        return choice["message"]

    request = 'Return this JSON object only: {"ready":true}'
    reply = None
    for response_format, quick in ((fmt, False), (fmt, True), (None, True), (None, False)):
        try:
            candidate = complete(request, response_format, quick)
            if json.loads(visible(candidate["content"])) == {"ready":True}:
                reply = candidate
                profile.update(structured=response_format is not None, quickReasoning=quick)
                break
        except (ValueError, TimeoutError):
            continue
    check(reply is not None, "The model could not answer the JSON calibration check.")
    if reply.get("reasoning_content") or reply.get("reasoning"):
        profile["reasoning"] = "separate"
    elif "<think>" in reply["content"]:
        profile["reasoning"] = "think_tags"

    client.primary_model = model
    client.primary_profile = profile
    catalog = ("diagram", "validate_config")
    deadline = monotonic()+25
    steps = select_tools(
        'Perform both tasks in order. First create a flowchart showing Start -> Review -> End. '
        'Then validate the JSON {"ready":true}.',
        "", lambda rules, inputs, schema: client.classify_tool_intent(
            model, rows, rules, inputs, schema if profile["structured"] else None, cancelled,
            deadline, max_tokens=512),
        names=catalog,
    )
    check(isinstance(steps, tuple) and tuple(step.get("tool") for step in steps) == catalog,
          "The model did not verify the ordered two-tool routing check.")

    capabilities = row.get("capabilities")
    if isinstance(capabilities, dict) and capabilities.get("vision") is True:
        from PIL import Image
        image = io.BytesIO()
        Image.new("RGB", (128,128), (0,0,255)).save(image, format="PNG")
        url = "data:image/png;base64,"+base64.b64encode(image.getvalue()).decode("ascii")
        try:
            reply = complete([
                {"type":"text","text":"What single color fills the attached picture? Answer with one word."},
                {"type":"image_url","image_url":{"url":url}},
            ], quick_reasoning=profile["quickReasoning"])
            profile["vision"] = visible(reply["content"]).strip(" .!").casefold() == "blue"
        except (_GenerationError, ValueError, OSError):
            pass
    profile["verified"] = True
    return profile


def calibrate(core, model):
    """Probe an explicitly selected resident model while ordinary GPU work waits."""
    from gpu_queue import Busy, Cancelled
    from model import Studio, Stopped
    from qwen_runtime import ORA

    check(not core.offline and isinstance(core.studio, Studio) and _id(model),
          "Choose a loaded model in regular Personal Settings.")
    client = Studio(core.studio.port)
    client.token = core.studio.token
    try:
        with core.gpu.reserve(secrets.token_hex(12),"model-calibration",blocking=False,
                              cancelled=core.stopping.is_set) as lease:
            with core.lock:
                check(not core.running and not core.gpu.status()["waiting"] and core.studio.active is None,
                      "Wait for current tasks to finish before calibrating a model.")
                prior = core.pref("model")
            try:
                rows = client._model_management().get("models")
                profile = _probe(client, model, rows, lease.cancelled)
                check(not lease.cancelled(), "Calibration stopped.")
            except (OSError, ValueError, KeyError, TypeError) as err:
                return {"verified":False,"model":model,"active":core.studio.primary_model,
                        "error":str(err)[:240]}
            with core.lock, core.db:
                core.sql("BEGIN IMMEDIATE")
                check(core.pref("model") == prior, "Model settings changed. Refresh and try again.")
                if prior and prior != model:
                    core.persist(_key(core,"model"), prior)
                core.persist(_profile_key(model),json.dumps(profile))
                core.persist("model",model)
                role_registry.current(core)
            load_primary(core)
            if model == ORA:
                core.studio.ora_cold_route = False
    except (Busy, Cancelled, Stopped) as err:
        raise ValueError("Wait for the current Relay task to finish before calibrating.") from err
    return {"verified":True,"model":model,"active":model,"profile":profile}


def configure(core, data):
    check("model" in data, "Choose a Chat model.")
    check(isinstance(data.get("fast",True), bool), "Choose a response speed.")
    check(data.get("reviewDepth", "standard") in review.DEPTHS, "Choose a review depth.")
    choices = {role:data[role] for role in ROLES if role in data}
    _validate(core.studio, choices)
    if not core.offline:
        from model import Studio, Stopped
        from gpu_queue import Busy, Cancelled
        from qwen_runtime import ORA

        if isinstance(core.studio, Studio) and choices.get("model") == ORA:
            try:
                with core.gpu.reserve(secrets.token_hex(12), "model-sync", blocking=False,
                                      cancelled=core.stopping.is_set) as lease:
                    with core.lock:
                        check(not core.running and not core.gpu.status()["waiting"],
                              "Wait for the current Relay tasks to finish, then save model settings.")
                    check(core.studio.active is None, "Wait for the active LM Studio request to finish.")
                    core.studio.sync_ora(lease.cancelled)
            except (Busy, Cancelled, Stopped) as exc:
                raise ValueError("Wait for the current Relay tasks to finish, then save model settings.") from exc
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        for role, value in choices.items():
            current = core.pref(role)
            if current == value:
                continue
            if current or role != "model":
                core.persist(_key(core, role), current)
            core.persist(role, value)
        if "fast" in data:
            core.persist("response_speed", "quick" if data["fast"] else "default")
        if "reviewDepth" in data:
            core.persist("review_depth", data["reviewDepth"])
        role_registry.current(core)
    load_primary(core)
    return {}


def restore(core, role):
    check(role in ROLES, "Choose Chat, Agent, Vision or Reasoning.")
    with core.lock:
        saved = previous(core)
        check(role in saved, "There is no previous selection for this role.")
        value, current = saved[role], core.pref(role)
    # LM Studio may take time to reply. Keep Stop and other jobs responsive.
    _validate(core.studio, {role:value})
    with core.lock, core.db:
        core.sql("BEGIN IMMEDIATE")
        check(core.pref(role) == current and previous(core).get(role) == value,
              "Model settings changed. Refresh before restoring.")
        core.persist(role, value)
        core.sql("DELETE FROM prefs WHERE k=?", _key(core, role))
        role_registry.current(core)
    load_primary(core)
    return {"restored":value}
