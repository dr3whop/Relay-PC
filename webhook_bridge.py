"""Validate local webhook requests and dispatch only to caller-registered routes.

Senders sign ASCII Unix seconds + b"." + the exact UTF-8 JSON body with
HMAC-SHA256 and send the digest as "sha256=<hex>". The caller supplies the
timestamp and signature fields from its transport. The signed body has the
form {"source": "n8n", "event": "workflow.ready", "data": {}, "id": "optional"}.
Home Assistant and Shortcuts can use the same envelope.

Native GitHub signatures cover the raw body. A trusted GitHub adapter can
verify the native delivery with verify_webhook_signature, then construct and
sign the local envelope with a separate Relay secret. Keep one WebhookBridge
per signing secret to retain its in-memory rate and replay state.
"""

from collections import deque
from dataclasses import dataclass
import hmac
import json
import re
from threading import Lock
import time
from typing import Callable, Mapping


_SIGNATURE = re.compile(r"(?:sha256=)?([a-fA-F0-9]{64})", re.ASCII)
_TIMESTAMP = re.compile(r"(?:0|[1-9][0-9]{0,11})", re.ASCII)
_ROUTE_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,63}", re.ASCII)


_CHAT_TIMESTAMP = re.compile(r"\btimestamp\b\s*[:=]?\s*((?:0|[1-9][0-9]{0,11}))(?![0-9A-Za-z_])", re.I|re.ASCII)
_CHAT_SIGNATURE = re.compile(
    r"\bsignature\b\s*[:=]?\s*((?:sha256=)?[a-fA-F0-9]{64})(?![0-9A-Za-z_])", re.I|re.ASCII)


def chat_transport_fields(prompt):
    """Read one pair of clearly labeled delivery fields without authenticating it."""
    timestamps = _CHAT_TIMESTAMP.findall(prompt)
    signatures = _CHAT_SIGNATURE.findall(prompt)
    if len(timestamps) == len(signatures) == 1:
        return {"timestamp": timestamps[0], "signature": signatures[0]}
    return {}


class WebhookRejected(ValueError):
    """A rejected delivery with a machine-readable reason in code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class WebhookEvent:
    source: str
    event: str
    data: dict
    timestamp: int
    delivery_id: str | None = None


def verify_webhook_signature(
    body: bytes, signature: str, secret: str | bytes, *, timestamp: str | None = None
) -> bool:
    """Verify raw bytes using constant-time digest comparison.

    Omitting timestamp verifies the native raw-body format. The bridge always
    requires a signed timestamp. String secrets are encoded as UTF-8.
    """
    match = _SIGNATURE.fullmatch(signature) if isinstance(signature, str) else None
    if not match or not isinstance(body, bytes) or not isinstance(secret, (str, bytes)) or not secret:
        return False
    if timestamp is not None:
        if not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp):
            return False
        body = timestamp.encode("ascii") + b"." + body
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    expected = hmac.digest(key, body, "sha256")
    return hmac.compare_digest(expected, bytes.fromhex(match[1]))


def _unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON keys")
    return result


def _invalid_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def _route_name(value: object) -> str:
    name = value.strip().lower() if isinstance(value, str) else ""
    if not _ROUTE_NAME.fullmatch(name):
        raise WebhookRejected("invalid_event", "Invalid webhook source or event")
    return name


def normalize_webhook_event(body: bytes, timestamp: int) -> WebhookEvent:
    """Parse an authenticated envelope into the value received by a route handler."""
    try:
        payload = json.loads(
            body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant
        )
    except (ValueError, RecursionError) as error:
        raise WebhookRejected("invalid_event", "Webhook body must be valid UTF-8 JSON") from error

    if not isinstance(payload, dict):
        raise WebhookRejected("invalid_event", "Webhook body must be a JSON object")
    source = _route_name(payload.get("source"))
    event = _route_name(payload.get("event"))
    data = payload.get("data", {})
    if not isinstance(data, dict):
        raise WebhookRejected("invalid_event", "Webhook data must be a JSON object")
    delivery_id = payload.get("id")
    if delivery_id is not None and (
        not isinstance(delivery_id, str) or not delivery_id.strip() or len(delivery_id) > 128
    ):
        raise WebhookRejected("invalid_event", "Invalid webhook delivery ID")
    return WebhookEvent(source, event, data, timestamp, delivery_id)


class WebhookBridge:
    """Bound body size, reject stale or duplicate requests, and route signed events.

    Rate limiting is per bridge across its routes. Once accepted, a delivery
    cannot be run again in the replay window, even if its handler raises.
    """

    def __init__(
        self,
        secret: str | bytes,
        routes: Mapping[tuple[str, str], Callable[[WebhookEvent], object]],
        *,
        replay_window_seconds: int = 300,
        rate_limit: int = 30,
        rate_window_seconds: int = 60,
        max_body_bytes: int = 1024 * 1024,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        if not isinstance(secret, (str, bytes)) or not secret:
            raise ValueError("A webhook signing secret is required")
        limits = (replay_window_seconds, rate_limit, rate_window_seconds, max_body_bytes)
        if any(type(limit) is not int or limit <= 0 for limit in limits):
            raise ValueError("Webhook limits must be positive integers")
        self._secret = secret
        self._routes = {}
        for (source, event), handler in routes.items():
            key = (_route_name(source), _route_name(event))
            if key in self._routes or not callable(handler):
                raise ValueError("Webhook routes must have unique names and callable handlers")
            self._routes[key] = handler
        self._replay_window = replay_window_seconds
        self._rate_limit = rate_limit
        self._rate_window = rate_window_seconds
        self._max_body_bytes = max_body_bytes
        self._clock = clock
        self._monotonic = monotonic
        self._lock = Lock()
        self._accepted_times: deque[float] = deque()
        self._seen: dict[tuple, float] = {}

    def dispatch(self, body: bytes, *, timestamp: str, signature: str) -> object:
        """Verify and route a delivery, returning the handler's result."""
        if not isinstance(body, bytes) or len(body) > self._max_body_bytes:
            raise WebhookRejected("invalid_body", "Webhook body must be bytes within the size limit")
        if not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp):
            raise WebhookRejected("invalid_timestamp", "Webhook timestamp must be Unix seconds")
        sent_at = int(timestamp)
        self._check_timestamp(sent_at, self._clock())
        if not verify_webhook_signature(body, signature, self._secret, timestamp=timestamp):
            raise WebhookRejected("invalid_signature", "Webhook signature verification failed")

        event = normalize_webhook_event(body, sent_at)
        route = (event.source, event.event)
        handler = self._routes.get(route)
        if handler is None:
            raise WebhookRejected("unknown_route", "No handler is registered for this webhook event")

        # The signature identifies exact retries. A signed ID also identifies
        # re-signed retries for the same route while the original ID is retained.
        signature_key = ("signature", signature.removeprefix("sha256=").lower())
        keys = [signature_key]
        if event.delivery_id is not None:
            keys.append(("delivery", *route, event.delivery_id))

        with self._lock:
            now = self._clock()
            self._check_timestamp(sent_at, now)
            tick = self._monotonic()
            self._seen = {key: expiry for key, expiry in self._seen.items() if expiry >= tick}
            if any(key in self._seen for key in keys):
                raise WebhookRejected("replay", "Webhook delivery was already accepted")
            while self._accepted_times and self._accepted_times[0] <= tick - self._rate_window:
                self._accepted_times.popleft()
            if len(self._accepted_times) >= self._rate_limit:
                raise WebhookRejected("rate_limit", "Webhook rate limit exceeded")

            self._accepted_times.append(tick)
            for key in keys:
                self._seen[key] = tick + 2 * self._replay_window

        return handler(event)

    def _check_timestamp(self, sent_at: int, now: float) -> None:
        if abs(now - sent_at) > self._replay_window:
            raise WebhookRejected("expired_timestamp", "Webhook timestamp is outside the replay window")
