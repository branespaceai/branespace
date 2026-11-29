"""One sealed public-metadata HTTPS GET after acknowledged authorization dispatch.

This concrete transport grants no authority and does not choose its destination.
The dedicated coordinator supplies the exact request, endpoint and live dispatch
participant. No proxy, cookie jar, credential, redirect, retry or alternate IP.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import time
from dataclasses import dataclass
from queue import Queue
from threading import BoundedSemaphore, Lock, Thread
from urllib.parse import urlsplit

from branespace.app.runtime.desktop.tls import client_ca_file
from branespace.app.services.governance.connections.network.public_addresses import (
    PUBLIC_ADDRESS_RULES,
    require_public_address,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthCodeExchangeRequest,
    OAuthMetadataReadRequest,
    OAuthTokenRefreshRequest,
    canonical_oauth_endpoint,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    value_digest,
)

PUBLIC_METADATA_POLICY_ID = "oauth_public_strict.v1"
PUBLIC_METADATA_POLICY = freeze_json_like(
    {
        "schema_version": 1,
        "address_rules": PUBLIC_ADDRESS_RULES,
        "maximum_dns_answers": 32,
        "maximum_outstanding_resolvers": 4,
        "dns_deadline_ms": 5000,
        "connect_tls_deadline_ms": 10000,
        "io_deadline_ms": 10000,
        "operation_deadline_ms": 60000,
        "maximum_document_bytes": 131072,
        "maximum_header_bytes": 16384,
        "maximum_chunk_framing_bytes": 16384,
        "maximum_chunk_size_line_bytes": 128,
        "receive_chunk_bytes": 8192,
        "dns_rechecks": ["before_connect", "before_result_release"],
        "address_choice": "first_sorted_only",
        "tls_minimum": "1.2",
        "tls_identity": "native_ca_and_exact_hostname",
        "tls_alpn": "http/1.1",
        "allow_no_alpn": True,
        "tls_key_logging": False,
        "method": "GET",
        "http_versions": ["HTTP/1.0", "HTTP/1.1"],
        "request_headers": {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "Connection": "close",
            "Host": "exact_canonical_authority",
        },
        "response_statuses": [200, 404],
        "success_content_type": "application/json",
        "accepted_charset": "utf-8",
        "response_framing": [
            "content_length",
            "chunked_without_extensions_or_trailers",
            "connection_close",
        ],
        "header_rules": "ascii_no_folding_duplicates_only_for_www_authenticate",
        "redirects": False,
        "retries": False,
        "ambient_proxy": False,
        "ambient_credentials": False,
        "cookie_jar": False,
        "discovery": "mcp_2026_07_28_bounded_challenge_rfc8414_oidc",
    }
)
PUBLIC_METADATA_POLICY_DIGEST = value_digest(PUBLIC_METADATA_POLICY_ID, PUBLIC_METADATA_POLICY)
PUBLIC_TOKEN_POLICY = freeze_json_like(
    {
        **PUBLIC_METADATA_POLICY,
        "method": "POST",
        "operation_deadline_ms": 30000,
        "maximum_document_bytes": 65536,
        "maximum_request_bytes": 131072,
        "response_statuses": [200, 400, 401],
        "request_headers": {
            **PUBLIC_METADATA_POLICY["request_headers"],
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": "exact_bounded_form_length",
            "Authorization": "registered_client_secret_basic_only",
        },
    }
)
PUBLIC_TOKEN_POLICY_DIGEST = value_digest(PUBLIC_METADATA_POLICY_ID, PUBLIC_TOKEN_POLICY)
MAX_DOCUMENT = PUBLIC_METADATA_POLICY["maximum_document_bytes"]
MAX_HEADERS = PUBLIC_METADATA_POLICY["maximum_header_bytes"]
MAX_FRAMING = PUBLIC_METADATA_POLICY["maximum_chunk_framing_bytes"]
_HEADER_NAME = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


class OAuthMetadataTransportUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("oauth_metadata_transport_unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class OAuthMetadataEndpointPin:
    source_uri: str
    host: str
    port: int
    addresses: tuple[str, ...]


class OAuthPublicDnsResolver:
    """Explicit host-owned pool; timed-out OS resolvers retain their slots."""

    def __init__(self):
        self._slots = BoundedSemaphore(PUBLIC_METADATA_POLICY["maximum_outstanding_resolvers"])

    def resolve(self, host, port, *, remaining):
        seconds = min(PUBLIC_METADATA_POLICY["dns_deadline_ms"] / 1000, remaining())
        if not self._slots.acquire(blocking=False):
            raise OAuthMetadataTransportUnavailable
        result = Queue(maxsize=1)

        def resolve():
            try:
                answers = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
                result.put(
                    answers
                    if type(answers) is list
                    and 1 <= len(answers) <= PUBLIC_METADATA_POLICY["maximum_dns_answers"]
                    else None
                )
            except Exception:
                result.put(None)
            finally:
                self._slots.release()

        try:
            Thread(target=resolve, daemon=True).start()
        except Exception:
            self._slots.release()
            raise OAuthMetadataTransportUnavailable from None
        try:
            answers = result.get(timeout=seconds)
            if not answers:
                raise OAuthMetadataTransportUnavailable
            addresses = []
            for answer in answers:
                if type(answer) is not tuple or len(answer) != 5:
                    raise OAuthMetadataTransportUnavailable
                family, kind, protocol, _, sockaddr = answer
                if (
                    type(family) not in (int, socket.AddressFamily)
                    or family not in (socket.AF_INET, socket.AF_INET6)
                    or type(kind) not in (int, socket.SocketKind)
                    or kind != socket.SOCK_STREAM
                    or type(protocol) is not int
                    or protocol not in (0, socket.IPPROTO_TCP)
                    or type(sockaddr) is not tuple
                    or len(sockaddr) != (2 if family == socket.AF_INET else 4)
                    or type(sockaddr[1]) is not int
                    or sockaddr[1] != port
                    or (
                        family == socket.AF_INET6
                        and (
                            sockaddr[2:] != (0, 0)
                            or any(type(value) is not int for value in sockaddr[2:])
                        )
                    )
                ):
                    raise OAuthMetadataTransportUnavailable
                address = require_public_address(sockaddr[0])
                if (":" in address) != (family == socket.AF_INET6):
                    raise OAuthMetadataTransportUnavailable
                addresses.append(address)
            remaining()
            return tuple(sorted(set(addresses)))
        except Exception:
            raise OAuthMetadataTransportUnavailable from None


class OAuthMetadataHttpTransport:
    _request_types = (OAuthMetadataReadRequest,)
    _policy = PUBLIC_METADATA_POLICY

    def __init__(self, *, request, source_uri, resolver, require_authorized_dispatch):
        try:
            if (
                type(request) not in self._request_types
                or type(resolver) is not OAuthPublicDnsResolver
                or not callable(require_authorized_dispatch)
                or canonical_oauth_endpoint(source_uri) != source_uri
            ):
                raise OAuthMetadataTransportUnavailable
            self._request, self._uri, self._resolver = request, source_uri, resolver
            self._admitted = require_authorized_dispatch
            self._deadline_ns = (
                time.monotonic_ns()
                + max(
                    0,
                    request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000,
                )
                * 1_000_000
            )
            self._lock, self._attempted = Lock(), False
            self._pin = None
            self._remaining()
        except Exception:
            raise OAuthMetadataTransportUnavailable from None

    def __repr__(self):
        return "<sealed public metadata transport>"

    def __reduce_ex__(self, protocol):
        raise TypeError("oauth_metadata_transport_not_serializable")

    def _remaining(self):
        wall = self._request.payload["deadline_epoch_ms"] - time.time_ns() // 1_000_000
        mono = (self._deadline_ns - time.monotonic_ns()) / 1_000_000_000
        if not 0 < wall <= self._policy["operation_deadline_ms"] or mono <= 0:
            raise OAuthMetadataTransportUnavailable
        return min(wall / 1000, mono)

    def _require_dispatch(self):
        self._remaining()
        if self._admitted(self._request, self._uri) is not None:
            raise OAuthMetadataTransportUnavailable
        self._remaining()

    def _resolve(self):
        self._require_dispatch()
        parsed = urlsplit(self._uri)
        return OAuthMetadataEndpointPin(
            self._uri,
            parsed.hostname,
            parsed.port or 443,
            self._resolver.resolve(parsed.hostname, parsed.port or 443, remaining=self._remaining),
        )

    def get_once(self):
        if self._policy is not PUBLIC_METADATA_POLICY:
            raise OAuthMetadataTransportUnavailable
        return self._send_once()

    def _send_once(self, *, body=None, authorization=None):
        connection = None
        wire = None
        try:
            with self._lock:
                if self._attempted:
                    raise OAuthMetadataTransportUnavailable
                self._attempted = True
            # The participant proves the durable dispatch before even DNS.
            pin = self._resolve()
            self._pin = pin
            if self._resolve() != pin:
                raise OAuthMetadataTransportUnavailable
            self._require_dispatch()
            connection = self._open_connection(pin)
            self._require_dispatch()
            parsed = urlsplit(self._uri)
            header = (
                f"{self._policy['method']} {parsed.path or '/'} HTTP/1.1\r\nHost: {parsed.netloc}\r\n"
                "Accept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n"
            )
            if "MCP-Protocol-Version" in self._policy["request_headers"]:
                header += f"MCP-Protocol-Version: {self._policy['request_headers']['MCP-Protocol-Version']}\r\n"
            if self._policy["method"] == "POST":
                header += (
                    f"Content-Type: {self._policy['request_headers']['Content-Type']}\r\n"
                    f"Content-Length: {len(body)}\r\n"
                )
                if authorization is not None:
                    header += f"Authorization: {authorization}\r\n"
            wire = (header + "\r\n").encode("ascii") + (body or b"")
            header = None
            connection.settimeout(
                min(PUBLIC_METADATA_POLICY["io_deadline_ms"] / 1000, self._remaining())
            )
            connection.sendall(wire)
            response = _MetadataResponse(
                connection, self._remaining, maximum_document=self._policy["maximum_document_bytes"]
            )
            if response.status not in self._policy["response_statuses"]:
                raise OAuthMetadataTransportUnavailable
            body = response.body()
            if (
                not getattr(self, "_capture_challenge", False)
                and (response.status in (200, 201) or self._policy["method"] == "POST")
                and response.content_type != "application/json"
            ):
                raise OAuthMetadataTransportUnavailable
            # _resolve checks current dispatch before the final DNS effect.
            # Its post-response check also gates this result-release sequence.
            if self._resolve() != pin:
                raise OAuthMetadataTransportUnavailable
            self._require_dispatch()
            if getattr(self, "_capture_challenge", False):
                return response.status, b"", response.headers.get("www-authenticate")
            return (
                response.status,
                body if response.status in (200, 201) or self._policy["method"] == "POST" else b"",
            )
        except Exception:
            raise OAuthMetadataTransportUnavailable from None
        finally:
            wire = body = authorization = None
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    raise OAuthMetadataTransportUnavailable from None

    def _open_connection(self, pin):
        return open_oauth_pinned_connection(pin, remaining=self._remaining)


def open_oauth_pinned_connection(pin, *, remaining):
    """One numeric connection; verified original TLS host, no ambient proxy or fallback."""
    address = pin.addresses[0]
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    connection = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
    stage_end = time.monotonic_ns() + min(10, remaining()) * 1_000_000_000

    def stage_remaining():
        value = min(remaining(), (stage_end - time.monotonic_ns()) / 1_000_000_000)
        if value <= 0:
            raise OAuthMetadataTransportUnavailable
        return value

    try:
        connection.settimeout(stage_remaining())
        connection.connect((address, pin.port))
        if ipaddress.ip_address(connection.getpeername()[0]) != ipaddress.ip_address(address):
            raise OAuthMetadataTransportUnavailable
        # Direct construction avoids create_default_context's ambient SSLKEYLOGFILE hook.
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ca_file = client_ca_file()
        if ca_file is None:
            context.load_default_certs(ssl.Purpose.SERVER_AUTH)
        else:
            context.load_verify_locations(cafile=ca_file)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.set_alpn_protocols(["http/1.1"])
        if (
            not context.check_hostname
            or context.verify_mode != ssl.CERT_REQUIRED
            or context.keylog_filename is not None
        ):
            raise OAuthMetadataTransportUnavailable
        connection.settimeout(stage_remaining())
        secured = context.wrap_socket(connection, server_hostname=pin.host)
        try:
            stage_remaining()
            if secured.selected_alpn_protocol() not in (None, "http/1.1"):
                raise OAuthMetadataTransportUnavailable
        except Exception:
            secured.close()
            raise
        return secured
    except Exception:
        connection.close()
        raise OAuthMetadataTransportUnavailable from None


class OAuthTokenHttpTransport(OAuthMetadataHttpTransport):
    """Fixed token POST using the same DNS/TLS discipline and a distinct sealed policy."""

    _request_types = (OAuthCodeExchangeRequest, OAuthTokenRefreshRequest)
    _policy = PUBLIC_TOKEN_POLICY

    def __repr__(self):
        return "<sealed token transport>"

    def post_once(self, *, body, authorization=None):
        if (
            type(body) is not bytes
            or not 1 <= len(body) <= PUBLIC_TOKEN_POLICY["maximum_request_bytes"]
            or not body.isascii()
            or (
                authorization is not None
                and (
                    type(authorization) is not str
                    or len(authorization) > 49152
                    or re.fullmatch(r"Basic [A-Za-z0-9+/]+={0,2}", authorization) is None
                )
            )
        ):
            raise OAuthMetadataTransportUnavailable
        return self._send_once(body=body, authorization=authorization)


class _MetadataResponse:
    """Validate every HTTP/1.x header line and retain only the fields used below."""

    _fields = {
        "content-type",
        "content-length",
        "transfer-encoding",
        "content-encoding",
        "www-authenticate",
    }

    def __init__(self, connection, remaining, *, maximum_document=MAX_DOCUMENT):
        self.connection, self.remaining = connection, remaining
        self.maximum_document = maximum_document
        self.pending, self.received, self.framing = bytearray(), 0, 0
        block = self._until(b"\r\n\r\n", MAX_HEADERS)
        lines = block[:-4].split(b"\r\n")
        if not re.fullmatch(rb"HTTP/1\.[01] [1-5][0-9]{2}(?: [\x20-\x7e]*)?", lines[0]):
            raise OAuthMetadataTransportUnavailable
        self.status, self.headers = int(lines[0].split(b" ")[1]), {}
        for line in lines[1:]:
            name, separator, value = line.partition(b":")
            if (
                not separator
                or not _HEADER_NAME.fullmatch(name)
                or any(byte < 32 and byte != 9 or byte > 126 for byte in value)
            ):
                raise OAuthMetadataTransportUnavailable
            key = name.decode("ascii").lower()
            if key not in self._fields:
                continue
            if key == "www-authenticate" and key in self.headers:
                self.headers[key] += ", " + value.strip(b" \t").decode("ascii")
                continue
            if key in self.headers:
                raise OAuthMetadataTransportUnavailable
            self.headers[key] = value.strip(b" \t").decode("ascii")
        if self.headers.get("content-encoding", "identity").lower() != "identity":
            raise OAuthMetadataTransportUnavailable
        media = self.headers.get("content-type", "").lower().split(";")
        self.content_type = media[0].strip()
        if any(part.strip() not in ("charset=utf-8", 'charset="utf-8"') for part in media[1:]):
            raise OAuthMetadataTransportUnavailable

    def _receive(self):
        self.connection.settimeout(
            min(PUBLIC_METADATA_POLICY["io_deadline_ms"] / 1000, self.remaining())
        )
        chunk = self.connection.recv(
            min(
                PUBLIC_METADATA_POLICY["receive_chunk_bytes"],
                self.maximum_document + MAX_HEADERS + MAX_FRAMING - self.received + 1,
            )
        )
        self.received += len(chunk)
        if self.received > self.maximum_document + MAX_HEADERS + MAX_FRAMING:
            raise OAuthMetadataTransportUnavailable
        self.pending.extend(chunk)
        self.remaining()
        return bool(chunk)

    def _until(self, delimiter, maximum):
        while True:
            index = self.pending.find(delimiter)
            if index >= 0:
                end = index + len(delimiter)
                if end > maximum:
                    raise OAuthMetadataTransportUnavailable
                result = bytes(self.pending[:end])
                del self.pending[:end]
                return result
            if len(self.pending) >= maximum or not self._receive():
                raise OAuthMetadataTransportUnavailable

    def _exact(self, count):
        result = bytearray()
        while len(result) < count:
            if not self.pending and not self._receive():
                raise OAuthMetadataTransportUnavailable
            size = min(count - len(result), len(self.pending))
            result.extend(self.pending[:size])
            del self.pending[:size]
        return bytes(result)

    def body(self):
        transfer, length = self.headers.get("transfer-encoding"), self.headers.get("content-length")
        body = bytearray()
        if transfer is not None:
            if transfer.lower() != "chunked" or length is not None:
                raise OAuthMetadataTransportUnavailable
            while True:
                line = self._until(b"\r\n", PUBLIC_METADATA_POLICY["maximum_chunk_size_line_bytes"])
                self.framing += len(line) + 2
                if self.framing > MAX_FRAMING or not re.fullmatch(rb"[0-9a-fA-F]{1,8}\r\n", line):
                    raise OAuthMetadataTransportUnavailable
                count = int(line[:-2], 16)
                if len(body) + count > self.maximum_document:
                    raise OAuthMetadataTransportUnavailable
                if not count:
                    if self._exact(2) != b"\r\n":
                        raise OAuthMetadataTransportUnavailable
                    break
                body.extend(self._exact(count))
                if self._exact(2) != b"\r\n":
                    raise OAuthMetadataTransportUnavailable
        elif length is not None:
            if not re.fullmatch(r"[0-9]{1,7}", length) or int(length) > self.maximum_document:
                raise OAuthMetadataTransportUnavailable
            body.extend(self._exact(int(length)))
        else:
            while self.pending or self._receive():
                body.extend(self.pending)
                self.pending.clear()
                if len(body) > self.maximum_document:
                    raise OAuthMetadataTransportUnavailable
        if self.pending:
            raise OAuthMetadataTransportUnavailable
        return bytes(body)
