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
import webbrowser


RELAY_PORT = 8765
RELAY_URL = f"http://127.0.0.1:{RELAY_PORT}"
TAILSCALE_DNS = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){2}ts\.net", re.ASCII)


def running_mode():
    """Distinguish an unused port from an offline, old or unresponsive server."""
    try:
        with closing(http.client.HTTPConnection("127.0.0.1", RELAY_PORT, timeout=4)) as conn:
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


def tailscale_executable():
    # An absolute search path keeps the project directory out of executable discovery.
    install = Path(os.environ["ProgramFiles"]) / "Tailscale" / "tailscale.exe"
    candidates = (Path(p) / "tailscale.exe" for p in os.get_exec_path()
                  if Path(p).is_absolute() and Path(p).resolve() != Path.cwd())
    return next((str(p) for p in (install, *candidates) if p.is_file()), None)


def tailscale_node(tailscale):
    if not tailscale:
        raise ValueError("Install Tailscale on both devices: https://tailscale.com/download")
    try:
        status = json.loads(command_output([tailscale, "status", "--json"]))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError("Could not read Tailscale status. Open Tailscale on this PC and check that it is running.") from exc
    if not isinstance(status, dict) or status.get("BackendState") != "Running":
        raise ValueError("Connect Tailscale on this PC and your iPhone, then run Phone.cmd again.")
    node = status.get("Self")
    name = node.get("DNSName") if isinstance(node, dict) else None
    dns = name.removesuffix(".").lower() if isinstance(name, str) else ""
    if not TAILSCALE_DNS.fullmatch(dns):
        raise ValueError("Tailscale did not report a private DNS name. Check MagicDNS and HTTPS in your tailnet.")
    return dns, node


def phone_urls(system32, tailscale):
    """Return one discovery result for the setup window and launcher messages."""
    from access import phone_pairing_urls

    addresses = lan_addresses(system32)
    try:
        dns, node = tailscale_node(tailscale)
    except ValueError as exc:
        return phone_pairing_urls(addresses, None, RELAY_PORT), (), str(exc)
    return phone_pairing_urls(addresses, dns, RELAY_PORT), node.get("TailscaleIPs") or (), None


def serve_phone():
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    tailscale = tailscale_executable()
    urls, tailscale_ips, error = phone_urls(system32, tailscale)
    print("Relay answered on " + RELAY_URL)
    print("LAN URLs (diagnostic only): " + (", ".join(urls["lan"]) or "unavailable"))
    print("The phone connects through private HTTPS. Keep TCP 8765 closed to the LAN.")
    if error:
        sys.exit(error)
    for address in tailscale_ips:
        try:
            print(f"Tailscale IP: {ipaddress.ip_address(address)}")
        except ValueError:
            continue
    tailscale_url = urls["tailscale"]
    dns = tailscale_url.removeprefix("https://").removesuffix("/")
    setup_url = f"{RELAY_URL}/#phone={dns}"
    print(f"iPhone address once Serve is ready: {tailscale_url}")
    print(f"Open on this PC to create a pairing code and QR: {setup_url}")
    print("Wait for Serve to confirm the HTTPS address below before scanning.")
    print("Enable HTTPS if Tailscale prompts. Keep this window open and use Ctrl+C to stop.")
    print("If the iPhone cannot connect, check its Tailscale connection and tailnet access to HTTPS.")
    sys.stdout.flush()
    try:
        webbrowser.open(setup_url, new=2)
    except (OSError, webbrowser.Error):
        pass  # The setup URL above is available if the browser cannot open.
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
