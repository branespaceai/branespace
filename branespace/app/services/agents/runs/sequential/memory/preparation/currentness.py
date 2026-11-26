"""Nominal ADR-121 Memory-pair currentness proof for ADR-123."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from typing import NoReturn
from uuid import UUID

from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENT,
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionCurrentnessResult,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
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
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)

__all__ = (
    "SequentialADR121MemoryPairCurrentness",
    "SequentialADR121MemoryPairCurrentnessUnavailable",
    "mint_sequential_adr121_memory_pair_currentness",
)

_MINT_GUARD = object()
_MEMORY_PAIR_UNAVAILABLE_REASON = "sequential ADR-121 Memory pair currentness unavailable."
_LIVE_CLAIMED_STATES = frozenset({"claimed", "invoked", "terminal"})
_RETIRED_STATES = frozenset({"unused_terminal", "retired_terminal"})


class SequentialADR121MemoryPairCurrentnessUnavailable(RuntimeError):
    """Raised when an exact atomic Memory-pair proof cannot be minted."""


class SequentialADR121MemoryPairCurrentness:
    """Noncopyable currentness proof minted from one exact atomic ADR-121 pair."""

    __slots__ = (
        "_app_home",
        "_execution_identity",
        "_execution_join",
        "_host_generation_id",
        "_lock",
        "_mounted_runtime",
        "_observe_bound",
        "_observe_owner",
        "_observe_plan",
        "_observe_state",
        "_observe_wrapper",
        "_pair_seal",
        "_recall_bound",
        "_recall_owner",
        "_recall_plan",
        "_recall_state",
        "_recall_wrapper",
        "_run_id",
        "_sequential_authority_scope",
        "_sequential_binding",
        "_source_roots",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        pair_seal: _MemoryProfileCoordinationPairCurrentnessSeal,
        recall_owner: _PreparedMemoryRecallProfileCoordination,
        observe_owner: _PreparedMemoryObserveProfileCoordination,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
        sequential_binding: SequentialAgentRunBinding,
        sequential_authority_scope: SequentialAgentRunAuthorityScope,
        run_id: str,
        host_generation_id: str,
    ) -> None:
        if (
            _guard is not _MINT_GUARD
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(pair_seal) is not _MemoryProfileCoordinationPairCurrentnessSeal
            or type(recall_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(observe_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(recall_plan) is not PreparedMemoryRecallPlan
            or type(observe_plan) is not PreparedMemoryObservePlan
            or type(sequential_binding) is not SequentialAgentRunBinding
            or type(sequential_authority_scope) is not SequentialAgentRunAuthorityScope
            or not _is_canonical_uuid(run_id)
            or not _is_canonical_uuid(host_generation_id)
        ):
            raise TypeError(_MEMORY_PAIR_UNAVAILABLE_REASON)
        _require_exact_execution_pair(
            execution_identity=execution_identity,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
            sequential_binding=sequential_binding,
            sequential_authority_scope=sequential_authority_scope,
            host_generation_id=host_generation_id,
        )
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._pair_seal = pair_seal
        self._recall_owner = recall_owner
        self._observe_owner = observe_owner
        self._execution_identity = execution_identity
        self._recall_plan = recall_plan
        self._observe_plan = observe_plan
        self._sequential_binding = sequential_binding
        self._sequential_authority_scope = sequential_authority_scope
        self._run_id = run_id
        self._host_generation_id = host_generation_id
        self._recall_bound = False
        self._observe_bound = False
        self._recall_wrapper: object | None = None
        self._observe_wrapper: object | None = None
        self._recall_state = "ready"
        self._observe_state = "ready"
        self._lock = RLock()
        self._execution_join = (
            execution_identity,
            recall_plan,
            observe_plan,
            sequential_binding,
            sequential_authority_scope,
            pair_seal,
            recall_owner,
            observe_owner,
        )

    def inspect_bound_memory_pair_currentness(
        self,
        *,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        run_id: str,
        host_generation_id: str,
        storage_session=None,
        transaction_scope=None,
        authority_facts=None,
    ) -> SequentialExecutionCurrentnessResult:
        if (
            binding is not self._sequential_binding
            or authority_scope is not self._sequential_authority_scope
            or run_id != self._run_id
            or host_generation_id != self._host_generation_id
        ):
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        with self._lock:
            try:
                # Mint already established this exact join. Pair inspection
                # below revalidates its full payload, outer and lane structure;
                # retain the join identities without repeating that same proof.
                current_join = (
                    self._execution_identity,
                    self._recall_plan,
                    self._observe_plan,
                    binding,
                    authority_scope,
                    self._pair_seal,
                    self._recall_owner,
                    self._observe_owner,
                )
                if (
                    type(self._execution_join) is not tuple
                    or len(self._execution_join) != len(current_join)
                    or any(
                        current is not captured
                        for current, captured in zip(
                            current_join, self._execution_join, strict=True
                        )
                    )
                ):
                    raise ValueError
                if (
                    not self._recall_bound
                    or not self._observe_bound
                    or self._recall_wrapper is None
                    or self._observe_wrapper is None
                ):
                    raise ValueError
                recall_phase = _phase_for_state(self._recall_state)
                observe_phase = _phase_for_state(self._observe_state)
                state = self._pair_seal._inspect_agent_execution_pair_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    recall_phase=recall_phase,
                    observe_phase=observe_phase,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                    authority_facts=authority_facts,
                )
            except Exception:
                return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE
        if state is _MemoryOperationAuthorityInspectionState.READY:
            return SEQUENTIAL_EXECUTION_CURRENT
        if state is _MemoryOperationAuthorityInspectionState.DENIED:
            return SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED
        return SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE

    def _capture_pair_authority_request(self):
        """Raw selectors for a Run-owned observation, never a permission result."""
        with self._lock:
            return self._pair_seal._capture_agent_execution_authority_request(
                recall_phase=_phase_for_state(self._recall_state),
                observe_phase=_phase_for_state(self._observe_state),
            )

    def _bind_recall_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        self._bind_lane("recall", wrapper, prepared_owner)

    def _bind_observe_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._bind_lane("observe", wrapper, prepared_owner)

    def _claim_recall_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
        runtime_observation=None,
    ) -> None:
        self._claim_lane("recall", wrapper, prepared_owner, runtime_observation=runtime_observation)

    def _claim_observe_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._claim_lane("observe", wrapper, prepared_owner)

    def _begin_recall_invocation(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        self._transition("recall", wrapper, prepared_owner, "claimed", "invoked")

    def _begin_observe_invocation(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._transition("observe", wrapper, prepared_owner, "claimed", "invoked")

    def _mark_recall_terminal(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        self._transition("recall", wrapper, prepared_owner, "invoked", "terminal")

    def _mark_observe_terminal(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._transition("observe", wrapper, prepared_owner, "invoked", "terminal")

    def _revoke_recall_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        self._revoke_lane("recall", wrapper, prepared_owner)

    def _revoke_observe_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._revoke_lane("observe", wrapper, prepared_owner)

    def _revoke_recall_owner_for_response_construction(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        self._revoke_lane("recall", wrapper, prepared_owner, checked=True)

    def _revoke_observe_owner_for_response_construction(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        self._revoke_lane("observe", wrapper, prepared_owner, checked=True)

    def _retire_unused_recall_owner(
        self,
        *,
        wrapper: object,
        prepared_owner: _PreparedMemoryRecallProfileCoordination,
    ) -> None:
        with self._lock:
            self._require_lane("recall", wrapper, prepared_owner, expected="ready")
            prepared_owner._revoke()
            self._recall_state = "unused_terminal"

    def _require_exact_bound_owners(
        self,
        *,
        recall_owner: object,
        observe_owner: object,
    ) -> None:
        with self._lock:
            if (
                not self._recall_bound
                or not self._observe_bound
                or recall_owner is not self._recall_wrapper
                or observe_owner is not self._observe_wrapper
            ):
                raise SequentialADR121MemoryPairCurrentnessUnavailable(
                    _MEMORY_PAIR_UNAVAILABLE_REASON
                )

    def _bind_lane(self, lane: str, wrapper: object, prepared_owner: object) -> None:
        with self._lock:
            expected_owner, _state_name, bound_name, wrapper_name = self._lane_parts(lane)
            if (
                prepared_owner is not expected_owner
                or wrapper is None
                or getattr(self, bound_name)
                or getattr(self, wrapper_name) is not None
            ):
                raise SequentialADR121MemoryPairCurrentnessUnavailable(
                    _MEMORY_PAIR_UNAVAILABLE_REASON
                )
            setattr(self, bound_name, True)
            setattr(self, wrapper_name, wrapper)

    def _claim_lane(
        self, lane: str, wrapper: object, prepared_owner: object, *, runtime_observation=None
    ) -> None:
        with self._lock:
            self._require_lane(lane, wrapper, prepared_owner, expected="ready")
            try:
                prepared_owner._claim_for_fanout(runtime_observation=runtime_observation)
            except BaseException:
                self._set_lane_state(lane, "unavailable")
                raise
            self._set_lane_state(lane, "claimed")

    def _transition(
        self,
        lane: str,
        wrapper: object,
        prepared_owner: object,
        expected: str,
        target: str,
    ) -> None:
        with self._lock:
            self._require_lane(lane, wrapper, prepared_owner, expected=expected)
            self._set_lane_state(lane, target)

    def _revoke_lane(
        self,
        lane: str,
        wrapper: object,
        prepared_owner: object,
        *,
        checked: bool = False,
    ) -> None:
        with self._lock:
            expected_owner, state_name, _bound_name, wrapper_name = self._lane_parts(lane)
            if prepared_owner is not expected_owner or wrapper is not getattr(self, wrapper_name):
                self._set_lane_state(lane, "unavailable")
                return
            state = getattr(self, state_name)
            if state in _RETIRED_STATES:
                return
            if checked:
                prepared_owner._revoke_for_sequential_response_construction_cleanup()
            else:
                prepared_owner._revoke()
            self._set_lane_state(
                lane,
                "retired_terminal" if state == "terminal" else "unavailable",
            )

    def _require_lane(
        self,
        lane: str,
        wrapper: object,
        prepared_owner: object,
        *,
        expected: str,
    ) -> None:
        expected_owner, state_name, bound_name, wrapper_name = self._lane_parts(lane)
        if (
            prepared_owner is not expected_owner
            or wrapper is not getattr(self, wrapper_name)
            or not getattr(self, bound_name)
            or getattr(self, state_name) != expected
        ):
            self._set_lane_state(lane, "unavailable")
            raise SequentialADR121MemoryPairCurrentnessUnavailable(_MEMORY_PAIR_UNAVAILABLE_REASON)

    def _lane_parts(self, lane: str) -> tuple[object, str, str, str]:
        if lane == "recall":
            return self._recall_owner, "_recall_state", "_recall_bound", "_recall_wrapper"
        if lane == "observe":
            return (
                self._observe_owner,
                "_observe_state",
                "_observe_bound",
                "_observe_wrapper",
            )
        raise SequentialADR121MemoryPairCurrentnessUnavailable(_MEMORY_PAIR_UNAVAILABLE_REASON)

    def _set_lane_state(self, lane: str, state: str) -> None:
        _owner, state_name, _bound_name, _wrapper_name = self._lane_parts(lane)
        setattr(self, state_name, state)

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential ADR-121 Memory pair currentness is noncopyable.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("sequential ADR-121 Memory pair currentness is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential ADR-121 Memory pair currentness is nonserializable.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("sequential ADR-121 Memory pair currentness is nonserializable.")

    def __repr__(self) -> str:
        return "<sequential ADR-121 Memory pair currentness>"


_PAIR_AUTHORITY_SELECTORS = SequentialADR121MemoryPairCurrentness._capture_pair_authority_request


def invocation_memory_selectors(memory):
    """Only a known selector reader can contribute to another owner's query."""
    if (
        type(memory) is SequentialADR121MemoryPairCurrentness
        and type(memory)._capture_pair_authority_request is _PAIR_AUTHORITY_SELECTORS
    ):
        return memory._capture_pair_authority_request()
    return None


def mint_sequential_adr121_memory_pair_currentness(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    recall_prepared_owner: object,
    observe_prepared_owner: object,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    sequential_binding: SequentialAgentRunBinding,
    sequential_authority_scope: SequentialAgentRunAuthorityScope,
    run_id: str,
    host_generation_id: str,
) -> SequentialADR121MemoryPairCurrentness:
    """Mint one nominal proof from the exact still-ready atomic ADR-121 pair."""

    try:
        if (
            type(recall_prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(observe_prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(sequential_binding) is not SequentialAgentRunBinding
            or type(sequential_authority_scope) is not SequentialAgentRunAuthorityScope
            or type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
        ):
            raise ValueError
        roots = tuple(root.resolve() for root in plugin_source_roots)
        pair_seal = _seal_memory_profile_coordination_pair_currentness(
            recall=recall_prepared_owner,
            observe=observe_prepared_owner,
        )
        currentness = _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair(
            app_home=app_home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            pair_seal=pair_seal,
            recall_prepared_owner=recall_prepared_owner,
            observe_prepared_owner=observe_prepared_owner,
            execution_identity=execution_identity,
            sequential_binding=sequential_binding,
            sequential_authority_scope=sequential_authority_scope,
            run_id=run_id,
            host_generation_id=host_generation_id,
        )
        if (
            pair_seal._inspect_agent_execution_pair_currentness(
                app_home=resolve_home(app_home),
                source_roots=roots,
                mounted_runtime=mounted_runtime,
                recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            )
            is not _MemoryOperationAuthorityInspectionState.READY
        ):
            raise ValueError
        return currentness
    except Exception:
        raise SequentialADR121MemoryPairCurrentnessUnavailable(
            _MEMORY_PAIR_UNAVAILABLE_REASON
        ) from None


def _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    pair_seal: _MemoryProfileCoordinationPairCurrentnessSeal,
    recall_prepared_owner: _PreparedMemoryRecallProfileCoordination,
    observe_prepared_owner: _PreparedMemoryObserveProfileCoordination,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    sequential_binding: SequentialAgentRunBinding,
    sequential_authority_scope: SequentialAgentRunAuthorityScope,
    run_id: str,
    host_generation_id: str,
) -> SequentialADR121MemoryPairCurrentness:
    """Transfer one prechallenge pair seal without resealing either lane.

    ADR-123 challenge preparation seals this exact pair before the durable
    challenge commit.  The consumed Run must retain that object identity; a
    fresh pair seal here would be a forbidden second preparation path. This is
    local custody; the initial worker disclosure owns current pair authority.
    """

    try:
        if (
            type(pair_seal) is not _MemoryProfileCoordinationPairCurrentnessSeal
            or type(recall_prepared_owner) is not _PreparedMemoryRecallProfileCoordination
            or type(observe_prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(sequential_binding) is not SequentialAgentRunBinding
            or type(sequential_authority_scope) is not SequentialAgentRunAuthorityScope
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
        ):
            raise ValueError
        roots = tuple(root.resolve() for root in plugin_source_roots)
        captured_identity, recall_plan, observe_plan = (
            pair_seal._execution_identity_evidence_for_join()
        )
        if captured_identity is not execution_identity:
            raise ValueError
        home = resolve_home(app_home)
        _require_exact_execution_pair(
            execution_identity=execution_identity,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
            sequential_binding=sequential_binding,
            sequential_authority_scope=sequential_authority_scope,
            host_generation_id=host_generation_id,
        )
        pair_seal._require_agent_execution_pair_custody(
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
        )
        return SequentialADR121MemoryPairCurrentness(
            _guard=_MINT_GUARD,
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            pair_seal=pair_seal,
            recall_owner=recall_prepared_owner,
            observe_owner=observe_prepared_owner,
            execution_identity=execution_identity,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
            sequential_binding=sequential_binding,
            sequential_authority_scope=sequential_authority_scope,
            run_id=run_id,
            host_generation_id=host_generation_id,
        )
    except SequentialADR121MemoryPairCurrentnessUnavailable:
        raise
    except Exception:
        raise SequentialADR121MemoryPairCurrentnessUnavailable(
            _MEMORY_PAIR_UNAVAILABLE_REASON
        ) from None


def _require_exact_execution_pair(
    *,
    execution_identity: _MemoryProfileCallerExecutionIdentity,
    recall_plan: PreparedMemoryRecallPlan,
    observe_plan: PreparedMemoryObservePlan,
    sequential_binding: SequentialAgentRunBinding,
    sequential_authority_scope: SequentialAgentRunAuthorityScope,
    host_generation_id: str,
) -> None:
    if (
        type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
        or type(recall_plan) is not PreparedMemoryRecallPlan
        or type(observe_plan) is not PreparedMemoryObservePlan
        or type(sequential_binding) is not SequentialAgentRunBinding
        or type(sequential_authority_scope) is not SequentialAgentRunAuthorityScope
        or not _is_canonical_uuid(host_generation_id)
    ):
        raise ValueError
    # The evidence read validates the complete retained structure. Check its exact
    # joins together, without rebuilding the same tool bindings for each join.
    captured_binding, captured_authority, captured_recall, captured_observe = (
        execution_identity._sequential_evidence_structure()
    )
    if (
        captured_binding is not sequential_binding
        or captured_authority is not sequential_authority_scope
        or captured_recall is not recall_plan
        or captured_observe is not observe_plan
        or sequential_binding.payload["host_generation_id"] != host_generation_id
    ):
        raise ValueError


def _is_canonical_uuid(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        parsed = UUID(value)
    except TypeError, ValueError, AttributeError:
        return False
    return parsed.version == 4 and str(parsed) == value


def _phase_for_state(state: str) -> _MemoryProfileCoordinationCurrentnessPhase:
    if state == "ready":
        return _MemoryProfileCoordinationCurrentnessPhase.READY
    if state in _LIVE_CLAIMED_STATES:
        return _MemoryProfileCoordinationCurrentnessPhase.CLAIMED
    if state in _RETIRED_STATES:
        return _MemoryProfileCoordinationCurrentnessPhase.RETIRED_TERMINAL
    raise SequentialADR121MemoryPairCurrentnessUnavailable(_MEMORY_PAIR_UNAVAILABLE_REASON)
