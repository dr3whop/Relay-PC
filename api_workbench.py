"""Read-only HTTP health checks and in-memory JSON/YAML configuration tools.

JSON uses the standard library. Relay installs PyYAML in its environment
for YAML support. Probe results contain untrusted data from the endpoint.
"""

import difflib
import http.client
import ipaddress
import json
import math
import re
import socket
import ssl
import time
from urllib.parse import quote, urlsplit

try:
    import yaml
except ImportError:
    yaml = None


_MAX_BYTES = 256 * 1024
_MAX_DEPTH = 64
_LOCAL_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "100.64.0.0/10", "fc00::/7",
)))
_TRAILING_COMMA = re.compile(
    r'"(?:[^"\\]|\\.)*"|(?<=[^,{\[\s])([ \t\r\n]*),([ \t\r\n]*)(?=[}\]])'
)
_YAML_TYPES = {"application/yaml", "application/x-yaml", "text/yaml", "text/x-yaml"}


class _WorkbenchError(ValueError):
    def __init__(self, message, line=None, column=None):
        super().__init__(message)
        self.line = line
        self.column = column


def _parse_target(url):
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 for c in url):
        raise _WorkbenchError("Provide an HTTP or HTTPS URL without whitespace.")
    try:
        target = urlsplit(url)
        port = target.port
    except ValueError:
        raise _WorkbenchError("Invalid endpoint URL or port.") from None
    if (
        target.scheme not in {"http", "https"} or not target.hostname
        or "@" in target.netloc or "#" in url or "\\" in url or port == 0
    ):
        raise _WorkbenchError("Use HTTP or HTTPS without credentials or fragments.")
    try:
        host = target.hostname.encode("idna").decode("ascii")
    except UnicodeError:
        raise _WorkbenchError("Invalid endpoint hostname.") from None
    if not re.fullmatch(r"[a-zA-Z0-9.:-]+", host):
        raise _WorkbenchError("Invalid endpoint hostname.")
    path = quote(target.path or "/", safe="/%:@!$&'()*+,;=-._~")
    if target.query:
        path += "?" + quote(target.query, safe="/?%:@!$&'()*+,;=-._~")
    return target.scheme, host, port or (443 if target.scheme == "https" else 80), path


def _allowed_address(address, allow_remote):
    address = getattr(address, "ipv4_mapped", None) or address
    if address.is_loopback or any(address in network for network in _LOCAL_NETWORKS):
        return True
    return allow_remote is True and address.is_global and not address.is_multicast


def _connect(host, port, deadline, allow_remote):
    addresses = tuple(dict.fromkeys(
        info[4] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ))
    if not addresses or not all(
        _allowed_address(ipaddress.ip_address(address[0]), allow_remote)
        for address in addresses
    ):
        raise _WorkbenchError("Endpoint resolved outside the permitted networks.")
    for address in addresses:
        # A numeric destination keeps the connection bound to the checked address.
        try:
            return socket.create_connection((address[0], port), _remaining(deadline))
        except OSError as error:
            last_error = error
    raise last_error


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _read_body(response, connected, deadline):
    if response.length is not None and response.length > _MAX_BYTES:
        raise _WorkbenchError("Response body exceeds the size limit.")
    body = bytearray()
    while len(body) <= _MAX_BYTES:
        connected.settimeout(_remaining(deadline))
        chunk = response.read1(min(16 * 1024, _MAX_BYTES + 1 - len(body)))
        if not chunk:
            break
        body.extend(chunk)
    if len(body) > _MAX_BYTES:
        raise _WorkbenchError("Response body exceeds the size limit.")
    if response.length:
        raise _WorkbenchError("Structured response body ended early.")
    try:
        return body.decode("utf-8-sig")
    except UnicodeError:
        raise _WorkbenchError("Structured response bodies must use UTF-8.") from None


def probe_local_endpoint(url, timeout_s=3.0, *, allow_remote=False):
    """GET a health URL and return ok, status, structured and error fields.

    Default targets are loopback, private LAN and Tailscale addresses. DNS may
    use the system resolver. The remote opt-in also permits public unicast.
    The probe uses direct HTTP(S), verifies TLS and never follows redirects.
    A 2xx status determines health. Structured body diagnostics are separate.
    The timeout applies to socket operations. System DNS has its own timeout.
    """
    result = {"ok": False, "status": None, "structured": None, "error": None}
    try:
        timeout = float(timeout_s)
        if not math.isfinite(timeout) or timeout <= 0:
            raise _WorkbenchError("Timeout must be positive and finite.")
        scheme, host, port, path = _parse_target(url)
        deadline = time.monotonic() + timeout
        connection = http.client.HTTPConnection(host, port)
        connected = _connect(host, port, deadline, allow_remote)
        try:
            connected.settimeout(_remaining(deadline))
            if scheme == "https":
                connected = ssl.create_default_context().wrap_socket(
                    connected, server_hostname=host
                )
            connection.sock = connected
            connected.settimeout(_remaining(deadline))
            connection.request("GET", path, headers={"Accept-Encoding": "identity"})
            connected.settimeout(_remaining(deadline))
            # Keep ownership of the socket when the server closes after its response.
            with http.client.HTTPResponse(connected, method="GET") as response:
                response.begin()
                result["status"] = response.status
                result["ok"] = 200 <= response.status < 300
                content_type = response.headers.get_content_type()
                encoding = response.headers.get("Content-Encoding", "identity")
                if encoding.strip().lower() == "identity" and response.status != 204:
                    if content_type == "application/json" or content_type.endswith("+json"):
                        result["structured"] = _format_text(_read_body(response, connected, deadline), "json")
                    elif content_type in _YAML_TYPES or content_type.endswith("+yaml"):
                        result["structured"] = _format_text(_read_body(response, connected, deadline), "yaml")
        finally:
            connection.close()
            connected.close()
    except _WorkbenchError as error:
        result["error"] = str(error)
    except TimeoutError:
        result["error"] = "Endpoint probe timed out."
    except ssl.SSLError:
        result["error"] = "Endpoint TLS connection failed."
    except (OSError, http.client.HTTPException):
        result["error"] = "Could not complete the HTTP probe."
    except (TypeError, ValueError, OverflowError):
        result["error"] = "Invalid probe input."
    return result


def _json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _WorkbenchError("Duplicate JSON mapping key.")
        result[key] = value
    return result


def _json_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise _WorkbenchError("JSON numbers must be finite and in range.")
    return number


def _parse_json(text):
    return json.loads(
        text, object_pairs_hook=_json_object, parse_float=_json_float,
        parse_constant=_json_float,
    )


def _repair_comma(match):
    if match.group(1) is None:
        return match[0]
    return match[1] + match[2]


if yaml is not None:
    class _ConfigLoader(yaml.SafeLoader):
        def compose_node(self, parent, index):
            event = self.peek_event()
            if isinstance(event, yaml.AliasEvent):
                raise _WorkbenchError(
                    "YAML aliases are unsupported.", event.start_mark.line + 1,
                    event.start_mark.column + 1,
                )
            if len(self.states) > _MAX_DEPTH:
                raise _WorkbenchError("Structured text is nested too deeply.")
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            if not isinstance(node, yaml.MappingNode):
                return super().construct_mapping(node, deep=deep)
            result = {}
            for key_node, value_node in node.value:
                key = self.construct_object(key_node, deep=deep)
                if not isinstance(key, str) or key in result:
                    raise _WorkbenchError(
                        "YAML mapping keys must be unique strings.",
                        key_node.start_mark.line + 1, key_node.start_mark.column + 1,
                    )
                result[key] = self.construct_object(value_node, deep=deep)
            return result


def _parse_yaml(text):
    if yaml is None:
        raise _WorkbenchError("Install PyYAML to validate and format YAML.")
    try:
        data = yaml.load(text, Loader=_ConfigLoader)
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        message = "Invalid or unsupported YAML."
        if isinstance(error, yaml.parser.ParserError) and error.problem:
            message = "Invalid YAML: " + " ".join(error.problem.split())[:160]
            if start := error.context_mark:
                if mark and start.line != mark.line:
                    message += f" (structure starts on line {start.line + 1})"
        raise _WorkbenchError(message, mark.line + 1 if mark else None,
                              mark.column + 1 if mark else None) from None
    if not isinstance(data, (dict, list)):
        raise _WorkbenchError("A YAML config must contain a mapping or sequence.")
    return data


def _check_depth(data, depth=0):
    if depth > _MAX_DEPTH:
        raise _WorkbenchError("Structured text is nested too deeply.")
    if isinstance(data, dict):
        for value in data.values():
            _check_depth(value, depth + 1)
    elif isinstance(data, list):
        for value in data:
            _check_depth(value, depth + 1)


def _load_text(raw_text, format_hint=None, *, allow_repair=True):
    if not isinstance(raw_text, str):
        raise _WorkbenchError("Provide structured text as a string.")
    if len(raw_text) > _MAX_BYTES or len(raw_text.encode("utf-8")) > _MAX_BYTES:
        raise _WorkbenchError("Structured text exceeds the size limit.")
    text = raw_text.removeprefix("\ufeff")
    if not text.strip():
        raise _WorkbenchError("Structured text is empty.")
    if format_hint != "yaml":
        try:
            return "json", _parse_json(text), False
        except json.JSONDecodeError as error:
            if format_hint == "json" or text.lstrip().startswith(("{", "[")):
                repaired = _TRAILING_COMMA.sub(_repair_comma, text) if allow_repair else text
                if repaired != text:
                    try:
                        return "json", _parse_json(repaired), True
                    except json.JSONDecodeError:
                        pass
                raise _WorkbenchError(error.msg, error.lineno, error.colno) from None
    return "yaml", _parse_yaml(text), False


def _dump_text(data, text_format, *, sort_keys=False):
    _check_depth(data)
    if text_format == "json":
        return json.dumps(data, indent=2, sort_keys=sort_keys, allow_nan=False) + "\n"
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=sort_keys)


def _format_text(raw_text, format_hint=None, *, allow_repair=True):
    result = {
        "ok": False, "format": None, "formatted_text": None, "repaired": False,
        "error": None, "line": None, "column": None,
    }
    try:
        text_format, data, repaired = _load_text(raw_text, format_hint, allow_repair=allow_repair)
        result["formatted_text"] = _dump_text(data, text_format)
        result.update(ok=True, format=text_format, repaired=repaired)
    except _WorkbenchError as error:
        result.update(error=str(error), line=error.line, column=error.column)
    except (ValueError, OverflowError, RecursionError):
        result["error"] = "Structured text contains an unsupported value or nesting depth."
    return result


def validate_and_format_structured_text(raw_text, *, format_hint=None, allow_repair=True):
    """Return formatted text or a diagnostic with one-based line and column.

    The only automatic repair removes trailing commas in JSON. The caller
    decides whether to apply the returned text. YAML comments and styling
    are discarded. Start a brace- or bracket-led YAML config with '---' on
    its own line to distinguish it from JSON, or supply a known format.
    Set allow_repair=False to check whether the supplied text loads as-is.
    """
    return _format_text(raw_text, format_hint, allow_repair=allow_repair)


def diff_structured_configs(before_text, after_text):
    """Return a unified semantic diff or an input-specific diagnostic.

    Mapping order and formatting are ignored. Sequence order matters.
    Mixed JSON/YAML inputs are compared in YAML form.
    """
    result = {"ok": False, "changed": None, "diff": None, "error": None, "side": None}
    configs = []
    for side, text in (("before", before_text), ("after", after_text)):
        try:
            text_format, data, _ = _load_text(text)
            _check_depth(data)
        except _WorkbenchError as error:
            result.update(error=str(error), side=side, line=error.line, column=error.column)
            return result
        except (ValueError, OverflowError, RecursionError):
            result.update(error="Unsupported value or nesting depth.", side=side)
            return result
        configs.append((text_format, data))
    text_format = "yaml" if any(fmt == "yaml" for fmt, _ in configs) else "json"
    before, after = (_dump_text(data, text_format, sort_keys=True) for _, data in configs)
    diff = "".join(difflib.unified_diff(
        before.splitlines(keepends=True), after.splitlines(keepends=True),
        fromfile="before", tofile="after",
    ))
    result.update(ok=True, changed=bool(diff), diff=diff)
    return result
