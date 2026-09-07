"""Host-side destination admission for the accepted remote_mcp_strict policy.

This bounded DNS adapter is part of the catalog's already-authorized operation.
It exposes no transport to a plugin and grants no permission. The selected
registered gateway independently pins its HTTPS connection and validates TLS.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import time
from dataclasses import dataclass
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from urllib.parse import urlsplit

from branespace.kernel.domain.agent_tools.facets import AgentToolRemoteEndpointProjection

_UNRESERVED = frozenset(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
_PATH_ASCII = _UNRESERVED | frozenset(b"!$&'()*+,;=:@/")
_BLOCKED = tuple(
    ipaddress.ip_network(value)
    for value in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.88.99.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "168.63.129.16/32",
        "2001::/23",
        "2001:db8::/32",
        "2002::/16",
        "3fff::/20",
    )
)
_V6_GLOBAL = ipaddress.ip_network("2000::/3")


class RemoteNetworkPolicyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("remote_catalog_endpoint_unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class CatalogEndpointPin:
    projection: AgentToolRemoteEndpointProjection
    host: str
    port: int
    addresses: tuple[str, ...]


class CatalogNetworkPolicy:
    """At most four outstanding resolver threads per mounted discovery owner.

    Timeout cannot cancel an OS resolver. Its slot stays occupied until the
    daemon thread exits; there is no replacement resolver or unbounded queue.
    """

    def __init__(self):
        self._slots = BoundedSemaphore(4)

    def prepare(self, projection: AgentToolRemoteEndpointProjection, *, deadline_ns: int):
        try:
            if type(projection) is not AgentToolRemoteEndpointProjection:
                raise ValueError
            host, port = _exact_endpoint(projection.payload["endpoint"])
            return CatalogEndpointPin(
                projection, host, port, self._resolve(host, port, deadline_ns)
            )
        except Exception:
            raise RemoteNetworkPolicyUnavailable from None

    def require_current(self, pin: CatalogEndpointPin, *, deadline_ns: int):
        if (
            type(pin) is not CatalogEndpointPin
            or self.prepare(pin.projection, deadline_ns=deadline_ns) != pin
        ):
            raise RemoteNetworkPolicyUnavailable

    def _resolve(self, host, port, deadline_ns):
        remaining = _remaining(deadline_ns)
        if not self._slots.acquire(blocking=False):
            raise RemoteNetworkPolicyUnavailable
        result = Queue(maxsize=1)

        def resolve():
            try:
                answers = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
                result.put(answers if type(answers) is list and 1 <= len(answers) <= 64 else None)
            except Exception:
                result.put(None)
            finally:
                self._slots.release()

        try:
            Thread(target=resolve, daemon=True).start()
        except Exception:
            self._slots.release()
            raise RemoteNetworkPolicyUnavailable from None
        try:
            answers = result.get(timeout=min(remaining, 5.0))
        except Empty:
            raise RemoteNetworkPolicyUnavailable from None
        if not answers:
            raise RemoteNetworkPolicyUnavailable
        addresses = []
        for family, kind, protocol, _, sockaddr in answers:
            if (
                family not in (socket.AF_INET, socket.AF_INET6)
                or kind != socket.SOCK_STREAM
                or protocol not in (0, socket.IPPROTO_TCP)
                or type(sockaddr) is not tuple
                or len(sockaddr) != (2 if family == socket.AF_INET else 4)
                or sockaddr[1] != port
                or (family == socket.AF_INET6 and sockaddr[2:] != (0, 0))
            ):
                raise RemoteNetworkPolicyUnavailable
            address = _public_address(sockaddr[0])
            if (":" in address) != (family == socket.AF_INET6):
                raise RemoteNetworkPolicyUnavailable
            addresses.append(address)
        _remaining(deadline_ns)
        return tuple(sorted(set(addresses)))


def _remaining(deadline_ns):
    now = time.monotonic_ns()
    if (
        type(deadline_ns) is not int
        or not now < deadline_ns < 2**63
        or deadline_ns - now > 60_000_000_000
    ):
        raise RemoteNetworkPolicyUnavailable
    return (deadline_ns - now) / 1_000_000_000


def _exact_endpoint(value):
    """Require canonical supported syntax without rewriting a granted endpoint."""
    if type(value) is not str or not 1 <= len(value) <= 2048 or not value.startswith("https://"):
        raise ValueError
    if any(not 33 <= ord(char) <= 126 for char in value) or any(char in value for char in "\\?#"):
        raise ValueError
    parsed = urlsplit(value)
    host, port = parsed.hostname, parsed.port or 443
    if (
        not host
        or len(host) > 253
        or parsed.username is not None
        or parsed.password is not None
        or not 1 <= port <= 65535
        or not parsed.path.startswith("/")
    ):
        raise ValueError
    if any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in host.split(".")
    ):
        raise ValueError
    if all(re.fullmatch(r"(?:0x[0-9a-f]+|[0-9]+)", label) for label in host.split(".")):
        raise ValueError
    authority = host if port == 443 else host + ":" + str(port)
    if parsed.netloc != authority:
        raise ValueError
    path = parsed.path
    decoded, canonical = bytearray(), []
    index = 0
    while index < len(path):
        char = path[index]
        if char == "%":
            escape = path[index + 1 : index + 3]
            if len(escape) != 2 or re.fullmatch(r"[0-9A-Fa-f]{2}", escape) is None:
                raise ValueError
            byte = int(escape, 16)
            if byte < 32 or byte == 127 or byte in b"/\\%":
                raise ValueError
            decoded.append(byte)
            canonical.append(chr(byte) if byte in _UNRESERVED else "%" + escape.upper())
            index += 3
        else:
            if ord(char) not in _PATH_ASCII:
                raise ValueError
            decoded.append(ord(char))
            canonical.append(char)
            index += 1
    decoded.decode("utf-8", "strict")
    canonical_path = "".join(canonical)
    if (
        canonical_path != path
        or "//" in path
        or any(part in (".", "..") for part in path.split("/"))
    ):
        raise ValueError
    return host, port


def _public_address(value):
    if type(value) is not str or "%" in value:
        raise RemoteNetworkPolicyUnavailable
    address = ipaddress.ip_address(value)
    if (
        not address.is_global
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or any(address.version == net.version and address in net for net in _BLOCKED)
        or (address.version == 6 and address not in _V6_GLOBAL)
    ):
        raise RemoteNetworkPolicyUnavailable
    return str(address)
