"""Local HTTP boundary for the Project Handoff adapter."""
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

import project_spaces
from project_handoff import HandoffError, MAX_BYTES, _decode


ROUTES = {"/api/project-handoff/" + name: name for name in (
    "preview-goal", "import-goal", "create-draft", "preview-result", "release-result",
)}
MAX_COMMAND_BYTES = 1024
_STATUS = {
    "unavailable":403, "scope_changed":403, "expired_task":410, "invalid_size":413,
    "task_conflict":409, "stale_preview":409, "stale_result":409, "journal_conflict":409,
    "quota_reached":409,
}
_BAD_REQUEST = frozenset((
    "duplicate_key", "invalid_alias", "invalid_criteria", "invalid_document", "invalid_journal_id",
    "invalid_outputs", "invalid_task_id", "invalid_text", "invalid_time", "future_task",
    "journal_mismatch", "unsafe_text", "unsupported_schema",
))


def failure(code, status=None):
    """Never reflect a path, body, token, or exception diagnostic."""
    if code not in _STATUS and code not in _BAD_REQUEST:
        code = "unavailable"
        status = 500
    return JSONResponse({"error":"Project Handoff could not complete the request.", "code":code},
                        status or _STATUS.get(code, 400))


async def respond(request, core, scope, session, operation, *, bounded, expired):
    """Reuse the server's bounded body read and scoped desktop request binding."""
    if scope != "desktop" or request.headers.get("x-relay-project") != "owner":
        return failure("scope_changed")
    if request.headers.get("x-relay-version") is None:
        return failure("scope_changed")
    file_request = operation == "preview-goal"
    content_type = "application/octet-stream" if file_request else "application/json"
    if request.query_params or request.headers.get("content-type", "").split(";", 1)[0] != content_type:
        return failure("invalid_document")
    try:
        raw = await bounded(request, MAX_BYTES if file_request else MAX_COMMAND_BYTES)
    except ValueError:
        return failure("invalid_size")
    if expired():
        return failure("unavailable", 401)
    try:
        bound = project_spaces.begin_request(core, session, request.headers, "project-handoff/" + operation)
    except ValueError:
        if session.get("id"):
            core.project_handoff.invalidate_actor(session["id"])
        return failure("scope_changed")
    try:
        data = None if file_request else _decode(raw)
        result = await run_in_threadpool(core.project_handoff.dispatch, scope, session, operation,
                                         raw=raw if file_request else None, data=data)
        return JSONResponse(result)
    except HandoffError as exc:
        return failure(exc.code)
    except Exception:
        return failure("unavailable", 500)
    finally:
        project_spaces.end_request(core, bound)
