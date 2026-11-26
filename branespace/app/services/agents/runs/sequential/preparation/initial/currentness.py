"""Exact pre-lifecycle currentness and transient composition for ADR-123."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    sequential_run_computer_resource_matches_profile,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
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
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialBoundMemoryInitialOwner,
    SequentialBoundMemoryRunCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _SequentialConsumptionAuthorityDrift,
    _SequentialRunConsumptionAuthoritySnapshot,
)
from branespace.app.services.agents.runs.sequential.preparation.session.consumption_authority import (
    _seal_sequential_run_consumption_authority,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionCustody,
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
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunConsumedChallengeClaim,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)

_INITIAL_CURRENTNESS_GUARD = object()
_CONSUMED_LIVE_GUARD = object()
_INITIAL_CURRENTNESS_UNAVAILABLE = "initial sequential Run currentness unavailable."


@dataclass(frozen=True, slots=True)
class SequentialRunInitialCurrentnessResult:
    state: str
    invalidation_code: SequentialRunSupervisedChallengeInvalidationCode | None = None

    def __post_init__(self) -> None:
        if self.state not in {"current", "drift", "unavailable"}:
            raise ValueError("initial Run currentness state is invalid.")
        if (self.state == "drift") != (self.invalidation_code is not None):
            raise ValueError("initial Run currentness drift code is invalid.")


CURRENT_INITIAL_RUN = SequentialRunInitialCurrentnessResult("current")
UNAVAILABLE_INITIAL_RUN = SequentialRunInitialCurrentnessResult("unavailable")


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialRunLiveComposition:
    app_home: Path
    source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False)
    runtime_scope: PluginRuntimeOperationScope = field(repr=False)
    initiator: AgentRunInitiator = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    authority_scope: SequentialAgentRunAuthorityScope = field(repr=False)
    prepare_result: SequentialRunPrepareResult = field(repr=False)
    request: AgentRunRequest = field(repr=False)
    worker_settings: AgentRunSequentialWorkerSettings = field(repr=False)
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    computer_binding: object = field(repr=False)
    computer_policy: SequentialRunComputerPolicy = field(repr=False)
    computer_limits: SequentialRunComputerLimits = field(repr=False)
    agent_settings_currentness: _SequentialAgentSettingsCurrentnessCustody = field(repr=False)
    model: SequentialBoundModelEffectCustody = field(repr=False)
    image_generation: PreparedSequentialNativeTool | None = field(repr=False)
    web_search: PreparedSequentialNativeTool | None = field(repr=False)
    computer_currentness: SequentialComputerCurrentnessProof = field(repr=False)
    memory_owner: SequentialBoundMemoryInitialOwner | None = field(repr=False)


class SequentialRunConsumedLiveCustody:
    """Strict-readback composition awaiting the one worker-launch claim."""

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
        session: InitializedSequentialAgentSessionCustody,
        memory: SequentialBoundMemoryRunCustody | None,
    ) -> None:
        if _guard is not _CONSUMED_LIVE_GUARD:
            raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
        self._composition = composition
        self._consumed_claim = consumed_claim
        self._session = session
        self._memory = memory
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False

    def _claim_for_worker_launch(
        self,
    ) -> tuple[
        _SequentialRunLiveComposition,
        SequentialRunConsumedChallengeClaim,
        object,
        SequentialBoundMemoryRunCustody | None,
    ]:
        with plugin_runtime_callback_gate(), self._lock:
            if get_ident() != self._owner_thread_id or self._claimed:
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            session_claim = self._session.claim_for_worker_launch()
            self._claimed = True
            return (
                self._composition,
                self._consumed_claim,
                session_claim,
                self._memory,
            )

    def _revoke_before_worker_launch(self) -> None:
        """Freeze transferred Memory if the final result handoff is uncertain."""

        with plugin_runtime_callback_gate(), self._lock:
            if self._claimed:
                return
            self._claimed = True
            memory = self._memory
        if memory is not None:
            memory.revoke_before_runtime_transfer()

    def __copy__(self) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential consumed live custody token=redacted>"


class _SequentialAgentSettingsCurrentnessCustody:
    """Selected-store proof for the exact settings document sealed into a binding."""

    __slots__ = ("_provider", "_history", "_owner_thread_id", "_worker_settings")

    def __init__(
        self,
        *,
        app_home: Path,
        runtime_snapshot: PluginRuntimeLoadingResult,
        worker_settings: AgentRunSequentialWorkerSettings,
    ) -> None:
        self._provider = runtime_storage_provider(app_home, runtime_snapshot)
        self._history = runtime_snapshot._publication_metadata.history
        self._worker_settings = worker_settings
        self._owner_thread_id = get_ident()

    def inspect(
        self,
        *,
        binding: SequentialAgentRunBinding,
        worker_settings: AgentRunSequentialWorkerSettings,
        storage_session,
        transaction_scope=None,
    ) -> SequentialExecutionCurrentnessState:
        if (
            get_ident() != self._owner_thread_id
            or type(binding) is not SequentialAgentRunBinding
            or worker_settings is not self._worker_settings
        ):
            return SequentialExecutionCurrentnessState.DENIED
        expected = self._worker_settings.payload
        if (
            expected["plugin_id"] != binding.payload["agent_provider_plugin_id"]
            or expected["manifest_digest"] != binding.payload["agent_manifest_digest"]
            or expected["revision"] != binding.payload["agent_settings_revision"]
        ):
            return SequentialExecutionCurrentnessState.DENIED
        try:
            session = storage_session
            if transaction_scope is None:
                session.require_coherent_read()
            else:
                session.require_participants(transaction_scope)
            session.history.require_current(self._history, scope=transaction_scope)
            current = session.settings.get(plugin_id=expected["plugin_id"])
        except Exception:
            return SequentialExecutionCurrentnessState.UNAVAILABLE
        if expected["revision"] is None:
            return (
                SequentialExecutionCurrentnessState.READY
                if current is None and not expected["settings"]
                else SequentialExecutionCurrentnessState.DENIED
            )
        if current is None:
            return SequentialExecutionCurrentnessState.DENIED
        return (
            SequentialExecutionCurrentnessState.READY
            if (
                current.plugin_id == expected["plugin_id"]
                and current.plugin_version == expected["plugin_version"]
                and current.manifest_digest == expected["manifest_digest"]
                and current.revision == expected["revision"]
                and current.settings == expected["settings"]
            )
            else SequentialExecutionCurrentnessState.DENIED
        )


class SequentialRunInitialCurrentnessCustody:
    """Thread-affine exact live composition checked immediately before Job."""

    __slots__ = (
        "_composition",
        "_lock",
        "_mounted_loading_result",
        "_owner_thread_id",
        "_state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        composition: _SequentialRunLiveComposition,
    ) -> None:
        if _guard is not _INITIAL_CURRENTNESS_GUARD:
            raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
        self._composition = composition
        self._mounted_loading_result = composition.mounted_runtime.loading_result
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        self._require_thread()
        return self._composition.prepare_result

    @property
    def binding(self) -> SequentialAgentRunBinding:
        self._require_thread()
        return self._composition.binding

    @property
    def authority_scope(self) -> SequentialAgentRunAuthorityScope:
        self._require_thread()
        return self._composition.authority_scope

    @property
    def initiator(self) -> AgentRunInitiator:
        self._require_thread()
        return self._composition.initiator

    @property
    def memory_owner(self) -> SequentialBoundMemoryInitialOwner | None:
        self._require_thread()
        return self._composition.memory_owner

    def _storage_inputs(self, app_home: Path) -> dict:
        """Keep persistence on the runtime publication captured with this owner."""

        self._require_thread()
        if resolve_home(app_home) != self._composition.app_home:
            raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
        runtime = self._mounted_loading_result
        return {
            "storage_provider": runtime_storage_provider(app_home, runtime),
            "expected_history": runtime._publication_metadata.history,
        }

    def _require_exact_initial_inputs(
        self,
        *,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
        computer_policy: SequentialRunComputerPolicy,
        computer_limits: SequentialRunComputerLimits,
    ) -> None:
        """Reject caller-supplied equal-value replacements by object identity."""

        self._require_thread()
        composition = self._composition
        if (
            prepare_result is not composition.prepare_result
            or binding is not composition.binding
            or computer_policy is not composition.computer_policy
            or computer_limits is not composition.computer_limits
        ):
            raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def _worker_settings_for_consumption(
        self,
        *,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
    ) -> AgentRunSequentialWorkerSettings:
        """Return the exact sealed settings object while initial custody is live."""

        self._require_thread()
        with plugin_runtime_callback_gate(), self._lock:
            composition = self._composition
            if (
                self._state != "ready"
                or prepare_result is not composition.prepare_result
                or binding is not composition.binding
            ):
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            return composition.worker_settings

    def _authority_snapshot_for_consumption(
        self,
        *,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
        storage_phase,
    ) -> _SequentialRunConsumptionAuthoritySnapshot:
        """Seal exact mutable Core authority rows for the consumption transaction."""

        self._require_thread()
        with plugin_runtime_callback_gate(), self._lock:
            composition = self._composition
            if (
                self._state != "ready"
                or prepare_result is not composition.prepare_result
                or binding is not composition.binding
            ):
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            sealed = _seal_sequential_run_consumption_authority(
                app_home=composition.app_home,
                prepare_result=composition.prepare_result,
                binding=composition.binding,
                authority_scope=composition.authority_scope,
                model_child=composition.model.child,
                storage_provider=self._mounted_loading_result._publication_metadata.storage_provider,
                memory_owner=composition.memory_owner,
                storage_phase=storage_phase,
            )
            if sealed.history != self._mounted_loading_result._publication_metadata.history:
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            return sealed

    def inspect_and_seal_before_consumption(
        self,
        *,
        challenge: SequentialRunSupervisedChallenge,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
    ) -> tuple[
        SequentialRunInitialCurrentnessResult, _SequentialRunConsumptionAuthoritySnapshot | None
    ]:
        """Resolve the resource, then inspect and seal authority in one owned snapshot."""

        self._require_thread()
        with plugin_runtime_callback_gate(), self._lock:
            composition = self._composition
            if self._state != "ready":
                return _drift(
                    SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                ), None
            try:
                if (
                    challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
                    or prepare_result is not composition.prepare_result
                    or binding is not composition.binding
                ):
                    return UNAVAILABLE_INITIAL_RUN, None
                validate_sequential_run_challenge_prepare_result(
                    challenge,
                    prepare_result=prepare_result,
                )
            except Exception:
                return UNAVAILABLE_INITIAL_RUN, None

            static = _inspect_static_composition(composition, challenge=challenge)
            if static is not CURRENT_INITIAL_RUN:
                return static, None
            if not _runtime_scope_belongs_to_mounted_runtime(
                runtime_scope=composition.runtime_scope,
                mounted_runtime=composition.mounted_runtime,
            ):
                return _drift(
                    SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                ), None

            def inspect_live(storage_phase) -> SequentialRunInitialCurrentnessResult:
                generation = _inspect_generation(composition)
                if generation is not CURRENT_INITIAL_RUN:
                    return generation
                agent = _inspect_sequential_agent_runtime_currentness(
                    app_home=composition.app_home,
                    source_roots=composition.source_roots,
                    mounted_runtime=composition.mounted_runtime,
                    mounted_loading_result=self._mounted_loading_result,
                    binding=composition.binding,
                    recipe=composition.worker_recipe,
                    model_child=composition.model.child,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                )
                classified = _classify_external(
                    agent,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                )
                if classified is not CURRENT_INITIAL_RUN:
                    return classified
                settings_state = composition.agent_settings_currentness.inspect(
                    binding=composition.binding,
                    worker_settings=composition.worker_settings,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                )
                if settings_state is SequentialExecutionCurrentnessState.DENIED:
                    return _drift(
                        SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED
                    )
                if settings_state is not SequentialExecutionCurrentnessState.READY:
                    return UNAVAILABLE_INITIAL_RUN
                model = _inspect_sequential_model_runtime_currentness(
                    app_home=composition.app_home,
                    source_roots=composition.source_roots,
                    binding=composition.binding,
                    child=composition.model.child,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                )
                classified = _classify_external(
                    model,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                )
                if classified is not CURRENT_INITIAL_RUN:
                    return classified
                computer = composition.computer_currentness.inspect_initial_computer_currentness(
                    binding=composition.binding,
                    authority_scope=composition.authority_scope,
                    run_policy=composition.computer_policy,
                    run_limits=composition.computer_limits,
                    host_generation_id=composition.binding.payload["host_generation_id"],
                    storage_phase=storage_phase,
                )
                classified = _classify_external(
                    computer,
                    SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
                )
                if classified is not CURRENT_INITIAL_RUN:
                    return classified
                memory_owner = composition.memory_owner
                if memory_owner is None:
                    return (
                        CURRENT_INITIAL_RUN
                        if composition.binding.payload["memory_mode"] == "disabled"
                        else _drift(
                            SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                        )
                    )
                memory_state = memory_owner.inspect_for_consumption(
                    challenge=challenge,
                    prepare_result=prepare_result,
                    binding=composition.binding,
                    authority_scope=composition.authority_scope,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                )
                if memory_state == "current":
                    return CURRENT_INITIAL_RUN
                if memory_state == "generation_changed":
                    return _drift(
                        SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                    )
                return _drift(
                    SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE
                )

            try:
                generation = _inspect_generation(composition)
                if generation is not CURRENT_INITIAL_RUN:
                    return generation, None
                resource = composition.computer_currentness.inspect_initial_computer_currentness(
                    binding=composition.binding,
                    authority_scope=composition.authority_scope,
                    run_policy=composition.computer_policy,
                    run_limits=composition.computer_limits,
                    host_generation_id=composition.binding.payload["host_generation_id"],
                )
                classified = _classify_external(
                    resource,
                    SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
                )
                if classified is not CURRENT_INITIAL_RUN:
                    return classified, None
                inputs = self._storage_inputs(composition.app_home)
                with (
                    closing(
                        RunStorage(inputs["storage_provider"], inputs["expected_history"])
                    ) as owner,
                    owner.read("sequential.preparation") as phase,
                ):
                    result = composition.runtime_scope._run_while_active(
                        lambda: inspect_live(phase)
                    )
                    if result is CURRENT_INITIAL_RUN:
                        sealed = self._authority_snapshot_for_consumption(
                            prepare_result=prepare_result,
                            binding=binding,
                            storage_phase=phase,
                        )
                if result is CURRENT_INITIAL_RUN:
                    return result, sealed
            except _SequentialConsumptionAuthorityDrift as drift:
                return _drift(drift.invalidation_code), None
            except PluginRuntimeOperationScopeUnavailable:
                return _drift(
                    SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED
                ), None
            except Exception:
                return UNAVAILABLE_INITIAL_RUN, None
            return (
                result
                if type(result) is SequentialRunInitialCurrentnessResult
                else UNAVAILABLE_INITIAL_RUN,
                None,
            )

    def transfer_after_readback(
        self,
        *,
        consumed_claim: SequentialRunConsumedChallengeClaim,
        session: InitializedSequentialAgentSessionCustody,
        memory: SequentialBoundMemoryRunCustody | None,
    ) -> SequentialRunConsumedLiveCustody:
        """Transfer the exact transient composition after strict consumed readback."""

        self._require_thread()
        with plugin_runtime_callback_gate(), self._lock:
            composition = self._composition
            challenge = consumed_claim.challenge
            if (
                self._state != "ready"
                or consumed_claim.prepare_result is not composition.prepare_result
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or type(session) is not InitializedSequentialAgentSessionCustody
                or (
                    composition.binding.payload["memory_mode"] == "bound"
                    and type(memory) is not SequentialBoundMemoryRunCustody
                )
                or (composition.binding.payload["memory_mode"] == "disabled" and memory is not None)
            ):
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            session._require_exact_consumed_challenge(
                challenge=challenge,
                binding=composition.binding,
                authority_scope=composition.authority_scope,
            )
            worker_plan = AgentRunSequentialComputerPlan(
                {
                    **composition.computer_plan.payload,
                    "delegation_expires_at": (session._delegation_expires_at_for_worker_plan()),
                }
            )
            composition = replace(composition, computer_plan=worker_plan)
            self._state = "transferred"
            return SequentialRunConsumedLiveCustody(
                _guard=_CONSUMED_LIVE_GUARD,
                composition=composition,
                consumed_claim=consumed_claim,
                session=session,
                memory=memory,
            )

    def _revoke_for_live_challenge_registry(self) -> None:
        """Revoke the exact untransferred Memory and computer owners once."""

        with plugin_runtime_callback_gate(), self._lock:
            if self._state in {"revoked", "transferred"}:
                return
            if self._state != "ready":
                raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)
            self._state = "revoking"
            composition = self._composition
        computer_error: Exception | None = None
        try:
            composition.computer._revoke_initial_challenge_preparation()
        except Exception as error:
            computer_error = error
        if composition.memory_owner is not None:
            composition.memory_owner.revoke()
        if computer_error is not None:
            with plugin_runtime_callback_gate(), self._lock:
                self._state = "ready"
            raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE) from None
        with plugin_runtime_callback_gate(), self._lock:
            self._state = "revoked"

    def revoke_memory_owner(self) -> None:
        """Compatibility name for abandoning the complete initial owner."""

        self._revoke_for_live_challenge_registry()

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_INITIAL_CURRENTNESS_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential initial currentness custody token=redacted>"


def _capture_sequential_run_initial_currentness_custody(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    initiator: AgentRunInitiator,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    prepare_result: SequentialRunPrepareResult,
    request: AgentRunRequest,
    worker_settings: AgentRunSequentialWorkerSettings,
    computer_plan: AgentRunSequentialComputerPlan,
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe,
    computer: SequentialRunComputerResourcePreparation,
    model: SequentialBoundModelEffectCustody,
    image_generation: PreparedSequentialNativeTool | None,
    web_search: PreparedSequentialNativeTool | None,
    memory_owner: SequentialBoundMemoryInitialOwner | None,
) -> SequentialRunInitialCurrentnessCustody:
    """Capture exact transient objects; no transport reconstruction is accepted."""

    try:
        home = resolve_home(app_home)
        roots = tuple(root.expanduser().resolve() for root in plugin_source_roots)
        if (
            type(plugin_source_roots) is not tuple
            or not roots
            or len(roots) != len(set(roots))
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not runtime_scope.active
            or type(initiator) is not AgentRunInitiator
            or initiator.command_origin not in {"local.cli", "local.http"}
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(prepare_result) is not SequentialRunPrepareResult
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
            or authority_scope.payload["binding_digest"] != binding.digest
            or authority_scope.payload["plan_commitment"] != prepare_result.plan_commitment
            or resolve_home(model.app_home) != home
            or tuple(root.expanduser().resolve() for root in model.plugin_source_roots) != roots
            or not _prepared_native_tool_matches_binding(
                prepared=image_generation,
                binding_payload=binding.payload.get("image_generation_binding"),
            )
            or not _prepared_native_tool_matches_binding(
                prepared=web_search,
                binding_payload=binding.payload.get("web_search_binding"),
            )
            or (
                binding.payload["memory_mode"] == "bound"
                and type(memory_owner) is not SequentialBoundMemoryInitialOwner
            )
            or (binding.payload["memory_mode"] == "disabled" and memory_owner is not None)
        ):
            raise ValueError
        prepared_resource = computer._prepared_resource_for_currentness()
        computer_currentness = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            prepared_resource=prepared_resource,
            run_resource=computer,
            binding=binding,
            authority_scope=authority_scope,
        )
        settings_currentness = _SequentialAgentSettingsCurrentnessCustody(
            app_home=home,
            runtime_snapshot=mounted_runtime.loading_result,
            worker_settings=worker_settings,
        )
        composition = _SequentialRunLiveComposition(
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            request=request,
            worker_settings=worker_settings,
            computer_plan=computer_plan,
            worker_recipe=worker_recipe,
            computer=computer,
            computer_binding=computer.binding,
            computer_policy=computer.policy,
            computer_limits=computer.limits,
            agent_settings_currentness=settings_currentness,
            model=model,
            image_generation=image_generation,
            web_search=web_search,
            computer_currentness=computer_currentness,
            memory_owner=memory_owner,
        )
        if _inspect_static_composition(composition, challenge=None) is not CURRENT_INITIAL_RUN:
            raise ValueError
        if _inspect_generation(composition) is not CURRENT_INITIAL_RUN:
            raise ValueError
        return SequentialRunInitialCurrentnessCustody(
            _guard=_INITIAL_CURRENTNESS_GUARD,
            composition=composition,
        )
    except Exception:
        if memory_owner is not None:
            memory_owner.revoke()
        raise RuntimeError(_INITIAL_CURRENTNESS_UNAVAILABLE) from None


def _prepared_native_tool_matches_binding(
    *,
    prepared: PreparedSequentialNativeTool | None,
    binding_payload: object,
) -> bool:
    if binding_payload is None:
        return prepared is None
    return (
        type(prepared) is PreparedSequentialNativeTool
        and prepared.binding.payload == binding_payload
        and prepared.binding.payload["authority_scope_schema_id"]
        == prepared.authority_scope.schema_id
        and prepared.binding.payload["authority_scope_digest"] == prepared.authority_scope.digest
    )


def _inspect_static_composition(
    composition: _SequentialRunLiveComposition,
    *,
    challenge: SequentialRunSupervisedChallenge | None,
) -> SequentialRunInitialCurrentnessResult:
    binding = composition.binding
    bound = binding.payload
    plan = composition.prepare_result.plan.payload
    computer = composition.computer
    policy = composition.computer_policy.payload
    worker = composition.worker_settings.payload
    computer_plan = composition.computer_plan.payload
    model_scope = composition.model.child.authority_scope.payload
    try:
        if plan["host_generation_id"] != bound["host_generation_id"]:
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED)
        if (
            plan["agent_binding_digest"] != binding.digest
            or plan["agent_provider_id"] != bound["agent_provider_id"]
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
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED)
        if (
            plan["computer_binding_digest"] != binding.computer_binding_digest
            or computer.binding != composition.computer_binding
            or composition.computer_binding != bound["computer_binding"]
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED)
        if (
            computer.policy is not composition.computer_policy
            or plan["policy_digest"] != composition.computer_policy.digest
            or bound["computer_binding"]["policy_digest"] != composition.computer_policy.digest
            or policy["computer_allowance"] != plan["computer_allowance"]
            or policy["delegation_lifetime_seconds"] != plan["delegation_lifetime_seconds"]
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.POLICY_CHANGED)
        if (
            computer.limits is not composition.computer_limits
            or plan["limits_digest"] != composition.computer_limits.digest
            or bound["computer_binding"]["limits_digest"] != composition.computer_limits.digest
            or policy["limits_digest"] != composition.computer_limits.digest
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.LIMITS_CHANGED)
        if not sequential_run_computer_resource_matches_profile(
            computer,
            binding=bound["computer_binding"],
            policy=composition.computer_policy,
            limits=composition.computer_limits,
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED)
        if (
            tuple(plan["computer_predicates"]) != tuple(computer_plan["approved_predicates"])
            or plan["computer_cwd"] != computer_plan["approved_cwd"]
            or len(plan["computer_predicates"]) != policy["predicate_count"]
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.PREDICATE_CHANGED)
        if challenge is not None and (
            challenge.payload["host_generation_id"] != plan["host_generation_id"]
            or challenge.payload["agent_binding_digest"] != plan["agent_binding_digest"]
            or challenge.payload["computer_binding_digest"] != plan["computer_binding_digest"]
            or challenge.payload["policy_digest"] != plan["policy_digest"]
            or challenge.payload["limits_digest"] != plan["limits_digest"]
            or challenge.payload["predicate_count"] != len(plan["computer_predicates"])
        ):
            return UNAVAILABLE_INITIAL_RUN
    except Exception:
        return UNAVAILABLE_INITIAL_RUN
    return CURRENT_INITIAL_RUN


def _inspect_generation(
    composition: _SequentialRunLiveComposition,
) -> SequentialRunInitialCurrentnessResult:
    try:
        loading = _sequential_exact_host_loading_result(
            mounted_runtime=composition.mounted_runtime,
            app_home=composition.app_home,
            source_roots=composition.source_roots,
        )
        if (
            type(loading) is not PluginRuntimeLoadingResult
            or loading is not composition.mounted_runtime.loading_result
            or composition.mounted_runtime.computer_resources.host_generation_id
            != composition.binding.payload["host_generation_id"]
        ):
            return _drift(SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED)
    except Exception:
        return UNAVAILABLE_INITIAL_RUN
    return CURRENT_INITIAL_RUN


def _classify_external(
    result: object,
    code: SequentialRunSupervisedChallengeInvalidationCode,
) -> SequentialRunInitialCurrentnessResult:
    if result is SEQUENTIAL_EXECUTION_CURRENT:
        return CURRENT_INITIAL_RUN
    state = getattr(result, "state", None)
    if state is SequentialExecutionCurrentnessState.DENIED:
        return _drift(code)
    return UNAVAILABLE_INITIAL_RUN


def _drift(
    code: SequentialRunSupervisedChallengeInvalidationCode,
) -> SequentialRunInitialCurrentnessResult:
    return SequentialRunInitialCurrentnessResult("drift", code)


__all__: tuple[str, ...] = ()
