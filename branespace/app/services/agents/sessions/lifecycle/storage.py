"""Conversation storage composition and the first engine-independent command."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_CREATE_COMMAND,
    AGENT_SESSION_CREATE_PROFILE_NAMESPACE,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionRecord
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.services.branes.service import BraneRegistryService


@contextmanager
def local_conversation_storage(app_home: Path, storage_provider=None, *, preserve_result=None):
    """Borrow the host's provider or close a standalone command selection."""
    try:
        with conversation_storage_scope(
            app_home, storage_provider, preserve_result=preserve_result
        ) as provider:
            yield provider
    except CoreStorageUnavailable as exc:
        raise ConversationStorageError("Selected conversation storage is unavailable.") from exc


def create_conversation(
    *,
    provider: ConversationStorageProvider,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
) -> tuple[AgentSessionRecord, bool]:
    """Persist the existing canonical graph, metadata and receipt atomically."""
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    now, expires_at = _idempotency_timestamps(now_value)
    scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_CREATE_COMMAND,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_CREATE_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=scope, payload={"session_type": CORE_CONVERSATION_BRANE_TYPE}
    )
    with provider.session() as session:
        registry = BraneRegistryService(
            branes=session.branes,
            relations=session.relations,
            events=session.events,
            transactions=session.transactions,
        )
        with session.transactions.transaction() as transaction_scope:
            session.require_participants(transaction_scope)
            reservation = session.idempotency.reserve(
                scope=scope,
                idempotency_key=idempotency_key,
                request_digest=digest,
                selected_provider_id=None,
                invocation_id=None,
                now=now,
                expires_at=expires_at,
            )
            duplicate_id = _duplicate_invocation_id(reservation)
            if duplicate_id is not None:
                record = session.conversations.get_session(duplicate_id)
                if record is None:
                    raise AgentSessionUnavailable("durable session idempotency is inconsistent.")
                return record, True
            if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                raise AgentSessionConflict("idempotency key was reused for another command.")
            if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                raise AgentSessionUnavailable("durable session idempotency is unavailable.")
            conversation = registry.create_brane_in_current_transaction(
                scope=transaction_scope, brane_type=CORE_CONVERSATION_BRANE_TYPE, actor_id=actor_id
            )
            event = session.events.get_event(conversation.source_event_id)
            if event is None:
                raise AgentSessionUnavailable("session source event is unavailable.")
            record = session.conversations.insert_session_metadata(
                conversation_id=conversation.id,
                source_event_id=event.id,
                source_event_sequence=event.sequence,
                timestamp=timestamp,
            )
            session.idempotency.complete(
                expected_reservation=reservation.record,
                scope=scope,
                idempotency_key=idempotency_key,
                selected_provider_id=None,
                invocation_id=conversation.id,
                trace_event_id=event.id,
                trace_event_sequence=event.sequence,
                now=now,
            )
        return record, False
