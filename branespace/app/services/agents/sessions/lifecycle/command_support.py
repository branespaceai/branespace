"""Session command contracts, admission checks, and persistence composition."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionUnavailable,
)
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_BRANE_TYPE,
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
    CORE_ARTIFACT_VERSION_BRANE_TYPE,
)
from branespace.data_layer.sqlite.agents.conversation_deletions.store import (
    AgentSessionDeletionProjectionError,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_ACCEPTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLATION_REQUESTED_EVENT_TYPE,
    AGENT_SESSION_TURN_CANCELLED_EVENT_TYPE,
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_DISPATCH_STARTED_EVENT_TYPE,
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
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.ports.substrate.transactions import (
    TransactionError,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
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


def _require_source_contract(*, plugin_source_roots: tuple[Path, ...]) -> None:
    discovery = discover_source_plugins(plugin_source_roots)
    if discovery.errors or discovery.conflicts:
        raise AgentSessionUnavailable("core conversations source contract is unavailable.")
    manifests = tuple(record.manifest for record in discovery.records)
    conversations = next(
        (manifest for manifest in manifests if manifest.id == "ai.branespace.core.conversations"),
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
