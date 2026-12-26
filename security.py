"""Rate-limit phone pairing independently of desktop unlock."""
from math import ceil
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import monotonic


def private_proxy_identity(request, port, origin_pattern):
    """Return the forwarded HTTPS host and login only from the local Serve proxy boundary."""
    headers = request.headers
    host = headers.get("host", "").lower()
    forwarded = headers.get("x-forwarded-host", "").lower()
    origin = "https://" + forwarded
    login = headers.get("tailscale-user-login", "")
    if (request.client is None or request.client.host not in {"127.0.0.1", "::1"}
            or not origin_pattern.fullmatch(origin) or host not in {forwarded, f"127.0.0.1:{port}"}
            or not login or headers.get("x-forwarded-proto") != "https"
            or "tailscale-funnel-request" in headers or headers.get("origin", origin).lower() != origin):
        return None
    return origin, login


def bearer_matches(header, token):
    scheme, _, supplied = header.partition(" ")
    return (scheme.lower() == "bearer" and supplied.isascii() and len(supplied) == len(token)
            and compare_digest(supplied, token))


class LocalAPIKey:
    """A revocable in-memory key tied to one current PC workspace session."""

    def __init__(self):
        self._lock = Lock()
        self._grant = None

    def share(self, session):
        scope = (session.get("id"), session.get("_space"), session.get("_version", 0))
        with self._lock:
            if self._grant is None or self._grant[0] != scope:
                self._grant = (scope, token_urlsafe(32), dict(session))
            return self._grant[1]

    def revoke(self):
        with self._lock:
            self._grant = None

    def authenticate(self, header):
        with self._lock:
            return self._grant[2] if self._grant and bearer_matches(header, self._grant[1]) else None


class PairingCooldown:
    """One cooldown for the PC's single pairing ticket, across phone identities."""

    def __init__(self, clock=monotonic):
        self._clock = clock
        self.reset()

    def reset(self):
        self._failures = 0
        self._last_failure = None
        self._blocked_until = 0

    def require_ready(self):
        seconds = ceil(self._blocked_until - self._clock())
        if seconds > 0:
            raise ValueError(f"Too many pairing attempts. Try again in {seconds} seconds.")

    def verify_pin(self, ticket, scope, code, now):
        """Check an active ticket under the caller's lock without consuming it."""
        incorrect = "Incorrect or expired code. Check the code on your PC."
        if not ticket or ticket["end"] <= now or scope.split("|", 1)[0] != ticket["origin"]:
            raise ValueError(incorrect)
        self.require_ready()
        code = code.strip() if isinstance(code, str) else ""
        if 0 < len(code) <= 64:
            normalized = code.replace(" ", "").replace("-", "")
            if normalized.isascii() and compare_digest(normalized, ticket["code"]):
                return
        self.failed()
        raise ValueError(incorrect)

    def failed(self):
        now = self._clock()
        if self._last_failure is not None and now - self._last_failure >= 900:
            self.reset()
        self._last_failure = now
        self._failures = min(self._failures + 1, 9)
        if self._failures >= 5:
            self._blocked_until = now + min(30 * 2 ** (self._failures - 5), 300)
