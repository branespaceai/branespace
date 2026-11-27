"""Process-local ADR-121 Memory ownership across initial Run consent.

The durable challenge intentionally contains no Memory nonce, pin, capsule,
request content, or owner reference.  This module retains the exact objects
prepared before that row commits and permits one transfer only after the
challenge/lifecycle transaction has been strictly read back.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservationIdentity,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
    InitializedSequentialAgentSessionCustody,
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
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _AdmittedMemoryObserveProfilePlan,
    _AdmittedMemoryRecallProfilePlan,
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
from branespace.data_layer.common.memory_corpus.coordination import (
    MemoryActiveGenerationFenceCustody,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunConsumedChallengeClaim,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)

from .currentness import (
    SequentialADR121MemoryPairCurrentness,
    _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair,
)
from .outer_prebinding import (
    _AgentRunSequentialMemoryOuterPrebinding,
)
from .outer_prebinding_cleanup import (
    _SequentialResponseConstructionPrebindingAdmissionMixin,
)

_PREBINDING_GUARD = object()
_INITIAL_OWNER_GUARD = object()
_RUN_CUSTODY_GUARD = object()
_MEMORY_OWNER_UNAVAILABLE = "initial sequential Run Memory owner unavailable."

logger = logging.getLogger(__name__)


class SequentialMemoryPrebindingAdmissionCustody(
    _SequentialResponseConstructionPrebindingAdmissionMixin
):
    """Proof that both distinct ADR-121 admissions preceded final binding.

    This custody can only be minted from the live sequential outer prebinding
    and the two exact admitted plans.  It deliberately accepts no final agent
    binding.  Consuming it later against the finalized coordination pair thus
    proves the admission/preflight phase happened first, without serializing a
    timestamp or inventing a parallel Memory abstraction.
    """

    __slots__ = (
        "_claimed",
        "_lock",
        "_observe_admitted",
        "_observe_plan",
        "_outer_prebinding",
        "_owner_thread_id",
        "_recall_admitted",
        "_recall_plan",
    )

    def __init__(
        self,
        *,
        _guard: object,
        outer_prebinding: _AgentRunSequentialMemoryOuterPrebinding,
        recall_admitted: _AdmittedMemoryRecallProfilePlan,
        observe_admitted: _AdmittedMemoryObserveProfilePlan,
        storage_session=None,
        runtime_observation=None,
    ) -> None:
        if (
            _guard is not _PREBINDING_GUARD
            or type(outer_prebinding) is not _AgentRunSequentialMemoryOuterPrebinding
            or type(recall_admitted) is not _AdmittedMemoryRecallProfilePlan
            or type(observe_admitted) is not _AdmittedMemoryObserveProfilePlan
            or type(recall_admitted.plan) is not PreparedMemoryRecallPlan
            or type(observe_admitted.plan) is not PreparedMemoryObservePlan
        ):
            raise TypeError(_MEMORY_OWNER_UNAVAILABLE)
        outer_prebinding._revalidate_currentness(runtime_observation=runtime_observation)
        recall_admitted._revalidate_for_profile_authority(storage_session=storage_session)
        observe_admitted._revalidate_for_profile_authority(storage_session=storage_session)
        self._outer_prebinding = outer_prebinding
        self._recall_admitted = recall_admitted
        self._observe_admitted = observe_admitted
        self._recall_plan = recall_admitted.plan
        self._observe_plan = observe_admitted.plan
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False
        self._response_construction_fence = None
        self._response_construction_fence_receipt = None
        self._response_construction_source_state = "new"

    def _claim_finalized_pair(
        self,
        *,
        execution_identity: _MemoryProfileCallerExecutionIdentity,
        recall_owner: _PreparedMemoryRecallProfileCoordination,
        observe_owner: _PreparedMemoryObserveProfileCoordination,
    ) -> MemoryActiveGenerationFenceCustody:
        with self._lock:
            if get_ident() != self._owner_thread_id or self._claimed:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            binding, authority, recall_plan, observe_plan = (
                execution_identity._sequential_evidence_structure()
            )
            if (
                recall_plan is not self._recall_plan
                or observe_plan is not self._observe_plan
                or type(binding) is not SequentialAgentRunBinding
                or type(authority) is not SequentialAgentRunAuthorityScope
                or type(recall_owner) is not _PreparedMemoryRecallProfileCoordination
                or type(observe_owner) is not _PreparedMemoryObserveProfileCoordination
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            # The coordination owners authenticate the same pair identity and
            # exact plans when the pair seal is minted immediately afterward.
            generation_fence = self._outer_prebinding._transfer_memory_active_generation_fence_for_initial_challenge()
            self._claimed = True
            return generation_fence

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential Memory prebinding admission custody>"


def _capture_sequential_memory_prebinding_admission_for_initial_challenge(
    *,
    outer_prebinding: _AgentRunSequentialMemoryOuterPrebinding,
    recall_admitted: _AdmittedMemoryRecallProfilePlan,
    observe_admitted: _AdmittedMemoryObserveProfilePlan,
    publication=None,
) -> SequentialMemoryPrebindingAdmissionCustody:
    """Capture the exact post-preflight pair before a final binding exists."""

    try:
        from branespace.app.services.extensions.runtime.mounted.observations import (
            observe_runtime_publications,
        )

        with ExitStack() as lifetime:
            session, observed = None, None
            if publication is not None:
                owner = lifetime.enter_context(
                    publication.storage_provider.phase_session(
                        readonly=True, expected_history=publication.history
                    )
                )
                session, _ = lifetime.enter_context(owner.admitted_read())
                observed = lifetime.enter_context(
                    observe_runtime_publications(
                        outer_prebinding._runtime_publications(), storage_session=session
                    )
                )
            return SequentialMemoryPrebindingAdmissionCustody(
                _guard=_PREBINDING_GUARD,
                outer_prebinding=outer_prebinding,
                recall_admitted=recall_admitted,
                observe_admitted=observe_admitted,
                storage_session=session,
                runtime_observation=observed,
            )
    except Exception:
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialBoundMemoryRuntimeTransfer:
    currentness: SequentialADR121MemoryPairCurrentness = field(repr=False)
    recall_owner: SequentialADR121MemoryRecallOwner = field(repr=False)
    observe_owner: SequentialADR121MemoryObserveOwner = field(repr=False)
    recall_revalidate: Callable[[], str | None] = field(repr=False)


class SequentialBoundMemoryRunCustody:
    """Exact post-readback pair awaiting construction of Run-affine wrappers."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_claimed",
        "_consumed_claim",
        "_envelope",
        "_execution_identity",
        "_lock",
        "_mounted_runtime",
        "_observe_owner",
        "_observe_plan",
        "_owner_thread_id",
        "_pair_seal",
        "_recall_owner",
        "_revoked",
        "_session_custody",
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
        observe_plan: PreparedMemoryObservePlan,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        envelope: _SealedMemoryObserveEnvelope,
        consumed_claim: SequentialRunConsumedChallengeClaim,
        session_custody: InitializedSequentialAgentSessionCustody,
    ) -> None:
        if _guard is not _RUN_CUSTODY_GUARD:
            raise TypeError(_MEMORY_OWNER_UNAVAILABLE)
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._pair_seal = pair_seal
        self._recall_owner = recall_owner
        self._observe_owner = observe_owner
        self._execution_identity = execution_identity
        self._observe_plan = observe_plan
        self._binding = binding
        self._authority_scope = authority_scope
        self._envelope = envelope
        self._consumed_claim = consumed_claim
        self._session_custody = session_custody
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False
        self._revoked = False

    def _build_runtime_owners(
        self,
        *,
        session: InitializedSequentialAgentSessionClaim,
        storage: RunStorage | None = None,
        vault: object | None,
    ) -> _SequentialBoundMemoryRuntimeTransfer:
        """Bind the exact transferred pair to the one consumed Run."""

        with self._lock:
            if (
                get_ident() != self._owner_thread_id
                or self._claimed
                or self._revoked
                or type(session) is not InitializedSequentialAgentSessionClaim
                or storage is not None
                and type(storage) is not RunStorage
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            challenge = self._consumed_claim.challenge
            delegation_scope = session.delegation.scope.payload
            if (
                session.binding is not self._binding
                or session.authority_scope is not self._authority_scope
                or session.job.id != challenge.payload["job_id"]
                or session.run.id != challenge.payload["run_id"]
                or session.delegation.delegation_id != challenge.payload["delegation_id"]
                or delegation_scope["challenge_id"] != challenge.challenge_id
                or delegation_scope["invocation_id"] != challenge.payload["invocation_id"]
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            self._claimed = True

        try:
            currentness = _mint_sequential_adr121_memory_pair_currentness_from_presealed_pair(
                app_home=self._app_home,
                plugin_source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                pair_seal=self._pair_seal,
                recall_prepared_owner=self._recall_owner,
                observe_prepared_owner=self._observe_owner,
                execution_identity=self._execution_identity,
                sequential_binding=self._binding,
                sequential_authority_scope=self._authority_scope,
                run_id=session.run.id,
                host_generation_id=self._binding.payload["host_generation_id"],
            )

            def revalidate_memory(*, storage_session=None, transaction_scope=None) -> str | None:
                result = currentness.inspect_bound_memory_pair_currentness(
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                    binding=self._binding,
                    authority_scope=self._authority_scope,
                    run_id=session.run.id,
                    host_generation_id=self._binding.payload["host_generation_id"],
                )
                if result.ready:
                    return None
                if result.reason_code == "binding_or_authority_changed":
                    return "authority_denied"
                return "unavailable"

            recall = SequentialADR121MemoryRecallOwner(
                app_home=self._app_home,
                plugin_source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                prepared_owner=self._recall_owner,
                command_origin=challenge.payload["command_origin"],
                vault=vault,
                storage=storage,
                revalidate=revalidate_memory,
                revalidate_in_session=revalidate_memory,
                pair_currentness=currentness,
            )
            observe_participant = self._observe_plan.participants[0]
            observe = SequentialADR121MemoryObserveOwner(
                app_home=self._app_home,
                plugin_source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                prepared_owner=self._observe_owner,
                command_origin=challenge.payload["command_origin"],
                vault=vault,
                original_input=self._envelope.request.text_inputs,
                identity=SequentialMemoryObservationIdentity(
                    invocation_id=challenge.payload["invocation_id"],
                    job_id=session.job.id,
                    run_id=session.run.id,
                    agent_provider_id=self._binding.payload["agent_provider_id"],
                    agent_provider_plugin_id=(self._binding.payload["agent_provider_plugin_id"]),
                    binding_digest=self._binding.digest,
                    authority_scope_digest=self._authority_scope.digest,
                    memory_observe_provider_id=(observe_participant.provider.provider_id),
                    memory_plugin_id=(observe_participant.provider.provider_plugin_id),
                    memory_observe_manifest_digest=(
                        observe_participant.provider_activation.manifest_digest
                    ),
                    memory_observe_runtime_artifact_revision=(
                        observe_participant.provider_activation.runtime_artifact_revision
                    ),
                    memory_observe_binding_digest=observe_participant.binding.digest,
                    memory_observe_authority_scope_digest=(
                        observe_participant.authority_scope.digest
                    ),
                    memory_scope_digest=(
                        observe_participant.binding.payload["memory_scope_digest"]
                    ),
                    execution_profile=self._binding.payload["execution_profile"],
                ),
                pair_currentness=currentness,
                presealed_envelope=self._envelope,
            )
            return _SequentialBoundMemoryRuntimeTransfer(
                currentness=currentness,
                recall_owner=recall,
                observe_owner=observe,
                recall_revalidate=revalidate_memory,
            )
        except Exception:
            self._revoke_pair()
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None

    def _revoke_pair(self) -> None:
        with self._lock:
            if self._revoked:
                return
            self._revoked = True
        with suppress(BaseException):
            self._recall_owner._revoke()
        with suppress(BaseException):
            self._observe_owner._revoke()

    def revoke_before_runtime_transfer(self) -> None:
        """Freeze an exact post-readback pair when later composition is uncertain."""

        self._revoke_pair()

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential bound Memory Run custody>"


class SequentialBoundMemoryInitialOwner:
    """Challenge-, generation-, and thread-affine one-use Memory pair owner."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_challenge_id",
        "_envelope",
        "_execution_identity",
        "_generation_fence",
        "_host_generation_id",
        "_lock",
        "_mounted_runtime",
        "_observe_owner",
        "_observe_plan",
        "_owner_thread_id",
        "_pair_seal",
        "_prepare_result",
        "_recall_owner",
        "_source_roots",
        "_state",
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
        generation_fence: MemoryActiveGenerationFenceCustody,
        observe_plan: PreparedMemoryObservePlan,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        prepare_result: SequentialRunPrepareResult,
        envelope: _SealedMemoryObserveEnvelope,
    ) -> None:
        if (
            _guard is not _INITIAL_OWNER_GUARD
            or type(generation_fence) is not MemoryActiveGenerationFenceCustody
        ):
            raise TypeError(_MEMORY_OWNER_UNAVAILABLE)
        generation_fence._require_active()
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._pair_seal = pair_seal
        self._recall_owner = recall_owner
        self._observe_owner = observe_owner
        self._execution_identity = execution_identity
        self._generation_fence = generation_fence
        self._observe_plan = observe_plan
        self._binding = binding
        self._authority_scope = authority_scope
        self._prepare_result = prepare_result
        self._challenge_id = prepare_result.challenge_packet.challenge_id
        self._host_generation_id = binding.payload["host_generation_id"]
        self._envelope = envelope
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._state = "ready"

    @property
    def challenge_id(self) -> str:
        self._require_thread()
        return self._challenge_id

    @property
    def prepare_result(self) -> SequentialRunPrepareResult:
        self._require_thread()
        return self._prepare_result

    def inspect_for_consumption(
        self,
        *,
        challenge: SequentialRunSupervisedChallenge,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        storage_session=None,
        transaction_scope=None,
    ) -> str:
        """Return current, generation_changed, or memory_owner_unavailable."""

        try:
            self._require_thread()
            with self._lock:
                if (
                    self._state != "ready"
                    or prepare_result is not self._prepare_result
                    or binding is not self._binding
                    or authority_scope is not self._authority_scope
                    or challenge.challenge_id != self._challenge_id
                    or challenge.state
                    not in {
                        SequentialRunSupervisedChallengeState.PREPARED,
                        SequentialRunSupervisedChallengeState.APPROVED,
                    }
                ):
                    return "memory_owner_unavailable"
                if (
                    self._mounted_runtime.computer_resources.host_generation_id
                    != self._host_generation_id
                    or binding.payload["host_generation_id"] != self._host_generation_id
                ):
                    return "generation_changed"
                self._generation_fence._require_active()
                validate_sequential_run_challenge_prepare_result(
                    challenge,
                    prepare_result=prepare_result,
                )
                execution_binding, execution_authority, _recall, _observe = (
                    self._execution_identity._sequential_evidence_structure()
                )
                if execution_binding is not binding or execution_authority is not authority_scope:
                    return "memory_owner_unavailable"
                state = self._pair_seal._inspect_agent_execution_pair_currentness(
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                    observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                )
            return (
                "current"
                if state is _MemoryOperationAuthorityInspectionState.READY
                else "memory_owner_unavailable"
            )
        except Exception:
            return "memory_owner_unavailable"

    def claim_for_consumption(
        self,
        *,
        challenge: SequentialRunSupervisedChallenge,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        storage_session=None,
        transaction_scope=None,
    ) -> None:
        """Claim at the lifecycle boundary, without claiming a Memory lane."""

        with self._lock:
            if (
                self.inspect_for_consumption(
                    challenge=challenge,
                    prepare_result=prepare_result,
                    binding=binding,
                    authority_scope=authority_scope,
                    storage_session=storage_session,
                    transaction_scope=transaction_scope,
                )
                != "current"
                or self._state != "ready"
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            self._state = "consumption_claimed"

    def _exact_plans_for_consumption_fence(
        self,
        *,
        prepare_result: SequentialRunPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> tuple[PreparedMemoryRecallPlan, PreparedMemoryObservePlan]:
        """Return only the pair seal's exact plans while custody remains live."""

        self._require_thread()
        with self._lock:
            if (
                self._state not in {"ready", "consumption_claimed"}
                or prepare_result is not self._prepare_result
                or binding is not self._binding
                or authority_scope is not self._authority_scope
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            self._generation_fence._require_active()
            identity, recall_plan, observe_plan = (
                self._pair_seal._execution_identity_evidence_for_join()
            )
            if identity is not self._execution_identity:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            execution_binding, execution_authority, exact_recall, exact_observe = (
                identity._sequential_evidence_structure()
            )
            if (
                execution_binding is not binding
                or execution_authority is not authority_scope
                or recall_plan is not exact_recall
                or observe_plan is not exact_observe
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            return recall_plan, observe_plan

    def transfer_after_readback(
        self,
        *,
        consumed_claim: SequentialRunConsumedChallengeClaim,
        session_custody: InitializedSequentialAgentSessionCustody,
    ) -> SequentialBoundMemoryRunCustody:
        """Transfer only to the exact strict-readback winner."""

        self._require_thread()
        with self._lock:
            challenge = consumed_claim.challenge
            if (
                self._state != "consumption_claimed"
                or consumed_claim.prepare_result is not self._prepare_result
                or challenge.challenge_id != self._challenge_id
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or type(session_custody) is not InitializedSequentialAgentSessionCustody
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            session_custody._require_exact_consumed_challenge(
                challenge=challenge,
                binding=self._binding,
                authority_scope=self._authority_scope,
            )
            run_custody = SequentialBoundMemoryRunCustody(
                _guard=_RUN_CUSTODY_GUARD,
                app_home=self._app_home,
                source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                pair_seal=self._pair_seal,
                recall_owner=self._recall_owner,
                observe_owner=self._observe_owner,
                execution_identity=self._execution_identity,
                observe_plan=self._observe_plan,
                binding=self._binding,
                authority_scope=self._authority_scope,
                envelope=self._envelope,
                consumed_claim=consumed_claim,
                session_custody=session_custody,
            )
            self._generation_fence.release()
            self._state = "transferred"
            return run_custody

    def revoke(self) -> None:
        """Revoke both exact coordinations once on every pretransfer abandon path."""

        with self._lock:
            if self._state in {"revoked", "transferred"}:
                return
            self._state = "revoked"
            generation_fence = self._generation_fence
        with suppress(BaseException):
            generation_fence.release()
        with suppress(BaseException):
            self._recall_owner._revoke()
        with suppress(BaseException):
            self._observe_owner._revoke()

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<sequential bound Memory initial owner>"


def _mint_sequential_bound_memory_initial_owner(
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
    prepare_result: SequentialRunPrepareResult,
    request: AgentRunRequest,
    storage_session=None,
) -> SequentialBoundMemoryInitialOwner:
    """Seal the exact pair and original-input envelope before challenge commit."""

    generation_fence: MemoryActiveGenerationFenceCustody | None = None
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
            or type(prepare_result) is not SequentialRunPrepareResult
            or type(request) is not AgentRunRequest
            or binding.payload["memory_mode"] != "bound"
            or request.payload != prepare_result.plan.payload["request"]
        ):
            raise ValueError
        # Compare the exact text tuple independently; request payload equality
        # above authenticates the complete host request without reconstructing
        # the object that will later enter execution preparation.
        original_input = request.text_goals
        generation_fence = prebinding_admission._claim_finalized_pair(
            execution_identity=execution_identity,
            recall_owner=recall_prepared_owner,
            observe_owner=observe_prepared_owner,
        )
        pair_seal = _seal_memory_profile_coordination_pair_currentness(
            recall=recall_prepared_owner,
            observe=observe_prepared_owner,
            storage_session=storage_session,
        )
        captured_identity, _recall_plan, observe_plan = (
            pair_seal._execution_identity_evidence_for_join()
        )
        if captured_identity is not execution_identity:
            raise ValueError("sequential Memory execution identity drifted")
        currentness_state = pair_seal._inspect_agent_execution_pair_currentness(
            app_home=home,
            source_roots=roots,
            mounted_runtime=mounted_runtime,
            recall_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            observe_phase=_MemoryProfileCoordinationCurrentnessPhase.READY,
            storage_session=storage_session,
        )
        if currentness_state is not _MemoryOperationAuthorityInspectionState.READY:
            raise ValueError(f"sequential Memory pair currentness is {currentness_state.value}")
        envelope = _seal_memory_observe_envelope(
            text_inputs=original_input,
            causal_exclusion_id=prepare_result.plan.payload["invocation_id"],
        )
        owner = SequentialBoundMemoryInitialOwner(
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
        )
        return owner
    except Exception:
        logger.exception("Sequential bound Memory initial-owner seal failed.")
        if generation_fence is not None:
            with suppress(BaseException):
                generation_fence.release()
        with suppress(BaseException):
            recall_prepared_owner._revoke()
        with suppress(BaseException):
            observe_prepared_owner._revoke()
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None


_CONSUMPTION_DISPATCH = tuple(
    (name, vars(SequentialBoundMemoryInitialOwner)[name])
    for name in (
        "_exact_plans_for_consumption_fence",
        "_require_thread",
    )
)

__all__: tuple[str, ...] = ()
