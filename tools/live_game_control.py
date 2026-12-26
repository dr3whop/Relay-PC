"""Ephemeral commands for one running, PC-owned Live Desktop game.

The game worker alone can propose input. The API never invokes a window,
parses arbitrary instructions or stores speech, directions or transcripts.
"""
from contextlib import contextmanager
import time

from desk import check
from model import Stopped
import project_spaces
import projects


_DIRECTIONS = {"up", "down", "left", "right"}
_COMMANDS = _DIRECTIONS | {"pause", "resume", "stop", "status", "why"}
_UNAVAILABLE = "Live game control is unavailable for this task."


class Paused(Exception):
    """A pause won the lock before a game move could be sent."""


class GameControl:
    def __init__(self, lock, guard, stop):
        self._lock, self._guard, self._stop = lock, guard, stop
        self._status = self._why = ""
        self._notice, self._notice_until = "", 0.0
        self._direction = None
        self.paused = self.stopped = False

    @property
    def ready(self):
        # The first board update follows window activation. Pausing earlier
        # would interrupt the focus operation before the move loop is ready.
        return bool(self._status) and not self.stopped

    @property
    def notice(self):
        """Show the latest reply briefly in the Live overlay, even as the board updates."""
        with self._lock:
            return self._notice if time.monotonic() < self._notice_until else ""

    def update(self, status, why):
        with self._lock:
            if not self.stopped:
                self._status, self._why = status[:320], why[:320]

    def take_direction(self):
        """Offer one direction to the worker for validation against a fresh board."""
        with self._lock:
            if not self.paused and not self.stopped:
                direction, self._direction = self._direction, None
                return direction
            return None

    def before_input(self):
        # Called under Relay's commit lock, shared with dispatch().
        if self.stopped:
            raise Stopped()
        if self.paused:
            raise Paused()

    def close(self):
        self.stopped = True
        self._direction = None
        self._status = self._why = ""
        self._notice, self._notice_until = "", 0.0
        self._guard = self._stop = None

    def command(self, command):
        """Caller holds the same lock that authorizes a pending input."""
        check(self.ready and command in _COMMANDS, _UNAVAILABLE)
        self._guard()
        if command == "stop":
            self._stop("Game control")
            self.close()
            return dict(message="Game stopped.", paused=False)
        if command == "pause":
            self.paused = True
            self._direction = None
            message = "Paused. Say resume to continue."
        elif command == "resume":
            self.paused = False
            message = "Continuing the game."
        elif command == "status":
            message = ("Paused. " if self.paused else "") + self._status
        elif command == "why":
            message = self._why or self._status
        else:
            # The latest request replaces any unconsumed direction.
            self._direction = command
            message = f"I'll check {command} on the next move."
            if self.paused:
                message += " Say resume to continue."
        self._notice, self._notice_until = message, time.monotonic() + 4
        return dict(message=message, paused=self.paused)


@contextmanager
def attach(core, task, job, guard, stop):
    """Called after Live Act has acquired its one-task grant and takeover listener."""
    from live_game import requested
    if task.guide or not requested(job["prompt"]):
        yield
        return
    with core.lock:
        guard()
        control = task.game_control = GameControl(core.lock, guard, stop)
    try:
        yield
    finally:
        with core.lock:
            control.close()
            task.game_control = None


def dispatch(core, session, data):
    check(type(data) is dict and data.keys() == {"id", "command"}
          and type(data["id"]) is str and 0 < len(data["id"]) <= 64
          and type(data["command"]) is str and data["command"] in _COMMANDS, _UNAVAILABLE)
    jid = data["id"]
    with core.lock:
        project_spaces.require_current(core, session, projects.OWNER, session.get("_version", 0))
        task = core.desktop.tasks.get(jid)
        control = getattr(task, "game_control", None)
        check(core.running == jid and control and task.live and task.automatic and not task.guide
              and task.choice.owner == session["id"] and task.expires > time.monotonic()
              and core.one("SELECT 1 FROM jobs WHERE id=? AND state='running' AND mode='desktop'", jid),
              _UNAVAILABLE)
        try:
            # The original Live guard rechecks the bound job, grant, project,
            # session, expiry, takeover listener and cancellation before acting.
            return control.command(data["command"])
        except Stopped:
            raise ValueError(_UNAVAILABLE) from None
