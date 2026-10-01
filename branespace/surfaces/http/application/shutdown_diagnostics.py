"""Bounded host-route evidence for HTTP tasks cancelled during request drain."""

from __future__ import annotations

import asyncio
import logging
import re
import sys
from types import FunctionType, ModuleType

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .services import HttpRequestDrainSignal

_LOGGER = logging.getLogger(__name__)
_METHODS = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}
)
_MODULE = re.compile(r"branespace\.surfaces(?:\.[a-z][a-z0-9_]*)+")
_NAME = re.compile(r"[a-z][a-z0-9_]*")


class HttpShutdownDiagnosticsMiddleware:
    """Observe cancellation without changing response or effect settlement."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        request_drain_signal: HttpRequestDrainSignal | None,
    ) -> None:
        self._app = app
        self._drain = request_drain_signal

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        response_started = False
        response_completed = False

        async def observed_send(message: Message) -> None:
            nonlocal response_started, response_completed
            await send(message)
            if message["type"] == "http.response.start":
                response_started = True
            elif message["type"] == "http.response.pathsend" or (
                message["type"] == "http.response.body" and message.get("more_body", False) is False
            ):
                response_completed = True

        try:
            await self._app(scope, receive, observed_send)
        except asyncio.CancelledError:
            try:
                task = asyncio.current_task()
                if (
                    task is not None
                    and task.cancelling()
                    and self._drain is not None
                    and self._drain.is_set() is True
                ):
                    method = scope.get("method")
                    _LOGGER.warning(
                        "http_request_cancelled_during_shutdown endpoint=%s method=%s "
                        "response_started=%s response_completed=%s",
                        _host_endpoint(scope),
                        method if type(method) is str and method in _METHODS else "unknown",
                        response_started,
                        response_completed,
                    )
            except Exception:
                # Diagnostics must never replace transport cancellation.
                pass
            raise


def _host_endpoint(scope: Scope) -> str:
    endpoint = scope.get("endpoint")
    if type(endpoint) is not FunctionType:
        return "unknown"
    module_name, name = endpoint.__module__, endpoint.__name__
    if (
        type(module_name) is not str
        or len(module_name) > 256
        or _MODULE.fullmatch(module_name) is None
        or type(name) is not str
        or len(name) > 128
        or _NAME.fullmatch(name) is None
    ):
        return "unknown"
    module = sys.modules.get(module_name)
    # A caller-controlled route name or forged function metadata is not host
    # provenance. Read only an already-loaded module's actual exported function.
    if type(module) is not ModuleType or vars(module).get(name) is not endpoint:
        return "unknown"
    return f"{module_name}.{name}"
