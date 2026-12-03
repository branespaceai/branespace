"""Generic ADR-147 conversation bridge into the ADR-123 sequential runtime."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any, NoReturn, Protocol

from branespace.app.services.agents.runs.core import (
    AgentRunBindingError,
    AgentRunModelAuthorityError,
    prepare_agent_run_surface_binding,
    require_prepared_agent_run_conversation_history_authority_in_transaction,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpOperationApprovalDecisionCommand,
    SequentialHttpOperationApprovalDecisionResult,
    SequentialHttpOperationApprovalQueryResult,
    SequentialHttpStartCommand,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeCustodyManager,
)
from branespace.app.services.agents.runs.sequential.http.commands.commands import (
    SequentialHttpAgentRunCommandCoordinator,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengeShellReviewChanged,
    apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt,
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
    resolve_legacy_v4_computer_selection_from_managed_lineage,
)
from branespace.app.services.agents.sessions.construction.execution import (
    ConversationTurnConstruction,
)
from branespace.app.services.agents.sessions.construction.preparation import (
    prepare_conversation_construction,
)
from branespace.app.services.agents.sessions.construction.review import (
    ConversationConstructionReviews,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context as _conversation_context,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    operation_workspace as _operation_workspace,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    turn_binding as _turn_binding,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.approvals.shell_selection import (
    REVIEW_REQUIRED_REASON,
    ShellReviewRequired,
    ShellSelectionUnavailable,
    read_conversation_computer_plan,
)
from branespace.app.services.computer_executions.direct.queries import (
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    MountedComputerResourceCatalog,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
    current_runtime_loading_result,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterSessionBinding,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID,
    SequentialRunApprovalDecisionResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AgentRunSequentialContractValidationError,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    run_limits_from_accepted_event,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    AgentSessionTurnValidationError,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.computer_delegation_policy import (
    MAX_EXACT_INTEGER,
)
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantStore

_TURN_BINDING_METADATA_KEY = "branespace.conversation_turn.v1"
_CONVERSATION_CONTEXT_METADATA_KEY = "branespace.conversation_context.v2"
_OPERATION_WORKSPACE_METADATA_KEY = "branespace.operation_workspace.v1"
_NATIVE_TOOL_PRESET_FIELDS = (
    "image_generation_provider_id",
    "image_generation_provider_plugin_id",
    "image_generation_model_id",
    "web_search_provider_id",
    "web_search_provider_plugin_id",
    "web_search_model_id",
)


@dataclass(frozen=True, slots=True)
class AgentSessionSequentialRunResult:
    state: str
    reason_code: str
    agent_run_invocation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    response_payload: Mapping[str, Any] | None = None
    outcome_unknown: bool = False
    constructed_output: object | None = field(default=None, repr=False)
    generated_artifacts: AgentRunNativeImageArtifactDrafts = field(
        default_factory=AgentRunNativeImageArtifactDrafts,
        repr=False,
    )

    def __post_init__(self) -> None:
        artifacts = self.generated_artifacts
        if type(artifacts) is not AgentRunNativeImageArtifactDrafts:
            raise ValueError("generated image artifact provenance is invalid.")
        if artifacts and self.state != "succeeded":
            raise ValueError("only successful sequential runs may return generated artifacts.")
        object.__setattr__(self, "generated_artifacts", artifacts)

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential conversation Run results are nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential conversation Run results are nonserializable.")


class AgentSessionSequentialContextUnavailable(RuntimeError):
    """Raised when the persistent conversation-context grant is not current."""


class AgentSessionSequentialRunner(Protocol):
    def revalidate_conversation_history_authority(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        grants: ScopedPermissionGrantStore,
    ) -> None: ...

    def invoke(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        goal_text_blocks: tuple[str, ...],
        artifact_blocks: tuple[Mapping[str, Any], ...],
        conversation_history: AgentRunConversationHistorySource,
        workspace: AgentSessionOperationWorkspace,
        activity_sink: Callable[[str, Mapping[str, Any]], None],
    ) -> AgentSessionSequentialRunResult: ...


class AgentSessionSequentialControl(Protocol):
    def resolve_presenter_session_for_turn_submission(
        self,
        *,
        web_presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
        delegation_lifetime_seconds: int,
    ) -> str | None: ...

    def challenge_id_for_turn(self, *, turn_id: str) -> str | None: ...

    def notify_durable_cancellation_request(self, *, session_id: str, turn_id: str) -> None: ...


@dataclass(frozen=True, slots=True)
class _ConversationChallenge:
    session_id: str
    challenge_id: str
    invocation_id: str


class ProductionAgentSessionSequentialRunner:
    """Run one sealed conversation turn with no task-specific interpretation."""

    def __init__(
        self,
        *,
        app_home: Path,
        authority_scope: str,
        host_generation_id: str,
        shell_origin: str,
        presenter_registry: InMemoryWebShellPresenterRegistry,
        runtime_snapshot: PluginRuntimeLoadingResult,
        computer_resources: MountedComputerResourceCatalog,
        challenge_custody: SequentialHttpChallengeCustodyManager,
        command_coordinator: SequentialHttpAgentRunCommandCoordinator,
        generated_artifact_handoff: SequentialGeneratedArtifactHandoff,
        mounted_runtime=None,
        plugin_source_roots: tuple[Path, ...] = (),
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._authority_scope = authority_scope
        self._host_generation_id = host_generation_id
        self._shell_origin = shell_origin
        self._presenter_registry = presenter_registry
        self._runtime_snapshot = runtime_snapshot
        self._storage_provider = runtime_storage_provider(self._app_home, runtime_snapshot)
        self._expected_history = runtime_snapshot._publication_metadata.history
        self._computer_resources = computer_resources
        self._challenge_custody = challenge_custody
        self._command_coordinator = command_coordinator
        if type(generated_artifact_handoff) is not SequentialGeneratedArtifactHandoff:
            raise TypeError("generated artifact handoff is invalid")
        self._generated_artifact_handoff = generated_artifact_handoff
        self._mounted_runtime = mounted_runtime
        self._plugin_source_roots = tuple(plugin_source_roots)
        self._construction_reviews = ConversationConstructionReviews(
            storage_provider=self._storage_provider,
            expected_history=self._expected_history,
            presenter_registry=presenter_registry,
            authority_scope=authority_scope,
            shell_origin=shell_origin,
            host_generation_id=host_generation_id,
        )
        self._lock = Lock()
        self._challenge_by_turn: dict[str, _ConversationChallenge] = {}

    def revalidate_conversation_history_authority(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        grants: ScopedPermissionGrantStore,
    ) -> None:
        # Onboarding can publish a new mounted generation after this runner was
        # constructed. Capture it once for this authority check; never mix it
        # with the empty startup snapshot or refresh it midway through the check.
        runtime_snapshot = (
            current_runtime_loading_result(self._mounted_runtime)
            if self._mounted_runtime is not None
            else self._runtime_snapshot
        )
        profile = (
            AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE
            if claimed.attachments
            else AGENT_RUN_SINGLE_MOVE_CONVERSATION_HISTORY_MODEL_ONLY_EXECUTION_PROFILE
        )
        try:
            prepared = prepare_agent_run_surface_binding(
                runtime_snapshot=runtime_snapshot,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                agent_provider_id=claimed.conversation_authority_agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=profile,
            )
            if (
                prepared.agent_provider_plugin_id
                != claimed.conversation_authority_agent_provider_plugin_id
                or prepared.model_provider_plugin_id != claimed.selection.model_provider_plugin_id
            ):
                raise RuntimeError("conversation context provider ownership changed")
            require_prepared_agent_run_conversation_history_authority_in_transaction(
                grants=grants,
                runtime_snapshot=runtime_snapshot,
                prepared=prepared,
            )
        except (AgentRunBindingError, AgentRunModelAuthorityError, RuntimeError) as exc:
            raise AgentSessionSequentialContextUnavailable(
                "sequential conversation context authority is unavailable."
            ) from exc

    def invoke(
        self,
        *,
        claimed: AgentSessionTurnRecord,
        goal_text_blocks: tuple[str, ...],
        artifact_blocks: tuple[Mapping[str, Any], ...],
        conversation_history: AgentRunConversationHistorySource,
        workspace: AgentSessionOperationWorkspace,
        activity_sink: Callable[[str, Mapping[str, Any]], None],
    ) -> AgentSessionSequentialRunResult:
        if claimed.execution_profile not in {
            AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        }:
            return AgentSessionSequentialRunResult(
                state="unavailable",
                reason_code="sequential_run_preparation_unavailable",
            )
        web_presenter_session_id = claimed.web_presenter_session_id
        if web_presenter_session_id is None:
            return AgentSessionSequentialRunResult(
                state="unavailable",
                reason_code="web_operation_presenter_unavailable",
            )
        try:
            run_limits = self._run_limits(claimed)
        except Exception as error:
            with suppress(BaseException):
                report_run_failure(turn_id=claimed.turn_id, stage="context", error=error)
            return AgentSessionSequentialRunResult(
                state="unavailable", reason_code="sequential_run_preparation_unavailable"
            )
        if (
            self._resolve_web_presenter_session(
                web_presenter_session_id=web_presenter_session_id,
                delegation_lifetime_seconds=run_limits.delegation_lifetime_seconds,
            )
            is None
        ):
            return AgentSessionSequentialRunResult(
                state="unavailable",
                reason_code="web_operation_presenter_unavailable",
            )
        try:
            preset = self._current_preset(claimed)
        except Exception as error:
            with suppress(BaseException):
                report_run_failure(turn_id=claimed.turn_id, stage="roles", error=error)
            return AgentSessionSequentialRunResult(
                state="unavailable", reason_code="sequential_run_preparation_unavailable"
            )
        request_payload: dict[str, Any] = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": block} for block in goal_text_blocks],
            "metadata": {
                _TURN_BINDING_METADATA_KEY: _turn_binding(claimed),
                _CONVERSATION_CONTEXT_METADATA_KEY: (_conversation_context(conversation_history)),
                _OPERATION_WORKSPACE_METADATA_KEY: _operation_workspace(workspace),
            },
        }
        tools_profile = claimed.execution_profile in {
            AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
        }
        # The earlier successor resolution proves liveness only. Preparation
        # must receive the durable request-bound root and revalidate its chain.
        try:
            catalog, reference, quarantine_ids = self._resolve_computer(preset)
            _, descriptor, binding = catalog.inspect_ready_selection(
                resource_reference=reference,
                durable_quarantined_physical_resource_lock_ids=quarantine_ids,
            )
            computer_plan = read_conversation_computer_plan(
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
                descriptor=descriptor,
                binding=binding,
            )
            prepare_payload = {
                "schema_id": (
                    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
                    if tools_profile
                    else SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID
                ),
                "schema_version": 1,
                "agent_provider_id": claimed.selection.agent_provider_id,
                "model_provider_id": claimed.selection.model_provider_id,
                "model_id": claimed.selection.model_id,
                "presenter_session_id": web_presenter_session_id,
                "memory_mode": preset.document.memory_mode.value,
                "memory_recall_provider_id": preset.document.memory_recall_provider_id,
                "memory_observe_provider_id": preset.document.memory_observe_provider_id,
                "memory_scope_id": preset.document.memory_scope_id,
                "resource_reference": reference,
                "computer_cwd": str(workspace.work),
                "computer_predicates": [computer_plan.predicate],
                **run_limits.payload(),
                "request": request_payload,
            }
            if tools_profile:
                prepare_payload.update(_preset_native_tool_fields(preset.document))
            request = SequentialRunPrepareRequest(prepare_payload)
        except ShellReviewRequired:
            return AgentSessionSequentialRunResult(
                state="unavailable", reason_code=REVIEW_REQUIRED_REASON
            )
        except (
            AgentRunSequentialContractValidationError,
            ComputerExecutionQueryUnavailableError,
            LegacyV4ComputerSelectionLineageUnavailable,
            MountedComputerResourcesUnavailable,
            PluginRuntimeOperationScopeUnavailable,
            ShellSelectionUnavailable,
        ) as error:
            # No challenge or Agent Run can exist before this closed envelope
            # validates, so this failure is known rather than outcome-unknown.
            with suppress(BaseException):
                report_run_failure(turn_id=claimed.turn_id, stage="initial", error=error)
            return AgentSessionSequentialRunResult(
                state="unavailable",
                reason_code="sequential_run_preparation_unavailable",
            )
        preparation = self._challenge_custody.prepare_conversation(
            request,
            artifact_inputs=artifact_blocks,
        )
        if (
            preparation.state is not SequentialRunInitialChallengePreparationState.PREPARED
            or preparation.prepare_result is None
        ):
            reason_code = (
                "memory_active_generation_vector_space_mismatch"
                if preparation.reason
                is LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH
                else "sequential_run_preparation_unavailable"
            )
            return AgentSessionSequentialRunResult(
                state="unavailable",
                reason_code=reason_code,
            )
        prepared = preparation.prepare_result
        challenge_id = prepared.challenge_packet.challenge_id
        with self._lock:
            if claimed.turn_id in self._challenge_by_turn:
                return AgentSessionSequentialRunResult(
                    state="outcome_unknown",
                    reason_code="sequential_turn_challenge_conflict",
                    outcome_unknown=True,
                )
            self._challenge_by_turn[claimed.turn_id] = _ConversationChallenge(
                claimed.conversation_id, challenge_id, prepared.plan.payload["invocation_id"]
            )
        handoff_invocation_id: str | None = None
        construction = None
        constructed_output = None
        construction_handed_off = False
        try:
            durable = read_durable_sequential_run_challenge(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
                challenge_id=challenge_id,
            )
            if durable is None:
                raise RuntimeError("prepared challenge is unavailable")
            if run_limits.response_operators is not None:
                try:
                    selected = prepare_conversation_construction(
                        home=self._app_home,
                        source_roots=self._plugin_source_roots,
                        mounted_runtime=self._mounted_runtime,
                        selection={
                            "schema_id": "agent.run.sequential.response_construction_selection.v1",
                            "schema_version": 1,
                            "operator_provider_ids": list(run_limits.response_operators),
                        },
                    )
                    review = self._construction_reviews.wait_for_approval(
                        claimed=claimed,
                        prepare_result=prepared,
                        construction_display=selected.display,
                        require_current=selected.require_current,
                    )
                    construction = ConversationTurnConstruction(
                        home=self._app_home,
                        storage_provider=self._storage_provider,
                        expected_history=self._expected_history,
                        claimed=claimed,
                        prepared=selected,
                        review=review,
                        reviews=self._construction_reviews,
                        prepare_result=prepared,
                    )
                except Exception:
                    self._abandon_construction_challenge(durable)
                    return AgentSessionSequentialRunResult(
                        state="unavailable", reason_code="conversation_response_review_unavailable"
                    )
            receipt = apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
                expected=durable,
                prepare_result=prepared,
                storage_authority_revalidator=lambda session, scope: self._revalidate_turn(
                    session,
                    scope=scope,
                    claimed=claimed,
                    prepare_request=request,
                    computer_plan=computer_plan,
                    prepared_plan=prepared.plan.payload,
                    conversation_history=conversation_history,
                    workspace=workspace,
                ),
            )
            if receipt.challenge.state is not SequentialRunSupervisedChallengeState.APPROVED:
                raise RuntimeError("prepared challenge was not approved")
            classified = self._challenge_custody.classify_initial_approval(
                challenge_id=challenge_id,
            )
            if classified.state is not SequentialRunApprovalDecisionResultState.APPROVED:
                raise RuntimeError("challenge owner did not retain approved custody")
            candidate_invocation_id = prepared.plan.payload["invocation_id"]
            try:
                self._generated_artifact_handoff.expect(
                    invocation_id=candidate_invocation_id,
                    operation_workspace=workspace,
                )
            except Exception:
                return AgentSessionSequentialRunResult(
                    state="unavailable",
                    reason_code="generated_artifact_handoff_unavailable",
                )
            handoff_invocation_id = candidate_invocation_id
            _emit_activity_best_effort(
                activity_sink,
                "status",
                {
                    "message": (
                        "The Agent is working. Each computer operation will wait for "
                        "your exact approval."
                    )
                },
            )
            if construction is not None:
                construction.require_current()
            result = self._command_coordinator.start(
                command=SequentialHttpStartCommand(
                    challenge_packet=prepared.challenge_packet,
                ),
                verified_authority_scope=self._authority_scope,
                idempotency_key=f"conversation-turn-{claimed.turn_id}",
                # Any provider activity could carry the unfiltered answer. The
                # selected response boundary permits only host status until LOS.
                activity_sink=activity_sink if construction is None else None,
            )
            response = None if result.response is None else result.response.payload
            if (
                construction is not None
                and result.state is AgentRunSequentialCommandResultState.SUCCEEDED
            ):
                try:
                    constructed_output = construction.construct(result)
                except Exception:
                    return AgentSessionSequentialRunResult(
                        state="failed",
                        reason_code="conversation_response_withheld",
                        agent_run_invocation_id=result.invocation_id,
                        job_id=result.job_id,
                        run_id=result.run_id,
                    )
            generated_artifacts = AgentRunNativeImageArtifactDrafts()
            if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
                if result.invocation_id is None or result.job_id is None or result.run_id is None:
                    raise RuntimeError("successful sequential Run identity is unavailable")
                generated_artifacts = self._generated_artifact_handoff.claim_proven_success(
                    invocation_id=result.invocation_id,
                    job_id=result.job_id,
                    run_id=result.run_id,
                )
                handoff_invocation_id = None
            outcome = AgentSessionSequentialRunResult(
                state=result.state.value,
                reason_code=result.reason_code or result.state.value,
                agent_run_invocation_id=result.invocation_id,
                job_id=result.job_id,
                run_id=result.run_id,
                response_payload=response,
                constructed_output=constructed_output,
                outcome_unknown=(
                    result.state is AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN
                ),
                generated_artifacts=generated_artifacts,
            )
            construction_handed_off = constructed_output is not None
            return outcome
        except SequentialRunInitialChallengeShellReviewChanged:
            self._abandon_construction_challenge(durable)
            return AgentSessionSequentialRunResult(
                state="unavailable", reason_code=REVIEW_REQUIRED_REASON
            )
        except Exception:
            return AgentSessionSequentialRunResult(
                state="outcome_unknown",
                reason_code="sequential_run_custody_uncertain",
                outcome_unknown=True,
            )
        finally:
            if not construction_handed_off:
                if constructed_output is not None:
                    constructed_output.discard()
                self._construction_reviews.finish(turn_id=claimed.turn_id)
            if handoff_invocation_id is not None:
                self._generated_artifact_handoff.abandon(
                    invocation_id=handoff_invocation_id,
                )
            with self._lock:
                self._challenge_by_turn.pop(claimed.turn_id, None)

    def pending_operation(
        self,
        *,
        turn_id: str,
        presenter_session_id: str,
    ) -> SequentialHttpOperationApprovalQueryResult | None:
        challenge_id = self.challenge_id_for_turn(turn_id=turn_id)
        if challenge_id is None:
            return None
        return self._challenge_custody.get_computer_operation_approval(
            challenge_id=challenge_id,
            presenter_session_id=presenter_session_id,
        )

    def resolve_presenter_session_for_turn_submission(
        self,
        *,
        web_presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
        delegation_lifetime_seconds: int,
    ) -> str | None:
        if shell_origin != self._shell_origin or authority_scope != self._authority_scope:
            return None
        presenter = self._resolve_web_presenter_session(
            web_presenter_session_id=web_presenter_session_id,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        )
        return None if presenter is None else presenter.presenter_session_id

    def _resolve_web_presenter_session(
        self,
        *,
        web_presenter_session_id: str,
        delegation_lifetime_seconds: int,
    ) -> WebShellPresenterSessionBinding | None:
        if type(delegation_lifetime_seconds) is not int or not (
            1 <= delegation_lifetime_seconds <= MAX_EXACT_INTEGER
        ):
            raise AgentSessionTurnValidationError("Conversation delegation lifetime is invalid.")
        return self._presenter_registry.resolve_active_successor(
            presenter_session_id=web_presenter_session_id,
            shell_origin=self._shell_origin,
            actor_id=SEQUENTIAL_RUN_ACTOR_ID,
            authority_scope=self._authority_scope,
            host_generation_id=self._host_generation_id,
            minimum_remaining_seconds=(
                SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS + delegation_lifetime_seconds
            ),
        )

    def _run_limits(self, claimed, *, session=None):
        if session is None:
            with self._storage_provider.session(readonly=True) as opened, opened.read_snapshot():
                opened.history.require_current(self._expected_history)
                self._require_turn(opened, claimed)
                return self._run_limits(claimed, session=opened)
        return run_limits_from_accepted_event(
            session.events.get_event(claimed.accepted_event_id), claimed=claimed
        )

    def _require_turn(self, session, claimed, *, scope=None):
        current = session.personal_turns.require_personal_turn(
            claimed.turn_id,
            principal_scope=require_personal_scope(session),
            allowed_profiles=(
                AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
            ),
            scope=scope,
        )
        if (
            current != claimed
            or current.state is not AgentSessionTurnState.RUNNING
            or current.claimed_generation_id != self._host_generation_id
        ):
            raise RuntimeError("durable conversation turn selection changed")
        return current

    def challenge_id_for_turn(self, *, turn_id: str) -> str | None:
        with self._lock:
            owner = self._challenge_by_turn.get(turn_id)
            return owner.challenge_id if owner is not None else None

    def notify_durable_cancellation_request(self, *, session_id: str, turn_id: str) -> None:
        """Forward a committed Stop only to this turn's original sequential Run."""
        with self._lock:
            owner = self._challenge_by_turn.get(turn_id)
        if owner is None or owner.session_id != session_id:
            return
        with self._storage_provider.session(readonly=True) as storage, storage.read_snapshot():
            storage.history.require_current(self._expected_history)
            turn = storage.personal_turns.require_personal_turn(
                turn_id,
                principal_scope=require_personal_scope(storage),
                allowed_profiles=(
                    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
                ),
            )
            if (
                turn.conversation_id != session_id
                or turn.state is not AgentSessionTurnState.CANCELLATION_REQUESTED
                or turn.claimed_generation_id != self._host_generation_id
            ):
                return
            challenge = storage.sequential_challenges.get(owner.challenge_id)
            if (
                challenge is None
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or challenge.payload["invocation_id"] != owner.invocation_id
            ):
                return
            delegation = storage.sequential_delegations.get(challenge.payload["delegation_id"])
            if (
                delegation is None
                or delegation.scope.challenge_id != owner.challenge_id
                or delegation.scope.invocation_id != owner.invocation_id
                or delegation.scope.job_id != challenge.payload["job_id"]
                or delegation.scope.run_id != challenge.payload["run_id"]
            ):
                return
            command = SequentialHttpCancellationCommand(
                job_id=delegation.scope.job_id,
                run_id=delegation.scope.run_id,
                expected_delegation_revision=delegation.revision,
            )
        # The command owner independently checks the live worker, authorization and
        # exact revision. Its terminal result and event commit are authoritative.
        self._command_coordinator.cancel(
            command=command,
            verified_authority_scope=self._authority_scope,
            idempotency_key=f"conversation-stop-{turn_id}",
        )

    def response_construction_review(self, **surface):
        return self._construction_reviews.response_construction_review(**surface)

    def decide_response_construction(self, **surface):
        return self._construction_reviews.decide_response_construction(**surface)

    def _abandon_construction_challenge(self, durable):
        from datetime import UTC, datetime

        from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
            invalidate_durable_sequential_run_challenge,
        )
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunSupervisedChallengeInvalidationCode,
        )

        # This path has never dispatched. Invalidating the prepared Run lets its
        # existing owner settle Memory/resource custody without launching it.
        with suppress(Exception):
            invalidate_durable_sequential_run_challenge(
                app_home=self._app_home,
                storage_provider=self._storage_provider,
                expected_history=self._expected_history,
                expected=durable,
                invalidation_code=SequentialRunSupervisedChallengeInvalidationCode.PRESENTER_DENIED,
                transitioned_at=datetime.now(UTC)
                .isoformat(timespec="seconds")
                .replace("+00:00", "Z"),
            )
            self._challenge_custody.classify_initial_approval(challenge_id=durable.challenge_id)

    def decide_operation(
        self,
        *,
        turn_id: str,
        command: SequentialHttpOperationApprovalDecisionCommand,
    ) -> SequentialHttpOperationApprovalDecisionResult | None:
        challenge_id = self.challenge_id_for_turn(turn_id=turn_id)
        if challenge_id is None:
            return None
        return self._challenge_custody.decide_computer_operation_approval(
            challenge_id=challenge_id,
            command=command,
        )

    def _current_preset(self, claimed: AgentSessionTurnRecord):
        with self._storage_provider.session(readonly=True) as session, session.read_snapshot():
            session.history.require_current(self._expected_history)
            preset = session.sequential_presets.get(claimed.selection.preset_id)
        if (
            preset is None
            or preset.status is not AgentRunCompositionPresetStatus.ACTIVE
            or preset.revision != claimed.selection.preset_revision
            or preset.document.agent_provider_id != claimed.selection.agent_provider_id
            or preset.document.agent_provider_plugin_id
            != claimed.selection.agent_provider_plugin_id
            or preset.document.model_provider_id != claimed.selection.model_provider_id
            or preset.document.model_provider_plugin_id
            != claimed.selection.model_provider_plugin_id
        ):
            raise RuntimeError("sealed sequential preset is unavailable")
        return preset

    def _resolve_computer(self, preset, *, session=None):
        computer_resources = (
            self._mounted_runtime.computer_resources
            if self._mounted_runtime is not None
            else self._computer_resources
        )
        document = preset.document
        quarantine_ids = durable_quarantined_computer_resource_lock_ids(
            home=self._app_home,
            storage_provider=self._storage_provider,
            storage_session=session,
        )
        if type(document) is SequentialAgentRunCompositionPresetDocumentV5:
            selection_id = document.computer_selection_id
        elif type(document) is SequentialAgentRunCompositionPresetDocumentV4:
            try:
                selection_id = (
                    computer_resources.resolve_current_selection_id_for_resource_reference(
                        resource_reference=document.computer_resource_reference,
                        durable_quarantined_physical_resource_lock_ids=quarantine_ids,
                    )
                )
            except MountedComputerResourcesUnavailable:
                selection_id = resolve_legacy_v4_computer_selection_from_managed_lineage(
                    storage_provider=self._storage_provider,
                    preset_id=preset.preset_id,
                    preset_revision=preset.revision,
                    computer_resource_reference=document.computer_resource_reference,
                )
        else:
            raise AgentRunSequentialContractValidationError(
                "sequential preset computer selection is unavailable"
            )
        reference = computer_resources.resolve_current_resource_reference_for_selection(
            selection_id=selection_id,
            durable_quarantined_physical_resource_lock_ids=quarantine_ids,
        )

        return computer_resources, reference, quarantine_ids

    def _revalidate_turn(
        self,
        session,
        *,
        scope,
        claimed: AgentSessionTurnRecord,
        prepare_request: SequentialRunPrepareRequest,
        conversation_history: AgentRunConversationHistorySource,
        workspace: AgentSessionOperationWorkspace,
        computer_plan=None,
        prepared_plan=None,
    ) -> None:
        session.require_participants(scope)
        session.history.require_current(self._expected_history, scope=scope)
        if computer_plan is not None:
            try:
                computer_plan.require_current(session, prepared_plan=prepared_plan)
            except ShellReviewRequired:
                raise SequentialRunInitialChallengeShellReviewChanged from None
        current = self._require_turn(session, claimed, scope=scope)
        preset = session.sequential_presets.get(claimed.selection.preset_id)
        if (
            current != claimed
            or current.state is not AgentSessionTurnState.RUNNING
            or current.execution_profile
            not in {
                AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
                AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
            }
            or preset is None
            or preset.status is not AgentRunCompositionPresetStatus.ACTIVE
            or preset.revision != claimed.selection.preset_revision
            or prepare_request.payload["agent_provider_id"] != claimed.selection.agent_provider_id
            or prepare_request.payload["model_provider_id"] != claimed.selection.model_provider_id
            or prepare_request.payload["model_id"] != claimed.selection.model_id
            or {
                name: prepare_request.payload[name]
                for name in ("computer_allowance", "delegation_lifetime_seconds")
            }
            != self._run_limits(claimed, session=session).payload()
            or prepare_request.payload["resource_reference"]
            != self._resolve_computer(preset, session=session)[1]
            or (
                prepare_request.payload["schema_id"] == SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
                and {
                    field_name: prepare_request.payload[field_name]
                    for field_name in _NATIVE_TOOL_PRESET_FIELDS
                }
                != _preset_native_tool_fields(preset.document)
            )
            or prepare_request.payload["request"]["metadata"]
            != {
                _TURN_BINDING_METADATA_KEY: _turn_binding(claimed),
                _CONVERSATION_CONTEXT_METADATA_KEY: (_conversation_context(conversation_history)),
                _OPERATION_WORKSPACE_METADATA_KEY: _operation_workspace(workspace),
            }
        ):
            raise RuntimeError("durable conversation turn selection changed")


def _preset_native_tool_fields(
    document: object,
) -> dict[str, str | None]:
    if type(document) not in {
        SequentialAgentRunCompositionPresetDocumentV4,
        SequentialAgentRunCompositionPresetDocumentV5,
    }:
        raise AgentRunSequentialContractValidationError(
            "tool-capable sequential preset is unavailable"
        )
    return {field_name: getattr(document, field_name) for field_name in _NATIVE_TOOL_PRESET_FIELDS}


def _emit_activity_best_effort(
    sink: Callable[[str, Mapping[str, Any]], None],
    kind: str,
    payload: Mapping[str, Any],
) -> None:
    with suppress(BaseException):
        sink(kind, payload)


__all__ = (
    "AgentSessionSequentialControl",
    "AgentSessionSequentialContextUnavailable",
    "AgentSessionSequentialRunResult",
    "AgentSessionSequentialRunner",
    "ProductionAgentSessionSequentialRunner",
)
