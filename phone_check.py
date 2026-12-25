"""Check the running Relay profile before starting any external helper."""
from contextlib import closing
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys


RELAY_URL = "http://127.0.0.1:8765"
TAILSCALE_DNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2}ts\.net", re.ASCII)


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


def command_output(command):
    return subprocess.run(command, check=True, capture_output=True,
                          encoding="utf-8", timeout=8).stdout


def lan_addresses(system32):
    """Report connected Windows interfaces without probing another machine."""
    try:
        output = command_output([
            str(system32 / "WindowsPowerShell/v1.0/powershell.exe"),
            "-NoProfile", "-NonInteractive", "-Command",
            "(Get-NetIPConfiguration).IPv4Address.IPAddress",
        ])
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    return sorted({ip for ip in output.split()
                   if re.fullmatch(r"(?:10\.|192\.168\.|172\.(?:1[6-9]|2[0-9]|3[01])\.)"
                                   r"[\d.]+", ip) and valid_ipv4(ip)})


def valid_ipv4(value):
    try:
        ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        return False
    return True


def serve_phone():
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    addresses = lan_addresses(system32)
    print("Relay answered on " + RELAY_URL)
    print("LAN IPv4 (diagnostic): " + (", ".join(addresses) or "unavailable"))
    print("The phone connects through private HTTPS. Keep TCP 8765 closed to the LAN.")

    # An absolute search path keeps the project directory out of executable discovery.
    install = Path(os.environ["ProgramFiles"]) / "Tailscale" / "tailscale.exe"
    candidates = (Path(p) / "tailscale.exe" for p in os.get_exec_path()
                  if Path(p).is_absolute() and Path(p).resolve() != Path.cwd())
    tailscale = next((str(p) for p in (install, *candidates) if p.is_file()), None)
    if not tailscale:
        sys.exit("Install Tailscale on both devices: https://tailscale.com/download")
    try:
        status = json.loads(command_output([tailscale, "status", "--json"]))
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit("Could not read Tailscale status. Open Tailscale on this PC and check that it is running.")
    if status.get("BackendState") != "Running":
        sys.exit("Connect Tailscale on this PC and your iPhone, then run Phone.cmd again.")
    node = status.get("Self") or {}
    dns = node.get("DNSName", "").removesuffix(".").lower()
    if not TAILSCALE_DNS.fullmatch(dns):
        sys.exit("Tailscale did not report a private DNS name. Check MagicDNS and HTTPS in your tailnet.")
    for address in node.get("TailscaleIPs") or []:
        try:
            print(f"Tailscale IP: {ipaddress.ip_address(address)}")
        except ValueError:
            continue
    print(f"iPhone address once Serve is ready: https://{dns}/")
    print(f"Open on this PC to create a pairing code and QR: {RELAY_URL}/#phone={dns}")
    print("Wait for Serve to confirm the HTTPS address below before scanning.")
    print("Enable HTTPS if Tailscale prompts. Keep this window open and use Ctrl+C to stop.")
    print("If the iPhone cannot connect, check its Tailscale connection and tailnet access to HTTPS.")
    sys.stdout.flush()
    try:
        result = subprocess.run([tailscale, "serve", RELAY_URL], cwd=system32)
    except KeyboardInterrupt:
        return
    except OSError:
        sys.exit("Could not start Tailscale Serve. Open Tailscale and try again.")
    if result.returncode:
        print("Serve did not start. See the Tailscale message above.")
        sys.exit(result.returncode)


def main(args):
    if args not in ([], ["--before-model"], ["--phone"]):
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
    if mode == "absent" and args != ["--before-model"]:
        sys.exit("Start Relay in normal mode before using Phone.cmd.")
    if args == ["--phone"]:
        serve_phone()


if __name__ == "__main__":
    main(sys.argv[1:])
