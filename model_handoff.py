"""Select and borrow a local LM Studio model for one complex Personal job."""
from contextlib import contextmanager
from http.client import HTTPException
import json
import os
import re
import time

import comfy_runtime
from desk import check
from model import Stopped


_EXPLICIT=re.compile(r"\b(?:think (?:deeply|hard)|(?:use|switch to|ask|hand (?:this|it) (?:off )?to) "
                     r"(?:the |a |your )?(?:strongest|stronger|best|larger|reasoning|advanced) model|"
                     r"reason (?:carefully|through|step by step)|deep (?:analysis|research|dive))\b",re.I)
_COMPLEX=re.compile(r"\b(?:debug|troubleshoot|diagnose|optimi[sz]e|refactor|architect|prove|derive|"
                    r"root cause|trade[- ]?offs?|cost.benefit|multi.step|in.depth|detailed (?:plan|analysis|report)|"
                    r"research paper|literature review|business plan|risk assessment|system design|"
                    r"compare and contrast|pros and cons|step.by.step (?:solution|plan))\b",re.I)
_ACTION=re.compile(r"\b(?:compare|contrast|explain|analy[sz]e|research|synthesi[sz]e|evaluate|justify|recommend|"
                   r"calculate|forecast|design|build|implement|write|draft|create|test|verify|plan|solve|review)\b",re.I)
_ERRORS=(OSError,HTTPException,ValueError,TypeError,KeyError,RecursionError)


def reason(prompt,mode="chat",count=0):
    """Look only at the user's request and attachment count, never retrieved content."""
    if mode not in ("chat","agent","docx","pptx","xlsx"):
        return ""
    if _EXPLICIT.search(prompt):
        return "Requested reasoning model"
    if _COMPLEX.search(prompt):
        return "Detailed reasoning"
    actions=set(_ACTION.findall(prompt.casefold()))
    if len(actions)>=2 or (len(prompt)>550 and actions) or (count>=2 and actions):
        return "Multi-step analysis"
    if re.search(r"\b(?:write|implement|build|design|create)\b.{0,65}\b(?:code|program|script|algorithm|application|function)\b",prompt,re.I):
        return "Programming task"
    if mode in ("docx","pptx","xlsx") and re.search(r"\b(?:\d{3,4} words?|(?:[2-9]|two|three|four|five)[ -]pages?|comprehensive)\b",prompt,re.I):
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
    return type(name) is str and 0<len(name)<=256 and name.isprintable() and "://" not in name


def _instances(row):
    return [item["id"] for item in row.get("loaded_instances",[])
            if isinstance(item,dict) and _id(item.get("id"))]


def _choose(rows,current,selected,tools):
    rows=[row for row in rows if isinstance(row,dict) and row.get("type")=="llm"
          and row.get("format")=="gguf" and _id(row.get("key")) and type(row.get("size_bytes")) is int
          and row["size_bytes"]>0 and isinstance(row.get("capabilities"),dict)
          and isinstance(row.get("loaded_instances"),list)]
    def matches(row,name):
        return row["key"]==name or name in _instances(row)
    candidates=[row for row in rows if not tools or row["capabilities"].get("trained_for_tool_use") is True]
    if selected:
        choices=[row for row in candidates if matches(row,selected)]
        return choices[0] if len(choices)==1 else None
    base=next((r for r in rows if matches(r,current)),None)
    if not base:
        return None
    return max((r for r in candidates if r["capabilities"].get("reasoning")
                and r["size_bytes"]>base["size_bytes"]),key=lambda r:r["size_bytes"],default=None)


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
    owned=None
    try:
        try:
            check(not getattr(studio,"offline",False) and os.getenv("RELAY_OFFLINE")!="1","Offline")
            rows=_request(studio,"",cancelled=cancelled)["models"]
            row=_choose(rows,current,selected,job["mode"]=="agent")
            if row:
                loaded=_instances(row)
                if loaded:
                    chosen=selected if selected in loaded else loaded[0]
                else:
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
                    check(_id(instance) and instance!=current and
                          not any(instance in _instances(r) for r in rows if isinstance(r,dict)),
                          "Could not verify the loaded model.")
                    owned=chosen=instance
        except _ERRORS:
            if cancelled():
                raise Stopped()
            chosen=current
        if cancelled():
            raise Stopped()
        if chosen!=current:
            stage("Using reasoning model · "+chosen)
            log(meta["handoff"]+" · Handed off to "+chosen)
        else:
            log(meta["handoff"]+(" · Using the selected model " if selected==current else
                " · No suitable alternate model available. Continuing with ")+current)
        yield chosen
    finally:
        if owned:
            try:
                _request(studio,"/unload",dict(instance_id=owned),timeout=15)
            except _ERRORS:
                log("Check LM Studio. The temporary model may still be loaded.")
