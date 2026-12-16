"""Bounded same-origin HTTP serving and loopback Core proxy for the Web Shell."""

from __future__ import annotations

import base64
import errno
import hashlib
import http.client
import re
import socket
import socketserver
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import SplitResult, unquote_to_bytes, urlsplit

from _web_shell_artifact import ArtifactAssets, ArtifactError

MAX_REQUEST_HEADER_BYTES = 64 * 1024
MAX_STATIC_REQUEST_PATH_BYTES = 2048
MAX_PROXY_REQUEST_BYTES = 16 * 1024 * 1024
MAX_PROXY_RESPONSE_BYTES = 256 * 1024 * 1024
PROXY_TIMEOUT_SECONDS = 60.0
SETUP_RESPONSE_TIMEOUT_SECONDS = 15 * 60.0
_SETUP_RESPONSE_PATHS = frozenset(
    {
        "/api/v1/storage-setup/inspect",
        "/api/v1/onboarding/prepare-provider",
        "/api/v1/onboarding/apply",
        "/api/v1/onboarding/apply-chat-only",
    }
)
PLUGIN_VIEW_HOST_PATH = "plugin-view-host.html"
PLUGIN_APP_HOST_PATH = "plugin-app-host.html"
PLUGIN_WORKER_APP_HOST_PATH = "plugin-worker-app-host.html"
PLUGIN_APP_BOOTSTRAP_PATH = "plugin-app-bootstrap.js"
_PLUGIN_ACTIVATION_PATH = re.compile(
    r"/api/v1/plugins/[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*/activate"
)
_FIXED_PLUGIN_PATHS = frozenset(
    {
        PLUGIN_VIEW_HOST_PATH,
        PLUGIN_APP_HOST_PATH,
        PLUGIN_WORKER_APP_HOST_PATH,
        PLUGIN_APP_BOOTSTRAP_PATH,
    }
)
PLUGIN_VIEW_CHILD_CSP = (
    "default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; "
    "style-src 'unsafe-inline'; img-src data:; connect-src 'none'; "
    "font-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none'; "
    "worker-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
)

_HASHED_ASSET_PATTERN = re.compile(r"(?:^|/)[^/]+-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+\Z")
_HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_RESPONSE_OWNED_HEADERS = frozenset(
    {
        "cache-control",
        "content-security-policy",
        "cross-origin-opener-policy",
        "cross-origin-resource-policy",
        "permissions-policy",
        "referrer-policy",
        "x-content-type-options",
        "x-frame-options",
    }
)
_SHELL_HOST_HEADER = "Branespace-Shell-Host"
_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".gif": "image/gif",
    ".html": "text/html; charset=utf-8",
    ".ico": "image/x-icon",
    ".jpeg": "image/jpeg",
    ".jpg": "image/jpeg",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
    ".wasm": "application/wasm",
    ".webp": "image/webp",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


@dataclass(frozen=True, slots=True)
class CoreTarget:
    host: str
    port: int
    authority: str


class WebShellHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        assets: ArtifactAssets,
        core_target: CoreTarget,
        bind_and_activate: bool = True,
    ) -> None:
        self.assets = assets
        self.core_target = core_target
        self._assets_closed = False
        super().__init__(
            server_address,
            WebShellRequestHandler,
            bind_and_activate=bind_and_activate,
        )

    def server_bind(self) -> None:
        # The listener is numeric loopback. HTTPServer would wait for reverse DNS.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            if not self._assets_closed:
                self.assets.close()
                self._assets_closed = True


class WebShellRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = ""
    sys_version = ""

    @property
    def shell_server(self) -> WebShellHTTPServer:
        if not isinstance(self.server, WebShellHTTPServer):
            raise RuntimeError("unexpected Web Shell server")
        return self.server

    def do_GET(self) -> None:  # noqa: N802
        self._handle_request()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle_request()

    def do_POST(self) -> None:  # noqa: N802
        self._handle_request()

    def do_PUT(self) -> None:  # noqa: N802
        self._handle_request()

    def do_PATCH(self) -> None:  # noqa: N802
        self._handle_request()

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle_request()

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._handle_request()

    def do_TRACE(self) -> None:  # noqa: N802
        self._send_text(405, "Method not allowed.", allow="GET, HEAD")

    def do_CONNECT(self) -> None:  # noqa: N802
        self._send_text(405, "Method not allowed.", allow="GET, HEAD")

    def send_error(
        self,
        code: int,
        message: str | None = None,
        explain: str | None = None,
    ) -> None:
        del message, explain
        self._send_text(code, "Request was rejected.")

    def log_message(self, _format: str, *args: object) -> None:
        """Never log request targets, headers, or bodies from the trusted Shell path."""

    def _handle_request(self) -> None:
        try:
            if not self._valid_request_headers():
                return
            try:
                target = _origin_form_target(self.path)
            except ArtifactError:
                self._send_text(400, "Request target is invalid.")
                return
            if target.path == "/api" or target.path.startswith("/api/"):
                self._proxy_core()
                return
            self._serve_static(target)
        except BrokenPipeError, ConnectionResetError:
            self.close_connection = True
        except Exception:
            if not self.wfile.closed:
                self._send_text(500, "Web Shell request failed.")

    def _valid_request_headers(self) -> bool:
        size = sum(len(name) + len(value) + 4 for name, value in self.headers.raw_items())
        if size > MAX_REQUEST_HEADER_BYTES:
            self._send_text(431, "Request headers are too large.")
            return False
        host_values = self.headers.get_all("Host", failobj=[])
        address, port = self.shell_server.server_address[:2]
        expected = f"{address}:{port}".lower()
        if len(host_values) != 1 or host_values[0].strip().lower() != expected:
            self._send_text(421, "Misdirected request.")
            return False
        # The HTTP parser folds leading slashes. Match the original request target too.
        tokens = self.headers.get_all("Branespace-Preparation-Token", failobj=[])
        if tokens and (
            self.command != "POST"
            or self.requestline.split()[1] != self.path
            or not _PLUGIN_ACTIVATION_PATH.fullmatch(self.path)
            or len(tokens) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{43}", tokens[0])
        ):
            self._send_text(400, "Invalid plugin preparation request.")
            return False
        return True

    def _serve_static(self, target: SplitResult) -> None:
        if self.command not in {"GET", "HEAD"}:
            self._send_text(405, "Method not allowed.", allow="GET, HEAD")
            return
        if self.headers.get_all("Transfer-Encoding", failobj=[]):
            self._send_text(400, "Transfer encoding is unsupported.")
            return
        if self.headers.get_all("Expect", failobj=[]):
            self._send_text(417, "Request expectation is unsupported.")
            return
        try:
            content_length = _request_content_length(self.headers.get_all("Content-Length", []))
        except ArtifactError:
            self._send_text(400, "Content length is invalid.")
            return
        if content_length:
            self._send_text(400, "Static request bodies are unsupported.")
            return
        try:
            relative = _static_relative_path(target.path)
        except ArtifactError:
            self._send_text(404, "Not found.")
            return
        if relative in _FIXED_PLUGIN_PATHS and self.path != f"/{relative}":
            self._send_text(404, "Not found.")
            return
        if not self.shell_server.assets.contains(relative):
            if not _eligible_spa_navigation(self, relative):
                self._send_text(404, "Not found.")
                return
            relative = "index.html"
        try:
            contents, _record = self.shell_server.assets.read(relative)
            app_policy = None
            if relative in {PLUGIN_APP_HOST_PATH, PLUGIN_WORKER_APP_HOST_PATH}:
                bootstrap, _bootstrap_record = self.shell_server.assets.read(
                    PLUGIN_APP_BOOTSTRAP_PATH
                )
                app_policy = _plugin_app_policy(
                    bootstrap,
                    workers=relative == PLUGIN_WORKER_APP_HOST_PATH,
                )
        except FileNotFoundError:
            self._send_text(404, "Not found.")
            return
        except ArtifactError:
            self._send_text(503, "Web Shell artifact is unavailable.")
            return
        self.send_response_only(200)
        _send_security_headers(
            self,
            plugin_view_host=relative == PLUGIN_VIEW_HOST_PATH,
            plugin_app_policy=app_policy,
            plugin_app_bootstrap=relative == PLUGIN_APP_BOOTSTRAP_PATH,
        )
        self.send_header("Content-Type", _content_type(relative))
        self.send_header("Content-Length", str(len(contents)))
        self.send_header("Cache-Control", _cache_control(relative))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(contents)

    def _proxy_core(self) -> None:
        if self.headers.get_all("Transfer-Encoding", failobj=[]):
            self._send_text(400, "Transfer encoding is unsupported.")
            return
        if self.headers.get_all("Expect", failobj=[]):
            self._send_text(417, "Request expectation is unsupported.")
            return
        connection_tokens = {
            token.strip().lower()
            for value in self.headers.get_all("Connection", failobj=[])
            for token in value.split(",")
            if token.strip()
        }
        if connection_tokens - {"close", "keep-alive"}:
            self._send_text(400, "Connection header is invalid.")
            return
        try:
            content_length = _request_content_length(self.headers.get_all("Content-Length", []))
        except ArtifactError:
            self._send_text(400, "Content length is invalid.")
            return
        if content_length > MAX_PROXY_REQUEST_BYTES:
            self._send_text(413, "Request body is too large.")
            return
        self.connection.settimeout(PROXY_TIMEOUT_SECONDS)

        target = self.shell_server.core_target
        upstream = http.client.HTTPConnection(
            target.host,
            target.port,
            timeout=PROXY_TIMEOUT_SECONDS,
        )
        downstream_started = False
        try:
            upstream.putrequest(
                self.command,
                self.path,
                skip_accept_encoding=True,
                skip_host=True,
            )
            upstream.putheader("Host", target.authority)
            shell_address, shell_port = self.shell_server.server_address[:2]
            upstream.putheader(_SHELL_HOST_HEADER, f"{shell_address}:{shell_port}")
            for name, value in self.headers.raw_items():
                lowered_name = name.lower()
                if (
                    lowered_name in {"host", _SHELL_HOST_HEADER.lower()}
                    or lowered_name in _HOP_BY_HOP_HEADERS
                ):
                    continue
                upstream.putheader(name, value)
            upstream.endheaders()
            remaining = content_length
            while remaining:
                chunk = self.rfile.read(min(64 * 1024, remaining))
                if not chunk:
                    raise ArtifactError("proxy request body ended early")
                upstream.send(chunk)
                remaining -= len(chunk)
            # First-run verification and activation may take minutes before Core sends headers.
            # Keep the ordinary timeout for connecting, forwarding the request and reading the body.
            if self.command == "POST" and self.requestline.split()[1] in _SETUP_RESPONSE_PATHS:
                core_socket = upstream.sock
                if core_socket is None:
                    raise ArtifactError("Core connection ended before a response")
                core_socket.settimeout(SETUP_RESPONSE_TIMEOUT_SECONDS)
                response = upstream.getresponse()
                core_socket.settimeout(PROXY_TIMEOUT_SECONDS)
            else:
                response = upstream.getresponse()
            if response.length is not None and response.length > MAX_PROXY_RESPONSE_BYTES:
                raise ArtifactError("proxy response body is too large")
            self.send_response_only(response.status, response.reason)
            for name, value in response.getheaders():
                lowered = name.lower()
                if lowered in _HOP_BY_HOP_HEADERS or lowered in _RESPONSE_OWNED_HEADERS:
                    continue
                self.send_header(name, value)
            _send_security_headers(self)
            self.send_header("Cache-Control", "no-store")
            if response.length is None:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            downstream_started = True
            if self.command != "HEAD" and response.status not in {204, 304}:
                transferred = 0
                while True:
                    chunk = response.read1(64 * 1024)
                    if not chunk:
                        break
                    transferred += len(chunk)
                    if transferred > MAX_PROXY_RESPONSE_BYTES:
                        self.close_connection = True
                        return
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except ArtifactError, http.client.HTTPException, OSError, TimeoutError:
            if not downstream_started:
                self._send_text(502, "Core is unavailable.")
            else:
                self.close_connection = True
        finally:
            upstream.close()

    def _send_text(self, status_code: int, body: str, *, allow: str | None = None) -> None:
        self.close_connection = True
        if self.wfile.closed:
            return
        contents = body.encode("utf-8")
        try:
            self.send_response_only(status_code)
            _send_security_headers(self)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(contents)))
            self.send_header("Connection", "close")
            if allow is not None:
                self.send_header("Allow", allow)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(contents)
        except BrokenPipeError, ConnectionResetError:
            self.close_connection = True


def create_server(
    *,
    artifact_root: Path,
    host: str,
    port: int,
    core_origin: str,
) -> WebShellHTTPServer:
    if host != "127.0.0.1":
        raise ArtifactError("Web Shell host must be the exact IPv4 loopback address")
    if not 1 <= port <= 65535:
        raise ArtifactError("Web Shell port is invalid")
    core_target = parse_core_origin(core_origin)
    assets = ArtifactAssets.open(artifact_root)
    try:
        return WebShellHTTPServer((host, port), assets=assets, core_target=core_target)
    except Exception:
        assets.close()
        raise


def create_server_from_listener(
    *,
    artifact_root: Path,
    listener: socket.socket,
    core_origin: str,
    allow_activated: bool = False,
) -> WebShellHTTPServer:
    """Consume one exact bound listener and activate it after asset validation."""

    assets: ArtifactAssets | None = None
    server: WebShellHTTPServer | None = None
    listener_attached = False
    try:
        address = _validate_bound_listener(
            listener,
            allow_activated=allow_activated,
        )
        already_activated = _listener_is_accepting(listener)
        core_target = parse_core_origin(core_origin)
        assets = ArtifactAssets.open(artifact_root)
        server = WebShellHTTPServer(
            address,
            assets=assets,
            core_target=core_target,
            bind_and_activate=False,
        )
        server.socket.close()
        server.socket = listener
        server.server_address = address
        listener_attached = True
        if (
            server.socket.getsockname() != address
            or _listener_is_accepting(server.socket) != already_activated
        ):
            raise ArtifactError("Web Shell inherited listener changed before activation")
        if not already_activated:
            server.server_activate()
        if server.socket.getsockname() != address or not _listener_is_accepting(server.socket):
            raise ArtifactError("Web Shell inherited listener activation failed")
        return server
    except Exception:
        if server is not None:
            server.server_close()
        elif assets is not None:
            assets.close()
        if not listener_attached:
            listener.close()
        raise


def _validate_bound_listener(
    listener: socket.socket,
    *,
    allow_activated: bool = False,
) -> tuple[str, int]:
    if type(allow_activated) is not bool:
        raise ArtifactError("Web Shell listener activation policy is invalid")
    try:
        address = listener.getsockname()
        socket_type = listener.getsockopt(socket.SOL_SOCKET, socket.SO_TYPE)
        listener.set_inheritable(False)
        listener.setblocking(True)
    except OSError as exc:
        raise ArtifactError("Web Shell inherited listener is unavailable") from exc
    if (
        listener.family != socket.AF_INET
        or socket_type != socket.SOCK_STREAM
        or _listener_is_accepting(listener) != allow_activated
        or not isinstance(address, tuple)
        or len(address) != 2
        or address[0] != "127.0.0.1"
        or isinstance(address[1], bool)
        or not isinstance(address[1], int)
        or not 1 <= address[1] <= 65535
    ):
        raise ArtifactError("Web Shell inherited listener is invalid")
    return address


def _listener_is_accepting(listener: socket.socket) -> bool:
    try:
        return listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) != 0
    except OSError as exc:
        if exc.errno not in {errno.EINVAL, errno.ENOPROTOOPT}:
            raise
    previous_timeout = listener.gettimeout()
    try:
        listener.setblocking(False)
        try:
            accepted, _ = listener.accept()
        except BlockingIOError:
            return True
        except OSError as exc:
            if exc.errno in {errno.EINVAL, errno.ENOTCONN, errno.EOPNOTSUPP}:
                return False
            raise
        else:
            accepted.close()
            return True
    finally:
        listener.settimeout(previous_timeout)


def parse_core_origin(value: str) -> CoreTarget:
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ArtifactError("Core origin is invalid") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or port is None
        or not 1 <= port <= 65535
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.netloc != f"127.0.0.1:{port}"
    ):
        raise ArtifactError("Core origin must be exact loopback HTTP with an explicit port")
    return CoreTarget(host="127.0.0.1", port=port, authority=f"127.0.0.1:{port}")


def _origin_form_target(value: str) -> SplitResult:
    if not value.startswith("/") or "\x00" in value or "\\" in value:
        raise ArtifactError("HTTP request target is invalid")
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or parsed.fragment:
        raise ArtifactError("HTTP request target is invalid")
    return parsed


def _static_relative_path(path: str) -> str:
    try:
        decoded = unquote_to_bytes(path).decode("utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError) as exc:
        raise ArtifactError("static path is invalid") from exc
    if len(decoded.encode("utf-8")) > MAX_STATIC_REQUEST_PATH_BYTES or any(
        ord(character) < 0x20 or ord(character) == 0x7F for character in decoded
    ):
        raise ArtifactError("static path is invalid")
    if decoded == "/":
        return "index.html"
    relative = decoded.removeprefix("/")
    candidate = PurePosixPath(relative)
    if (
        not relative
        or candidate.is_absolute()
        or candidate.as_posix() != relative
        or any(part in {"", ".", ".."} for part in candidate.parts)
        or "\\" in relative
    ):
        raise ArtifactError("static path is invalid")
    return relative


def _eligible_spa_navigation(handler: WebShellRequestHandler, relative: str) -> bool:
    if "." in PurePosixPath(relative).name:
        return False
    accept = ",".join(handler.headers.get_all("Accept", failobj=[])).lower()
    return "text/html" in accept


def _request_content_length(values: list[str]) -> int:
    if not values:
        return 0
    if len(values) != 1 or not re.fullmatch(r"(?:0|[1-9][0-9]*)", values[0]):
        raise ArtifactError("request content length is invalid")
    return int(values[0])


def _send_security_headers(
    handler: BaseHTTPRequestHandler,
    *,
    plugin_view_host: bool = False,
    plugin_app_policy: str | None = None,
    plugin_app_bootstrap: bool = False,
) -> None:
    handler.send_header(
        "Content-Security-Policy",
        plugin_app_policy
        or (
            PLUGIN_VIEW_CHILD_CSP
            if plugin_view_host
            else (
                "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "connect-src 'self'; img-src 'self' data: blob:; font-src 'self'; "
                "worker-src 'self'; frame-src 'self'; base-uri 'none'; "
                "frame-ancestors 'none'; form-action 'none'"
            )
        ),
    )
    handler.send_header("Cross-Origin-Opener-Policy", "same-origin")
    handler.send_header(
        "Cross-Origin-Resource-Policy",
        "cross-origin" if plugin_app_bootstrap else "same-origin",
    )
    if plugin_app_bootstrap:
        handler.send_header("Access-Control-Allow-Origin", "*")
    handler.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("X-DNS-Prefetch-Control", "off")
    handler.send_header(
        "X-Frame-Options",
        "SAMEORIGIN" if plugin_view_host or plugin_app_policy else "DENY",
    )


def _plugin_app_policy(bootstrap: bytes, *, workers: bool) -> str:
    digest = base64.b64encode(hashlib.sha256(bootstrap).digest()).decode("ascii")
    worker_source = "blob:" if workers else "'none'"
    return (
        f"default-src 'none'; script-src 'sha256-{digest}' 'unsafe-eval'; "
        "style-src 'unsafe-inline'; img-src data: blob:; connect-src 'none'; "
        "font-src blob:; media-src blob:; object-src 'none'; frame-src 'none'; "
        f"worker-src {worker_source}; form-action 'none'; base-uri 'none'; frame-ancestors 'self'"
    )


def _cache_control(relative: str) -> str:
    if relative in _FIXED_PLUGIN_PATHS or relative.endswith(".html") or relative.endswith(".json"):
        return "no-store"
    if _HASHED_ASSET_PATTERN.search(relative):
        return "public, max-age=31536000, immutable"
    return "no-store"


def _content_type(relative: str) -> str:
    return _MIME_TYPES.get(PurePosixPath(relative).suffix.lower(), "application/octet-stream")
