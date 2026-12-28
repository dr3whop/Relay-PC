"""One explicit, transient reading of a stored answer. No client text or playback."""
import asyncio
import re
from threading import Event
from time import monotonic

from desk import check
import local_speech
import voice_settings
import project_spaces
import projects
import space_files


SPEAK_LIMIT = local_speech.MAX_TEXT
TIMEOUT = 18
_MISSING = "Choose a finished Chat or Agent answer in this project."
_CHANGED = "The answer changed. Refresh this chat before listening."
_STOP = "Speech stopped."
_TIMEOUT = "Speech timed out. Try a shorter answer."


def eligible(core, row, meta, session, project):
    """UI hint only. Recheck authorization and the stored source on every request."""
    text = row.get("answer")
    paired = bool(session and session.get("id") and project == projects.workspace(False, session))
    return bool(
        session and session.get("id") and session["id"] == row.get("actor")
        and session.get("_space", project) == project
        and row.get("origin") == ("paired" if paired else "desktop") and row.get("project") == project
        and (paired or project == projects.OWNER or space_files.is_named(project))
        and type(meta) is dict and meta.get("offline", False) is core.offline
        and row.get("mode") in ("chat", "agent") and row.get("state") == "done"
        and row.get("plan") is None and not row.get("error")
        and type(text) is str and 0 < len(text) <= SPEAK_LIMIT and text.strip()
        and "<" not in text and ">" not in text
        and all(c.isprintable() or c in "\n\r\t" for c in text))


def _source(core, session, project, version, jid, authorize_paired):
    with core.lock:
        if authorize_paired:
            check(authorize_paired() and project == projects.workspace(False, session), _MISSING)
        else:
            project_spaces.require_current(core, session, project, version)
        # The worker never needs a prompt, attachment, tool event, file path,
        # linked history or the private parts of a job's context.
        row = core.one("""SELECT actor,project,origin,mode,state,topic,created,modified,answer,
                          CASE WHEN json_valid(context) THEN
                            CASE WHEN json_type(context)='object'
                            THEN coalesce(json_type(context,'$.offline'),'false') END
                          END AS profile
                          FROM jobs WHERE id=? AND actor=? AND project=? AND origin=?
                          AND state='done' AND mode IN ('chat','agent') AND plan IS NULL
                          AND coalesce(error,'')='' AND length(answer) BETWEEN 1 AND ?""",
                       jid, session["id"], project, "paired" if authorize_paired else "desktop", SPEAK_LIMIT)
        check(row and row["profile"] in ("true", "false")
              and eligible(core, row, {"offline": row["profile"] == "true"}, session, project), _MISSING)
        return row


async def respond(core, session, request, data, *, authorize_paired=None):
    """Call after authentication and consuming the JSON body."""
    check(type(data) is dict and data.keys() == {"id"} and type(data["id"]) is str
          and re.fullmatch("[a-f0-9]{24}", data["id"]), _MISSING)
    check(isinstance(session, dict) and session.get("id"), "Unlock Relay on this PC.")
    jid = data["id"]
    project, version = session.get("_space", projects.OWNER), session.get("_version", 0)
    if authorize_paired:
        project = projects.workspace(False, session)
    actor = {"id": session["id"]}
    deadline = monotonic() + TIMEOUT
    aborted = Event()

    def cancelled():
        return aborted.is_set() or core.stopping.is_set() or monotonic() >= deadline

    def run():
        check(not cancelled(), _STOP)
        source = _source(core, actor, project, version, jid, authorize_paired)
        check(not cancelled(), _STOP)
        try:
            if not core.offline and project==projects.OWNER:
                audio = voice_settings.audio(core,source["answer"],cancelled,explicit=True)
            else:
                audio = local_speech.synthesize(source["answer"],cancelled=cancelled)
        except InterruptedError:
            raise ValueError(_STOP) from None
        except TimeoutError:
            raise ValueError(_TIMEOUT) from None
        check(not cancelled(), _STOP)
        check(type(audio) is bytes and 0 < len(audio) <= local_speech.MAX_PCM + 44,
              "Windows did not return usable speech audio.")
        check(_source(core, actor, project, version, jid, authorize_paired) == source, _CHANGED)
        return audio

    async def watch():
        # The route consumed the complete request body before dispatch. A
        # disconnect or transport failure cancels even a queued worker.
        try:
            await request.receive()
        finally:
            aborted.set()

    disconnect = asyncio.create_task(watch())
    worker = asyncio.create_task(asyncio.to_thread(run))
    try:
        while True:
            remaining = deadline - monotonic()
            check(remaining > 0, _TIMEOUT)
            done, _ = await asyncio.wait((disconnect, worker), timeout=min(.1, remaining),
                                         return_when=asyncio.FIRST_COMPLETED)
            check(disconnect not in done and not core.stopping.is_set(), _STOP)
            check(monotonic() < deadline, _TIMEOUT)
            if worker in done:
                return worker.result()
    finally:
        aborted.set()
        disconnect.cancel()
        worker.cancel()
        await asyncio.gather(disconnect, worker, return_exceptions=True)
