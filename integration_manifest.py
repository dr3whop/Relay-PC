"""Portable, data-only contracts for reviewed Integration Studio providers."""
from hashlib import sha256
import json
import math
import re

from desk import check

MAX_MANIFEST = 16000
MAX_TOOLS = 6
VERSION = 1
ID = re.compile(r"[a-z][a-z0-9-]{1,22}")
FIELD = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")
TOOL = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,29}")
PROTOCOLS = {
    "builtin": ({"lan"}, {"bambu-status","home-status"}),
    "mcp_stdio": ({"local_process"}, {"approved-mcp"}),
    "mcp_streamable_http": ({"loopback"}, {"approved-mcp"}),
    "local_rest": ({"loopback"}, {"temperature-json"}),
}
_EFFECTS = {"read","local_write","external_action"}
_CREDENTIAL_FIELDS = {"authorization","password","credential","credentials","apikey","token",
                      "accesstoken","refreshtoken","secret","lanaccesscode"}
_SECRET = re.compile(r"(?i)(?:bearer\s+\S+|(?:password|access[_ -]?token|api[_ -]?key)\s*[:=]|-----BEGIN [A-Z ]+KEY-----|gh[pousr]_|sk-[A-Za-z0-9]{12})")


def _unique(items):
    result={}
    for name,value in items:
        check(name not in result,"A manifest has a duplicate field.")
        result[name]=value
    return result


def _constant(_):
    raise ValueError("Use finite JSON values.")


def parse(text):
    check(type(text) is str and 0<len(text.encode("utf-8"))<=MAX_MANIFEST,
          "Choose a UTF-8 JSON manifest within the 16 KB limit.")
    try:
        return validate(json.loads(text,object_pairs_hook=_unique,parse_constant=_constant))
    except (RecursionError,json.JSONDecodeError,UnicodeError):
        raise ValueError("Use a bounded manifest JSON object.") from None


def digest(d):
    """Hash canonical public contracts and encrypted local binding metadata."""
    return sha256(json.dumps(d,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _label(value,limit):
    check(type(value) is str and 0<len(value.strip())<=limit and value.isprintable() and not _SECRET.search(value),
          "Use short descriptions without credentials or control characters.")


def _schema(schema, depth=0):
    check(type(schema) is dict and depth<=3,"Use a bounded data schema.")
    kind=schema.get("type")
    base={"type","description"}
    if "description" in schema:
        _label(schema["description"],100)
    if kind=="object":
        check(schema.keys()<=(base|{"properties","required","additionalProperties"})
              and schema.get("additionalProperties") is False,"Declare exact object fields and disallow additional properties.")
        fields=schema.get("properties")
        required=schema.get("required",[])
        check(type(fields) is dict and len(fields)<=12 and
              all(FIELD.fullmatch(name) and re.sub(r"[^a-z]","",name.casefold()) not in _CREDENTIAL_FIELDS
                  for name in fields)
              and type(required) is list and all(type(key) is str and key in fields for key in required)
              and len(set(required))==len(required),"Check the required fields and their exact schema.")
        for spec in fields.values():
            _schema(spec,depth+1)
    elif kind=="array":
        check(schema.keys()<=(base|{"items","maxItems","minItems"}) and type(schema.get("maxItems")) is int
              and type(schema.get("minItems",0)) is int and 0<=schema.get("minItems",0)<=schema["maxItems"]<=32,
              "Give each array an item schema and a size limit up to 32.")
        _schema(schema.get("items"),depth+1)
    elif kind=="string":
        check(schema.keys()<=(base|{"maxLength","minLength","enum"}) and type(schema.get("maxLength")) is int
              and type(schema.get("minLength",0)) is int and 0<=schema.get("minLength",0)<=schema["maxLength"]<=1200,
              "Give text fields a length limit up to 1,200 characters.")
        if "enum" in schema:
            values=schema["enum"]
            check(type(values) is list and 1<=len(values)<=12 and all(type(v) is str and len(v)<=schema["maxLength"]
                  and v.isprintable() and not _SECRET.search(v) for v in values) and len(set(values))==len(values),
                  "Choose up to 12 distinct safe text options.")
    elif kind in ("number","integer"):
        check(schema.keys()<=(base|{"minimum","maximum"}) and
              all(type(schema.get(key)) in (float,int) and math.isfinite(schema[key])
                  for key in ("minimum","maximum")) and -1e12<=schema["minimum"]<=schema["maximum"]<=1e12,
              "Give numeric fields finite minimum and maximum values.")
    else:
        check(kind=="boolean" and schema.keys()<=base,"Use typed objects, bounded arrays, text, numbers or booleans.")


def value_matches(schema,value):
    typ=schema["type"]
    if typ=="object":
        return (type(value) is dict and set(schema.get("required",()))<=value.keys()<=schema["properties"].keys()
                and all(value_matches(schema["properties"][name],item) for name,item in value.items()))
    if typ=="array":
        return (type(value) is list and schema.get("minItems",0)<=len(value)<=schema["maxItems"]
                and all(value_matches(schema["items"],item) for item in value))
    if typ=="string":
        return (type(value) is str and schema.get("minLength",0)<=len(value)<=schema["maxLength"]
                and value.isprintable() and not _SECRET.search(value) and ("enum" not in schema or value in schema["enum"]))
    if typ=="boolean":
        return type(value) is bool
    return (type(value) in ((int,) if typ=="integer" else (int,float))
            and schema["minimum"]<=value<=schema["maximum"])


def validate(manifest):
    check(type(manifest) is dict and manifest.keys()=={
        "version","id","name","description","zone","protocol","adapter","permissions","dependencies","tools"
    },"Use only the supported provider manifest fields.")
    check(type(manifest["version"]) is int and manifest["version"]==VERSION
          and type(manifest["id"]) is str and ID.fullmatch(manifest["id"]),"Choose a version 1 provider ID.")
    _label(manifest["name"],70)
    _label(manifest["description"],240)
    protocol=manifest["protocol"]
    check(type(protocol) is str and protocol in PROTOCOLS,"Choose a supported transport.")
    zones,adapters=PROTOCOLS[protocol]
    check(type(manifest["zone"]) is str and manifest["zone"] in zones and
          type(manifest["adapter"]) is str and manifest["adapter"] in adapters,
          "Choose the reviewed adapter and network zone for this transport.")
    permissions,dependencies,tools=manifest["permissions"],manifest["dependencies"],manifest["tools"]
    check(type(permissions) is list and type(dependencies) is list and len(dependencies)<=5
          and all(dep in ("mcp", "desktop") for dep in dependencies)
          and type(tools) is list and 1<=len(tools)<=MAX_TOOLS,"Declare bounded dependencies, permissions and tools.")
    names=[]
    for tool in tools:
        check(type(tool) is dict and tool.keys()=={"id","description","input","result","effect","fixture","next"},
              "Give each tool an exact input, result, effect, and synthetic fixture.")
        name=tool["id"]
        check(type(name) is str and TOOL.fullmatch(name) and name not in names,"Use a unique tool ID.")
        names.append(name)
        _label(tool["description"],220)
        check(type(tool["effect"]) is str and tool["effect"] in _EFFECTS and tool["effect"] in permissions,
              "Declare each tool's effect in the provider permissions.")
        for key in ("input","result"):
            _schema(tool[key])
            check(tool[key]["type"]=="object","Tool arguments and results must use object schemas.")
        fixture=tool["fixture"]
        check(type(fixture) is dict and fixture.keys()=={"arguments","result"}
              and value_matches(tool["input"],fixture["arguments"]) and value_matches(tool["result"],fixture["result"]),
              "The synthetic fixture must match both declared schemas.")
    check(all(type(item) is str and item in _EFFECTS for item in permissions) and
          {tool["effect"] for tool in tools}==set(permissions) and len(set(permissions))==len(permissions),
          "Declare exactly the effects this provider uses.")
    for tool in tools:
        downstream=tool["next"]
        check(type(downstream) is list and len(downstream)<=3 and
              all(type(item) is str and item in names and item!=tool["id"] for item in downstream),
              "Declare only compatible next tools in this provider.")
        for target in downstream:
            dest=next(row for row in tools if row["id"]==target)
            source_fields=tool["result"]["properties"]
            check(any(key in source_fields and source_fields[key]["type"]==schema["type"]
                      for key,schema in dest["input"]["properties"].items()),
                  "A linked result needs a compatible named field in the next tool.")
    if protocol=="local_rest":
        check(tools==template("temperature")["tools"],"The local temperature adapter uses a fixed reviewed operation.")
    if protocol=="builtin":
        check(tools==template(manifest["adapter"])["tools"],"Built-in providers use their existing read-only status contract.")
    return manifest


def template(kind):
    check(kind in ("temperature","bambu-status","home-status","mcp_stdio","mcp_streamable_http"),
          "Choose a supported integration template.")
    def obj(properties):
        return {"type":"object","properties":properties,"required":list(properties),"additionalProperties":False}

    local=kind=="temperature"
    builtin=kind in ("bambu-status","home-status")
    if local:
        name,protocol,adapter,zone,dependency=("Temperature fixture","local_rest","temperature-json","loopback",[])
    elif builtin:
        name,protocol,adapter,zone,dependency=(
            "Printer status" if kind=="bambu-status" else "Home Assistant status","builtin",kind,"lan",[])
    else:
        name,protocol,adapter,zone,dependency=(
            "Approved MCP fixture",kind,"approved-mcp","local_process" if kind=="mcp_stdio" else "loopback",["mcp","desktop"])
    if builtin:
        tool="read_status"
        result=obj({"configured":{"type":"boolean"},
                    "status":{"type":"string","maxLength":18,"enum":["connected","offline","needs_setup"]}})
        sample={"configured":False,"status":"needs_setup"}
        purpose="Read saved connection status."
    else:
        tool="read_temperature"
        result=obj({"celsius":{"type":"number","minimum":-100,"maximum":200}})
        sample={"celsius":21.5}
        purpose="Read the current fixture temperature in Celsius."
    return {"version":1,"id":kind.replace("_","-"),"name":name,"description":purpose,"zone":zone,
            "protocol":protocol,"adapter":adapter,"permissions":["read"],"dependencies":dependency,
            "tools":[{"id":tool,"description":purpose,"input":obj({}),"result":result,
                      "effect":"read","fixture":{"arguments":{},"result":sample},"next":[]}]}
