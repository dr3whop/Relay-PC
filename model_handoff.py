"""Recognize requests for careful reasoning and read LM Studio model metadata."""
from http.client import HTTPException
import json
import re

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
