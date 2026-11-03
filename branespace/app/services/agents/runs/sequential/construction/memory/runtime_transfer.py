"""Token-free ADR-121 runtime-owner construction for a selected-v2 Run."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservationIdentity,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
    _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialMemoryPrebindingAdmissionCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.memory.operation_coordination.profiles.pair_currentness import (
    _MemoryProfileCoordinationCurrentnessPhase,
    _MemoryProfileCoordinationPairCurrentnessSeal,
    _seal_memory_profile_coordination_pair_currentness,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    SQLiteMemoryActiveGenerationFenceCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)

_MEMORY_RUNTIME_UNAVAILABLE = "selected v2 sequential Run Memory runtime is unavailable."
_MEMORY_OWNER_UNAVAILABLE = "selected v2 initial sequential Run Memory owner unavailable."


class _SelectedV2MemoryNontransferable:
    __slots__ = ()

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)


class _SequentialResponseConstructionBoundMemoryRuntimeTransfer:
    """Exact selected-v2 runtime pair with retryable pre-coordinator cleanup."""

    __slots__ = (
        "_currentness",
        "_execution_destination_id",
        "_execution_transfer_token",
        "_generation_fence",
        "_handoff_token",
        "_lock",
        "_observe_owner",
        "_observe_prepared_owner",
        "_owner_thread_id",
        "_recall_owner",
        "_recall_prepared_owner",
        "_recall_revalidate",
        "_state",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        currentness: SequentialADR121MemoryPairCurrentness,
        recall_owner: SequentialADR121MemoryRecallOwner,
        observe_owner: SequentialADR121MemoryObserveOwner,
        recall_prepared_owner: _PreparedMemoryRecallProfileCoordination,
        observe_prepared_owner: _PreparedMemoryObserveProfileCoordination,
        recall_revalidate: Callable[[], str | None],
        generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
        handoff_source: object,
        handoff_destination: object,
    ) -> None:
        if (
            type(currentness) is not SequentialADR121MemoryPairCurrentness
            or type(recall_owner) is not SequentialADR121MemoryRecallOwner
            or type(observe_owner) is not SequentialADR121MemoryObserveOwner
            or type(recall_prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(observe_prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            or not callable(recall_revalidate)
            or not callable(getattr(handoff_source, "_retain_memory_runtime_for_handoff", None))
        ):
            raise TypeError(_MEMORY_RUNTIME_UNAVAILABLE)
        generation_fence._require_active()
        self._currentness = currentness
        self._recall_owner = recall_owner
        self._observe_owner = observe_owner
        self._recall_prepared_owner = recall_prepared_owner
        self._observe_prepared_owner = observe_prepared_owner
        self._recall_revalidate = recall_revalidate
        self._generation_fence = generation_fence
        self._handoff_token = object()
        self._execution_destination_id = None
        self._execution_transfer_token = None
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"
        handoff_source._retain_memory_runtime_for_handoff(
            runtime=self,
            destination=handoff_destination,
            generation_fence=generation_fence,
        )

    @property
    def currentness(self) -> SequentialADR121MemoryPairCurrentness:
        return self._require_ready("_currentness")

    @property
    def recall_owner(self) -> SequentialADR121MemoryRecallOwner:
        return self._require_ready("_recall_owner")

    @property
    def observe_owner(self) -> SequentialADR121MemoryObserveOwner:
        return self._require_ready("_observe_owner")

    @property
    def recall_revalidate(self) -> Callable[[], str | None]:
        return self._require_ready("_recall_revalidate")

    def _retire_recall_before_known_terminal_observation(self) -> None:
        """Retire prelaunch Recall and its read fence before terminal Observe writes."""

        with self._lock:
            self._require_thread()
            if self._state != "ready":
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            recall = self._recall_owner
            prepared = self._recall_prepared_owner
            currentness = self._currentness
            generation_fence = self._generation_fence
        recall._revoke_for_sequential_response_construction_cleanup(
            prepared_owner=prepared,
            pair_currentness=currentness,
        )
        with self._lock:
            self._require_thread()
            if self._state != "ready" or self._recall_owner is not recall:
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            self._recall_owner = None
            self._recall_prepared_owner = None
        # Keep the exact alias for retryable cleanup; release itself is idempotent.
        generation_fence._release_for_sequential_response_construction_cleanup()

    def _release_to_execution_custody(
        self,
        *,
        currentness: SequentialADR121MemoryPairCurrentness,
        recall_owner: SequentialADR121MemoryRecallOwner,
        observe_owner: SequentialADR121MemoryObserveOwner,
        recall_revalidate: Callable[[], str | None],
        destination: object,
    ) -> None:
        """Verify a retained destination while preserving this cleanup alias."""

        with self._lock:
            self._require_thread()
            if self._state in {"execution_pending", "transferred"}:
                if id(destination) == self._execution_destination_id:
                    return
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            if (
                self._state != "ready"
                or currentness is not self._currentness
                or recall_owner is not self._recall_owner
                or observe_owner is not self._observe_owner
                or recall_revalidate is not self._recall_revalidate
                or type(self._generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            ):
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            generation_fence = self._generation_fence
        from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
            _require_exact_prepared_execution_memory_destination,
        )

        token = _require_exact_prepared_execution_memory_destination(
            destination,
            runtime=self,
            currentness=currentness,
            recall_owner=recall_owner,
            observe_owner=observe_owner,
            recall_revalidate=recall_revalidate,
            generation_fence=generation_fence,
        )
        with self._lock:
            if (
                self._state != "ready"
                or currentness is not self._currentness
                or recall_owner is not self._recall_owner
                or observe_owner is not self._observe_owner
                or recall_revalidate is not self._recall_revalidate
                or generation_fence is not self._generation_fence
            ):
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            self._execution_destination_id = id(destination)
            self._execution_transfer_token = token
            self._state = "execution_pending"

    def _acknowledge_execution_custody_transfer(self, *, destination: object) -> None:
        """Clear exact runtime aliases only after destination retention is proven."""

        with self._lock:
            self._require_thread()
            if self._state == "transferred":
                if id(destination) == self._execution_destination_id:
                    self._clear("transferred")
                    return
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            if self._state != "execution_pending" or id(destination) != (
                self._execution_destination_id
            ):
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            currentness = self._currentness
            recall_owner = self._recall_owner
            observe_owner = self._observe_owner
            recall_revalidate = self._recall_revalidate
            generation_fence = self._generation_fence
            token = self._execution_transfer_token
        from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
            _require_exact_prepared_execution_memory_destination,
        )

        _require_exact_prepared_execution_memory_destination(
            destination,
            runtime=self,
            currentness=currentness,
            recall_owner=recall_owner,
            observe_owner=observe_owner,
            recall_revalidate=recall_revalidate,
            generation_fence=generation_fence,
            expected_token=token,
        )
        with self._lock:
            if (
                self._state != "execution_pending"
                or id(destination) != self._execution_destination_id
                or token is not self._execution_transfer_token
                or currentness is not self._currentness
                or recall_owner is not self._recall_owner
                or observe_owner is not self._observe_owner
                or recall_revalidate is not self._recall_revalidate
                or generation_fence is not self._generation_fence
            ):
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None
            self._state = "transferred"
            self._clear("transferred")

    def _revoke_before_execution_custody(self) -> None:
        """Retry each exact wrapper independently until both prove retirement."""

        self._revoke_exact_runtime_pair(require_owner_thread=True)

    def _revoke_for_live_challenge_registry(self) -> None:
        """Retry only destructive cleanup from an exact registry delegate."""

        self._revoke_exact_runtime_pair(require_owner_thread=False)

    def _revoke_exact_runtime_pair(self, *, require_owner_thread: bool) -> None:
        with self._lock:
            if require_owner_thread:
                self._require_thread()
            if self._state == "revoked":
                return
            if self._state not in {"ready", "execution_pending", "cleanup_pending"}:
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)
            currentness = self._currentness
            generation_fence = self._generation_fence
            recall = self._recall_owner
            observe = self._observe_owner
            recall_prepared = self._recall_prepared_owner
            observe_prepared = self._observe_prepared_owner
        if recall is not None:
            try:
                recall._revoke_for_sequential_response_construction_cleanup(
                    prepared_owner=recall_prepared,
                    pair_currentness=currentness,
                    require_owner_thread=require_owner_thread,
                )
            except BaseException:
                pass
            else:
                recall = None
                recall_prepared = None
        if observe is not None:
            try:
                observe._revoke_for_sequential_response_construction_cleanup(
                    prepared_owner=observe_prepared,
                    pair_currentness=currentness,
                    require_owner_thread=require_owner_thread,
                )
            except BaseException:
                pass
            else:
                observe = None
                observe_prepared = None
        if generation_fence is not None:
            try:
                generation_fence._release_for_sequential_response_construction_cleanup()
            except BaseException:
                pass
            else:
                generation_fence = None
        with self._lock:
            self._generation_fence = generation_fence
            self._recall_owner = recall
            self._recall_prepared_owner = recall_prepared
            self._observe_owner = observe
            self._observe_prepared_owner = observe_prepared
            if recall is None and observe is None and generation_fence is None:
                self._clear("revoked")
                return
            self._state = "cleanup_pending"
        raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None

    def _require_ready(self, name: str):
        with self._lock:
            self._require_thread()
            value = getattr(self, name)
            if self._state != "ready" or value is None:
                raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)
            return value

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)

    def _clear(self, state: str) -> None:
        self._currentness = None
        self._generation_fence = None
        self._recall_owner = None
        self._observe_owner = None
        self._recall_prepared_owner = None
        self._observe_prepared_owner = None
        self._recall_revalidate = None
        self._state = state

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_RUNTIME_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_RUNTIME_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_RUNTIME_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_RUNTIME_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 bound Memory runtime transfer token=redacted>"


def _revoke_sequential_response_construction_memory_pair(
    *,
    recall: _PreparedMemoryRecallProfileCoordination | None,
    observe: _PreparedMemoryObserveProfileCoordination | None,
) -> tuple[
    _PreparedMemoryRecallProfileCoordination | None,
    _PreparedMemoryObserveProfileCoordination | None,
]:
    """Try both exact local owners and return only unresolved custody."""

    if recall is not None and type(recall) is not _PreparedMemoryRecallProfileCoordination:
        raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)
    if observe is not None and type(observe) is not _PreparedMemoryObserveProfileCoordination:
        raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)
    if recall is not None:
        try:
            recall._revoke_for_sequential_response_construction_cleanup()
        except BaseException:
            pass
        else:
            recall = None
    if observe is not None:
        try:
            observe._revoke_for_sequential_response_construction_cleanup()
        except BaseException:
            pass
        else:
            observe = None
    return recall, observe


def _revoke_sequential_response_construction_initial_memory_resources(
    *,
    generation_fence: SQLiteMemoryActiveGenerationFenceCustody | None,
    recall: _PreparedMemoryRecallProfileCoordination | None,
    observe: _PreparedMemoryObserveProfileCoordination | None,
) -> tuple[
    SQLiteMemoryActiveGenerationFenceCustody | None,
    _PreparedMemoryRecallProfileCoordination | None,
    _PreparedMemoryObserveProfileCoordination | None,
]:
    """Return only exact unresolved pre-live selected-v2 resources."""

    recall, observe = _revoke_sequential_response_construction_memory_pair(
        recall=recall,
        observe=observe,
    )
    if generation_fence is not None:
        try:
            generation_fence._release_for_sequential_response_construction_cleanup()
        except BaseException:
            pass
        else:
            generation_fence = None
    return generation_fence, recall, observe


def _require_sequential_response_construction_initial_memory_owner_mode(
    *,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    memory_owner: object | None,
) -> object | None:
    """Require the exact disabled-None or bound-owner selected-v2 shape."""

    from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
        SequentialResponseConstructionBoundMemoryInitialOwner,
    )

    if (
        type(binding) is not SequentialAgentRunBinding
        or type(authority_scope) is not SequentialAgentRunAuthorityScope
        or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
        or not _exact_v2_memory_join(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
        )
    ):
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
    if binding.payload["memory_mode"] == "disabled":
        if memory_owner is not None:
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
        return None
    if (
        type(memory_owner) is not SequentialResponseConstructionBoundMemoryInitialOwner
        or memory_owner.prepare_result is not prepare_result
        or memory_owner._binding is not binding
        or memory_owner._authority_scope is not authority_scope
    ):
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
    return memory_owner


def _mint_sequential_response_construction_bound_memory_initial_owner(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prebinding_admission: SequentialMemoryPrebindingAdmissionCustody,
    recall_prepared_owner: _PreparedMemoryRecallProfileCoordination,
    observe_prepared_owner: _PreparedMemoryObserveProfileCoordination,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    request: AgentRunRequest,
    _publication_handoff: object | None = None,
) -> object:
    """Seal the unchanged ADR-121 pair under exact selected-v2 host custody."""

    from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
        _INITIAL_OWNER_GUARD,
        SequentialResponseConstructionBoundMemoryInitialOwner,
    )

    generation_fence: SQLiteMemoryActiveGenerationFenceCustody | None = None
    try:
        home = resolve_home(app_home)
        roots = tuple(root.expanduser().resolve() for root in plugin_source_roots)
        if (
            type(plugin_source_roots) is not tuple
            or not roots
            or len(roots) != len(set(roots))
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(prebinding_admission) is not SequentialMemoryPrebindingAdmissionCustody
            or type(recall_prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(observe_prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
            or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(request) is not AgentRunRequest
            or binding.payload["memory_mode"] != "bound"
            or request.payload != prepare_result.plan.payload["request"]
            or not _exact_v2_memory_join(
                prepare_result=prepare_result,
                binding=binding,
                authority_scope=authority_scope,
            )
        ):
            raise ValueError
        generation_fence, source_fence_receipt = (
            prebinding_admission._claim_finalized_pair_for_response_construction(
                execution_identity=execution_identity,
                recall_owner=recall_prepared_owner,
                observe_owner=observe_prepared_owner,
            )
        )
        pair_seal = _seal_memory_profile_coordination_pair_currentness(
            recall=recall_prepared_owner,
            observe=observe_prepared_owner,
        )
        captured_identity, _recall_plan, observe_plan = (
            pair_seal._execution_identity_evidence_for_join()
        )
        if (
            captured_identity is not execution_identity
            or pair_seal._inspect_agent_execution_pair_currentness(
                app_home=home,
                source_roots=roots,
                mounted_runtime=mounted_runtime,
                recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            )
            is not _MemoryOperationAuthorityInspectionState.READY
        ):
            raise ValueError
        envelope = _seal_memory_observe_envelope(
            text_inputs=request.text_goals,
            causal_exclusion_id=prepare_result.plan.payload["invocation_id"],
        )
        return SequentialResponseConstructionBoundMemoryInitialOwner(
            _guard=_INITIAL_OWNER_GUARD,
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            pair_seal=pair_seal,
            recall_owner=recall_prepared_owner,
            observe_owner=observe_prepared_owner,
            execution_identity=execution_identity,
            generation_fence=generation_fence,
            observe_plan=observe_plan,
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            envelope=envelope,
            source_fence_receipt=source_fence_receipt,
            _publication_handoff=_publication_handoff,
        )
    except Exception:
        _revoke_sequential_response_construction_initial_memory_resources(
            generation_fence=generation_fence,
            recall=recall_prepared_owner,
            observe=observe_prepared_owner,
        )
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None


def _build_sequential_response_construction_memory_runtime_owners(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    pair_seal: _MemoryProfileCoordinationPairCurrentnessSeal,
    recall_prepared_owner: _PreparedMemoryRecallProfileCoordination,
    observe_prepared_owner: _PreparedMemoryObserveProfileCoordination,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
    observe_plan: PreparedMemoryObservePlan,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
    envelope: _SealedMemoryObserveEnvelope,
    session: InitializedSequentialAgentSessionClaim,
    event_reader: object,
    vault: object | None,
    invocation_id: str,
    command_origin: str,
    handoff_source: object,
    handoff_destination: object,
) -> _SequentialResponseConstructionBoundMemoryRuntimeTransfer:
    """Build unchanged ADR-121 wrappers from token-free host custody only."""

    if (
        type(session) is not InitializedSequentialAgentSessionClaim
        or not callable(getattr(event_reader, "get_event", None))
        or not callable(getattr(event_reader, "list_events_by_type", None))
        or command_origin not in {"local.cli", "local.http"}
        or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
    ):
        raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE)
    generation_fence._require_active()
    currentness = _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair(
        app_home=app_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        pair_seal=pair_seal,
        recall_prepared_owner=recall_prepared_owner,
        observe_prepared_owner=observe_prepared_owner,
        execution_identity=execution_identity,
        sequential_binding=binding,
        sequential_authority_scope=authority_scope,
        run_id=session.run.id,
        host_generation_id=binding.payload["host_generation_id"],
    )

    def revalidate_memory(*, storage_session=None, transaction_scope=None) -> str | None:
        result = currentness.inspect_bound_memory_pair_currentness(
            storage_session=storage_session, transaction_scope=transaction_scope,
            binding=binding,
            authority_scope=authority_scope,
            run_id=session.run.id,
            host_generation_id=binding.payload["host_generation_id"],
        )
        if result.ready:
            return None
        if result.reason_code == "binding_or_authority_changed":
            return "authority_denied"
        return "unavailable"

    recall = None
    observe = None
    try:
        recall = SequentialADR121MemoryRecallOwner(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prepared_owner=recall_prepared_owner,
            command_origin=command_origin,
            vault=vault,
            event_reader=event_reader,
            revalidate=revalidate_memory,
            revalidate_in_session=revalidate_memory,
            pair_currentness=currentness,
        )
        observe_participant = observe_plan.participants[0]
        observe = SequentialADR121MemoryObserveOwner(
            app_home=app_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            prepared_owner=observe_prepared_owner,
            command_origin=command_origin,
            vault=vault,
            original_input=envelope.request.text_inputs,
            identity=SequentialMemoryObservationIdentity(
                invocation_id=invocation_id,
                job_id=session.job.id,
                run_id=session.run.id,
                agent_provider_id=binding.payload["agent_provider_id"],
                agent_provider_plugin_id=binding.payload["agent_provider_plugin_id"],
                binding_digest=binding.digest,
                authority_scope_digest=authority_scope.digest,
                memory_observe_provider_id=observe_participant.provider.provider_id,
                memory_plugin_id=observe_participant.provider.provider_plugin_id,
                memory_observe_manifest_digest=(
                    observe_participant.provider_activation.manifest_digest
                ),
                memory_observe_runtime_artifact_revision=(
                    observe_participant.provider_activation.runtime_artifact_revision
                ),
                memory_observe_binding_digest=observe_participant.binding.digest,
                memory_observe_authority_scope_digest=(observe_participant.authority_scope.digest),
                memory_scope_digest=observe_participant.binding.payload["memory_scope_digest"],
                execution_profile=binding.payload["execution_profile"],
            ),
            pair_currentness=currentness,
            presealed_envelope=envelope,
        )
        return _SequentialResponseConstructionBoundMemoryRuntimeTransfer(
            currentness=currentness,
            recall_owner=recall,
            observe_owner=observe,
            recall_prepared_owner=recall_prepared_owner,
            observe_prepared_owner=observe_prepared_owner,
            recall_revalidate=revalidate_memory,
            generation_fence=generation_fence,
            handoff_source=handoff_source,
            handoff_destination=handoff_destination,
        )
    except BaseException:
        if recall is not None:
            with suppress(BaseException):
                recall._revoke_for_sequential_response_construction_cleanup(
                    prepared_owner=recall_prepared_owner,
                    pair_currentness=currentness,
                )
        else:
            recall_prepared_owner._revoke()
        if observe is not None:
            with suppress(BaseException):
                observe._revoke_for_sequential_response_construction_cleanup(
                    prepared_owner=observe_prepared_owner,
                    pair_currentness=currentness,
                )
        else:
            observe_prepared_owner._revoke()
        raise RuntimeError(_MEMORY_RUNTIME_UNAVAILABLE) from None


def _exact_v2_memory_join(
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> bool:
    try:
        if (
            type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(binding) is not SequentialAgentRunBinding
            or type(authority_scope) is not SequentialAgentRunAuthorityScope
        ):
            return False
        plan = prepare_result.plan.payload
        request = prepare_result.challenge_packet.prepare_request.payload
        bound = binding.payload
        if (
            plan["agent_binding_digest"] != binding.digest
            or plan["computer_binding_digest"] != binding.computer_binding_digest
            or plan["host_generation_id"] != bound["host_generation_id"]
            or authority_scope.payload["binding_digest"] != binding.digest
            or authority_scope.payload["plan_commitment"] != prepare_result.plan_commitment
            or request["memory_mode"] != bound["memory_mode"]
            or plan["memory_mode"] != bound["memory_mode"]
        ):
            return False
        for field_name in (
            "memory_recall_provider_id",
            "memory_observe_provider_id",
            "memory_scope_id",
        ):
            if request[field_name] != bound[field_name] or plan[field_name] != bound[field_name]:
                return False
        return plan["memory_plugin_id"] == bound["memory_plugin_id"]
    except Exception:
        return False


def _consumed_challenge_matches_host(
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    binding: SequentialAgentRunBinding,
    authority_scope: SequentialAgentRunAuthorityScope,
) -> bool:
    try:
        return (
            type(challenge) is SequentialRunResponseConstructionSupervisedChallenge
            and challenge.state is SequentialRunSupervisedChallengeState.CONSUMED
            and challenge.payload["agent_binding_digest"] == binding.digest
            and challenge.payload["computer_binding_digest"] == binding.computer_binding_digest
            and challenge.payload["host_generation_id"] == binding.payload["host_generation_id"]
            and challenge.payload["plan_commitment"] == authority_scope.payload["plan_commitment"]
            and challenge.payload["memory_mode"] == binding.payload["memory_mode"]
            and challenge.payload["memory_plugin_id"] == binding.payload["memory_plugin_id"]
            and challenge.payload["memory_recall_provider_id"]
            == binding.payload["memory_recall_provider_id"]
            and challenge.payload["memory_observe_provider_id"]
            == binding.payload["memory_observe_provider_id"]
            and challenge.payload["memory_scope_id"] == binding.payload["memory_scope_id"]
        )
    except Exception:
        return False


__all__: tuple[str, ...] = ()
