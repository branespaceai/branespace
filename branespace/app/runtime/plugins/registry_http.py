from __future__ import annotations

import http.client
import ipaddress
import math
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from typing import Any, Protocol
from urllib.parse import urlsplit

from branespace.app.runtime.desktop.tls import client_ca_file
from branespace.app.services.extensions.registry import (
    REGISTRY_READ_TIMEOUT_SECONDS,
    RegistryHttpResponse,
    RegistryTransportError,
    canonicalize_registry_base_url,
)


class RegistryAddressResolver(Protocol):
    def resolve(self, host: str, port: int) -> Sequence[str]: ...


class SocketRegistryAddressResolver:
    def resolve(self, host: str, port: int) -> tuple[str, ...]:
        try:
            records = socket.getaddrinfo(
                host,
                port,
                family=socket.AF_UNSPEC,
                type=socket.SOCK_STREAM,
            )
        except OSError as exc:
            raise RegistryTransportError("registry host resolution failed.") from exc
        addresses = tuple(dict.fromkeys(record[4][0] for record in records))
        if not addresses:
            raise RegistryTransportError("registry host resolution returned no addresses.")
        return addresses


class _RejectRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        request: urllib.request.Request,
        file_pointer: Any,
        code: int,
        message: str,
        headers: Any,
        new_url: str,
    ) -> None:
        return None


class UrllibRegistryReadTransport:
    """Single-read urllib transport.

    DNS results are screened immediately before the request. urllib performs its
    own connection-time resolution, so this preflight is not a DNS pin and does
    not claim DNS-rebinding resistance.
    """

    def __init__(
        self,
        *,
        opener: urllib.request.OpenerDirector | None = None,
        resolver: RegistryAddressResolver | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._opener = opener or _build_registry_opener()
        self._resolver = resolver or SocketRegistryAddressResolver()
        self._clock = clock or time.monotonic

    def get(
        self,
        url: str,
        *,
        max_bytes: int,
        timeout_seconds: float,
    ) -> RegistryHttpResponse:
        if type(max_bytes) is not int or max_bytes < 1:
            raise RegistryTransportError("registry response byte limit is invalid.")
        if timeout_seconds != REGISTRY_READ_TIMEOUT_SECONDS:
            raise RegistryTransportError("registry reads must use the fixed five-second timeout.")
        started_at = self._clock()
        if not math.isfinite(started_at):
            raise RegistryTransportError("registry monotonic clock is invalid.")
        deadline = started_at + timeout_seconds
        _validate_registry_destination(url, resolver=self._resolver)
        request = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "Connection": "close",
                "User-Agent": "branespace-registry-client/1.0",
            },
        )
        try:
            response = self._opener.open(
                request,
                timeout=_remaining_seconds(deadline=deadline, clock=self._clock),
            )
            with response:
                return _read_response(
                    response,
                    requested_url=url,
                    max_bytes=max_bytes,
                    deadline=deadline,
                    clock=self._clock,
                )
        except RegistryTransportError:
            raise
        except urllib.error.HTTPError as exc:
            raise RegistryTransportError(f"registry GET returned HTTP status {exc.code}.") from exc
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            raise RegistryTransportError("registry GET failed.") from exc


def _build_registry_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _RejectRedirects(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=client_ca_file())),
    )


def _validate_registry_destination(
    url: str,
    *,
    resolver: RegistryAddressResolver,
) -> None:
    try:
        parts = urlsplit(url)
        if not parts.hostname:
            raise ValueError
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        origin = f"{parts.scheme}://{parts.netloc}"
        canonicalize_registry_base_url(
            origin,
            allow_insecure_http=parts.scheme.lower() == "http",
        )
    except (ValueError, RegistryTransportError) as exc:
        raise RegistryTransportError("registry GET URL is invalid.") from exc
    except Exception as exc:
        raise RegistryTransportError("registry GET URL is invalid.") from exc

    host = parts.hostname
    try:
        numeric = ipaddress.ip_address(host)
    except ValueError:
        addresses = resolver.resolve(host, port)
        if not addresses:
            raise RegistryTransportError(
                "registry host resolution returned no addresses."
            ) from None
        for address in addresses:
            try:
                _require_allowed_registry_address(ipaddress.ip_address(address))
            except ValueError as exc:
                raise RegistryTransportError(
                    "registry host resolution returned an invalid address."
                ) from exc
    else:
        _require_allowed_registry_address(numeric)


def _require_allowed_registry_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> None:
    mapped = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
    if mapped is not None:
        _require_allowed_registry_address(mapped)
        return
    if address.is_loopback:
        return
    if (
        address.is_unspecified
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
    ):
        raise RegistryTransportError(
            "registry destination address belongs to a prohibited network class."
        )


def _read_response(
    response: Any,
    *,
    requested_url: str,
    max_bytes: int,
    deadline: float,
    clock: Callable[[], float],
) -> RegistryHttpResponse:
    _remaining_seconds(deadline=deadline, clock=clock)
    status = response.getcode()
    final_url = response.geturl()
    if type(status) is not int or status != 200:
        raise RegistryTransportError("registry GET must return HTTP status 200.")
    if final_url != requested_url:
        raise RegistryTransportError("registry GET redirects are not permitted.")

    headers = response.headers
    content_type = headers.get("Content-Type", "")
    media_type = content_type.partition(";")[0].strip().lower()
    if media_type != "application/json":
        raise RegistryTransportError("registry GET must return application/json.")
    content_encoding = headers.get("Content-Encoding")
    if content_encoding is not None and content_encoding.strip().lower() != "identity":
        raise RegistryTransportError("registry GET content encoding is unsupported.")

    content_lengths = headers.get_all("Content-Length", [])
    if len(content_lengths) > 1:
        raise RegistryTransportError("registry GET returned ambiguous content length.")
    if content_lengths:
        try:
            declared_length = int(content_lengths[0], 10)
        except (TypeError, ValueError) as exc:
            raise RegistryTransportError("registry GET content length is invalid.") from exc
        if declared_length < 0 or declared_length > max_bytes:
            raise RegistryTransportError("registry GET body exceeds the supported limit.")

    body = _read_bounded_body(
        response,
        max_bytes=max_bytes,
        expected_bytes=declared_length if content_lengths else None,
        deadline=deadline,
        clock=clock,
    )
    if not body:
        raise RegistryTransportError("registry GET body exceeds the supported limit.")
    if content_lengths and len(body) != declared_length:
        raise RegistryTransportError("registry GET body length does not match its header.")
    return RegistryHttpResponse(
        requested_url=requested_url,
        final_url=final_url,
        status=status,
        content_type=content_type,
        content_encoding=content_encoding,
        body=body,
    )


def _read_bounded_body(
    response: Any,
    *,
    max_bytes: int,
    expected_bytes: int | None,
    deadline: float,
    clock: Callable[[], float],
) -> bytes:
    chunks: list[bytes] = []
    total = 0
    read = getattr(response, "read1", None)
    if not callable(read):
        read = getattr(response, "read", None)
    if not callable(read):
        raise RegistryTransportError("registry GET response body is unreadable.")

    while total <= max_bytes:
        if expected_bytes is not None and total >= expected_bytes:
            break
        if total and _response_body_is_closed(response):
            break
        remaining_seconds = _remaining_seconds(deadline=deadline, clock=clock)
        _set_response_read_timeout(response, remaining_seconds)
        chunk = read(min(64 * 1024, max_bytes + 1 - total))
        _remaining_seconds(deadline=deadline, clock=clock)
        if type(chunk) is not bytes:
            raise RegistryTransportError("registry GET response body is invalid.")
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
    if total > max_bytes:
        raise RegistryTransportError("registry GET body exceeds the supported limit.")
    return b"".join(chunks)


def _response_body_is_closed(response: Any) -> bool:
    is_closed = getattr(response, "isclosed", None)
    return bool(is_closed()) if callable(is_closed) else False


def _remaining_seconds(*, deadline: float, clock: Callable[[], float]) -> float:
    current = clock()
    if not math.isfinite(current):
        raise RegistryTransportError("registry monotonic clock is invalid.")
    remaining = deadline - current
    if remaining <= 0:
        raise RegistryTransportError("registry GET exceeded its five-second deadline.")
    return remaining


def _set_response_read_timeout(response: Any, timeout_seconds: float) -> None:
    injected_setter = getattr(response, "set_read_timeout", None)
    if callable(injected_setter):
        injected_setter(timeout_seconds)
        return

    stream = getattr(response, "fp", None)
    raw_stream = getattr(stream, "raw", None)
    response_socket = getattr(raw_stream, "_sock", None)
    set_timeout = getattr(response_socket, "settimeout", None)
    if not callable(set_timeout):
        raise RegistryTransportError("registry GET cannot enforce its response-read deadline.")
    try:
        set_timeout(timeout_seconds)
    except OSError as exc:
        raise RegistryTransportError(
            "registry GET could not enforce its response-read deadline."
        ) from exc


__all__ = [
    "RegistryAddressResolver",
    "SocketRegistryAddressResolver",
    "UrllibRegistryReadTransport",
]
