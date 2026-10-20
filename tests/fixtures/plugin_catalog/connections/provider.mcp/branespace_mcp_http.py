"""Private fixed-endpoint HTTPS for MCP; no proxy, redirect, retry, or fallback."""

from __future__ import annotations

import ipaddress
import math
import re
import socket
import ssl
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread
from urllib.parse import urlsplit

from branespace.plugin_api.runtime.remote_connection_context_v1 import is_http_bearer_credential

MAX_BYTES = 1_048_576
MAX_HEADERS = 16_384
_DNS_SLOTS = BoundedSemaphore(4)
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
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


class TransportRejected(RuntimeError):
    def __init__(self):
        super().__init__("mcp_transport_unavailable")


@dataclass(slots=True, repr=False)
class Budget:
    seconds: float = 60.0
    limit: int = MAX_BYTES
    deadline_ns: int = field(init=False)
    used: int = field(default=0, init=False)

    def __post_init__(self):
        if (
            type(self.seconds) not in (int, float)
            or not math.isfinite(self.seconds)
            or not 0 < self.seconds <= 60
            or type(self.limit) is not int
            or not 1 <= self.limit <= MAX_BYTES
        ):
            raise TransportRejected
        self.deadline_ns = time.monotonic_ns() + int(self.seconds * 1_000_000_000)

    def remaining(self):
        value = (self.deadline_ns - time.monotonic_ns()) / 1_000_000_000
        if value <= 0:
            raise TransportRejected
        return value

    def tighten(self, deadline_ns):
        now = time.monotonic_ns()
        if (
            type(deadline_ns) is not int
            or not 0 < deadline_ns < 2**63
            or not now < deadline_ns <= now + 60_000_000_000
        ):
            raise TransportRejected
        self.deadline_ns = min(self.deadline_ns, deadline_ns)
        self.remaining()

    def consume(self, count):
        self.remaining()
        if count < 0 or self.used + count > self.limit:
            raise TransportRejected
        self.used += count


@dataclass(frozen=True, slots=True, repr=False)
class Endpoint:
    host: str
    port: int
    path: str
    authority: str
    addresses: tuple[str, ...]


def public_address(value):
    if type(value) is not str or "%" in value:
        raise TransportRejected
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise TransportRejected from None
    if (
        not address.is_global
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
        or address.is_loopback
        or address.is_link_local
        or any(address.version == net.version and address in net for net in _BLOCKED)
        or (address.version == 6 and address not in ipaddress.ip_network("2000::/3"))
    ):
        raise TransportRejected
    return str(address)


def _resolve(host, port, budget):
    """A timed-out resolver owns its slot until it finishes; no unbounded threads."""
    if not _DNS_SLOTS.acquire(blocking=False):
        raise TransportRejected
    result = Queue(maxsize=1)

    def resolve():
        try:
            answers = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
            # Truncate nothing: an unverifiable or excessive answer set rejects.
            result.put(answers if type(answers) is list and 1 <= len(answers) <= 64 else None)
        except Exception:
            result.put(None)
        finally:
            _DNS_SLOTS.release()

    try:
        Thread(target=resolve, daemon=True).start()
    except Exception:
        _DNS_SLOTS.release()
        raise TransportRejected from None
    try:
        answers = result.get(timeout=budget.remaining())
    except Empty:
        raise TransportRejected from None
    if not answers:
        raise TransportRejected
    addresses = []
    for family, kind, protocol, _, sockaddr in answers:
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or kind != socket.SOCK_STREAM
            or protocol not in (0, socket.IPPROTO_TCP)
            or type(sockaddr) is not tuple
            or len(sockaddr) != (2 if family == socket.AF_INET else 4)
            or sockaddr[1] != port
            or (family == socket.AF_INET6 and (sockaddr[2] != 0 or sockaddr[3] != 0))
        ):
            raise TransportRejected
        address = public_address(sockaddr[0])
        if (":" in address) != (family == socket.AF_INET6):
            raise TransportRejected
        addresses.append(address)
    budget.remaining()
    return tuple(sorted(set(addresses)))


def prepare_endpoint(value, budget):
    try:
        host, port = _canonical_endpoint(value)
        parsed = urlsplit(value)
        return Endpoint(host, port, parsed.path or "/", parsed.netloc, _resolve(host, port, budget))
    except Exception:
        raise TransportRejected from None


def _canonical_endpoint(value):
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
        or parsed.path
        and not parsed.path.startswith("/")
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


def _open_connection(endpoint, budget):
    # Numeric connect is deliberate: no second resolver and no address fallback.
    address = endpoint.addresses[0]
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    connection = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    try:
        connection.settimeout(budget.remaining())
        connection.connect((address, endpoint.port))
        if ipaddress.ip_address(connection.getpeername()[0]) != ipaddress.ip_address(address):
            raise TransportRejected
        tls = ssl.create_default_context()
        connection.settimeout(budget.remaining())
        return tls.wrap_socket(connection, server_hostname=endpoint.host)
    except Exception:
        connection.close()
        raise TransportRejected from None


class Response:
    """Reads bounded HTTP/1.x framing while retaining the exact observed bytes."""

    def __init__(self, connection, budget, *, observed_raw=None):
        self.connection, self.budget = connection, budget
        self.pending = bytearray()
        self.raw = bytearray() if observed_raw is None else observed_raw
        block = self._until(b"\r\n\r\n", MAX_HEADERS)
        lines = block[:-4].split(b"\r\n")
        if not re.fullmatch(rb"HTTP/1\.[01] [1-5][0-9]{2}(?: [\x20-\x7e]*)?", lines[0]):
            raise TransportRejected
        self.status = int(lines[0].split(b" ")[1])
        if self.status < 200:
            raise TransportRejected
        self.headers = {}
        for line in lines[1:]:
            name, separator, value = line.partition(b":")
            if not separator or not _TOKEN.fullmatch(name.decode("ascii", "strict")):
                raise TransportRejected
            key = name.decode("ascii").lower()
            if key in self.headers or any(byte < 32 and byte != 9 or byte > 126 for byte in value):
                raise TransportRejected
            self.headers[key] = value.strip(b" \t").decode("ascii")
        encoding = self.headers.get("content-encoding", "identity").lower()
        if encoding != "identity":
            raise TransportRejected
        content_type = self.headers.get("content-type", "").lower().split(";")
        self.content_type = content_type[0].strip()
        if any(
            part.strip() not in {"charset=utf-8", 'charset="utf-8"'} for part in content_type[1:]
        ):
            raise TransportRejected

    def _receive(self):
        self.connection.settimeout(self.budget.remaining())
        chunk = self.connection.recv(min(16_384, self.budget.limit - self.budget.used + 1))
        self.budget.consume(len(chunk))
        self.raw.extend(chunk)
        self.pending.extend(chunk)
        return bool(chunk)

    def _until(self, delimiter, maximum):
        while True:
            index = self.pending.find(delimiter)
            if index >= 0:
                end = index + len(delimiter)
                if end > maximum:
                    raise TransportRejected
                result = bytes(self.pending[:end])
                del self.pending[:end]
                return result
            if len(self.pending) >= maximum or not self._receive():
                raise TransportRejected

    def _exact(self, count):
        while count:
            if not self.pending and not self._receive():
                raise TransportRejected
            size = min(count, len(self.pending))
            chunk = bytes(self.pending[:size])
            del self.pending[:size]
            count -= size
            yield chunk

    def body(self):
        transfer = self.headers.get("transfer-encoding")
        length = self.headers.get("content-length")
        if transfer is not None:
            if transfer.lower() != "chunked" or length is not None:
                raise TransportRejected
            while True:
                line = self._until(b"\r\n", 128)[:-2]
                if not re.fullmatch(rb"[0-9a-fA-F]{1,8}", line):
                    raise TransportRejected
                count = int(line, 16)
                if count > MAX_BYTES:
                    raise TransportRejected
                if not count:
                    # Trailers cannot supply new routing, framing, or protocol state.
                    if self._until(b"\r\n", 2) != b"\r\n":
                        raise TransportRejected
                    break
                yield from self._exact(count)
                if b"".join(self._exact(2)) != b"\r\n":
                    raise TransportRejected
        elif length is not None:
            if not re.fullmatch(r"[0-9]{1,7}", length) or int(length) > MAX_BYTES:
                raise TransportRejected
            yield from self._exact(int(length))
        else:
            while self.pending or self._receive():
                chunk = bytes(self.pending)
                self.pending.clear()
                yield chunk
        if self.pending:
            raise TransportRejected


@contextmanager
def post(endpoint, body, headers, budget, before_connect, *, observed_raw=None):
    """One POST. The callback fences dispatch and supplies at most one Bearer."""
    connection = None
    try:
        if (
            type(endpoint) is not Endpoint
            or _resolve(endpoint.host, endpoint.port, budget) != endpoint.addresses
        ):
            raise TransportRejected
        bearer = before_connect()
        fields = {
            "Host": endpoint.authority,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Accept-Encoding": "identity",
            "Connection": "close",
            "Content-Length": str(len(body)),
        }
        if set(headers) not in (
            {"MCP-Protocol-Version", "Mcp-Method"},
            {"MCP-Protocol-Version", "Mcp-Method", "Mcp-Name"},
        ):
            raise TransportRejected
        fields.update(headers)
        if bearer is not None:
            if not is_http_bearer_credential(bearer):
                raise TransportRejected
            fields["Authorization"] = "Bearer " + bearer
        if any(
            type(value) is not str or any(ord(char) < 32 or ord(char) > 126 for char in value)
            for value in fields.values()
        ):
            raise TransportRejected
        wire = (
            f"POST {endpoint.path} HTTP/1.1\r\n"
            + "".join(f"{key}: {value}\r\n" for key, value in fields.items())
            + "\r\n"
        ).encode("ascii") + body
        budget.consume(len(wire))
        connection = _open_connection(endpoint, budget)
        connection.settimeout(budget.remaining())
        connection.sendall(wire)
        yield Response(connection, budget, observed_raw=observed_raw)
    except Exception:
        raise TransportRejected from None
    finally:
        if connection is not None:
            connection.close()
