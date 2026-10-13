"""Atomic ADR-121 Recall/Observe pair-currentness custody."""

from __future__ import annotations

import logging
from contextlib import suppress
from enum import StrEnum
from pathlib import Path
from typing import NoReturn

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_plan_snapshot_authority,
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
    _MemoryProfileCoordinationPairIdentity,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
    _unavailable,
)
from branespace.bootstrap.home.paths import resolve_home

__all__: tuple[str, ...] = ()

_PAIR_CURRENTNESS_SEAL_GUARD = object()
_PAIR_CURRENTNESS_UNAVAILABLE_REASON = "Memory profile coordination unavailable."

logger = logging.getLogger(__name__)


class _MemoryProfileCoordinationCurrentnessPhase(StrEnum):
    """Closed lifecycle views authenticated by the pair seal's caller."""

    READY = "ready"
    CLAIMED = "claimed"
    RETIRED_TERMINAL = "retired_terminal"


class _MemoryProfileCoordinationPairCurrentnessSeal:
    """Nominal, noncopyable currentness custody for one exact atomic pair."""

    __slots__ = (
        "__app_home",
        "__execution_identity",
        "__mounted_runtime",
        "__observe",
        "__observe_plan",
        "__pair_identity",
        "__recall",
        "__recall_plan",
        "__source_roots",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        pair_identity: _MemoryProfileCoordinationPairIdentity,
        recall: _PreparedMemoryRecallProfileCoordination,
        observe: _PreparedMemoryObserveProfileCoordination,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        recall_plan: PreparedMemoryRecallPlan,
        observe_plan: PreparedMemoryObservePlan,
    ) -> None:
        if (
            _guard is not _PAIR_CURRENTNESS_SEAL_GUARD
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(pair_identity) is not _MemoryProfileCoordinationPairIdentity
            or type(recall) is not _PreparedMemoryRecallProfileCoordination
            or type(observe) is not _PreparedMemoryObserveProfileCoordination
            or type(execution_identity) is not _MemoryProfileCallerExecutionIdentity
            or type(recall_plan) is not PreparedMemoryRecallPlan
            or type(observe_plan) is not PreparedMemoryObservePlan
        ):
            raise _unavailable()
        self.__app_home = app_home
        self.__source_roots = source_roots
        self.__mounted_runtime = mounted_runtime
        self.__pair_identity = pair_identity
        self.__recall = recall
        self.__observe = observe
        self.__execution_identity = execution_identity
        self.__recall_plan = recall_plan
        self.__observe_plan = observe_plan

    def _execution_identity_evidence_for_join(
        self,
    ) -> tuple[
        _MemoryProfileCallerExecutionIdentity,
        PreparedMemoryRecallPlan,
        PreparedMemoryObservePlan,
    ]:
        """Return the exact closed execution identity and captured plans."""

        self.__execution_identity._revalidate_pair_structure(
            recall_plan=self.__recall_plan,
            observe_plan=self.__observe_plan,
        )
        return (
            self.__execution_identity,
            self.__recall_plan,
            self.__observe_plan,
        )

    def _binding_evidence_for_sequential_join(self) -> tuple[object, ...]:
        """Compatibility view for the retired legacy test-only sequential join."""

        binding, authority_scope, recall_plan, observe_plan = (
            self.__execution_identity._legacy_evidence()
        )
        if recall_plan is not self.__recall_plan or observe_plan is not self.__observe_plan:
            raise _unavailable()
        return binding, authority_scope, recall_plan, observe_plan

    def _inspect_agent_execution_pair_currentness(
        self,
        *,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        recall_phase: _MemoryProfileCoordinationCurrentnessPhase,
        observe_phase: _MemoryProfileCoordinationCurrentnessPhase,
    ) -> _MemoryOperationAuthorityInspectionState:
        """Inspect current runtime evidence and both exact grant sets."""

        if (
            not isinstance(app_home, Path)
            or app_home != self.__app_home
            or type(source_roots) is not tuple
            or source_roots != self.__source_roots
            or mounted_runtime is not self.__mounted_runtime
            or type(recall_phase) is not _MemoryProfileCoordinationCurrentnessPhase
            or type(observe_phase) is not _MemoryProfileCoordinationCurrentnessPhase
        ):
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
        try:
            self.__require_host_structure()
            capsules = self.__phase_custodies(
                recall_phase=recall_phase,
                observe_phase=observe_phase,
            )
            authority_states = (
                _inspect_memory_plan_snapshot_authority(
                    app_home=self.__app_home,
                    runtime_snapshot=self.__mounted_runtime.loading_result,
                    snapshot=self.__execution_identity._snapshot_for_plan(self.__recall_plan),
                    plan=self.__recall_plan,
                ),
                _inspect_memory_plan_snapshot_authority(
                    app_home=self.__app_home,
                    runtime_snapshot=self.__mounted_runtime.loading_result,
                    snapshot=self.__execution_identity._snapshot_for_plan(self.__observe_plan),
                    plan=self.__observe_plan,
                ),
            )
            # The grant readers are local, callback-free snapshot reads. Refresh
            # published dependencies afterward so committed changes are seen.
            self.__revalidate_host_and_outer()
            self.__revalidate_phases(
                recall_phase=recall_phase,
                observe_phase=observe_phase,
            )
            current_capsules = self.__phase_custodies(
                recall_phase=recall_phase,
                observe_phase=observe_phase,
            )
            if any(
                current is not captured
                for current, captured in zip(current_capsules, capsules, strict=True)
            ):
                raise _unavailable()
            self.__execution_identity._revalidate_pair_structure(
                recall_plan=self.__recall_plan,
                observe_plan=self.__observe_plan,
            )
        except Exception:
            logger.exception("Memory profile pair currentness inspection failed.")
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
        if any(
            type(state) is not _MemoryOperationAuthorityInspectionState
            for state in authority_states
        ):
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
        if _MemoryOperationAuthorityInspectionState.DENIED in authority_states:
            return _MemoryOperationAuthorityInspectionState.DENIED
        if any(
            state is not _MemoryOperationAuthorityInspectionState.READY
            for state in authority_states
        ):
            return _MemoryOperationAuthorityInspectionState.UNAVAILABLE
        return _MemoryOperationAuthorityInspectionState.READY

    def __phase_custodies(
        self,
        *,
        recall_phase: _MemoryProfileCoordinationCurrentnessPhase,
        observe_phase: _MemoryProfileCoordinationCurrentnessPhase,
    ) -> tuple[object, object]:
        common = (
            self.__app_home,
            self.__source_roots,
            self.__mounted_runtime,
            self.__pair_identity,
            self.__execution_identity,
        )
        return (
            self.__recall._profile_pair_phase_custody(
                snapshot=(*common, self.__recall_plan), phase=recall_phase.value
            ),
            self.__observe._profile_pair_phase_custody(
                snapshot=(*common, self.__observe_plan), phase=observe_phase.value
            ),
        )

    def __require_host_structure(self) -> None:
        if (
            resolve_home(self.__app_home) != self.__app_home
            or any(root.resolve() != root for root in self.__source_roots)
            or len(self.__source_roots) != len(set(self.__source_roots))
        ):
            raise _unavailable()
        self.__execution_identity._revalidate_pair_structure(
            recall_plan=self.__recall_plan,
            observe_plan=self.__observe_plan,
        )
        loading_result = self.__mounted_runtime.loading_result_for_host(
            app_home=self.__app_home,
            source_roots=self.__source_roots,
        )
        if (
            type(loading_result) is not PluginRuntimeLoadingResult
            or loading_result is not self.__mounted_runtime.loading_result
        ):
            raise _unavailable()

    def __revalidate_phases(
        self,
        *,
        recall_phase: _MemoryProfileCoordinationCurrentnessPhase,
        observe_phase: _MemoryProfileCoordinationCurrentnessPhase,
    ) -> None:
        common = (
            self.__app_home,
            self.__source_roots,
            self.__mounted_runtime,
            self.__pair_identity,
            self.__execution_identity,
        )
        self.__recall._revalidate_profile_pair_currentness_seal(
            snapshot=(*common, self.__recall_plan),
            phase=recall_phase.value,
        )
        self.__observe._revalidate_profile_pair_currentness_seal(
            snapshot=(*common, self.__observe_plan),
            phase=observe_phase.value,
        )

    def __revalidate_host_and_outer(self) -> None:
        if (
            resolve_home(self.__app_home) != self.__app_home
            or any(root.resolve() != root for root in self.__source_roots)
            or len(self.__source_roots) != len(set(self.__source_roots))
        ):
            raise _unavailable()
        self.__execution_identity._revalidate_pair(
            recall_plan=self.__recall_plan,
            observe_plan=self.__observe_plan,
        )
        loading_result = self.__mounted_runtime.loading_result_for_host(
            app_home=self.__app_home,
            source_roots=self.__source_roots,
        )
        if (
            type(loading_result) is not PluginRuntimeLoadingResult
            or loading_result is not self.__mounted_runtime.loading_result
        ):
            raise _unavailable()

    def __copy__(self) -> NoReturn:
        raise TypeError(_PAIR_CURRENTNESS_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_PAIR_CURRENTNESS_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_PAIR_CURRENTNESS_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_PAIR_CURRENTNESS_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<Memory profile coordination pair-currentness seal>"


def _seal_memory_profile_coordination_pair_currentness(
    *,
    recall: _PreparedMemoryRecallProfileCoordination,
    observe: _PreparedMemoryObserveProfileCoordination,
) -> _MemoryProfileCoordinationPairCurrentnessSeal:
    """Seal one exact still-ready pair without rederiving either plan."""

    if (
        type(recall) is not _PreparedMemoryRecallProfileCoordination
        or type(observe) is not _PreparedMemoryObserveProfileCoordination
    ):
        raise _unavailable()
    try:
        (
            app_home,
            source_roots,
            mounted_runtime,
            pair_identity,
            execution_identity,
            recall_plan,
            observe_plan,
        ) = recall._capture_profile_pair_currentness_seal(counterpart=observe)
        return _MemoryProfileCoordinationPairCurrentnessSeal(
            _guard=_PAIR_CURRENTNESS_SEAL_GUARD,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            pair_identity=pair_identity,
            recall=recall,
            observe=observe,
            execution_identity=execution_identity,
            recall_plan=recall_plan,
            observe_plan=observe_plan,
        )
    except Exception:
        with suppress(BaseException):
            recall._revoke()
        with suppress(BaseException):
            observe._revoke()
        raise _unavailable() from None
    except BaseException:
        with suppress(BaseException):
            recall._revoke()
        with suppress(BaseException):
            observe._revoke()
        raise
