"""A browser heartbeat owns one conversation, one optional grant and at most one job."""
import asyncio
from collections import deque
from http.client import HTTPException
import re
import secrets
import threading
from time import monotonic

from desk import check
import desktop_stop
import desktop_talk
from gpu_queue import Cancelled
from model import Studio, Stopped
import orchestrator
import project_spaces
import projects
import voice_settings
import preferences


ROUTES = {"talk_start","talk_turn","talk_access","talk_status","talk_result","talk_end"}
_GONE = "Conversation ended. Start Talk with Relay again."
_RULES = """You are Relay in a local spoken conversation. Answer naturally, in plain English,
using at most two short sentences. Follow the conversation. You can answer general
questions. You have no tools in this turn. Never pretend to see the screen or to
have performed work. Relay handles direct commands separately. For desktop work
suggest 'On my desktop' followed by a direct command. Never read secrets aloud."""


def _stop(text):
    return (desktop_talk._command(text)=="stop" or bool(re.fullmatch(
        r"(?:(?:hey,? )?relay[, ]+)?(?:please )?(?:stop|end|close|quit)(?: (?:this|the|our))? "
        r"(?:chat|conversation|session|talking|listening)[.!?]?",text,re.I)))


def _reply(message, **flags):
    return dict({"message":message,"paused":False,"stopped":False},**flags)


class Session:
    def __init__(self,core,actor):
        self.core = core
        self.owner,self.version = actor["id"],actor.get("_version",0)
        self.id = secrets.token_hex(16)
        self.end,self.armed = threading.Event(),threading.Event()
        self.turn = threading.Lock()
        self.expires,self.heartbeat = monotonic()+45*60,monotonic()+25
        self.desktop = False
        self.job = self.topic = ""
        self.history = deque(maxlen=5)
        self.watcher = threading.Thread(target=self._watch,name="Relay voice session",daemon=True)

    def current(self):
        return (not self.end.is_set() and not self.core.stopping.is_set()
                and self.core.talk_session is self and monotonic()<min(self.expires,self.heartbeat))

    def _watch(self):
        try:
            with desktop_stop.escape_stop(self.close):
                self.armed.set()
                while not self.end.wait(.25):
                    with self.core.lock:
                        if not self.current():
                            break
                        project_spaces.require_current(self.core,{"id":self.owner},projects.OWNER,self.version)
        except (ValueError,OSError):
            pass
        finally:
            self.close()
            self.armed.set()

    def cancel(self,only_desktop=False):
        # self.job is assigned only from a successful server-side submission.
        if not self.job:
            return
        row = self.core.one("SELECT state,mode FROM jobs WHERE id=? AND actor=? AND project='owner'",
                            self.job,self.owner)
        if only_desktop and row.get("mode")!="desktop":
            return
        if row.get("state") in ("queued","running"):
            self.core.cancel_task(self.job)
        self.job = ""

    def close(self):
        self.end.set()
        with self.core.lock:
            if self.core.talk_session is self:
                self.core.talk_session = None
                self.desktop = False
                self.history.clear()
                self.cancel()

    def status(self):
        self.heartbeat = monotonic()+25
        status = dict(active=True,job=self.job,state="listening",stage="",paused=False,desktop=self.desktop)
        if self.job:
            row = self.core.one("SELECT state FROM jobs WHERE id=? AND actor=?",self.job,self.owner)
            state = row.get("state")
            if state in ("running","queued"):
                live = self.core.live if self.core.running==self.job else None
                status.update(state=state,stage=live.stage if live else "Waiting for the worker")
                task = self.core.desktop.tasks.get(self.job)
                status["paused"] = any(getattr(getattr(task,k,None),"paused",False)
                                       for k in ("conversation","game_control"))
            else:
                status["state"] = "result"
        return status

    def answer(self,text,cancelled):
        with self.core.lock:
            model = self.core.pref("model")
            style=preferences.get(self.core,projects.OWNER)
            rules=_RULES
            if style and style["length"]=="detailed":
                rules=rules.replace("at most two short sentences","up to four short sentences")
            turns = [dict(role="system",content=rules+preferences.instruction(style))]
            for question,answer in self.history:
                turns.extend([dict(role="user",content=question),dict(role="assistant",content=answer)])
            turns.append(dict(role="user",content=text))
        if not model:
            return "Choose a loaded voice chat model in Relay settings."
        try:
            with self.core.gpu.reserve(self.id,"chat",cancelled=cancelled,blocking=False):
                client = Studio(self.core.studio.port)
                client.token = self.core.studio.token
                timer = threading.Timer(7,client.interrupt)
                timer.start()
                try:
                    return desktop_talk._ask(client,model,turns,cancelled)
                finally:
                    timer.cancel()
        except (HTTPException,OSError,ValueError,KeyError,IndexError,AttributeError,TypeError,Stopped,Cancelled):
            return "The local model is busy or unavailable. Try asking again in a moment."

    def result(self,jid):
        if not self.job or self.job!=jid:
            return _reply("")
        row = self.core.one("SELECT mode,state,answer,output FROM jobs WHERE id=? AND actor=?",jid,self.owner)
        state = row.get("state")
        if state in ("queued","running"):
            return _reply("I'm still working on it.")
        self.job = ""
        if state=="done":
            message = "Saved "+row["output"]+" in Relay Files." if row["output"] else row["answer"].split("\n\nSearch sources\n")[0]
            return _reply(desktop_talk._plain(message or "Task complete.",300))
        if state=="review":
            self.topic = ""
            return _reply("I prepared a preview. Open the task in Relay to review it.")
        if state=="cancelled":
            return _reply("The task stopped. I'm still listening.")
        return _reply("I couldn't finish the task. Check its details in Relay.")

    def handle(self,actor,text,desktop,cancelled):
        kind,request = orchestrator.route(text)
        with self.core.lock:
            check(not cancelled(),_GONE)
            setting=voice_settings.command(self.core,actor,text)
            if setting:
                setting["paused"]=self.status()["paused"]
                return setting
            if self.job:
                status = self.status()
                job = self.job
                if status["state"]=="result":
                    return _reply("The previous task just finished. Please repeat that.")
                if kind!="chat":
                    return _reply("I'm still working. Please ask for the next task when this one finishes.")
                if not desktop_talk.available(self.core,job,actor):
                    return _reply(desktop_talk._activity(status["stage"]))
            else:
                job = None
                if kind in ("desktop","guide") and not (self.desktop and desktop):
                    return _reply("Turn on desktop actions for this conversation, then say the command again.")
                if kind!="chat":
                    try:
                        if kind in ("desktop","guide"):
                            response = orchestrator.launch(self.core,actor,request,kind=="guide")
                        else:
                            response = orchestrator.submit(self.core,actor,
                                dict(mode="chat",prompt=text,topic=self.topic,autoRoute=True))
                        self.job = response["id"]
                        if kind not in ("desktop","guide"):
                            self.topic = response["topic"]
                        if kind in ("desktop","guide"):
                            self.core.desktop.tasks[self.job].voice_session = self
                        return _reply("I'll work on that now.",job=self.job)
                    except ValueError as exc:
                        return _reply(desktop_talk._plain(str(exc),200))
        if job:
            try:
                return desktop_talk._turn(self.core,actor,job,text,cancelled)
            except (Stopped,ValueError):
                return _reply("The task changed while I was answering.")
        message = self.answer(text,cancelled)
        with self.core.lock:
            check(not cancelled(),_GONE)
            self.history.append((text,message))
        return _reply(message)


def shutdown(core):
    with core.lock:
        session = core.talk_session
        if session:
            session.close()
    if session and session.watcher.is_alive():
        session.watcher.join(2)


def _run(core,actor,name,data,aborted):
    with core.lock:
        project_spaces.require_current(core,actor,projects.OWNER,actor.get("_version",0))
        check(not core.offline and not core.stopping.is_set() and not aborted.is_set(),_GONE)
        s = core.talk_session
        if name=="talk_start":
            check(data.keys()=={"desktop"} and data["desktop"] is False,"Start without desktop access.")
            if s and not s.current():
                s.close()
                s = None
            check(not s,"A conversation is already open. End it first.")
            core.talk_session = s = Session(core,actor)
        else:
            fields = {"talk_turn":{"text","desktop"},"talk_access":{"desktop"},"talk_result":{"job"}}
            check(data.keys()=={"id"}|fields.get(name,set()) and type(data["id"]) is str,_GONE)
            if not s or not s.current() or data["id"]!=s.id or s.owner!=actor["id"] or s.version!=actor.get("_version",0):
                if name in ("talk_end","talk_status"):
                    return {"active":False}
                raise ValueError(_GONE)
            if name=="talk_status":
                return s.status()
            if name=="talk_end":
                s.close()
                return {"active":False}
            if name=="talk_access":
                check(type(data["desktop"]) is bool,_GONE)
                if data["desktop"]:
                    check(not s.turn.locked(),"Wait for the current answer before enabling desktop access.")
                else:
                    s.cancel(only_desktop=True)
                s.desktop = data["desktop"]
                return {"desktop":s.desktop}
            if name=="talk_turn":
                text = data["text"]
                check(type(text) is str and 0<len(text)<=500 and text.strip() and type(data["desktop"]) is bool
                      and all(c.isprintable() or c in "\r\n\t" for c in text),"Use a short spoken request.")
                text = text.strip()
                if _stop(text):
                    s.close()
                    return _reply("Conversation ended.",stopped=True)
            else:
                check(name=="talk_result" and type(data["job"]) is str,_GONE)
            check(s.turn.acquire(blocking=False),"Please wait for the current voice reply.")
    if name=="talk_start":
        try:
            s.watcher.start()
            check(s.armed.wait(4) and s.current() and not aborted.is_set(),
                  "Escape is unavailable. Close the other conversation and try again.")
            return {"id":s.id}
        except BaseException:
            s.close()
            raise
    def cancelled():
        return aborted.is_set() or not s.current()
    try:
        if name=="talk_result":
            with core.lock:
                result = s.result(data["job"])
        else:
            result = s.handle(actor,text,data["desktop"],cancelled)
        if not result.get("audio") and result["message"] and not cancelled():
            desktop_talk.speak(core,result,cancelled)
        with core.lock:
            check(not cancelled(),_GONE)
            project_spaces.require_current(core,actor,projects.OWNER,s.version)
            return result
    finally:
        s.turn.release()


async def respond(core,actor,request,name,data):
    aborted = threading.Event()
    closed = asyncio.create_task(request.receive())
    worker = asyncio.create_task(asyncio.to_thread(_run,core,actor,name,data,aborted))
    try:
        done,_ = await asyncio.wait((closed,worker),timeout=22,return_when=asyncio.FIRST_COMPLETED)
        check(worker in done and closed not in done,_GONE)
        return worker.result()
    finally:
        aborted.set()
        closed.cancel()
        worker.cancel()
        await asyncio.gather(closed,worker,return_exceptions=True)
