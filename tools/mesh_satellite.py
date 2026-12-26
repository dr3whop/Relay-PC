"""Use a scoped Relay key from the assigned Tailscale satellite."""

import argparse
import json
import os
from pathlib import Path
import re
import time
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("library", "video", "music"))
    parser.add_argument("prompt")
    parser.add_argument("--seconds", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    base = os.environ.get("RELAY_MESH_URL", "").rstrip("/")
    key = os.environ.get("RELAY_MESH_KEY", "")
    if not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]{1,250}\.ts\.net/v1", base) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", key):
        parser.error("Set RELAY_MESH_URL and RELAY_MESH_KEY to the values from the PC's Connections.")
    if args.kind != "library" and (not args.output or args.output.exists()):
        parser.error("Choose an unused output filename.")
    opener = build_opener(NoRedirect())

    def open_request(path, body=None):
        headers = {"Authorization": "Bearer " + key}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(base + "/mesh/" + path, None if body is None else json.dumps(body).encode(), headers)
        return opener.open(request, timeout=30)

    def data(path, body=None):
        with open_request(path, body) as response:
            raw = response.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise ValueError("Relay returned an oversized reply.")
        return json.loads(raw)

    if args.kind == "library":
        print(json.dumps(data("library/search", {"query": args.prompt}), ensure_ascii=True, indent=2))
        return 0
    payload = {"kind": args.kind, "prompt": args.prompt}
    if args.seconds is not None:
        payload["seconds"] = args.seconds
    job = data("jobs", payload)
    identifier = job.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{24}", identifier):
        raise ValueError("Relay did not return a valid render identifier.")
    deadline = time.monotonic() + 3600
    while time.monotonic() < deadline:
        status = data("jobs/" + identifier)
        if status.get("artifact") and status.get("state") == "done":
            break
        if status.get("state") not in {"queued", "running", "applying"}:
            raise ValueError("Check the render in Relay on the GPU PC.")
        time.sleep(4)
    else:
        raise ValueError("The satellite did not see a completed render within an hour.")
    created = False
    try:
        with open_request("jobs/" + identifier + "/artifact") as response, args.output.open("xb") as target:
            created = True
            total = 0
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > 512 * 1024 * 1024:
                    raise ValueError("The render exceeds the satellite download limit.")
                target.write(chunk)
    except (OSError, ValueError, KeyboardInterrupt):
        if created:
            args.output.unlink(missing_ok=True)
        raise
    print(f"Saved {args.output}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
