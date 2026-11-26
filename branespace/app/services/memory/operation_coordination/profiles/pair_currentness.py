"""Atomic ADR-121 Recall/Observe pair-currentness custody."""

from __future__ import annotations

import logging
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from enum import StrEnum
from pathlib import Path
from typing import NoReturn

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.app.services.extensions.runtime.mounted.observations import (
    RuntimePublicationObservation,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_memory_plan_records,
    _MemoryOperationAuthorityInspectionState,
    _snapshot_expectations,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObservePlan,
    PreparedMemoryRecallPlan,
)
from branespace.app.services.memory.operation_coordination.plans.settings import (
    _MemoryPairSettingsObservation,
)
from branespace.app.services.memory.operation_coordination.profiles.coordination import (
    _MemoryProfileCoordinationPairIdentity,
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
    _unavailable,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.ports.governance.authority_storage import (
    RuntimeAuthorityFacts,
    RuntimeAuthorityRequest,
    RuntimeScopedGrantFacts,
)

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
        storage_session=None,
        transaction_scope=None,
        authority_facts=None,
    ) -> _MemoryOperationAuthorityInspectionState:
        """Inspect current runtime evidence and both exact grant sets."""

        try:
            capsules = self._require_agent_execution_pair_custody(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                recall_phase=recall_phase,
                observe_phase=observe_phase,
            )
            with self.__observe_pair(
                capsules,
                storage_session=storage_session,
                transaction_scope=transaction_scope,
                authority_facts=authority_facts,
            ) as (observed, authority_states, settings):
                self.__execution_identity._revalidate_pair(
                    recall_plan=self.__recall_plan,
                    observe_plan=self.__observe_plan,
                    runtime_observation=observed,
                )
                for capsule in capsules:
                    try:
                        capsule._validate_runtime_currentness(
                            runtime_observation=observed,
                            storage_session=storage_session,
                            settings_observation=settings,
                        )
                    except BaseException:
                        capsule._revoke_no_raise()
                        raise
                current_capsules = self.__phase_custodies(
                    recall_phase=recall_phase,
                    observe_phase=observe_phase,
                )
                if any(
                    current is not captured
                    for current, captured in zip(current_capsules, capsules, strict=True)
                ):
                    raise _unavailable()
                self.__require_host_structure()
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

    def _require_agent_execution_pair_custody(
        self,
        *,
        app_home,
        source_roots,
        mounted_runtime,
        recall_phase,
        observe_phase,
    ):
        """Validate sealed local ownership without observing authority."""
        if (
            not isinstance(app_home, Path)
            or app_home != self.__app_home
            or type(source_roots) is not tuple
            or source_roots != self.__source_roots
            or mounted_runtime is not self.__mounted_runtime
            or type(recall_phase) is not _MemoryProfileCoordinationCurrentnessPhase
            or type(observe_phase) is not _MemoryProfileCoordinationCurrentnessPhase
        ):
            raise _unavailable()
        self.__require_host_structure()
        return self.__phase_custodies(recall_phase=recall_phase, observe_phase=observe_phase)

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

    def __pair_inputs(self, capsules):
        runtime = self.__mounted_runtime.loading_result
        publication = runtime._publication_metadata
        if (
            publication is None
            or publication.history is None
            or publication.home != self.__app_home
        ):
            raise _unavailable()
        expectations = tuple(
            _snapshot_expectations(
                self.__execution_identity._snapshot_for_plan(plan),
                plan,
            )
            for plan in (self.__recall_plan, self.__observe_plan)
        )
        grants = tuple(dict.fromkeys(grant for lane in expectations for grant, _ in lane))
        publications = tuple(
            dict.fromkeys(
                (
                    *self.__execution_identity._runtime_publications(),
                    *(value for capsule in capsules for value in capsule._runtime_publications()),
                )
            )
        )
        if not publications or any(value is None for value in publications):
            raise _unavailable()
        return runtime, publication, expectations, grants, publications

    def _capture_agent_execution_authority_request(self, *, recall_phase, observe_phase):
        """Contribute raw selectors to the caller's operation; acquire nothing."""
        self.__require_host_structure()
        capsules = self.__phase_custodies(recall_phase=recall_phase, observe_phase=observe_phase)
        _, publication, _, grants, publications = self.__pair_inputs(capsules)
        oldest = min(
            (value._state.cursor for value in publications), key=lambda value: value.sequence
        )
        return RuntimeAuthorityRequest(
            publication.history, (oldest,), self.__settings_plugin_ids(), grants
        )

    def __settings_plugin_ids(self):
        return tuple(
            dict.fromkeys(
                participant.provider_activation.plugin_id
                for plan in (self.__recall_plan, self.__observe_plan)
                for participant in plan.participants
                if participant.selection.dependency.desired_embedding_settings_revision is not None
            )
        )

    @contextmanager
    def __observe_pair(self, capsules, *, storage_session, transaction_scope, authority_facts=None):
        """Validate the pair in its caller's coherent operation when supplied.

        Standalone consumers acquire the same raw facts here. No plugin handler
        runs in this inspection and no authority survives it.
        """
        runtime, publication, expectations, grants, publications = self.__pair_inputs(capsules)
        with ExitStack() as locks:
            for state in sorted({value._state for value in publications}, key=id):
                locks.enter_context(state.lock)
            for value in publications:
                if value._state.publication is not publication:
                    raise _unavailable()
                value._require_local_identity(
                    runtime_snapshot=runtime,
                    home=self.__app_home,
                    plugin_source_roots=self.__source_roots,
                )
            cursors = tuple(value._state.cursor for value in publications)
            oldest = min(cursors, key=lambda cursor: cursor.sequence)
            request = RuntimeAuthorityRequest(
                publication.history, (oldest,), self.__settings_plugin_ids(), grants
            )
            if authority_facts is not None:
                if (
                    storage_session is not None
                    or transaction_scope is not None
                    or type(authority_facts) is not RuntimeAuthorityFacts
                    or type(authority_facts.request) is not RuntimeAuthorityRequest
                ):
                    raise _unavailable()
                supplied = authority_facts.request
                supplied.__post_init__()
                # An earlier shared cursor covers every pair dependency. A
                # later cursor would omit changes and is never accepted.
                if (
                    len(supplied.runtime_cursors) != 1
                    or supplied.runtime_cursors[0].sequence > oldest.sequence
                    or supplied.runtime_cursors[0].sequence == oldest.sequence
                    and supplied.runtime_cursors[0] != oldest
                ):
                    raise _unavailable()
                request = replace(request, runtime_cursors=supplied.runtime_cursors)
                facts = authority_facts
            elif storage_session is None:
                if transaction_scope is not None:
                    raise _unavailable()
                facts = publication.storage_provider.memory_pair_authority_facts(request)
            else:
                # The caller already owns the complete operation. These are
                # host metadata reads, never a Memory provider callback.
                _require_pair_storage(storage_session, transaction_scope, publication.history)
                facts = _read_pair_in_session(storage_session, transaction_scope, request)
            if (
                type(facts) is not RuntimeAuthorityFacts
                or facts.request != request
                or runtime._publication_metadata is not publication
                or tuple(value.selector for value in facts.scoped_grants) != grants
                or len(facts.runtime_changes) != 1
                or tuple(key for key, _ in facts.settings) != request.settings_plugin_ids
                or facts.permissions is not None
                or facts.identity is not None
            ):
                raise _unavailable()
            records = {value.selector: value.record for value in facts.scoped_grants}
            states = tuple(
                _inspect_memory_plan_records(
                    lane,
                    tuple(records[grant] for grant, _ in lane),
                )
                for lane in expectations
            )
            observed = RuntimePublicationObservation(
                publications,
                cursors,
                facts.runtime_changes * len(publications),
            )
            settings = (
                None
                if storage_session is not None
                else _MemoryPairSettingsObservation(
                    home=self.__app_home,
                    roots=self.__source_roots,
                    runtime=runtime,
                    facts=facts,
                )
            )
            try:
                yield observed, states, settings
                if storage_session is not None:
                    _require_pair_storage(storage_session, transaction_scope, publication.history)
                observed.finish(publish=storage_session is None)
            finally:
                observed.close()
                if settings is not None:
                    settings.close()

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


def _read_pair_in_session(session, scope, request):
    if getattr(type(session), "memory_pair_authority_facts", None) is not None:
        result = session.memory_pair_authority_facts(request, scope=scope)
        if result is not NotImplemented:
            return result
    changes = session.preparation_changes.read(
        cursor=request.runtime_cursors[0], runtime_only=True, scope=scope
    )
    records = session.scoped_permissions.get_current_set_with_event_revisions(
        grants=request.scoped_grants
    )
    settings = tuple(
        (key, session.settings.get(plugin_id=key)) for key in request.settings_plugin_ids
    )
    return RuntimeAuthorityFacts(
        request,
        (changes,),
        settings,
        tuple(
            RuntimeScopedGrantFacts(grant, record, revision)
            for grant, (record, revision) in zip(request.scoped_grants, records, strict=True)
        ),
        None,
        None,
    )


def _require_pair_storage(session, scope, history):
    if session.admitted_history != history:
        raise _unavailable()
    if scope is None:
        session.require_coherent_read()
    else:
        session.require_participant_lifetime(scope)


def _seal_memory_profile_coordination_pair_currentness(
    *,
    recall: _PreparedMemoryRecallProfileCoordination,
    observe: _PreparedMemoryObserveProfileCoordination,
    storage_session=None,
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
        ) = recall._capture_profile_pair_currentness_seal(
            counterpart=observe, storage_session=storage_session
        )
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
