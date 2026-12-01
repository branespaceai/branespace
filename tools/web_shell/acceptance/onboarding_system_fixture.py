"""Controlled metadata-only registry for Onboarding and System qualification."""

from __future__ import annotations

import base64
import json
import socket
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

from tools.web_shell.acceptance.web_shell_acceptance_contract import WebShellAcceptanceError

_DISCOVERY_PATH = "/.well-known/branespace-registry.json"
_CATALOG_PATH = "/api/registry/v1/plugins"
_MAX_REQUESTS = 32
_REQUEST_IO_TIMEOUT_SECONDS = 0.5
_CLEANUP_SECONDS = 2.0


@dataclass(frozen=True, slots=True)
class RegistryCounts:
    discovery: int
    catalog: int
    unexpected: int
    plugin_detail: int = 0


@dataclass(frozen=True, slots=True)
class _HandlerWorker:
    thread: threading.Thread
    connection: socket.socket
    started: threading.Event


class _HandlerCustody:
    """Exact accepted-socket and non-daemon worker custody."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._workers: list[_HandlerWorker] = []

    def add(self, thread: threading.Thread, connection: socket.socket) -> _HandlerWorker:
        worker = _HandlerWorker(thread, connection, threading.Event())
        with self._lock:
            self._workers.append(worker)
        return worker

    def discard(self, worker: _HandlerWorker) -> None:
        with self._lock:
            if worker in self._workers:
                self._workers.remove(worker)

    def close_connections(self) -> None:
        for worker in self._snapshot():
            with suppress(OSError):
                worker.connection.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                worker.connection.close()

    def join_within(self, timeout_seconds: float) -> int:
        deadline = time.monotonic() + timeout_seconds
        workers = self._snapshot()
        for worker in workers:
            remaining = max(0.0, deadline - time.monotonic())
            if not worker.started.wait(remaining):
                continue
            remaining = max(0.0, deadline - time.monotonic())
            worker.thread.join(remaining)
        return sum(not worker.started.is_set() or worker.thread.is_alive() for worker in workers)

    def require_closed(self) -> None:
        if self.join_within(_CLEANUP_SECONDS):
            raise RuntimeError("controlled registry handler custody did not drain")
        with self._lock:
            self._workers.clear()

    def active_count(self) -> int:
        return sum(
            worker.started.is_set() and worker.thread.is_alive() for worker in self._snapshot()
        )

    def tracked_count(self) -> int:
        return len(self._snapshot())

    def _snapshot(self) -> tuple[_HandlerWorker, ...]:
        with self._lock:
            return tuple(self._workers)


class _ControlledRegistryServer(ThreadingHTTPServer):
    daemon_threads: ClassVar[bool] = False
    block_on_close: ClassVar[bool] = True
    allow_reuse_address: ClassVar[bool] = False

    def __init__(
        self,
        handler_type: type[BaseHTTPRequestHandler],
        handler_failure: Callable[[], None],
    ) -> None:
        if not callable(handler_failure):
            raise TypeError("controlled registry failure recorder was invalid")
        self._handler_failure = handler_failure
        self._handler_custody = _HandlerCustody()
        super().__init__(("127.0.0.1", 0), handler_type)

    def get_request(self) -> tuple[socket.socket, object]:
        connection, address = super().get_request()
        try:
            connection.settimeout(_REQUEST_IO_TIMEOUT_SECONDS)
        except BaseException:
            connection.close()
            raise
        return connection, address

    def process_request(self, request: socket.socket, client_address: object) -> None:
        thread = threading.Thread(
            target=self.process_request_thread,
            args=(request, client_address),
            name="branespace-web-shell-registry-request",
            daemon=False,
        )
        worker = self._handler_custody.add(thread, request)
        try:
            thread.start()
            worker.started.set()
        except BaseException:
            worker.started.set()
            self._handler_custody.discard(worker)
            self.shutdown_request(request)
            raise

    def handle_error(self, request: object, client_address: object) -> None:
        del request, client_address
        self._handler_failure()

    def close_listener(self) -> None:
        HTTPServer.server_close(self)

    def close_active_requests(self) -> None:
        self._handler_custody.close_connections()

    def drain_request_handlers(self) -> int:
        return self._handler_custody.join_within(_CLEANUP_SECONDS)

    def active_handler_count(self) -> int:
        return self._handler_custody.active_count()

    def tracked_handler_count(self) -> int:
        return self._handler_custody.tracked_count()

    def server_close(self) -> None:
        try:
            super().server_close()
        finally:
            self._handler_custody.require_closed()


class ControlledRegistry:
    """One anonymous loopback registry whose only authority is inert metadata."""

    def __init__(self, *, detail_plugin_id: str | None = None) -> None:
        self._lock = threading.Lock()
        self._discovery_count = 0
        self._catalog_count = 0
        self._detail_plugin_id = detail_plugin_id
        self._plugin_detail_count = 0
        self._unexpected_count = 0
        self._closed = False
        self._close_lock = threading.Lock()
        self._server = _ControlledRegistryServer(
            self._handler_type(),
            lambda: self._increment("unexpected"),
        )
        port = self._server.server_address[1]
        if type(port) is not int or not 1 <= port <= 65_535:
            self._server.server_close()
            raise WebShellAcceptanceError("controlled registry listener was invalid")
        self.origin = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.05},
            name="branespace-web-shell-registry-fixture",
            daemon=False,
        )

    def __enter__(self) -> ControlledRegistry:
        try:
            self._thread.start()
        except BaseException as exc:
            with suppress(BaseException):
                self.close()
            if not isinstance(exc, Exception):
                raise
            raise WebShellAcceptanceError("controlled registry startup failed") from None
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        del exc_type, exc, traceback
        self.close()
        return False

    @property
    def registry_id(self) -> str:
        return "ai.branespace.registry.acceptance"

    @property
    def catalog_plugin_id(self) -> str:
        return "ai.branespace.fixture.metadata_only"

    def counts(self) -> RegistryCounts:
        with self._lock:
            return RegistryCounts(
                discovery=self._discovery_count,
                catalog=self._catalog_count,
                unexpected=self._unexpected_count,
                plugin_detail=self._plugin_detail_count,
            )

    def require_counts(
        self,
        *,
        discovery: int | None = None,
        catalog: int | None = None,
        unexpected: int = 0,
        plugin_detail: int | None = None,
    ) -> RegistryCounts:
        observed = self.counts()
        if (
            (discovery is not None and observed.discovery != discovery)
            or (catalog is not None and observed.catalog != catalog)
            or observed.unexpected != unexpected
            or (plugin_detail is not None and observed.plugin_detail != plugin_detail)
            or observed.discovery + observed.catalog + observed.unexpected > _MAX_REQUESTS
        ):
            raise WebShellAcceptanceError("controlled registry request boundary changed")
        return observed

    def close(self) -> None:
        with self._close_lock:
            if self._closed:
                return
            failure: BaseException | None = None
            if self._thread.is_alive():
                try:
                    self._server.shutdown()
                except BaseException as exc:
                    failure = exc
            try:
                self._server.close_listener()
            except BaseException as exc:
                if failure is None:
                    failure = exc
            if self._thread.ident is not None:
                self._thread.join(timeout=_CLEANUP_SECONDS)
            self._server.close_active_requests()
            surviving_handlers = self._server.drain_request_handlers()
            if not surviving_handlers:
                try:
                    self._server.server_close()
                except BaseException as exc:
                    if failure is None:
                        failure = exc
            settled = (
                not self._thread.is_alive()
                and surviving_handlers == 0
                and self._server.active_handler_count() == 0
                and self._server.tracked_handler_count() == 0
                and self._server.socket.fileno() == -1
            )
            if failure is None and settled:
                self._closed = True
                return
            if failure is not None and not isinstance(failure, Exception):
                raise failure
            raise WebShellAcceptanceError("controlled registry cleanup failed") from None

    def _handler_type(self) -> type[BaseHTTPRequestHandler]:
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                fixture._handle(self)

            def do_HEAD(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                fixture._unexpected(self)

            def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                fixture._unexpected(self)

            def do_PUT(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                fixture._unexpected(self)

            def do_DELETE(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
                fixture._unexpected(self)

            def log_message(self, _format: str, *args: object) -> None:
                del args

            def log_error(self, _format: str, *args: object) -> None:
                del args
                fixture._increment("unexpected")

        return Handler

    def _handle(self, handler: BaseHTTPRequestHandler) -> None:
        parsed = urlsplit(handler.path)
        if parsed.path == _DISCOVERY_PATH and not parsed.query:
            self._increment("discovery")
            self._json(handler, self._discovery())
            return
        if parsed.path == _CATALOG_PATH:
            try:
                query = parse_qs(parsed.query, keep_blank_values=True, strict_parsing=True)
                if set(query) - {"q", "page", "pageSize"}:
                    raise ValueError
                page = _single_integer(query, "page", default=1, minimum=1, maximum=10_000)
                page_size = _single_integer(
                    query,
                    "pageSize",
                    default=12,
                    minimum=1,
                    maximum=50,
                )
                if "q" in query and len(query["q"]) != 1:
                    raise ValueError
            except ValueError:
                self._increment("unexpected")
                self._empty(handler, 400)
                return
            with self._lock:
                self._catalog_count += 1
                if (
                    self._detail_plugin_id is not None
                    and query.get("q") == [self._detail_plugin_id]
                    and page == 1
                    and page_size == 50
                ):
                    self._plugin_detail_count += 1
            self._json(handler, self._catalog(page=page, page_size=page_size))
            return
        self._increment("unexpected")
        self._empty(handler, 404)

    def _unexpected(self, handler: BaseHTTPRequestHandler) -> None:
        self._increment("unexpected")
        self._empty(handler, 405)

    def _increment(self, kind: str) -> None:
        with self._lock:
            if kind == "discovery":
                self._discovery_count += 1
            else:
                self._unexpected_count += 1

    def _discovery(self) -> dict[str, object]:
        public_key = base64.urlsafe_b64encode(bytes(range(32))).decode("ascii").rstrip("=")
        return {
            "protocol": "ai.branespace.registry",
            "protocolVersion": "1.0",
            "id": self.registry_id,
            "name": "Acceptance metadata Registry",
            "origin": self.origin,
            "apiBaseUrl": self.origin + "/api/registry/v1",
            "catalogSnapshotUrl": self.origin + "/api/registry/v1/catalog/snapshot",
            "publicKeys": [
                {
                    "id": "acceptance-key-2026-01",
                    "algorithm": "ed25519",
                    "publicKey": public_key,
                    "status": "active",
                }
            ],
            "capabilities": [
                "search",
                "packages",
                "release-descriptors",
                "publishers",
                "categories",
            ],
            "anonymousAccess": True,
            "termsUrl": self.origin + "/terms",
            "privacyUrl": self.origin + "/privacy",
            "generatedAt": "2026-08-25T00:00:00.000Z",
        }

    def _catalog(self, *, page: int, page_size: int) -> dict[str, object]:
        item = {
            "id": self.catalog_plugin_id,
            "slug": "acceptance-metadata-only",
            "displayName": "Acceptance metadata fixture",
            "summary": "Inert bounded catalog metadata for installed-product qualification.",
            "publisher": {
                "id": "ai.branespace",
                "slug": "branespace",
                "displayName": "branespace",
                "description": "Acceptance fixture publisher.",
                "verification": "official",
                "websiteUrl": "https://branespace.ai",
                "sourceProfileUrl": "https://github.com/branespaceai",
            },
            "currentVersion": "0.0.1",
            "releaseChannel": "stable",
            "trustMode": "trusted-native",
            "verification": "official",
            "categories": ["Developer Tools"],
            "tags": ["acceptance", "metadata"],
            "iconUrl": "/icons/acceptance.svg",
            "licenseSpdx": "Apache-2.0",
            "sourceRepositoryUrl": "https://github.com/branespaceai/branespace",
            "documentationUrl": "/docs/acceptance",
            "compatibility": {
                "kernel": ">=0.1.0 <0.2.0",
                "frontendSdk": None,
                "backendSdk": None,
                "platforms": ["macOS"],
            },
            "updatedAt": "2026-08-25T00:00:00.000Z",
            "featured": False,
            "official": True,
        }
        return {
            "items": [item] if page == 1 else [],
            "page": page,
            "pageSize": page_size,
            "total": 1,
            "totalPages": 1,
        }

    @staticmethod
    def _json(handler: BaseHTTPRequestHandler, value: object) -> None:
        raw = json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(raw)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(raw)

    @staticmethod
    def _empty(handler: BaseHTTPRequestHandler, status: int) -> None:
        handler.send_response(status)
        handler.send_header("Content-Length", "0")
        handler.send_header("Connection", "close")
        handler.end_headers()


def _single_integer(
    query: dict[str, list[str]],
    name: str,
    *,
    default: int,
    minimum: int,
    maximum: int,
) -> int:
    values = query.get(name)
    if values is None:
        return default
    if len(values) != 1 or not values[0].isdigit():
        raise ValueError
    value = int(values[0])
    if not minimum <= value <= maximum:
        raise ValueError
    return value


__all__ = ("ControlledRegistry", "RegistryCounts")
