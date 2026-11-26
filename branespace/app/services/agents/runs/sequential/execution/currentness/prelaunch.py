"""Guarded full-composition currentness for an ADR-123 worker launch failure."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import Any, NoReturn

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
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
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, Run

from .computer import (
    SequentialFixtureComputerCurrentnessProof,
)
from .contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
    SequentialExecutionCurrentnessState,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from .currentness import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE_REASON,
    SequentialAgentExecutionCurrentnessUnavailable,
    _canonical_source_roots,
    _exact_external_result,
    _runtime_scope_belongs_to_mounted_runtime,
)
from .durable import (
    SequentialRunLineage,
    _currentness_snapshot,
    _inspect_lifecycle_durable_currentness,
)
from .runtime import (
    _inspect_sequential_agent_runtime_currentness,
    _inspect_sequential_model_runtime_currentness,
)

WORKER_LAUNCH_FAILED_REASON_CODE = "worker_launch_failed"
_ALLOWED_PHASES = frozenset(
    {
        SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
        SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_READBACK,
    }
)


class SequentialAgentPrelaunchFailureCurrentnessCustody:
    """Noncopyable currentness proof that has no worker-generation identity."""

    __slots__ = (
        "_app_home",
        "_storage_provider",
        "_history",
        "_authority_scope",
        "_binding",
        "_computer_currentness",
        "_delegation",
        "_host_generation_id",
        "_job",
        "_lineage",
        "_lock",
        "_memory_currentness",
        "_model_child",
        "_mounted_loading_result",
        "_mounted_runtime",
        "_recipe",
        "_run",
        "_runtime_scope",
        "_source_roots",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        storage_provider,
        expected_history,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime_scope: PluginRuntimeOperationScope,
        mounted_host_generation_id: str,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        recipe: AgentRunSequentialWorkerLaunchRecipe,
        model_child: _PresealedModelInferenceChild,
        memory_currentness: SequentialADR121MemoryPairCurrentness | None,
        computer_currentness: SequentialFixtureComputerCurrentnessProof,
    ) -> None:
        if _guard is not _PRELAUNCH_CURRENTNESS_GUARD:
            raise SequentialAgentExecutionCurrentnessUnavailable(
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE_REASON
            )
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._history = expected_history
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._mounted_loading_result = mounted_runtime.loading_result
        self._runtime_scope = runtime_scope
        self._host_generation_id = mounted_host_generation_id
        self._job = job
        self._run = run
        self._delegation = delegation
        self._binding = binding
        self._authority_scope = authority_scope
        self._lineage = SequentialRunLineage(job, run, delegation, binding, authority_scope)
        self._recipe = recipe
        self._model_child = model_child
        self._memory_currentness = memory_currentness
        self._computer_currentness = computer_currentness
        self._lock = RLock()

    @property
    def host_generation_id(self) -> str:
        return self._host_generation_id

    def inspect_worker_launch_failure_currentness(
        self,
        *,
        phase: SequentialExecutionLifecycleCurrentnessPhase,
        reason_code: str,
        storage_phase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
    ) -> SequentialExecutionCurrentnessResult:
        """Revalidate only the two launch-failure terminal barriers."""

        if (
            type(phase) is not SequentialExecutionLifecycleCurrentnessPhase
            or phase not in _ALLOWED_PHASES
            or type(reason_code) is not str
            or reason_code != WORKER_LAUNCH_FAILED_REASON_CODE
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        try:
            with _currentness_snapshot(
                self._storage_provider, self._history, storage_phase=storage_phase
            ):
                pass
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        with plugin_runtime_callback_gate(), self._lock:
            durable = _inspect_lifecycle_durable_currentness(
                lineage=self._lineage,
                storage_provider=self._storage_provider,
                expected_history=self._history,
                storage_phase=storage_phase,
                captured_job=self._job,
                captured_run=self._run,
                captured_delegation=self._delegation,
                binding=self._binding,
                authority_scope=self._authority_scope,
                phase=phase,
                job=job,
                run=run,
                delegation=delegation,
            )
            return self._inspect_full_composition(
                durable=durable,
                storage_phase=storage_phase,
                run=run,
                delegation=delegation,
            )

    def __copy__(self) -> NoReturn:
        raise TypeError("prelaunch currentness custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("prelaunch currentness custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("prelaunch currentness custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("prelaunch currentness custody is nonserializable.")

    def __repr__(self) -> str:
        return "<sequential agent prelaunch failure currentness custody>"

    def _inspect_full_composition(
        self,
        *,
        durable: SequentialExecutionCurrentnessResult,
        storage_phase,
        run: Run,
        delegation: SequentialRunDelegation,
    ) -> SequentialExecutionCurrentnessResult:
        if not _runtime_scope_belongs_to_mounted_runtime(
            runtime_scope=self._runtime_scope,
            mounted_runtime=self._mounted_runtime,
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED

        def inspect() -> SequentialExecutionCurrentnessResult:
            results = [
                durable,
                _inspect_sequential_agent_runtime_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    mounted_loading_result=self._mounted_loading_result,
                    binding=self._binding,
                    recipe=self._recipe,
                    model_child=self._model_child,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                ),
                _inspect_sequential_model_runtime_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    binding=self._binding,
                    child=self._model_child,
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                ),
                self._inspect_memory_currentness(run_id=run.id, storage_phase=storage_phase),
                self._inspect_computer_currentness(
                    delegation=delegation,
                    run_id=run.id,
                    storage_phase=storage_phase,
                ),
            ]
            if any(type(result) is not SequentialExecutionCurrentnessResult for result in results):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            if any(
                result.state is SequentialExecutionCurrentnessState.DENIED for result in results
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            if any(
                result.state is SequentialExecutionCurrentnessState.UNAVAILABLE
                for result in results
            ):
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
            return SEQUENTIAL_EXECUTION_CURRENT

        try:
            result = self._runtime_scope._run_while_active(inspect)
        except PluginRuntimeOperationScopeUnavailable:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        if type(result) is not SequentialExecutionCurrentnessResult:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        return result

    def _inspect_memory_currentness(
        self,
        *,
        run_id: str,
        storage_phase,
    ) -> SequentialExecutionCurrentnessResult:
        owner = self._memory_currentness
        if owner is None:
            return (
                SEQUENTIAL_EXECUTION_CURRENT
                if self._binding.payload["memory_mode"] == "disabled"
                else SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
            )
        if self._binding.payload["memory_mode"] != "bound":
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        try:
            result = owner.inspect_bound_memory_pair_currentness(
                binding=self._binding,
                authority_scope=self._authority_scope,
                run_id=run_id,
                host_generation_id=self._host_generation_id,
                storage_session=storage_phase.session,
                transaction_scope=storage_phase.scope,
            )
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        return _exact_external_result(result)

    def _inspect_computer_currentness(
        self,
        *,
        delegation: SequentialRunDelegation,
        run_id: str,
        storage_phase,
    ) -> SequentialExecutionCurrentnessResult:
        try:
            result = self._computer_currentness.inspect_fixture_computer_currentness(
                binding=self._binding,
                authority_scope=self._authority_scope,
                delegation=delegation,
                run_id=run_id,
                host_generation_id=self._host_generation_id,
                storage_session=storage_phase.session,
                transaction_scope=storage_phase.scope,
                output_flow_id=SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
                resolve_resource=False,
            )
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        return _exact_external_result(result)


_PRELAUNCH_CURRENTNESS_GUARD = object()


def capture_sequential_agent_prelaunch_failure_currentness_custody(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    mounted_host_generation_id: str,
    session: InitializedSequentialAgentSessionClaim,
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe,
    model_child: _PresealedModelInferenceChild,
    memory_currentness: SequentialADR121MemoryPairCurrentness | None,
    fixture_computer_currentness: SequentialFixtureComputerCurrentnessProof,
) -> SequentialAgentPrelaunchFailureCurrentnessCustody:
    """Capture the exact composition before attempting the worker handshake."""

    try:
        home = resolve_home(app_home)
        source_roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or type(session) is not InitializedSequentialAgentSessionClaim
            or type(worker_recipe) is not AgentRunSequentialWorkerLaunchRecipe
            or type(model_child) is not _PresealedModelInferenceChild
            or type(fixture_computer_currentness) is not SequentialFixtureComputerCurrentnessProof
        ):
            raise ValueError
        job = session.job
        run = session.run
        delegation = session.delegation
        binding = session.binding
        authority_scope = session.authority_scope
        host_generation_id = _require_exact_host_generation_id(
            mounted_host_generation_id,
        )
        if (
            type(job) is not Job
            or type(run) is not Run
            or type(delegation) is not SequentialRunDelegation
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or binding.payload["host_generation_id"] != host_generation_id
            or binding.computer_binding["host_generation_id"] != host_generation_id
            or binding.payload["computer_output_flow_id"] != SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID
            or authority_scope.payload["computer_output_flow_id"]
            != SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID
            or worker_recipe.provider_id != binding.payload["agent_provider_id"]
            or worker_recipe.provider_plugin_id != binding.payload["agent_provider_plugin_id"]
            or worker_recipe.activated_manifest_digest != binding.payload["agent_manifest_digest"]
            or worker_recipe.runtime_artifact_revision
            != binding.payload["agent_runtime_artifact_revision"]
            or _sequential_exact_host_loading_result(
                mounted_runtime=mounted_runtime,
                app_home=home,
                source_roots=source_roots,
            )
            is not mounted_runtime.loading_result
            or type(mounted_runtime.loading_result) is not PluginRuntimeLoadingResult
            or not _runtime_scope_belongs_to_mounted_runtime(
                runtime_scope=runtime_scope,
                mounted_runtime=mounted_runtime,
            )
            or (
                binding.payload["memory_mode"] == "bound"
                and type(memory_currentness) is not SequentialADR121MemoryPairCurrentness
            )
            or (binding.payload["memory_mode"] == "disabled" and memory_currentness is not None)
        ):
            raise ValueError
        custody = SequentialAgentPrelaunchFailureCurrentnessCustody(
            _guard=_PRELAUNCH_CURRENTNESS_GUARD,
            storage_provider=session._storage_provider,
            expected_history=session._history,
            app_home=home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            mounted_host_generation_id=host_generation_id,
            job=job,
            run=run,
            delegation=delegation,
            binding=binding,
            authority_scope=authority_scope,
            recipe=worker_recipe,
            model_child=model_child,
            memory_currentness=memory_currentness,
            computer_currentness=fixture_computer_currentness,
        )
        return custody
    except SequentialAgentExecutionCurrentnessUnavailable:
        raise
    except Exception:
        raise SequentialAgentExecutionCurrentnessUnavailable(
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE_REASON
        ) from None


def _require_exact_host_generation_id(value: Any) -> str:
    from .currentness import (
        _require_uuid,
    )

    return _require_uuid("mounted_host_generation_id", value)
