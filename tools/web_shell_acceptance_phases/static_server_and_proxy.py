"""Installed static-server and reverse-proxy acceptance phase."""

from __future__ import annotations

import http.client
import re
from collections.abc import Mapping
from urllib.parse import urlsplit

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError
from tools.web_shell.artifact.web_shell_artifact import (
    WebShellArtifactError,
    validate_manifest_bytes,
)
from tools.web_shell_acceptance_phases.contracts import (
    AcceptanceContext,
    phase_evidence,
)
from tools.web_shell_acceptance_phases.http import (
    HttpObservation,
    SecretText,
    create_agent_session,
    raw_exchange,
    redeem_command_handoff,
    request,
)
from tools.web_shell_acceptance_phases.runtime import TrustedLaunch, installed_web_shell

_HASHED_ASSET = re.compile(r"(?:^|/)[^/]+-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+\Z")
_SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'none'", "frame-ancestors 'none'"),
    "Cross-Origin-Opener-Policy": ("same-origin",),
    "Cross-Origin-Resource-Policy": ("same-origin",),
    "Permissions-Policy": ("camera=()", "microphone=()", "geolocation=()"),
    "Referrer-Policy": ("no-referrer",),
    "X-Content-Type-Options": ("nosniff",),
    "X-Frame-Options": ("DENY",),
}
_ASSET_MIME_TYPES = {
    "css": "text/css; charset=utf-8",
    "gif": "image/gif",
    "ico": "image/x-icon",
    "jpeg": "image/jpeg",
    "jpg": "image/jpeg",
    "js": "text/javascript; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "map": "application/json; charset=utf-8",
    "mjs": "text/javascript; charset=utf-8",
    "png": "image/png",
    "svg": "image/svg+xml",
    "txt": "text/plain; charset=utf-8",
    "wasm": "application/wasm",
    "webp": "image/webp",
    "woff": "font/woff",
    "woff2": "font/woff2",
}
_MAX_PROXY_REQUEST_BYTES = 16 * 1024 * 1024


def run(context: AcceptanceContext) -> Mapping[str, object]:
    asset = _artifact_asset(context)
    with installed_web_shell(context) as product:
        launch = product.launch
        static_count = _require_static_semantics(launch.origin, asset)
        rejection_count = _require_request_rejections(launch.origin)
        authority: SecretText | None = None
        try:
            authority = redeem_command_handoff(launch)
            proxy_count = _require_proxy_semantics(launch, authority)
        finally:
            authority = None
    return phase_evidence(
        "static_server_and_proxy",
        {
            "archive_member_policy": True,
            "asset_semantics_count": static_count,
            "proxy_semantics_count": proxy_count,
            "request_rejection_count": rejection_count,
            "shutdown_clean": True,
            "stream_delivery": True,
        },
    )


def _artifact_asset(context: AcceptanceContext) -> str:
    workspace = context.artifact_workspace
    if workspace is None:
        raise WebShellAcceptanceError("Web Shell artifact workspace is unavailable")
    try:
        identity = workspace.validate_selected_artifact(context.captures["shell_archive"].contents)
        manifest = validate_manifest_bytes(identity.manifest_bytes)
    except WebShellArtifactError as exc:
        raise WebShellAcceptanceError("installed Shell archive policy failed") from exc
    assets = manifest.get("assets")
    files = assets.get("files") if type(assets) is dict else None
    if type(files) is not list:
        raise WebShellAcceptanceError("installed Shell asset inventory was invalid")
    candidates = []
    for record in files:
        item = record.get("path") if type(record) is dict else None
        if (
            type(item) is str
            and _HASHED_ASSET.search(item)
            and item.rsplit(".", 1)[-1].lower() in _ASSET_MIME_TYPES
        ):
            candidates.append(item)
    if not candidates:
        raise WebShellAcceptanceError("installed Shell has no immutable hashed asset")
    return sorted(candidates)[0]


def _require_static_semantics(origin: str, asset: str) -> int:
    root = request(origin, "GET", "/")
    if root.status != 200 or b"<!doctype html" not in root.body.lower():
        raise WebShellAcceptanceError("installed Shell host document failed")
    root.require_no_store()
    _require_security_headers(root)
    if root.header("Content-Type") != "text/html; charset=utf-8":
        raise WebShellAcceptanceError("installed Shell host MIME type failed")

    head = request(origin, "HEAD", f"/{asset}")
    expected_mime = _ASSET_MIME_TYPES[asset.rsplit(".", 1)[-1].lower()]
    if (
        head.status != 200
        or head.body
        or head.header("Cache-Control") != "public, max-age=31536000, immutable"
        or head.header("Content-Type") != expected_mime
    ):
        raise WebShellAcceptanceError("installed Shell immutable asset semantics failed")
    _require_security_headers(head)

    spa = request(
        origin,
        "GET",
        "/acceptance/static-route",
        headers={"Accept": "text/html"},
    )
    if spa.status != 200 or b"<!doctype html" not in spa.body.lower():
        raise WebShellAcceptanceError("installed Shell SPA routing failed")
    spa.require_no_store()
    _require_security_headers(spa)
    return 3


def _require_request_rejections(origin: str) -> int:
    cases = (
        ("GET", "/missing.js", b"", 404),
        ("GET", "/%2e%2e/server.py", b"", 404),
        ("GET", "/..%2fserver.py", b"", 404),
        ("GET", "/%5c..%5cserver.py", b"", 404),
        ("POST", "/", b"{}", 405),
        ("TRACE", "/api/v1/status", b"", 405),
    )
    for method, target, body, expected in cases:
        response = request(origin, method, target, body=body)
        if response.status != expected:
            raise WebShellAcceptanceError("installed Shell request rejection failed")
        response.require_no_store()
        _require_security_headers(response)

    parsed = urlsplit(origin)
    expected_host = parsed.netloc
    wrong_host = raw_exchange(
        origin,
        b"GET / HTTP/1.1\r\nHost: attacker.invalid\r\nConnection: close\r\n\r\n",
    )
    duplicate_host = raw_exchange(
        origin,
        (
            "GET / HTTP/1.1\r\n"
            f"Host: {expected_host}\r\n"
            "Host: attacker.invalid\r\nConnection: close\r\n\r\n"
        ).encode("ascii"),
    )
    oversized = raw_exchange(
        origin,
        (
            "POST /api/v1/shell/authority-handoff HTTP/1.1\r\n"
            f"Host: {expected_host}\r\n"
            f"Content-Length: {_MAX_PROXY_REQUEST_BYTES + 1}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii"),
    )
    _require_raw_rejection(wrong_host, expected_status=421)
    _require_raw_rejection(duplicate_host, expected_status=421)
    _require_raw_rejection(oversized, expected_status=413)
    return len(cases) + 3


def _require_proxy_semantics(launch: TrustedLaunch, authority: SecretText) -> int:
    origin = launch.origin
    status = request(
        origin,
        "GET",
        "/api/v1/status?acceptance=proxy",
        headers={
            "Authorization": authority.bearer(),
            "Proxy-Authorization": "Bearer nonsecret-proxy-marker",
        },
    )
    if status.status != 200 or set(status.json_object()) != {"healthy", "checks"}:
        raise WebShellAcceptanceError("installed Shell Core proxy failed")
    status.require_no_store()
    _require_security_headers(status)
    if (
        b"nonsecret-proxy-marker" in status.body
        or status.header("Authorization") is not None
        or status.header("Proxy-Authorization") is not None
    ):
        raise WebShellAcceptanceError("installed Shell proxy reflected sensitive headers")

    invalid_query = request(
        origin,
        "GET",
        "/api/v1/agent-sessions?limit=0",
        headers={"Authorization": authority.bearer()},
    )
    if invalid_query.status != 422:
        raise WebShellAcceptanceError("installed Shell proxy query preservation failed")
    invalid_query.require_no_store()
    _require_security_headers(invalid_query)

    session_id, created = create_agent_session(launch, authority)
    _require_security_headers(created)
    _require_stream_delivery(origin, session_id, authority)
    return 4


def _require_stream_delivery(origin: str, session_id: str, authority: SecretText) -> None:
    parsed = urlsplit(origin)
    port = parsed.port
    if port is None:
        raise WebShellAcceptanceError("installed Shell stream origin was invalid")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8.0)
    try:
        connection.request(
            "GET",
            f"/api/v1/agent-sessions/{session_id}/stream?limit=1",
            headers={
                "Host": parsed.netloc,
                "Authorization": authority.bearer(),
                "Accept": "text/event-stream",
            },
        )
        response = connection.getresponse()
        if response.status != 200:
            raise WebShellAcceptanceError("installed Shell stream proxy failed")
        cache = response.getheader("Cache-Control")
        content_type = response.getheader("Content-Type") or ""
        first = bytearray()
        while b"\n\n" not in first and len(first) <= 256 * 1024:
            chunk = response.read1(256 * 1024 + 1 - len(first))
            if not chunk:
                break
            first.extend(chunk)
        if (
            type(cache) is not str
            or "no-store" not in {item.strip().casefold() for item in cache.split(",")}
            or not content_type.startswith("text/event-stream")
            or len(first) > 256 * 1024
            or b"event: session\n" not in first
            or b"data: " not in first
        ):
            raise WebShellAcceptanceError("installed Shell stream semantics failed")
        for name, expected in _SECURITY_HEADERS.items():
            value = response.getheader(name)
            if value is None or any(fragment not in value for fragment in expected):
                raise WebShellAcceptanceError("installed Shell stream security headers failed")
    except WebShellAcceptanceError:
        raise
    except (ConnectionError, OSError, TimeoutError, http.client.HTTPException) as exc:
        raise WebShellAcceptanceError("installed Shell stream probe failed") from exc
    finally:
        connection.close()


def _require_security_headers(response: object) -> None:
    if not hasattr(response, "header"):
        raise WebShellAcceptanceError("installed Shell security headers were invalid")
    for name, expected in _SECURITY_HEADERS.items():
        value = response.header(name)
        if value is None or any(fragment not in value for fragment in expected):
            raise WebShellAcceptanceError("installed Shell security headers failed")


def _require_raw_rejection(contents: bytes, *, expected_status: int) -> None:
    head, separator, body = contents.partition(b"\r\n\r\n")
    lines = head.split(b"\r\n")
    expected_prefix = f"HTTP/1.1 {expected_status} ".encode("ascii")
    if separator != b"\r\n\r\n" or not lines or not lines[0].startswith(expected_prefix):
        raise WebShellAcceptanceError("installed Shell raw request rejection failed")
    headers: list[tuple[str, str]] = []
    try:
        for line in lines[1:]:
            name, delimiter, value = line.partition(b":")
            if delimiter != b":" or not name or value[:1] not in {b" ", b"\t"}:
                raise ValueError("invalid HTTP header")
            headers.append(
                (
                    name.decode("ascii", errors="strict"),
                    value.decode("latin-1", errors="strict").strip(),
                )
            )
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebShellAcceptanceError("installed Shell raw response was invalid") from exc
    response = HttpObservation(
        status=expected_status,
        headers=tuple(headers),
        body=body,
    )
    response.require_no_store()
    _require_security_headers(response)


__all__ = ("run",)
