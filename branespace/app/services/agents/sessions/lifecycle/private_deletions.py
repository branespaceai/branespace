"""Private deletion joins the caller's live membership and namespace admission."""

from dataclasses import dataclass

from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionDeletionResult
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_DELETE_COMMAND,
    AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletion,
    ConversationDeletionError,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import EnrolledNodeError
from branespace.kernel.domain.substrate.objects import ObjectId, ObjectStoreIntegrityError
from branespace.kernel.services.commands import CommandPolicy

_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            AGENT_SESSION_DELETE_COMMAND,
            ("local.cli", "local.http", "managed.http"),
        ),
    )
)


def delete_owned_conversation_in_transaction(
    *,
    session,
    transaction_scope,
    principal_scope,
    clock,
    conversation_id,
    authority_scope,
    idempotency_key,
    actor_id,
    origin,
):
    _POLICY.require_allowed(CommandRequest(AGENT_SESSION_DELETE_COMMAND, origin, actor_id))
    conversation_id = validate_uuid("conversation_id", conversation_id)
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    ownership = session.ownership.get_owned(conversation_id, principal_scope)
    tombstone = session.deletions.get_owned(conversation_id, principal_scope)
    if ownership is None and tombstone is None:
        raise AgentSessionNotFound("agent session was not found.")
    if ownership is not None and tombstone is not None:
        raise AgentSessionUnavailable("Conversation deletion projections need repair.")
    # Private ownership, including retained canonical provenance, precedes receipt reads.
    now_value = clock()
    now, expires_at = _idempotency_timestamps(now_value)
    receipt_scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_DELETE_COMMAND,
        command_origin=origin,
        authority_scope=(
            f"{authority_scope}|principal={principal_scope.principal_id}"
            f"|space={principal_scope.private_space_id}"
        ),
        profile_namespace=AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=receipt_scope, payload={"session_id": conversation_id}
    )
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
        if tombstone is None or duplicate_id != conversation_id:
            raise AgentSessionUnavailable("Private deletion receipt is inconsistent.")
        event = session.events.get_event(tombstone.deletion_event_id)
        if (
            reservation.record.trace_event_id != event.id
            or reservation.record.trace_event_sequence != event.sequence
        ):
            raise AgentSessionUnavailable("Private deletion receipt provenance is inconsistent.")
        return _result(session, principal_scope, conversation_id, duplicate=True)
    if tombstone is not None:
        raise AgentSessionNotFound("agent session was not found.")
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        raise AgentSessionConflict("Idempotency key was reused for another deletion.")
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        raise AgentSessionUnavailable("Private deletion receipt is unavailable.")
    current = session.conversations.get_private_session(conversation_id, principal_scope)
    if current is None:
        raise AgentSessionUnavailable("Private conversation metadata is unavailable.")
    from .private_storage import _require_metadata

    _require_metadata(session, current)
    if not current.archived:
        raise AgentSessionConflict("agent session must be archived before permanent deletion.")
    if current.active_turn_id is not None:
        raise AgentSessionBusy("agent session has an active turn.")
    try:
        accepted = session.deletions.terminal_turn_facts(conversation_id, scope=transaction_scope)
        _require_settled_attempts(session, transaction_scope, principal_scope, accepted)
    except ConversationDeletionError, EnrolledNodeError:
        raise AgentSessionBusy(
            "Conversation work or retained attempt custody is unavailable."
        ) from None
    provenance = dict(
        principal_id=principal_scope.principal_id,
        private_space_id=principal_scope.private_space_id,
        conversation_event_id=current.source_event_id,
        ownership_relation_id=ownership.ownership_relation_id,
        ownership_event_id=ownership.source_event_id,
        previous_revision=current.session_revision,
        command_origin=origin,
    )
    event = session.events.append_in_current_transaction(
        scope=transaction_scope,
        event_type=AGENT_SESSION_DELETED_EVENT_TYPE,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        actor_id=actor_id,
        payload={"schema_version": 1, "session_id": conversation_id, **provenance},
    )
    session.deletions.record(
        ConversationDeletion(
            conversation_id=conversation_id,
            deletion_event_id=event.id,
            **provenance,
        ),
        scope=transaction_scope,
    )
    try:
        from branespace.app.services.agents.scheduling.deletion import retire_scheduled_conversation

        retire_scheduled_conversation(
            session,
            scope=transaction_scope,
            principal_scope=principal_scope,
            session_id=conversation_id,
            deletion_event_id=event.id,
        )
        from branespace.app.services.models.context.lifecycle import remove_conversation_context

        remove_conversation_context(
            session,
            scope=transaction_scope,
            principal=principal_scope,
            conversation_id=conversation_id,
        )
        session.deletions.delete_archived_session(
            session_id=conversation_id,
            deletion_event_id=event.id,
            timestamp=_timestamp_milliseconds(now_value),
            scope=transaction_scope,
        )
    except ConversationDeletionError:
        raise AgentSessionUnavailable(
            "Conversation deletion projections are unavailable."
        ) from None
    session.idempotency.complete(
        expected_reservation=reservation.record,
        scope=receipt_scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=conversation_id,
        trace_event_id=event.id,
        trace_event_sequence=event.sequence,
        now=now,
    )
    return _result(session, principal_scope, conversation_id, duplicate=False)


def _require_settled_attempts(session, scope, principal_scope, accepted):
    for event in accepted:
        managed = event.payload.get("managed")
        if managed is None:
            continue
        if (
            managed.get("principal_id") != principal_scope.principal_id
            or managed.get("private_space_id") != principal_scope.private_space_id
        ):
            raise EnrolledNodeError("Managed turn authority is inconsistent.")
        operation_id = validate_uuid("operation_id", managed.get("operation_id"))
        attempts = session.enrolled_nodes.list_attempts_for_operation(operation_id, scope=scope)
        for authority in attempts:
            binding = authority.binding
            if (
                any(
                    binding.payload().get(key) != managed.get(key)
                    for key in (
                        "store_id",
                        "history_id",
                        "context_id",
                        "principal_id",
                        "private_space_id",
                        "node_id",
                        "operation_id",
                        "attempt_id",
                    )
                )
                or authority.custody_state == "unresolved"
            ):
                raise EnrolledNodeError("Managed attempt custody is unresolved or inconsistent.")


def reconcile_owned_content_deletions_in_transaction(
    *,
    session,
    transaction_scope,
    principal_scope,
    conversation_id,
    objects,
    limit=100,
):
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    if conversation_id is not None:
        conversation_id = validate_uuid("conversation_id", conversation_id)
        if session.deletions.get_owned(conversation_id, principal_scope) is None:
            raise AgentSessionNotFound("agent session was not found.")
    candidates = session.deletions.list_pending_content_deletions(
        session_id=conversation_id,
        principal_scope=principal_scope,
        limit=limit,
    )
    for candidate in candidates:
        if session.deletions.get_owned(candidate.session_id, principal_scope) is None:
            raise AgentSessionUnavailable("Private content cleanup authority is unavailable.")
        try:
            session.deletions.require_cleanup_candidate(
                candidate.session_id, candidate.content_object_id, scope=transaction_scope
            )
            if not session.deletions.content_object_is_referenced(
                candidate.content_object_id, scope=transaction_scope
            ):
                objects.delete(ObjectId(candidate.content_object_id))
        except OSError, ObjectStoreIntegrityError, ConversationDeletionError:
            # No database mutation records completion until object cleanup is confirmed.
            continue
        session.deletions.finish_content_deletion(
            session_id=candidate.session_id,
            content_object_id=candidate.content_object_id,
            scope=transaction_scope,
        )
    return session.deletions.pending_content_deletion_count(
        session_id=conversation_id,
        principal_scope=principal_scope,
    )


def _result(session, principal_scope, conversation_id, *, duplicate):
    return AgentSessionDeletionResult(
        session_id=conversation_id,
        duplicate=duplicate,
        content_cleanup_pending=session.deletions.pending_content_deletion_count(
            session_id=conversation_id,
            principal_scope=principal_scope,
        )
        > 0,
    )


@dataclass(frozen=True, slots=True)
class ConversationContentCleanupResult:
    completed: int
    pending: int


def reconcile_service_content_deletions(*, provider, namespace, objects, limit=100):
    """Resume already authorized cleanup under service namespace custody.

    This service-only composition confers neither conversation reads nor new
    deletion authority. Current membership is irrelevant to confirmed garbage.
    """
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ConversationDeletionError("Content cleanup limit is invalid.")
    with (
        provider.session() as session,
        namespace.admission(session),
        session.transaction() as scope,
    ):
        namespace.validate_transaction(session, scope)
        before = session.deletions.pending_cleanup_count(scope=scope)
        remaining = limit
        for proof in session.deletions.pending_cleanup_authorities(scope=scope, limit=limit):
            principal_scope = PrincipalScope(proof.principal_id, proof.private_space_id)
            count = session.deletions.pending_content_deletion_count(
                session_id=proof.conversation_id, principal_scope=principal_scope
            )
            reconcile_owned_content_deletions_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=principal_scope,
                conversation_id=proof.conversation_id,
                objects=objects,
                limit=remaining,
            )
            remaining -= min(remaining, count)
            if remaining == 0:
                break
        pending = session.deletions.pending_cleanup_count(scope=scope)
    return ConversationContentCleanupResult(completed=before - pending, pending=pending)
