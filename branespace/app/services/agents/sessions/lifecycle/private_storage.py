"""Private conversation metadata; managed admission supplies the caller's transaction.

Scope selection does not authenticate a caller. The managed composition must
resolve live membership and hold its service admission fence in this same
transaction through response materialization. These functions grant no effects.
"""

from collections.abc import Callable
from datetime import datetime

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_CREATE_COMMAND,
    MAX_AGENT_SESSION_LIMIT,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.kernel.domain.agents.sessions.metadata import require_conversation_metadata
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionRecord,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.identity import (
    PrincipalScope,
    ResourceAuthorityError,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionScope
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy

MANAGED_HTTP_ORIGIN = "managed.http"
PRIVATE_CONVERSATION_NAMESPACE = "conversation.private.v1"
_POLICY = CommandPolicy(
    descriptors=(CommandDescriptor(AGENT_SESSION_CREATE_COMMAND, (MANAGED_HTTP_ORIGIN,)),)
)


def create_private_conversation_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    origin: str = MANAGED_HTTP_ORIGIN,
) -> tuple[AgentSessionRecord, bool]:
    _POLICY.require_allowed(
        CommandRequest(AGENT_SESSION_CREATE_COMMAND, origin, actor_id=principal_scope.principal_id)
    )
    return create_owned_conversation_in_transaction(
        session=session,
        transaction_scope=transaction_scope,
        principal_scope=principal_scope,
        clock=clock,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        origin=origin,
        actor_id=principal_scope.principal_id,
    )


def creation_receipt_identity(principal_scope, authority_scope, origin):
    receipt_scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_CREATE_COMMAND,
        command_origin=origin,
        authority_scope=(
            f"{authority_scope}|principal={principal_scope.principal_id}"
            f"|space={principal_scope.private_space_id}"
        ),
        profile_namespace=PRIVATE_CONVERSATION_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=receipt_scope,
        payload={
            "session_type": CORE_CONVERSATION_BRANE_TYPE,
            "principal_id": principal_scope.principal_id,
            "private_space_id": principal_scope.private_space_id,
        },
    )
    return receipt_scope, digest


def create_owned_conversation_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    origin: str,
    actor_id: str | None,
) -> tuple[AgentSessionRecord, bool]:
    """Internal composition after the managed or personal command policy gate."""
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    now, expires_at = _idempotency_timestamps(now_value)
    receipt_scope, digest = creation_receipt_identity(principal_scope, authority_scope, origin)
    reservation = session.idempotency.reserve(
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        request_digest=digest,
        selected_provider_id=None,
        invocation_id=None,
        now=now,
        expires_at=expires_at,
    )
    duplicate_id = _duplicate_invocation_id(reservation)
    if duplicate_id is not None:
        record = get_private_conversation_in_transaction(
            session=session,
            transaction_scope=transaction_scope,
            principal_scope=principal_scope,
            conversation_id=duplicate_id,
        )
        if record is None:
            raise AgentSessionUnavailable("Private conversation receipt is inconsistent.")
        event = session.events.get_event(record.source_event_id)
        if (
            event is None
            or reservation.record.trace_event_id != event.id
            or reservation.record.trace_event_sequence != event.sequence
        ):
            raise AgentSessionUnavailable(
                "Private conversation receipt provenance is inconsistent."
            )
        return record, True
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        raise AgentSessionConflict("Idempotency key was reused for another command.")
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise AgentSessionUnavailable("Private conversation receipt is unavailable.")
    registry = BraneRegistryService(
        branes=session.branes,
        relations=session.relations,
        events=session.events,
        transactions=session.transactions,
    )
    conversation = registry.create_brane_in_current_transaction(
        scope=transaction_scope,
        brane_type=CORE_CONVERSATION_BRANE_TYPE,
        actor_id=actor_id,
    )
    record_resource_ownership(
        registry=registry,
        ownership=session.ownership,
        transaction_scope=transaction_scope,
        principal_scope=principal_scope,
        resource_id=conversation.id,
        actor_id=actor_id,
    )
    event = session.events.get_event(conversation.source_event_id)
    if event is None:
        raise AgentSessionUnavailable("Private conversation source event is unavailable.")
    record = session.conversations.insert_session_metadata(
        conversation_id=conversation.id,
        source_event_id=event.id,
        source_event_sequence=event.sequence,
        timestamp=timestamp,
    )
    session.idempotency.complete(
        expected_reservation=reservation.record,
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=conversation.id,
        trace_event_id=event.id,
        trace_event_sequence=event.sequence,
        now=now,
    )
    return record, False


def get_private_conversation_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    conversation_id: str,
) -> AgentSessionRecord | None:
    conversation_id = validate_uuid("conversation_id", conversation_id)
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    facts = read_owned_conversation_facts(session, principal_scope, conversation_id)
    return facts[0] if facts is not None else None


def read_owned_conversation_facts(session, principal_scope, conversation_id):
    """Read live ownership and metadata on the caller's admitted snapshot or writer."""
    if session.ownership.get_owned(conversation_id, principal_scope) is None:
        return None
    record = session.conversations.get_private_session(conversation_id, principal_scope)
    if record is None:
        raise ResourceAuthorityError("Private conversation metadata is unavailable.")
    return record, _require_metadata(session, record)


def list_private_conversations_in_transaction(
    *,
    session: ConversationStorageSession,
    transaction_scope: TransactionScope,
    principal_scope: PrincipalScope,
    limit: int,
    include_archived: bool = False,
) -> tuple[AgentSessionRecord, ...]:
    if type(limit) is not int or not 1 <= limit <= MAX_AGENT_SESSION_LIMIT:
        raise ValueError("Private conversation limit is invalid.")
    if type(include_archived) is not bool:
        raise ValueError("Private conversation archive selector is invalid.")
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    records = session.conversations.list_private_sessions(
        principal_scope,
        limit=limit,
        include_archived=include_archived,
    )
    for record in records:
        if session.ownership.get_owned(record.conversation_id, principal_scope) is None:
            raise ResourceAuthorityError("Private conversation ownership is unavailable.")
        _require_metadata(session, record)
    return records


def _require_metadata(session, record):
    try:
        creation = session.events.get_event(record.source_event_id)
        require_conversation_metadata(
            record,
            creation=creation,
            latest_field_events=session.conversations.latest_metadata_events(
                record.conversation_id
            ),
        )
        return creation
    except AgentSessionTurnValidationError:
        raise AgentSessionUnavailable("Private conversation metadata is inconsistent.") from None
