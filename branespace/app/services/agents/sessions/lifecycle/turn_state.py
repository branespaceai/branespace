"""Turn cancellation, failure, and conservative process-loss reconciliation."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionTurnCancellationResult,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.personal.turn_state import (
    _cancel_current_turn as _cancel_current_turn,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


def cancel_turn(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    session_id: str,
    turn_id: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
    _remote_control=None,
    storage_provider: ConversationStorageProvider | None = None,
) -> AgentSessionTurnCancellationResult:
    from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
    from branespace.app.services.agents.sessions.personal.operations import cancel_turn as cancel

    if _remote_control is not None and storage_provider is None:
        raise AgentSessionUnavailable("remote cancellation storage is unavailable.")
    from branespace.app.runtime.storage.selection import (
        conversation_storage_scope,
        report_storage_cleanup_failure,
    )

    result = None
    try:
        with conversation_storage_scope(app_home, storage_provider) as provider:
            # Cancellation uses existing canonical facts and does not discover plugins.
            service = AgentSessionService(
                app_home=app_home,
                clock=clock,
                plugin_source_roots=(),
                storage_provider=provider,
            )
            result = cancel(
                service,
                session_id=session_id,
                turn_id=turn_id,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                actor_id=actor_id,
                origin=origin,
                _remote_control=_remote_control,
            )
    except Exception:
        if result is None:
            raise
        # The cancellation command has returned its acknowledged durable result.
        report_storage_cleanup_failure()
    return result
