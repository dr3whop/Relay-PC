"""Resolve literal requests into Relay capabilities without granting new access."""
import json
import re
import secrets
from pathlib import Path
from desk import check
import projects
import project_spaces
import document_operations
import voice_settings
from vision_images import IMAGE_TYPES


_LEAD = re.compile(r"^(?:hey[, ]+)?(?:relay[, ]+)?(?:(?:could|can|would|will) you |i (?:want|need) you to |please )*(?:go ahead and )?",re.I)
_CREATE = re.compile(r"^(?:make|create|generate|design|draw|produce|render|build|paint|give|write|prepare|draft|put together|i want|i need|turn|convert|export|save|put)\b",re.I)
_WEB = re.compile(r"^(?:search (?:the (?:web|internet)|online|google|bing)|google|look up|research|find (?:me )?(?:online|on the web)|browse the web|check online|find (?:me )?(?:the )?latest)\b",re.I)
_DESKTOP = re.compile(r"^(?:open|launch|start|switch (?:back )?to|bring up|focus|click|double.click|scroll|type|press|navigate to|visit|go to|close (?:the )?(?:tab|window|app)|play 2048|use (?:firefox|chrome|edge))\b",re.I)
_GUIDE = re.compile(r"^(?:what(?:'s| is| do you see) (?:(?:currently|visible|open) )?on (?:my |the )?(?:screen|desktop)|(?:read|describe|look at|check) (?:my |the )?(?:screen|desktop)|show me where to click)\b",re.I)
_FILE = re.compile(r"^(?:open|read|summarize|analyse|analyze|inspect|review|explain|compare|extract|check|look at|calculate|edit|update|change)\b",re.I)
_SOURCE = re.compile(r"\b(?:files?|document|attachment|workbook|spreadsheet|csv|pdf|xlsx|docx|pptx|png|jpg|jpeg|txt|json|md|tsv|log)\b",re.I)
_OUTPUT = re.compile(r"\b(?P<pptx>slides?|powerpoint|slide deck|presentation|pptx)\b|\b(?P<xlsx>excel|workbook|spreadsheet|xlsx)\b|\b(?P<docx>word document|word doc|docx|in word)\b",re.I)
_THEN = re.compile(r"(?:[,.;]\s*|\s+)(?:and\s+)?(?:then\s+)?(?=(?:make|create|give|write|produce|build|generate|prepare|draft|turn|convert|export|save|put)\s)",re.I)
_LOCAL = re.compile(r"\b(?:my (?:files?|documents?|notes?|account|password|email|inbox)|this (?:file|attachment|document)|the attached|(?:last|previous) (?:chat|conversation))\b|\.(?:pdf|docx|xlsx|pptx|csv|txt|jpg|png)\b",re.I)
_PERSONAL = re.compile(r"\b(?:i|my|our|we|mine|us here|you (?:said|told)|clipboard|inbox|calendar appointment|contact list|chat history|this (?:conversation|screen|desktop|computer|chat)|on screen|offline|attached|attachments?|files?|folders?|directories|saved|invoice|payroll)\b",re.I)
_ADVICE = re.compile(r"^(?:don't|do not|never|how (?:do|can|would)|what if|pretend|imagine|explain how|start (?:with|by explaining)|open[- ]source|type of|press release)\b",re.I)
_WRITING = re.compile(r"\b(?:script|description|instructions|review|list|story|summary|paper|poem|article|tutorial|outline|explanation|essay|email|letter|caption|tips|blog post|code|game|prompt|ideas?|plan|report|comparison|recommendations?)\b",re.I)


def _subject(prompt):
    first = _THEN.split(prompt,maxsplit=1)[0].strip(" ,.;")
    first = re.split(r"[,;]?\s+(?:and |then )?(?:summarize|summarise|explain|tell me|give me|include|cite|compare (?:it|them) (?:to|with))\b", first,1,flags=re.I)[0]
    return re.sub(r"^find (?!(?:me )?(?:the )?(?:latest|sources)\b)(?:me )?","", first,flags=re.I)


def research_topic(prompt):
    """Send just the public subject, never the following steps or conversation."""
    first=_subject(prompt)
    check(first and not (_LOCAL.search(first) or _PERSONAL.search(first)),
          "Give me a short public topic to search without personal files or chat references.")
    return first


def route(prompt, files=()):
    """Only user words are eligible. Never route a model response or a web snippet."""
    request = _LEAD.sub("", " ".join(prompt.replace("’","'").split()),count=1).strip()
    lowered = request.casefold()
    if not request or _ADVICE.match(request):
        return "chat",prompt
    explicit = re.match(r"^(?:on (?:my |the )?(?:pc|desktop|computer)|desktop(?: task)?|use my (?:pc|desktop|computer) to)[,: ]+(.+)",request,re.I)
    if explicit:
        command=_LEAD.sub("",explicit[1],count=1).strip()
        if _ADVICE.match(command):
            return "chat",prompt
        if _GUIDE.match(command) or re.match(r"^(?:what|where|why|how|describe|read|show me)\b",command,re.I):
            return "guide",command
        return "desktop",command
    if _GUIDE.match(request):
        return "guide",request
    if _WEB.match(request) and not (_PERSONAL.search(_subject(request)) or _LOCAL.search(_subject(request))):
        return "web",request
    if re.match(r"^(?:find|locate|search for)\b",lowered):
        if re.search(r"\S+\.(?:png|jpg|jpeg|webp|csv|xlsx|docx|pptx|txt|md|pdf)\b",request,re.I):
            return "file",prompt
        if _LOCAL.search(request) or re.search(r"\b(?:folder|directory|saved|(?:in|on) (?:my|this|the) (?:pc|computer|desktop|folder|drive))\b",lowered):
            return "agent",prompt
        if not files and not _SOURCE.search(request) and not _PERSONAL.search(request):
            return "web",request
    if re.match(r"^(?:write|draft|give|create|make|generate|prepare)\b",lowered) and re.search(
            r"\b(?:script|prompt|instructions|code|description|ideas?|tutorial|outline|plan) (?:for|to|about|of)\b|\b(?:video|movie|image|animation) (?:script|prompt|ideas?|tutorial|description|outline)\b",lowered):
        return "chat",prompt
    if re.match(r"^(?:animate|turn .{1,90} into (?:a )?(?:video|clip)|image.to.video)\b",lowered):
        return "animate",request
    if _CREATE.match(request) or (_FILE.match(request) and _THEN.search(request)):
        subject = lowered[:110]
        deliverable=_THEN.split(lowered)[-1].split(" into ")[-1]
        output = _OUTPUT.search(deliverable)
        if output and output.start()<100 and not re.search(
                r"\b(?:image|video|photo|picture|illustration|logo|animation|story|tutorial|article) (?:of|about|for|showing)\b",deliverable[:output.start()]):
            return output.lastgroup,prompt
        media=re.search(r"\b(?:video|movie|animation|motion clip|image|illustration|picture|photo|painting|portrait|poster|wallpaper|logo)\b",subject)
        if media and (_WRITING.search(subject[:media.start()]) or
                      re.match(r" (?:games?|reviews?|editors?|players?|files? list|analysis|templates?|links?)\b",subject[media.end():])):
            return "chat",prompt
        if media and media[0] in ("video","movie","animation","motion clip"):
            if files or re.search(r"\b(?:from|of|using) (?:this|that|my|the|an?) (?:image|photo|picture|still)\b",lowered):
                return "animate",request
            return "video",request
        if (re.match(r"^(?:draw|paint)\b",subject) or re.search(r"\b(?:image|illustration|picture|photo|painting|portrait|poster|wallpaper|logo)\b",subject)) and not re.search(r"\b(?:prompt|instructions|code|description|ideas?|tutorial)\b",subject):
            return "image",request
    if re.match(r"^(?:save|create|edit|update|write|make|rename|move|organize)\b",lowered) and _SOURCE.search(request):
        return "agent",prompt
    if _FILE.match(request) and (files or _SOURCE.search(request) or re.search(r"\b(?:it|this|that|the last one)\b",lowered)):
        return "file",prompt
    if _DESKTOP.match(request):
        return "desktop",request
    if not files and not (_LOCAL.search(request) or _PERSONAL.search(request)) and re.search(
            r"\b(?:search the web|look (?:this |it )?up online|find (?:me )?sources|latest news|current (?:price|weather|news|score)|(?:what|who|when|where|which)\b.{0,70}\b(?:the latest|currently|as of today|right now|this week))\b",lowered):
        return "web",request
    return "chat",prompt


def launch(core,session,prompt,guide=False,topic="",routed_key=None):
    """Consume a new Live ticket for the explicitly granted action only."""
    version = session.get("_version",0)
    with core.lock:
        project_spaces.require_current(core,session,projects.OWNER,version)
        token = core.desktop.one_shot(session["id"],version)
        try:
            return core.submit(dict(prompt=prompt,topic=topic,mode="desktop",window=token,
                         desktopAuto="live",desktopScope="entire",desktopLive=True,
                         desktopGuide=guide,desktopEpoch=core.desktop_epoch),session,routed_key=routed_key)
        finally:
            core.desktop.choices.pop(token,None)


def source_files(core,topic,prompt,kind,supplied):
    if supplied or kind not in ("file","animate"):
        return supplied
    names = [item["name"] for item in core.desk.listing()
             if (kind!="animate" or Path(item["name"]).suffix.lower() in IMAGE_TYPES)
             and projects.can_read(core,item["name"],projects.OWNER)]
    matches = [name for name in names if re.search(r"(?<![\w.\-])"+re.escape(name)+r"(?![\w\-])",prompt,re.I)]
    if matches:
        check(len(matches)<=4 and (kind!="animate" or len(matches)==1),"Specify which Relay file to use.")
        return matches
    check(not re.search(r"\S+\.(?:png|jpg|jpeg|webp|csv|xlsx|docx|pptx|txt|md|pdf)\b",prompt,re.I),
          "I couldn't find that file in Relay Files. Check its name or attach it.")
    if topic:
        for row in core.many("""SELECT output,files FROM jobs WHERE topic=? AND project='owner'
                                AND state='done' ORDER BY created DESC LIMIT 8""",topic):
            for source in [row["output"],*json.loads(row["files"] or "[]")]:
                if source in names and re.search(r"\b(this|that|it|previous|last|the image|the file)\b",prompt,re.I):
                    return [source]
    if kind=="file":
        check(False,"Which file should I use? Name a file in Relay Files or attach it here.")
    check(not re.search(r"\b(?:(?:this|that|previous|last|my) (?:photo|picture|image|file)|animate (?:it|this|that)\b)",prompt,re.I),
          "Name the image in Relay Files, or describe the first frame.")
    return []


def submit(core,session,data):
    """Chat entry point. Explicit modes, non-personal profiles and file scopes stay intact."""
    check(session and not core.offline and data.get("mode","chat")=="chat"
          and data.get("autoRoute") is True and type(data.get("allowDesktopOnce",False)) is bool
          and projects.workspace(True,session)==projects.OWNER,"Use the PC Personal prompt.")
    project_spaces.require_current(core,session,projects.OWNER,session.get("_version",0))
    d = dict(data)
    d.pop("autoRoute")
    consent = d.pop("allowDesktopOnce",False)
    epoch = d.pop("allowDesktopEpoch",None)
    check(not consent or epoch==core.desktop_epoch,"Relay restarted. Repeat the desktop request.")
    prompt = d.get("prompt")
    check(isinstance(prompt,str) and 0<len(prompt.strip())<=12000,"Enter a request.")
    check(not any(k in d for k in ("desktopAuto","desktopRemember","desktopLive","desktopEpoch","desktopScope","window")),
          "Use the original desktop controls for a selected target.")
    if any(d.get(k) for k in ("branch","targets","links","due","option","saveCopy")):
        return core.submit(d,session)
    # Fingerprint the original intent, before one-shot tokens, file resolution
    # or changing grant settings. A lost ack must not replay a completed action.
    routed_key=projects.request_key(dict(d,autoRoute=True))
    if routed_key[0]:
        previous=core.one("SELECT id,topic,request_hash,project FROM jobs WHERE actor=? AND request_id=?",
                          session["id"],routed_key[0])
        if previous:
            check(previous.pop("project")==projects.OWNER and previous.pop("request_hash")==routed_key[1],
                  "This request ID belongs to a different task.")
            return previous
    if not d.get("files") and voice_settings.recognize(core,prompt):
        d.pop("assistantProfile",None)
        return core.submit(d,session,routed_key=routed_key,setting=True)
    kind,request = route(prompt,d.get("files"))
    if kind!="chat":
        d.pop("assistantProfile",None)
    search = False
    if kind=="web":
        search=research_topic(request)
        parts=_THEN.split(request,maxsplit=1)
        if len(parts)==2:
            destination,_=route(parts[1])
            if destination in ("docx","xlsx","pptx"):
                kind=destination
    topic = d.get("topic","")
    check(isinstance(topic,str),"Invalid chat.")
    if kind in ("desktop","guide"):
        check(not d.get("files"),"Describe how to use the attachment in Chat first.")
        with core.lock:
            access = core.desktop.grants.get((session["id"],topic))
            if access and kind=="desktop":
                return core.submit(dict(mode="desktop",prompt=request,topic=topic,window=access.token,
                                        desktopAuto="continue",desktopScope=access.scope),session,routed_key=routed_key)
            if access and kind=="guide":
                check(access.entire,"Use a new chat to inspect the whole screen outside the selected window.")
                return launch(core,session,request,True,topic,routed_key)
            if not consent:
                return {"needsDesktop":True}
            return launch(core,session,request,kind=="guide",topic,routed_key)
    source_kind=kind
    if kind in ("docx","xlsx","pptx") and not search and (
            _FILE.match(request) or re.search(r"\b(?:this|that|my|last|previous) (?:file|document|spreadsheet|attachment)\b|\.(?:pdf|docx|xlsx|pptx|txt|csv|md)\b",request,re.I)):
        source_kind="file"
    d["files"] = source_files(core,topic,prompt,source_kind,d.get("files",[]))
    if kind in ("image","video","animate","agent","docx","pptx","xlsx"):
        if kind!="agent":
            d.pop("draft",None)
        d["mode"] = kind
        if kind in document_operations.FORMATS:
            draft=re.search(r"\b(?:draft|preview only|don't save|do not save|without saving)\b",prompt,re.I)
            d["saveCopy"]=not draft and document_operations.enabled(core)
            if d["saveCopy"] and not routed_key[0]:
                d["requestId"]=secrets.token_hex(16)
                routed_key=projects.request_key(d)
        if kind in ("image","video","animate"):
            d.update(mode="comfy",option="auto-"+kind)
    return core.submit(d,session,search=search,routed_key=routed_key)
