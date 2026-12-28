"""Read-only Windows ARP discovery and TCP checks for explicit local IPv4 hosts.

Call read_arp_neighbors() to list cached addresses, then pass selected addresses
to scan_hosts(). Only RFC 1918 and Tailscale's shared IPv4 range are accepted.
No application data is sent. A port label describes its usual service.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from ipaddress import IPv4Address, IPv4Network
import os
import re
import socket
import subprocess
import sys
from time import perf_counter


_LOCAL_NETWORKS = tuple(
    IPv4Network(network)
    for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
)
_ARP_ROW = re.compile(r"^\s*([\d.]+)\s+((?:[0-9a-f]{2}-){5}[0-9a-f]{2})\s+\S+", re.I)
_MAX_HOSTS = 64
_CONNECT_TIMEOUT_SECONDS = 0.4
_SERVICE_PORTS = (
    (21, "FTP"),
    (80, "HTTP"),
    (443, "HTTPS"),
    (554, "RTSP"),
    (631, "IPP"),
    (990, "Implicit FTPS"),
    (1234, "LM Studio"),
    (1883, "MQTT"),
    (6000, "Bambu camera"),
    (8123, "Home Assistant"),
    (8188, "ComfyUI"),
    (8765, "Relay"),
    (8883, "MQTT over TLS"),
    (9100, "Raw printing"),
)


@dataclass(frozen=True)
class HostHealth:
    """Result of TCP connection checks for one host."""

    host: IPv4Address
    latency_ms: float | None
    open_ports: tuple[int, ...]

    @property
    def reachable(self) -> bool:
        return self.latency_ms is not None


def validate_target(target: str) -> IPv4Address:
    """Return an allowed IPv4 literal or raise ValueError before any network I/O."""
    if not isinstance(target, str):
        raise ValueError("Target must be a private or shared-range IPv4 literal.")
    address = IPv4Address(target.strip())
    if not any(address in network for network in _LOCAL_NETWORKS):
        raise ValueError("Target must be in RFC 1918 or 100.64.0.0/10.")
    return address


def parse_arp_neighbors(output: str) -> tuple[str, ...]:
    """Parse and deduplicate allowed unicast neighbors in Windows arp -a output."""
    neighbors = {}
    for line in output.splitlines():
        match = _ARP_ROW.match(line)
        if not match:
            continue
        target, mac = match.groups()
        if mac == "00-00-00-00-00-00" or int(mac[:2], 16) & 1:
            continue
        try:
            address = validate_target(target)
        except ValueError:
            continue
        neighbors[str(address)] = None
    return tuple(neighbors)


def read_arp_neighbors() -> tuple[str, ...]:
    """Read Windows' cached ARP entries, propagating command errors and timeouts."""
    if sys.platform != "win32":
        raise OSError("Reading the Windows ARP cache requires Windows.")
    arp = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "arp.exe")
    result = subprocess.run(
        [arp, "-a"], capture_output=True, text=True, errors="replace", check=True, timeout=5
    )
    return parse_arp_neighbors(result.stdout)


def _check_host(address: IPv4Address, ports=None) -> HostHealth:
    target = str(address)
    latency = None
    open_ports = []
    for port in ports or tuple(port for port, _ in _SERVICE_PORTS):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as connection:
                connection.settimeout(_CONNECT_TIMEOUT_SECONDS)
                started = perf_counter()
                try:
                    connection.connect((target, port))
                except ConnectionRefusedError:
                    pass
                else:
                    open_ports.append(port)
                elapsed = (perf_counter() - started) * 1000
        except OSError:
            continue
        latency = elapsed if latency is None else min(latency, elapsed)
    return HostHealth(address, latency, tuple(open_ports))


def scan_hosts(targets: str | list[str] | tuple[str, ...], *, ports=None) -> tuple[HostHealth, ...]:
    """Check up to 64 explicit targets using at most eight concurrent hosts.

    All targets are validated before probing. A TCP acceptance or refusal counts
    as a response. Latency is the fastest such TCP response in milliseconds.
    """
    if isinstance(targets, str):
        targets = (targets,)
    if len(targets) > _MAX_HOSTS:
        raise ValueError(f"Specify at most {_MAX_HOSTS} targets per scan.")
    addresses = tuple(dict.fromkeys(validate_target(target) for target in targets))
    if not addresses:
        return ()
    with ThreadPoolExecutor(max_workers=min(8, len(addresses))) as executor:
        if ports is None:
            return tuple(executor.map(_check_host, addresses))
        if not ports or not set(ports) <= dict(_SERVICE_PORTS).keys():
            raise ValueError('Select known device discovery ports.')
        return tuple(executor.map(lambda address: _check_host(address, ports), addresses))


def format_status_table(results: tuple[HostHealth, ...]) -> str:
    """Render host health as Markdown, with a dash for missing latency or ports."""
    rows = ["| Host | Status | Latency | Open Ports |", "| --- | --- | --- | --- |"]
    labels = dict(_SERVICE_PORTS)
    for result in results:
        status = "Reachable" if result.reachable else "No TCP response"
        latency = "-" if result.latency_ms is None else f"{result.latency_ms:.1f} ms"
        ports = ", ".join(f"{port} ({labels[port]})" for port in result.open_ports)
        rows.append(f"| {result.host} | {status} | {latency} | {ports or '-'} |")
    return "\n".join(rows)
