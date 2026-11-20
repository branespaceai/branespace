"""Bounded Session read projections over canonical graph, event, and object facts."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionCatalog,
    AgentSessionSummary,
    AgentSessionTurnSelectionView,
    AgentSessionTurnView,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_READ_ERRORS,
    SESSION_CONTENT_MAX_BYTES,
    SESSION_TITLE_MAX_CHARACTERS,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_AGGREGATE_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_authors_artifacts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
    AgentSessionRecord,
    AgentSessionTurnOutputArtifact,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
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
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.native_stats import NativeStatsRepository
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.substrate.events.token_usage import agent_run_token_usage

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


def read_session_catalog(
    *,
    app_home: Path,
    include_archived: bool,
    normalized_limit: int,
    storage_provider: ConversationStorageProvider | None = None,
) -> AgentSessionCatalog:
    from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
        require_personal_scope,
    )
    from branespace.app.services.agents.sessions.lifecycle.storage import local_conversation_storage
    from branespace.app.services.agents.sessions.projections.corpus_revision import (
        agent_session_corpus_revision_details,
    )

    try:
        with (
            local_conversation_storage(app_home, storage_provider) as provider,
            provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            principal_scope = require_personal_scope(session)
            records = session.conversations.list_private_sessions(
                principal_scope, limit=normalized_limit, include_archived=include_archived
            )
            requested = tuple(
                record.conversation_id
                for record in records
                if record.title_override is None
                and record.first_submitted_content_object_id is not None
            )
            bodies = session.conversations.read_first_submission_content(
                principal_scope,
                conversation_ids=requested,
                max_bytes=SESSION_CONTENT_MAX_BYTES,
            )
            content = dict(zip(requested, bodies, strict=True))
            summaries = tuple(
                _summary(session, record, first_content=content.get(record.conversation_id))
                for record in records
            )
            revision, _ = agent_session_corpus_revision_details(session.conversations)
            result = AgentSessionCatalog(summaries, revision)
        return result
    except (
        ConversationStorageError,
        ResourceAuthorityError,
        TransactionError,
        *_SESSION_READ_ERRORS,
    ) as exc:
        raise AgentSessionUnavailable("durable sessions could not be read.") from exc


_UNREAD_CONTENT = object()


def _summary(
    session, record: AgentSessionRecord, *, first_content=_UNREAD_CONTENT
) -> AgentSessionSummary:
    if first_content is _UNREAD_CONTENT:
        first_content = None
        if record.title_override is None and record.first_submitted_content_object_id is not None:
            from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
                require_personal_scope,
            )

            first_content = session.conversations.read_first_submission_content(
                require_personal_scope(session),
                conversation_ids=(record.conversation_id,),
                max_bytes=SESSION_CONTENT_MAX_BYTES,
            )[0]
    return AgentSessionSummary(
        session_id=record.conversation_id,
        title=_session_title(record, first_content),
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


def _session_title(record: AgentSessionRecord, content: bytes | None) -> str:
    if record.title_override is not None:
        return record.title_override
    if record.first_submitted_content_object_id is None:
        return "New session"
    if content is None:
        return "Agent session"
    try:
        payload = message_content_payload_from_bytes(content)
        blocks = tuple(block["text"] for block in payload["blocks"])
    except MessageContentValidationError:
        return "Agent session"
    compact = " ".join(" ".join(block.split()) for block in blocks).strip()
    if not compact:
        return "Agent session"
    if len(compact) <= SESSION_TITLE_MAX_CHARACTERS:
        return compact
    return compact[: SESSION_TITLE_MAX_CHARACTERS - 1].rstrip() + "…"


def _token_usage(
    app_home: Path,
    records: Sequence[AgentSessionTurnRecord],
    *,
    repository: NativeStatsRepository,
) -> dict[str, AgentRunTokenUsage | None]:
    scopes = tuple(
        AgentRunStatsScope(record.agent_run_invocation_id, record.job_id, record.run_id)
        for record in records
        if record.agent_run_invocation_id is not None
        and record.job_id is not None
        and record.run_id is not None
    )
    if not scopes:
        return {}
    try:
        return agent_run_token_usage(repository, scopes)
    except Exception:
        # Optional statistics failure must not hide the conversation or become
        # fabricated zero usage. No provider call or write repairs a read.
        return {}


def _first_attachment_versions(context, record: AgentSessionTurnRecord) -> frozenset[str] | None:
    if not record.attachments:
        return frozenset()
    try:
        return context.turns.first_appearance_attachment_versions(record)
    except _SESSION_READ_ERRORS:
        # Missing origin evidence suppresses enrichment, never the conversation.
        return None


def _turn_view(
    app_home: Path,
    record: AgentSessionTurnRecord,
    *,
    context,
    usage: dict[str, AgentRunTokenUsage | None] | None = None,
) -> AgentSessionTurnView:
    if usage is None:
        usage = {}
    submitted_blocks, submitted_error = _read_text_blocks(
        context.session, record.submitted_message_id, record.submitted_content_object_id
    )
    if record.output_content_object_id is None:
        output_blocks, output_error = (), None
    else:
        output_blocks, output_error = _read_text_blocks(
            context.session, record.output_message_id, record.output_content_object_id
        )
    output_artifacts, output_artifacts_error = _read_output_artifacts(context.session, record)
    acquired_artifacts, acquired_artifacts_error = _read_acquired_artifacts(
        app_home, record, context=context
    )
    first_versions = _first_attachment_versions(context, record)
    from branespace.app.services.models.context.progress import turn_context_progress

    from .turn_view import materialize_turn_view

    return materialize_turn_view(
        context_compaction=turn_context_progress(context.session, context.principal_scope, record),
        record=record,
        selection=_selection_view(record.selection),
        usage=usage,
        submitted_blocks=submitted_blocks,
        submitted_error=submitted_error,
        output_blocks=output_blocks,
        output_error=output_error,
        output_artifacts=output_artifacts,
        output_artifacts_error=output_artifacts_error,
        acquired_artifacts=acquired_artifacts,
        acquired_artifacts_error=acquired_artifacts_error,
        first_versions=first_versions,
    )


def _read_acquired_artifacts(app_home, record, *, context):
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
        return read_acquired_artifacts(
            storage=context.session,
            principal_scope=context.principal_scope,
            app_home=app_home,
            record=record,
        ), None
    except (AgentSessionError, *_SESSION_READ_ERRORS):
        return (), "Acquired file metadata could not be verified."


def _read_output_artifacts(
    storage, record: AgentSessionTurnRecord
) -> tuple[tuple[AgentSessionTurnOutputArtifact, ...], str | None]:
    if record.state is not AgentSessionTurnState.COMPLETED:
        return (), None
    try:
        event = storage.events.get_event(record.latest_event_id)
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


def _read_text_blocks(
    session, message_id: str, object_id: str
) -> tuple[tuple[str, ...], str | None]:
    return _read_stored_text_blocks(session.structured_content, message_id, object_id)


def _read_stored_text_blocks(store, message_id, object_id):
    try:
        content = MessageContentReader(store, message_id).get_bounded(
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
