"""Personal PC voice controls. Only a signed-in, direct request may change settings."""
import asyncio
import base64
import json
import os
from threading import Event

from desk import check
import learning
import local_speech
import neural_voice
import preferences
import project_spaces
import projects
import relay_commands


_SPEEDS = [.85,1,1.15]
_KEY = "personal_voice"
_PREVIEW = "Hey, I'm Relay. Would you like the short version, or should we go through it together?"
_DENIED = "Change voice settings in Personal on this PC."


def _windows():
    if os.name=="nt":
        import winreg
        for name in ("David","Zira","Mark"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                       r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens\MSTTS_V110_enUS_"+name+"M"):
                    yield name
            except OSError:
                pass


def settings(core):
    voices=[]
    if not core.offline and neural_voice.available():
        british=neural_voice.british_available()
        for key in neural_voice.SPEAKERS:
            if key in neural_voice.BRITISH and not british:
                continue
            region="UK" if key in neural_voice.BRITISH else "US"
            voices.append(dict(name=key.title(),id=key,description=f"Natural · {region} English"))
    voices.extend(dict(name=n,id=n.lower(),description="Windows · US English") for n in _windows())
    if not voices:
        voices.append(dict(name="David",id="david",description="Windows · US English"))
    try:
        saved=json.loads(core.pref(_KEY) or "{}")
    except (TypeError,ValueError):
        saved={}
    if not isinstance(saved,dict):
        saved={}
    speed=saved.get("speed")
    voice=saved.get("voice")
    return dict(voice=voice if voice in [v["id"] for v in voices] else voices[0]["id"],
                speed=speed if type(speed) in (int,float) and speed in _SPEEDS else 1,
                spoken=saved.get("spoken") is not False,voices=voices,speeds=list(_SPEEDS))


def _authorized(core,actor):
    check(not core.offline and actor and not core.stopping.is_set() and
          projects.workspace(True,actor)==projects.OWNER,_DENIED)
    project_spaces.require_current(core,actor,projects.OWNER,actor.get("_version",0))


def change(core,actor,data):
    with core.lock:
        _authorized(core,actor)
        current=settings(core)
        check(type(data) is dict and data and data.keys()<={"voice","speed","spoken"},
              "Choose a voice, speed or spoken replies.")
        if "voice" in data:
            check(data["voice"] in [v["id"] for v in current["voices"]],"Choose an available voice.")
        if "speed" in data:
            check(type(data["speed"]) in (int,float) and data["speed"] in _SPEEDS,
                  "Choose one of the available speeds.")
        if "spoken" in data:
            check(type(data["spoken"]) is bool,"Choose spoken or text-only replies.")
        current.update(data)
        core.persist(_KEY,json.dumps({k:current[k] for k in ("voice","speed","spoken")}))
        return current


def recognize(core,text):
    return relay_commands.parse(text,settings(core)["voices"])


_SITE_TIP = "Say “Open Firefox and go to” followed by the site address."
_ANSWERS = {
    "overview": "I can research public topics, analyze files, draft Office documents and ask a local reasoning model for help. "
                "I can use desktop controls with permission and make images or videos with ComfyUI set up.",
    "web": "I can search the public web, read public pages and show sources. "
           "Try “Research black holes.” I can do that without controlling your desktop.",
    "google": "I can search Google in a supported browser. Try “Search Google for black holes.”",
    "website": "I can open a website in a new tab. " + _SITE_TIP,
    "browser_enter": "I won’t press Enter in a field I can’t verify. I can open a new tab directly. " + _SITE_TIP,
    "desktop": "I can check the screen, open apps and click buttons I can verify. Try “What’s on my screen?” or “Open Firefox.”",
    "media": "With a local ComfyUI setup, I can generate images and short videos or animate a picture. "
             "Try “Create an image of a lighthouse.”",
    "documents": "I can draft Word documents, Excel spreadsheets and PowerPoint slides. "
                 "Try “Write a paper about black holes.” Saving a copy may need your approval.",
    "files": "I can read and summarize supported files you share, including PDFs and spreadsheets. "
             "Attach one in Chat and tell me what to check.",
    "handoff": "I can pass public research to a local reasoning model for writing or analysis. "
               "If it’s unavailable, I use the current model. "
               "Try “Research Saturn and write a Word document” or “Think deeply about the trade-offs.”",
}


def _capability_answer(category, desktop_allowed):
    message = _ANSWERS[category]
    if category not in ("overview", "desktop", "google", "website", "browser_enter"):
        return message
    if desktop_allowed is True:
        return message + " Desktop actions are enabled for this turn."
    if desktop_allowed is False:
        return message + " Desktop actions are off for this turn. Check Talk settings to allow them."
    return message if category == "overview" else message + " Desktop permission is required."


def command(core,actor,text,*,desktop_allowed=None):
    """Apply a supported setting or explain Relay's controls and capabilities."""
    with core.lock:
        _authorized(core,actor)
        current=settings(core)
        choices=current["voices"]
        intent=relay_commands.parse(text,choices)
        if not intent:
            return None
        action,value=intent
        index=next(i for i,item in enumerate(choices) if item["id"]==current["voice"])
        if action=="capability":
            message=_capability_answer(value, desktop_allowed)
        elif action=="improvement":
            message=learning.improvement_reply(core,actor,projects.OWNER,actor.get("_version",0))
        elif action=="help":
            message=("I can change my voice, speaking speed, spoken replies and answer length. "
                     "Try “List voices” or “Keep your answers short.” For suggestions, ask "
                     "“How can you improve yourself?” Review and approve supported code changes in Memory. "
                     "Other changes need a Relay update.")
        elif action=="list":
            message=("My current voice is "+choices[index]["name"]+". You can choose "
                     +", ".join(v["name"] for v in choices)+".")
        elif action=="style":
            before=preferences.get(core,projects.OWNER)
            updates={k:before[k] for k in ("version","profile","tone","style")}
            length={"short":"brief","normal":"auto","detailed":"detailed"}[value]
            preferences.dispatch(core,actor,projects.OWNER,dict(updates,op="save",length=length))
            message={"brief":"I'll keep my replies short.","detailed":"I'll include more detail in my answers.",
                     "auto":"I'll match the length of my replies to the question."}[length]
        elif action=="spoken":
            current=change(core,actor,dict(spoken=value))
            message="Spoken replies are back on." if value else "Text only. You can still talk to me."
        elif action=="speed":
            position=_SPEEDS.index(current["speed"])
            new=1 if value=="normal" else min(2,max(0,position+(1 if value=="faster" else -1)))
            current=change(core,actor,dict(speed=_SPEEDS[new]))
            message=("I'm set to the slower speed.","I'm at normal speed.","I'm set to the faster speed.")[new]
        else:
            check(action in ("reset","next","voice"),"Unsupported setting.")
            if action=="reset":
                current=change(core,actor,dict(voice=choices[0]["id"],speed=1))
            else:
                if action=="next":
                    value=choices[(index+1)%len(choices)]["id"]
                current=change(core,actor,dict(voice=value))
            selected=next(item["name"] for item in choices if item["id"]==current["voice"])
            message="My voice is set to "+selected+"."
        return dict(message=message,voiceSettings=current,paused=False,stopped=False)


def audio(core,text,cancelled,*,explicit=False):
    """Mute automatic replies only. A preview and Read aloud always need a user click."""
    selected=settings(core)
    if not explicit and not selected["spoken"]:
        return None
    def stopped():
        return cancelled() or (not explicit and not settings(core)["spoken"])
    return local_speech.synthesize(text,voice=selected["voice"],speed=selected["speed"],cancelled=stopped)


async def preview(core,actor,request,data):
    check(data=={},"Preview uses a built-in sentence.")
    aborted=Event()
    def generate():
        with core.lock:
            _authorized(core,actor)
            before=settings(core)
        result=audio(core,_PREVIEW,lambda:aborted.is_set() or core.stopping.is_set(),explicit=True)
        with core.lock:
            _authorized(core,actor)
            check(not aborted.is_set() and settings(core)==before and type(result) is bytes
                  and 44<len(result)<=local_speech.MAX_PCM+44,"Voice changed. Try Preview again.")
        return dict(audio=base64.b64encode(result).decode("ascii"))
    closed=asyncio.create_task(request.receive())
    worker=asyncio.create_task(asyncio.to_thread(generate))
    try:
        done,_=await asyncio.wait((closed,worker),timeout=18,return_when=asyncio.FIRST_COMPLETED)
        check(worker in done and closed not in done,"Preview stopped.")
        return worker.result()
    finally:
        aborted.set()
        closed.cancel()
        worker.cancel()
        await asyncio.gather(closed,worker,return_exceptions=True)
