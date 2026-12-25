"""Synchronous Google Home/Nest bridge for a configured local service.

Set HOME_ASSISTANT_URL to the Home Assistant base URL and create a Long-Lived
Access Token for HOME_ASSISTANT_TOKEN. Use list_entities() to find the entities
exposed by installed integrations. Service examples on GoogleHomeBridge():

    bridge.call_service("light.turn_on", {"entity_id": "light.porch"})
    bridge.call_service("switch.turn_off", {"entity_id": "switch.fan"})
    bridge.call_service("climate.set_temperature", {
        "entity_id": "climate.hall", "temperature": 21,
    })
    bridge.call_service("tts.google_translate_say", {
        "entity_id": "media_player.kitchen", "message": "Dinner is ready",
    })
    bridge.call_service("notify.mobile_app_phone", {"message": "Dinner is ready"})

Service availability and fields depend on the installed integration. For
services that return data, set return_response=True.

For text commands, set GOOGLE_ASSISTANT_RELAY_URL to a running compatible
Assistant Relay base URL or full endpoint, and GOOGLE_ASSISTANT_RELAY_USER
if that deployment requires a configured Assistant account name. Call
send_text_command("turn on the outside lights") or
send_text_command("broadcast dinner is ready"). This route requires an
independently working Assistant Relay server.

Connection and service errors raise GoogleHomeError. Callers choose the
route explicitly so a failed HTTP response never triggers a second action.
See https://developers.home-assistant.io/docs/api/rest/ and
https://greghesp.github.io/assistant-relay/docs/introduction/.
"""

import http.client
import ipaddress
import json
import math
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request


class GoogleHomeError(RuntimeError):
    """Setup, endpoint validation, or request failure."""


_LOCAL_NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
    "169.254.0.0/16", "100.64.0.0/10", "::1/128", "fc00::/7", "fe80::/10",
)))
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def _check_url(url):
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        raise GoogleHomeError("Use a valid HTTP or HTTPS URL for the local bridge.") from None
    if (
        parts.scheme not in {"http", "https"} or not parts.hostname
        or parts.username is not None or parts.password is not None
        or "?" in url or "#" in url or "\\" in url or port == 0
        or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url)
    ):
        raise GoogleHomeError("Use a local HTTP or HTTPS URL without credentials, query, or fragment.")
    return parts


def _local_addresses(parts):
    port = parts.port or (443 if parts.scheme == "https" else 80)
    hostname = urllib.parse.unquote(parts.hostname)
    try:
        addresses = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        raise GoogleHomeError("Could not resolve the local bridge hostname.") from None
    for _, _, _, _, sockaddr in addresses:
        address = ipaddress.ip_address(sockaddr[0])
        address = getattr(address, "ipv4_mapped", None) or address
        if not any(address in network for network in _LOCAL_NETWORKS):
            raise GoogleHomeError("The bridge URL must resolve only to local, private, or Tailscale addresses.")
    if not addresses:
        raise GoogleHomeError("The local bridge hostname returned no addresses.")
    return addresses


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _local_opener(addresses):
    # Connect to the validated socket addresses while retaining the original
    # hostname for HTTP Host, TLS SNI and certificate verification.
    def connect(_address, timeout, source_address):
        for family, kind, protocol, _, sockaddr in addresses:
            connection = socket.socket(family, kind, protocol)
            connection.settimeout(timeout)
            try:
                connection.connect(sockaddr)
            except OSError:
                connection.close()
                continue
            return connection
        raise OSError("Could not connect to the local bridge.")

    def pinned(connection_type):
        def factory(host, **kwargs):
            connection = connection_type(host, **kwargs)
            connection._create_connection = connect
            return connection
        return factory

    class LocalHTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(pinned(http.client.HTTPConnection), request)

    class LocalHTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(pinned(http.client.HTTPSConnection), request)

    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect(), LocalHTTPHandler(), LocalHTTPSHandler()
    )


class GoogleHomeBridge:
    """Use explicit settings when supplied, with environment defaults."""

    def __init__(
        self, *, home_assistant_url=None, home_assistant_token=None,
        relay_url=None, relay_user=None, timeout=8.0,
    ):
        self._ha_url = home_assistant_url if home_assistant_url is not None else os.getenv("HOME_ASSISTANT_URL")
        self._ha_token = (
            home_assistant_token if home_assistant_token is not None else os.getenv("HOME_ASSISTANT_TOKEN")
        )
        self._relay_url = relay_url if relay_url is not None else os.getenv("GOOGLE_ASSISTANT_RELAY_URL")
        self._relay_user = relay_user if relay_user is not None else os.getenv("GOOGLE_ASSISTANT_RELAY_USER")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be a positive number of seconds.")
        self._timeout = timeout

    def _request(self, url, *, data=None, token=None, query=""):
        parts = _check_url(url)
        opener = _local_opener(_local_addresses(parts))
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        body = None
        if data is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(data, allow_nan=False).encode("utf-8")
        request = urllib.request.Request(url + query, data=body, headers=headers)
        try:
            with opener.open(request, timeout=self._timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            if code in {401, 403}:
                raise GoogleHomeError(f"HTTP {code}. Check the credentials and service permissions.") from None
            raise GoogleHomeError(f"The local bridge returned HTTP {code}.") from None
        except (OSError, http.client.HTTPException, ValueError):
            raise GoogleHomeError("Could not communicate with the local bridge. Check the URL, network, and TLS.") from None
        if len(raw) > _MAX_RESPONSE_BYTES:
            raise GoogleHomeError("The local bridge response exceeded the size limit.")
        try:
            return json.loads(raw) if raw else None
        except (ValueError, UnicodeError):
            raise GoogleHomeError("The local bridge returned invalid JSON.") from None

    def _home_assistant(self, path, *, data=None, query=""):
        if not self._ha_url or not self._ha_token or not self._ha_token.strip():
            raise GoogleHomeError(
                "Set HOME_ASSISTANT_URL and HOME_ASSISTANT_TOKEN. "
                "Create a Long-Lived Access Token in your Home Assistant profile."
            )
        _check_url(self._ha_url)
        base = self._ha_url.rstrip("/")
        if not urllib.parse.urlsplit(base).path.endswith("/api"):
            base += "/api"
        return self._request(base + path, data=data, token=self._ha_token, query=query)

    def list_entities(self):
        """Return Home Assistant state objects for all visible entities."""
        result = self._home_assistant("/states")
        if not isinstance(result, list) or any(not isinstance(entity, dict) for entity in result):
            raise GoogleHomeError("Home Assistant did not return a list of entity states.")
        return result

    def get_state(self, entity_id):
        """Return one state object, including its state string and attributes."""
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", entity_id):
            raise ValueError("Use a Home Assistant entity ID such as sensor.room_temperature.")
        result = self._home_assistant("/states/" + entity_id)
        if not isinstance(result, dict):
            raise GoogleHomeError("Home Assistant did not return an entity state.")
        return result

    def call_service(self, service, data=None, *, return_response=False):
        """POST a domain.service call and return Home Assistant's JSON response."""
        if not re.fullmatch(r"[a-z0-9_]+\.[a-z0-9_]+", service):
            raise ValueError("Use a Home Assistant service name such as light.turn_on.")
        if data is not None and not isinstance(data, dict):
            raise ValueError("Home Assistant service data must be a JSON object.")
        return self._home_assistant(
            "/services/" + service.replace(".", "/"), data={} if data is None else data,
            query="?return_response" if return_response else "",
        )

    def send_text_command(self, command):
        """Send a natural-language command through the configured Assistant Relay."""
        if not isinstance(command, str) or not command.strip():
            raise ValueError("Provide a non-empty Google Assistant text command.")
        if not self._relay_url:
            raise GoogleHomeError(
                "Set GOOGLE_ASSISTANT_RELAY_URL to your running local Assistant Relay server. "
                "Set GOOGLE_ASSISTANT_RELAY_USER if the server requires a configured user."
            )
        parts = _check_url(self._relay_url)
        url = self._relay_url.rstrip("/")
        if parts.path in {"", "/"}:
            url += "/assistant"
        command = command.strip()
        verb, *message = command.split(maxsplit=1)
        payload = {"command": command}
        if verb.casefold() == "broadcast" and message:
            payload = {"command": message[0], "broadcast": True}
        if self._relay_user:
            payload["user"] = self._relay_user
        result = self._request(url, data=payload)
        if isinstance(result, dict) and result.get("success") is False:
            raise GoogleHomeError("Assistant Relay reported failure. Check its configured user and server logs.")
        return result
