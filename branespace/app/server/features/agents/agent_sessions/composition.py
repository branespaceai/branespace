from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from typing import Any

from branespace.app.server.features.agents.agent_sessions.worker import (
    _LOGGER as _LOGGER,
)
from branespace.app.server.features.agents.agent_sessions.worker import (
    AGENT_SESSION_WORKER_POLL_SECONDS as AGENT_SESSION_WORKER_POLL_SECONDS,
)
from branespace.app.server.features.agents.agent_sessions.worker import (
    AgentSessionWorker as AgentSessionWorker,
)
from branespace.app.services.agents.sessions import (
    AgentSessionActivityHub,
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionCreateResult,
    AgentSessionMutationResult,
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionSummary,
    AgentSessionTurnCancellationResult,
    AgentSessionTurnSubmissionResult,
    AgentSessionTurnView,
    AgentSessionUnavailable,
    AgentSessionView,
)
from branespace.app.services.agents.sessions.construction.review import (
    ConversationConstructionReviewError,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionCreationDeleted,
    AgentSessionSkillRejected,
)
from branespace.app.services.agents.sessions.inputs.admission import _LinkedSubmission
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    AgentSessionSequentialControl,
)
from branespace.app.services.extensions.management.lifecycle.admission import (
    PluginLifecycleAdmission,
    PluginLifecycleUpdatePaused,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
    WebShellPresenterValidationError,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
    captured_run_limits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AgentSessionTurnAttachment,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)
from branespace.surfaces.http.features.agents.agent_sessions.contracts import (
    AgentSessionActivityProjection,
    AgentSessionArtifactContentProjection,
    AgentSessionAttachmentProjection,
    AgentSessionAttachmentSelection,
    AgentSessionCatalogProjection,
    AgentSessionCorpusRevisionProjection,
    AgentSessionCreateProjection,
    AgentSessionDeletionProjection,
    AgentSessionEndpointBusy,
    AgentSessionEndpointCreationDeleted,
    AgentSessionEndpointNotFound,
    AgentSessionEndpointOutcomeUnknown,
    AgentSessionEndpointRejected,
    AgentSessionEndpointSkillRejected,
    AgentSessionEndpointUnavailable,
    AgentSessionMutationProjection,
    AgentSessionOutputArtifactProjection,
    AgentSessionProjection,
    AgentSessionSelectionProjection,
    AgentSessionSequentialChallengeProjection,
    AgentSessionSummaryProjection,
    AgentSessionTurnCancellationProjection,
    AgentSessionTurnProjection,
    AgentSessionTurnSubmissionProjection,
)

_WEB_PRESENTER_SUBMISSION_UNAVAILABLE = (
    "The browser approval session is unavailable or about to expire. Restart Branespace "
    "and reopen it, then review the conversation before submitting a new turn."
)


class _CorpusRevisionWait:
    def __init__(self, wait):
        self._wait = wait

    def changed(self) -> bool:
        try:
            return self._wait.changed()
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None

    def close(self) -> None:
        self._wait.close()


class AppAgentSessionEndpoint:
    def __init__(
        self,
        *,
        service: AgentSessionService,
        lifecycle_admission: PluginLifecycleAdmission | None = None,
        worker: AgentSessionWorker | None,
        sequential_control: AgentSessionSequentialControl | None = None,
        function_tool_control=None,
        activity_hub: AgentSessionActivityHub | None = None,
        provider_failure_code_reader: (Callable[[AgentSessionTurnView], str | None] | None) = None,
    ) -> None:
        self._lifecycle_admission = lifecycle_admission or PluginLifecycleAdmission()
        self._service = service
        self._worker = worker
        self._sequential_control = sequential_control
        self._function_tool_control = function_tool_control
        self._activity_hub = activity_hub or AgentSessionActivityHub()
        self._provider_failure_code_reader = provider_failure_code_reader

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection:
        try:
            revision, non_feedback_revision = self._service.corpus_revision()
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return AgentSessionCorpusRevisionProjection(
            revision=revision,
            non_feedback_revision=non_feedback_revision,
        )

    def open_corpus_revision_wait(self):
        try:
            return _CorpusRevisionWait(self._service.open_corpus_revision_wait())
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None

    def activity_snapshot(
        self,
        *,
        session_id: str,
        after_by_turn: Mapping[str, int],
    ) -> tuple[AgentSessionActivityProjection, ...]:
        return tuple(
            AgentSessionActivityProjection(
                session_id=item.session_id,
                turn_id=item.turn_id,
                sequence=item.sequence,
                timestamp=item.timestamp,
                kind=item.kind,
                source_class=item.source_class,
                payload=item.payload,
            )
            for item in self._activity_hub.snapshot(
                session_id=session_id,
                after_by_turn=after_by_turn,
            )
        )

    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionCreateProjection:
        try:
            result = self._service.create_session(
                command_origin="local.http",
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
            )
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return _create_projection(result)

    def creation_receipt(
        self, *, authority_scope: str, idempotency_key: str
    ) -> AgentSessionSummaryProjection | None:
        try:
            summary = self._service.web_creation_receipt(
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
            )
        except AgentSessionCreationDeleted:
            raise AgentSessionEndpointCreationDeleted() from None
        except AgentSessionUnavailable:
            raise AgentSessionEndpointUnavailable(
                "Conversation creation receipt could not be confirmed."
            ) from None
        return None if summary is None else _summary_projection(summary)

    def list(
        self,
        *,
        limit: int,
        include_archived: bool,
    ) -> AgentSessionCatalogProjection:
        try:
            catalog = self._service.session_catalog(limit=limit, include_archived=include_archived)
            return AgentSessionCatalogProjection(
                tuple(_summary_projection(value) for value in catalog.sessions),
                catalog.corpus_revision,
            )
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None

    def rename(
        self,
        *,
        session_id: str,
        title: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection:
        return self._metadata_command(
            self._service.rename_session,
            session_id=session_id,
            title=title,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    def archive(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection:
        return self._metadata_command(
            self._service.archive_session,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    def restore(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionMutationProjection:
        return self._metadata_command(
            self._service.restore_session,
            session_id=session_id,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
        )

    def delete_permanently(
        self,
        *,
        session_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionDeletionProjection:
        try:
            result = self._service.delete_archived_session(
                session_id=session_id,
                command_origin="local.http",
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
            )
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionBusy as exc:
            raise AgentSessionEndpointBusy(str(exc)) from None
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return AgentSessionDeletionProjection(
            session_id=result.session_id,
            duplicate=result.duplicate,
            content_cleanup_pending=result.content_cleanup_pending,
        )

    def _metadata_command(self, command, **kwargs) -> AgentSessionMutationProjection:
        try:
            result = command(command_origin="local.http", **kwargs)
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return _mutation_projection(result)

    def get(
        self,
        *,
        session_id: str,
        limit: int,
        after_sequence: int | None,
    ) -> AgentSessionProjection:
        try:
            result = self._service.get_session(
                session_id=session_id,
                limit=limit,
                after_sequence=after_sequence,
            )
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return _session_projection(
            result,
            provider_failure_code_reader=self._read_provider_failure_code,
        )

    def submission_turn_id(
        self,
        *,
        session_id: str,
        authority_scope: str,
        agent_provider_id: str,
        idempotency_key: str,
    ) -> str | None:
        try:
            return self._service.submission_turn_id(
                session_id=session_id,
                authority_scope=authority_scope,
                agent_provider_id=agent_provider_id,
                idempotency_key=idempotency_key,
            )
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None

    def get_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
    ) -> AgentSessionTurnProjection:
        try:
            result = self._service.get_turn(session_id=session_id, turn_id=turn_id)
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return _turn_projection(
            result,
            provider_failure_code=self._read_provider_failure_code(result),
        )

    def get_sequential_challenge(
        self,
        *,
        session_id: str,
        turn_id: str,
    ) -> AgentSessionSequentialChallengeProjection:
        self.get_turn(session_id=session_id, turn_id=turn_id)
        control = self._sequential_control
        challenge_id = None if control is None else control.challenge_id_for_turn(turn_id=turn_id)
        if challenge_id is None and self._function_tool_control is not None:
            challenge_id = self._function_tool_control.challenge_id_for_turn(turn_id=turn_id)
        return AgentSessionSequentialChallengeProjection(
            state="active" if challenge_id is not None else "none",
            challenge_id=challenge_id,
        )

    def read_artifact_content(
        self,
        *,
        session_id: str,
        turn_id: str,
        artifact_version_id: str,
    ) -> AgentSessionArtifactContentProjection:
        try:
            result = self._service.read_artifact_content(
                session_id=session_id,
                turn_id=turn_id,
                artifact_version_id=artifact_version_id,
            )
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return AgentSessionArtifactContentProjection(
            display_name=result.display_name,
            media_type=result.media_type,
            content=result.content,
        )

    def response_construction_review(self, **kwargs) -> Mapping[str, Any]:
        return self._construction_control("response_construction_review", kwargs)

    def decide_response_construction(self, **kwargs) -> Mapping[str, Any]:
        return self._construction_control("decide_response_construction", kwargs)

    def _construction_control(self, operation, kwargs):
        self.get_turn(session_id=kwargs["session_id"], turn_id=kwargs["turn_id"])
        control = self._sequential_control
        if control is None:
            raise AgentSessionEndpointUnavailable("Response-filter review is unavailable.")
        try:
            return getattr(control, operation)(**kwargs)
        except (
            ConversationConstructionReviewError,
            WebShellPresenterProofRejectedError,
            WebShellPresenterValidationError,
            AgentSessionConflict,
        ):
            raise AgentSessionEndpointRejected(
                "Response-filter review is no longer available. Submit a new turn."
            ) from None
        except Exception:
            raise AgentSessionEndpointUnavailable(
                "Response-filter review is unavailable."
            ) from None

    def submit_turn(
        self,
        *,
        session_id: str,
        preset_id: str,
        preset_revision: str,
        sequential_preset_id: str | None = None,
        sequential_preset_revision: str | None = None,
        run_defaults: Mapping[str, Any] | None = None,
        model_id: str | None,
        text_blocks: tuple[str, ...],
        attachments: tuple[AgentSessionAttachmentSelection, ...] = (),
        attachment_egress_confirmed: bool = False,
        web_presenter_session_id: str | None = None,
        shell_origin: str | None = None,
        authority_scope: str,
        idempotency_key: str,
        _routing_attempt_id=None,
        _routing_parent_key=None,
        _pending_input_admission=None,
    ) -> AgentSessionTurnSubmissionProjection:
        try:
            run_limits = None if run_defaults is None else captured_run_limits(run_defaults)
            if run_limits is not None and sequential_preset_id is None:
                raise AgentSessionTurnValidationError("Captured Run limits require an Agent turn.")
        except AgentSessionTurnValidationError as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        sealed_web_presenter_session_id: str | None = None
        web_presenter_preacceptance: Callable[[SequentialConversationRunLimits], None] | None = None
        if sequential_preset_id is not None:
            if web_presenter_session_id is None or shell_origin is None:
                raise AgentSessionEndpointRejected(
                    "A sequential Web turn requires one exact trusted presenter selection."
                )
            # The durable fact keeps the request-selected root. The verified
            # current id proves liveness only; workers may later follow this
            # root's authenticated rotation chain without changing command
            # idempotency material.
            sealed_web_presenter_session_id = web_presenter_session_id
            selected_web_presenter_session_id = web_presenter_session_id
            selected_shell_origin = shell_origin

            def require_web_presenter_preacceptance(
                captured_limits: SequentialConversationRunLimits,
            ) -> None:
                control = self._sequential_control
                if control is None:
                    raise AgentSessionUnavailable(_WEB_PRESENTER_SUBMISSION_UNAVAILABLE)
                try:
                    verified_web_presenter_session_id = (
                        control.resolve_presenter_session_for_turn_submission(
                            web_presenter_session_id=selected_web_presenter_session_id,
                            shell_origin=selected_shell_origin,
                            authority_scope=authority_scope,
                            delegation_lifetime_seconds=captured_limits.delegation_lifetime_seconds,
                        )
                    )
                except Exception:
                    raise AgentSessionUnavailable(_WEB_PRESENTER_SUBMISSION_UNAVAILABLE) from None
                if verified_web_presenter_session_id is None:
                    raise AgentSessionUnavailable(_WEB_PRESENTER_SUBMISSION_UNAVAILABLE)

            web_presenter_preacceptance = require_web_presenter_preacceptance
        elif web_presenter_session_id is not None or shell_origin is not None:
            raise AgentSessionEndpointRejected(
                "A trusted Web presenter selection is valid only for a sequential turn."
            )
        submit = self._service.submit_turn
        parent = {}
        if (
            _routing_parent_key is not None
            and type(self._service) is AgentSessionService
            and getattr(submit, "__func__", None) is _SERVICE_SUBMIT
            and submit.__self__ is self._service
        ):
            parent["_routing_parent_key"] = _routing_parent_key
        try:
            result = self._lifecycle_admission.run_agent(
                submit,
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential_preset_id,
                sequential_preset_revision=sequential_preset_revision,
                run_defaults=None if run_limits is None else run_limits.request_defaults(),
                web_presenter_session_id=sealed_web_presenter_session_id,
                web_presenter_preacceptance=web_presenter_preacceptance,
                model_id=model_id,
                text_blocks=text_blocks,
                attachments=tuple(
                    AgentSessionTurnAttachment(
                        position=item.position,
                        artifact_id=item.artifact_id,
                        artifact_version_id=item.artifact_version_id,
                        content_object_id=item.content_object_id,
                        display_name=item.display_name,
                        media_type=item.media_type,
                        size_bytes=item.size_bytes,
                    )
                    for item in attachments
                ),
                attachment_egress_confirmed=attachment_egress_confirmed,
                command_origin="local.http",
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                _routing_attempt_id=_routing_attempt_id,
                **parent,
                _pending_input_admission=_pending_input_admission,
            )
        except PluginLifecycleUpdatePaused:
            raise AgentSessionEndpointBusy(
                "Branespace is preparing an update. This message was not submitted. "
                "Try again after it reconnects."
            ) from None
        except AgentSessionBusy as exc:
            raise AgentSessionEndpointBusy(str(exc)) from None
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionSkillRejected:
            raise AgentSessionEndpointSkillRejected() from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        if self._worker is not None:
            notify = getattr(self._worker, "notify_queued", None)
            if result.turn.state == "queued" and notify is not None:
                if getattr(notify, "__func__", None) is AgentSessionWorker.notify_queued:
                    notify(result.turn.turn_id)
                else:
                    notify()
            else:
                self._worker.wake()
        return _submission_projection(
            result,
            provider_failure_code=self._read_provider_failure_code(result.turn),
        )

    def cancel_turn(
        self,
        *,
        session_id: str,
        turn_id: str,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionTurnCancellationProjection:
        try:
            result = self._service.cancel_turn(
                session_id=session_id,
                turn_id=turn_id,
                command_origin="local.http",
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
            )
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        if self._worker is not None:
            notify = getattr(self._worker, "notify_cancellation", None)
            if notify is None:
                self._worker.wake()
            else:
                notify(session_id=session_id, turn_id=turn_id)
        control = self._function_tool_control
        if result.turn.execution_profile in {
            AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        }:
            control = (
                self._sequential_control
                if not result.duplicate and result.turn.state == "cancellation_requested"
                else None
            )
        if control is not None:
            # The turn request is already durable. Only the original Run owner
            # can prove whether its work stopped and commit the terminal result.
            with suppress(Exception):
                control.notify_durable_cancellation_request(session_id=session_id, turn_id=turn_id)
        return _cancellation_projection(
            result,
            provider_failure_code=self._read_provider_failure_code(result.turn),
        )

    def _read_provider_failure_code(self, turn: AgentSessionTurnView) -> str | None:
        reader = self._provider_failure_code_reader
        if reader is None:
            return None
        try:
            return provider_failure_code_or_none(reader(turn))
        except Exception:
            # This optional diagnostic must never make the durable session
            # projection unavailable or invent a provider classification.
            return None


def _selection_projection(value) -> AgentSessionSelectionProjection:
    return AgentSessionSelectionProjection(
        preset_id=value.preset_id,
        preset_revision=value.preset_revision,
        preset_display_name=value.preset_display_name,
        agent_provider_id=value.agent_provider_id,
        agent_provider_plugin_id=value.agent_provider_plugin_id,
        model_provider_id=value.model_provider_id,
        model_provider_plugin_id=value.model_provider_plugin_id,
        model_id=value.model_id,
    )


def _summary_projection(value: AgentSessionSummary) -> AgentSessionSummaryProjection:
    return AgentSessionSummaryProjection(
        session_id=value.session_id,
        title=value.title,
        created_at=value.created_at,
        updated_at=value.updated_at,
        turn_count=value.turn_count,
        latest_turn_id=value.latest_turn_id,
        latest_turn_state=value.latest_turn_state,
        active_turn_id=value.active_turn_id,
        active_turn_state=value.active_turn_state,
        archived=value.archived,
        revision=value.revision,
    )


def _turn_projection(
    value: AgentSessionTurnView,
    *,
    provider_failure_code: str | None = None,
) -> AgentSessionTurnProjection:
    return AgentSessionTurnProjection(
        turn_id=value.turn_id,
        session_id=value.session_id,
        state=value.state,
        revision=value.revision,
        selection=_selection_projection(value.selection),
        submitted_message_id=value.submitted_message_id,
        submitted_text_blocks=value.submitted_text_blocks,
        submitted_content_error=value.submitted_content_error,
        attachments=tuple(
            AgentSessionAttachmentProjection(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
                is_first_appearance=item.is_first_appearance,
            )
            for item in value.attachments
        ),
        attachment_egress_confirmed=value.attachment_egress_confirmed,
        output_message_id=value.output_message_id,
        output_text_blocks=value.output_text_blocks,
        output_content_error=value.output_content_error,
        output_artifacts=tuple(
            AgentSessionOutputArtifactProjection(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
            )
            for item in value.output_artifacts
        ),
        output_artifacts_error=value.output_artifacts_error,
        acquired_artifacts=tuple(
            AgentSessionAttachmentProjection(
                position=item.position,
                artifact_id=item.artifact_id,
                artifact_version_id=item.artifact_version_id,
                content_object_id=item.content_object_id,
                display_name=item.display_name,
                media_type=item.media_type,
                size_bytes=item.size_bytes,
            )
            for item in value.acquired_artifacts
        ),
        acquired_artifacts_error=value.acquired_artifacts_error,
        token_usage=value.token_usage,
        context_compaction=value.context_compaction,
        agent_run_invocation_id=value.agent_run_invocation_id,
        job_id=value.job_id,
        run_id=value.run_id,
        move_id=value.move_id,
        reason_code=value.reason_code,
        reason=value.reason,
        provider_failure_code=provider_failure_code,
        accepted_event_sequence=value.accepted_event_sequence,
        latest_event_sequence=value.latest_event_sequence,
        created_at=value.created_at,
        updated_at=value.updated_at,
        started_at=value.started_at,
        terminal_at=value.terminal_at,
        execution_profile=value.execution_profile,
    )


def _session_projection(
    value: AgentSessionView,
    *,
    provider_failure_code_reader: Callable[[AgentSessionTurnView], str | None],
) -> AgentSessionProjection:
    return AgentSessionProjection(
        summary=_summary_projection(value.summary),
        turns=tuple(
            _turn_projection(
                turn,
                provider_failure_code=provider_failure_code_reader(turn),
            )
            for turn in value.turns
        ),
        has_more=value.has_more,
        next_cursor=value.next_cursor,
    )


def _create_projection(value: AgentSessionCreateResult) -> AgentSessionCreateProjection:
    return AgentSessionCreateProjection(
        session=_summary_projection(value.session),
        duplicate=value.duplicate,
    )


class _LinkedSubmissionProjection(AgentSessionTurnSubmissionProjection):
    """Carry the accepted claim through host presentation, outside the HTTP fields."""

    __slots__ = ("_claim", "_route")

    def __init__(self, *, turn, source):
        super().__init__(turn=turn, duplicate=source.duplicate)
        object.__setattr__(self, "_claim", source._claim)
        object.__setattr__(self, "_route", source._route)


def acknowledged_route(result, expected):
    if type(result) is not _LinkedSubmissionProjection or result._route is None:
        return False
    return result._route == expected.advance(state="submitted", turn_id=result.turn.turn_id)


def acknowledge_submission(service, item, result):
    if type(result) is _LinkedSubmissionProjection and result._claim == (
        item.session_id,
        item.input_id,
        item.revision,
        result.turn.turn_id,
    ):
        return True
    return service.acknowledge(item, result.turn.turn_id)


def _submission_projection(
    value: AgentSessionTurnSubmissionResult,
    *,
    provider_failure_code: str | None = None,
) -> AgentSessionTurnSubmissionProjection:
    turn = _turn_projection(value.turn, provider_failure_code=provider_failure_code)
    if type(value) is _LinkedSubmission:
        return _LinkedSubmissionProjection(turn=turn, source=value)
    return AgentSessionTurnSubmissionProjection(turn=turn, duplicate=value.duplicate)


def _mutation_projection(value: AgentSessionMutationResult) -> AgentSessionMutationProjection:
    return AgentSessionMutationProjection(
        session=_summary_projection(value.session),
        duplicate=value.duplicate,
    )


def _cancellation_projection(
    value: AgentSessionTurnCancellationResult,
    *,
    provider_failure_code: str | None = None,
) -> AgentSessionTurnCancellationProjection:
    return AgentSessionTurnCancellationProjection(
        turn=_turn_projection(
            value.turn,
            provider_failure_code=provider_failure_code,
        ),
        duplicate=value.duplicate,
    )


_SERVICE_SUBMIT = AgentSessionService.submit_turn
