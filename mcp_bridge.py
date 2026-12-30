"""Opt-in MCP discovery, client calls and the PC-only JSON-RPC endpoint."""
from contextlib import AsyncExitStack
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from threading import Lock
from urllib.parse import urlsplit

from capability_registry import TOOLS, MCP_EXPORTS
from security import bearer_matches

CONFIG_NAME = "mcp-servers.json"
MAX_MESSAGE = 96000
PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26")
_NAME = re.compile(r"[A-Za-z0-9_-]{1,48}\Z")


def _configuration(path):
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_MESSAGE + 1)
    except FileNotFoundError:
        return {}, ()
    if len(raw) > MAX_MESSAGE:
        raise ValueError("The MCP configuration is too large.")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.keys() - {"servers", "exports"}:
        raise ValueError("Use a JSON object with servers and exports.")
    servers, exports = data.get("servers", {}), data.get("exports", [])
    if not isinstance(servers, dict) or len(servers) > 4 or not isinstance(exports, list):
        raise ValueError("Configure up to four servers and a list of Relay exports.")
    if any(not isinstance(name, str) or name not in MCP_EXPORTS for name in exports):
        raise ValueError("Choose supported Relay exports.")
    for name, server in servers.items():
        if not _NAME.fullmatch(name) or not isinstance(server, dict):
            raise ValueError("Check the MCP server name and settings.")
        transport = server.get("transport")
        allowed = server.get("tools")
        if (not isinstance(allowed, list) or not 1 <= len(allowed) <= 12 or
                any(not isinstance(tool, str) or not _NAME.fullmatch(tool) for tool in allowed)):
            raise ValueError("List the approved tool names for each MCP server.")
        links = server.get("downstream", {})
        if (not isinstance(links, dict) or links.keys() - set(allowed) or
                any(not isinstance(row, list) or any(not isinstance(target, str) for target in row)
                    for row in links.values())):
            raise ValueError("Use downstream lists keyed by approved MCP tool name.")
        shared = {"transport", "tools", "downstream"}
        if transport == "stdio":
            command, args = server.get("command"), server.get("args", [])
            if (server.keys() - (shared | {"command", "args"}) or not isinstance(command, str)
                    or not Path(command).is_absolute() or not Path(command).is_file()
                    or (os.name == "nt" and Path(command).suffix.lower() != ".exe")
                    or not isinstance(args, list) or len(args) > 32
                    or any(not isinstance(arg, str) or "\0" in arg for arg in args)):
                raise ValueError("Choose an absolute MCP executable and a JSON array of arguments.")
        elif transport == "http":
            url = server.get("url")
            if not isinstance(url, str) or len(url) > 2048:
                raise ValueError("Use a loopback MCP URL.")
            parsed = urlsplit(url)
            token = server.get("tokenEnv", "")
            if (server.keys() - (shared | {"url", "tokenEnv"}) or parsed.scheme not in {"http", "https"}
                    or parsed.hostname not in {"127.0.0.1", "::1", "localhost"} or parsed.username is not None
                    or parsed.fragment or not isinstance(token, str) or (token and not token.isidentifier())):
                raise ValueError("Use a loopback MCP URL and an optional token environment variable name.")
        else:
            raise ValueError("Choose the stdio or http MCP transport.")
    return servers, tuple(dict.fromkeys(exports))


def _schema_valid(schema):
    from jsonschema import Draft202012Validator
    from referencing import Registry

    if not isinstance(schema, dict) or schema.get("type") != "object":
        raise ValueError("MCP inputs must use an object schema.")
    if len(json.dumps(schema)) > 8192:
        raise ValueError("The MCP input schema exceeds Relay's limit.")
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=Registry())


def _run(server, action, *, deadline, cancelled=None):
    try:
        import anyio
        import httpx
        from mcp import ClientSession, StdioServerParameters, stdio_client
        from mcp.client.streamable_http import streamable_http_client
    except ImportError:
        raise ValueError("Install the optional MCP client package from the setup guide.") from None

    async def connection():
        async with AsyncExitStack() as stack:
            if server["transport"] == "stdio":
                with open(os.devnull, "w", encoding="utf-8") as errors:
                    async with stdio_client(StdioServerParameters(command=server["command"],
                                           args=server.get("args", [])), errlog=errors) as (reader, writer):
                        async with ClientSession(reader, writer) as session:
                            await session.initialize()
                            return await action(session)
            token_env = server.get("tokenEnv")
            token = os.getenv(token_env) if token_env else None
            if token_env and not token:
                raise ValueError("The MCP bearer token environment variable is empty.")
            client = await stack.enter_async_context(httpx.AsyncClient(
                headers={"Authorization": f"Bearer {token}"} if token else {},
                trust_env=False, follow_redirects=False))
            reader, writer, _ = await stack.enter_async_context(
                streamable_http_client(server["url"], http_client=client))
            session = await stack.enter_async_context(ClientSession(reader, writer))
            await session.initialize()
            return await action(session)

    async def request():
        with anyio.fail_after(deadline):
            if cancelled is None:
                return await connection()

            async def watch(scope):
                while not cancelled():
                    await anyio.sleep(.05)
                scope.cancel()

            result=None
            async with anyio.create_task_group() as group:
                group.start_soon(watch,group.cancel_scope)
                result=await connection()
                group.cancel_scope.cancel()
            return result

    stopped=lambda: cancelled is not None and cancelled()
    try:
        if stopped():
            from model import Stopped

            raise Stopped()
        result=anyio.run(request)
    except (OSError, TimeoutError, ValueError, ExceptionGroup):
        if stopped():
            from model import Stopped

            raise Stopped() from None
        raise ValueError("The MCP server could not complete the request. Check the connection in Settings.") from None
    if stopped():
        from model import Stopped

        raise Stopped()
    return result


async def _discover(session):
    cursor = None
    for _ in range(8):
        page = await session.list_tools(cursor=cursor)
        for tool in page.tools:
            yield tool
        cursor = page.nextCursor
        if not cursor:
            break


@dataclass(frozen=True)
class ImportedTool:
    server: str
    remote: str
    metadata: dict
    validator: object


class ToolReply(str):
    """Keep the published text and the typed handoff from the same response."""

    def __new__(cls, text, value):
        reply = super().__new__(cls, text)
        reply.value = value
        return reply


class Bridge:
    def __init__(self, path):
        self.path = path
        self.lock = Lock()
        self.refresh_lock = Lock()
        self._servers = {}
        self._tools = {}
        self._errors = ()
        self._grant = None
        self.studio = None

    def refresh(self):
        with self.refresh_lock:
            servers, _ = _configuration(self.path)
            tools, errors = {}, []
            for name, server in servers.items():
                async def discovery(session):
                    return [tool async for tool in _discover(session) if tool.name in server["tools"]]

                try:
                    found = _run(server, discovery, deadline=5)
                    imported = {}
                    for tool in found:
                        if not tool.description or len(tool.description) > 640:
                            continue
                        validator = _schema_valid(tool.inputSchema)
                        metadata = dict(purpose=" ".join(tool.description.split()), parameters=tool.inputSchema,
                                        output="MCP text or structured JSON result.",
                                        scope="Approved external tool in Personal on this PC.", downstream=())
                        alias = f"mcp_{name}__{tool.name}"
                        if alias in imported or alias in tools:
                            raise ValueError("Duplicate connected tool name.")
                        imported[alias] = ImportedTool(name, tool.name, metadata, validator)
                    tools.update(imported)
                    if len(imported) < len(set(server["tools"])):
                        errors.append(name)
                except Exception:
                    errors.append(name)
            for alias, tool in tools.items():
                links = servers[tool.server].get("downstream", {}).get(tool.remote, [])
                tool.metadata["downstream"] = tuple(name for name in links if name != alias and
                                                    (name in TOOLS or name in tools))
            with self.lock:
                self._servers, self._tools, self._errors = servers, tools, tuple(errors)

    def catalog(self):
        try:
            servers, _ = _configuration(self.path)
        except (ValueError, OSError):
            servers={}
        with self.lock:
            catalog={alias: tool.metadata for alias, tool in self._tools.items()
                     if servers.get(tool.server) == self._servers.get(tool.server)}
        return catalog | (self.studio.catalog() if self.studio else {})

    def resolve(self, alias, arguments, previous, answer):
        references = {key: value["$relay_result"] for key, value in arguments.items()
                      if isinstance(value, dict) and value.keys() == {"$relay_result"}}
        if not references:
            return arguments
        catalog = self.catalog()
        if previous not in catalog or alias not in catalog[previous]["downstream"]:
            raise ValueError("The connected tools have no approved result handoff.")
        if not isinstance(answer, ToolReply):
            raise ValueError("There is no connected tool result for this handoff.")
        value = answer.value
        output = dict(arguments)
        for key, field in references.items():
            if not isinstance(field, str) or (field and (not isinstance(value, dict) or field not in value)):
                raise ValueError("The previous MCP result did not contain the requested field.")
            output[key] = value[field] if field else value
        return output

    def call(self, alias, arguments, cancelled):
        if self.studio and alias.startswith("mcp_studio."):
            return self.studio.call(alias,arguments,cancelled)
        servers, _ = _configuration(self.path)
        with self.lock:
            tool = self._tools.get(alias)
            if not tool or servers.get(tool.server) != self._servers.get(tool.server):
                raise ValueError("This MCP approval changed. Refresh Connections and send a fresh request.")
            server = servers[tool.server]
        try:
            tool.validator.validate(arguments)
        except Exception:
            raise ValueError("The arguments do not match the approved MCP input schema.") from None
        if cancelled():
            from model import Stopped
            raise Stopped()

        async def invoke(session):
            return await session.call_tool(tool.remote, arguments)

        result = _run(server, invoke, deadline=20)
        if result.isError:
            raise ValueError("The approved MCP tool reported a failure.")
        value = result.structuredContent
        if value is None:
            value = "\n".join(item.text for item in result.content if item.type == "text")
        answer = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        if not answer or len(answer) > 16000:
            raise ValueError("The MCP tool returned no usable text or exceeded Relay's output limit.")
        return ToolReply(answer, value)

    def status(self):
        servers, exports = _configuration(self.path)
        catalog = self.catalog()
        with self.lock:
            return dict(config=str(self.path), servers=list(servers), tools=list(catalog),
                        errors=list(self._errors), exports=list(exports), sharing=self._grant is not None)

    def set_grant(self, session, token):
        with self.lock:
            self._grant = (dict(session), token) if token else None

    def authenticate(self, authorization):
        with self.lock:
            if self._grant and bearer_matches(authorization, self._grant[1]):
                return self._grant[0]
        return None


def satellite_rpc(message, library):
    """A mesh grant carries only the read-only Personal Library export over MCP."""
    return rpc_response(message, ("library_search",), lambda _, arguments: library(arguments["query"]), "1.0")


def rpc_response(message, exports, call, version):
    request_id = message.get("id") if isinstance(message, dict) else None
    response = {"jsonrpc": "2.0", "id": request_id}

    def error(code, description):
        return dict(response, error={"code": code, "message": description})

    if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
            or ("id" in message and type(request_id) not in (str, int))):
        return error(-32600, "Invalid JSON-RPC request")
    method, params = message.get("method"), message.get("params", {})
    if not isinstance(method, str) or not isinstance(params, dict):
        return error(-32600, "Invalid JSON-RPC request")
    if "id" not in message:
        return None
    if method == "initialize":
        requested = params.get("protocolVersion")
        result = dict(protocolVersion=requested if requested in PROTOCOLS else PROTOCOLS[0],
                      capabilities={"tools": {}}, serverInfo={"name": "Relay", "version": version})
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [dict(name=name, description=MCP_EXPORTS[name]["purpose"],
                                inputSchema=MCP_EXPORTS[name]["parameters"]) for name in exports]}
    elif method == "tools/call":
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or name not in exports or not isinstance(arguments, dict):
            return error(-32602, "Tool or arguments unavailable")
        schema = MCP_EXPORTS[name]["parameters"]
        fields = schema["properties"]
        if (arguments.keys() - fields.keys() or set(schema["required"]) - arguments.keys()
                or any(not isinstance(value, str) or not value.strip() or len(value) > fields[key]["maxLength"]
                       or ("enum" in fields[key] and value not in fields[key]["enum"])
                       for key, value in arguments.items())):
            return error(-32602, "Arguments do not match the tool schema")
        try:
            payload = call(name, arguments)
            rendered = json.dumps(payload, ensure_ascii=True)
            if len(rendered) > MAX_MESSAGE:
                raise ValueError("Result exceeds the MCP response limit.")
            result = {"content": [{"type": "text", "text": rendered}], "structuredContent": payload}
        except (ValueError, OSError):
            result = {"content": [{"type": "text", "text": "Relay could not complete this approved action. Check the PC and its permissions."}],
                      "isError": True}
    else:
        return error(-32601, "Method not found")
    return dict(response, result=result)
