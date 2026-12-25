"""Select a resident coding model or borrow a local reasoning model for one job."""
from contextlib import contextmanager
from http.client import HTTPException
import json
import os
import re
import time

import comfy_runtime
import relay_commands
from desk import check
from model import Stopped


# A spoken size is only a preference for a role. Never turn it into a model ID.
_MODEL = (r"(?:the |a |your )?(?:(?:strongest|stronger|best|larger|bigger|reasoning|advanced) (?:local )?model"
          r"|(?:qwen[- ]?(?:4|3\.5) )?35 ?b(?: model)?)")
_HAND = r"(?:hand (?:this|it|that) (?:off )?to|hand off (?:this|it|that) to|pass (?:this|it|that) to)"
_CLAUSE = r"(?:^|[.,;:!?] *|\b(?:and|then|please|also|(?:can|could|would|will) you|i (?:need|want) you to) )"
_EXPLICIT = re.compile(_CLAUSE + r"(?:think (?:deeply|hard)|(?:use|switch to|ask|" + _HAND + r") " + _MODEL +
                       r"|reason (?:carefully|through|step by step)|(?:(?:do|give me) )?(?:a )?deep (?:analysis|research|dive))\b")
PREVIOUS_QUESTION = re.compile(
    r"(?:" + _HAND + " " + _MODEL + r"|(?:use|ask|switch to) " + _MODEL +
    r"(?:(?: for| to (?:answer|review|solve|reconsider)) (?:it|that|this|my (?:last|previous) question))?)"
    r"(?:,? (?:please|for me))?[.?!]*", re.I)
SWITCH = re.compile(r"switch to " + _MODEL + r"\b",re.I)
_DEEP_REQUEST = re.compile(
    r"^(?:i(?: (?:just )?(?:want|need)|(?:'d| would) like)(?: (?:you )?to)? |(?:can|could|would|will) you |please )?"
    r"(?:(?:do|conduct|perform|run|give me) )?(?:some |a )?deep (?:web )?research\b")
_NO_HANDOFF = re.compile(
    r"\b(?:do not|don't|never|without|avoid|no) (?:[\w-]+ ){0,7}(?:35 ?b|models?|hand[ -]?offs?|delegat\w*|hand(?:ing)? (?:it |that |this )?off)\b"
    r"|\b(?:do not|don't|never|without|avoid|no) switch(?:ing)?(?=$|[.,;:!?])"
    r"|\b(?:stay (?:on|with)|stick (?:to|with)|keep using|only use|keep it on) (?:the |this |your )?(?:current |same |chat )?model\b"
    r"|\b(?:stay (?:on|with)|stick (?:to|with)|keep it on|(?<!don't )(?<!not )use) (?:only )?(?:the )?(?:qwen[- ]?3\.5 )?9 ?b\b")
# Ignore verbs inside quotes and filenames such as test.txt when counting steps.
_LITERAL = re.compile(r"""(?<!\w)'[^']*'(?!\w)|"[^"]*"|“[^”]*”|`[^`]*`|(?<![\w-])[\w-]+\.[a-z]\w{0,7}\b""")
_COMPLEX = re.compile(
    _CLAUSE + r"(?:debug|troubleshoot|diagnose|analy[sz]e why|optimi[sz]e|refactor|architect|prove|derive|compare and contrast)\b"
    r"|\b(?:root cause|trade[- ]?offs?|cost[- ]benefit|multi[- ]step|in[- ]depth|detailed (?:\w+ ){0,2}(?:plan|analysis|report)|"
    r"research paper|literature review|business plan|risk assessment|system design|logic puzzle|break[- ]even|"
    r"pros and cons|step[- ]by[- ]step (?:solution|plan))\b")
_ACTION = re.compile(_CLAUSE + r"(compare|contrast|explain|analy[sz]e|research|synthesi[sz]e|evaluate|justify|recommend|"
                     r"calculate|forecast|design|build|implement|write|draft|create|test|verify|plan|solve|review)\b")
_DECISION = re.compile(r"\b(?:choose|pick|recommend(?:ation)?|decide|weigh|best fit|which (?:is|one|option)|"
                       r"compare|comparison|contrast|evaluate|synthesi[sz]e)\b")
_CRITERIA = re.compile(r"\b(?:constraints?|criteria|budget|deadline|costs?|risks?|benefits?|strengths?|weaknesses|"
                       r"(?:dis)?advantages?|in terms of|based on|given|across)\b")
_QUESTION_PART = re.compile(
    r"(?:^|\?\s+|\band\s+)(?:\d+[.)] )?(?:and )?"
    r"(?:what|which|how|why|when|where|who|can|could|should|would)\b")
_ERRORS=(OSError,HTTPException,ValueError,TypeError,KeyError,RecursionError)


def _normalized(prompt):
    return " ".join(prompt.casefold().replace("’", "'").replace("‘", "'").split())


def declined(prompt):
    """Honor the same opt-outs before any route asks for a different model."""
    return bool(_NO_HANDOFF.search(_normalized(prompt)))


def reason(prompt, mode="chat", count=0, *, research=False, local=False):
    """Use the requested work and resolved inputs, never the contents of a file or page."""
    office = mode in ("docx", "pptx", "xlsx")
    if not office and mode not in ("chat", "agent"):
        return ""
    if (not local and declined(prompt)) or relay_commands.capability(prompt):
        return ""
    text = _LITERAL.sub(" ", _normalized(prompt))
    if _EXPLICIT.search(text) or (research and _DEEP_REQUEST.match(text)):
        return "Requested reasoning model"
    if office and research:
        return "Research and document synthesis"
    if _COMPLEX.search(text) and not re.match(
            r"(?:define|explain what|give me an example of|what does|what(?:'s| is) (?:a|an))\b", text):
        return "Detailed reasoning"
    if _DECISION.search(text) and (research or count or office or _CRITERIA.search(text)):
        return "Comparison and decision"
    if (re.search(r"\b(?:cheaper|more expensive|better (?:deal|value)|costs? (?:more|less)|how much (?:more|less))\b",text)
            and len(re.findall(r"\$\s*\d+|\b\d+(?:\.\d+)? dollars?\b",text))>=2):
        return "Price comparison"
    if (re.search(r"\b(?:minimi[sz]\w*|maximi[sz]\w*|lowest|cheapest|fewest|minimum|maximum)\b", text)
            and (re.search(r"\b(?:under|within|at most|at least|subject to|given|budget|deadline)\b", text)
                 or len(re.findall(r"\b\d+(?:\.\d+)?\b", text)) >= 3)):
        return "Constrained optimization"
    if (re.search(r"\b(?:order|arrange\w*|schedul\w*|sequence)\b", text)
            and len(re.findall(r"\b(?:before|after|precede\w*|requires?|depends on|must)\b", text)) >= 2):
        return "Ordering constraints"
    actions = set(_ACTION.findall(text))
    if actions - {"create", "write", "draft"} and (len(actions) >= 2 or len(text) > 550 or count >= 2):
        return "Multi-step analysis"
    if "?" in text and len(_QUESTION_PART.findall(text)) >= 2:
        return "Multi-part question"
    if re.search(r"\b(?:write|implement|build|design|create)\b.{0,65}\b(?:code|program|script|algorithm|application|function)\b",text):
        return "Programming task"
    if office and re.search(r"\b(?:\d{3,4} words?|(?:[2-9]|two|three|four|five)[ -]pages?|comprehensive)\b",text):
        return "Long document"
    return ""


def _request(studio,path,payload=None,timeout=6,cancelled=None):
    conn,response=studio.http("/api/v1/models"+path,payload,timeout=timeout,cancelled=cancelled)
    try:
        data=json.loads(response.read(2_000_000))
        check(type(data) is dict,"Invalid LM Studio response.")
        return data
    finally:
        conn.close()
        if cancelled is not None:
            studio.active=None


def _id(name):
    return type(name) is str and 0<len(name)<=256 and name.strip()==name and name.isprintable() and "://" not in name


def _instances(row):
    loaded=row.get("loaded_instances",[])
    check(isinstance(loaded,list) and all(isinstance(item,dict) and _id(item.get("id")) for item in loaded),
          "Invalid LM Studio instance list.")
    return [item["id"] for item in loaded]


def _local_model(row):
    return (isinstance(row,dict) and row.get("type")=="llm" and row.get("format")=="gguf"
            and _id(row.get("key")))


def reasoning_models(studio):
    """Include downloaded keys and loaded aliases accepted by the native handoff."""
    if getattr(studio,"offline",False) is not True and hasattr(studio,"http"):
        try:
            rows=_request(studio,"")["models"]
            check(isinstance(rows,list),"Invalid LM Studio catalog.")
            return {name for row in rows if _local_model(row) for name in [row["key"],*_instances(row)]}
        except _ERRORS:
            pass  # Older servers may expose only the compatibility endpoint.
    return studio.models()


def _reasoning(row):
    value=row["capabilities"].get("reasoning")
    if value is True:
        return True,False
    if not isinstance(value,dict) or not isinstance(value.get("allowed_options"),list):
        return False,False
    options={option for option in value["allowed_options"] if isinstance(option,str)}
    enabled=bool(options & {"on","low","medium","high","minimal","xhigh"})
    return enabled,enabled and not options.intersection({"off","none"})


def _scale(row):
    # Only a simple total is comparable. LM Studio can report e.g. "256x23B" for a 35B MoE.
    raw=row.get("params_string")
    total=None
    if isinstance(raw,str) and len(raw)<=32:
        match=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([mbt])",raw.strip().lower())
        if match:
            total=float(match[1])*{"m":1e6,"b":1e9,"t":1e12}[match[2]] or None
    # Ignore publisher and variant suffixes. A3B (active parameters) is not a total.
    key=row["key"].rsplit("/",1)[-1].casefold()
    named=re.match(r"(.+?)[-_ ]([0-9]+(?:\.[0-9]+)?)b(?=$|[-_ .@])",key)
    return total,(re.sub(r"[-_ ]","",named[1]),float(named[2])) if named else None


def _choose(rows,current,selected,tools):
    rows=[row for row in rows if _local_model(row) and type(row.get("size_bytes")) is int
          and row["size_bytes"]>0 and isinstance(row.get("capabilities"),dict)
          and isinstance(row.get("loaded_instances"),list)]
    def matches(row,name):
        return row["key"]==name or name in _instances(row)
    candidates=[row for row in rows if not tools or row["capabilities"].get("trained_for_tool_use") is True]
    if selected:
        choices=[row for row in candidates if matches(row,selected)]
        return choices[0] if len(choices)==1 else None
    base=[r for r in rows if matches(r,current)]
    if len(base)!=1:
        return None
    total,label=_scale(base[0])
    if total is None and label:
        total=label[1]*1e9
    def larger(row):
        if row["size_bytes"]<=base[0]["size_bytes"]:
            return False
        size,other=_scale(row)
        if label and other and label[0]==other[0] and other[1]<=label[1]:
            return False
        if size is None and other:
            size=other[1]*1e9
        return total is None or size is None or size>total
    eligible=[]
    for row in candidates:
        enabled,dedicated=_reasoning(row)
        if row is not base[0] and enabled and (larger(row) or dedicated):
            eligible.append(row)
    return max(eligible,key=lambda r:(bool(_instances(r)),r["size_bytes"],r["key"]),default=None)


def _available():
    if os.name!="nt":
        return None
    import ctypes
    class Status(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32),("total",ctypes.c_uint64),
                  ("available",ctypes.c_uint64),("rest",ctypes.c_uint64*5)]
    status=Status()
    status.length=ctypes.sizeof(status)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return status.available


def _make_room(size,stage,cancelled):
    free=_available()
    if free is None or free>=size:
        return
    if comfy_runtime.release_idle():
        stage("Releasing idle ComfyUI models")
        for _ in range(24):
            if cancelled():
                raise Stopped()
            time.sleep(.25)
            free=_available()
            if free is None or free>=size:
                return
    # Leave the final GPU split and load limits to LM Studio.
    check(free>=size*.75,"Insufficient free memory for that model.")


@contextmanager
def borrow(studio,job,log,stage,cancelled):
    """Run inside the existing GPU reservation. Release only an instance loaded here."""
    meta=job["context"]
    current=chosen=job["model"]
    selected=meta["roleMap"]["roles"]["reasoning"]["selected"]
    coding=job["mode"]=="code"
    owned=None
    try:
        try:
            check(not getattr(studio,"offline",False) and os.getenv("RELAY_OFFLINE")!="1","Offline")
            rows=_request(studio,"",cancelled=cancelled)["models"]
            # Capture ownership before any load. A malformed inventory cannot prove a new instance is ours.
            check(isinstance(rows,list) and all(isinstance(r,dict) for r in rows),"Invalid LM Studio catalog.")
            existing=[name for r in rows for name in _instances(r)]
            if coding and not selected:
                from model_choices import pick_loaded
                chosen=pick_loaded(rows,current,"code")
                row=None
            else:
                row=_choose(rows,current,selected,job["mode"]=="agent")
            if row:
                # LM Studio accepts both keys and instance aliases as generation targets.
                other_keys={r.get("key") for r in rows if r is not row and _id(r.get("key"))}
                check(row["key"] not in other_keys,"Ambiguous model key.")
                loaded=_instances(row)
                if loaded:
                    check(selected in loaded or len(loaded)==1,"Choose a specific loaded instance.")
                    chosen=selected if selected in loaded else loaded[0]
                    check(existing.count(chosen)==1 and chosen not in other_keys,"Ambiguous model instance.")
                else:
                    check(row["key"] not in existing,"Ambiguous model key.")
                    if cancelled():
                        raise Stopped()
                    stage("Loading reasoning model · "+row["key"])
                    log(meta["handoff"]+" · Loading "+row["key"])
                    _make_room(row["size_bytes"],stage,cancelled)
                    if cancelled():
                        raise Stopped()
                    length=row.get("max_context_length")
                    body=dict(model=row["key"],context_length=min(16384,length) if type(length) is int and length>0 else 16384)
                    response=_request(studio,"/load",body,180,cancelled)
                    instance=response.get("instance_id")
                    check(_id(instance) and instance!=current and instance not in existing,
                          "Could not verify the loaded model.")
                    owned=chosen=instance
        except _ERRORS:
            if cancelled():
                raise Stopped()
            log("Coding model handoff unavailable" if coding else "Reasoning model handoff unavailable")
            chosen=current
        if cancelled():
            raise Stopped()
        if chosen!=current:
            role="coding" if coding and not selected else "reasoning"
            stage("Using "+role+" model · "+chosen)
            log(meta["handoff"]+" · Handed off to "+chosen)
        else:
            log(meta["handoff"]+(" · Using the selected model " if selected==current else
                " · Continuing with the active model ")+current)
        yield chosen
    finally:
        if owned:
            try:
                _request(studio,"/unload",dict(instance_id=owned),timeout=15)
            except _ERRORS:
                log("Check LM Studio. The temporary model may still be loaded.")
