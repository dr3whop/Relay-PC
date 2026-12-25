"""One previous local selection per model role, separate for each Relay profile."""
from desk import check
from model_handoff import reasoning_models
from vision_models import vision_models
import role_registry
import review


ROLES = tuple(role_registry.ROLES.values())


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


def configure(core, data):
    check("model" in data, "Choose a Chat model.")
    check(isinstance(data.get("fast",True), bool), "Choose a response speed.")
    check(data.get("reviewDepth", "standard") in review.DEPTHS, "Choose a review depth.")
    choices = {role:data[role] for role in ROLES if role in data}
    _validate(core.studio, choices)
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
    return {"restored":value}
