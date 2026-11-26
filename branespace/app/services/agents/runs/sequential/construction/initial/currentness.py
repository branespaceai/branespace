from __future__ import annotations

from contextlib import ExitStack, closing
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    sequential_run_computer_resource_matches_profile,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _revalidate_sequential_response_construction_preflight,
    _SequentialResponseConstructionPreflightEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialComputerCurrentnessProof,
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SequentialExecutionCurrentnessState,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    _runtime_scope_belongs_to_mounted_runtime,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.runtime import (
    _inspect_sequential_agent_runtime_currentness,
    _inspect_sequential_model_runtime_currentness,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    _SequentialAgentSettingsCurrentnessCustody as _SequentialAgentSettingsCurrentness,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeOperationScope,
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.models.inference.bound_invocations import (
    _PresealedModelInferenceChild,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_host_roles import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
    agent_run_sequential_response_construction_host_role_revision,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
)

from .memory_owner import (
    _exact_v2_memory_join,
)

_CURRENTNESS_GUARD = object()
_CURRENTNESS_UNAVAILABLE = "selected v2 initial Run currentness is unavailable."


class SequentialRunResponseConstructionInitialCurrentnessUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class SequentialRunResponseConstructionInitialCurrentnessResult:
    state: str
    invalidation_code: (
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode | None
    ) = None

    def __post_init__(self) -> None:
        if self.state not in {"current", "drift", "unavailable"}:
            raise ValueError("selected v2 initial currentness state is invalid.")
        if (self.state == "drift") != (self.invalidation_code is not None):
            raise ValueError("selected v2 initial currentness drift code is invalid.")


CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN = (
    SequentialRunResponseConstructionInitialCurrentnessResult("current")
)
UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN = (
    SequentialRunResponseConstructionInitialCurrentnessResult("unavailable")
)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialResponseConstructionLiveComposition:
    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False)
    runtime_scope: PluginRuntimeOperationScope = field(repr=False)
    initiator: AgentRunInitiator = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    authority_scope: SequentialAgentRunAuthorityScope = field(repr=False)
    prepare_result: SequentialRunResponseConstructionPrepareResult = field(repr=False)
    preflight: _SequentialResponseConstructionPreflightEvidence = field(repr=False)
    request: AgentRunRequest = field(repr=False)
    worker_settings: AgentRunSequentialWorkerSettings = field(repr=False)
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    computer_binding: object = field(repr=False)
    computer_policy: SequentialRunComputerPolicy = field(repr=False)
    computer_limits: SequentialRunComputerLimits = field(repr=False)
    settings_currentness: _SequentialAgentSettingsCurrentness = field(repr=False)
    model: SequentialBoundModelEffectCustody = field(repr=False)
    computer_currentness: SequentialComputerCurrentnessProof = field(repr=False)


class SequentialRunResponseConstructionInitialCurrentnessCustody:
    __slots__ = (
        "_composition",
        "_lock",
        "_mounted_loading_result",
        "_owner_thread_id",
        "_prepared_owner_claimed",
        "_resource_quarantined",
        "_state",
        "_transferred_cleanup_delegate",
    )

    def __init__(
        self,
        *,
        _guard: object,
        composition: _SequentialResponseConstructionLiveComposition,
    ) -> None:
        if (
            _guard is not _CURRENTNESS_GUARD
            or type(composition) is not _SequentialResponseConstructionLiveComposition
        ):
            del _guard, composition
            raise TypeError(_CURRENTNESS_UNAVAILABLE) from None
        self._composition = composition
        self._mounted_loading_result = composition.mounted_runtime.loading_result
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._prepared_owner_claimed = False
        self._resource_quarantined = False
        self._state = "ready"
        self._transferred_cleanup_delegate = None

    @property
    def prepare_result(self) -> SequentialRunResponseConstructionPrepareResult:
        result = _prepare_result_attempt(self)
        del self
        if result is None:
            raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
                _CURRENTNESS_UNAVAILABLE
            ) from None
        return result

    def _storage_inputs(self, app_home: Path) -> dict:
        """Retain the publication's persistence throughout the selected v2 operation."""

        if (
            get_ident() != self._owner_thread_id
            or resolve_home(app_home) != self._composition.app_home
        ):
            raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
                _CURRENTNESS_UNAVAILABLE
            )
        runtime = self._mounted_loading_result
        return {
            "storage_provider": runtime_storage_provider(app_home, runtime),
            "expected_history": runtime._publication_metadata.history,
        }

    def _require_exact_initial_inputs(
        self,
        *,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
    ) -> None:
        valid = _exact_inputs_attempt(
            self,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        del self, prepare_result, binding, authority_scope, computer_policy, computer_limits
        if not valid:
            raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
                _CURRENTNESS_UNAVAILABLE
            ) from None

    def _claim_for_prepared_owner(self, **values: object) -> bool:
        with plugin_runtime_callback_gate(), self._lock:
            if self._prepared_owner_claimed or not _exact_inputs_attempt(self, **values):
                return False
            self._prepared_owner_claimed = "prepared"
            return True

    def inspect_before_approval(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
    ) -> SequentialRunResponseConstructionInitialCurrentnessResult:
        return _inspect_attempt(
            self,
            challenge=challenge,
            expected_state=SequentialRunSupervisedChallengeState.PREPARED,
        )

    def inspect_before_consumption(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        storage_phase: RunStoragePhase | None = None,
        resolver_cursor=None,
    ) -> SequentialRunResponseConstructionInitialCurrentnessResult:
        return _inspect_attempt(
            self,
            challenge=challenge,
            expected_state=SequentialRunSupervisedChallengeState.APPROVED,
            storage_phase=storage_phase,
            resolver_cursor=resolver_cursor,
        )

    def prepare_computer_for_consumption(self, *, challenge):
        """Resolve the resource; the consumption writer owns metadata admission."""
        try:
            with plugin_runtime_callback_gate(), self._lock:
                if (
                    get_ident() != self._owner_thread_id
                    or self._state != "ready"
                    or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
                    or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
                ):
                    return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
                validate_sequential_run_response_construction_challenge_prepare_result(
                    challenge,
                    prepare_result=self._composition.prepare_result,
                )
                generation = _inspect_generation(self._composition, self._mounted_loading_result)
                if generation is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
                    return generation
                return _inspect_resource_preparation(self._composition)
        except Exception:
            return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN

    def _transfer_after_consumed_readback(self, **values: object):
        from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
            _transfer_consumed_live_attempt,
        )

        result = _transfer_consumed_live_attempt(self, **values)
        del self, values
        if result is None:
            raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
                _CURRENTNESS_UNAVAILABLE
            ) from None
        return result

    def _revoke_for_live_challenge_registry(self) -> None:
        from .challenge_memory import (
            _revoke_initial_currentness_attempt,
        )

        failed = _revoke_initial_currentness_attempt(self)
        del self
        if failed:
            raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
                _CURRENTNESS_UNAVAILABLE
            ) from None

    def __copy__(self) -> NoReturn:
        del self
        raise TypeError(_CURRENTNESS_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        del self, _memo
        raise TypeError(_CURRENTNESS_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        del self
        raise TypeError(_CURRENTNESS_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        del self, _protocol
        raise TypeError(_CURRENTNESS_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<selected v2 initial Run currentness token=redacted>"


def _capture_sequential_run_response_construction_initial_currentness_custody(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    preflight: _SequentialResponseConstructionPreflightEvidence,
    request: AgentRunRequest,
    worker_settings: AgentRunSequentialWorkerSettings,
    computer_plan: AgentRunSequentialComputerPlan,
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe,
    computer: SequentialRunComputerResourcePreparation,
    model: SequentialBoundModelEffectCustody,
) -> SequentialRunResponseConstructionInitialCurrentnessCustody:
    result = _capture_attempt(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        runtime_scope=runtime_scope,
        initiator=initiator,
        binding=binding,
        authority_scope=authority_scope,
        prepare_result=prepare_result,
        preflight=preflight,
        request=request,
        worker_settings=worker_settings,
        computer_plan=computer_plan,
        worker_recipe=worker_recipe,
        computer=computer,
        model=model,
    )
    del (
        app_home,
        plugin_source_roots,
        mounted_runtime,
        runtime_scope,
        initiator,
        binding,
        authority_scope,
        prepare_result,
        preflight,
        request,
        worker_settings,
        computer_plan,
        worker_recipe,
        computer,
        model,
    )
    if result is None:
        raise SequentialRunResponseConstructionInitialCurrentnessUnavailableError(
            _CURRENTNESS_UNAVAILABLE
        ) from None
    return result


def _capture_attempt(
    **values: object,
) -> SequentialRunResponseConstructionInitialCurrentnessCustody | None:
    try:
        app_home = values["app_home"]
        roots_value = values["plugin_source_roots"]
        home = resolve_home(app_home)  # type: ignore[arg-type]
        if type(roots_value) is not tuple:
            raise ValueError
        roots = tuple(root.expanduser().resolve() for root in roots_value)
        mounted_runtime = values["mounted_runtime"]
        runtime_scope = values["runtime_scope"]
        initiator = values["initiator"]
        binding = values["binding"]
        authority_scope = values["authority_scope"]
        prepare_result = values["prepare_result"]
        preflight = values["preflight"]
        request = values["request"]
        worker_settings = values["worker_settings"]
        computer_plan = values["computer_plan"]
        worker_recipe = values["worker_recipe"]
        computer = values["computer"]
        model = values["model"]
        if (
            not roots
            or len(roots) != len(set(roots))
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not runtime_scope.active
            or type(initiator) is not AgentRunInitiator
            or initiator.command_origin not in {"local.cli", "local.http"}
            or type(binding) is not SequentialAgentRunBinding
            or binding.payload["memory_mode"] not in {"disabled", "bound"}
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(preflight) is not _SequentialResponseConstructionPreflightEvidence
            or type(request) is not AgentRunRequest
            or type(worker_settings) is not AgentRunSequentialWorkerSettings
            or type(computer_plan) is not AgentRunSequentialComputerPlan
            or type(worker_recipe) is not AgentRunSequentialWorkerLaunchRecipe
            or type(computer) is not SequentialRunComputerResourcePreparation
            or type(model) is not SequentialBoundModelEffectCustody
            or type(model.child) is not _PresealedModelInferenceChild
            or request.payload != prepare_result.plan.payload["request"]
            or computer._challenge_token_for_currentness()
            != prepare_result.challenge_packet.challenge_token.to_transport_value()
            or resolve_home(model.app_home) != home
            or tuple(root.expanduser().resolve() for root in model.plugin_source_roots) != roots
        ):
            raise ValueError
        settings = _SequentialAgentSettingsCurrentness(
            app_home=home,
            runtime_snapshot=mounted_runtime.loading_result,
            worker_settings=worker_settings,
        )
        computer_currentness = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=binding,
            authority_scope=authority_scope,
        )
        composition = _SequentialResponseConstructionLiveComposition(
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            preflight=preflight,
            request=request,
            worker_settings=worker_settings,
            computer_plan=computer_plan,
            worker_recipe=worker_recipe,
            computer=computer,
            computer_binding=computer.binding,
            computer_policy=computer.policy,
            computer_limits=computer.limits,
            settings_currentness=settings,
            model=model,
            computer_currentness=computer_currentness,
        )
        custody = SequentialRunResponseConstructionInitialCurrentnessCustody(
            _guard=_CURRENTNESS_GUARD,
            composition=composition,
        )
        if _inspect_without_challenge(custody) is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            raise ValueError
        return custody
    except Exception:
        return None


def _inspect_without_challenge(
    custody: SequentialRunResponseConstructionInitialCurrentnessCustody,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    if get_ident() != custody._owner_thread_id:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    with plugin_runtime_callback_gate(), custody._lock:
        if custody._state != "ready":
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
            )
        return _inspect_composition(custody, challenge=None)


def _inspect_attempt(
    custody: object,
    *,
    challenge: object,
    expected_state: SequentialRunSupervisedChallengeState,
    storage_phase=None,
    resolver_cursor=None,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    if (
        type(custody) is not SequentialRunResponseConstructionInitialCurrentnessCustody
        or get_ident() != custody._owner_thread_id
        or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
    ):
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    with plugin_runtime_callback_gate(), custody._lock:
        if custody._state != "ready":
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
            )
        try:
            if storage_phase is not None:
                if type(storage_phase) is not RunStoragePhase:
                    return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
                storage_phase.require()
                inputs = custody._storage_inputs(custody._composition.app_home)
                if (
                    storage_phase.owner.provider is not inputs["storage_provider"]
                    or storage_phase.owner.history != inputs["expected_history"]
                ):
                    return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
                if resolver_cursor is None:
                    return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
                changes = storage_phase.session.preparation_changes.read(
                    cursor=resolver_cursor,
                    scope=storage_phase.scope,
                )
                # Full namespace resolution happened outside this writer. A
                # publication during that callback must not escape its fence.
                if changes.invalidate_all or any(
                    kind == "plugin_runtime" for kind, _ in changes.changed_keys
                ):
                    return _drift(
                        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                    )
                computer_plugin = custody._composition.binding.computer_binding[
                    "provider_plugin_id"
                ]
                if changes.affects((("plugin", computer_plugin),)):
                    return _drift(
                        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
                    )
            if challenge.state is not expected_state:
                return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
            validate_sequential_run_response_construction_challenge_prepare_result(
                challenge,
                prepare_result=custody._composition.prepare_result,
            )
        except Exception:
            return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
        return _inspect_composition(custody, challenge=challenge, storage_phase=storage_phase)


def _inspect_composition(
    custody: SequentialRunResponseConstructionInitialCurrentnessCustody,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None,
    storage_phase=None,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    composition = custody._composition
    construction = _inspect_construction(composition, challenge=challenge)
    if construction is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
        return construction
    ordinary = _inspect_ordinary_static(composition)
    if ordinary is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
        return ordinary
    if not _runtime_scope_belongs_to_mounted_runtime(
        runtime_scope=composition.runtime_scope,
        mounted_runtime=composition.mounted_runtime,
    ):
        return _drift(
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
        )

    def inspect_live(storage_phase) -> SequentialRunResponseConstructionInitialCurrentnessResult:
        storage_inputs = {
            "storage_session": storage_phase.session,
            "transaction_scope": storage_phase.scope,
        }
        generation = _inspect_generation(composition, custody._mounted_loading_result)
        if generation is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            return generation
        agent = _inspect_sequential_agent_runtime_currentness(
            app_home=composition.app_home,
            source_roots=composition.source_roots,
            mounted_runtime=composition.mounted_runtime,
            mounted_loading_result=custody._mounted_loading_result,
            binding=composition.binding,
            recipe=composition.worker_recipe,
            model_child=composition.model.child,
            **storage_inputs,
        )
        classified = _classify_external(
            agent,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
        )
        if classified is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            return classified
        settings = composition.settings_currentness.inspect(
            binding=composition.binding,
            worker_settings=composition.worker_settings,
            **storage_inputs,
        )
        if settings is SequentialExecutionCurrentnessState.DENIED:
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
            )
        if settings is not SequentialExecutionCurrentnessState.READY:
            return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
        model = _inspect_sequential_model_runtime_currentness(
            app_home=composition.app_home,
            source_roots=composition.source_roots,
            binding=composition.binding,
            child=composition.model.child,
            **storage_inputs,
        )
        classified = _classify_external(
            model,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
        )
        if classified is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            return classified
        computer = composition.computer_currentness.inspect_initial_computer_currentness(
            binding=composition.binding,
            authority_scope=composition.authority_scope,
            run_policy=composition.computer_policy,
            run_limits=composition.computer_limits,
            host_generation_id=composition.binding.payload["host_generation_id"],
            storage_phase=storage_phase,
        )
        return _classify_external(
            computer,
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
        )

    try:
        with ExitStack() as owned:
            if storage_phase is None:
                # Resource callbacks run before the coherent metadata observation.
                classified = _inspect_resource_preparation(composition)
                if classified is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
                    return classified
                inputs = custody._storage_inputs(composition.app_home)
                owner = owned.enter_context(
                    closing(
                        RunStorage(
                            inputs["storage_provider"],
                            inputs["expected_history"],
                        )
                    )
                )
                storage_phase = owned.enter_context(owner.read("response_construction.preparation"))
            result = composition.runtime_scope._run_while_active(
                lambda: inspect_live(storage_phase)
            )
    except PluginRuntimeOperationScopeUnavailable:
        return _drift(
            SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
        )
    except Exception:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    return (
        result
        if type(result) is SequentialRunResponseConstructionInitialCurrentnessResult
        else UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    )


def _inspect_resource_preparation(composition):
    resource = composition.computer_currentness.inspect_initial_computer_currentness(
        binding=composition.binding,
        authority_scope=composition.authority_scope,
        run_policy=composition.computer_policy,
        run_limits=composition.computer_limits,
        host_generation_id=composition.binding.payload["host_generation_id"],
    )
    return _classify_external(
        resource,
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
    )


def _inspect_construction(
    composition: _SequentialResponseConstructionLiveComposition,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    try:
        plan = composition.prepare_result.plan.payload
        preflight = composition.preflight
        fence = preflight._runtime_fence
        expected_scope = sequential_agent_run_authority_scope(
            initiator=composition.initiator,
            binding=composition.binding,
            plan_commitment=composition.prepare_result.plan_commitment,
        )
        if (
            preflight.command_origin != composition.initiator.command_origin
            or plan["command_origin"] != preflight.command_origin
            or plan["authority_scope"] != f"app_home:{composition.app_home}"
            or plan["agent_binding_digest"] != composition.binding.digest
            or composition.authority_scope != expected_scope
            or composition.authority_scope.digest != expected_scope.digest
            or plan["response_construction"] != preflight.display.payload
            or plan["response_construction_display_digest"] != preflight.display_digest
            or composition.prepare_result.challenge_packet.prepare_request.payload[
                "response_construction_selection"
            ]
            != preflight.display.payload["selection"]
            or fence.mounted_runtime is not composition.mounted_runtime
            or fence.runtime_snapshot is not composition.mounted_runtime.loading_result
            or fence.app_home != composition.app_home
            or fence.source_roots != composition.source_roots
            or agent_run_sequential_response_construction_host_role_revision()
            != AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
            or plan["host_generation_id"] != composition.binding.payload["host_generation_id"]
            or composition.mounted_runtime.computer_resources.host_generation_id
            != plan["host_generation_id"]
            or (
                challenge is not None
                and (
                    challenge.payload["response_construction"] != preflight.display.payload
                    or challenge.payload["response_construction_display_digest"]
                    != preflight.display_digest
                )
            )
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
            )
        reason = _revalidate_sequential_response_construction_preflight(preflight)
    except Exception:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    if reason is ConstructionAdmissionReason.CURRENT:
        return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN
    if reason is ConstructionAdmissionReason.UNAVAILABLE:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    return _drift(
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.RESPONSE_CONSTRUCTION_CHANGED
    )


def _inspect_ordinary_static(
    composition: _SequentialResponseConstructionLiveComposition,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    bound = composition.binding.payload
    plan = composition.prepare_result.plan.payload
    policy = composition.computer_policy.payload
    worker = composition.worker_settings.payload
    computer_plan = composition.computer_plan.payload
    model_scope = composition.model.child.authority_scope.payload
    try:
        if (
            plan["agent_provider_id"] != bound["agent_provider_id"]
            or plan["agent_provider_plugin_id"] != bound["agent_provider_plugin_id"]
            or plan["agent_runtime_artifact_revision"] != bound["agent_runtime_artifact_revision"]
            or composition.worker_recipe.provider_id != bound["agent_provider_id"]
            or composition.worker_recipe.provider_plugin_id != bound["agent_provider_plugin_id"]
            or worker["plugin_id"] != bound["agent_provider_plugin_id"]
            or worker["manifest_digest"] != bound["agent_manifest_digest"]
            or worker["revision"] != bound["agent_settings_revision"]
            or plan["model_provider_class"] != model_scope["provider"]["provider_class"]
            or plan["model_data_egress_class"] != model_scope["data_egress"]["class"]
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
            )
        if (
            plan["computer_binding_digest"] != composition.binding.computer_binding_digest
            or composition.computer.binding != composition.computer_binding
            or composition.computer_binding != bound["computer_binding"]
            or computer_plan["safe_resource_descriptor"]
            != composition.computer._prepared_resource_for_currentness().mounted_resource.descriptor.payload
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
            )
        if (
            composition.computer.policy is not composition.computer_policy
            or plan["policy_digest"] != composition.computer_policy.digest
            or bound["computer_binding"]["policy_digest"] != composition.computer_policy.digest
            or policy["computer_allowance"] != plan["computer_allowance"]
            or policy["delegation_lifetime_seconds"] != plan["delegation_lifetime_seconds"]
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.POLICY_CHANGED
            )
        if (
            composition.computer.limits is not composition.computer_limits
            or plan["limits_digest"] != composition.computer_limits.digest
            or bound["computer_binding"]["limits_digest"] != composition.computer_limits.digest
            or policy["limits_digest"] != composition.computer_limits.digest
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.LIMITS_CHANGED
            )
        if not sequential_run_computer_resource_matches_profile(
            composition.computer,
            binding=bound["computer_binding"],
            policy=composition.computer_policy,
            limits=composition.computer_limits,
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED
            )
        if (
            tuple(plan["computer_predicates"]) != tuple(computer_plan["approved_predicates"])
            or plan["computer_cwd"] != computer_plan["approved_cwd"]
            or len(plan["computer_predicates"]) != policy["predicate_count"]
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PREDICATE_CHANGED
            )
        if not _exact_v2_memory_join(
            prepare_result=composition.prepare_result,
            binding=composition.binding,
            authority_scope=composition.authority_scope,
        ):
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
            )
    except Exception:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN


def _inspect_generation(
    composition: _SequentialResponseConstructionLiveComposition,
    mounted_loading_result: PluginRuntimeLoadingResult,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    try:
        loading = _sequential_exact_host_loading_result(
            mounted_runtime=composition.mounted_runtime,
            app_home=composition.app_home,
            source_roots=composition.source_roots,
        )
        if type(loading) is not PluginRuntimeLoadingResult or loading is not mounted_loading_result:
            return _drift(
                SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.GENERATION_CHANGED
            )
    except Exception:
        return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN
    return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN


def _classify_external(
    result: object,
    code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    if result is SEQUENTIAL_EXECUTION_CURRENT:
        return CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN
    if getattr(result, "state", None) is SequentialExecutionCurrentnessState.DENIED:
        return _drift(code)
    return UNAVAILABLE_RESPONSE_CONSTRUCTION_INITIAL_RUN


def _exact_inputs_attempt(custody: object, **values: object) -> bool:
    try:
        composition = custody._composition  # type: ignore[attr-defined]
        return (
            type(custody) is SequentialRunResponseConstructionInitialCurrentnessCustody
            and get_ident() == custody._owner_thread_id  # type: ignore[attr-defined]
            and custody._state == "ready"  # type: ignore[attr-defined]
            and (
                "app_home" not in values or resolve_home(values["app_home"]) == composition.app_home
            )
            and values["prepare_result"] is composition.prepare_result
            and values["binding"] is composition.binding
            and values["authority_scope"] is composition.authority_scope
            and values["computer_policy"] is composition.computer_policy
            and values["computer_limits"] is composition.computer_limits
        )
    except Exception:
        return False


def _prepare_result_attempt(
    custody: object,
) -> SequentialRunResponseConstructionPrepareResult | None:
    try:
        if (
            type(custody) is SequentialRunResponseConstructionInitialCurrentnessCustody
            and get_ident() == custody._owner_thread_id
            and custody._state == "ready"
        ):
            return custody._composition.prepare_result
    except Exception:
        pass
    return None


def _drift(
    code: SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
) -> SequentialRunResponseConstructionInitialCurrentnessResult:
    return SequentialRunResponseConstructionInitialCurrentnessResult("drift", code)
