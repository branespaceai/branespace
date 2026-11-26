"""One cohesive process-local currentness custody for an ADR-123 Run."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import Any, NoReturn
from uuid import RFC_4122, UUID

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialComputerOperationPreparation,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialAgentSessionCurrentnessPhase,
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
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SEQUENTIAL_COMPUTER_OUTPUT_FLOW_ID,
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.ports.substrate.transactions import TransactionScope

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
from .durable import (
    SequentialRunLineage,
    _currentness_snapshot,
    _inspect_callback_durable_currentness,
    _inspect_lifecycle_durable_currentness,
    _inspect_model_effect_durable_currentness,
    _inspect_native_tool_effect_durable_currentness,
)
from .runtime import (
    _inspect_sequential_agent_runtime_currentness,
    _inspect_sequential_model_runtime_currentness,
    _inspect_sequential_native_tool_runtime_currentness,
)

SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE_REASON = (
    "sequential agent execution currentness is unavailable."
)


class SequentialAgentExecutionCurrentnessUnavailable(RuntimeError):
    """Exact execution currentness could not be captured."""


class SequentialAgentExecutionCurrentnessCustody:
    """Noncopyable full-composition fence shared by callbacks and lifecycle."""

    __slots__ = (
        "_app_home",
        "_storage_provider",
        "_history",
        "_authority_scope",
        "_binding",
        "_computer_currentness",
        "_delegation",
        "_host_generation_id",
        "_image_generation",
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
        "_worker_generation_id",
        "_web_search",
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
        worker_generation_id: str,
        model_child: _PresealedModelInferenceChild,
        image_generation: PreparedSequentialNativeTool | None,
        web_search: PreparedSequentialNativeTool | None,
        memory_currentness: SequentialADR121MemoryPairCurrentness | None,
        computer_currentness: SequentialFixtureComputerCurrentnessProof,
    ) -> None:
        if _guard is not _CURRENTNESS_CUSTODY_GUARD:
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
        self._worker_generation_id = worker_generation_id
        self._model_child = model_child
        self._image_generation = image_generation
        self._web_search = web_search
        self._memory_currentness = memory_currentness
        self._computer_currentness = computer_currentness
        self._lock = RLock()

    @property
    def host_generation_id(self) -> str:
        return self._host_generation_id

    @property
    def worker_generation_id(self) -> str:
        return self._worker_generation_id

    def session_is_current_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        phase: SequentialAgentSessionCurrentnessPhase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        role: SequentialMoveRole,
        callback_ordinal: int,
        move_id: str | None,
        storage_phase,
    ) -> bool:
        """Implement the initialized-session admission/delivery currentness seam."""

        if binding is not self._binding or authority_scope is not self._authority_scope:
            return False
        try:
            with _currentness_snapshot(
                self._storage_provider, self._history, storage_phase=storage_phase
            ):
                storage_phase.owner.require_phase(storage_phase, scope=scope)
        except Exception:
            return False
        with plugin_runtime_callback_gate(), self._lock:
            durable = _inspect_callback_durable_currentness(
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
                role=role,
                callback_ordinal=callback_ordinal,
                move_id=move_id,
            )
            result = self._inspect_full_composition(
                durable=durable,
                storage_phase=storage_phase,
                job=job,
                run=run,
                delegation=delegation,
            )
        return result.ready

    def model_effect_currentness(
        self,
        *,
        run_id: str,
        move_id: str,
        callback_ordinal: int,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase,
    ) -> str | None:
        """Implement the bound-model pre-provider process/durable fence."""

        if (
            binding_digest != self._binding.digest
            or worker_generation_id != self._worker_generation_id
            or run_id != self._run.id
        ):
            return "binding_changed"
        try:
            with (
                plugin_runtime_callback_gate(),
                self._lock,
                _currentness_snapshot(
                    self._storage_provider, self._history, storage_phase=storage_phase
                ),
            ):
                durable = _inspect_model_effect_durable_currentness(
                    lineage=self._lineage,
                    storage_provider=self._storage_provider,
                    expected_history=self._history,
                    storage_phase=storage_phase,
                    captured_job=self._job,
                    captured_run=self._run,
                    captured_delegation=self._delegation,
                    binding=self._binding,
                    authority_scope=self._authority_scope,
                    run_id=run_id,
                    move_id=move_id,
                    callback_ordinal=callback_ordinal,
                )
                delegation = self._current_delegation(storage_phase=storage_phase)
                if delegation is None:
                    return "outcome_unknown"
                if delegation.state is SequentialRunDelegationState.REVOKED:
                    return "cancelled"
                result = self._inspect_full_composition(
                    durable=durable,
                    storage_phase=storage_phase,
                    job=self._job,
                    run=self._run,
                    delegation=delegation,
                )
            if result.state is SequentialExecutionCurrentnessState.READY:
                return None
            if result.state is SequentialExecutionCurrentnessState.DENIED:
                return "binding_changed"
            return "outcome_unknown"
        except Exception:
            return "outcome_unknown"

    def prepare_computer_operation(
        self,
        *,
        delegation: SequentialRunDelegation,
        run_id: str,
        operation_id: str,
        storage,
    ) -> SequentialComputerOperationPreparation:
        """Prepare one exact current mounted resource for a computer callback."""

        if (
            run_id != self._run.id
            or storage.provider is not self._storage_provider
            or storage.history != self._history
        ):
            raise RuntimeError("sequential computer operation preparation is unavailable.")
        with plugin_runtime_callback_gate(), self._lock:
            return self._computer_currentness.prepare_computer_operation(
                delegation=delegation,
                run_id=run_id,
                operation_id=operation_id,
                storage=storage,
            )

    def native_tool_effect_currentness(
        self,
        *,
        role: SequentialMoveRole,
        run_id: str,
        move_id: str,
        callback_ordinal: int,
        binding_digest: str,
        worker_generation_id: str,
        storage,
    ) -> str | None:
        """Fence one exact bound image/search provider effect just before dispatch."""

        prepared = {
            SequentialMoveRole.IMAGE_GENERATION: self._image_generation,
            SequentialMoveRole.WEB_SEARCH: self._web_search,
        }.get(role)
        if (
            prepared is None
            or binding_digest != self._binding.digest
            or worker_generation_id != self._worker_generation_id
            or run_id != self._run.id
        ):
            return "binding_changed"
        try:
            if storage.provider is not self._storage_provider or storage.history != self._history:
                raise ValueError("sequential_native_effect_storage_changed")
            with (
                plugin_runtime_callback_gate(),
                self._lock,
                storage.read("sequential_native_effect_current") as storage_phase,
                _currentness_snapshot(
                    self._storage_provider, self._history, storage_phase=storage_phase
                ),
            ):
                durable = _inspect_native_tool_effect_durable_currentness(
                    lineage=self._lineage,
                    storage_provider=self._storage_provider,
                    expected_history=self._history,
                    storage_phase=storage_phase,
                    captured_job=self._job,
                    captured_run=self._run,
                    captured_delegation=self._delegation,
                    binding=self._binding,
                    authority_scope=self._authority_scope,
                    role=role,
                    run_id=run_id,
                    move_id=move_id,
                    callback_ordinal=callback_ordinal,
                )
                delegation = self._current_delegation(storage_phase=storage_phase)
                if delegation is None:
                    return "outcome_unknown"
                if delegation.state is SequentialRunDelegationState.REVOKED:
                    return "cancelled"
                result = self._inspect_full_composition(
                    durable=durable,
                    storage_phase=storage_phase,
                    job=self._job,
                    run=self._run,
                    delegation=delegation,
                )
            if result.state is SequentialExecutionCurrentnessState.READY:
                return None
            if result.state is SequentialExecutionCurrentnessState.DENIED:
                return "binding_changed"
            return "outcome_unknown"
        except Exception:
            return "outcome_unknown"

    def require_callback_delegation_revision(
        self,
        *,
        run_id: str,
        delegation_id: str,
        delegation_scope_digest: str,
        binding_digest: str,
        worker_generation_id: str,
        storage_phase,
    ) -> int:
        """Read the exact post-terminal revision for non-computer Move metadata.

        This read supplies only a candidate revision.  The lifecycle still
        proves the same value transactionally at Move admission, so a
        concurrent revocation or other durable change fails closed.
        """

        if (
            run_id != self._run.id
            or delegation_id != self._delegation.delegation_id
            or delegation_scope_digest != self._delegation.delegation_scope_digest
            or binding_digest != self._binding.digest
            or worker_generation_id != self._worker_generation_id
        ):
            raise RuntimeError("sequential callback delegation currentness is unavailable.")
        with plugin_runtime_callback_gate(), self._lock:
            current = self._current_delegation(storage_phase=storage_phase)
            if (
                type(current) is not SequentialRunDelegation
                or current.scope != self._delegation.scope
                or current.delegation_scope_digest != self._delegation.delegation_scope_digest
                or current.revision < self._delegation.revision
                or current.active_operation_id is not None
                or current.state
                not in {
                    SequentialRunDelegationState.ACTIVE,
                    SequentialRunDelegationState.EXHAUSTED,
                    SequentialRunDelegationState.EXPIRED,
                }
            ):
                raise RuntimeError("sequential callback delegation currentness is unavailable.")
            return current.revision

    def inspect_lifecycle_currentness(
        self,
        *,
        phase: SequentialExecutionLifecycleCurrentnessPhase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        storage_phase,
        transaction_scope=None,
    ) -> SequentialExecutionCurrentnessResult:
        """Return only the closed external-currentness classification."""

        try:
            with _currentness_snapshot(
                self._storage_provider, self._history, storage_phase=storage_phase
            ):
                storage_phase.owner.require_phase(storage_phase, scope=transaction_scope)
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
                job=job,
                run=run,
                delegation=delegation,
                cancellation_active_computer_operation_id=(
                    delegation.active_operation_id
                    if phase
                    is SequentialExecutionLifecycleCurrentnessPhase.CANCELLATION_TRANSACTION
                    else None
                ),
            )

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential execution currentness custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("sequential execution currentness custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential execution currentness custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential execution currentness custody is nonserializable.")

    def __repr__(self) -> str:
        return "<sequential agent execution currentness custody>"

    def _inspect_full_composition(
        self,
        *,
        durable: SequentialExecutionCurrentnessResult,
        storage_phase,
        job: Job,
        run: Run,
        delegation: SequentialRunDelegation,
        cancellation_active_computer_operation_id: str | None = None,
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
                _inspect_sequential_native_tool_runtime_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    binding=self._binding,
                    prepared=self._image_generation,
                    binding_field="image_generation_binding",
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                ),
                _inspect_sequential_native_tool_runtime_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    binding=self._binding,
                    prepared=self._web_search,
                    binding_field="web_search_binding",
                    storage_session=storage_phase.session,
                    transaction_scope=storage_phase.scope,
                ),
                self._inspect_memory_currentness(run_id=run.id, storage_phase=storage_phase),
                self._inspect_computer_currentness(
                    delegation=delegation,
                    storage_phase=storage_phase,
                    run_id=run.id,
                    cancellation_active_operation_id=(cancellation_active_computer_operation_id),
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
        del job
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
        cancellation_active_operation_id: str | None = None,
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
                cancellation_active_operation_id=cancellation_active_operation_id,
            )
        except Exception:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        return _exact_external_result(result)

    def _current_delegation(self, *, storage_phase) -> SequentialRunDelegation | None:
        try:
            with _currentness_snapshot(
                self._storage_provider, self._history, storage_phase=storage_phase
            ) as storage:
                current = storage.sequential_delegations.get(self._delegation.delegation_id)
        except Exception:
            return None
        return current


_CURRENTNESS_CUSTODY_GUARD = object()


def capture_sequential_agent_execution_currentness_custody(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    mounted_host_generation_id: str,
    session: InitializedSequentialAgentSessionClaim,
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe,
    worker_generation_id: str,
    model_child: _PresealedModelInferenceChild,
    image_generation: PreparedSequentialNativeTool | None = None,
    web_search: PreparedSequentialNativeTool | None = None,
    memory_currentness: SequentialADR121MemoryPairCurrentness | None,
    fixture_computer_currentness: SequentialFixtureComputerCurrentnessProof,
) -> SequentialAgentExecutionCurrentnessCustody:
    """Capture local composition identity; the disclosure owner admits current facts."""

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
            or not _prepared_native_tool_matches_binding(
                prepared=image_generation,
                binding_payload=session.binding.payload.get("image_generation_binding"),
            )
            or not _prepared_native_tool_matches_binding(
                prepared=web_search,
                binding_payload=session.binding.payload.get("web_search_binding"),
            )
        ):
            raise ValueError
        host_generation_id = _require_uuid(
            "mounted_host_generation_id",
            mounted_host_generation_id,
        )
        exact_worker_generation_id = _require_uuid(
            "worker_generation_id",
            worker_generation_id,
        )
        job = session.job
        run = session.run
        delegation = session.delegation
        binding = session.binding
        authority_scope = session.authority_scope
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
        custody = SequentialAgentExecutionCurrentnessCustody(
            _guard=_CURRENTNESS_CUSTODY_GUARD,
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
            worker_generation_id=exact_worker_generation_id,
            model_child=model_child,
            image_generation=image_generation,
            web_search=web_search,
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
        and prepared.authority_scope.schema_id
        == prepared.binding.payload["authority_scope_schema_id"]
        and prepared.authority_scope.digest == prepared.binding.payload["authority_scope_digest"]
    )


def _exact_external_result(value: Any) -> SequentialExecutionCurrentnessResult:
    if type(value) is not SequentialExecutionCurrentnessResult:
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
    return value


def _canonical_source_roots(value: Any) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError
    return roots


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str or value != value.strip() or not value:
        raise ValueError
    parsed = UUID(value)
    if parsed.variant is not RFC_4122 or str(parsed) != value:
        raise ValueError
    del field_name
    return value


def _runtime_scope_belongs_to_mounted_runtime(
    *,
    runtime_scope: PluginRuntimeOperationScope,
    mounted_runtime: MountedPluginRuntime,
) -> bool:
    """Prove the live scope is owned by this exact mounted runtime generation."""

    try:
        if (
            type(runtime_scope) is not PluginRuntimeOperationScope
            or type(mounted_runtime) is not MountedPluginRuntime
            or not runtime_scope.active
        ):
            return False
        release = object.__getattribute__(runtime_scope, "_release")
        registry = object.__getattribute__(mounted_runtime, "_operation_scope_registry")
        return getattr(release, "__self__", None) is registry
    except Exception:
        return False
