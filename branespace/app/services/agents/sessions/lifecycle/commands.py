"""Stable Agent Session composition API and per-generation readiness boundary."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistoryAuthorityRevalidator,
    AgentRunConversationHistorySource,
)
from branespace.app.services.agents.sessions.context import preset_selection
from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionArtifactContent,
    AgentSessionCatalog,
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
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle import (
    command_support,
    completion,
    session_mutations,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
    DEFAULT_AGENT_SESSION_LIMIT,
    DEFAULT_AGENT_SESSION_TURN_LIMIT,
    MAX_AGENT_SESSION_LIMIT,
    _command_origin,
    _utc_now,
)
from branespace.app.services.agents.sessions.projections import queries
from branespace.app.services.agents.sessions.projections.corpus_revision import (
    AgentSessionCorpusRevisionWait,
    read_agent_session_corpus_revision_details,
)
from branespace.app.services.agents.sessions.projections.queries import _limit
from branespace.app.services.governance.notifications.completions import (
    publish_agent_turn_completion,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactPublication,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnSelection,
    validate_session_title,
    validate_uuid,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN


class AgentSessionService:
    """Own durable session graph facts, turn lifecycle, and recovery projection."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        clock: Callable[[], datetime] | None = None,
        storage_provider=None,
        native_stats_repository=None,
        execution_storage=None,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._clock = clock or _utc_now
        self._storage_provider = storage_provider
        if execution_storage is not None and execution_storage.provider is not storage_provider:
            raise ValueError("Session execution must use its composed storage provider.")
        self._execution_storage = execution_storage
        self._owns_execution_storage = execution_storage is None
        self._closed = False
        self._native_stats_repository = native_stats_repository
        # The service is composed only after Core has initialized this home.
        # Revalidating the complete migration corpus for every lifecycle-stream
        # snapshot turns a read projection into continuous filesystem and schema
        # inspection.  Keep the first successful check for this service
        # generation; ordinary database/object-store failures remain visible in
        # the exact operation that encounters them.
        self._ready_verified = False
        self.terminal_turn_listener = None
        self.queued_answer_owner = None
        self._accepted_submission = None

    @property
    def _execution(self):
        from dataclasses import replace

        from branespace.app.services.agents.sessions.personal.storage import (
            select_personal_execution_storage,
        )

        if self._closed:
            raise AgentSessionUnavailable("Agent session service is closed.")
        if self._execution_storage is None:
            selected = select_personal_execution_storage(self._app_home, self._storage_provider)
            if self._native_stats_repository is not None:
                selected = replace(selected, statistics=self._native_stats_repository)
            self._execution_storage = selected
        return self._execution_storage

    def close(self):
        self._closed = True
        if self._owns_execution_storage and self._execution_storage is not None:
            self._execution_storage.close()

    @property
    def app_home(self) -> Path:
        return self._app_home

    def corpus_revision(self) -> tuple[int, int]:
        return read_agent_session_corpus_revision_details(
            app_home=self._app_home,
            storage_provider=self._execution.provider,
            expected_history=self._execution.expected_history,
        )

    def open_corpus_revision_wait(self) -> AgentSessionCorpusRevisionWait:
        return AgentSessionCorpusRevisionWait(self._execution.provider)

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
            storage_provider=self._execution.provider,
            app_home=self._app_home,
            clock=self._clock,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )

    def web_creation_receipt(
        self, *, authority_scope: str, idempotency_key: str
    ) -> AgentSessionSummary | None:
        from .personal_storage import read_personal_web_creation_receipt

        return read_personal_web_creation_receipt(
            self._execution.provider, self._clock, authority_scope, idempotency_key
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
            storage_provider=self._execution.provider,
            app_home=self._app_home,
            clock=self._clock,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )
        try:
            pending = self.reconcile_pending_content_deletions(session_id=session_id)
        except AgentSessionError:
            # The logical deletion committed. A separate cleanup failure or
            # unknown acknowledgement leaves pending cleanup, not an unknown delete.
            pending = 1
        return AgentSessionDeletionResult(
            session_id=session_id,
            duplicate=duplicate,
            content_cleanup_pending=pending > 0,
        )

    def reconcile_pending_content_deletions(self, *, session_id: str | None = None) -> int:
        """Retry crash-safe removal of unreferenced local message objects."""

        self._require_ready()
        return session_mutations.reconcile_pending_content_deletions(
            app_home=self._app_home,
            session_id=session_id,
            storage_provider=self._execution.provider,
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
            storage_provider=self._execution.provider,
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
        _routing_parent_key=None,
        _pending_input_admission=None,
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
            _routing_parent_key=_routing_parent_key,
            _pending_input_admission=_pending_input_admission,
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
        from branespace.app.services.agents.sessions.personal.operations import cancel_turn

        result = cancel_turn(
            self,
            session_id=session_id,
            turn_id=turn_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )
        publish_agent_turn_completion(
            turn_id,
            storage_provider=self._execution.provider,
            conversation_id=session_id,
            observed_state=result.turn.state,
        )
        return result

    def list_sessions(
        self,
        *,
        limit: int = DEFAULT_AGENT_SESSION_LIMIT,
        include_archived: bool = False,
    ) -> tuple[AgentSessionSummary, ...]:
        return self.session_catalog(limit=limit, include_archived=include_archived).sessions

    def session_catalog(
        self,
        *,
        limit: int = DEFAULT_AGENT_SESSION_LIMIT,
        include_archived: bool = False,
    ) -> AgentSessionCatalog:
        """Read session summaries and their invalidation watermark in one snapshot."""
        normalized_limit = _limit(limit, maximum=MAX_AGENT_SESSION_LIMIT)
        if type(include_archived) is not bool:
            raise AgentSessionConflict("include_archived is invalid.")
        self._require_ready()
        return queries.read_session_catalog(
            storage_provider=self._execution.provider,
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
        from branespace.app.services.agents.sessions.personal import projections
        from branespace.app.services.agents.sessions.personal.storage import personal_operation

        if after_sequence is not None and (type(after_sequence) is not int or after_sequence < 0):
            raise AgentSessionConflict("after_sequence must be a non-negative integer.")
        with personal_operation("durable session could not be read."):
            return projections.get_session(
                self,
                session_id=validate_uuid("session_id", session_id),
                after_sequence=after_sequence,
                normalized_limit=_limit(limit, maximum=MAX_AGENT_SESSION_LIMIT),
            )

    def get_turn(self, *, session_id: str, turn_id: str) -> AgentSessionTurnView:
        from branespace.app.services.agents.sessions.personal import projections
        from branespace.app.services.agents.sessions.personal.storage import personal_operation

        with personal_operation("durable turn could not be read."):
            return projections.get_turn(
                self,
                session_id=validate_uuid("session_id", session_id),
                turn_id=validate_uuid("turn_id", turn_id),
            )

    def read_artifact_content(
        self,
        *,
        session_id: str,
        turn_id: str,
        artifact_version_id: str,
    ) -> AgentSessionArtifactContent:
        from branespace.app.services.agents.sessions.personal.artifacts import read_artifact_content

        session_id = validate_uuid("session_id", session_id)
        turn_id = validate_uuid("turn_id", turn_id)
        artifact_version_id = validate_uuid("artifact_version_id", artifact_version_id)
        self._require_ready()
        return read_artifact_content(
            self,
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
        from branespace.app.services.agents.sessions.personal.history import (
            read_submitted_text_blocks,
        )
        from branespace.app.services.agents.sessions.personal.storage import (
            SELECTED_SINGLE_MOVE_PROFILES,
        )

        if claimed.execution_profile not in SELECTED_SINGLE_MOVE_PROFILES:
            self._execution.require_legacy()
        return read_submitted_text_blocks(self, claimed=claimed, generation_id=generation_id)

    def read_submitted_request_blocks(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        authority_revalidator=None,
        _include_cancellation=False,
    ) -> tuple[Mapping[str, Any], ...] | tuple[tuple[Mapping[str, Any], ...], bool]:
        """Revalidate and transiently materialize one exact accepted turn."""

        from branespace.app.services.agents.sessions.personal.artifacts import (
            read_submitted_request_blocks,
        )
        from branespace.app.services.agents.sessions.personal.storage import (
            SELECTED_SINGLE_MOVE_PROFILES,
        )

        if claimed.execution_profile not in SELECTED_SINGLE_MOVE_PROFILES:
            self._execution.require_legacy()
        return read_submitted_request_blocks(
            self,
            claimed=claimed,
            generation_id=generation_id,
            authority_revalidator=authority_revalidator,
            include_cancellation=_include_cancellation,
        )

    def read_bounded_conversation_history(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        generation_id: str,
        authority_revalidator: AgentRunConversationHistoryAuthorityRevalidator,
        actor_id: str | None = AGENT_SESSION_ACTOR_ID,
        context_activity_sink=None,
        _prompt_lifetime=None,
    ) -> AgentRunConversationHistorySource:
        from branespace.app.services.agents.sessions.personal.history import (
            read_bounded_conversation_history,
        )

        return read_bounded_conversation_history(
            self,
            claimed=claimed,
            generation_id=generation_id,
            authority_revalidator=authority_revalidator,
            actor_id=actor_id,
            context_activity_sink=context_activity_sink,
            _prompt_lifetime=_prompt_lifetime,
        )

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
        from branespace.app.services.agents.sessions.personal.operations import run_turn_phase
        from branespace.app.services.agents.sessions.personal.storage import (
            PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES,
            SELECTED_FUNCTION_TOOL_PROFILES,
            SELECTED_SINGLE_MOVE_PROFILES,
        )
        from branespace.app.services.agents.sessions.personal.turn_state import (
            settle_requested_cancellation_in_current_transaction,
        )

        sequential = claimed.execution_profile in PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES
        if sequential and claimed.execution_profile not in SELECTED_FUNCTION_TOOL_PROFILES:
            self._execution.require_legacy()
        if not (sequential or claimed.execution_profile in SELECTED_SINGLE_MOVE_PROFILES):
            self._execution.require_legacy()
        result = run_turn_phase(
            self,
            settle_requested_cancellation_in_current_transaction,
            lineage=False,
            sequential=sequential,
            claimed=claimed,
            generation_id=generation_id,
            agent_run_invocation_id=agent_run_invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
        if result is not None:
            self._publish_terminal(result)
        return result

    def _queued_answer(self, turn):
        from branespace.app.services.agents.sessions.personal.storage import QueuedAnswerInput

        if turn.command_origin == LOCAL_HTTP_COMMAND_ORIGIN:
            # The Web tool worker owns a separate service from the queue scheduler.
            # An acknowledged link only locates the input. The answer writer
            # checks its current private graph, state and exact revision.
            from branespace.app.services.agents.sessions.inputs.admission import _LinkedSubmission

            if type(self._accepted_submission) is _LinkedSubmission:
                locator = self._accepted_submission.running_input_for(turn)
                if locator is not None:
                    return QueuedAnswerInput(locator)
            owner = self.queued_answer_owner
            if owner is not None:
                return QueuedAnswerInput(
                    owner.linked_input_for_answer(turn.conversation_id, turn.turn_id)
                )
        return None

    def _publish_terminal(self, record, *, expected_history=None, queued_answer=None):
        from branespace.kernel.domain.agents.sessions.session_turns import (
            TERMINAL_AGENT_SESSION_TURN_STATES,
        )

        if (
            record.state in TERMINAL_AGENT_SESSION_TURN_STATES
            and self.terminal_turn_listener is not None
        ):
            # A scheduling failure cannot change the committed turn. The ordinary
            # queue-revision subscription and restart recovery still reconcile it.
            with suppress(Exception):
                owner = self.queued_answer_owner
                if (
                    queued_answer is not None
                    and queued_answer.settled is not None
                    and owner is not None
                    and self.terminal_turn_listener == owner.offer_terminal_turn
                ):
                    owner.offer_terminal_turn(
                        record.conversation_id, record.turn_id, settled=queued_answer.settled
                    )
                else:
                    self.terminal_turn_listener(record.conversation_id, record.turn_id)
        publish_agent_turn_completion(
            record.turn_id,
            storage_provider=self._execution.provider,
            expected_history=expected_history,
            conversation_id=record.conversation_id,
            observed_state=record.state,
        )

    def claim_next_turn(self, *, generation_id: str, _work_observed=False, _return_backlog=False):
        from branespace.app.services.agents.sessions.personal.operations import claim_next_turn

        return claim_next_turn(
            self,
            generation_id=validate_uuid("generation_id", generation_id),
            work_observed=_work_observed,
            return_backlog=_return_backlog,
        )

    def prepare_worker_inventory(self) -> None:
        """Audit the initial closure prefix before the worker accepts prompts."""
        from branespace.app.services.agents.sessions.personal.operations import (
            prepare_worker_inventory,
        )

        prepare_worker_inventory(self)

    def poll_next_turn(self, *, generation_id: str) -> AgentSessionTurnRecord | None:
        from branespace.app.services.agents.sessions.personal.operations import poll_next_turn

        return poll_next_turn(self, generation_id=validate_uuid("generation_id", generation_id))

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
        _selected_history=(),
    ) -> AgentSessionTurnRecord:
        from branespace.app.services.agents.sessions.personal.completion import (
            complete_turn_in_current_transaction,
        )
        from branespace.app.services.agents.sessions.personal.operations import run_turn_phase
        from branespace.app.services.agents.sessions.personal.storage import (
            SELECTED_SINGLE_MOVE_PROFILES,
        )

        if claimed.execution_profile not in SELECTED_SINGLE_MOVE_PROFILES:
            self._execution.require_legacy()
        queued_answer = self._queued_answer(claimed)
        result = run_turn_phase(
            self,
            complete_turn_in_current_transaction,
            lineage=True,
            publishes_message=True,
            queued_answer=queued_answer,
            selected_history=_selected_history,
            claimed=claimed,
            generation_id=generation_id,
            response_payload=response_payload,
            agent_run_invocation_id=agent_run_invocation_id,
            model_invocation_terminal_event_id=model_invocation_terminal_event_id,
            model_input_message_ids=model_input_message_ids,
            agent_run_authority_scope=agent_run_authority_scope,
            actor_id=actor_id,
        )
        if result is not None:
            self._publish_terminal(result, queued_answer=queued_answer)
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
        expected_history=None,
    ) -> AgentSessionTurnRecord:
        """Publish one freshly proven ADR-123 terminal result into its conversation."""
        from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
            AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
        )

        if claimed.execution_profile not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES:
            self._execution.require_legacy()
        queued_answer = self._queued_answer(claimed)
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
            storage_provider=self._execution.provider,
            expected_history=expected_history,
            queued_answer=queued_answer,
        )
        self._publish_terminal(
            result, expected_history=expected_history, queued_answer=queued_answer
        )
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
        expected_history=None,
    ) -> AgentSessionTurnRecord:
        from branespace.app.services.agents.sessions.personal.operations import run_turn_phase
        from branespace.app.services.agents.sessions.personal.storage import (
            PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES,
            SELECTED_SINGLE_MOVE_PROFILES,
        )
        from branespace.app.services.agents.sessions.personal.turn_state import (
            fail_turn_in_current_transaction,
        )
        from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
            AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
        )

        sequential = claimed.execution_profile in PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES
        if (
            sequential
            and claimed.execution_profile not in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
        ):
            self._execution.require_legacy()
        if not (sequential or claimed.execution_profile in SELECTED_SINGLE_MOVE_PROFILES):
            self._execution.require_legacy()
        result = run_turn_phase(
            self,
            fail_turn_in_current_transaction,
            lineage=True,
            sequential=sequential,
            expected_history=expected_history,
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
        if result is not None:
            self._publish_terminal(result, expected_history=expected_history)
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
        from branespace.app.services.agents.sessions.personal.projections import submission_turn_id
        from branespace.app.services.agents.sessions.personal.storage import personal_operation

        with personal_operation("durable submission receipt could not be read."):
            return submission_turn_id(
                self,
                session_id=session_id,
                authority_scope=authority_scope,
                agent_provider_id=agent_provider_id,
                idempotency_key=idempotency_key,
            )

    def reconcile_interrupted_turns(self) -> AgentSessionRecoveryResult:
        from branespace.app.services.agents.sessions.personal.operations import (
            reconcile_interrupted_turns,
        )

        result = reconcile_interrupted_turns(self)
        for turn_id in result.outcome_unknown_turn_ids:
            publish_agent_turn_completion(turn_id, storage_provider=self._execution.provider)
        return result

    def _selection_from_current_preset(
        self,
        *,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
    ) -> AgentSessionTurnSelection:
        from branespace.app.services.agents.sessions.personal.storage import (
            personal_operation,
            personal_turn_session,
        )
        from branespace.app.services.agents.sessions.personal.submission import current_selection

        with (
            personal_operation("selected run profile could not be read."),
            personal_turn_session(self._execution, readonly=True) as context,
        ):
            return current_selection(
                context.session,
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
        self._execution.require_legacy()
        return preset_selection._selection_from_current_sequential_preset(
            storage_provider=self._execution.provider,
            preset_id=preset_id,
            preset_revision=preset_revision,
            model_id=model_id,
        )

    def _turn_view(self, record: AgentSessionTurnRecord) -> AgentSessionTurnView:
        from branespace.app.services.agents.sessions.personal.projections import turn_view
        from branespace.app.services.agents.sessions.personal.storage import personal_turn_session

        self._execution.require_legacy()
        with personal_turn_session(
            self._execution, readonly=True, profiles=(record.execution_profile,)
        ) as context:
            return turn_view(self, context, record)

    def _require_ready(self) -> None:
        from branespace.app.services.agents.sessions.personal.storage import (
            personal_operation,
            personal_turn_session,
        )

        if self._ready_verified:
            return
        with (
            personal_operation("Selected personal Core storage is unavailable."),
            personal_turn_session(self._execution, readonly=True),
        ):
            pass
        self._ready_verified = True

    def _require_source_contract(self) -> None:
        return command_support._require_source_contract(
            plugin_source_roots=self._plugin_source_roots
        )
