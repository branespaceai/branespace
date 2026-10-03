"""Stable Agent Session composition API and per-generation readiness boundary."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
)
from branespace.app.services.agents.sessions.context import preset_selection
from branespace.app.services.agents.sessions.context.artifact_graph import (
    _require_current_attachment_graph,
)
from branespace.app.services.agents.sessions.context.history import (
    _materialize_bounded_conversation_history,
)
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionArtifactContent,
    AgentSessionCreateResult,
    AgentSessionDeletionResult,
    AgentSessionMutationResult,
    AgentSessionRecoveryResult,
    AgentSessionSummary,
    AgentSessionTurnCancellationResult,
    AgentSessionTurnSubmissionResult,
    AgentSessionTurnView,
    AgentSessionView,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import (
    command_support,
    completion,
    session_mutations,
    turn_state,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
    _SESSION_READ_ERRORS,
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
    DEFAULT_AGENT_SESSION_LIMIT,
    DEFAULT_AGENT_SESSION_TURN_LIMIT,
    MAX_AGENT_SESSION_LIMIT,
    _command_origin,
    _require_claimed_record,
    _require_current_claim,
    _timestamp_milliseconds,
    _utc_now,
)
from branespace.app.services.agents.sessions.projections import queries
from branespace.app.services.agents.sessions.projections.queries import _limit
from branespace.app.services.governance.notifications.completions import (
    publish_agent_turn_completion,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.agents.conversation_turns.history import (
    conversation_history_before,
)
from branespace.data_layer.sqlite.agents.conversation_turns.store import (
    SQLiteAgentSessionTurnStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
    inspect_database,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactPublication,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_uses_conversation_history,
)
from branespace.kernel.domain.agents.sessions.context_selection import (
    context_selection_event_payload,
)
from branespace.kernel.domain.agents.sessions.history_contracts import (
    AGENT_SESSION_HISTORY_LIMIT_CONTRACT_DIGEST,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    validate_session_title,
    validate_uuid,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)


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
        return session_mutations.create_session(
            app_home=self._app_home,
            clock=self._clock,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )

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
        duplicate = session_mutations.delete_archived_session(
            app_home=self._app_home,
            clock=self._clock,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )
        pending = self.reconcile_pending_content_deletions(session_id=session_id)
        return AgentSessionDeletionResult(
            session_id=session_id,
            duplicate=duplicate,
            content_cleanup_pending=pending > 0,
        )

    def reconcile_pending_content_deletions(self, *, session_id: str | None = None) -> int:
        """Retry crash-safe removal of unreferenced local message objects."""

        self._require_ready()
        return session_mutations.reconcile_pending_content_deletions(
            app_home=self._app_home, session_id=session_id
        )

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
        return session_mutations._mutate_session_metadata(
            app_home=self._app_home,
            clock=self._clock,
            session_id=session_id,
            title=title,
            archived=archived,
            command_name=command_name,
            event_type=event_type,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )

    def submit_turn(
        self,
        *,
        session_id: str,
        preset_id: str,
        preset_revision: str,
        sequential_preset_id: str | None = None,
        sequential_preset_revision: str | None = None,
        run_defaults: Mapping[str, Any] | None = None,
        web_presenter_session_id: str | None = None,
        web_presenter_preacceptance: Callable[[SequentialConversationRunLimits], None]
        | None = None,
        model_id: str | None,
        text_blocks: Sequence[str],
        attachments: Sequence[AgentSessionTurnAttachment] = (),
        attachment_egress_confirmed: bool = False,
        command_origin: str,
        authority_scope: str,
        idempotency_key: str,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
        _routing_attempt_id=None,
    ) -> AgentSessionTurnSubmissionResult:
        from branespace.app.services.agents.sessions.lifecycle.submission import _submit_turn

        return _submit_turn(
            self,
            session_id=session_id,
            preset_id=preset_id,
            preset_revision=preset_revision,
            sequential_preset_id=sequential_preset_id,
            sequential_preset_revision=sequential_preset_revision,
            run_defaults=run_defaults,
            web_presenter_session_id=web_presenter_session_id,
            web_presenter_preacceptance=web_presenter_preacceptance,
            model_id=model_id,
            text_blocks=text_blocks,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            command_origin=command_origin,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            _routing_attempt_id=_routing_attempt_id,
        )[0]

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
        result = turn_state.cancel_turn(
            app_home=self._app_home,
            clock=self._clock,
            session_id=session_id,
            turn_id=turn_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )
        publish_agent_turn_completion(self._app_home, turn_id)
        return result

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
        return queries.list_sessions(
            app_home=self._app_home,
            include_archived=include_archived,
            normalized_limit=normalized_limit,
        )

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
        return queries.get_session(
            app_home=self._app_home,
            session_id=session_id,
            after_sequence=after_sequence,
            normalized_limit=normalized_limit,
        )

    def get_turn(self, *, session_id: str, turn_id: str) -> AgentSessionTurnView:
        session_id = validate_uuid("session_id", session_id)
        turn_id = validate_uuid("turn_id", turn_id)
        self._require_ready()
        return queries.get_turn(app_home=self._app_home, session_id=session_id, turn_id=turn_id)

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
        return queries.read_artifact_content(
            app_home=self._app_home,
            session_id=session_id,
            turn_id=turn_id,
            artifact_version_id=artifact_version_id,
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
                    candidates = conversation_history_before(
                        connection,
                        conversation_id=claimed.conversation_id,
                        accepted_event_sequence=claimed.accepted_event_sequence,
                        limit=AGENT_SESSION_HISTORY_CANDIDATE_FETCH_LIMIT,
                    )
                    source, selected_turns = _materialize_bounded_conversation_history(
                        branes=SQLiteBraneStore(connection),
                        relations=SQLiteRelationStore(connection),
                        objects=LocalObjectStore(root=self._app_home / "objects"),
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
                                "selected_turns": selected_turns,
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
        result = turn_state.settle_requested_cancellation(
            app_home=self._app_home,
            clock=self._clock,
            claimed=claimed,
            generation_id=generation_id,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
        if result is not None:
            publish_agent_turn_completion(self._app_home, result.turn_id)
        return result

    def claim_next_turn(self, *, generation_id: str) -> AgentSessionTurnRecord | None:
        from branespace.app.services.agents.sessions.lifecycle.submission import (
            claim_turn_in_current_transaction,
        )

        generation_id = validate_uuid("generation_id", generation_id)
        self._require_ready()
        timestamp = _timestamp_milliseconds(self._clock())
        try:
            # An idle poll must not take a writer lock. The claim below repeats
            # the queue read under the writer before changing any turn state.
            with closing(connect_readonly_database(database_path(self._app_home))) as connection:
                if SQLiteAgentSessionTurnStore(connection).next_queued() is None:
                    return None
            with closing(connect_database(database_path(self._app_home))) as connection:
                transactions = SQLiteUnitOfWork(connection)
                events = SQLiteEventStore(connection)
                turns = SQLiteAgentSessionTurnStore(connection)
                with transactions.transaction():
                    queued = turns.next_queued()
                    if queued is None:
                        return None
                    return claim_turn_in_current_transaction(
                        turns=turns,
                        events=events,
                        record=queued,
                        generation_id=generation_id,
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
        result = completion.complete_turn(
            app_home=self._app_home,
            clock=self._clock,
            claimed=claimed,
            generation_id=generation_id,
            response_payload=response_payload,
            agent_run_invocation_id=agent_run_invocation_id,
            model_invocation_terminal_event_id=model_invocation_terminal_event_id,
            model_input_message_ids=model_input_message_ids,
            agent_run_authority_scope=agent_run_authority_scope,
            actor_id=actor_id,
        )
        publish_agent_turn_completion(self._app_home, result.turn_id)
        return result

    def complete_sequential_turn(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        response_payload: Mapping[str, Any],
        agent_run_invocation_id: str,
        artifacts: AgentRunArtifactPublication | None = None,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
        _constructed_output=None,
    ) -> AgentSessionTurnRecord:
        """Publish one freshly proven ADR-123 terminal result into its conversation."""
        result = completion.complete_sequential_turn(
            app_home=self._app_home,
            clock=self._clock,
            claimed=claimed,
            generation_id=generation_id,
            response_payload=response_payload,
            agent_run_invocation_id=agent_run_invocation_id,
            artifacts=artifacts,
            actor_id=actor_id,
            _constructed_output=_constructed_output,
        )
        publish_agent_turn_completion(self._app_home, result.turn_id)
        return result

    def fail_turn(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        reason_code: str,
        reason: str,
        outcome_unknown: bool,
        agent_run_completed: bool = False,
        agent_run_invocation_id: str | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        move_id: str | None = None,
        model_invocation_terminal_event_id: str | None = None,
        model_input_message_ids: Sequence[str] = (),
        agent_run_authority_scope: str | None = None,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
    ) -> AgentSessionTurnRecord:
        result = turn_state.fail_turn(
            app_home=self._app_home,
            clock=self._clock,
            claimed=claimed,
            generation_id=generation_id,
            reason_code=reason_code,
            reason=reason,
            outcome_unknown=outcome_unknown,
            agent_run_completed=agent_run_completed,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            model_invocation_terminal_event_id=model_invocation_terminal_event_id,
            model_input_message_ids=model_input_message_ids,
            agent_run_authority_scope=agent_run_authority_scope,
            actor_id=actor_id,
        )
        publish_agent_turn_completion(self._app_home, result.turn_id)
        return result

    def submission_turn_id(
        self,
        *,
        session_id: str,
        authority_scope: str,
        agent_provider_id: str,
        idempotency_key: str,
    ) -> str | None:
        self._require_ready()
        return queries.submission_turn_id(
            app_home=self._app_home,
            session_id=session_id,
            authority_scope=authority_scope,
            agent_provider_id=agent_provider_id,
            idempotency_key=idempotency_key,
        )

    def reconcile_interrupted_turns(self) -> AgentSessionRecoveryResult:
        self._require_ready()
        result = turn_state.reconcile_interrupted_turns(app_home=self._app_home, clock=self._clock)
        for turn_id in result.outcome_unknown_turn_ids:
            publish_agent_turn_completion(self._app_home, turn_id)
        return result

    def _selection_from_current_preset(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
    ) -> AgentSessionTurnSelection:
        return preset_selection._selection_from_current_preset(
            app_home=self._app_home,
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=model_id,
        )

    def _selection_from_current_sequential_preset(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
    ) -> tuple[AgentSessionTurnSelection, str]:
        return preset_selection._selection_from_current_sequential_preset(
            app_home=self._app_home,
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=model_id,
        )

    def _turn_view(self, record: AgentSessionTurnRecord) -> AgentSessionTurnView:
        return queries._turn_view(self._app_home, record)

    def _read_text_blocks(self, object_id: str) -> tuple[tuple[str, ...], str | None]:
        return queries._read_text_blocks(self._app_home, object_id)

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
        return command_support._require_source_contract(
            plugin_source_roots=self._plugin_source_roots
        )
