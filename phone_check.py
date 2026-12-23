"""Check the running Relay profile before starting any external helper."""
from contextlib import closing
import http.client
import os
import sys


def running_mode():
    """Distinguish an unused port from an offline, old or unresponsive server."""
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", 8765, timeout=4)) as conn:
            try:
                conn.connect()
            except ConnectionRefusedError:
                return "absent"
            conn.request("GET", "/")
            response = conn.getresponse()
            mode = response.getheader("X-Relay-Mode")
            if (response.status == 200 and mode in ("online", "offline")
                    and b"<title>Relay " in response.read(8192)):
                return mode
    except (OSError, http.client.HTTPException):
        pass
    return "unknown"


def main(args):
    if args not in ([], ["--before-model"]):
        sys.exit("Unexpected launcher option.")
    if os.getenv("RELAY_OFFLINE", "0") != "0":
        sys.exit("External helpers are disabled for offline Relay.")
    mode = running_mode()
    if mode == "offline":
        sys.exit("Relay is running offline. Open http://127.0.0.1:8765/ locally. "
                 "Stop the offline session before starting online services.")
    if mode == "unknown":
        sys.exit("Could not verify the Relay profile on port 8765. "
                 "Check for an older or unresponsive instance before continuing.")
    if mode == "absent" and not args:
        sys.exit("Start Relay in normal mode before using Phone.cmd.")


if __name__ == "__main__":
    main(sys.argv[1:])
