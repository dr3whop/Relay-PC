"""Canary and bounded typed calls through registered, reviewed adapters."""
from http.client import HTTPConnection, HTTPException
import json
from time import monotonic
from urllib.parse import urlsplit

import integration_manifest as manifests
from desk import check
import mcp_bridge


class ChangedSchema(ValueError):
    pass


MAX_REPLY = 16000


def _guard(cancelled):
    if cancelled():
        from model import Stopped

        raise Stopped()


def settings(core,manifest,values):
    kind=manifest["protocol"]
    if kind=="local_rest":
        check(type(values) is dict and values.keys()=={"port"} and type(values["port"]) is int
              and 1024<=values["port"]<=65535,"Choose a numeric port on this PC.")
        return dict(values)
    if kind.startswith("mcp_"):
        check(type(values) is dict and values.keys()=={"server"} and type(values["server"]) is str,
              "Select a privately approved MCP server.")
        _mcp_config(core,manifest,values)
        return dict(values)
    check(values=={},"Built-in status uses the existing device connection.")
    return {}


def _mcp_config(core,manifest,config):
    available,_=mcp_bridge._configuration(core.mcp.path)
    row=available.get(config.get("server"))
    expected="stdio" if manifest["protocol"]=="mcp_stdio" else "http"
    tool_ids={tool["id"] for tool in manifest["tools"]}
    check(row and row["transport"]==expected and tool_ids<=set(row["tools"]),
          "Approve these tool IDs for that transport in the private MCP configuration first.")
    if expected=="http":
        check(urlsplit(row["url"]).hostname in ("127.0.0.1","::1"),
              "Review an MCP server with an explicit loopback address.")
    return row


def binding(core,manifest,config):
    if manifest["protocol"].startswith("mcp_"):
        payload=_mcp_config(core,manifest,config)
    else:
        payload=config
    return manifests.digest([manifest,payload])


def _rest(port,cancelled,timeout):
    _guard(cancelled)
    deadline=monotonic()+timeout
    connection=HTTPConnection("127.0.0.1",port,timeout=timeout)
    try:
        connection.request("GET","/temperature",headers={"Accept":"application/json","Connection":"close"})
        _guard(cancelled)
        with connection.getresponse() as response:
            check(response.status==200 and response.getheader("Content-Type","").split(";",1)[0].strip()=="application/json",
                  "The reviewed loopback endpoint did not return an HTTP 200 JSON response.")
            raw=bytearray()
            while True:
                _guard(cancelled)
                check(monotonic()<deadline,"The integration request reached its deadline.")
                chunk=response.read1(min(4096,MAX_REPLY+1-len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
                check(len(raw)<=MAX_REPLY,"The integration result exceeded its size limit.")
            _guard(cancelled)
            return json.loads(raw,object_pairs_hook=manifests._unique,parse_constant=manifests._constant)
    except (OSError,HTTPException,json.JSONDecodeError,UnicodeError,RecursionError):
        raise ValueError("Could not verify the reviewed local temperature response.") from None
    finally:
        connection.close()


def _builtin(core,manifest):
    import connections

    device="bambu" if manifest["adapter"]=="bambu-status" else "home-assistant"
    row=next(item for item in connections.device_cards(core,pc=False) if item["id"]==device)
    status=row["status"]
    return {"status":status,"configured":status!="needs_setup"}


def _result(spec,value):
    if not manifests.value_matches(spec["result"],value):
        raise ValueError("The integration result did not match its reviewed schema.")
    encoded=json.dumps(value,ensure_ascii=False,allow_nan=False)
    check(0<len(encoded.encode("utf-8"))<=MAX_REPLY,"The integration response exceeded its size limit.")
    return mcp_bridge.ToolReply(encoded,value)


async def _discover(session,manifest,cancelled):
    expected={row["id"]:row for row in manifest["tools"]}
    found=set()
    async for offered in mcp_bridge._discover(session):
        _guard(cancelled)
        if offered.name not in expected:
            continue
        tool=expected[offered.name]
        if offered.name in found or getattr(offered,"inputSchema",None)!=tool["input"] or getattr(
               offered,"outputSchema",None)!=tool["result"]:
            raise ChangedSchema("The connected tool schema changed. Review the provider again.")
        found.add(offered.name)
    if found!=expected.keys():
        raise ChangedSchema("A reviewed connected tool is no longer available.")


def checked_call(core,manifest,config,calls,cancelled,*,timeout=8,expected_binding=None):
    """All calls have explicit read effects and are checked against reviewed schemas."""
    check(manifest["permissions"]==["read"],"This adapter only approves read-only tools in Studio.")
    _guard(cancelled)
    if manifest["protocol"].startswith("mcp_"):
        server=_mcp_config(core,manifest,config)
        if expected_binding and manifests.digest([manifest,server])!=expected_binding:
            raise ChangedSchema("The approved MCP connection changed.")

        async def action(session):
            try:
                await _discover(session,manifest,cancelled)
            except ChangedSchema as error:
                return error
            replies=[]
            for spec,args in calls:
                _guard(cancelled)
                result=await session.call_tool(spec["id"],args)
                check(not result.isError,"The reviewed integration reported a failure.")
                replies.append(_result(spec,result.structuredContent))
            return replies

        checked=mcp_bridge._run(server,action,deadline=timeout,cancelled=cancelled)
        if isinstance(checked,ChangedSchema):
            raise checked
        return checked
    results=[]
    for spec,_ in calls:
        _guard(cancelled)
        value=_builtin(core,manifest) if manifest["protocol"]=="builtin" else _rest(config["port"],cancelled,timeout)
        results.append(_result(spec,value))
    _guard(cancelled)
    return results
