"""Private consumed-challenge bridge into one exact worker launch."""

from __future__ import annotations

import logging
import traceback
from contextlib import closing, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import RLock, get_ident
from typing import NoReturn
from uuid import uuid4

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerBootstrapSession,
    AgentRunSequentialWorkerLaunchFailedError,
    _launch_agent_run_sequential_worker_into_response_construction_handoff,
    launch_agent_run_sequential_worker,
)
from branespace.app.runtime.agent_run_worker_semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
    _preflight_agent_run_sequential_worker_semantic_start,
)
from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
    _prepare_consumed_live_sequential_agent_run_execution,
    _prepare_consumed_live_sequential_agent_run_execution_into_response_construction_handoff,
    _SequentialAgentRunExecutionCustody,
    _worker_strategy_request,
)
from branespace.app.services.agent_runs.sequential.currentness_prelaunch import (
    capture_sequential_agent_prelaunch_failure_currentness_custody,
)
from branespace.app.services.agent_runs.sequential.initial_currentness import (
    SequentialRunConsumedLiveCustody,
    _SequentialRunLiveComposition,
)
from branespace.app.services.agent_runs.sequential.initial_memory_owner import (
    SequentialBoundMemoryRunCustody,
    _SequentialBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agent_runs.sequential.launch_failure_terminalization import (
    terminalize_sequential_agent_worker_launch_failure,
)
from branespace.app.services.agent_runs.sequential.memory_observation import (
    SequentialMemoryObservation,
    SequentialMemoryObservationResult,
)
from branespace.app.services.agent_runs.sequential.memory_observation_adapter import (
    SequentialSQLiteMemoryObservationLedger,
)
from branespace.app.services.agent_runs.sequential.response_construction_consumed_live import (
    _SequentialRunResponseConstructionPlanSeal,
    _SequentialRunResponseConstructionWorkerLaunchComposition,
)
from branespace.app.services.agent_runs.sequential.response_construction_initial_memory_owner import (
    SequentialResponseConstructionBoundMemoryRunCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_memory_runtime_transfer import (
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_owner import (
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_launch_result import (
    _response_construction_launch_result,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_observation import (
    _observe_known_response_construction_launch_failure,
)
from branespace.app.services.agent_runs.sequential.session_initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.agent_runs.sequential.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.computer_executions.process_gates import (
    ComputerExecutionProcessGates,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunConsumedChallengeClaim,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential_requirements import (
    agent_run_sequential_execution_profile_supports_native_tools,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_LAUNCH_CLAIM_GUARD = object()
_CLAIMED_LAUNCH_GUARD = object()
_PRODUCTION_PREPARATION_UNAVAILABLE = "consumed sequential Run execution preparation unavailable."
_LOGGER = logging.getLogger(__name__)


def _log_launch_failure(stage: str, error: BaseException) -> None:
    _LOGGER.error(
        "Sequential Agent Run production launch failed; stage=%s "
        "exception_type=%s traceback_frames=%s",
        stage,
        type(error).__name__,
        tuple(
            (frame.filename, frame.lineno, frame.name)
            for frame in traceback.extract_tb(error.__traceback__)
        ),
    )


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialRunProductionLaunchResult:
    state: str
    custody: _SequentialAgentRunExecutionCustody | None = None
    terminalization: SequentialTerminalizationResult | None = None
    observation: SequentialMemoryObservationResult | None = None

    def __post_init__(self) -> None:
        if self.state not in {"prepared", "failed", "unavailable", "outcome_unknown"}:
            raise ValueError(_PRODUCTION_PREPARATION_UNAVAILABLE)
        if self.state == "prepared":
            if (
                type(self.custody) is not _SequentialAgentRunExecutionCustody
                or self.terminalization is not None
                or self.observation is not None
            ):
                raise ValueError(_PRODUCTION_PREPARATION_UNAVAILABLE)
        elif self.custody is not None:
            raise ValueError(_PRODUCTION_PREPARATION_UNAVAILABLE)
        if self.state == "failed" and (
            type(self.terminalization) is not SequentialTerminalizationResult
            or self.terminalization.state != "failed"
            or type(self.observation) is not SequentialMemoryObservationResult
        ):
            raise ValueError(_PRODUCTION_PREPARATION_UNAVAILABLE)


class SequentialRunProductionLaunchClaim:
    """One exact consumed session that can authorize at most one worker launch."""

    __slots__ = (
        "_claimed",
        "_composition",
        "_consumed_claim",
        "_lock",
        "_memory",
        "_owner_thread_id",
        "_session",
    )

    def __init__(
        self,
        *,
        _guard: object,
        composition: _SequentialRunLiveComposition,
        consumed_claim: SequentialRunConsumedChallengeClaim,
        session: InitializedSequentialAgentSessionClaim,
        memory: SequentialBoundMemoryRunCustody | None,
    ) -> None:
        if (
            _guard is not _LAUNCH_CLAIM_GUARD
            or type(composition) is not _SequentialRunLiveComposition
            or type(consumed_claim) is not SequentialRunConsumedChallengeClaim
            or type(session) is not InitializedSequentialAgentSessionClaim
            or (
                composition.binding.payload["memory_mode"] == "bound"
                and type(memory) is not SequentialBoundMemoryRunCustody
            )
            or (composition.binding.payload["memory_mode"] == "disabled" and memory is not None)
        ):
            raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)
        self._composition = composition
        self._consumed_claim = consumed_claim
        self._session = session
        self._memory = memory
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False

    def _launch_and_prepare_once(
        self,
        *,
        computer_process_gates: ComputerExecutionProcessGates,
        event_reader: object,
    ) -> _SequentialRunProductionLaunchResult:
        try:
            with self._lock:
                self._require_thread()
                if self._claimed:
                    raise RuntimeError
                self._claimed = True
                composition = self._composition
                consumed_claim = self._consumed_claim
                session = self._session
                memory = self._memory
        except Exception:
            return _SequentialRunProductionLaunchResult(state="unavailable")
        return _launch_and_prepare_claimed_sequential_run(
            _guard=_CLAIMED_LAUNCH_GUARD,
            composition=composition,
            consumed_claim=consumed_claim,
            session=session,
            memory=memory,
            computer_process_gates=computer_process_gates,
            event_reader=event_reader,
        )

    def _lifecycle_identity(self) -> tuple[str, str]:
        """Return the exact consumed Job/Run identity on the owner thread."""

        with self._lock:
            self._require_thread()
            job_id = self._consumed_claim.challenge.payload.get("job_id")
            run_id = self._consumed_claim.challenge.payload.get("run_id")
            if (
                type(job_id) is not str
                or not job_id
                or type(run_id) is not str
                or not run_id
                or job_id != self._session.job.id
                or run_id != self._session.run.id
            ):
                raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE)
            return job_id, run_id

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential production launch claim token=redacted>"


def _claim_consumed_sequential_run_for_worker_launch(
    custody: SequentialRunConsumedLiveCustody,
) -> SequentialRunProductionLaunchClaim:
    """Claim the exact committed session before any worker can be created."""

    try:
        if type(custody) is not SequentialRunConsumedLiveCustody:
            raise ValueError
        composition, consumed_claim, session, memory = custody._claim_for_worker_launch()
        if (
            type(composition) is not _SequentialRunLiveComposition
            or type(consumed_claim) is not SequentialRunConsumedChallengeClaim
            or type(session) is not InitializedSequentialAgentSessionClaim
            or consumed_claim.prepare_result is not composition.prepare_result
            or consumed_claim.challenge.payload["job_id"] != session.job.id
            or consumed_claim.challenge.payload["run_id"] != session.run.id
            or consumed_claim.challenge.payload["delegation_id"] != session.delegation.delegation_id
            or session.binding is not composition.binding
            or session.authority_scope is not composition.authority_scope
        ):
            raise ValueError
        return SequentialRunProductionLaunchClaim(
            _guard=_LAUNCH_CLAIM_GUARD,
            composition=composition,
            consumed_claim=consumed_claim,
            session=session,
            memory=memory,
        )
    except Exception:
        raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE) from None


def _launch_and_prepare_sequential_agent_run_execution(
    *,
    launch_claim: SequentialRunProductionLaunchClaim,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: object,
) -> _SequentialRunProductionLaunchResult:
    """Consume one launch claim; callers can neither select nor substitute a worker."""

    if (
        type(launch_claim) is not SequentialRunProductionLaunchClaim
        or type(computer_process_gates) is not ComputerExecutionProcessGates
    ):
        return _SequentialRunProductionLaunchResult(state="unavailable")
    return launch_claim._launch_and_prepare_once(
        computer_process_gates=computer_process_gates,
        event_reader=event_reader,
    )


def _launch_and_prepare_claimed_sequential_run(
    *,
    _guard: object,
    composition: _SequentialRunLiveComposition,
    consumed_claim: SequentialRunConsumedChallengeClaim,
    session: InitializedSequentialAgentSessionClaim,
    memory: SequentialBoundMemoryRunCustody | None,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: object,
) -> _SequentialRunProductionLaunchResult:
    memory_runtime: _SequentialBoundMemoryRuntimeTransfer | None = None
    worker: AgentRunSequentialWorkerBootstrapSession | None = None
    try:
        if (
            _guard is not _CLAIMED_LAUNCH_GUARD
            or consumed_claim.prepare_result is not composition.prepare_result
            or consumed_claim.challenge_token
            is not composition.prepare_result.challenge_packet.challenge_token
            or composition.computer._challenge_token_for_currentness()
            != consumed_claim.challenge_token.to_transport_value()
            or composition.request.payload != consumed_claim.prepare_result.plan.payload["request"]
            or composition.computer_plan.payload["approved_predicates"]
            != consumed_claim.prepare_result.plan.payload["computer_predicates"]
            or composition.computer.binding != composition.binding.computer_binding
            or composition.computer_plan.payload["delegation_expires_at"]
            != session.delegation.scope.expires_at
        ):
            raise ValueError
        if memory is not None:
            if composition.model.vault is None:
                raise ValueError
            memory_runtime = memory._build_runtime_owners(
                session=session,
                event_reader=event_reader,
                vault=composition.model.vault,
            )
        prelaunch = capture_sequential_agent_prelaunch_failure_currentness_custody(
            app_home=composition.app_home,
            plugin_source_roots=composition.source_roots,
            mounted_runtime=composition.mounted_runtime,
            runtime_scope=composition.runtime_scope,
            mounted_host_generation_id=composition.binding.payload["host_generation_id"],
            session=session,
            worker_recipe=composition.worker_recipe,
            model_child=composition.model.child,
            memory_currentness=(None if memory_runtime is None else memory_runtime.currentness),
            fixture_computer_currentness=composition.computer_currentness,
        )
        semantic_input = _semantic_input_for_consumed_session(
            composition=composition,
            session=session,
        )
        semantic_start_preflight = _preflight_agent_run_sequential_worker_semantic_start(
            semantic_input
        )
    except Exception as error:
        _log_launch_failure("prelaunch", error)
        _revoke_memory(memory=memory, runtime=memory_runtime)
        return _SequentialRunProductionLaunchResult(state="outcome_unknown")

    try:
        worker = launch_agent_run_sequential_worker(
            app_home=composition.app_home,
            recipe=composition.worker_recipe,
        )
    except AgentRunSequentialWorkerLaunchFailedError as failure:
        terminal = terminalize_sequential_agent_worker_launch_failure(
            app_home=composition.app_home,
            claim=session,
            recipe=composition.worker_recipe,
            cleanup_evidence=failure.cleanup_evidence,
            currentness=prelaunch,
            recorded_at=_now(),
        )
        if terminal.state == "failed":
            observation = _observe_known_launch_failure(
                composition=composition,
                memory_runtime=memory_runtime,
            )
            result_state = _launch_failure_state_after_observation(
                memory_mode=composition.binding.payload["memory_mode"],
                observation=observation,
            )
            return _SequentialRunProductionLaunchResult(
                state=result_state,
                terminalization=terminal,
                observation=observation,
            )
        _revoke_memory(memory=memory, runtime=memory_runtime)
        return _SequentialRunProductionLaunchResult(
            state=("outcome_unknown" if terminal.state == "outcome_unknown" else "unavailable"),
            terminalization=terminal,
        )
    except BaseException as error:
        _log_launch_failure("worker_launch", error)
        _revoke_memory(memory=memory, runtime=memory_runtime)
        return _SequentialRunProductionLaunchResult(state="outcome_unknown")

    try:
        _require_exact_launched_worker(worker, composition=composition)
        launch_identity = worker.launch_identity
        prebuilt_semantic_input = semantic_start_preflight._claim_for_launched_worker(
            launch_nonce=launch_identity[9],
            worker_generation_id=launch_identity[10],
        )
        if prebuilt_semantic_input is not semantic_input:
            raise ValueError
        custody = _prepare_consumed_live_sequential_agent_run_execution(
            prebuilt_semantic_input=prebuilt_semantic_input,
            app_home=composition.app_home,
            plugin_source_roots=composition.source_roots,
            mounted_runtime=composition.mounted_runtime,
            runtime_scope=composition.runtime_scope,
            initialized_session=session,
            worker=worker,
            request=composition.request,
            original_input=composition.request.text_goals,
            worker_settings=composition.worker_settings,
            computer_plan=composition.computer_plan,
            worker_recipe=composition.worker_recipe,
            computer=composition.computer,
            computer_process_gates=computer_process_gates,
            model=composition.model,
            image_generation=composition.image_generation,
            web_search=composition.web_search,
            memory_currentness=(None if memory_runtime is None else memory_runtime.currentness),
            memory_recall_owner=(None if memory_runtime is None else memory_runtime.recall_owner),
            memory_recall_revalidate=(
                None if memory_runtime is None else memory_runtime.recall_revalidate
            ),
            memory_observe_owner=(None if memory_runtime is None else memory_runtime.observe_owner),
        )
        worker = None
        return _SequentialRunProductionLaunchResult(state="prepared", custody=custody)
    except Exception as error:
        _log_launch_failure("postlaunch_preparation", error)
        if worker is not None:
            with suppress(BaseException):
                worker.terminate()
        _revoke_memory(memory=memory, runtime=memory_runtime)
        return _SequentialRunProductionLaunchResult(state="outcome_unknown")


def _launch_and_prepare_sequential_response_construction_execution(
    *,
    destination: _SequentialResponseConstructionProductionLaunchOwner,
    computer_process_gates: ComputerExecutionProcessGates,
    event_reader: object,
) -> None:
    """Prepare exact selected-v2 custody through the sole production seam."""

    memory_runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer | None = None
    worker: AgentRunSequentialWorkerBootstrapSession | None = None
    launch = session = memory = computer = None
    try:
        if type(destination) is not _SequentialResponseConstructionProductionLaunchOwner:
            raise TypeError
        launch, session, memory = destination._preparation_inputs()
        computer = launch.computer
        _require_exact_response_construction_launch(
            launch=launch,
            session=session,
            memory=memory,
        )
        if memory is not None:
            if launch.model.vault is None:
                raise ValueError
            memory_handoff = destination._memory_runtime_handoff()
            memory._build_runtime_owners(
                session=session,
                event_reader=event_reader,
                vault=launch.model.vault,
                destination=memory_handoff,
            )
            memory_runtime = destination._claim_memory_runtime()
            memory = None
        prelaunch = capture_sequential_agent_prelaunch_failure_currentness_custody(
            app_home=launch.app_home,
            plugin_source_roots=launch.source_roots,
            mounted_runtime=launch.mounted_runtime,
            runtime_scope=launch.runtime_scope,
            mounted_host_generation_id=launch.binding.payload["host_generation_id"],
            session=session,
            worker_recipe=launch.worker_recipe,
            model_child=launch.model.child,
            memory_currentness=(None if memory_runtime is None else memory_runtime.currentness),
            fixture_computer_currentness=launch.computer_currentness,
        )
        semantic_input = _semantic_input_for_consumed_session(
            composition=launch,  # type: ignore[arg-type]
            session=session,
        )
        semantic_start = _preflight_agent_run_sequential_worker_semantic_start(semantic_input)
    except BaseException:
        _response_construction_launch_result(
            destination=destination,
            state="outcome_unknown",
            computer=computer,
            worker=None,
            memory=memory,
            memory_runtime=memory_runtime,
        )
        return

    try:
        _launch_agent_run_sequential_worker_into_response_construction_handoff(
            app_home=launch.app_home,
            recipe=launch.worker_recipe,
            destination=destination._worker_launch_destination(),
        )
        worker = destination._claim_launched_worker()
    except AgentRunSequentialWorkerLaunchFailedError as failure:
        terminal = terminalize_sequential_agent_worker_launch_failure(
            app_home=launch.app_home,
            claim=session,
            recipe=launch.worker_recipe,
            cleanup_evidence=failure.cleanup_evidence,
            currentness=prelaunch,
            recorded_at=_now(),
        )
        if terminal.state == "failed":
            observation = _observe_known_response_construction_launch_failure(
                launch=launch,
                memory_runtime=memory_runtime,
                clock=_now,
            )
            _response_construction_launch_result(
                destination=destination,
                state=_launch_failure_state_after_observation(
                    memory_mode=launch.binding.payload["memory_mode"],
                    observation=observation,
                ),
                computer=computer,
                worker=None,
                memory=memory,
                memory_runtime=memory_runtime,
                terminalization=terminal,
                observation=observation,
            )
        else:
            _response_construction_launch_result(
                destination=destination,
                state=("outcome_unknown" if terminal.state == "outcome_unknown" else "unavailable"),
                computer=computer,
                worker=None,
                memory=memory,
                memory_runtime=memory_runtime,
                terminalization=terminal,
            )
        return
    except BaseException:
        _response_construction_launch_result(
            destination=destination,
            state="outcome_unknown",
            computer=computer,
            worker=None,
            memory=memory,
            memory_runtime=memory_runtime,
        )
        return

    try:
        _require_exact_launched_worker(
            worker,
            composition=launch,  # type: ignore[arg-type]
        )
        launch_identity = worker.launch_identity
        admitted_input = semantic_start._claim_for_launched_worker(
            launch_nonce=launch_identity[9],
            worker_generation_id=launch_identity[10],
        )
        if admitted_input is not semantic_input:
            raise ValueError
        _prepare_consumed_live_sequential_agent_run_execution_into_response_construction_handoff(
            prebuilt_semantic_input=admitted_input,
            app_home=launch.app_home,
            plugin_source_roots=launch.source_roots,
            mounted_runtime=launch.mounted_runtime,
            runtime_scope=launch.runtime_scope,
            initialized_session=session,
            worker=worker,
            request=launch.request,
            original_input=launch.request.text_goals,
            worker_settings=launch.worker_settings,
            computer_plan=launch.computer_plan,
            worker_recipe=launch.worker_recipe,
            computer=launch.computer,
            computer_process_gates=computer_process_gates,
            model=launch.model,
            image_generation=launch.image_generation,
            web_search=launch.web_search,
            memory_currentness=(None if memory_runtime is None else memory_runtime.currentness),
            memory_recall_owner=(None if memory_runtime is None else memory_runtime.recall_owner),
            memory_recall_revalidate=(
                None if memory_runtime is None else memory_runtime.recall_revalidate
            ),
            memory_observe_owner=(None if memory_runtime is None else memory_runtime.observe_owner),
            destination=destination._execution_custody_destination(),
        )
        adopted = destination._adopt_published_execution(
            memory_runtime=memory_runtime,
        )
        del adopted
        destination._publish_execution_adoption_result()
        destination._retire_worker_launch_composition()
        launch = session = memory = None
        return
    except BaseException:
        try:
            destination._publish_execution_adoption_result()
            destination._retire_worker_launch_composition()
            launch = session = memory = None
            return
        except BaseException:
            pass
        _response_construction_launch_result(
            destination=destination,
            state="outcome_unknown",
            computer=computer,
            worker=worker,
            memory=memory,
            memory_runtime=memory_runtime,
        )


def _require_exact_response_construction_launch(
    *,
    launch: _SequentialRunResponseConstructionWorkerLaunchComposition,
    session: InitializedSequentialAgentSessionClaim,
    memory: SequentialResponseConstructionBoundMemoryRunCustody | None,
) -> None:
    if (
        type(launch) is not _SequentialRunResponseConstructionWorkerLaunchComposition
        or type(session) is not InitializedSequentialAgentSessionClaim
        or type(launch.plan_seal) is not _SequentialRunResponseConstructionPlanSeal
    ):
        raise TypeError(_PRODUCTION_PREPARATION_UNAVAILABLE)
    challenge = launch.consumed_challenge
    scope = session.delegation.scope.payload
    if (
        challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or session.binding is not launch.binding
        or session.authority_scope is not launch.authority_scope
        or session.job.id != challenge.payload["job_id"]
        or session.run.id != challenge.payload["run_id"]
        or session.delegation.delegation_id != challenge.payload["delegation_id"]
        or scope["challenge_id"] != challenge.challenge_id
        or scope["invocation_id"] != challenge.payload["invocation_id"]
        or launch.plan_seal.plan_commitment != challenge.payload["plan_commitment"]
        or launch.plan_seal.fingerprint != challenge.payload["fingerprint"]
        or launch.plan_seal.display_digest
        != challenge.payload["response_construction_display_digest"]
        or launch.preflight.display_digest != launch.plan_seal.display_digest
        or launch.computer_binding != launch.binding.computer_binding
        or launch.computer.binding != launch.computer_binding
        or launch.computer.policy is not launch.computer_policy
        or launch.computer.limits is not launch.computer_limits
        or launch.computer_plan.payload["safe_resource_descriptor"]
        != launch.computer._prepared_resource_for_currentness().mounted_resource.descriptor.payload
        or launch.computer_plan.payload["delegation_expires_at"]
        != session.delegation.scope.expires_at
    ):
        raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE)
    if launch.binding.payload["memory_mode"] == "disabled":
        if memory is not None:
            raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE)
    elif type(memory) is not SequentialResponseConstructionBoundMemoryRunCustody:
        raise RuntimeError(_PRODUCTION_PREPARATION_UNAVAILABLE)


def _semantic_input_for_consumed_session(
    *,
    composition: _SequentialRunLiveComposition,
    session: InitializedSequentialAgentSessionClaim,
) -> AgentRunSequentialWorkerSemanticInput:
    provider_context = {
        "schema_id": "agent.run.sequential.provider_context.v1",
        "schema_version": 1,
        "execution_profile": composition.binding.payload["execution_profile"],
        "binding_digest": composition.binding.digest,
        "memory_mode": composition.binding.payload["memory_mode"],
        "plugin_settings": to_json_compatible(composition.worker_settings.payload),
        "computer_plan": to_json_compatible(composition.computer_plan.payload),
    }
    if agent_run_sequential_execution_profile_supports_native_tools(
        composition.binding.payload["execution_profile"]
    ):
        provider_context.update(
            {
                "image_generation_available": (
                    composition.binding.payload["image_generation_binding"] is not None
                ),
                "web_search_available": (
                    composition.binding.payload["web_search_binding"] is not None
                ),
            }
        )
    return AgentRunSequentialWorkerSemanticInput(
        request=_worker_strategy_request(composition.request),
        provider_context=provider_context,
        run_id=session.run.id,
        session_id=str(uuid4()),
    )


def _require_exact_launched_worker(
    worker: AgentRunSequentialWorkerBootstrapSession,
    *,
    composition: _SequentialRunLiveComposition,
) -> None:
    recipe = composition.worker_recipe
    steward, contract_id, contract_digest = recipe.contract_sidecar_identity
    expected_launch_prefix = (
        recipe.activated_manifest_digest,
        recipe.runtime_artifact_revision,
        steward,
        contract_id,
        contract_digest,
        recipe.execution_profile,
        recipe.facet_id,
        recipe.staged_module_name,
        recipe.handler_name,
    )
    if (
        type(worker) is not AgentRunSequentialWorkerBootstrapSession
        or not worker.is_ready
        or worker.provider_identity != (recipe.provider_id, recipe.provider_plugin_id)
        or worker.launch_identity[: len(expected_launch_prefix)] != expected_launch_prefix
    ):
        raise ValueError(_PRODUCTION_PREPARATION_UNAVAILABLE)


def _observe_known_launch_failure(
    *,
    composition: _SequentialRunLiveComposition,
    memory_runtime: _SequentialBoundMemoryRuntimeTransfer | None,
) -> SequentialMemoryObservationResult:
    recall = None if memory_runtime is None else memory_runtime.recall_owner
    if recall is not None:
        with suppress(BaseException):
            recall.revoke()
    try:
        with closing(connect_existing_database(database_path(composition.app_home))) as connection:
            runtime = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            observation = SequentialMemoryObservation(
                memory_mode=composition.binding.payload["memory_mode"],
                identity=(
                    None if memory_runtime is None else memory_runtime.observe_owner.identity
                ),
                original_input=composition.request.text_goals,
                owner=(None if memory_runtime is None else memory_runtime.observe_owner),
                ledger=(
                    None
                    if memory_runtime is None
                    else SequentialSQLiteMemoryObservationLedger(
                        transactions=SQLiteUnitOfWork(connection),
                        runtime=runtime,
                        events=events,
                    )
                ),
                clock=_now,
            )
            return observation.observe_known_terminal(agent_terminal_state="failed")
    except Exception:
        if memory_runtime is not None:
            with suppress(BaseException):
                memory_runtime.observe_owner.revoke()
        return SequentialMemoryObservationResult(
            agent_terminal_state="failed",
            observation_lane_state="not_recorded",
            coordination_state="unavailable",
        )


def _revoke_memory(
    *,
    memory: SequentialBoundMemoryRunCustody | None,
    runtime: _SequentialBoundMemoryRuntimeTransfer | None,
) -> None:
    if runtime is not None:
        with suppress(BaseException):
            runtime.recall_owner.revoke()
        with suppress(BaseException):
            runtime.observe_owner.revoke()
    elif memory is not None:
        with suppress(BaseException):
            memory.revoke_before_runtime_transfer()


def _launch_failure_state_after_observation(
    *,
    memory_mode: str,
    observation: SequentialMemoryObservationResult,
) -> str:
    if memory_mode == "disabled":
        return "failed" if observation.coordination_state == "disabled" else "unavailable"
    if memory_mode != "bound":
        return "unavailable"
    if observation.coordination_state == "recorded" and observation.observation_lane_state in {
        "succeeded",
        "failed",
        "outcome_unknown",
    }:
        return "failed"
    if observation.coordination_state == "outcome_unknown":
        return "outcome_unknown"
    return "unavailable"


def _now() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__: tuple[str, ...] = ()
