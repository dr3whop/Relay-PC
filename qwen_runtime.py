"""Select a resident local Qwen model without changing saved preferences or loading weights."""
import json

ORA = "qwen4-35b-a3b-ora"
NINE = "qwen3.5-9b"


def resident(rows, *, tools=False):
    """Use only exact local keys with one unambiguous, same-name instance."""
    if not isinstance(rows,list):
        raise ValueError("Invalid local model list.")
    keys=set()
    loaded={}
    for row in rows:
        if not isinstance(row,dict):
            raise ValueError("Invalid local model record.")
        key=row.get("key")
        instances=row.get("loaded_instances",[])
        if not isinstance(key,str) or not key or key in keys or not isinstance(instances,list):
            raise ValueError("Ambiguous local model list.")
        keys.add(key)
        for item in instances:
            name=item.get("id") if isinstance(item,dict) else None
            if not isinstance(name,str) or not name or name in loaded:
                raise ValueError("Ambiguous local model instance.")
            if name in (ORA,NINE) and name!=key:
                raise ValueError("A different model is using the Qwen identifier.")
            loaded[name]=row
        if key in (ORA,NINE) and instances and (key not in loaded or len(instances)!=1):
            raise ValueError("Load one copy of Qwen with its original model ID.")
    for name in (ORA,NINE):
        if name not in loaded:
            continue
        row=loaded[name]
        if (row.get("type")!="llm" or row.get("format")!="gguf" or row.get("device_identifier")
                or row.get("deviceIdentifier") or row.get("remote")):
            raise ValueError("Choose a local Qwen GGUF in LM Studio.")
        capabilities=row.get("capabilities")
        if tools and (not isinstance(capabilities,dict) or capabilities.get("trained_for_tool_use") is not True):
            raise ValueError("The active Qwen model does not report tool support.")
        return name
    raise ValueError("Load Qwen4 Ora or the Qwen3.5 9B fallback in LM Studio.")


def resolve(client,model,cancelled,*,tools=False):
    if model!=ORA or getattr(client,"offline",False):
        return model
    from model import Stopped
    if cancelled():
        raise Stopped()
    conn,res=client.http("/api/v1/models",timeout=1,cancelled=cancelled)
    try:
        payload=json.loads(res.read(2_000_000))
    finally:
        conn.close()
        client.active=None
    if cancelled():
        raise Stopped()
    if not isinstance(payload,dict):
        raise ValueError("Invalid local model catalog.")
    return resident(payload.get("models"),tools=tools)
