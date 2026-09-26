"""Session metadata and irreversible-deletion transactions, with explicit home custody."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionCreateResult,
    AgentSessionMutationResult,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    AGENT_SESSION_CREATE_COMMAND,
    AGENT_SESSION_CREATE_PROFILE_NAMESPACE,
    AGENT_SESSION_DELETE_COMMAND,
    AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    _brane_registry,
    _duplicate_invocation_id,
    _idempotency_timestamps,
    _timestamp_milliseconds,
)
from branespace.app.services.agents.sessions.projections.queries import _summary
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_deletions.store import (
    AgentSessionDeletionProjectionError,
    AgentSessionDeletionProjectionNotFound,
    SQLiteAgentSessionDeletionStore,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    turn_event_payload,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)


def create_session(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
    _remote_control=None,
) -> AgentSessionCreateResult:
    if _remote_control is not None or origin == "remote.channel":
        from branespace.app.services.governance.remote_channels.control import (
            _ChannelControlAdmission,
        )

        if (
            type(_remote_control) is not _ChannelControlAdmission
            or _remote_control.control.kind != "new"
            or app_home != _remote_control.transport.calls.home
            or origin != "remote.channel"
            or actor_id != _remote_control.binding.actor_id
            or authority_scope != _remote_control.authority_scope
            or idempotency_key != _remote_control.idempotency_key
        ):
            raise AgentSessionUnavailable("remote session authority is unavailable.")
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    idempotency_now, expires_at = _idempotency_timestamps(now_value)
    scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_CREATE_COMMAND,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_CREATE_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=scope,
        payload={"session_type": CORE_CONVERSATION_BRANE_TYPE},
    )

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            registry = _brane_registry(connection, transactions=transactions, events=events)
            idempotency = SQLiteCommandIdempotencyRegistry(connection)
            sessions = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction() as transaction_scope:
                if _remote_control is not None:
                    _remote_control.record(connection, transactions, transaction_scope)
                    if (
                        sessions.active_for_conversation(_remote_control.binding.session_id)
                        is not None
                    ):
                        raise AgentSessionBusy("Finish or cancel the current turn first.")
                reservation = idempotency.reserve(
                    scope=scope,
                    idempotency_key=idempotency_key,
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=idempotency_now,
                    expires_at=expires_at,
                )
                duplicate_id = _duplicate_invocation_id(reservation)
                if duplicate_id is not None:
                    session = sessions.get_session(duplicate_id)
                    if session is None:
                        raise AgentSessionUnavailable(
                            "durable session idempotency record is inconsistent."
                        )
                    return AgentSessionCreateResult(
                        session=_summary(app_home, session),
                        duplicate=True,
                    )
                if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                    raise AgentSessionConflict(
                        "idempotency key was already used for another session command."
                    )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise AgentSessionUnavailable("durable session idempotency is unavailable.")
                conversation = registry.create_brane_in_current_transaction(
                    scope=transaction_scope,
                    brane_type=CORE_CONVERSATION_BRANE_TYPE,
                    actor_id=actor_id,
                )
                source_event = events.get_event(conversation.source_event_id)
                if source_event is None:
                    raise AgentSessionUnavailable("session source event is unavailable.")
                sessions.insert_session_metadata(
                    conversation_id=conversation.id,
                    source_event_id=source_event.id,
                    source_event_sequence=source_event.sequence,
                    timestamp=timestamp,
                )
                if _remote_control is not None:
                    from branespace.app.services.governance.remote_channels.queries import (
                        _channel_authority,
                    )

                    _channel_authority(connection, transactions).replace_session(
                        _remote_control.binding,
                        session_id=conversation.id,
                        message_id=_remote_control.message.external_id,
                        scope=transaction_scope,
                    )
                idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=scope,
                    idempotency_key=idempotency_key,
                    selected_provider_id=None,
                    invocation_id=conversation.id,
                    trace_event_id=source_event.id,
                    trace_event_sequence=source_event.sequence,
                    now=idempotency_now,
                )
            session = sessions.get_session(conversation.id)
            if session is None:
                raise AgentSessionUnavailable("durable session was not persisted.")
    except AgentSessionError:
        raise
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "session creation outcome is unknown; inspect sessions before retrying."
        ) from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("durable session could not be created.") from exc
    return AgentSessionCreateResult(session=_summary(app_home, session), duplicate=False)


def delete_archived_session(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    session_id: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
) -> bool:
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    idempotency_now, expires_at = _idempotency_timestamps(now_value)
    scope = CommandIdempotencyScope(
        command_name=AGENT_SESSION_DELETE_COMMAND,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=scope,
        payload={"session_id": session_id},
    )
    duplicate = False

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            idempotency = SQLiteCommandIdempotencyRegistry(connection)
            sessions = SQLiteAgentSessionTurnStore(connection)
            deletions = SQLiteAgentSessionDeletionStore(connection)
            with transactions.transaction():
                reservation = idempotency.reserve(
                    scope=scope,
                    idempotency_key=idempotency_key,
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=idempotency_now,
                    expires_at=expires_at,
                )
                duplicate_id = _duplicate_invocation_id(reservation)
                if duplicate_id is not None:
                    if duplicate_id != session_id:
                        raise AgentSessionUnavailable(
                            "session deletion idempotency record is inconsistent."
                        )
                    trace_event_id = reservation.record.trace_event_id
                    if trace_event_id is None:
                        raise AgentSessionUnavailable(
                            "session deletion idempotency record is incomplete."
                        )
                    event = events.get_event(trace_event_id)
                    if event is None or event.event_type != AGENT_SESSION_DELETED_EVENT_TYPE:
                        raise AgentSessionUnavailable("session deletion event is unavailable.")
                    duplicate = True
                else:
                    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                        raise AgentSessionConflict(
                            "idempotency key was already used for another session deletion."
                        )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        raise AgentSessionUnavailable(
                            "session deletion idempotency is unavailable."
                        )
                    current = sessions.get_session(session_id)
                    if current is None:
                        raise AgentSessionNotFound("agent session was not found.")
                    if not current.archived:
                        raise AgentSessionConflict(
                            "agent session must be archived before permanent deletion."
                        )
                    if current.active_turn_id is not None:
                        raise AgentSessionBusy(
                            "agent session has an active turn and cannot be permanently deleted."
                        )
                    event = events.append(
                        event_type=AGENT_SESSION_DELETED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "session_id": session_id,
                                "previous_revision": current.session_revision,
                                "command_origin": origin,
                            }
                        ),
                    )
                    deletions.delete_archived_session(
                        session_id=session_id,
                        deletion_event_id=event.id,
                        timestamp=timestamp,
                    )
                    idempotency.complete(
                        expected_reservation=reservation.record,
                        scope=scope,
                        idempotency_key=idempotency_key,
                        selected_provider_id=None,
                        invocation_id=session_id,
                        trace_event_id=event.id,
                        trace_event_sequence=event.sequence,
                        now=idempotency_now,
                    )
    except AgentSessionError:
        raise
    except AgentSessionDeletionProjectionNotFound as exc:
        raise AgentSessionNotFound(str(exc)) from None
    except AgentSessionDeletionProjectionError as exc:
        raise AgentSessionConflict(str(exc)) from None
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "session deletion outcome is unknown; inspect archived sessions before retrying."
        ) from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("agent session could not be permanently deleted.") from exc

    return duplicate


def reconcile_pending_content_deletions(*, app_home: Path, session_id: str | None) -> int:
    if session_id is not None:
        session_id = validate_uuid("session_id", session_id)
    objects = LocalObjectStore(root=app_home / "objects")
    while True:
        try:
            with closing(connect_database(database_path(app_home))) as connection:
                pending = SQLiteAgentSessionDeletionStore(
                    connection
                ).list_pending_content_deletions(
                    session_id=session_id,
                    limit=100,
                )
        except _SESSION_OPERATION_ERRORS:
            break
        if not pending:
            break
        progressed = False
        for candidate in pending:
            try:
                with closing(connect_database(database_path(app_home))) as connection:
                    transactions = SQLiteUnitOfWork(connection)
                    deletions = SQLiteAgentSessionDeletionStore(connection)
                    with transactions.transaction():
                        if not deletions.content_object_is_referenced(candidate.content_object_id):
                            objects.delete(ObjectId(candidate.content_object_id))
                        deletions.finish_content_deletion(
                            session_id=candidate.session_id,
                            content_object_id=candidate.content_object_id,
                        )
                progressed = True
            except (
                *_SESSION_OPERATION_ERRORS,
                OSError,
                ObjectStoreIntegrityError,
            ):
                continue
        if not progressed:
            break

    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            return SQLiteAgentSessionDeletionStore(connection).pending_content_deletion_count(
                session_id=session_id
            )
    except _SESSION_OPERATION_ERRORS:
        return 1


def _mutate_session_metadata(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    session_id: str,
    title: str | None,
    archived: bool | None,
    command_name: str,
    event_type: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
) -> AgentSessionMutationResult:
    now_value = clock()
    timestamp = _timestamp_milliseconds(now_value)
    idempotency_now, expires_at = _idempotency_timestamps(now_value)
    scope = CommandIdempotencyScope(
        command_name=command_name,
        command_origin=origin,
        authority_scope=authority_scope,
        profile_namespace=AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    )
    digest = command_idempotency_request_digest(
        scope=scope,
        payload={
            "session_id": session_id,
            "title": title,
            "archived": archived,
        },
    )
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            events = SQLiteEventStore(connection)
            idempotency = SQLiteCommandIdempotencyRegistry(connection)
            sessions = SQLiteAgentSessionTurnStore(connection)
            with transactions.transaction():
                reservation = idempotency.reserve(
                    scope=scope,
                    idempotency_key=idempotency_key,
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=idempotency_now,
                    expires_at=expires_at,
                )
                duplicate_id = _duplicate_invocation_id(reservation)
                if duplicate_id is not None:
                    duplicate = sessions.get_session(duplicate_id)
                    if duplicate is None:
                        raise AgentSessionUnavailable(
                            "session metadata idempotency record is inconsistent."
                        )
                    return AgentSessionMutationResult(
                        session=_summary(app_home, duplicate),
                        duplicate=True,
                    )
                if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                    raise AgentSessionConflict(
                        "idempotency key was already used for another session metadata command."
                    )
                if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                    raise AgentSessionUnavailable("session metadata idempotency is unavailable.")
                current = sessions.get_session(session_id)
                if current is None:
                    raise AgentSessionNotFound("agent session was not found.")
                next_title = title if title is not None else current.title_override
                next_archived = archived if archived is not None else current.archived
                if next_title == current.title_override and next_archived == current.archived:
                    if current.metadata_event_id is None or current.metadata_event_sequence is None:
                        raise AgentSessionUnavailable("session metadata projection is incomplete.")
                    updated = current
                    trace_event_id = current.metadata_event_id
                    trace_event_sequence = current.metadata_event_sequence
                else:
                    payload: dict[str, Any] = {
                        "session_id": session_id,
                        "previous_revision": current.session_revision,
                        "command_origin": origin,
                    }
                    if title is not None:
                        payload["title"] = title
                    if archived is not None:
                        payload["archived"] = archived
                    event = events.append(
                        event_type=event_type,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(payload),
                    )
                    updated = sessions.update_session_metadata(
                        conversation_id=session_id,
                        expected_revision=current.session_revision,
                        title_override=next_title,
                        archived=next_archived,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        timestamp=timestamp,
                    )
                    trace_event_id = event.id
                    trace_event_sequence = event.sequence
                idempotency.complete(
                    expected_reservation=reservation.record,
                    scope=scope,
                    idempotency_key=idempotency_key,
                    selected_provider_id=None,
                    invocation_id=session_id,
                    trace_event_id=trace_event_id,
                    trace_event_sequence=trace_event_sequence,
                    now=idempotency_now,
                )
    except AgentSessionError:
        raise
    except TransactionCommitOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "session metadata outcome is unknown; inspect the session before retrying."
        ) from exc
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("session metadata could not be changed.") from exc
    return AgentSessionMutationResult(session=_summary(app_home, updated), duplicate=False)
