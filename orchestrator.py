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
import web_lookup
from vision_images import IMAGE_TYPES
FRAME_TYPES=frozenset({".png",".jpg",".jpeg",".webp"})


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
_FILLER = re.compile(r"^(?:(?:yeah|yep|yes|okay|ok|sure|alright|well|so|um|uh|actually|now)[,!. ]+){1,6}",re.I)
_WIKI = re.compile(
    r"^(?:(?:pull (?:me )?up|bring (?:me )?up|show|give|get|find|fetch|open|look up|search(?: for)?|"
    r"link(?: me)? to|send|summari[sz]e|read)(?: me)? )?(?:(?:a|an|the|its|that|this) )?"
    r"(?:(?:link|url) (?:for|to) (?:the )?)?wiki(?:pedia)?(?: (?:article|page|entry|link))?"
    r"(?: (?:about|for|on|of|regarding))?(?: (.*))?$",re.I)
_ON_WIKI = re.compile(r"^(?:look up|find|show me|search for|pull (?:me )?up|open) (.+?) (?:on|in|from) wiki(?:pedia)?$",re.I)
_REFERENCE = re.compile(r"(?:(?:it|this|that|them|the same thing|the same|that one|this one)|"
                        r"(?:this|that|the|the same|our) (?:subject|topic|one|article|research|information|same topic))",re.I)
_PAPER = re.compile(
    r"^(?:(?:i(?:'d like| (?:just )?(?:need|want))(?: (?:you )?to)? )?"
    r"(?:write|make|draft|prepare|put together|generate|create|finish|do|give|produce)(?: me)? |"
    r"i(?:'d like| (?:just )?(?:need|want)) )"
    r"(?:(?:a|an|the|this|that|my|me a) )?(?:(?:short|full|complete|college|school|academic|research|"
    r"(?:one|two|three|\d+)[ -](?:page|word)) ){0,4}(?:paper|essay)\b"
    r"(?=$| (?:for me|on|about|regarding|based on|using|from|with|without|in|that|we|please)\b)",re.I)
_RESEARCH_PAPER = re.compile(
    r"^(?:(?:do|conduct|find|get|perform|gather|pull up) )?(?:some |the )?research"
    r"(?: (?!and |then |to )(?:(?:on|about|into|for) )?(.{1,160}?))?[,.;]? (?:and (?:then )?|then |to )"
    r"(?:(?:pull up|open|use|launch) (?:(?:an?|the) )?(?:app(?:lication)?|word processor|(?:microsoft )?word)"
    r" (?:to |and (?:then )?)?)?((?:write|draft|prepare|create|make|put together) .+)$",re.I)
_PRIVATE_PAPER = re.compile(r"\b(?:private|secrets?|passcodes?|credentials?|passwords?|tokens?|api key|"
                            r"no (?:internet|web|search)|local only|(?:do not|don't|never|without) "
                            r"(?:use |go )?(?:the )?(?:web|internet|online|search\w*|brows\w*|research\w*))\b",re.I)


def _request(prompt):
    request=" ".join(prompt.replace("’","'").split())
    request=_LEAD.sub("",_FILLER.sub("",request,count=1),count=1).strip()
    # A correction to a tutoring answer may contain a complete writing request.
    correction=re.match(r"^(?:why[,? ]+)?i(?:'m| am) not trying to (?:learn|study)\b.{0,70}?\b(i (?:just )?(?:need|want) .+)$",request,re.I)
    if correction and _PAPER.match(correction[1].rstrip(" .?!")):
        return correction[1]
    return re.sub(r"^look (it|this|that) up\b",r"look up \1",request,flags=re.I)


def wiki_topic(request):
    """None means ordinary search. An empty topic needs a known public subject."""
    first=re.sub(r"^find (?:me )?", "show me ",request,flags=re.I)
    first=_subject(first).strip(" ,.!?")
    if re.match(r"^wiki(?:pedia)?\b(?! (?:article|page|entry|link|for|on|about)\b)",first,re.I):
        return None
    match=_ON_WIKI.fullmatch(first) or _WIKI.fullmatch(first)
    return (match[1] or "").strip() if match else None


def paper_topic(request):
    text=request.rstrip(" .?!")
    paper=_PAPER.match(text)
    if not paper:
        return None
    subject=re.search(r"\b(?:on|about|regarding|from|using) (.+)",text[paper.end():],re.I)
    return subject[1] if subject else ""


def research_paper(request):
    """Recognize a research and writing goal before any generic chat or search route."""
    # Dictation may put a sentence break between the subject and the research step.
    parts=re.split(r"[.!?] *|[,;]? +(?=(?:can|could|will|would) you )",request,1,flags=re.I)
    prefix=paper_topic(parts[0]) if len(parts)==2 and parts[1] else None
    match=_RESEARCH_PAPER.fullmatch(_request(parts[1]) if prefix is not None else request)
    if not match:
        return None
    topic=paper_topic(match[2])
    if topic is None:
        return None
    topic=(match[1] or prefix or topic).strip(" .,?!")
    return ("" if _REFERENCE.fullmatch(topic) else topic),match[2]


class MissingPaperTopic(ValueError):
    """Talk can collect the subject in the next user turn."""


def video_seconds(prompt,selection=None):
    """Use an explicit picker value or a single supported spoken/text duration."""
    if selection is not None:
        check(type(selection) is int and selection in (1,5,10),"Choose a preview, 5 seconds or 10 seconds.")
        return selection
    words={"one":1,"five":5,"ten":10}
    amounts=re.findall(r"\b(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty)"
                       r"[ -]?(?:seconds?|secs?|s)\b",prompt,re.I)
    if not amounts:
        return None
    values={words.get(item.lower(),int(item) if item.isdecimal() and len(item)<3 else 0) for item in amounts}
    check(len(values)==1 and values<={1,5,10},"Choose one video length. Say five seconds or ten seconds.")
    return values.pop()


def recent_frame(core,topic):
    """Stay in the selected Personal chat. Don't silently replace a lost or ambiguous photo."""
    if not topic:
        return []
    for row in core.many("""SELECT output,files,json_extract(context,'$.removedFrame') removed FROM jobs WHERE project='owner' AND topic=?
                            AND origin='desktop' AND state IN ('done','failed','review')
                            AND (output<>'' OR files<>'[]' OR json_extract(context,'$.removedFrame'))
                            ORDER BY created DESC,rowid DESC""",topic):
        output=row["output"]
        names=[name for name in json.loads(row["files"] or "[]") if Path(name).suffix.lower() in FRAME_TYPES]
        if output and Path(output).suffix.lower() in FRAME_TYPES:
            names=[output]
        if names:
            check(len(names)==1,"Choose which image to animate in First frame.")
            check(projects.can_read(core,names[0],projects.OWNER) and
                  any(f["name"]==names[0] for f in core.desk.listing()),
                  "The previous image is unavailable. Choose a first frame or attach it again.")
            return names
        check(not row["removed"],"The previous image was deleted. Choose a first frame or attach another image.")
    return []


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
    request = _request(prompt)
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
    if research_paper(request):
        return "docx",request
    wiki=wiki_topic(request)
    if wiki is not None:
        if files or _PERSONAL.search(wiki) or _LOCAL.search(wiki):
            return "chat",prompt
        return "web",request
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
    if re.match(r"^(?:animate|(?:turn|convert|make) .{1,90} into (?:a )?(?:(?:\d+|five|ten)[ -]seconds? )?(?:video|clip)|"
                r"(?:(?:do|make|create|generate|render|i want|i need) (?:me )?(?:an? )?)?"
                r"(?:(?:\d+|five|ten)[ -]seconds? )?image[ -]to[ -]video|"
                r"(?:use|take) (?:this|that|the|my) (?:image|picture|photo) .{0,60}(?:video|clip)|"
                r"make (?:it|this|that|(?:the|this|that) (?:image|picture|photo)) move)\b",lowered):
        return "animate",request
    if paper_topic(request) is not None:
        return "docx",request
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
            if files or re.search(r"\b(?:from|of|using|with|out of) (?:(?:this|that|my|the|an?|the last|the previous) (?:image|photo|picture|still)|it|this|that)\b",lowered):
                return "animate",request
            return "video",request
        if (re.match(r"^(?:draw|paint)\b",subject) or re.search(r"\b(?:image|illustration|picture|photo|painting|portrait|poster|wallpaper|logo)\b",subject)) and not re.search(r"\b(?:prompt|instructions|code|description|ideas?|tutorial)\b",subject):
            return "image",request
    if re.match(r"^(?:save|create|edit|update|write|make|rename|move|organize)\b",lowered) and _SOURCE.search(request):
        return "agent",prompt
    if re.match(r"^(?:what|which|describe|analy[sz]e|identify|explain|read|review|inspect|look at)\b",lowered) and re.search(
            r"\b(?:this|that|the|my|last|previous|attached) (?:image|photo|picture|screenshot)\b",lowered):
        return "image-question",prompt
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
    if kind=="animate" and topic:
        recent=recent_frame(core,topic)
        if recent:
            return recent
    elif topic:
        for row in core.many("""SELECT output,files FROM jobs WHERE topic=? AND project='owner'
                                AND state='done' ORDER BY created DESC LIMIT 8""",topic):
            for source in [row["output"],*json.loads(row["files"] or "[]")]:
                if source in names and re.search(r"\b(this|that|it|previous|last|the image|the file)\b",prompt,re.I):
                    return [source]
    if kind=="file":
        check(False,"Which file should I use? Name a file in Relay Files or attach it here.")
    check(not re.search(r"\b(?:(?:this|that|previous|last|my|the) (?:photo|picture|image|file)|(?:animate|turn|from|using|make) (?:it|this|that)\b)",prompt,re.I),
          "Name the image in Relay Files, or describe the first frame.")
    return []


def _previous_search(core,actor,topic,anchor):
    """Only the latest completed, same-owner public lookup can supply an implicit subject."""
    if not topic or anchor=="":
        return None
    row=core.one("""SELECT id,actor,origin,project,state,context FROM jobs WHERE topic=?
                    ORDER BY created DESC,rowid DESC LIMIT 1""",topic)
    if (not row or row["actor"]!=actor or row["project"]!=projects.OWNER or row["origin"]!="desktop"
            or row["state"]!="done" or (anchor is not None and row["id"]!=anchor)):
        return None
    meta=json.loads(row["context"])
    if meta.get("webQuery") and meta.get("webEvidence"):
        return row["id"],web_lookup._topic(research_topic(meta["webQuery"]))


def source_links(meta):
    """Display links come only from the worker. Never parse URLs from model prose."""
    return [dict(title=item["title"],url=item["url"]) for item in meta.get("webEvidence",[])
            if item.get("url") and web_lookup._link(item["url"])==item["url"]]


def submit(core,session,data,*,anchor=None):
    with core.lock:
        return _submit(core,session,data,anchor)


def _submit(core,session,data,anchor):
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
    topic = d.get("topic","")
    check(isinstance(topic,str),"Invalid chat.")
    previous=_previous_search(core,session["id"],topic,anchor) if not d.get("files") else None
    if kind!="chat":
        d.pop("assistantProfile",None)
    search = False
    article = False
    research_from = ""
    combined=research_paper(request) if kind=="docx" else None
    if combined:
        subject,_=combined
        check(not d.get("files") and not _PRIVATE_PAPER.search(request),
              "Give me a public research topic separately, or ask for a paper without web research.")
        if not subject and not previous:
            raise MissingPaperTopic("What public topic should I research for the paper?")
        if subject:
            search="Research "+research_topic(subject)
        else:
            research_from=previous[0]
    elif kind=="web":
        wiki=wiki_topic(request)
        article=wiki is not None
        query=wiki if article else research_topic(request)
        if not query or _REFERENCE.fullmatch(web_lookup._topic(query)):
            check(previous,"What public topic should I look up? Please name it.")
            query=previous[1]
        search=research_topic(query)
        parts=_THEN.split(request,maxsplit=1)
        if len(parts)==2:
            destination,_=route(parts[1])
            if destination in ("docx","xlsx","pptx"):
                kind=destination
    elif kind=="file" and previous and re.fullmatch(r"(?:summari[sz]e|explain|review) (?:it|this|that|the article)[.!?]?",_request(request),re.I):
        kind="chat"
        research_from=previous[0]
    paper=paper_topic(_THEN.split(request)[-1]) if kind=="docx" else None
    if paper is not None and not (search or research_from or d.get("files")):
        if not paper or _REFERENCE.fullmatch(paper):
            if not previous:
                raise MissingPaperTopic("What should the paper be about?")
            research_from=previous[0]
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
    if kind=="image-question" and not d.get("files"):
        d["files"]=recent_frame(core,topic)
        check(d["files"],"Attach the image or select it in First frame.")
    if kind in ("docx","xlsx","pptx") and not search and (
            _FILE.match(request) or re.search(r"\b(?:this|that|my|last|previous) (?:file|document|spreadsheet|attachment)\b|\.(?:pdf|docx|xlsx|pptx|txt|csv|md)\b",request,re.I)):
        source_kind="file"
    if not (source_kind=="animate" and d.get("generateFrame") is True):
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
    return core.submit(d,session,search=search,routed_key=routed_key,article=article,
                       paper=paper is not None,research_from=research_from)
