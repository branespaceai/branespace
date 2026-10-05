"""Bounded Session read projections over canonical graph, event, and object facts."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_input_artifact_graph,
    _require_output_artifact_graph,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionArtifactContent,
    AgentSessionSummary,
    AgentSessionTurnAttachmentView,
    AgentSessionTurnOutputArtifactView,
    AgentSessionTurnSelectionView,
    AgentSessionTurnView,
    AgentSessionView,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_READ_ERRORS,
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
    SESSION_CONTENT_MAX_BYTES,
    SESSION_TITLE_MAX_CHARACTERS,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.agents.conversation_turns.attachments import (
    first_appearance_attachment_versions,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.statistics.repository import SQLiteNativeStatsRepository
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_authors_artifacts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AgentSessionRecord,
    AgentSessionTurnAttachment,
    AgentSessionTurnOutputArtifact,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
)
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.native_stats import AgentRunStatsScope, AgentRunTokenUsage
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.events.token_usage import agent_run_token_usage

from .acquired_artifacts import read_acquired_artifacts


def _limit(value: int, *, maximum: int) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise AgentSessionConflict(f"limit must be between 1 and {maximum}.")
    return value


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


def list_sessions(
    *, app_home: Path, include_archived: bool, normalized_limit: int
) -> tuple[AgentSessionSummary, ...]:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            records = SQLiteAgentSessionTurnStore(connection).list_sessions(
                limit=normalized_limit,
                include_archived=include_archived,
            )
    except _SESSION_READ_ERRORS as exc:
        raise AgentSessionUnavailable("durable sessions could not be read.") from exc
    return tuple(_summary(app_home, record) for record in records)


def get_session(
    *, app_home: Path, session_id: str, after_sequence: int | None, normalized_limit: int
) -> AgentSessionView:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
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
    usage = _token_usage(app_home, page)
    return AgentSessionView(
        summary=_summary(app_home, session),
        turns=tuple(_turn_view(app_home, record, usage=usage) for record in page),
        has_more=len(records) > normalized_limit,
        next_cursor=(page[-1].accepted_event_sequence if page else after_sequence),
    )


def submission_turn_id(
    *,
    app_home: Path,
    session_id: str,
    authority_scope: str,
    agent_provider_id: str,
    idempotency_key: str,
) -> str | None:
    """Read the exact accepted command; absence never proves it was rejected."""

    try:
        validate_uuid("session_id", session_id)
        scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin="local.http",
            authority_scope=authority_scope,
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=agent_provider_id,
        )
        with (
            closing(connect_readonly_database(database_path(app_home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            receipt = SQLiteCommandIdempotencyRegistry(connection).get(
                scope=scope,
                idempotency_key=idempotency_key,
            )
            if (
                receipt is None
                or receipt.state is not CommandIdempotencyRecordState.COMPLETED
                or receipt.invocation_id is None
            ):
                return None
            turns = SQLiteAgentSessionTurnStore(connection)
            turn = turns.get(receipt.invocation_id)
            session = turns.get_session(session_id)
            if (
                turn is None
                or turn.conversation_id != session_id
                or turn.selection.agent_provider_id != agent_provider_id
                or session is None
                or session.archived
            ):
                return None
            return turn.turn_id
    except (AgentSessionTurnValidationError, CommandIdempotencyValidationError) as exc:
        raise AgentSessionConflict("turn submission receipt is invalid.") from exc
    except (*_SESSION_READ_ERRORS, TransactionError) as exc:
        raise AgentSessionUnavailable("turn submission receipt is unavailable.") from exc


def get_turn(*, app_home: Path, session_id: str, turn_id: str) -> AgentSessionTurnView:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            record = SQLiteAgentSessionTurnStore(connection).get(turn_id)
    except _SESSION_READ_ERRORS as exc:
        raise AgentSessionUnavailable("durable turn could not be read.") from exc
    if record is None or record.conversation_id != session_id:
        raise AgentSessionNotFound("agent session turn was not found.")
    return _turn_view(app_home, record)


def read_artifact_content(
    *, app_home: Path, session_id: str, turn_id: str, artifact_version_id: str
) -> AgentSessionArtifactContent:
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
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
                    app_home=app_home,
                    turn_id=turn_id,
                    attachment=selected_attachment,
                )
            else:
                artifacts, error = _read_output_artifacts(app_home, record)
                selected_output = next(
                    (item for item in artifacts if item.artifact_version_id == artifact_version_id),
                    None,
                )
                if selected_output is not None:
                    selected = selected_output
                    _require_output_artifact_graph(
                        connection,
                        turn_id=turn_id,
                        artifact=selected_output,
                    )
                else:
                    acquired = read_acquired_artifacts(connection, app_home=app_home, record=record)
                    selected_acquired = next(
                        (
                            item
                            for item in acquired
                            if item.artifact_version_id == artifact_version_id
                        ),
                        None,
                    )
                    if selected_acquired is None:
                        if error is not None:
                            raise AgentSessionUnavailable(error)
                        raise AgentSessionNotFound("Agent session artifact was not found.")
                    selected = selected_acquired
    except AgentSessionError:
        raise
    except _SESSION_READ_ERRORS as exc:
        raise AgentSessionUnavailable("Agent session artifact could not be read.") from exc
    try:
        content = LocalObjectStore(root=app_home / "objects").get(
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


def _summary(app_home: Path, record: AgentSessionRecord) -> AgentSessionSummary:
    return AgentSessionSummary(
        session_id=record.conversation_id,
        title=_session_title(app_home, record),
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


def _session_title(app_home: Path, record: AgentSessionRecord) -> str:
    if record.title_override is not None:
        return record.title_override
    object_id = record.first_submitted_content_object_id
    if object_id is None:
        return "New session"
    blocks, error = _read_text_blocks(app_home, object_id)
    if error is not None or not blocks:
        return "Agent session"
    compact = " ".join(" ".join(block.split()) for block in blocks).strip()
    if not compact:
        return "Agent session"
    if len(compact) <= SESSION_TITLE_MAX_CHARACTERS:
        return compact
    return compact[: SESSION_TITLE_MAX_CHARACTERS - 1].rstrip() + "…"


def _token_usage(
    app_home: Path, records: Sequence[AgentSessionTurnRecord]
) -> dict[str, AgentRunTokenUsage | None]:
    scopes = tuple(
        AgentRunStatsScope(record.agent_run_invocation_id, record.job_id, record.run_id)
        for record in records
        if record.agent_run_invocation_id is not None
        and record.job_id is not None
        and record.run_id is not None
    )
    try:
        return agent_run_token_usage(SQLiteNativeStatsRepository(database_path(app_home)), scopes)
    except (*_SESSION_READ_ERRORS, ValueError, OverflowError):
        # Optional statistics failure must not hide the conversation or become
        # fabricated zero usage. No provider call or write repairs a read.
        return {}


def _first_attachment_versions(
    app_home: Path, record: AgentSessionTurnRecord
) -> frozenset[str] | None:
    if not record.attachments:
        return frozenset()
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
            return first_appearance_attachment_versions(connection, record)
    except _SESSION_READ_ERRORS:
        # Missing origin evidence suppresses enrichment, never the conversation.
        return None


def _turn_view(
    app_home: Path,
    record: AgentSessionTurnRecord,
    *,
    usage: dict[str, AgentRunTokenUsage | None] | None = None,
) -> AgentSessionTurnView:
    if usage is None:
        usage = _token_usage(app_home, (record,))
    submitted_blocks, submitted_error = _read_text_blocks(
        app_home, record.submitted_content_object_id
    )
    if record.output_content_object_id is None:
        output_blocks, output_error = (), None
    else:
        output_blocks, output_error = _read_text_blocks(app_home, record.output_content_object_id)
    output_artifacts, output_artifacts_error = _read_output_artifacts(app_home, record)
    acquired_artifacts, acquired_artifacts_error = _read_acquired_artifacts(app_home, record)
    first_versions = _first_attachment_versions(app_home, record)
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
                is_first_appearance=(
                    item.artifact_version_id in first_versions
                    if first_versions is not None
                    else None
                ),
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
        acquired_artifacts=tuple(
            AgentSessionTurnAttachmentView(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
            )
            for item in acquired_artifacts
        ),
        acquired_artifacts_error=acquired_artifacts_error,
        token_usage=usage.get(record.agent_run_invocation_id),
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
        execution_profile=record.execution_profile,
    )


def _read_acquired_artifacts(app_home, record):
    if (
        record.execution_profile
        not in {
            OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
            INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
            UNIFIED_FUNCTION_TOOLS_PROFILE,
        }
        or record.job_id is None
        or record.run_id is None
    ):
        return (), None
    try:
        with (
            closing(connect_readonly_database(database_path(app_home))) as connection,
            sqlite_read_snapshot(connection),
        ):
            return read_acquired_artifacts(connection, app_home=app_home, record=record), None
    except (AgentSessionError, *_SESSION_READ_ERRORS):
        return (), "Acquired file metadata could not be verified."


def _read_output_artifacts(
    app_home: Path, record: AgentSessionTurnRecord
) -> tuple[tuple[AgentSessionTurnOutputArtifact, ...], str | None]:
    if record.state is not AgentSessionTurnState.COMPLETED:
        return (), None
    try:
        with closing(connect_readonly_database(database_path(app_home))) as connection:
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
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)) or len(raw) > 4:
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


def _read_text_blocks(app_home: Path, object_id: str) -> tuple[tuple[str, ...], str | None]:
    try:
        content = LocalObjectStore(root=app_home / "objects").get_bounded(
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
