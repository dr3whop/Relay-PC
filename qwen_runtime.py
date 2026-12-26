"""Identify the resident Qwen4 Ora instance without loading another model."""
import json
import os
from pathlib import Path
from subprocess import SubprocessError

ORA = "qwen4-35b-a3b-ora"
NINE = "qwen3.5-9b"


def resident(rows, *, tools=False, allow_unloaded=False):
    """Use only exact local keys with one unambiguous, same-name instance."""
    if not isinstance(rows,list):
        raise ValueError("Invalid local model list.")
    keys=set()
    loaded={}
    ora=None
    for row in rows:
        if not isinstance(row,dict):
            raise ValueError("Invalid local model record.")
        key=row.get("key")
        instances=row.get("loaded_instances",[])
        if not isinstance(key,str) or not key or key in keys or not isinstance(instances,list):
            raise ValueError("Ambiguous local model list.")
        keys.add(key)
        if key == ORA:
            ora = row
        for item in instances:
            name=item.get("id") if isinstance(item,dict) else None
            if not isinstance(name,str) or not name or name in loaded:
                raise ValueError("Ambiguous local model instance.")
            if name == ORA and name!=key:
                raise ValueError("A different model is using the Qwen identifier.")
            loaded[name]=row
        if key == ORA and instances and (key not in loaded or len(instances)!=1):
            raise ValueError("Load one copy of Qwen with its original model ID.")
    row = loaded.get(ORA)
    needs_load = row is None
    if needs_load:
        if not allow_unloaded or not ora or loaded:
            raise ValueError("Load Qwen4 35B Ora in LM Studio.")
        row = ora
    if (row.get("type")!="llm" or row.get("format")!="gguf" or row.get("device_identifier")
            or row.get("deviceIdentifier") or row.get("remote")):
        raise ValueError("Load the local Qwen4 Ora GGUF in LM Studio.")
    capabilities=row.get("capabilities")
    if tools and (not isinstance(capabilities,dict) or capabilities.get("trained_for_tool_use") is not True):
        raise ValueError("Qwen4 Ora does not report tool support.")
    return None if needs_load else ORA


def ensure_resident(client, cancelled, stage):
    """Called under the GPU reservation after pending media cleanup."""
    from model import Stopped

    if cancelled():
        raise Stopped()
    if client.offline:
        return
    rows = client._model_management().get("models")
    if resident(rows, allow_unloaded=True) == ORA:
        return
    lms = Path.home()/".lmstudio"/"bin"/"lms.exe"
    if os.name != "nt" or client.port != 1234 or not lms.is_file():
        raise ValueError("Load Qwen4 35B Ora in the configured LM Studio server.")
    if cancelled():
        raise Stopped()
    from bootstrap import load_ora
    stage("Reloading Qwen4 Ora")
    try:
        hardware = getattr(client,"hardware_limits",None)
        load_ora([str(lms)], quiet=True, **({"hardware":hardware} if hardware else {}))
    except (OSError, SubprocessError) as exc:
        raise ValueError("Could not reload Qwen4 Ora in LM Studio.") from exc
    if cancelled():
        raise Stopped()
    resident(client._model_management().get("models"))
    client.ora_cold_route = True


def loaded_primary(rows, name):
    """Resolve one already loaded local LLM, without triggering model loading."""
    if not isinstance(rows, list):
        raise ValueError("Invalid local model list.")
    matches = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        instances = row.get("loaded_instances")
        if not isinstance(instances, list):
            continue
        for instance in instances:
            if isinstance(instance, dict) and instance.get("id") == name:
                matches.append((row, instance))
    if len(matches) != 1:
        raise ValueError("Load one copy of that model in LM Studio before calibration.")
    row, instance = matches[0]
    if row.get("type") != "llm" or any(row.get(field) for field in (
        "remote", "device_identifier", "deviceIdentifier", "is_remote",
    )):
        raise ValueError("Choose a model running locally in LM Studio.")
    return row, instance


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
