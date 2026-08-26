from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any
from uuid import UUID

from branespace.app.services.agent_sessions import (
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
    read_agent_session_corpus_revision,
)
from branespace.kernel.domain.agents.agent_run_primitives import (
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.session_turns import (
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_none,
)
from branespace.surfaces.http.features.agent_runs.contracts import (
    AgentRunCommand,
    AgentRunCommandProjection,
)
from branespace.surfaces.http.features.agent_sessions.contracts import (
    AgentSessionActivityProjection,
    AgentSessionAttachmentProjection,
    AgentSessionAttachmentSelection,
    AgentSessionCorpusRevisionProjection,
    AgentSessionCreateProjection,
    AgentSessionEndpointBusy,
    AgentSessionEndpointNotFound,
    AgentSessionEndpointOutcomeUnknown,
    AgentSessionEndpointRejected,
    AgentSessionEndpointUnavailable,
    AgentSessionMutationProjection,
    AgentSessionProjection,
    AgentSessionSelectionProjection,
    AgentSessionSummaryProjection,
    AgentSessionTurnCancellationProjection,
    AgentSessionTurnProjection,
    AgentSessionTurnSubmissionProjection,
)

AGENT_SESSION_WORKER_POLL_SECONDS = 1.0

_SAFE_AGENT_RUN_FAILURE_REASONS: Mapping[str, str] = {
    "bound_model_cardinality_violated": (
        "The Agent attempted an unsupported number of model requests for this profile."
    ),
    "bound_model_not_attempted": ("The Agent could not start the selected model request."),
    "bound_model_authority_denied": ("Authorization for the selected model is not active."),
    "bound_model_request_invalid": (
        "The selected model request did not satisfy the provider contract."
    ),
    "bound_model_unavailable": (
        "The selected model provider was unavailable before the request could complete."
    ),
    "bound_model_provenance_invalid": (
        "Core could not validate the selected model invocation provenance."
    ),
    "bound_model_response_invalid": (
        "The selected model returned a response that Core could not validate."
    ),
    "bound_model_failed": ("The selected model provider failed while processing this request."),
    "agent_authority_denied": ("Authorization for the selected Agent provider is not active."),
    "agent_provider_failed": ("The selected Agent provider failed before completing this turn."),
    "agent_provider_result_invalid": (
        "The selected Agent provider returned a result that Core could not validate."
    ),
    "agent_terminal_provenance_failed": (
        "Core could not validate the Agent run's terminal provenance."
    ),
    "agent_terminalization_failed": (
        "Core could not close the Agent run with a validated terminal result."
    ),
}


class AgentSessionWorker:
    """One Core-owned consumer for durable model-only conversation turns."""

    def __init__(
        self,
        *,
        service: AgentSessionService,
        command: AgentRunCommand,
        authority_scope: str,
        generation_id: str,
        activity_hub: AgentSessionActivityHub | None = None,
        poll_seconds: float = AGENT_SESSION_WORKER_POLL_SECONDS,
    ) -> None:
        if type(poll_seconds) is not float or poll_seconds <= 0.0:
            raise ValueError("agent session worker poll interval is invalid.")
        self._service = service
        self._command = command
        self._authority_scope = authority_scope
        self._generation_id = generation_id
        self._activity_hub = activity_hub or AgentSessionActivityHub()
        self._poll_seconds = poll_seconds
        self._wake = asyncio.Event()
        self._event_loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False

    async def start(self) -> None:
        if self._task is not None:
            raise RuntimeError("agent session worker is already started.")
        if self._stopping:
            raise RuntimeError("agent session worker is already stopped.")
        self._event_loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._service.reconcile_interrupted_turns)
        self._task = asyncio.create_task(
            self._run(),
            name="branespace-agent-session-worker",
        )
        self._wake.set()

    async def stop(self) -> None:
        task = self._task
        if task is None:
            self._stopping = True
            return
        self._stopping = True
        self._wake.set()
        await task

    def wake(self) -> None:
        loop = self._event_loop
        if not self._stopping and loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        while not self._stopping:
            claimed: AgentSessionTurnRecord | None
            try:
                claimed = await asyncio.to_thread(
                    self._service.claim_next_turn,
                    generation_id=self._generation_id,
                )
            except AgentSessionUnavailable:
                await self._wait_for_work()
                continue
            if claimed is None:
                await self._wait_for_work()
                continue
            await self._execute_claim(claimed)

    async def _wait_for_work(self) -> None:
        if self._stopping:
            return
        with suppress(TimeoutError):
            await asyncio.wait_for(self._wake.wait(), timeout=self._poll_seconds)
        self._wake.clear()

    async def _execute_claim(self, claimed: AgentSessionTurnRecord) -> None:
        core_activity_sink = self._activity_hub.sink_for(
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            default_source_class="core",
        )
        agent_activity_sink = self._activity_hub.sink_for(
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            default_source_class="agent",
        )
        core_activity_sink("status", {"message": "Core started the Agent run."})
        try:
            request_blocks = await asyncio.to_thread(
                self._service.read_submitted_request_blocks,
                claimed=claimed,
                generation_id=self._generation_id,
            )
            request_payload = _agent_run_request_payload(
                execution_profile=claimed.execution_profile,
                request_blocks=request_blocks,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            await self._terminalize_known_failure(
                claimed,
                reason_code="submitted_content_unavailable",
                reason="The submitted session content or attachment selection is unavailable.",
            )
            return

        try:
            settled = await asyncio.to_thread(
                self._service.settle_requested_cancellation,
                claimed=claimed,
                generation_id=self._generation_id,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return
        if settled is not None:
            return

        try:
            projection = await asyncio.to_thread(
                self._command.invoke,
                authority_scope=self._authority_scope,
                idempotency_key=_agent_run_idempotency_key(claimed.turn_id),
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                request_payload=request_payload,
                activity_sink=agent_activity_sink,
                execution_profile=claimed.execution_profile,
                conversation_history_source=lambda authority_revalidator: (
                    self._service.read_bounded_conversation_history(
                        claimed=claimed,
                        generation_id=self._generation_id,
                        authority_revalidator=authority_revalidator,
                    )
                ),
            )
        except Exception:
            core_activity_sink(
                "status",
                {"message": "The Agent run outcome is uncertain."},
            )
            await self._terminalize_uncertain_failure(
                claimed,
                reason_code="agent_run_dispatch_uncertain",
                reason="The Agent Run dispatch outcome cannot be proven.",
            )
            return

        if not _projection_matches_claim(projection, claimed):
            await self._terminalize_uncertain_failure(
                claimed,
                projection=projection,
                reason_code="agent_run_identity_mismatch",
                reason="The Agent Run result identity cannot be proven.",
            )
            return

        if (
            projection.result_state == "completed"
            and projection.invocation_state == "succeeded"
            and projection.response_payload is not None
            and _projection_has_complete_identity(projection)
            and _projection_response_identity_matches(projection)
        ):
            try:
                await asyncio.to_thread(
                    self._service.complete_turn,
                    claimed=claimed,
                    generation_id=self._generation_id,
                    response_payload=projection.response_payload,
                    agent_run_invocation_id=projection.agent_run_invocation_id,
                    model_invocation_terminal_event_id=(
                        projection.model_invocation_terminal_event_id
                    ),
                    model_input_message_ids=projection.model_input_message_ids,
                    agent_run_authority_scope=self._authority_scope,
                )
            except AgentSessionConflict, AgentSessionUnavailable:
                # A commit may already have happened. Startup reconciliation or
                # the durable projection remains the authority; never redispatch.
                return
            core_activity_sink(
                "status",
                {"message": "Core committed the durable Agent run result."},
            )
            return

        outcome_unknown = (
            projection.result_state == "outcome_unknown"
            or projection.invocation_state == "outcome_unknown"
            or projection.result_state == "completed"
        )
        await self._terminalize_failure_from_projection(
            claimed,
            projection=projection,
            outcome_unknown=outcome_unknown,
        )
        core_activity_sink(
            "status",
            {
                "message": (
                    "The Agent run outcome is uncertain."
                    if outcome_unknown
                    else "The Agent run failed."
                )
            },
        )

    async def _terminalize_known_failure(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        reason_code: str,
        reason: str,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code=reason_code,
                reason=reason,
                outcome_unknown=False,
                agent_run_authority_scope=self._authority_scope,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

    async def _terminalize_uncertain_failure(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        reason_code: str,
        reason: str,
        projection: AgentRunCommandProjection | None = None,
    ) -> None:
        identities = _projection_identities(projection)
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code=reason_code,
                reason=reason,
                outcome_unknown=True,
                agent_run_authority_scope=self._authority_scope,
                **identities,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

    async def _terminalize_failure_from_projection(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        projection: AgentRunCommandProjection,
        outcome_unknown: bool,
    ) -> None:
        reason_code, reason = _safe_agent_run_failure(projection)
        if outcome_unknown:
            reason_code = "agent_run_outcome_unknown"
            reason = "The Agent Run outcome cannot be proven."
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code=reason_code,
                reason=reason,
                outcome_unknown=outcome_unknown,
                agent_run_authority_scope=self._authority_scope,
                **_projection_identities(projection),
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return


class AppAgentSessionEndpoint:
    def __init__(
        self,
        *,
        service: AgentSessionService,
        worker: AgentSessionWorker | None,
        activity_hub: AgentSessionActivityHub | None = None,
        provider_failure_code_reader: (Callable[[AgentSessionTurnView], str | None] | None) = None,
    ) -> None:
        self._service = service
        self._worker = worker
        self._activity_hub = activity_hub or AgentSessionActivityHub()
        self._provider_failure_code_reader = provider_failure_code_reader

    def corpus_revision(self) -> AgentSessionCorpusRevisionProjection:
        try:
            revision = read_agent_session_corpus_revision(
                app_home=self._service.app_home,
            )
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        return AgentSessionCorpusRevisionProjection(revision=revision)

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

    def list(
        self,
        *,
        limit: int,
        include_archived: bool,
    ) -> tuple[AgentSessionSummaryProjection, ...]:
        try:
            return tuple(
                _summary_projection(value)
                for value in self._service.list_sessions(
                    limit=limit,
                    include_archived=include_archived,
                )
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

    def submit_turn(
        self,
        *,
        session_id: str,
        preset_id: str,
        preset_revision: str,
        model_id: str | None,
        text_blocks: tuple[str, ...],
        attachments: tuple[AgentSessionAttachmentSelection, ...] = (),
        attachment_egress_confirmed: bool = False,
        authority_scope: str,
        idempotency_key: str,
    ) -> AgentSessionTurnSubmissionProjection:
        try:
            result = self._service.submit_turn(
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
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
            )
        except AgentSessionBusy as exc:
            raise AgentSessionEndpointBusy(str(exc)) from None
        except AgentSessionNotFound as exc:
            raise AgentSessionEndpointNotFound(str(exc)) from None
        except AgentSessionOutcomeUnknown as exc:
            raise AgentSessionEndpointOutcomeUnknown(str(exc)) from None
        except AgentSessionConflict as exc:
            raise AgentSessionEndpointRejected(str(exc)) from None
        except AgentSessionUnavailable as exc:
            raise AgentSessionEndpointUnavailable(str(exc)) from None
        if self._worker is not None:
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


def _agent_run_request_payload(
    *,
    execution_profile: str,
    request_blocks: Sequence[Mapping[str, Any]],
) -> Mapping[str, Any]:
    goal: list[Mapping[str, Any]] = []
    attachments: list[Mapping[str, Any]] = []
    for block in request_blocks:
        block_type = block.get("type")
        if block_type == "text":
            goal.append(block)
        elif block_type == "artifact":
            attachments.append(block)
        else:
            raise AgentSessionConflict("submitted request block type is invalid.")

    contextual = agent_run_execution_profile_is_contextual(execution_profile)
    if contextual != bool(attachments):
        raise AgentSessionConflict(
            "submitted request blocks do not match the accepted execution profile."
        )
    payload: dict[str, Any] = {
        "schema_version": 1,
        "goal": goal,
        "metadata": {},
    }
    if contextual:
        payload["attachments"] = attachments
    return payload


def _projection_matches_claim(
    projection: AgentRunCommandProjection,
    claimed: AgentSessionTurnRecord,
) -> bool:
    return (
        isinstance(projection, AgentRunCommandProjection)
        and projection.requested_agent_provider_id == claimed.selection.agent_provider_id
        and projection.requested_model_provider_id == claimed.selection.model_provider_id
        and projection.selected_model_id == claimed.selection.model_id
    )


def _safe_agent_run_failure(
    projection: AgentRunCommandProjection,
) -> tuple[str, str]:
    # Projection reasons cross a plugin/provider boundary. Only Core-owned,
    # bounded reason codes are safe to persist in a user-visible conversation;
    # arbitrary provider text may contain credentials or response content.
    for candidate in (projection.invocation_reason, projection.result_reason):
        if candidate is not None and candidate in _SAFE_AGENT_RUN_FAILURE_REASONS:
            return candidate, _SAFE_AGENT_RUN_FAILURE_REASONS[candidate]
    return "agent_run_failed", "The Agent Run did not complete successfully."


def _projection_has_complete_identity(projection: AgentRunCommandProjection) -> bool:
    return all(
        _is_canonical_uuid(value)
        for value in (
            projection.agent_run_invocation_id,
            projection.job_id,
            projection.run_id,
            projection.move_id,
        )
    )


def _projection_identities(
    projection: AgentRunCommandProjection | None,
) -> dict[str, object]:
    if projection is None:
        return {
            "agent_run_invocation_id": None,
            "job_id": None,
            "run_id": None,
            "move_id": None,
            "model_invocation_terminal_event_id": None,
            "model_input_message_ids": (),
        }
    invocation_id = (
        projection.agent_run_invocation_id
        if _is_canonical_uuid(projection.agent_run_invocation_id)
        else None
    )
    run_identity = (projection.job_id, projection.run_id, projection.move_id)
    if not all(_is_canonical_uuid(value) for value in run_identity):
        run_identity = (None, None, None)
    return {
        "agent_run_invocation_id": invocation_id,
        "job_id": run_identity[0],
        "run_id": run_identity[1],
        "move_id": run_identity[2],
        "model_invocation_terminal_event_id": (
            projection.model_invocation_terminal_event_id
            if _is_canonical_uuid(projection.model_invocation_terminal_event_id)
            else None
        ),
        "model_input_message_ids": projection.model_input_message_ids,
    }


def _projection_response_identity_matches(projection: AgentRunCommandProjection) -> bool:
    payload = projection.response_payload
    return isinstance(payload, Mapping) and (
        payload.get("job_id"),
        payload.get("run_id"),
        payload.get("move_id"),
    ) == (projection.job_id, projection.run_id, projection.move_id)


def _is_canonical_uuid(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return str(UUID(value)) == value
    except AttributeError, ValueError:
        return False


def _agent_run_idempotency_key(turn_id: str) -> str:
    return f"agent-session-turn-{turn_id}"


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
            )
            for item in value.attachments
        ),
        attachment_egress_confirmed=value.attachment_egress_confirmed,
        output_message_id=value.output_message_id,
        output_text_blocks=value.output_text_blocks,
        output_content_error=value.output_content_error,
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


def _submission_projection(
    value: AgentSessionTurnSubmissionResult,
    *,
    provider_failure_code: str | None = None,
) -> AgentSessionTurnSubmissionProjection:
    return AgentSessionTurnSubmissionProjection(
        turn=_turn_projection(
            value.turn,
            provider_failure_code=provider_failure_code,
        ),
        duplicate=value.duplicate,
    )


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
