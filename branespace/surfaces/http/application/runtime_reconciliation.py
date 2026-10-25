from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

_LOGGER = logging.getLogger(__name__)
_RUNTIME_ROLLOVER_AFTER_RESPONSE = "branespace.runtime_rollover_after_response"
_RUNTIME_RESTART_AFTER_RESPONSE = "branespace.runtime_restart_after_response"
_RECORD_PREPARATION_AFTER_RESPONSE = "branespace.record_preparation_after_response"


def arm_record_preparation_after_response(scope: Scope) -> None:
    scope.setdefault("state", {})[_RECORD_PREPARATION_AFTER_RESPONSE] = True


def arm_runtime_restart_after_response(scope: Scope) -> None:
    scope.setdefault("state", {})[_RUNTIME_RESTART_AFTER_RESPONSE] = True


def arm_runtime_rollover_after_response(scope: Scope) -> None:
    """Mark one successfully committed request for managed runtime rollover."""

    state = scope.setdefault("state", {})
    state[_RUNTIME_ROLLOVER_AFTER_RESPONSE] = True


class RuntimeRolloverAfterResponseMiddleware:
    """Request a supervised process generation after outer response handling."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        requester: Callable[[], bool] | None,
        restart_requester: Callable[[], bool] | None = None,
        preparation_requester: Callable[[], bool] | None = None,
    ) -> None:
        self._app = app
        self._requester = requester
        self._restart_requester = restart_requester
        self._preparation_requester = preparation_requester

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self._app(scope, receive, send)
        finally:
            restart = _consume_marker(scope, _RUNTIME_RESTART_AFTER_RESPONSE)
            rollover = _consume_marker(scope, _RUNTIME_ROLLOVER_AFTER_RESPONSE)
            preparation = _consume_marker(scope, _RECORD_PREPARATION_AFTER_RESPONSE)
            if restart or rollover or preparation:
                requester = (
                    self._preparation_requester
                    if preparation
                    else (self._restart_requester if restart else self._requester)
                )
                if requester is not None:
                    try:
                        requester()
                    except Exception:
                        # The response already reports an accepted operation.
                        # Keep operational diagnostics bounded and free of callback data.
                        _LOGGER.error("Managed runtime replacement request failed.")


def _consume_marker(scope: Scope, marker: str) -> bool:
    state: Any = scope.get("state")
    if not isinstance(state, dict):
        return False
    return state.pop(marker, False) is True
