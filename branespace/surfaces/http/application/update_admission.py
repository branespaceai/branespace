"""Reversible HTTP intake for normal updates; effect owners settle separately."""

from __future__ import annotations

import asyncio
from contextvars import ContextVar
from threading import RLock

from starlette.responses import JSONResponse
from starlette.routing import Match, Route

_CURRENT_REQUEST = ContextVar("brane_http_admission", default=None)
_ROLE = "_branespace_update_role"
_ROLES = frozenset({"continuation", "observation", "new_work"})


def update_continuation(endpoint):
    """Keep an existing operation's authenticated controls available while paused."""
    setattr(endpoint, _ROLE, "continuation")
    return endpoint


def update_observation(endpoint):
    """A passive stream/wait retains its existing shutdown and disclosure checks."""
    setattr(endpoint, _ROLE, "observation")
    return endpoint


def update_new_work(endpoint):
    """Explicitly fence a GET callback that can start external work."""
    setattr(endpoint, _ROLE, "new_work")
    return endpoint


class HttpUpdateAdmissionUnavailable(RuntimeError):
    pass


class HttpUpdateAdmission:
    """Own finite HTTP handlers through completion, even after client cancellation.

    This is HTTP intake custody, not proof of settled Runs, provider workers or
    storage. Observational streams remain owned by ordinary request drain. Only
    the coordinator may seal the hold after the other owners report settlement.
    """

    def __init__(self):
        self._lock = RLock()
        self._hold = None
        self._sealed = False
        self._closed = False
        self._active = set()
        self._response_owner = None
        self._tasks = {}

    def pause_for_update(self, *, current_response=False):
        with self._lock:
            if self._closed or self._hold is not None:
                raise HttpUpdateAdmissionUnavailable()
            response_owner = None
            if current_response:
                current = _CURRENT_REQUEST.get()
                if current is None or current[0] is not self or current[1] not in self._active:
                    raise HttpUpdateAdmissionUnavailable()
                response_owner = current[1]
            self._hold = hold = object()
            self._response_owner = response_owner
            return hold

    def update_pause_settled(self, hold):
        with self._lock:
            self._require_hold(hold)
            return not self._active.difference((self._response_owner,))

    def seal_for_update(self, hold):
        """Atomically stop continuations too, only between finite HTTP handlers."""
        with self._lock:
            self._require_hold(hold)
            if self._active.difference((self._response_owner,)):
                return False
            self._sealed = True
            return True

    def resume_after_update(self, hold):
        with self._lock:
            self._require_hold(hold)
            self._hold = None
            self._sealed = False
            self._response_owner = None

    def close(self):
        with self._lock:
            self._closed = True

    def _require_hold(self, hold):
        if self._closed or hold is None or hold is not self._hold:
            raise HttpUpdateAdmissionUnavailable()

    def _enter(self, role):
        with self._lock:
            if role not in _ROLES:
                raise HttpUpdateAdmissionUnavailable()
            if self._closed or self._sealed or (self._hold is not None and role == "new_work"):
                raise HttpUpdateAdmissionUnavailable()
            if role == "observation":
                return None
            token = object()
            self._active.add(token)
            return token

    def _retain(self, token, task):
        with self._lock:
            self._tasks[token] = task
        task.add_done_callback(lambda completed: self._completed(token, completed))

    def _completed(self, token, task=None):
        with self._lock:
            self._active.remove(token)
            self._tasks.pop(token, None)
        # A caller may already have disconnected. Retrieve the exception without
        # logging request data; an attached caller still receives it normally.
        if task is not None and not task.cancelled():
            task.exception()


class _UpdateRoute:
    def __init__(self, app, admission, role, cancelled_response=None):
        self._app, self._admission, self._role = app, admission, role
        self._cancelled_response = cancelled_response

    async def __call__(self, scope, receive, send):
        role = self._role or (
            "continuation" if scope.get("method") in {"GET", "HEAD", "OPTIONS"} else "new_work"
        )
        try:
            token = self._admission._enter(role)
        except HttpUpdateAdmissionUnavailable:
            await JSONResponse(
                {
                    "code": "runtime_update_pending",
                    "detail": "This request was not started because Branespace is preparing an update. "
                    "Try again after the update finishes.",
                },
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )(scope, receive, send)
            return
        if token is None:
            await self._app(scope, receive, send)
            return
        attached = True
        started = False

        async def send_to_caller(message):
            nonlocal started
            if attached:
                if message["type"] == "http.response.start":
                    started = True
                await send(message)

        context = _CURRENT_REQUEST.set((self._admission, token))
        try:
            task = asyncio.create_task(self._app(scope, receive, send_to_caller))
        except BaseException:
            self._admission._completed(token)
            raise
        finally:
            _CURRENT_REQUEST.reset(context)
        self._admission._retain(token, task)
        # Handler and finalizer keep their original custody after the HTTP caller leaves.
        try:
            await asyncio.wait((task,))
        except asyncio.CancelledError:
            attached = False
            if started or self._cancelled_response is None:
                raise
            response = self._cancelled_response(scope)
            if response is None:
                raise
            await response(scope, receive, send)
            return
        task.result()


class HttpUpdateAdmissionMiddleware:
    """Retain response middleware and finalizers inside the owned HTTP task."""

    def __init__(self, app, *, admission, routes, cancelled_response=None):
        self._app, self._admission, self._routes = app, admission, routes
        self._cancelled_response = cancelled_response

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        role = None
        for route in self._routes:
            match, _ = route.matches(scope)
            if match is Match.FULL:
                role = (
                    getattr(route.endpoint, _ROLE, None) if isinstance(route, Route) else "new_work"
                )
                break
        await _UpdateRoute(self._app, self._admission, role, self._cancelled_response)(
            scope, receive, send
        )


def bind_http_update_admission(app, admission, *, cancelled_response=None):
    """Classify host routes and own their response stack; no client-selected role."""
    for route in app.routes:
        if not isinstance(route, Route):
            raise ValueError("HTTP update admission requires an explicit host route.")
        role = getattr(route.endpoint, _ROLE, None)
        if role is not None and role not in _ROLES:
            raise ValueError("HTTP update route role is invalid.")
        if role == "observation" and not route.methods <= {"GET", "HEAD"}:
            raise ValueError("An update observation must be a read-only route.")
    app.add_middleware(
        HttpUpdateAdmissionMiddleware,
        admission=admission,
        routes=app.routes,
        cancelled_response=cancelled_response,
    )
    app.state.http_update_admission = admission
