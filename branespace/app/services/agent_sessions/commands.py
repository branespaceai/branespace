from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.agent_runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agent_runs.core.profile_inspection import (
    AgentRunInspectionProfileKind,
    inspect_agent_run_by_profile,
)
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
    record_artifact_graph_in_current_transaction,
)
from branespace.app.services.conversations.contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.conversations.message_graph import (
    MessageGraphWriteError,
    record_message_graph_in_current_transaction,
    record_message_model_invocation_relations_in_current_transaction,
    store_text_blocks_content,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agent_run_composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.conversation_agent_deletions.store import (
    AgentSessionDeletionProjectionError,
    AgentSessionDeletionProjectionNotFound,
    SQLiteAgentSessionDeletionStore,
)
from branespace.data_layer.sqlite.conversation_agent_turns.store import (
    CompletedConversationTurnCandidate,
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    connect_readonly_database,
    database_path,
    inspect_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
    AgentRunArtifactResponse,
)
from branespace.kernel.domain.agents.agent_run_contracts import (
    AgentRunContractValidationError,
    AgentRunInitiator,
    AgentRunResponse,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_INVOKE_COMMAND,
    agent_run_execution_profile_authors_artifacts,
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.composition_presets import (
    AgentRunCompositionPresetStatus,
    AgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SequentialAgentRunCompositionPresetValidationError,
    sequential_preset_family,
)
from branespace.kernel.domain.agents.sequential_lifecycle_contracts import (
    AgentRunSequentialContractValidationError,
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT,
    AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT,
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
    AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT,
    AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
    AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
    ALLOWED_COMMAND_ORIGINS,
    CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_BRANE_TYPE,
    CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
    AgentSessionRecord,
    AgentSessionTurnAttachment,
    AgentSessionTurnOutputArtifact,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    context_selection_event_payload,
    turn_event_payload,
    validate_agent_session_turn_attachments,
    validate_session_title,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)
from branespace.kernel.ports.permissions import ScopedPermissionGrantStore
from branespace.kernel.ports.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.agent_runs import validate_agent_run_facts
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)

from .dtos import (
    AgentSessionArtifactContent,
    AgentSessionCreateResult,
    AgentSessionDeletionResult,
    AgentSessionMutationResult,
    AgentSessionRecoveryResult,
    AgentSessionSummary,
    AgentSessionTurnAttachmentView,
    AgentSessionTurnCancellationResult,
    AgentSessionTurnOutputArtifactView,
    AgentSessionTurnSelectionView,
    AgentSessionTurnSubmissionResult,
    AgentSessionTurnView,
    AgentSessionView,
)

AGENT_SESSION_CREATE_COMMAND = "kernel.conversations.agent_session.create"
AGENT_SESSION_TURN_SUBMIT_COMMAND = "kernel.conversations.agent_session.turn.submit"
AGENT_SESSION_RENAME_COMMAND = "kernel.conversations.agent_session.rename"
AGENT_SESSION_ARCHIVE_COMMAND = "kernel.conversations.agent_session.archive"
AGENT_SESSION_RESTORE_COMMAND = "kernel.conversations.agent_session.restore"
AGENT_SESSION_DELETE_COMMAND = "kernel.conversations.agent_session.delete_permanently"
AGENT_SESSION_TURN_CANCEL_COMMAND = "kernel.conversations.agent_session.turn.cancel"
AGENT_SESSION_IDEMPOTENCY_TTL = timedelta(hours=24)
AGENT_SESSION_ACTOR_ID = "local.node.operator"
AGENT_SESSION_CREATE_PROFILE_NAMESPACE = "conversation.agent_session"
AGENT_SESSION_TURN_PROFILE_NAMESPACE = "conversation.agent_turn"
AGENT_SESSION_METADATA_PROFILE_NAMESPACE = "conversation.agent_session.metadata"
AGENT_SESSION_DELETION_PROFILE_NAMESPACE = "conversation.agent_session.deletion"
AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE = "conversation.agent_turn.cancellation"
DEFAULT_AGENT_SESSION_LIMIT = 50
MAX_AGENT_SESSION_LIMIT = 100
DEFAULT_AGENT_SESSION_TURN_LIMIT = 100
SESSION_TITLE_MAX_CHARACTERS = 80
SESSION_CONTENT_MAX_BYTES = 1_048_576


class AgentSessionError(RuntimeError):
    """Base error for the transport-neutral durable Agentic session service."""


class AgentSessionNotFound(AgentSessionError):
    pass


class AgentSessionConflict(AgentSessionError):
    pass


class AgentSessionBusy(AgentSessionConflict):
    pass


class AgentSessionUnavailable(AgentSessionError):
    pass


class AgentSessionOutcomeUnknown(AgentSessionUnavailable):
    pass


class AgentSessionService:
    """Own durable session graph facts, turn lifecycle, and recovery projection."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._clock = clock or _utc_now
        # The service is composed only after Core has initialized this home.
        # Revalidating the complete migration corpus for every lifecycle-stream
        # snapshot turns a read projection into continuous filesystem and schema
        # inspection.  Keep the first successful check for this service
        # generation; ordinary database/object-store failures remain visible in
        # the exact operation that encounters them.
        self._ready_verified = False

    @property
    def app_home(self) -> Path:
        return self._app_home

    def create_session(
        self,
        *,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionCreateResult:
        origin = _command_origin(command_origin)
        self._require_ready()
        self._require_source_contract()
        now_value = self._clock()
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
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                idempotency = SQLiteCommandIdempotencyRegistry(connection)
                sessions = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as transaction_scope:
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
                            session=self._summary(session),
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
        return AgentSessionCreateResult(session=self._summary(session), duplicate=False)

    def rename_session(
        self,
        *,
        session_id: str,
        title: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionMutationResult:
        return self._mutate_session_metadata(
            session_id=session_id,
            title=validate_session_title(title),
            archived=None,
            command_name=AGENT_SESSION_RENAME_COMMAND,
            event_type=AGENT_SESSION_RENAMED_EVENT_TYPE,
            command_origin=command_origin,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    def archive_session(
        self,
        *,
        session_id: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionMutationResult:
        return self._mutate_session_metadata(
            session_id=session_id,
            title=None,
            archived=True,
            command_name=AGENT_SESSION_ARCHIVE_COMMAND,
            event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE,
            command_origin=command_origin,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    def restore_session(
        self,
        *,
        session_id: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionMutationResult:
        return self._mutate_session_metadata(
            session_id=session_id,
            title=None,
            archived=False,
            command_name=AGENT_SESSION_RESTORE_COMMAND,
            event_type=AGENT_SESSION_RESTORED_EVENT_TYPE,
            command_origin=command_origin,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
        )

    def delete_archived_session(
        self,
        *,
        session_id: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionDeletionResult:
        origin = _command_origin(command_origin)
        session_id = validate_uuid("session_id", session_id)
        self._require_ready()
        self._require_source_contract()
        now_value = self._clock()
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
            with closing(connect_database(database_path(self._app_home))) as connection:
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
            raise AgentSessionUnavailable(
                "agent session could not be permanently deleted."
            ) from exc

        pending = self.reconcile_pending_content_deletions(session_id=session_id)
        return AgentSessionDeletionResult(
            session_id=session_id,
            duplicate=duplicate,
            content_cleanup_pending=pending > 0,
        )

    def reconcile_pending_content_deletions(self, *, session_id: str | None = None) -> int:
        """Retry crash-safe removal of unreferenced local message objects."""

        self._require_ready()
        if session_id is not None:
            session_id = validate_uuid("session_id", session_id)
        objects = LocalObjectStore(root=self._app_home / "objects")
        while True:
            try:
                with closing(connect_database(database_path(self._app_home))) as connection:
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
                    with closing(connect_database(database_path(self._app_home))) as connection:
                        transactions = SQLiteUnitOfWork(connection)
                        deletions = SQLiteAgentSessionDeletionStore(connection)
                        with transactions.transaction():
                            if not deletions.content_object_is_referenced(
                                candidate.content_object_id
                            ):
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
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                return SQLiteAgentSessionDeletionStore(connection).pending_content_deletion_count(
                    session_id=session_id
                )
        except _SESSION_OPERATION_ERRORS:
            return 1

    def _mutate_session_metadata(
        self,
        *,
        session_id: str,
        title: str | None,
        archived: bool | None,
        command_name: str,
        event_type: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None,
    ) -> AgentSessionMutationResult:
        origin = _command_origin(command_origin)
        session_id = validate_uuid("session_id", session_id)
        self._require_ready()
        self._require_source_contract()
        now_value = self._clock()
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
            with closing(connect_database(database_path(self._app_home))) as connection:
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
                            session=self._summary(duplicate),
                            duplicate=True,
                        )
                    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                        raise AgentSessionConflict(
                            "idempotency key was already used for another session metadata command."
                        )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        raise AgentSessionUnavailable(
                            "session metadata idempotency is unavailable."
                        )
                    current = sessions.get_session(session_id)
                    if current is None:
                        raise AgentSessionNotFound("agent session was not found.")
                    next_title = title if title is not None else current.title_override
                    next_archived = archived if archived is not None else current.archived
                    if next_title == current.title_override and next_archived == current.archived:
                        if (
                            current.metadata_event_id is None
                            or current.metadata_event_sequence is None
                        ):
                            raise AgentSessionUnavailable(
                                "session metadata projection is incomplete."
                            )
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
        return AgentSessionMutationResult(session=self._summary(updated), duplicate=False)

    def submit_turn(
        self,
        *,
        session_id: str,
        preset_id: str,
        preset_revision: str,
        sequential_preset_id: str | None = None,
        sequential_preset_revision: str | None = None,
        web_presenter_session_id: str | None = None,
        web_presenter_preacceptance: Callable[[], None] | None = None,
        model_id: str | None,
        text_blocks: Sequence[str],
        attachments: Sequence[AgentSessionTurnAttachment] = (),
        attachment_egress_confirmed: bool = False,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnSubmissionResult:
        origin = _command_origin(command_origin)
        session_id = validate_uuid("session_id", session_id)
        self._require_ready()
        self._require_source_contract()
        model_only_selection = self._selection_from_current_preset(
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=model_id,
        )
        selection = model_only_selection
        conversation_authority_selection = model_only_selection
        sequential_selected = sequential_preset_id is not None
        if sequential_selected != (sequential_preset_revision is not None):
            raise AgentSessionConflict("sequential run profile selection is incomplete.")
        presenter_binding_allowed = sequential_selected and origin == LOCAL_HTTP_COMMAND_ORIGIN
        if web_presenter_session_id is None:
            if presenter_binding_allowed:
                raise AgentSessionConflict(
                    "trusted Web Shell presenter session selection is required."
                )
        elif not presenter_binding_allowed:
            raise AgentSessionConflict(
                "Web presenter session selection is valid only for local HTTP sequential turns."
            )
        else:
            try:
                web_presenter_session_id = validate_uuid(
                    "web_presenter_session_id",
                    web_presenter_session_id,
                )
            except AgentSessionTurnValidationError as exc:
                raise AgentSessionConflict(str(exc)) from None
        if web_presenter_preacceptance is not None and not presenter_binding_allowed:
            raise AgentSessionConflict(
                "Web presenter preacceptance is valid only for local HTTP sequential turns."
            )
        if sequential_selected:
            selection, _ = self._selection_from_current_sequential_preset(
                preset_id=sequential_preset_id,
                preset_revision=sequential_preset_revision,
                model_id=model_id,
            )
            conversation_authority_selection = (
                _conversation_authority_selection_for_sequential_turn(
                    model_only_selection=model_only_selection,
                    sequential_selection=selection,
                )
            )
        try:
            normalized_attachments = validate_agent_session_turn_attachments(
                attachments,
                attachment_egress_confirmed=attachment_egress_confirmed,
            )
        except AgentSessionTurnValidationError as exc:
            raise AgentSessionConflict(str(exc)) from None
        execution_profile = (
            (
                AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE
                if normalized_attachments
                else AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE
            )
            if sequential_selected
            else (
                AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
                if normalized_attachments
                else AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE
            )
        )
        try:
            stored_input = store_text_blocks_content(self._app_home, text_blocks)
        except MessageGraphWriteError as exc:
            raise AgentSessionConflict(str(exc)) from exc

        now_value = self._clock()
        timestamp = _timestamp_milliseconds(now_value)
        idempotency_now, expires_at = _idempotency_timestamps(now_value)
        scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin=origin,
            authority_scope=authority_scope,
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=selection.agent_provider_id,
        )
        digest = command_idempotency_request_digest(
            scope=scope,
            payload={
                "session_id": session_id,
                "submitted_content_object_id": stored_input.object_id.value,
                "execution_profile": execution_profile,
                "preset_id": selection.preset_id,
                "preset_revision": selection.preset_revision,
                "agent_provider_id": selection.agent_provider_id,
                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                "conversation_authority_agent_provider_id": (
                    conversation_authority_selection.agent_provider_id
                ),
                "conversation_authority_agent_provider_plugin_id": (
                    conversation_authority_selection.agent_provider_plugin_id
                ),
                "web_presenter_session_id": web_presenter_session_id,
                "model_provider_id": selection.model_provider_id,
                "model_provider_plugin_id": selection.model_provider_plugin_id,
                "model_id": selection.model_id,
                "attachments": [_attachment_event_payload(item) for item in normalized_attachments],
                "attachment_egress_confirmed": attachment_egress_confirmed,
            },
        )

        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                idempotency = SQLiteCommandIdempotencyRegistry(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as transaction_scope:
                    reservation = idempotency.reserve(
                        scope=scope,
                        idempotency_key=idempotency_key,
                        request_digest=digest,
                        selected_provider_id=selection.agent_provider_id,
                        invocation_id=None,
                        now=idempotency_now,
                        expires_at=expires_at,
                    )
                    duplicate_id = _duplicate_invocation_id(reservation)
                    if duplicate_id is not None:
                        duplicate = turns.get(duplicate_id)
                        if duplicate is None:
                            raise AgentSessionUnavailable(
                                "durable turn idempotency record is inconsistent."
                            )
                        return AgentSessionTurnSubmissionResult(
                            turn=self._turn_view(duplicate),
                            duplicate=True,
                        )
                    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                        raise AgentSessionConflict(
                            "idempotency key was already used for another turn submission."
                        )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        raise AgentSessionUnavailable("durable turn idempotency is unavailable.")
                    if presenter_binding_allowed:
                        if web_presenter_preacceptance is None:
                            raise AgentSessionUnavailable(
                                "trusted Web Shell presenter preacceptance is unavailable."
                            )
                        try:
                            web_presenter_preacceptance()
                        except AgentSessionError:
                            raise
                        except Exception:
                            raise AgentSessionUnavailable(
                                "trusted Web Shell presenter preacceptance is unavailable."
                            ) from None

                    if sequential_selected:
                        current_companion_preset = SQLiteAgentRunCompositionPresetStore(
                            connection
                        ).get(model_only_selection.preset_id)
                        if (
                            current_companion_preset is None
                            or current_companion_preset.status
                            is not AgentRunCompositionPresetStatus.ACTIVE
                            or current_companion_preset.revision
                            != model_only_selection.preset_revision
                            or _selection_from_record(
                                current_companion_preset,
                                model_id=model_id,
                            )
                            != model_only_selection
                        ):
                            raise AgentSessionConflict(
                                "companion run profile changed before turn acceptance."
                            )
                        current_preset = SQLiteSequentialAgentRunCompositionPresetStore(
                            connection
                        ).get(selection.preset_id)
                    else:
                        current_preset = SQLiteAgentRunCompositionPresetStore(connection).get(
                            selection.preset_id
                        )
                    if (
                        current_preset is None
                        or current_preset.status is not AgentRunCompositionPresetStatus.ACTIVE
                        or current_preset.revision != selection.preset_revision
                        or _selection_from_record(current_preset, model_id=selection.model_id)
                        != selection
                    ):
                        raise AgentSessionConflict(
                            "selected run profile changed before turn acceptance."
                        )
                    conversation = registry.get_brane(session_id)
                    if conversation is None:
                        raise AgentSessionNotFound("agent session was not found.")
                    if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
                        raise AgentSessionNotFound("agent session was not found.")
                    if turns.active_for_conversation(session_id) is not None:
                        raise AgentSessionBusy("this session already has a queued or running turn.")

                    _require_current_attachment_graph(
                        connection,
                        app_home=self._app_home,
                        attachments=normalized_attachments,
                    )

                    turn_brane = registry.create_brane_in_current_transaction(
                        scope=transaction_scope,
                        brane_type=CORE_CONVERSATION_TURN_BRANE_TYPE,
                        actor_id=actor_id,
                    )
                    message = record_message_graph_in_current_transaction(
                        registry=registry,
                        scope=transaction_scope,
                        conversation_id=session_id,
                        content_object_id=stored_input.object_id.value,
                        content_size_bytes=stored_input.size_bytes,
                        actor_id=actor_id,
                    )
                    _create_relation(
                        registry,
                        transaction_scope,
                        relation_type=CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
                        actor_id=actor_id,
                        participants=(
                            _participant("conversation", RelationTargetType.BRANE, session_id, 1),
                            _participant("turn", RelationTargetType.BRANE, turn_brane.id, 2),
                        ),
                    )
                    _create_relation(
                        registry,
                        transaction_scope,
                        relation_type=(CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE),
                        actor_id=actor_id,
                        participants=(
                            _participant("turn", RelationTargetType.BRANE, turn_brane.id, 1),
                            _participant(
                                "message", RelationTargetType.BRANE, message.message_id, 2
                            ),
                        ),
                    )
                    attachment_relation_ids = tuple(
                        _create_relation(
                            registry,
                            transaction_scope,
                            relation_type=(
                                CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE
                            ),
                            actor_id=actor_id,
                            participants=(
                                _participant(
                                    "turn",
                                    RelationTargetType.BRANE,
                                    turn_brane.id,
                                    1,
                                ),
                                _participant(
                                    "artifact_version",
                                    RelationTargetType.BRANE,
                                    attachment.artifact_version_id,
                                    2,
                                ),
                            ),
                        ).id
                        for attachment in normalized_attachments
                    )
                    accepted_event = events.append(
                        event_type=AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": turn_brane.id,
                                "conversation_id": session_id,
                                "submitted_message_id": message.message_id,
                                "submitted_content_object_id": message.content_object_id,
                                "execution_profile": execution_profile,
                                "preset_id": selection.preset_id,
                                "preset_revision": selection.preset_revision,
                                "agent_provider_id": selection.agent_provider_id,
                                "agent_provider_plugin_id": selection.agent_provider_plugin_id,
                                "conversation_authority_agent_provider_id": (
                                    conversation_authority_selection.agent_provider_id
                                ),
                                "conversation_authority_agent_provider_plugin_id": (
                                    conversation_authority_selection.agent_provider_plugin_id
                                ),
                                "web_presenter_session_id": web_presenter_session_id,
                                "model_provider_id": selection.model_provider_id,
                                "model_provider_plugin_id": selection.model_provider_plugin_id,
                                "model_id": selection.model_id,
                                "attachments": [
                                    _attachment_event_payload(item)
                                    for item in normalized_attachments
                                ],
                                "attachment_egress_confirmed": attachment_egress_confirmed,
                                "command_origin": origin,
                            }
                        ),
                    )
                    record = turns.insert_queued(
                        AgentSessionTurnRecord(
                            turn_id=turn_brane.id,
                            conversation_id=session_id,
                            submitted_message_id=message.message_id,
                            submitted_content_object_id=message.content_object_id,
                            selection=selection,
                            execution_profile=execution_profile,
                            state=AgentSessionTurnState.QUEUED,
                            revision=1,
                            command_origin=origin,
                            accepted_event_id=accepted_event.id,
                            accepted_event_sequence=accepted_event.sequence,
                            latest_event_id=accepted_event.id,
                            latest_event_sequence=accepted_event.sequence,
                            reason_code="accepted",
                            reason="Core durably accepted the turn for execution.",
                            created_at=timestamp,
                            updated_at=timestamp,
                            attachments=normalized_attachments,
                            attachment_egress_confirmed=attachment_egress_confirmed,
                            conversation_authority_agent_provider_id=(
                                conversation_authority_selection.agent_provider_id
                            ),
                            conversation_authority_agent_provider_plugin_id=(
                                conversation_authority_selection.agent_provider_plugin_id
                            ),
                            web_presenter_session_id=web_presenter_session_id,
                        ),
                        attachment_relation_ids=attachment_relation_ids,
                    )
                    idempotency.complete(
                        expected_reservation=reservation.record,
                        scope=scope,
                        idempotency_key=idempotency_key,
                        selected_provider_id=selection.agent_provider_id,
                        invocation_id=record.turn_id,
                        trace_event_id=accepted_event.id,
                        trace_event_sequence=accepted_event.sequence,
                        now=idempotency_now,
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "turn submission outcome is unknown; inspect the session before retrying."
            ) from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("durable turn could not be accepted.") from exc
        return AgentSessionTurnSubmissionResult(turn=self._turn_view(record), duplicate=False)

    def cancel_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnCancellationResult:
        origin = _command_origin(command_origin)
        session_id = validate_uuid("session_id", session_id)
        turn_id = validate_uuid("turn_id", turn_id)
        self._require_ready()
        self._require_source_contract()
        now_value = self._clock()
        timestamp = _timestamp_milliseconds(now_value)
        idempotency_now, expires_at = _idempotency_timestamps(now_value)
        scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_CANCEL_COMMAND,
            command_origin=origin,
            authority_scope=authority_scope,
            profile_namespace=AGENT_SESSION_CANCELLATION_PROFILE_NAMESPACE,
        )
        digest = command_idempotency_request_digest(
            scope=scope,
            payload={"session_id": session_id, "turn_id": turn_id},
        )
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                idempotency = SQLiteCommandIdempotencyRegistry(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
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
                        duplicate = turns.get(duplicate_id)
                        if duplicate is None or duplicate.conversation_id != session_id:
                            raise AgentSessionUnavailable(
                                "turn cancellation idempotency record is inconsistent."
                            )
                        return AgentSessionTurnCancellationResult(
                            turn=self._turn_view(duplicate),
                            duplicate=True,
                        )
                    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
                        raise AgentSessionConflict(
                            "idempotency key was already used for another turn cancellation."
                        )
                    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
                        raise AgentSessionUnavailable(
                            "turn cancellation idempotency is unavailable."
                        )
                    current = turns.get(turn_id)
                    if current is None or current.conversation_id != session_id:
                        raise AgentSessionNotFound("agent session turn was not found.")
                    if current.state in {
                        AgentSessionTurnState.CANCELLATION_REQUESTED,
                        AgentSessionTurnState.CANCELLED,
                    }:
                        updated = current
                        trace_event_id = current.latest_event_id
                        trace_event_sequence = current.latest_event_sequence
                    elif current.state is AgentSessionTurnState.QUEUED:
                        event = events.append(
                            event_type=AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
                            actor_id=actor_id,
                            source=AGENT_SESSION_TURN_EVENT_SOURCE,
                            payload=turn_event_payload(
                                {
                                    "turn_id": turn_id,
                                    "conversation_id": session_id,
                                    "reason_code": "operator_cancelled",
                                    "previous_revision": current.revision,
                                    "dispatched": False,
                                }
                            ),
                        )
                        updated = turns.mark_cancelled(
                            turn_id=turn_id,
                            expected_revision=current.revision,
                            expected_state=AgentSessionTurnState.QUEUED,
                            event_id=event.id,
                            event_sequence=event.sequence,
                            timestamp=timestamp,
                        )
                        trace_event_id = event.id
                        trace_event_sequence = event.sequence
                    elif current.state is AgentSessionTurnState.RUNNING:
                        event = events.append(
                            event_type=AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
                            actor_id=actor_id,
                            source=AGENT_SESSION_TURN_EVENT_SOURCE,
                            payload=turn_event_payload(
                                {
                                    "turn_id": turn_id,
                                    "conversation_id": session_id,
                                    "reason_code": "operator_cancelled",
                                    "previous_revision": current.revision,
                                    "generation_id": current.claimed_generation_id,
                                }
                            ),
                        )
                        updated = turns.mark_cancellation_requested(
                            turn_id=turn_id,
                            expected_revision=current.revision,
                            event_id=event.id,
                            event_sequence=event.sequence,
                            timestamp=timestamp,
                        )
                        trace_event_id = event.id
                        trace_event_sequence = event.sequence
                    else:
                        raise AgentSessionConflict(
                            "only a queued or running turn can be cancelled."
                        )
                    idempotency.complete(
                        expected_reservation=reservation.record,
                        scope=scope,
                        idempotency_key=idempotency_key,
                        selected_provider_id=None,
                        invocation_id=turn_id,
                        trace_event_id=trace_event_id,
                        trace_event_sequence=trace_event_sequence,
                        now=idempotency_now,
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "turn cancellation outcome is unknown; inspect the turn before retrying."
            ) from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("durable turn could not be cancelled.") from exc
        return AgentSessionTurnCancellationResult(turn=self._turn_view(updated), duplicate=False)

    def list_sessions(
        self,
        *,
        limit: int = DEFAULT_AGENT_SESSION_LIMIT,
        include_archived: bool = False,
    ) -> tuple[AgentSessionSummary, ...]:
        normalized_limit = _limit(limit, maximum=MAX_AGENT_SESSION_LIMIT)
        if type(include_archived) is not bool:
            raise AgentSessionConflict("include_archived is invalid.")
        self._require_ready()
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                records = SQLiteAgentSessionTurnStore(connection).list_sessions(
                    limit=normalized_limit,
                    include_archived=include_archived,
                )
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable("durable sessions could not be read.") from exc
        return tuple(self._summary(record) for record in records)

    def get_session(
        self,
        *,
        session_id: str,
        limit: int = DEFAULT_AGENT_SESSION_TURN_LIMIT,
        after_sequence: int | None = None,
    ) -> AgentSessionView:
        session_id = validate_uuid("session_id", session_id)
        normalized_limit = _limit(limit, maximum=MAX_AGENT_SESSION_LIMIT)
        if after_sequence is not None and (type(after_sequence) is not int or after_sequence < 0):
            raise AgentSessionConflict("turn cursor is invalid.")
        self._require_ready()
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                store = SQLiteAgentSessionTurnStore(connection)
                session = store.get_session(session_id)
                if session is None:
                    raise AgentSessionNotFound("agent session was not found.")
                records = store.list_for_conversation(
                    conversation_id=session_id,
                    limit=normalized_limit + 1,
                    after_sequence=after_sequence,
                )
        except AgentSessionError:
            raise
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable("durable session could not be read.") from exc
        page = records[:normalized_limit]
        return AgentSessionView(
            summary=self._summary(session),
            turns=tuple(self._turn_view(record) for record in page),
            has_more=len(records) > normalized_limit,
            next_cursor=(page[-1].accepted_event_sequence if page else after_sequence),
        )

    def get_turn(self, *, session_id: str, turn_id: str) -> AgentSessionTurnView:
        session_id = validate_uuid("session_id", session_id)
        turn_id = validate_uuid("turn_id", turn_id)
        self._require_ready()
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                record = SQLiteAgentSessionTurnStore(connection).get(turn_id)
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable("durable turn could not be read.") from exc
        if record is None or record.conversation_id != session_id:
            raise AgentSessionNotFound("agent session turn was not found.")
        return self._turn_view(record)

    def read_artifact_content(
        self,
        *,
        session_id: str,
        turn_id: str,
        artifact_version_id: str,
    ) -> AgentSessionArtifactContent:
        session_id = validate_uuid("session_id", session_id)
        turn_id = validate_uuid("turn_id", turn_id)
        artifact_version_id = validate_uuid("artifact_version_id", artifact_version_id)
        self._require_ready()
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                store = SQLiteAgentSessionTurnStore(connection)
                session = store.get_session(session_id)
                record = store.get(turn_id)
                if session is None or session.archived:
                    raise AgentSessionNotFound("agent session was not found.")
                if record is None or record.conversation_id != session_id:
                    raise AgentSessionNotFound("agent session turn was not found.")
                selected_attachment = next(
                    (
                        item
                        for item in record.attachments
                        if item.artifact_version_id == artifact_version_id
                    ),
                    None,
                )
                if selected_attachment is not None:
                    selected: AgentSessionTurnAttachment | AgentSessionTurnOutputArtifact = (
                        selected_attachment
                    )
                    _require_input_artifact_graph(
                        connection,
                        app_home=self._app_home,
                        turn_id=turn_id,
                        attachment=selected_attachment,
                    )
                else:
                    artifacts, error = self._read_output_artifacts(record)
                    if error is not None:
                        raise AgentSessionUnavailable(error)
                    selected_output = next(
                        (
                            item
                            for item in artifacts
                            if item.artifact_version_id == artifact_version_id
                        ),
                        None,
                    )
                    if selected_output is None:
                        raise AgentSessionNotFound("Agent session artifact was not found.")
                    selected = selected_output
                    _require_output_artifact_graph(
                        connection,
                        turn_id=turn_id,
                        artifact=selected_output,
                    )
        except AgentSessionError:
            raise
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable("Agent session artifact could not be read.") from exc
        try:
            content = LocalObjectStore(root=self._app_home / "objects").get(
                ObjectId(selected.content_object_id)
            )
        except (OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable("Agent session artifact content is unavailable.") from exc
        if len(content) != selected.size_bytes:
            raise AgentSessionUnavailable("Agent session artifact content size changed.")
        return AgentSessionArtifactContent(
            session_id=session_id,
            turn_id=turn_id,
            artifact_id=selected.artifact_id,
            artifact_version_id=selected.artifact_version_id,
            content_object_id=selected.content_object_id,
            display_name=selected.display_name,
            media_type=selected.media_type,
            content=content,
        )

    def read_submitted_text_blocks(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
    ) -> tuple[str, ...]:
        """Read the bounded immutable input for an exact current worker claim."""

        _require_claimed_record(claimed, generation_id=generation_id)
        blocks, error = self._read_text_blocks(claimed.submitted_content_object_id)
        if error is not None:
            raise AgentSessionUnavailable(error)
        if not blocks:
            raise AgentSessionUnavailable("submitted turn content is empty.")
        return blocks

    def read_submitted_request_blocks(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
    ) -> tuple[Mapping[str, Any], ...]:
        """Revalidate and transiently materialize one exact accepted turn."""

        text_blocks = self.read_submitted_text_blocks(
            claimed=claimed,
            generation_id=generation_id,
        )
        if not claimed.attachments:
            return tuple({"type": "text", "text": text} for text in text_blocks)
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                _require_current_attachment_graph(
                    connection,
                    app_home=self._app_home,
                    attachments=claimed.attachments,
                )
        except AgentSessionError:
            raise
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable(
                "accepted attachment graph could not be revalidated."
            ) from exc

        objects = LocalObjectStore(root=self._app_home / "objects")
        materialized: list[Mapping[str, Any]] = [
            {"type": "text", "text": text} for text in text_blocks
        ]
        try:
            for attachment in claimed.attachments:
                content = objects.get(ObjectId(attachment.content_object_id))
                if len(content) != attachment.size_bytes:
                    raise AgentSessionUnavailable("accepted attachment content size changed.")
                materialized.append(
                    {
                        "type": "artifact",
                        "artifact_id": attachment.artifact_id,
                        "artifact_version_id": attachment.artifact_version_id,
                        "content_object_id": attachment.content_object_id,
                        "display_name": attachment.display_name,
                        "media_type": attachment.media_type,
                        "size_bytes": attachment.size_bytes,
                        "encoding": "base64",
                        "data": base64.b64encode(content).decode("ascii"),
                    }
                )
        except (OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable("accepted attachment content is unavailable.") from exc
        return tuple(materialized)

    def read_bounded_conversation_history(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        authority_revalidator: Callable[[ScopedPermissionGrantStore], None],
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentRunConversationHistorySource:
        """Select, materialize, and attest one closed prior-turn history snapshot."""

        _require_claimed_record(claimed, generation_id=generation_id)
        if not agent_run_execution_profile_uses_conversation_history(claimed.execution_profile):
            raise AgentSessionConflict(
                "conversation history is unavailable for this execution profile."
            )
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction():
                    authority_revalidator(SQLiteScopedPermissionGrantStore(connection))
                    current = turns.get(claimed.turn_id)
                    _require_current_claim(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    candidates = turns.completed_before(
                        conversation_id=claimed.conversation_id,
                        accepted_event_sequence=claimed.accepted_event_sequence,
                        limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
                    )
                    source, selected_pairs = _materialize_bounded_conversation_history(
                        connection,
                        app_home=self._app_home,
                        conversation_id=claimed.conversation_id,
                        candidates=candidates,
                    )
                    events.append(
                        event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=context_selection_event_payload(
                            {
                                "turn_id": claimed.turn_id,
                                "conversation_id": claimed.conversation_id,
                                "execution_profile": claimed.execution_profile,
                                "agent_provider_id": (
                                    claimed.conversation_authority_agent_provider_id
                                ),
                                "agent_provider_plugin_id": (
                                    claimed.conversation_authority_agent_provider_plugin_id
                                ),
                                "candidate_watermark": claimed.accepted_event_sequence,
                                "hard_limit_digest": (AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST),
                                "truncated": source.truncated,
                                "selected_pairs": selected_pairs,
                            }
                        ),
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "conversation history selection outcome is unknown."
            ) from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("conversation history could not be selected.") from exc
        return source

    def settle_requested_cancellation(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        agent_run_invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        move_id: str | None = None,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnRecord | None:
        """Close a requested cancellation after known provider custody settles.

        ``None`` means the exact claim is still running and has not been
        cancelled. A returned record is the current durable terminal or
        cancellation state. This operation never interrupts or rolls back a
        dispatched provider effect.
        """

        _require_claimed_record(claimed, generation_id=generation_id)
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as scope:
                    current = turns.get(claimed.turn_id)
                    if current is None:
                        raise AgentSessionNotFound("agent session turn was not found.")
                    if current.state is AgentSessionTurnState.RUNNING:
                        _require_current_claim(
                            current,
                            claimed=claimed,
                            generation_id=generation_id,
                        )
                        return None
                    if current.state is not AgentSessionTurnState.CANCELLATION_REQUESTED:
                        return current
                    _require_current_generation(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    return _cancel_current_turn(
                        registry=registry,
                        scope=scope,
                        events=events,
                        turns=turns,
                        current=current,
                        timestamp=timestamp,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown("turn cancellation settlement is unknown.") from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("turn cancellation could not be settled.") from exc

    def claim_next_turn(self, *, generation_id: str) -> AgentSessionTurnRecord | None:
        generation_id = validate_uuid("generation_id", generation_id)
        self._require_ready()
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction():
                    queued = turns.next_queued()
                    if queued is None:
                        return None
                    event = events.append(
                        event_type=AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
                        actor_id=AGENT_SESSION_ACTOR_ID,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": queued.turn_id,
                                "conversation_id": queued.conversation_id,
                                "generation_id": generation_id,
                                "previous_revision": queued.revision,
                            }
                        ),
                    )
                    return turns.mark_running(
                        turn_id=queued.turn_id,
                        expected_revision=queued.revision,
                        generation_id=generation_id,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        timestamp=timestamp,
                    )
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown("turn dispatch claim outcome is unknown.") from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("next durable turn could not be claimed.") from exc

    def complete_turn(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        response_payload: Mapping[str, Any],
        agent_run_invocation_id: str,
        model_invocation_terminal_event_id: str,
        model_input_message_ids: Sequence[str] = (),
        agent_run_authority_scope: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnRecord:
        _require_claimed_record(claimed, generation_id=generation_id)
        try:
            response = (
                AgentRunArtifactResponse.from_payload(response_payload)
                if agent_run_execution_profile_authors_artifacts(claimed.execution_profile)
                else AgentRunResponse.from_payload(response_payload)
            )
        except AgentRunContractValidationError as exc:
            raise AgentSessionConflict("Agent Run returned an invalid public response.") from exc
        if response.payload["job_id"] != claimed.job_id and claimed.job_id is not None:
            raise AgentSessionConflict("Agent Run completion identity drifted.")
        job_id = response.payload["job_id"]
        run_id = response.payload["run_id"]
        move_id = response.payload["move_id"]
        agent_run_invocation_id = validate_uuid(
            "agent_run_invocation_id",
            agent_run_invocation_id,
        )
        terminal_event_id, lineage_message_ids = _validated_model_input_lineage(
            submitted_message_id=claimed.submitted_message_id,
            terminal_event_id=model_invocation_terminal_event_id,
            history_message_ids=model_input_message_ids,
            terminal_required=True,
        )
        try:
            stored_output = store_text_blocks_content(
                self._app_home,
                response.text_outputs,
            )
        except MessageGraphWriteError as exc:
            raise AgentSessionUnavailable("Agent Run output could not be stored.") from exc
        artifact_drafts = response.artifacts if type(response) is AgentRunArtifactResponse else ()
        try:
            objects = LocalObjectStore(root=self._app_home / "objects")
            stored_artifacts = tuple(objects.put(draft.content) for draft in artifact_drafts)
        except (OSError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable("Agent Run artifact output could not be stored.") from exc
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as scope:
                    current = turns.get(claimed.turn_id)
                    if (
                        current is not None
                        and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                    ):
                        _require_current_generation(
                            current,
                            claimed=claimed,
                            generation_id=generation_id,
                        )
                        _record_model_input_lineage(
                            connection=connection,
                            events=events,
                            turns=turns,
                            registry=registry,
                            scope=scope,
                            current=current,
                            claimed=claimed,
                            terminal_event_id=terminal_event_id,
                            message_ids=lineage_message_ids,
                            agent_run_invocation_id=agent_run_invocation_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            agent_run_authority_scope=agent_run_authority_scope,
                            expected_agent_run_state="completed",
                            actor_id=current.selection.agent_provider_plugin_id,
                        )
                        return _cancel_current_turn(
                            registry=registry,
                            scope=scope,
                            events=events,
                            turns=turns,
                            current=current,
                            timestamp=timestamp,
                            agent_run_invocation_id=agent_run_invocation_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            actor_id=actor_id,
                        )
                    _require_current_claim(current, claimed=claimed, generation_id=generation_id)
                    _record_model_input_lineage(
                        connection=connection,
                        events=events,
                        turns=turns,
                        registry=registry,
                        scope=scope,
                        current=current,
                        claimed=claimed,
                        terminal_event_id=terminal_event_id,
                        message_ids=lineage_message_ids,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        agent_run_authority_scope=agent_run_authority_scope,
                        expected_agent_run_state="completed",
                        actor_id=current.selection.agent_provider_plugin_id,
                    )
                    output = record_message_graph_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        conversation_id=claimed.conversation_id,
                        content_object_id=stored_output.object_id.value,
                        content_size_bytes=stored_output.size_bytes,
                        actor_id=actor_id,
                    )
                    output_artifacts = _record_output_artifact_graphs(
                        registry=registry,
                        scope=scope,
                        turn_id=claimed.turn_id,
                        drafts=artifact_drafts,
                        stored_objects=stored_artifacts,
                        actor_id=actor_id,
                    )
                    _record_execution_relations(
                        registry=registry,
                        scope=scope,
                        turn_id=claimed.turn_id,
                        output_message_id=output.message_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
                    event = events.append(
                        event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": claimed.turn_id,
                                "conversation_id": claimed.conversation_id,
                                "output_message_id": output.message_id,
                                "output_content_object_id": output.content_object_id,
                                "agent_run_invocation_id": agent_run_invocation_id,
                                "job_id": job_id,
                                "run_id": run_id,
                                "move_id": move_id,
                                "model_invocation_terminal_event_id": terminal_event_id,
                                "model_input_message_ids": list(lineage_message_ids),
                                "output_artifacts": [
                                    _output_artifact_event_payload(item)
                                    for item in output_artifacts
                                ],
                                "previous_revision": current.revision,
                            }
                        ),
                    )
                    return turns.mark_terminal(
                        turn_id=claimed.turn_id,
                        expected_revision=current.revision,
                        state=AgentSessionTurnState.COMPLETED,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        reason_code="completed",
                        reason="Core completed the durable turn.",
                        timestamp=timestamp,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        output_message_id=output.message_id,
                        output_content_object_id=output.content_object_id,
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown("turn completion outcome is unknown.") from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("durable turn could not be completed.") from exc

    def complete_sequential_turn(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        response_payload: Mapping[str, Any],
        agent_run_invocation_id: str,
        artifacts: AgentRunArtifactPublication | None = None,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnRecord:
        """Publish one freshly proven ADR-123 terminal result into its conversation."""

        _require_claimed_record(claimed, generation_id=generation_id)
        _require_sequential_completion_execution_profile(claimed.execution_profile)
        try:
            response = AgentRunSequentialResponse(response_payload)
        except AgentRunSequentialContractValidationError as exc:
            raise AgentSessionConflict(
                "sequential Agent Run returned an invalid response."
            ) from exc
        invocation_id = validate_uuid("agent_run_invocation_id", agent_run_invocation_id)
        job_id = response.payload["job_id"]
        run_id = response.payload["run_id"]
        move_id = response.payload["final_move_id"]
        if move_id is None:
            raise AgentSessionConflict("sequential Agent Run returned no final Move.")
        if claimed.job_id is not None and claimed.job_id != job_id:
            raise AgentSessionConflict("sequential Agent Run completion identity drifted.")
        _require_proven_sequential_completion(
            app_home=self._app_home,
            response=response,
            invocation_id=invocation_id,
            execution_profile=claimed.execution_profile,
        )
        if artifacts is None:
            artifact_drafts: tuple[AgentRunArtifactDraft, ...] = ()
        elif type(artifacts) is AgentRunArtifactPublication:
            artifact_drafts = artifacts.artifacts
        else:
            raise AgentSessionConflict("sequential Agent Run artifact output is invalid.")
        try:
            stored_output = store_text_blocks_content(
                self._app_home,
                tuple(block["text"] for block in response.payload["output"]),
            )
        except MessageGraphWriteError as exc:
            raise AgentSessionUnavailable(
                "sequential Agent Run output could not be stored."
            ) from exc
        try:
            objects = LocalObjectStore(root=self._app_home / "objects")
            stored_artifacts = tuple(objects.put(draft.content) for draft in artifact_drafts)
        except (OSError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable(
                "sequential Agent Run artifact output could not be stored."
            ) from exc
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as scope:
                    current = turns.get(claimed.turn_id)
                    if (
                        current is not None
                        and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                    ):
                        _require_current_generation(
                            current,
                            claimed=claimed,
                            generation_id=generation_id,
                        )
                        return _cancel_current_turn(
                            registry=registry,
                            scope=scope,
                            events=events,
                            turns=turns,
                            current=current,
                            timestamp=timestamp,
                            agent_run_invocation_id=invocation_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            actor_id=actor_id,
                        )
                    _require_current_claim(current, claimed=claimed, generation_id=generation_id)
                    output = record_message_graph_in_current_transaction(
                        registry=registry,
                        scope=scope,
                        conversation_id=claimed.conversation_id,
                        content_object_id=stored_output.object_id.value,
                        content_size_bytes=stored_output.size_bytes,
                        actor_id=actor_id,
                    )
                    output_artifacts = _record_output_artifact_graphs(
                        registry=registry,
                        scope=scope,
                        turn_id=claimed.turn_id,
                        drafts=artifact_drafts,
                        stored_objects=stored_artifacts,
                        actor_id=actor_id,
                    )
                    _record_execution_relations(
                        registry=registry,
                        scope=scope,
                        turn_id=claimed.turn_id,
                        output_message_id=output.message_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        actor_id=actor_id,
                    )
                    event = events.append(
                        event_type=AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": claimed.turn_id,
                                "conversation_id": claimed.conversation_id,
                                "output_message_id": output.message_id,
                                "output_content_object_id": output.content_object_id,
                                "agent_run_invocation_id": invocation_id,
                                "job_id": job_id,
                                "run_id": run_id,
                                "move_id": move_id,
                                "model_invocation_terminal_event_id": None,
                                "model_input_message_ids": [],
                                "output_artifacts": [
                                    _output_artifact_event_payload(item)
                                    for item in output_artifacts
                                ],
                                "previous_revision": current.revision,
                            }
                        ),
                    )
                    return turns.mark_terminal(
                        turn_id=claimed.turn_id,
                        expected_revision=current.revision,
                        state=AgentSessionTurnState.COMPLETED,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        reason_code="completed",
                        reason="Core completed the durable sequential turn.",
                        timestamp=timestamp,
                        agent_run_invocation_id=invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        output_message_id=output.message_id,
                        output_content_object_id=output.content_object_id,
                    )
        except AgentSessionError:
            raise
        except TransactionOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "sequential turn completion outcome is unknown."
            ) from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable(
                "durable sequential turn could not be completed."
            ) from exc

    def fail_turn(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        reason_code: str,
        reason: str,
        outcome_unknown: bool,
        agent_run_invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        move_id: str | None = None,
        model_invocation_terminal_event_id: str | None = None,
        model_input_message_ids: Sequence[str] = (),
        agent_run_authority_scope: str | None = None,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnRecord:
        _require_claimed_record(claimed, generation_id=generation_id)
        terminal_event_id, lineage_message_ids = _validated_model_input_lineage(
            submitted_message_id=claimed.submitted_message_id,
            terminal_event_id=model_invocation_terminal_event_id,
            history_message_ids=model_input_message_ids,
            terminal_required=False,
        )
        state = (
            AgentSessionTurnState.OUTCOME_UNKNOWN
            if outcome_unknown
            else AgentSessionTurnState.FAILED
        )
        event_type = (
            AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE
            if outcome_unknown
            else AGENT_SESSION_TURN_FAILED_EVENT_TYPE
        )
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                registry = _brane_registry(connection, transactions=transactions, events=events)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction() as scope:
                    current = turns.get(claimed.turn_id)
                    if current is None:
                        raise AgentSessionNotFound("agent session turn was not found.")
                    if current.state not in {
                        AgentSessionTurnState.RUNNING,
                        AgentSessionTurnState.CANCELLATION_REQUESTED,
                    }:
                        return current
                    _require_current_generation(
                        current,
                        claimed=claimed,
                        generation_id=generation_id,
                    )
                    if (
                        current.state is AgentSessionTurnState.CANCELLATION_REQUESTED
                        and not outcome_unknown
                    ):
                        _record_model_input_lineage(
                            connection=connection,
                            events=events,
                            turns=turns,
                            registry=registry,
                            scope=scope,
                            current=current,
                            claimed=claimed,
                            terminal_event_id=terminal_event_id,
                            message_ids=lineage_message_ids,
                            agent_run_invocation_id=agent_run_invocation_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            agent_run_authority_scope=agent_run_authority_scope,
                            expected_agent_run_state=(None if outcome_unknown else "failed"),
                            actor_id=current.selection.agent_provider_plugin_id,
                        )
                        return _cancel_current_turn(
                            registry=registry,
                            scope=scope,
                            events=events,
                            turns=turns,
                            current=current,
                            timestamp=timestamp,
                            agent_run_invocation_id=agent_run_invocation_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            actor_id=actor_id,
                        )
                    _record_model_input_lineage(
                        connection=connection,
                        events=events,
                        turns=turns,
                        registry=registry,
                        scope=scope,
                        current=current,
                        claimed=claimed,
                        terminal_event_id=terminal_event_id,
                        message_ids=lineage_message_ids,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                        agent_run_authority_scope=agent_run_authority_scope,
                        expected_agent_run_state=(None if outcome_unknown else "failed"),
                        actor_id=current.selection.agent_provider_plugin_id,
                    )
                    if all(value is not None for value in (job_id, run_id, move_id)):
                        _record_turn_execution_relation(
                            registry=registry,
                            scope=scope,
                            turn_id=current.turn_id,
                            job_id=job_id,
                            run_id=run_id,
                            move_id=move_id,
                            actor_id=actor_id,
                        )
                    event = events.append(
                        event_type=event_type,
                        actor_id=actor_id,
                        source=AGENT_SESSION_TURN_EVENT_SOURCE,
                        payload=turn_event_payload(
                            {
                                "turn_id": current.turn_id,
                                "conversation_id": current.conversation_id,
                                "reason_code": reason_code,
                                "agent_run_invocation_id": agent_run_invocation_id,
                                "job_id": job_id,
                                "run_id": run_id,
                                "move_id": move_id,
                                "model_invocation_terminal_event_id": terminal_event_id,
                                "model_input_message_ids": list(lineage_message_ids),
                                "previous_revision": current.revision,
                            }
                        ),
                    )
                    return turns.mark_terminal(
                        turn_id=current.turn_id,
                        expected_revision=current.revision,
                        state=state,
                        expected_state=current.state,
                        event_id=event.id,
                        event_sequence=event.sequence,
                        reason_code=reason_code,
                        reason=reason,
                        timestamp=timestamp,
                        agent_run_invocation_id=agent_run_invocation_id,
                        job_id=job_id,
                        run_id=run_id,
                        move_id=move_id,
                    )
        except AgentSessionError:
            raise
        except TransactionCommitOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown("turn terminal outcome is unknown.") from exc
        except _SESSION_OPERATION_ERRORS as exc:
            raise AgentSessionUnavailable("durable turn could not be terminalized.") from exc

    def reconcile_interrupted_turns(self) -> AgentSessionRecoveryResult:
        self._require_ready()
        recovered: list[str] = []
        while True:
            try:
                with closing(connect_database(database_path(self._app_home))) as connection:
                    transactions = SQLiteUnitOfWork(connection)
                    events = SQLiteEventStore(connection)
                    turns = SQLiteAgentSessionTurnStore(connection)
                    with transactions.transaction():
                        running = turns.list_running(limit=100)
                        if not running:
                            break
                        timestamp = _timestamp_milliseconds(self._clock())
                        for record in running:
                            event = events.append(
                                event_type=AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
                                actor_id=AGENT_SESSION_ACTOR_ID,
                                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                                payload=turn_event_payload(
                                    {
                                        "turn_id": record.turn_id,
                                        "conversation_id": record.conversation_id,
                                        "reason_code": "process_generation_lost",
                                        "previous_generation_id": record.claimed_generation_id,
                                        "previous_revision": record.revision,
                                    }
                                ),
                            )
                            turns.mark_terminal(
                                turn_id=record.turn_id,
                                expected_revision=record.revision,
                                state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                                expected_state=record.state,
                                event_id=event.id,
                                event_sequence=event.sequence,
                                reason_code="process_generation_lost",
                                reason=(
                                    "Core restarted after dispatch; execution outcome cannot be "
                                    "proven."
                                ),
                                timestamp=timestamp,
                                agent_run_invocation_id=record.agent_run_invocation_id,
                                job_id=record.job_id,
                                run_id=record.run_id,
                                move_id=record.move_id,
                            )
                            recovered.append(record.turn_id)
            except TransactionCommitOutcomeUnknownError as exc:
                raise AgentSessionOutcomeUnknown(
                    "startup turn reconciliation outcome is unknown."
                ) from exc
            except _SESSION_OPERATION_ERRORS as exc:
                raise AgentSessionUnavailable(
                    "interrupted durable turns could not be reconciled."
                ) from exc
        return AgentSessionRecoveryResult(outcome_unknown_turn_ids=tuple(recovered))

    def _selection_from_current_preset(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
    ) -> AgentSessionTurnSelection:
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                record = SQLiteAgentRunCompositionPresetStore(connection).get(preset_id)
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable("selected run profile could not be read.") from exc
        if (
            record is None
            or record.status is not AgentRunCompositionPresetStatus.ACTIVE
            or record.revision != preset_revision
        ):
            raise AgentSessionConflict("selected run profile is not current and active.")
        return _selection_from_record(record, model_id=model_id)

    def _selection_from_current_sequential_preset(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
    ) -> tuple[AgentSessionTurnSelection, str]:
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                record = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(preset_id)
        except _SESSION_READ_ERRORS as exc:
            raise AgentSessionUnavailable(
                "selected sequential run profile could not be read."
            ) from exc
        if (
            record is None
            or record.status is not AgentRunCompositionPresetStatus.ACTIVE
            or record.revision != preset_revision
        ):
            raise AgentSessionConflict("selected sequential run profile is not current and active.")
        family = sequential_preset_family(record.document)
        if family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
            raise AgentSessionConflict(
                "selected sequential run profile's computer selection needs updating."
            )
        if family != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
            raise AgentSessionConflict(
                "selected sequential run profile is retained for inspection only."
            )
        return _selection_from_record(record, model_id=model_id), family

    def _summary(self, record: AgentSessionRecord) -> AgentSessionSummary:
        return AgentSessionSummary(
            session_id=record.conversation_id,
            title=self._session_title(record),
            created_at=record.created_at,
            updated_at=record.updated_at,
            turn_count=record.turn_count,
            latest_turn_id=record.latest_turn_id,
            latest_turn_state=(
                record.latest_turn_state.value if record.latest_turn_state is not None else None
            ),
            active_turn_id=record.active_turn_id,
            active_turn_state=(
                record.active_turn_state.value if record.active_turn_state is not None else None
            ),
            archived=record.archived,
            revision=record.session_revision,
        )

    def _session_title(self, record: AgentSessionRecord) -> str:
        if record.title_override is not None:
            return record.title_override
        object_id = record.first_submitted_content_object_id
        if object_id is None:
            return "New session"
        blocks, error = self._read_text_blocks(object_id)
        if error is not None or not blocks:
            return "Agent session"
        compact = " ".join(" ".join(block.split()) for block in blocks).strip()
        if not compact:
            return "Agent session"
        if len(compact) <= SESSION_TITLE_MAX_CHARACTERS:
            return compact
        return compact[: SESSION_TITLE_MAX_CHARACTERS - 1].rstrip() + "…"

    def _turn_view(self, record: AgentSessionTurnRecord) -> AgentSessionTurnView:
        submitted_blocks, submitted_error = self._read_text_blocks(
            record.submitted_content_object_id
        )
        if record.output_content_object_id is None:
            output_blocks, output_error = (), None
        else:
            output_blocks, output_error = self._read_text_blocks(record.output_content_object_id)
        output_artifacts, output_artifacts_error = self._read_output_artifacts(record)
        return AgentSessionTurnView(
            turn_id=record.turn_id,
            session_id=record.conversation_id,
            state=record.state.value,
            revision=record.revision,
            selection=_selection_view(record.selection),
            submitted_message_id=record.submitted_message_id,
            submitted_text_blocks=submitted_blocks,
            submitted_content_error=submitted_error,
            attachments=tuple(
                AgentSessionTurnAttachmentView(
                    position=item.position,
                    artifact_id=item.artifact_id,
                    artifact_version_id=item.artifact_version_id,
                    content_object_id=item.content_object_id,
                    display_name=item.display_name,
                    media_type=item.media_type,
                    size_bytes=item.size_bytes,
                )
                for item in record.attachments
            ),
            attachment_egress_confirmed=record.attachment_egress_confirmed,
            output_message_id=record.output_message_id,
            output_text_blocks=output_blocks,
            output_content_error=output_error,
            output_artifacts=tuple(
                AgentSessionTurnOutputArtifactView(
                    position=item.position,
                    artifact_id=item.artifact_id,
                    artifact_version_id=item.artifact_version_id,
                    content_object_id=item.content_object_id,
                    display_name=item.display_name,
                    media_type=item.media_type,
                    size_bytes=item.size_bytes,
                )
                for item in output_artifacts
            ),
            output_artifacts_error=output_artifacts_error,
            agent_run_invocation_id=record.agent_run_invocation_id,
            job_id=record.job_id,
            run_id=record.run_id,
            move_id=record.move_id,
            reason_code=record.reason_code,
            reason=record.reason,
            accepted_event_sequence=record.accepted_event_sequence,
            latest_event_sequence=record.latest_event_sequence,
            created_at=record.created_at,
            updated_at=record.updated_at,
            started_at=record.started_at,
            terminal_at=record.terminal_at,
        )

    def _read_output_artifacts(
        self,
        record: AgentSessionTurnRecord,
    ) -> tuple[tuple[AgentSessionTurnOutputArtifact, ...], str | None]:
        if record.state is not AgentSessionTurnState.COMPLETED:
            return (), None
        try:
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                event = SQLiteEventStore(connection).get_event(record.latest_event_id)
        except _SESSION_READ_ERRORS:
            return (), "output artifact metadata is unavailable."
        if event is None or event.event_type != AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE:
            return (), "output artifact metadata is unavailable."
        raw = event.payload.get("output_artifacts")
        if raw is None:
            return (
                ((), "output artifact metadata is unavailable.")
                if agent_run_execution_profile_authors_artifacts(record.execution_profile)
                else ((), None)
            )
        if (
            not isinstance(raw, Sequence)
            or isinstance(raw, (str, bytes, bytearray))
            or len(raw) > 4
        ):
            return (), "output artifact metadata is invalid."
        try:
            artifacts = tuple(AgentSessionTurnOutputArtifact(**dict(item)) for item in raw)
        except TypeError, ValueError, AgentSessionTurnValidationError:
            return (), "output artifact metadata is invalid."
        if tuple(item.position for item in artifacts) != tuple(range(1, len(artifacts) + 1)):
            return (), "output artifact metadata is invalid."
        if (
            sum(item.size_bytes for item in artifacts)
            > AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES
        ):
            return (), "output artifact metadata is invalid."
        return artifacts, None

    def _read_text_blocks(self, object_id: str) -> tuple[tuple[str, ...], str | None]:
        try:
            content = LocalObjectStore(root=self._app_home / "objects").get_bounded(
                ObjectId(object_id),
                max_bytes=SESSION_CONTENT_MAX_BYTES,
            )
            if content is None:
                return (), "message content exceeds the bounded session read limit."
            payload = message_content_payload_from_bytes(content)
            return tuple(block["text"] for block in payload["blocks"]), None
        except (
            OSError,
            ObjectNotFoundError,
            ObjectStoreIntegrityError,
            MessageContentValidationError,
        ):
            return (), "message content is unavailable."

    def _require_ready(self) -> None:
        if self._ready_verified:
            return
        inspection = inspect_database(database_path(self._app_home))
        if not inspection.exists or not inspection.reachable or inspection.migration_problem:
            raise AgentSessionUnavailable(
                "Branespace home is not initialized with the current schema."
            )
        self._ready_verified = True

    def _require_source_contract(self) -> None:
        discovery = discover_source_plugins(self._plugin_source_roots)
        if discovery.errors or discovery.conflicts:
            raise AgentSessionUnavailable("core conversations source contract is unavailable.")
        manifests = tuple(record.manifest for record in discovery.records)
        conversations = next(
            (
                manifest
                for manifest in manifests
                if manifest.id == "ai.branespace.core.conversations"
            ),
            None,
        )
        artifacts = next(
            (manifest for manifest in manifests if manifest.id == "ai.branespace.core.artifacts"),
            None,
        )
        if conversations is None or artifacts is None:
            raise AgentSessionUnavailable("core conversations source contract is unavailable.")
        catalog = DeclaredPluginContractCatalog.from_manifests(manifests)
        required = {
            PluginContractKind.BRANE_TYPE: {
                CORE_CONVERSATION_BRANE_TYPE,
                CORE_MESSAGE_BRANE_TYPE,
                CORE_CONVERSATION_TURN_BRANE_TYPE,
            },
            PluginContractKind.RELATION_TYPE: {
                CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
                CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
                CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
                CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
                CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
                CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
                CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            },
            PluginContractKind.EVENT_TYPE: {
                AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
                AGENT_SESSION_RENAMED_EVENT_TYPE,
                AGENT_SESSION_ARCHIVED_EVENT_TYPE,
                AGENT_SESSION_RESTORED_EVENT_TYPE,
                AGENT_SESSION_DELETED_EVENT_TYPE,
                AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
                AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
                AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
                AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
                AGENT_SESSION_TURN_FAILED_EVENT_TYPE,
                AGENT_SESSION_TURN_OUTCOME_UNKNOWN_EVENT_TYPE,
            },
            PluginContractKind.PROJECTION: {
                "conversation_agent_turns",
                "conversation_agent_sessions",
                "conversation_agent_turn_attachments",
                "conversation_agent_session_content_deletions",
            },
        }
        for kind, names in required.items():
            declared = {
                declaration.contract_name
                for declaration in catalog.declarations_for_kind(kind)
                if declaration.plugin_id == conversations.id
            }
            if not names.issubset(declared):
                raise AgentSessionUnavailable("core conversations source contract is unavailable.")
        artifact_required = {
            PluginContractKind.BRANE_TYPE: {
                CORE_ARTIFACT_BRANE_TYPE,
                CORE_ARTIFACT_VERSION_BRANE_TYPE,
            },
            PluginContractKind.RELATION_TYPE: {
                CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            },
        }
        for kind, names in artifact_required.items():
            declared = {
                declaration.contract_name
                for declaration in catalog.declarations_for_kind(kind)
                if declaration.plugin_id == artifacts.id
            }
            if not names.issubset(declared):
                raise AgentSessionUnavailable("core artifacts source contract is unavailable.")


_SESSION_OPERATION_ERRORS = (
    *DATABASE_OPERATION_ERRORS,
    OverflowError,
    AgentSessionDeletionProjectionError,
    BraneValidationError,
    EventValidationError,
    TransactionError,
    CommandIdempotencyValidationError,
    AgentSessionTurnValidationError,
    SequentialAgentRunCompositionPresetValidationError,
)
_SESSION_READ_ERRORS = (
    *DATABASE_OPERATION_ERRORS,
    OverflowError,
    AgentRunCompositionPresetValidationError,
    SequentialAgentRunCompositionPresetValidationError,
    AgentSessionTurnValidationError,
)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _timestamp_milliseconds(value: datetime) -> str:
    normalized = value.astimezone(UTC)
    return normalized.strftime("%Y-%m-%dT%H:%M:%S.") + f"{normalized.microsecond // 1000:03d}Z"


def _idempotency_timestamps(value: datetime) -> tuple[str, str]:
    return _timestamp_seconds(value), _timestamp_seconds(value + AGENT_SESSION_IDEMPOTENCY_TTL)


def _timestamp_seconds(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _command_origin(value: str) -> str:
    if value not in ALLOWED_COMMAND_ORIGINS:
        raise AgentSessionConflict("session command origin is not supported.")
    return value


def _limit(value: int, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise AgentSessionConflict(f"limit must be between 1 and {maximum}.")
    return value


def _selection_from_record(record, *, model_id: str | None) -> AgentSessionTurnSelection:
    document = record.document
    selected_model = document.model_id if model_id is None else model_id
    return AgentSessionTurnSelection(
        preset_id=record.preset_id,
        preset_revision=record.revision,
        preset_display_name=document.display_name,
        agent_provider_id=document.agent_provider_id,
        agent_provider_plugin_id=document.agent_provider_plugin_id,
        model_provider_id=document.model_provider_id,
        model_provider_plugin_id=document.model_provider_plugin_id,
        model_id=selected_model,
    )


def _conversation_authority_selection_for_sequential_turn(
    *,
    model_only_selection: AgentSessionTurnSelection,
    sequential_selection: AgentSessionTurnSelection,
) -> AgentSessionTurnSelection:
    if (
        model_only_selection.agent_provider_plugin_id
        != sequential_selection.agent_provider_plugin_id
    ):
        raise AgentSessionConflict(
            "sequential and companion Agent providers must share one Agent plugin."
        )
    return AgentSessionTurnSelection(
        preset_id=model_only_selection.preset_id,
        preset_revision=model_only_selection.preset_revision,
        preset_display_name=model_only_selection.preset_display_name,
        agent_provider_id=model_only_selection.agent_provider_id,
        agent_provider_plugin_id=model_only_selection.agent_provider_plugin_id,
        model_provider_id=sequential_selection.model_provider_id,
        model_provider_plugin_id=sequential_selection.model_provider_plugin_id,
        model_id=sequential_selection.model_id,
    )


def _selection_view(value: AgentSessionTurnSelection) -> AgentSessionTurnSelectionView:
    return AgentSessionTurnSelectionView(
        preset_id=value.preset_id,
        preset_revision=value.preset_revision,
        preset_display_name=value.preset_display_name,
        agent_provider_id=value.agent_provider_id,
        agent_provider_plugin_id=value.agent_provider_plugin_id,
        model_provider_id=value.model_provider_id,
        model_provider_plugin_id=value.model_provider_plugin_id,
        model_id=value.model_id,
    )


def _duplicate_invocation_id(reservation) -> str | None:
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        return None
    if reservation.state is CommandIdempotencyReservationState.RESERVED:
        return None
    if (
        reservation.state is CommandIdempotencyReservationState.DUPLICATE_COMPLETED
        and reservation.record is not None
        and reservation.record.invocation_id is not None
    ):
        return validate_uuid("idempotency invocation_id", reservation.record.invocation_id)
    raise AgentSessionUnavailable("durable command idempotency is not terminal.")


def _brane_registry(
    connection,
    *,
    transactions: SQLiteUnitOfWork,
    events: SQLiteEventStore,
) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=events,
        transactions=transactions,
    )


def _participant(
    role: str,
    target_type: RelationTargetType,
    target_id: str,
    position: int,
) -> RelationParticipant:
    return RelationParticipant(
        role=role,
        target_type=target_type,
        target_id=target_id,
        position=position,
    )


def _create_relation(
    registry: BraneRegistryService,
    scope,
    *,
    relation_type: str,
    participants: tuple[RelationParticipant, ...],
    actor_id: str | None,
):
    return registry.create_relation_in_current_transaction(
        scope=scope,
        relation_type=relation_type,
        participants=participants,
        actor_id=actor_id,
    )


def _attachment_event_payload(
    attachment: AgentSessionTurnAttachment,
) -> Mapping[str, Any]:
    return {
        "position": attachment.position,
        "artifact_id": attachment.artifact_id,
        "artifact_version_id": attachment.artifact_version_id,
        "content_object_id": attachment.content_object_id,
        "display_name": attachment.display_name,
        "media_type": attachment.media_type,
        "size_bytes": attachment.size_bytes,
    }


def _record_output_artifact_graphs(
    *,
    registry: BraneRegistryService,
    scope,
    turn_id: str,
    drafts: tuple[AgentRunArtifactDraft, ...],
    stored_objects: tuple[StoredObject, ...],
    actor_id: str | None,
) -> tuple[AgentSessionTurnOutputArtifact, ...]:
    if len(drafts) != len(stored_objects):
        raise AgentSessionUnavailable("Agent Run artifact output custody is incomplete.")
    published: list[AgentSessionTurnOutputArtifact] = []
    for draft, stored_object in zip(drafts, stored_objects, strict=True):
        graph = record_artifact_graph_in_current_transaction(
            registry=registry,
            scope=scope,
            stored_object=stored_object,
            actor_id=actor_id,
        )
        _create_relation(
            registry,
            scope,
            relation_type=CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            participants=(
                _participant("turn", RelationTargetType.BRANE, turn_id, 1),
                _participant("artifact", RelationTargetType.BRANE, graph.artifact.id, 2),
                _participant("version", RelationTargetType.BRANE, graph.version.id, 3),
            ),
            actor_id=actor_id,
        )
        published.append(
            AgentSessionTurnOutputArtifact(
                position=draft.position,
                artifact_id=graph.artifact.id,
                artifact_version_id=graph.version.id,
                content_object_id=stored_object.object_id.value,
                display_name=draft.display_name,
                media_type=draft.media_type,
                size_bytes=stored_object.size_bytes,
            )
        )
    return tuple(published)


def _output_artifact_event_payload(
    artifact: AgentSessionTurnOutputArtifact,
) -> Mapping[str, Any]:
    return {
        "position": artifact.position,
        "artifact_id": artifact.artifact_id,
        "artifact_version_id": artifact.artifact_version_id,
        "content_object_id": artifact.content_object_id,
        "display_name": artifact.display_name,
        "media_type": artifact.media_type,
        "size_bytes": artifact.size_bytes,
    }


def _require_current_attachment_graph(
    connection,
    *,
    app_home: Path,
    attachments: tuple[AgentSessionTurnAttachment, ...],
) -> None:
    if not attachments:
        return
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    objects = LocalObjectStore(root=app_home / "objects")
    for attachment in attachments:
        artifact = branes.get_brane(attachment.artifact_id)
        version = branes.get_brane(attachment.artifact_version_id)
        if artifact is None or artifact.brane_type != CORE_ARTIFACT_BRANE_TYPE:
            raise AgentSessionConflict("selected attachment artifact is unavailable.")
        if version is None or version.brane_type != CORE_ARTIFACT_VERSION_BRANE_TYPE:
            raise AgentSessionConflict("selected attachment version is unavailable.")
        artifact_version = relations.find_relation_by_type_and_participants(
            relation_type=CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
            participants=(
                _participant(
                    "artifact",
                    RelationTargetType.BRANE,
                    attachment.artifact_id,
                    1,
                ),
                _participant(
                    "version",
                    RelationTargetType.BRANE,
                    attachment.artifact_version_id,
                    2,
                ),
            ),
        )
        version_content = relations.find_relation_by_type_and_participants(
            relation_type=CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            participants=(
                _participant(
                    "version",
                    RelationTargetType.BRANE,
                    attachment.artifact_version_id,
                    1,
                ),
                _participant(
                    "content",
                    RelationTargetType.OBJECT,
                    attachment.content_object_id,
                    2,
                ),
            ),
        )
        if artifact_version is None or version_content is None:
            raise AgentSessionConflict("selected attachment graph is unavailable.")
        try:
            stored = objects.inspect_metadata(ObjectId(attachment.content_object_id))
        except (OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionConflict("selected attachment content is unavailable.") from exc
        if stored.size_bytes != attachment.size_bytes:
            raise AgentSessionConflict("selected attachment content size is invalid.")


def _require_output_artifact_graph(
    connection,
    *,
    turn_id: str,
    artifact: AgentSessionTurnOutputArtifact,
) -> None:
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    turn = branes.get_brane(turn_id)
    artifact_brane = branes.get_brane(artifact.artifact_id)
    version = branes.get_brane(artifact.artifact_version_id)
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact turn is unavailable.")
    if artifact_brane is None or artifact_brane.brane_type != CORE_ARTIFACT_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact is unavailable.")
    if version is None or version.brane_type != CORE_ARTIFACT_VERSION_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent output artifact version is unavailable.")
    expected = (
        (
            CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, turn_id, 1),
                _participant("artifact", RelationTargetType.BRANE, artifact.artifact_id, 2),
                _participant(
                    "version",
                    RelationTargetType.BRANE,
                    artifact.artifact_version_id,
                    3,
                ),
            ),
        ),
        (
            CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
            (
                _participant("artifact", RelationTargetType.BRANE, artifact.artifact_id, 1),
                _participant(
                    "version",
                    RelationTargetType.BRANE,
                    artifact.artifact_version_id,
                    2,
                ),
            ),
        ),
        (
            CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                _participant(
                    "version",
                    RelationTargetType.BRANE,
                    artifact.artifact_version_id,
                    1,
                ),
                _participant(
                    "content",
                    RelationTargetType.OBJECT,
                    artifact.content_object_id,
                    2,
                ),
            ),
        ),
    )
    if any(
        relations.find_relation_by_type_and_participants(
            relation_type=relation_type,
            participants=participants,
        )
        is None
        for relation_type, participants in expected
    ):
        raise AgentSessionUnavailable("Agent output artifact graph is unavailable.")


def _require_input_artifact_graph(
    connection,
    *,
    app_home: Path,
    turn_id: str,
    attachment: AgentSessionTurnAttachment,
) -> None:
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    turn = branes.get_brane(turn_id)
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("Agent session attachment turn is unavailable.")
    relation = relations.find_relation_by_type_and_participants(
        relation_type=CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
        participants=(
            _participant("turn", RelationTargetType.BRANE, turn_id, 1),
            _participant(
                "artifact_version",
                RelationTargetType.BRANE,
                attachment.artifact_version_id,
                2,
            ),
        ),
    )
    if relation is None:
        raise AgentSessionUnavailable("Agent session attachment graph is unavailable.")
    try:
        _require_current_attachment_graph(
            connection,
            app_home=app_home,
            attachments=(attachment,),
        )
    except AgentSessionConflict as exc:
        raise AgentSessionUnavailable("Agent session attachment graph is unavailable.") from exc


def _materialize_bounded_conversation_history(
    connection,
    *,
    app_home: Path,
    conversation_id: str,
    candidates: Sequence[CompletedConversationTurnCandidate],
) -> tuple[AgentRunConversationHistorySource, list[Mapping[str, Any]]]:
    if len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT:
        raise AgentSessionUnavailable("conversation history candidate selection is invalid.")

    bounded_candidates = tuple(candidates[:AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT])
    truncated = len(candidates) > AGENT_SESSION_HISTORY_CANDIDATE_TURN_LIMIT
    objects = LocalObjectStore(root=app_home / "objects")
    selected: list[
        tuple[
            CompletedConversationTurnCandidate,
            tuple[str, ...],
            tuple[str, ...],
            int,
            int,
        ]
    ] = []
    aggregate_object_bytes = 0
    aggregate_text_characters = 0

    for candidate in bounded_candidates:
        if len(selected) >= AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT:
            truncated = True
            break
        _require_completed_history_candidate_graph(
            connection,
            conversation_id=conversation_id,
            candidate=candidate,
        )
        try:
            submitted_object = ObjectId(candidate.submitted_content_object_id)
            output_object = ObjectId(candidate.output_content_object_id)
            submitted_metadata = objects.inspect_metadata(submitted_object)
            output_metadata = objects.inspect_metadata(output_object)
        except (ValueError, OSError, ObjectNotFoundError, ObjectStoreIntegrityError) as exc:
            raise AgentSessionUnavailable(
                "a selected conversation history object is unavailable."
            ) from exc
        if (
            submitted_metadata.size_bytes > AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT
            or output_metadata.size_bytes > AGENT_SESSION_HISTORY_CONTENT_OBJECT_BYTE_LIMIT
        ):
            raise AgentSessionUnavailable(
                "a selected conversation history object exceeds its hard limit."
            )
        pair_object_bytes = submitted_metadata.size_bytes + output_metadata.size_bytes
        if (
            aggregate_object_bytes + pair_object_bytes
            > AGENT_SESSION_HISTORY_AGGREGATE_OBJECT_BYTE_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history pair exceeds the aggregate "
                    "object-byte hard limit."
                )
            truncated = True
            break
        try:
            submitted_content = objects.get_bounded(
                submitted_object,
                max_bytes=submitted_metadata.size_bytes,
            )
            output_content = objects.get_bounded(
                output_object,
                max_bytes=output_metadata.size_bytes,
            )
            if submitted_content is None or output_content is None:
                raise AgentSessionUnavailable(
                    "a selected conversation history object changed during materialization."
                )
            submitted_payload = message_content_payload_from_bytes(submitted_content)
            output_payload = message_content_payload_from_bytes(output_content)
            submitted_blocks = tuple(block["text"] for block in submitted_payload["blocks"])
            output_blocks = tuple(block["text"] for block in output_payload["blocks"])
        except AgentSessionError:
            raise
        except (
            OSError,
            ObjectNotFoundError,
            ObjectStoreIntegrityError,
            MessageContentValidationError,
        ) as exc:
            raise AgentSessionUnavailable(
                "a selected conversation history message is malformed."
            ) from exc
        pair_text_characters = sum(map(len, submitted_blocks + output_blocks))
        if (
            aggregate_text_characters + pair_text_characters
            > AGENT_SESSION_HISTORY_TEXT_CHARACTER_LIMIT
        ):
            if not selected:
                raise AgentSessionUnavailable(
                    "the newest conversation history pair exceeds the decoded-text hard limit."
                )
            truncated = True
            break
        selected.append(
            (
                candidate,
                submitted_blocks,
                output_blocks,
                pair_object_bytes,
                pair_text_characters,
            )
        )
        aggregate_object_bytes += pair_object_bytes
        aggregate_text_characters += pair_text_characters

    if len(selected) < len(bounded_candidates):
        truncated = True

    ordered = tuple(reversed(selected))
    source_messages: list[AgentRunConversationHistorySourceMessage] = []
    selected_pairs: list[Mapping[str, Any]] = []
    for position, (
        candidate,
        submitted_blocks,
        output_blocks,
        pair_object_bytes,
        pair_text_characters,
    ) in enumerate(ordered, start=1):
        source_messages.extend(
            (
                AgentRunConversationHistorySourceMessage(
                    message_id=candidate.submitted_message_id,
                    role="user",
                    text_blocks=submitted_blocks,
                ),
                AgentRunConversationHistorySourceMessage(
                    message_id=candidate.output_message_id,
                    role="assistant",
                    text_blocks=output_blocks,
                ),
            )
        )
        selected_pairs.append(
            {
                "position": position,
                "turn_id": candidate.turn_id,
                "accepted_event_sequence": candidate.accepted_event_sequence,
                "submitted_message_id": candidate.submitted_message_id,
                "submitted_content_object_id": candidate.submitted_content_object_id,
                "output_message_id": candidate.output_message_id,
                "output_content_object_id": candidate.output_content_object_id,
                "pair_object_bytes": pair_object_bytes,
                "pair_text_characters": pair_text_characters,
            }
        )
    return (
        AgentRunConversationHistorySource(
            messages=tuple(source_messages),
            truncated=truncated,
        ),
        selected_pairs,
    )


def _require_completed_history_candidate_graph(
    connection,
    *,
    conversation_id: str,
    candidate: CompletedConversationTurnCandidate,
) -> None:
    branes = SQLiteBraneStore(connection)
    relations = SQLiteRelationStore(connection)
    conversation = branes.get_brane(conversation_id)
    turn = branes.get_brane(candidate.turn_id)
    submitted = branes.get_brane(candidate.submitted_message_id)
    output = branes.get_brane(candidate.output_message_id)
    if conversation is None or conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise AgentSessionUnavailable("conversation history owner is unavailable.")
    if turn is None or turn.brane_type != CORE_CONVERSATION_TURN_BRANE_TYPE:
        raise AgentSessionUnavailable("a conversation history turn is unavailable.")
    if (
        submitted is None
        or submitted.brane_type != CORE_MESSAGE_BRANE_TYPE
        or output is None
        or output.brane_type != CORE_MESSAGE_BRANE_TYPE
    ):
        raise AgentSessionUnavailable("a conversation history message is unavailable.")

    required_relations = (
        (
            CORE_CONVERSATION_HAS_TURN_RELATION_TYPE,
            (
                _participant("conversation", RelationTargetType.BRANE, conversation_id, 1),
                _participant("turn", RelationTargetType.BRANE, candidate.turn_id, 2),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, candidate.turn_id, 1),
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.submitted_message_id,
                    2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
            (
                _participant("turn", RelationTargetType.BRANE, candidate.turn_id, 1),
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.output_message_id,
                    2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                _participant("conversation", RelationTargetType.BRANE, conversation_id, 1),
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.submitted_message_id,
                    2,
                ),
            ),
        ),
        (
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            (
                _participant("conversation", RelationTargetType.BRANE, conversation_id, 1),
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.output_message_id,
                    2,
                ),
            ),
        ),
        (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.submitted_message_id,
                    1,
                ),
                _participant(
                    "content",
                    RelationTargetType.OBJECT,
                    candidate.submitted_content_object_id,
                    2,
                ),
            ),
        ),
        (
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
            (
                _participant(
                    "message",
                    RelationTargetType.BRANE,
                    candidate.output_message_id,
                    1,
                ),
                _participant(
                    "content",
                    RelationTargetType.OBJECT,
                    candidate.output_content_object_id,
                    2,
                ),
            ),
        ),
    )
    if any(
        relations.find_relation_by_type_and_participants(
            relation_type=relation_type,
            participants=participants,
        )
        is None
        for relation_type, participants in required_relations
    ):
        raise AgentSessionUnavailable("a conversation history graph is incomplete.")

    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
        targets=(
            (RelationTargetType.BRANE, candidate.turn_id),
            (RelationTargetType.BRANE, candidate.submitted_message_id),
        ),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
        targets=(
            (RelationTargetType.BRANE, candidate.turn_id),
            (RelationTargetType.BRANE, candidate.output_message_id),
        ),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        targets=((RelationTargetType.BRANE, candidate.submitted_message_id),),
    )
    _require_single_history_relation_for_targets(
        relations,
        relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        targets=((RelationTargetType.BRANE, candidate.output_message_id),),
    )


def _require_single_history_relation_for_targets(
    relations: SQLiteRelationStore,
    *,
    relation_type: str,
    targets: tuple[tuple[RelationTargetType, str], ...],
) -> None:
    for target_type, target_id in targets:
        matching = relations.list_relations_for_target_by_types(
            target_type=target_type.value,
            target_id=target_id,
            relation_types=(relation_type,),
            limit=2,
        )
        if len(matching) != 1:
            raise AgentSessionUnavailable("a conversation history graph has competing relations.")


def _record_turn_execution_relation(
    *,
    registry: BraneRegistryService,
    scope,
    turn_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    actor_id: str | None,
) -> None:
    _create_relation(
        registry,
        scope,
        relation_type=CORE_CONVERSATION_TURN_EXECUTED_AS_AGENT_RUN_RELATION_TYPE,
        actor_id=actor_id,
        participants=(
            _participant("turn", RelationTargetType.BRANE, turn_id, 1),
            _participant("job", RelationTargetType.JOB, job_id, 2),
            _participant("run", RelationTargetType.RUN, run_id, 3),
            _participant("move", RelationTargetType.MOVE, move_id, 4),
        ),
    )


def _record_execution_relations(
    *,
    registry: BraneRegistryService,
    scope,
    turn_id: str,
    output_message_id: str,
    job_id: str,
    run_id: str,
    move_id: str,
    actor_id: str | None,
) -> None:
    _create_relation(
        registry,
        scope,
        relation_type=CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
        actor_id=actor_id,
        participants=(
            _participant("turn", RelationTargetType.BRANE, turn_id, 1),
            _participant("message", RelationTargetType.BRANE, output_message_id, 2),
        ),
    )
    _record_turn_execution_relation(
        registry=registry,
        scope=scope,
        turn_id=turn_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        actor_id=actor_id,
    )
    _create_relation(
        registry,
        scope,
        relation_type=CORE_MESSAGE_GENERATED_BY_AGENT_RUN_RELATION_TYPE,
        actor_id=actor_id,
        participants=(
            _participant("message", RelationTargetType.BRANE, output_message_id, 1),
            _participant("job", RelationTargetType.JOB, job_id, 2),
            _participant("run", RelationTargetType.RUN, run_id, 3),
            _participant("move", RelationTargetType.MOVE, move_id, 4),
        ),
    )


def _require_proven_sequential_completion(
    *,
    app_home: Path,
    response: AgentRunSequentialResponse,
    invocation_id: str,
    execution_profile: str,
) -> None:
    """Require a fresh complete lifecycle whose tail is the returned final Move."""

    payload = response.payload
    inspected = inspect_agent_run_by_profile(
        app_home,
        payload["job_id"],
        after_sequence=0,
        page_limit=256,
    )
    sequential = inspected.sequential_inspection
    if (
        inspected.profile_kind is not AgentRunInspectionProfileKind.SEQUENTIAL
        or sequential is None
        or sequential.classification != "completed"
        or sequential.reason_code is not None
        or sequential.record is None
    ):
        raise AgentSessionConflict("sequential Agent Run completion is not durably proven.")
    record = sequential.record
    page = record["move_page"]
    items = page["items"]
    if (
        record["invocation_id"] != invocation_id
        or record["job_id"] != payload["job_id"]
        or record["run_id"] != payload["run_id"]
        or record["execution_profile"] != execution_profile
        or record["move_count"] != payload["move_count"]
        or page["observed_total"] != payload["move_count"]
        or page["next_after_sequence"] is not None
        or len(items) != payload["move_count"]
        or not items
        or items[-1]["move_id"] != payload["final_move_id"]
        or items[-1]["sequence"] != payload["move_count"]
        or items[-1]["state"] != "completed"
        or record["job_state"] != "completed"
        or record["run_state"] != "completed"
        or record["delegation_state"] != "closed"
    ):
        raise AgentSessionConflict("sequential Agent Run completion identity is inconsistent.")


def _require_sequential_completion_execution_profile(execution_profile: str) -> None:
    if execution_profile not in {
        AGENT_SESSION_SEQUENTIAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    }:
        raise AgentSessionConflict("durable turn is not a sequential Agent run.")


def _validated_model_input_lineage(
    *,
    submitted_message_id: str,
    terminal_event_id: str | None,
    history_message_ids: Sequence[str],
    terminal_required: bool,
) -> tuple[str | None, tuple[str, ...]]:
    if isinstance(history_message_ids, str | bytes | bytearray):
        raise AgentSessionConflict("model input lineage is invalid.")
    try:
        history = tuple(
            validate_uuid("model_input_message_id", value) for value in history_message_ids
        )
    except TypeError as exc:
        raise AgentSessionConflict("model input lineage is invalid.") from exc
    if (
        len(history) > AGENT_SESSION_HISTORY_SELECTED_TURN_LIMIT * 2
        or len(set(history)) != len(history)
        or submitted_message_id in history
    ):
        raise AgentSessionConflict("model input lineage is invalid.")
    if terminal_event_id is None:
        if terminal_required or history:
            raise AgentSessionConflict("model invocation terminal lineage is incomplete.")
        return None, ()
    terminal = validate_uuid(
        "model_invocation_terminal_event_id",
        terminal_event_id,
    )
    return terminal, (*history, submitted_message_id)


def _record_model_input_lineage(
    *,
    connection,
    events: SQLiteEventStore,
    turns: SQLiteAgentSessionTurnStore,
    registry: BraneRegistryService,
    scope,
    current: AgentSessionTurnRecord,
    claimed: AgentSessionTurnRecord,
    terminal_event_id: str | None,
    message_ids: tuple[str, ...],
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    agent_run_authority_scope: str | None,
    expected_agent_run_state: str | None,
    actor_id: str | None,
) -> tuple[str, ...]:
    if terminal_event_id is None:
        if message_ids:
            raise AgentSessionConflict("model input lineage is invalid.")
        return ()
    _require_exact_model_input_lineage_facts(
        connection,
        events=events,
        turns=turns,
        current=current,
        claimed=claimed,
        terminal_event_id=terminal_event_id,
        message_ids=message_ids,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        agent_run_authority_scope=agent_run_authority_scope,
        expected_agent_run_state=expected_agent_run_state,
    )
    try:
        return record_message_model_invocation_relations_in_current_transaction(
            registry=registry,
            scope=scope,
            message_ids=message_ids,
            terminal_event_id=terminal_event_id,
            relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            actor_id=actor_id,
        )
    except MessageGraphWriteError:
        raise
    except _SESSION_OPERATION_ERRORS as exc:
        raise AgentSessionUnavailable("model input lineage could not be recorded.") from exc


def _require_exact_model_input_lineage_facts(
    connection,
    *,
    events: SQLiteEventStore,
    turns: SQLiteAgentSessionTurnStore,
    current: AgentSessionTurnRecord,
    claimed: AgentSessionTurnRecord,
    terminal_event_id: str,
    message_ids: tuple[str, ...],
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    agent_run_authority_scope: str | None,
    expected_agent_run_state: str | None,
) -> None:
    """Prove the exact terminal, turn ancestry, and selected message batch.

    This runs inside the same SQLite transaction that writes the all-or-none
    ADR-105 relation batch.  Caller-supplied terminal and message identities
    are therefore claims to be proved from canonical durable facts, never
    authority for creating lineage.
    """

    if any(value is None for value in (agent_run_invocation_id, job_id, run_id, move_id)):
        raise AgentSessionConflict("model input lineage durable facts are incomplete.")
    assert agent_run_invocation_id is not None
    assert job_id is not None
    assert run_id is not None
    assert move_id is not None
    try:
        exact_agent_run_invocation_id = validate_uuid(
            "agent_run_invocation_id",
            agent_run_invocation_id,
        )
        exact_job_id = validate_uuid("job_id", job_id)
        exact_run_id = validate_uuid("run_id", run_id)
        exact_move_id = validate_uuid("move_id", move_id)
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("model input lineage durable identities are invalid.") from exc
    if expected_agent_run_state not in {None, "completed", "failed"}:
        raise AgentSessionConflict("Agent Run terminal expectation is invalid.")
    try:
        dispatch_scope = CommandIdempotencyScope(
            command_name=AGENT_RUN_INVOKE_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=agent_run_authority_scope,
            capability_name=AGENT_RUN_CAPABILITY_NAME,
            requested_provider_id=current.selection.agent_provider_id,
        )
        dispatch_record = SQLiteCommandIdempotencyRegistry(connection).get(
            scope=dispatch_scope,
            idempotency_key=f"agent-session-turn-{current.turn_id}",
        )
    except CommandIdempotencyValidationError as exc:
        raise AgentSessionConflict("Agent Run dispatch identity is invalid.") from exc
    if (
        dispatch_record is None
        or dispatch_record.invocation_id != exact_agent_run_invocation_id
        or dispatch_record.selected_provider_id != current.selection.agent_provider_id
    ):
        raise AgentSessionConflict("Agent Run dispatch identity is invalid.")

    terminal_event = events.get_event(terminal_event_id)
    if terminal_event is None:
        raise AgentSessionConflict("model invocation terminal fact does not exist.")
    try:
        terminal_payload = parse_model_invocation_terminal_payload(terminal_event.payload)
    except ModelInvocationValidationError as exc:
        raise AgentSessionConflict("model invocation terminal fact is malformed.") from exc
    expected_terminal_type = {
        "completed": MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
        "failed": MODEL_INVOCATION_FAILED_EVENT_TYPE,
        "response_invalid": MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    }[terminal_payload["terminal_state"]]
    if (
        terminal_event.event_type != expected_terminal_type
        or terminal_event.source != MODEL_INVOCATION_EVENT_SOURCE
        or terminal_event.actor_id != current.selection.agent_provider_plugin_id
        or terminal_payload["caller_plugin_id"] != current.selection.agent_provider_plugin_id
        or terminal_payload["selected_provider_id"] != current.selection.model_provider_id
        or terminal_payload["selected_provider_plugin_id"]
        != current.selection.model_provider_plugin_id
        or terminal_payload["selected_model_id"] != current.selection.model_id
    ):
        raise AgentSessionConflict("model invocation terminal binding is invalid.")

    dispatch_events = tuple(
        event
        for event in events.list_events_by_type(
            event_types=(AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,)
        )
        if event.payload.get("turn_id") == current.turn_id
        and event.payload.get("generation_id") == claimed.claimed_generation_id
    )
    if len(dispatch_events) != 1:
        raise AgentSessionConflict("turn dispatch ancestry is invalid.")
    dispatch_event = dispatch_events[0]
    expected_dispatch_payload = turn_event_payload(
        {
            "turn_id": current.turn_id,
            "conversation_id": current.conversation_id,
            "generation_id": claimed.claimed_generation_id,
            "previous_revision": claimed.revision - 1,
        }
    )
    if (
        dispatch_event.id != claimed.latest_event_id
        or dispatch_event.sequence != claimed.latest_event_sequence
        or dispatch_event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or dispatch_event.actor_id != AGENT_SESSION_ACTOR_ID
        or dispatch_event.payload != expected_dispatch_payload
        or terminal_event.sequence <= dispatch_event.sequence
    ):
        raise AgentSessionConflict("turn dispatch ancestry is invalid.")

    facts = validate_agent_run_facts(
        runtime=SQLiteRuntimeStore(connection),
        events=events,
        relations=SQLiteRelationStore(connection),
        job_id=exact_job_id,
    )
    if (
        not facts.is_valid
        or facts.validation_state not in {"completed", "failed"}
        or (
            expected_agent_run_state is not None
            and facts.validation_state != expected_agent_run_state
        )
        or facts.errors
        or facts.job is None
        or facts.run is None
        or facts.move is None
        or facts.job.id != exact_job_id
        or facts.run.id != exact_run_id
        or facts.move.id != exact_move_id
        or facts.agent_run_invocation_id != exact_agent_run_invocation_id
        or facts.intent_event is None
        or facts.terminal_event is None
        or facts.terminal_event.id != terminal_event.id
        or facts.terminal_event.sequence != terminal_event.sequence
        or facts.relation is None
        or facts.outer_trace_event is None
    ):
        raise AgentSessionConflict("model invocation terminal ancestry is invalid.")
    expected_final_dispatch_state = (
        CommandIdempotencyRecordState.COMPLETED
        if facts.validation_state == "completed"
        else CommandIdempotencyRecordState.FAILED
    )
    assert facts.outer_trace_event is not None
    dispatch_finalization_is_uncertain = (
        expected_agent_run_state is None
        and dispatch_record.state is CommandIdempotencyRecordState.IN_PROGRESS
        and dispatch_record.trace_event_id is None
        and dispatch_record.trace_event_sequence is None
    )
    dispatch_finalization_matches = (
        dispatch_record.state is expected_final_dispatch_state
        and dispatch_record.trace_event_id == facts.outer_trace_event.id
        and dispatch_record.trace_event_sequence == facts.outer_trace_event.sequence
    )
    if not (dispatch_finalization_matches or dispatch_finalization_is_uncertain):
        raise AgentSessionConflict("Agent Run dispatch terminal identity is invalid.")
    try:
        expected_initiator = AgentRunInitiator.for_local_operator(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN
        )
        durable_initiator = AgentRunInitiator.from_payload(facts.job.payload.get("initiator"))
    except AgentRunContractValidationError as exc:
        raise AgentSessionConflict("Agent Run initiator ancestry is invalid.") from exc
    if (
        durable_initiator != expected_initiator
        or facts.job.payload.get("agent_provider_id") != current.selection.agent_provider_id
        or facts.job.payload.get("agent_provider_plugin_id")
        != current.selection.agent_provider_plugin_id
        or facts.job.payload.get("execution_profile") != current.execution_profile
        or facts.move.payload.get("agent_provider_id") != current.selection.agent_provider_id
        or facts.move.payload.get("agent_provider_plugin_id")
        != current.selection.agent_provider_plugin_id
        or facts.move.payload.get("model_provider_id") != current.selection.model_provider_id
        or facts.move.payload.get("model_provider_plugin_id")
        != current.selection.model_provider_plugin_id
        or facts.move.payload.get("selected_model_id") != current.selection.model_id
        or facts.move.payload.get("execution_profile") != current.execution_profile
        or facts.intent_event.sequence <= dispatch_event.sequence
    ):
        raise AgentSessionConflict("Agent Run binding ancestry is invalid.")

    context_events = tuple(
        event
        for event in events.list_events_by_type(
            event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
        )
        if event.payload.get("turn_id") == current.turn_id
    )
    history_profile = agent_run_execution_profile_uses_conversation_history(
        current.execution_profile
    )
    if not history_profile:
        if context_events or message_ids != (current.submitted_message_id,):
            raise AgentSessionConflict("model input lineage selection is invalid.")
        return
    if len(context_events) != 1:
        raise AgentSessionConflict("conversation context selection fact is invalid.")
    context_event = context_events[0]
    try:
        context_payload = context_selection_event_payload(to_json_compatible(context_event.payload))
    except AgentSessionTurnValidationError as exc:
        raise AgentSessionConflict("conversation context selection fact is malformed.") from exc
    if (
        context_event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or context_event.actor_id != AGENT_SESSION_ACTOR_ID
        or context_payload["turn_id"] != current.turn_id
        or context_payload["conversation_id"] != current.conversation_id
        or context_payload["execution_profile"] != current.execution_profile
        or context_payload["agent_provider_id"] != current.selection.agent_provider_id
        or context_payload["agent_provider_plugin_id"] != current.selection.agent_provider_plugin_id
        or context_payload["candidate_watermark"] != current.accepted_event_sequence
        or not dispatch_event.sequence < context_event.sequence < facts.intent_event.sequence
    ):
        raise AgentSessionConflict("conversation context selection binding is invalid.")

    selected_message_ids: list[str] = []
    for pair in context_payload["selected_pairs"]:
        prior = turns.get(pair["turn_id"])
        if (
            prior is None
            or prior.conversation_id != current.conversation_id
            or prior.state is not AgentSessionTurnState.COMPLETED
            or prior.accepted_event_sequence != pair["accepted_event_sequence"]
            or prior.submitted_message_id != pair["submitted_message_id"]
            or prior.submitted_content_object_id != pair["submitted_content_object_id"]
            or prior.output_message_id != pair["output_message_id"]
            or prior.output_content_object_id != pair["output_content_object_id"]
        ):
            raise AgentSessionConflict("selected conversation history turn is invalid.")
        assert prior.output_message_id is not None
        assert prior.output_content_object_id is not None
        _require_completed_history_candidate_graph(
            connection,
            conversation_id=current.conversation_id,
            candidate=CompletedConversationTurnCandidate(
                turn_id=prior.turn_id,
                accepted_event_sequence=prior.accepted_event_sequence,
                submitted_message_id=prior.submitted_message_id,
                submitted_content_object_id=prior.submitted_content_object_id,
                output_message_id=prior.output_message_id,
                output_content_object_id=prior.output_content_object_id,
            ),
        )
        selected_message_ids.extend((prior.submitted_message_id, prior.output_message_id))
    if message_ids != (*selected_message_ids, current.submitted_message_id):
        raise AgentSessionConflict("model input lineage does not match durable selection.")


def _require_claimed_record(
    record: AgentSessionTurnRecord,
    *,
    generation_id: str,
) -> None:
    generation_id = validate_uuid("generation_id", generation_id)
    if (
        not isinstance(record, AgentSessionTurnRecord)
        or record.state is not AgentSessionTurnState.RUNNING
        or record.claimed_generation_id != generation_id
    ):
        raise AgentSessionConflict("turn is not claimed by this Core generation.")


def _require_current_claim(
    current: AgentSessionTurnRecord | None,
    *,
    claimed: AgentSessionTurnRecord,
    generation_id: str,
) -> None:
    if (
        current is None
        or current.turn_id != claimed.turn_id
        or current.state is not AgentSessionTurnState.RUNNING
        or current.revision != claimed.revision
        or current.claimed_generation_id != generation_id
    ):
        raise AgentSessionConflict("durable turn claim is no longer current.")


def _require_current_generation(
    current: AgentSessionTurnRecord,
    *,
    claimed: AgentSessionTurnRecord,
    generation_id: str,
) -> None:
    generation_id = validate_uuid("generation_id", generation_id)
    if (
        current.turn_id != claimed.turn_id
        or current.claimed_generation_id != generation_id
        or current.state
        not in {
            AgentSessionTurnState.RUNNING,
            AgentSessionTurnState.CANCELLATION_REQUESTED,
        }
    ):
        raise AgentSessionConflict("durable turn generation is no longer current.")


def _cancel_current_turn(
    *,
    registry: BraneRegistryService,
    scope,
    events: SQLiteEventStore,
    turns: SQLiteAgentSessionTurnStore,
    current: AgentSessionTurnRecord,
    timestamp: str,
    agent_run_invocation_id: str | None,
    job_id: str | None,
    run_id: str | None,
    move_id: str | None,
    actor_id: str | None,
) -> AgentSessionTurnRecord:
    if current.state is not AgentSessionTurnState.CANCELLATION_REQUESTED:
        raise AgentSessionConflict("turn cancellation has not been requested.")
    if all(value is not None for value in (job_id, run_id, move_id)):
        _record_turn_execution_relation(
            registry=registry,
            scope=scope,
            turn_id=current.turn_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
    event = events.append(
        event_type=AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
        actor_id=actor_id,
        source=AGENT_SESSION_TURN_EVENT_SOURCE,
        payload=turn_event_payload(
            {
                "turn_id": current.turn_id,
                "conversation_id": current.conversation_id,
                "reason_code": "operator_cancelled",
                "previous_revision": current.revision,
                "dispatched": True,
                "agent_run_invocation_id": agent_run_invocation_id,
                "job_id": job_id,
                "run_id": run_id,
                "move_id": move_id,
            }
        ),
    )
    return turns.mark_cancelled(
        turn_id=current.turn_id,
        expected_revision=current.revision,
        expected_state=AgentSessionTurnState.CANCELLATION_REQUESTED,
        event_id=event.id,
        event_sequence=event.sequence,
        timestamp=timestamp,
        agent_run_invocation_id=agent_run_invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
    )
