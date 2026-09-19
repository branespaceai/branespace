from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

_LOGGER = logging.getLogger(__name__)
_RUNTIME_ROLLOVER_AFTER_RESPONSE = "branespace.runtime_rollover_after_response"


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
    ) -> None:
        self._app = app
        self._requester = requester

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await self._app(scope, receive, send)
        finally:
            if _consume_runtime_rollover_marker(scope):
                requester = self._requester
                if requester is not None:
                    try:
                        requester()
                    except Exception:
                        # The response already reports accepted durable lifecycle state.
                        # Keep operational diagnostics bounded and free of callback data.
                        _LOGGER.error("Managed plugin runtime rollover request failed.")


def _consume_runtime_rollover_marker(scope: Scope) -> bool:
    state: Any = scope.get("state")
    if not isinstance(state, dict):
        return False
    return state.pop(_RUNTIME_ROLLOVER_AFTER_RESPONSE, False) is True
