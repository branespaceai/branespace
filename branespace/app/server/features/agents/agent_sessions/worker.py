"""Core-owned execution and terminalization of durable conversation turns."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from typing import Any
from uuid import UUID

from branespace.app.services.agents.sessions import (
    AgentSessionActivityHub,
    AgentSessionConflict,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
    AgentSessionOperationWorkspaceError,
    merge_agent_session_output_drafts,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    AgentSessionSequentialContextUnavailable,
    AgentSessionSequentialRunner,
    AgentSessionSequentialRunResult,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    agent_run_execution_profile_is_contextual,
    agent_run_execution_profile_is_live_sequential,
    agent_run_execution_profile_is_sequential,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AgentSessionTurnRecord,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles.contracts import (
    AgentRunCommand,
    AgentRunCommandProjection,
)

AGENT_SESSION_WORKER_POLL_SECONDS = 1.0
AGENT_SESSION_WORKER_CONCURRENCY = 4


_LOGGER = logging.getLogger("branespace.app.server.features.agents.agent_sessions.composition")


_LIVE_CONVERSATION_SEQUENTIAL_EXECUTION_PROFILES = frozenset(
    {
        AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    }
)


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


_SAFE_SEQUENTIAL_AGENT_RUN_FAILURE_REASONS: Mapping[str, str] = {
    "conversation_response_review_unavailable": (
        "The response-filter review was denied, expired, or became unavailable. "
        "No Agent Run started. Review the selected filters and send a new turn when ready."
    ),
    "conversation_response_withheld": (
        "The Agent Run completed, but its selected response filters could not release "
        "the answer. The unfiltered answer was withheld. Inspect the Run before retrying."
    ),
    "computer_operation_approval_expired": (
        "The approval request expired before this computer operation started, so that "
        "operation did not run. Review the turn activity before deciding whether to "
        "submit a new request."
    ),
    "web_operation_presenter_unavailable": (
        "The trusted Web Shell presenter expired or became unavailable. Restart Core, "
        "open its newly printed Web Shell launch link, and submit the turn again."
    ),
    "sequential_run_preparation_unavailable": (
        "The sequential Agent Run could not be prepared before dispatch."
    ),
    "memory_active_generation_vector_space_mismatch": (
        "Memory's vector generation no longer matches its embedding provider. "
        "No model or tool ran; stored memories are unchanged. "
        "Rebuild this profile's collection in System → Settings → Profiles → "
        "Memory collections, then retry."
    ),
}


class AgentSessionWorker:
    """Bounded Core-owned consumers for independent durable conversation turns."""

    def __init__(
        self,
        *,
        service: AgentSessionService,
        command: AgentRunCommand,
        sequential_runner: AgentSessionSequentialRunner | None = None,
        authority_scope: str,
        generation_id: str,
        activity_hub: AgentSessionActivityHub | None = None,
        poll_seconds: float = AGENT_SESSION_WORKER_POLL_SECONDS,
    ) -> None:
        if type(poll_seconds) is not float or poll_seconds <= 0.0:
            raise ValueError("agent session worker poll interval is invalid.")
        self._service = service
        self._command = command
        self._sequential_runner = sequential_runner
        self._authority_scope = authority_scope
        self._generation_id = generation_id
        self._activity_hub = activity_hub or AgentSessionActivityHub()
        self._poll_seconds = poll_seconds
        self._wake = asyncio.Event()
        self._event_loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self.pending_input_owner = None

    async def start(
        self,
        *,
        post_recovery_reconciliation: Callable[[], None] | None = None,
    ) -> None:
        if self._task is not None:
            raise RuntimeError("agent session worker is already started.")
        if self._stopping:
            raise RuntimeError("agent session worker is already stopped.")
        self._event_loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._service.reconcile_pending_content_deletions)
        recovery = await asyncio.to_thread(self._service.reconcile_interrupted_turns)
        # Recovery can release durable revision fences. Complete dependent
        # reconciliation before this worker is able to claim queued work.
        if post_recovery_reconciliation is not None and recovery.outcome_unknown_turn_ids:
            await asyncio.to_thread(post_recovery_reconciliation)
        if self.pending_input_owner is not None:
            await asyncio.to_thread(self.pending_input_owner.start)
        self._task = asyncio.create_task(
            self._run_consumers(),
            name="branespace-agent-session-worker",
        )
        self._wake.set()

    async def stop(self) -> None:
        if self.pending_input_owner is not None:
            await asyncio.to_thread(self.pending_input_owner.close)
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

    async def _run_consumers(self) -> None:
        # Do not cancel sibling consumers when one fails: their provider effects
        # may already be in flight and their settlement custody must be drained.
        results = await asyncio.gather(
            *(self._consume() for _ in range(AGENT_SESSION_WORKER_CONCURRENCY)),
            return_exceptions=True,
        )
        for result in results:
            if isinstance(result, BaseException):
                raise result

    async def _consume(self) -> None:
        try:
            await self._run()
        except BaseException:
            self._stopping = True
            self._wake.set()
            raise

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
        core_activity_sink = _best_effort_activity_sink(
            self._activity_hub,
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            default_source_class="core",
        )
        agent_activity_sink = _best_effort_activity_sink(
            self._activity_hub,
            session_id=claimed.conversation_id,
            turn_id=claimed.turn_id,
            default_source_class="agent",
        )
        core_activity_sink("status", {"message": "Core started the Agent run."})
        try:
            materialization_authority = None
            if (
                claimed.execution_profile
                == AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
            ):
                factory = getattr(self._command, "contextual_materialization_authority", None)
                if not callable(factory):
                    raise AgentSessionUnavailable("Contextual input authority is unavailable.")
                materialization_authority = factory(claimed=claimed)
            request_blocks = await asyncio.to_thread(
                self._service.read_submitted_request_blocks,
                claimed=claimed,
                generation_id=self._generation_id,
                authority_revalidator=materialization_authority,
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

        if agent_run_execution_profile_is_sequential(claimed.execution_profile):
            if claimed.execution_profile not in _LIVE_CONVERSATION_SEQUENTIAL_EXECUTION_PROFILES:
                retained = not agent_run_execution_profile_is_live_sequential(
                    claimed.execution_profile
                )
                await self._terminalize_known_failure(
                    claimed,
                    reason_code=(
                        "retained_sequential_profile"
                        if retained
                        else "conversation_sequential_profile_unavailable"
                    ),
                    reason=(
                        "The selected historical sequential profile is retained for "
                        "inspection only."
                        if retained
                        else (
                            "The selected generic sequential profile is not admitted "
                            "for conversation turns."
                        )
                    ),
                )
                return
            await self._execute_sequential_claim(
                claimed,
                request_blocks=tuple(request_blocks),
                core_activity_sink=core_activity_sink,
                agent_activity_sink=agent_activity_sink,
            )
            return

        try:
            request_payload = _agent_run_request_payload(
                execution_profile=claimed.execution_profile,
                request_blocks=request_blocks,
            )
        except AgentSessionConflict:
            await self._terminalize_known_failure(
                claimed,
                reason_code="submitted_content_unavailable",
                reason="The submitted session content or attachment selection is unavailable.",
            )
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
            except AgentSessionOutcomeUnknown:
                await self._terminalize_model_publication_failure(
                    claimed,
                    projection=projection,
                    outcome_unknown=True,
                )
                return
            except AgentSessionConflict, AgentSessionUnavailable:
                await self._terminalize_model_publication_failure(
                    claimed,
                    projection=projection,
                    outcome_unknown=False,
                )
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

    async def _execute_sequential_claim(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        request_blocks: tuple[Mapping[str, Any], ...],
        core_activity_sink: Callable[[str, Mapping[str, Any]], None],
        agent_activity_sink: Callable[[str, Mapping[str, Any]], None],
    ) -> None:
        runner = self._sequential_runner
        if runner is None:
            await self._terminalize_known_failure(
                claimed,
                reason_code="sequential_agent_run_unavailable",
                reason="The standard sequential Agent run is unavailable.",
            )
            return
        try:
            workspace = await asyncio.to_thread(
                AgentSessionOperationWorkspace.prepare,
                home=self._service.app_home,
                turn_id=claimed.turn_id,
                attachments=claimed.attachments,
            )
        except AgentSessionOperationWorkspaceError:
            await self._terminalize_known_failure(
                claimed,
                reason_code="operation_workspace_unavailable",
                reason="The local operation workspace could not be prepared.",
            )
            return
        goal = tuple(
            block["text"]
            for block in request_blocks
            if block.get("type") == "text" and type(block.get("text")) is str
        )
        try:
            history = await asyncio.to_thread(
                self._service.read_bounded_conversation_history,
                claimed=claimed,
                generation_id=self._generation_id,
                authority_revalidator=lambda session, _scope: (
                    runner.revalidate_conversation_history_authority(
                        claimed=claimed,
                        grants=session.scoped_permissions,
                    )
                ),
            )
        except (
            AgentSessionConflict,
            AgentSessionUnavailable,
            AgentSessionSequentialContextUnavailable,
        ):
            await self._terminalize_known_failure(
                claimed,
                reason_code="conversation_context_unavailable",
                reason="The authorized conversation context is unavailable.",
            )
            return
        try:
            result = await asyncio.to_thread(
                runner.invoke,
                claimed=claimed,
                goal_text_blocks=goal,
                artifact_blocks=tuple(
                    block for block in request_blocks if block.get("type") == "artifact"
                ),
                conversation_history=history,
                workspace=workspace,
                activity_sink=agent_activity_sink,
            )
        except Exception:
            _LOGGER.exception(
                "Sequential conversation turn failed before a typed Run result was returned."
            )
            await self._terminalize_uncertain_failure(
                claimed,
                reason_code="sequential_agent_run_dispatch_uncertain",
                reason="The sequential Agent Run dispatch outcome cannot be proven.",
            )
            return
        if type(result) is not AgentSessionSequentialRunResult:
            await self._terminalize_uncertain_failure(
                claimed,
                reason_code="sequential_agent_run_result_invalid",
                reason="The sequential Agent Run result cannot be proven.",
            )
            return
        if (
            result.state == "succeeded"
            and result.response_payload is not None
            and result.agent_run_invocation_id is not None
        ):
            try:
                try:
                    workspace_artifacts = await asyncio.to_thread(workspace.collect_output_drafts)
                    artifacts = merge_agent_session_output_drafts(
                        workspace=workspace_artifacts,
                        generated=result.generated_artifacts,
                    )
                except AgentSessionOperationWorkspaceError:
                    _LOGGER.exception(
                        "A successful sequential Agent run produced artifact output "
                        "that cannot be safely published."
                    )
                    await self._terminalize_sequential_artifact_output_failure(
                        claimed,
                        result=result,
                    )
                    return
                try:
                    await asyncio.to_thread(
                        self._service.complete_sequential_turn,
                        claimed=claimed,
                        generation_id=self._generation_id,
                        response_payload=result.response_payload,
                        agent_run_invocation_id=result.agent_run_invocation_id,
                        artifacts=artifacts,
                        _constructed_output=result.constructed_output,
                    )
                except AgentSessionOutcomeUnknown:
                    _LOGGER.exception(
                        "A successful sequential Agent run could not be published "
                        "to its durable conversation turn."
                    )
                    # The sequential lifecycle and any external effects may already
                    # be terminal. Never redispatch or retry a possibly effected Run.
                    await self._terminalize_sequential_completion_uncertain(
                        claimed,
                        result=result,
                    )
                    return
                except AgentSessionConflict:
                    _LOGGER.exception(
                        "A successful sequential Agent run was not published "
                        "to its durable conversation turn."
                    )
                    await self._terminalize_sequential_publication_failure(
                        claimed,
                    )
                    return
                except AgentSessionUnavailable:
                    _LOGGER.exception(
                        "A successful sequential Agent run was not published "
                        "to its durable conversation turn."
                    )
                    await self._terminalize_sequential_publication_failure(
                        claimed,
                    )
                    return
                core_activity_sink(
                    "status",
                    {"message": "Core committed the durable sequential Agent run result."},
                )
                return
            finally:
                if result.constructed_output is not None:
                    result.constructed_output.discard()
        reason_code = (
            "sequential_agent_run_outcome_unknown" if result.outcome_unknown else result.reason_code
        )
        reason = (
            "The sequential Agent Run outcome cannot be proven."
            if result.outcome_unknown
            else _SAFE_SEQUENTIAL_AGENT_RUN_FAILURE_REASONS.get(
                result.reason_code,
                "The sequential Agent Run did not complete this turn.",
            )
        )
        move_id = None
        if result.response_payload is not None:
            candidate = result.response_payload.get("final_move_id")
            if type(candidate) is str:
                move_id = candidate
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code=reason_code,
                reason=reason,
                outcome_unknown=result.outcome_unknown,
                agent_run_invocation_id=result.agent_run_invocation_id,
                job_id=result.job_id,
                run_id=result.run_id,
                move_id=move_id,
                agent_run_authority_scope=self._authority_scope,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

    async def _terminalize_model_publication_failure(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        projection: AgentRunCommandProjection,
        outcome_unknown: bool,
    ) -> None:
        reason_code = "turn_completion_uncertain" if outcome_unknown else "turn_publication_failed"
        reason = "The Agent Run result could not be published to the conversation."
        try:
            # fail_turn reads the durable state under its write lock. A completed
            # turn wins over a lost acknowledgement; the Run is never repeated.
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code=reason_code,
                reason=reason,
                outcome_unknown=outcome_unknown,
                agent_run_completed=True,
                agent_run_authority_scope=self._authority_scope,
                **_projection_identities(projection),
            )
        except AgentSessionConflict:
            # Invalid provenance must not prevent closure or fabricate linkage.
            await self._terminalize_uncertain_failure(
                claimed,
                reason_code=reason_code,
                reason=reason,
            )
        except AgentSessionUnavailable:
            return

    async def _terminalize_sequential_completion_uncertain(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        result: AgentSessionSequentialRunResult,
    ) -> None:
        move_id = None
        if result.response_payload is not None:
            candidate = result.response_payload.get("final_move_id")
            if type(candidate) is str:
                move_id = candidate
        invocation_id = result.agent_run_invocation_id
        job_id = result.job_id
        run_id = result.run_id
        if not all(type(value) is str for value in (invocation_id, job_id, run_id, move_id)):
            invocation_id = None
            job_id = None
            run_id = None
            move_id = None
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code="sequential_turn_completion_uncertain",
                reason=(
                    "The sequential Agent Run completed, but its conversation "
                    "result could not be durably published."
                ),
                outcome_unknown=True,
                agent_run_invocation_id=invocation_id,
                job_id=job_id,
                run_id=run_id,
                move_id=move_id,
                agent_run_authority_scope=self._authority_scope,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

    async def _terminalize_sequential_artifact_output_failure(
        self,
        claimed: AgentSessionTurnRecord,
        *,
        result: AgentSessionSequentialRunResult,
    ) -> None:
        move_id = None
        if result.response_payload is not None:
            candidate = result.response_payload.get("final_move_id")
            if type(candidate) is str:
                move_id = candidate
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code="sequential_artifact_output_invalid",
                reason=(
                    "The sequential Agent Run completed, but its artifact output "
                    "could not be safely published."
                ),
                outcome_unknown=False,
                agent_run_invocation_id=result.agent_run_invocation_id,
                job_id=result.job_id,
                run_id=result.run_id,
                move_id=move_id,
                agent_run_authority_scope=self._authority_scope,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

    async def _terminalize_sequential_publication_failure(
        self,
        claimed: AgentSessionTurnRecord,
    ) -> None:
        try:
            await asyncio.to_thread(
                self._service.fail_turn,
                claimed=claimed,
                generation_id=self._generation_id,
                reason_code="sequential_turn_publication_failed",
                reason=(
                    "The sequential Agent Run completed, but its result could not "
                    "be published to the conversation."
                ),
                outcome_unknown=False,
                agent_run_invocation_id=None,
                job_id=None,
                run_id=None,
                move_id=None,
                agent_run_authority_scope=self._authority_scope,
            )
        except AgentSessionConflict, AgentSessionUnavailable:
            return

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


def _best_effort_activity_sink(
    hub: AgentSessionActivityHub,
    *,
    session_id: str,
    turn_id: str,
    default_source_class: str,
) -> Callable[[str, Mapping[str, Any]], None]:
    try:
        sink = hub.sink_for(
            session_id=session_id,
            turn_id=turn_id,
            default_source_class=default_source_class,
        )
    except BaseException:
        sink = None

    def emit(kind: str, payload: Mapping[str, Any]) -> None:
        if not callable(sink):
            return
        with suppress(BaseException):
            sink(kind, payload)

    return emit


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
    if (
        projection.invocation_state == "admission_denied"
        and projection.invocation_reason == "exact agent run authority is required."
        and projection.result_state not in {"completed", "outcome_unknown"}
        and not any(
            (
                projection.job_id,
                projection.run_id,
                projection.move_id,
                projection.child_model_invocation_id,
                projection.model_invocation_terminal_event_id,
            )
        )
    ):
        return (
            "agent_run_authority_denied",
            "Profile access is not active. In System → Settings → Profiles, "
            "review conversation permissions: Text for messages "
            "without files, or Text and selected files for messages with files. "
            "Submit a new turn. No Agent Run started.",
        )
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
