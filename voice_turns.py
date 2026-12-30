"""Short-lived foreground Talk turns for authenticated paired browsers."""
import asyncio
import base64
from dataclasses import dataclass
from secrets import token_hex
from threading import Event, Thread
from time import monotonic

from access import active_paired_session
from desk import check
import local_speech
import projects


_GONE = "Talk ended. Start again to use your microphone."
_HEARTBEAT = 25
_MAX_OPEN = 12
_MAX_PHRASE = 2000


@dataclass
class Session:
    id: str
    actor: str
    project: str
    expires: float
    heartbeat: float
    state: str = "listening"
    turn: str = ""
    transcript: str = ""
    accepted: str = ""
    job: str = ""
    topic: str = ""
    reading: bool = False
    paused: bool = False
    pause_revision: int = 0


class VoiceTurns:
    def __init__(self, core):
        self.core = core
        self.sessions = {}
        self.wake = Event()
        self.monitor = None

    def _watch(self):
        while not self.wake.wait(.5):
            with self.core.lock:
                for actor, session in list(self.sessions.items()):
                    if not self._active(session):
                        self.close(actor)
                if not self.sessions:
                    self.monitor = None
                    return

    def _active(self, session):
        core = self.core
        return (not core.offline and not core.stopping.is_set() and self.sessions.get(session.actor) is session
                and monotonic() < min(session.expires, session.heartbeat)
                and active_paired_session(core, session.actor))

    def _require(self, actor, identifier):
        current = self.sessions.get(actor["id"])
        check(current and type(identifier) is str and current.id == identifier and self._active(current),
              _GONE)
        return current

    def _cancel(self, session):
        if session.job:
            row = self.core.one("""SELECT state FROM jobs WHERE id=? AND actor=? AND project=?
                                   AND origin='paired'""", session.job, session.actor, session.project)
            if row.get("state") in ("queued", "running"):
                self.core.cancel_task(session.job)
        session.job = ""
        session.reading = False

    def close(self, actor):
        with self.core.lock:
            session = self.sessions.pop(actor, None)
            if session:
                self._cancel(session)
                session.transcript = ""
                session.turn = ""
                session.state = "stopped"

    def shutdown(self):
        self.wake.set()
        with self.core.lock:
            for actor in list(self.sessions):
                self.close(actor)
        if self.monitor:
            self.monitor.join(1)

    def start(self, actor, data):
        core = self.core
        check(data.keys() == {"desktop"} and data["desktop"] is False,
              "Start foreground Talk without PC controls.")
        with core.lock:
            check(not core.offline and not core.stopping.is_set() and active_paired_session(core, actor["id"]), _GONE)
            for identifier, prior in list(self.sessions.items()):
                if not self._active(prior):
                    self.close(identifier)
            self.close(actor["id"])
            check(len(self.sessions) < _MAX_OPEN, "Another Talk session is using the microphone service.")
            session = Session(token_hex(16), actor["id"], projects.workspace(False, actor),
                              monotonic()+45*60, monotonic()+_HEARTBEAT)
            self.sessions[actor["id"]] = session
            if self.monitor is None:
                self.monitor = Thread(target=self._watch, name="Relay paired Talk", daemon=True)
                self.monitor.start()
            return {"id": session.id}

    def begin(self, actor, identifier):
        with self.core.lock:
            session = self._require(actor, identifier)
            check(not session.paused, "Resume Talk before recording.")
            check(session.state != "transcribing", "Relay is still transcribing.")
            session.turn = token_hex(12)
            session.transcript = ""
            session.state = "transcribing"
            return session, session.turn

    def finish(self, session, turn, text, *, aborted=False):
        with self.core.lock:
            check(self._active(session) and session.turn == turn and session.state == "transcribing"
                  and not session.paused, _GONE)
            text = text.strip() if isinstance(text, str) and not aborted else ""
            if (not text or len(text) > _MAX_PHRASE
                    or not all(char.isprintable() or char in "\n\r\t" for char in text)):
                session.turn = ""
                session.state = "waiting" if session.job else "listening"
                return {"text": "", "turn": ""}
            session.transcript = text
            session.state = "ready"
            return {"text": text, "turn": turn}

    def _status(self, session):
        session.heartbeat = monotonic()+_HEARTBEAT
        row = self.core.one("""SELECT state FROM jobs WHERE id=? AND actor=? AND project=?
                               AND origin='paired'""", session.job, session.actor, session.project)
        state = session.state
        if session.job and state == "waiting":
            state = "result" if row.get("state") in ("done", "failed", "cancelled", "review") else "running"
        return {"active": True, "state": state, "job": session.job, "paused": session.paused, "desktop": False}

    def request(self, actor, route, data):
        core = self.core
        if route == "talk_start":
            return self.start(actor, data)
        identifier = data.get("id")
        fields = {"talk_status": set(), "talk_end": set(), "talk_interrupt": set(),
                  "talk_pause": {"paused", "revision"},
                  "talk_turn": {"turn", "text", "desktop"}, "talk_result": {"job", "spoken"}}
        check(route in fields and data.keys() == fields[route] | {"id"}, "This action is unavailable in paired Talk.")
        with core.lock:
            if route in ("talk_end", "talk_status"):
                if not (session := self.sessions.get(actor["id"])) or session.id != identifier:
                    return {"active": False}
                if not self._active(session) or route == "talk_end":
                    self.close(actor["id"])
                    return {"active": False}
                return self._status(session)
            session = self._require(actor, identifier)
            if route == "talk_pause":
                revision = data["revision"]
                check(type(data["paused"]) is bool and type(revision) is int and revision > 0,
                      "Pause or resume the microphone.")
                if revision <= session.pause_revision:
                    return {"paused": session.paused}
                session.pause_revision = revision
                session.paused = data["paused"]
                session.transcript = session.turn = ""
                session.state = "waiting" if session.job else "listening"
                return {"paused": session.paused}
            if route == "talk_interrupt":
                self._cancel(session)
                session.transcript = session.turn = ""
                session.state = "listening"
                return {"active": True}
            if route == "talk_turn":
                nonce = data["turn"]
                check(type(nonce) is str and nonce and data["desktop"] is False and not session.paused, _GONE)
                if nonce == session.accepted:
                    return {"job": session.job, "message": ""}
                check(session.state == "ready" and nonce == session.turn and data["text"] == session.transcript,
                      "That recording expired. Speak again.")
                phrase = session.transcript
                session.turn = session.transcript = ""
                session.accepted = nonce
                from talk_session import _stop

                if _stop(phrase):
                    self.close(actor["id"])
                    return {"stopped": True, "message": "Conversation ended."}
                self._cancel(session)
                session.state = "listening"
                queued = core.submit({"mode": "chat", "prompt": phrase, "topic": session.topic,
                                      "requestId": token_hex(16)}, paired=actor)
                session.job, session.topic = queued["id"], queued["topic"]
                session.state = "waiting"
                return {"job": session.job, "message": ""}
            check(type(data["spoken"]) is bool and not session.reading and session.job
                  and session.job == data["job"], "That reply has already been delivered.")
            row = core.job(session.job)
            check(row["actor"] == session.actor and row["project"] == session.project
                  and row["state"] in ("done", "failed", "cancelled", "review"),
                  "That reply is not ready.")
            session.reading = True
            return session, row, data["spoken"]

    def result(self, session, row, spoken, aborted):
        def cancelled():
            with self.core.lock:
                return aborted.is_set() or not self._active(session) or session.job != row["id"]

        from desktop_talk import _plain
        import orchestrator

        answer = row["answer"] or row["error"] or "The talk turn ended."
        response = {"message": answer, "topic": row["topic"], "output": row["output"],
                    "sources": orchestrator.source_links(row["context"])}
        try:
            if spoken and not session.paused and row["state"] == "done" and not cancelled():
                try:
                    text = _plain(answer, local_speech.MAX_TEXT)
                    audio = None
                    if text:
                        if local_speech.neural_voice.available():
                            try:
                                audio = local_speech.synthesize(text, cancelled=cancelled, voice="heart")
                            except (OSError, ValueError):
                                pass
                        if not audio and not cancelled():
                            audio = local_speech.synthesize(text, cancelled=cancelled)
                    if audio and not session.paused:
                        response["audio"] = base64.b64encode(audio).decode("ascii")
                except (OSError, ValueError):
                    pass  # Keep the completed text available if speech is unavailable.
            check(not cancelled(), _GONE)
            return response
        finally:
            with self.core.lock:
                if session.job == row["id"]:
                    session.job = ""
                    session.reading = False
                    if session.state == "waiting":
                        session.state = "listening"


async def recorded(controller, actor, identifier, samples, transcribe, request):
    session, turn = controller.begin(actor, identifier)
    closed = asyncio.create_task(request.receive())
    worker = asyncio.create_task(asyncio.to_thread(transcribe, samples))
    try:
        done, _ = await asyncio.wait((closed, worker), timeout=20, return_when=asyncio.FIRST_COMPLETED)
        check(worker in done and closed not in done, _GONE)
        return controller.finish(session, turn, worker.result())
    except BaseException:
        try:
            controller.finish(session, turn, "", aborted=True)
        except ValueError:
            pass
        raise
    finally:
        closed.cancel()
        worker.cancel()
        await asyncio.gather(closed, worker, return_exceptions=True)


async def respond(controller, actor, route, data, request):
    result = controller.request(actor, route, data)
    if not isinstance(result, tuple):
        return result
    session, row, spoken = result
    aborted = Event()
    closed = asyncio.create_task(request.receive())
    worker = asyncio.create_task(asyncio.to_thread(controller.result, session, row, spoken, aborted))
    try:
        done, _ = await asyncio.wait((closed, worker), timeout=20, return_when=asyncio.FIRST_COMPLETED)
        check(worker in done and closed not in done, _GONE)
        return worker.result()
    finally:
        aborted.set()
        closed.cancel()
        worker.cancel()
        await asyncio.gather(closed, worker, return_exceptions=True)
