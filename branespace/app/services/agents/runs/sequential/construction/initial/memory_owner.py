"""Process-local ADR-121 Memory custody for one selected ADR-125 v2 Run."""

from __future__ import annotations

from pathlib import Path
from threading import RLock, get_ident

from branespace.app.services.agents.runs.sequential.construction.memory.runtime_transfer import (
    _consumed_challenge_matches_host,
    _exact_v2_memory_join,
    _mint_sequential_response_construction_bound_memory_initial_owner,  # noqa: F401
    _require_sequential_response_construction_initial_memory_owner_mode,  # noqa: F401
    _revoke_sequential_response_construction_initial_memory_resources,
    _SelectedV2MemoryNontransferable,
    _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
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
    _SealedMemoryObserveEnvelope,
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
)
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    SQLiteMemoryActiveGenerationFenceCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionConsumedChallengeClaim,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)

_INITIAL_OWNER_GUARD = object()
_RUN_CUSTODY_GUARD = object()
_MEMORY_OWNER_UNAVAILABLE = "selected v2 initial sequential Run Memory owner unavailable."


class SequentialResponseConstructionBoundMemoryRunCustody(_SelectedV2MemoryNontransferable):
    """Exact consumed-v2 ADR-121 pair awaiting the later session handoff."""

    __slots__ = (
        "_app_home",
        "_authority_scope",
        "_binding",
        "_challenge_id",
        "_command_origin",
        "_delegation_id",
        "_envelope",
        "_execution_identity",
        "_generation_fence",
        "_invocation_id",
        "_job_id",
        "_lock",
        "_mounted_runtime",
        "_observe_owner",
        "_observe_plan",
        "_owner_thread_id",
        "_pair_seal",
        "_recall_owner",
        "_run_id",
        "_runtime_cleanup_delegate",
        "_runtime_handoff_destination",
        "_runtime_handoff_destination_id",
        "_runtime_handoff_token",
        "_source_roots",
        "_state",
        "_initial_owner",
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
        generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
        observe_plan: PreparedMemoryObservePlan,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        envelope: _SealedMemoryObserveEnvelope,
        challenge_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        delegation_id: str,
        command_origin: str,
        initial_owner: SequentialResponseConstructionBoundMemoryInitialOwner,
    ) -> None:
        if (
            _guard is not _RUN_CUSTODY_GUARD
            or type(initial_owner) is not SequentialResponseConstructionBoundMemoryInitialOwner
            or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            or any(
                type(value) is not str or not value
                for value in (
                    challenge_id,
                    invocation_id,
                    job_id,
                    run_id,
                    delegation_id,
                    command_origin,
                )
            )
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
        self._envelope = envelope
        self._challenge_id = challenge_id
        self._invocation_id = invocation_id
        self._job_id = job_id
        self._run_id = run_id
        self._delegation_id = delegation_id
        self._command_origin = command_origin
        self._initial_owner = initial_owner
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._runtime_cleanup_delegate = None
        self._runtime_handoff_destination = None
        self._runtime_handoff_destination_id = None
        self._runtime_handoff_token = None
        self._state = "ready"
        initial_owner._retain_run_custody_for_transfer(
            custody=self,
            generation_fence=generation_fence,
        )

    @property
    def challenge_id(self) -> str:
        self._require_thread()
        with self._lock:
            if self._state != "ready" or self._recall_owner is None or self._observe_owner is None:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            return self._challenge_id

    def _require_exact_consumed_live_correlation(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        """Join this token-free custody to the exact consumed durable row."""

        self._require_thread()
        with self._lock:
            if (
                self._state != "ready"
                or self._recall_owner is None
                or self._observe_owner is None
                or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or binding is not self._binding
                or authority_scope is not self._authority_scope
                or challenge.challenge_id != self._challenge_id
                or challenge.payload["invocation_id"] != self._invocation_id
                or challenge.payload["job_id"] != self._job_id
                or challenge.payload["run_id"] != self._run_id
                or challenge.payload["delegation_id"] != self._delegation_id
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)

    def _build_runtime_owners(
        self,
        *,
        session: InitializedSequentialAgentSessionClaim,
        event_reader: object,
        vault: object | None,
        destination: object,
    ) -> None:
        """Publish unchanged ADR-121 wrappers into a caller-retained handoff."""

        from branespace.app.services.agents.runs.sequential.construction.memory.runtime_handoff import (
            _publish_sequential_response_construction_memory_runtime_attempt,
        )

        published = _publish_sequential_response_construction_memory_runtime_attempt(
            self,
            session=session,
            event_reader=event_reader,
            vault=vault,
            destination=destination,
        )
        del self, session, event_reader, vault, destination
        if not published:
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None

    def _retain_memory_runtime_for_handoff(
        self,
        *,
        runtime: _SequentialResponseConstructionBoundMemoryRuntimeTransfer,
        destination: object,
        generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
    ) -> None:
        """Retain runtime cleanup before its constructor may return."""

        with self._lock:
            if (
                self._state != "building"
                or self._runtime_cleanup_delegate is not None
                or destination is not self._runtime_handoff_destination
                or type(runtime) is not _SequentialResponseConstructionBoundMemoryRuntimeTransfer
                or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
                or generation_fence is not self._generation_fence
                or runtime._generation_fence is not generation_fence
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            generation_fence._require_active()
            self._runtime_cleanup_delegate = runtime
            self._runtime_handoff_token = runtime._handoff_token
            self._state = "runtime_retained"

    def _acknowledge_memory_runtime_handoff(
        self,
        *,
        destination: object,
        runtime: object,
        token: object,
    ) -> None:
        """Disarm the source only after the exact destination retained runtime."""

        self._require_thread()
        with self._lock:
            if self._state == "transferred":
                if (
                    (
                        destination is self._runtime_handoff_destination
                        or id(destination) == self._runtime_handoff_destination_id
                    )
                    and token is self._runtime_handoff_token
                    and getattr(runtime, "_handoff_token", None) is token
                ):
                    self._clear_transferred_fields()
                    self._runtime_handoff_destination = None
                    self._runtime_cleanup_delegate = None
                    return
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            if (
                self._state != "runtime_published"
                or destination is not self._runtime_handoff_destination
                or runtime is not self._runtime_cleanup_delegate
                or token is not self._runtime_handoff_token
                or getattr(runtime, "_handoff_token", None) is not token
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            self._runtime_handoff_destination_id = id(destination)
            self._state = "transferred"
            self._clear_transferred_fields()
            self._runtime_handoff_destination = None
            self._runtime_cleanup_delegate = None

    def revoke_before_runtime_transfer(self) -> None:
        """Destructively abandon the pair before later session composition."""

        self._revoke_pair(require_owner_thread=True)

    def _revoke_for_live_challenge_registry(self) -> None:
        """Retry destructive pre-runtime cleanup from the registry timer thread."""

        self._revoke_pair(require_owner_thread=False)

    def _revoke_pair(self, *, require_owner_thread: bool) -> None:
        """Independently clear each exact coordination, retaining failures."""

        if require_owner_thread:
            self._require_thread()
        with self._lock:
            if self._state == "revoked":
                return
            runtime = self._runtime_cleanup_delegate
            if runtime is not None:
                if require_owner_thread:
                    runtime._revoke_before_execution_custody()
                else:
                    runtime._revoke_for_live_challenge_registry()
                self._runtime_cleanup_delegate = None
                self._runtime_handoff_destination = None
                self._clear_transferred_fields()
                self._state = "revoked"
                return
            if self._state not in {"ready", "cleanup_pending"}:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            generation_fence = self._generation_fence
            recall = self._recall_owner
            observe = self._observe_owner
        remaining_fence, remaining_recall, remaining_observe = (
            _revoke_sequential_response_construction_initial_memory_resources(
                generation_fence=generation_fence,
                recall=recall,
                observe=observe,
            )
        )
        with self._lock:
            if self._generation_fence is generation_fence:
                self._generation_fence = remaining_fence
            if self._recall_owner is recall:
                self._recall_owner = remaining_recall
            if self._observe_owner is observe:
                self._observe_owner = remaining_observe
            if remaining_fence is None and remaining_recall is None and remaining_observe is None:
                self._clear_transferred_fields()
                self._state = "revoked"
                return
            self._state = "cleanup_pending"
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None

    def _detach_initial_registry_cleanup_delegate_after_live_transfer(self) -> None:
        self._require_thread()
        with self._lock:
            initial_owner = self._initial_owner
            if self._state != "ready" or initial_owner is None:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            with initial_owner._lock:
                if initial_owner._run_cleanup_delegate is not self:
                    raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
                initial_owner._run_cleanup_delegate = None
            self._initial_owner = None

    def _clear_transferred_fields(self) -> None:
        self._app_home = None
        self._source_roots = ()
        self._mounted_runtime = None
        self._pair_seal = None
        self._generation_fence = None
        self._recall_owner = None
        self._observe_owner = None
        self._execution_identity = None
        self._observe_plan = None
        self._binding = None
        self._authority_scope = None
        self._envelope = None
        self._initial_owner = None

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 bound Memory Run custody token=redacted>"


class SequentialResponseConstructionBoundMemoryInitialOwner(_SelectedV2MemoryNontransferable):
    """Challenge-, generation-, and thread-affine selected-v2 Memory owner."""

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
        "_run_cleanup_delegate",
        "_source_fence_receipt",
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
        generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
        observe_plan: PreparedMemoryObservePlan,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        envelope: _SealedMemoryObserveEnvelope,
        source_fence_receipt: object,
        _publication_handoff: object | None = None,
    ) -> None:
        if (
            _guard is not _INITIAL_OWNER_GUARD
            or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
            or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(source_fence_receipt) is not object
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
        self._source_fence_receipt = source_fence_receipt
        self._observe_plan = observe_plan
        self._binding = binding
        self._authority_scope = authority_scope
        self._prepare_result = prepare_result
        self._challenge_id = prepare_result.challenge_packet.challenge_id
        self._host_generation_id = binding.payload["host_generation_id"]
        self._envelope = envelope
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._run_cleanup_delegate = None
        self._state = "ready"
        if _publication_handoff is not None:
            from branespace.app.services.agents.runs.sequential.construction.memory.preparation_handoff import (
                _deposit_response_construction_memory_initial_owner_from_mint,
            )

            if not _deposit_response_construction_memory_initial_owner_from_mint(
                _publication_handoff,
                owner=self,
            ):
                self._revoke_for_live_challenge_registry()
                raise TypeError(_MEMORY_OWNER_UNAVAILABLE) from None

    def _source_generation_fence_for_preparation_ack(self) -> tuple[object, object]:
        self._require_thread()
        with self._lock:
            if self._state != "ready" or self._generation_fence is None:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            return self._generation_fence, self._source_fence_receipt

    def _retain_run_custody_for_transfer(
        self,
        *,
        custody: SequentialResponseConstructionBoundMemoryRunCustody,
        generation_fence: SQLiteMemoryActiveGenerationFenceCustody,
    ) -> None:
        """Deposit the destination before the initial source may clear aliases."""

        with self._lock:
            if (
                type(custody) is not SequentialResponseConstructionBoundMemoryRunCustody
                or type(generation_fence) is not SQLiteMemoryActiveGenerationFenceCustody
                or generation_fence is not self._generation_fence
                or custody._generation_fence is not generation_fence
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            if self._state == "run_retained" and self._run_cleanup_delegate is custody:
                return
            if self._state != "consumption_claimed" or self._run_cleanup_delegate is not None:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            generation_fence._require_active()
            self._run_cleanup_delegate = custody
            self._state = "run_retained"

    @property
    def challenge_id(self) -> str:
        self._require_thread()
        return self._challenge_id

    @property
    def prepare_result(self) -> SequentialRunResponseConstructionPrepareResult:
        self._require_thread()
        with self._lock:
            result = self._prepare_result
            if (
                self._state not in {"ready", "consumption_claimed"}
                or type(result) is not SequentialRunResponseConstructionPrepareResult
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            return result

    def inspect_for_consumption(
        self,
        *,
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> str:
        """Return current, generation_changed, or memory_owner_unavailable."""

        try:
            self._require_thread()
            with self._lock:
                if (
                    self._state != "ready"
                    or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
                    or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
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
                validate_sequential_run_response_construction_challenge_prepare_result(
                    challenge,
                    prepare_result=prepare_result,
                )
                if not _exact_v2_memory_join(
                    prepare_result=prepare_result,
                    binding=binding,
                    authority_scope=authority_scope,
                ):
                    return "memory_owner_unavailable"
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
        challenge: SequentialRunResponseConstructionSupervisedChallenge,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> None:
        """Claim immediately before lifecycle creation, without claiming a lane."""

        with self._lock:
            if (
                self.inspect_for_consumption(
                    challenge=challenge,
                    prepare_result=prepare_result,
                    binding=binding,
                    authority_scope=authority_scope,
                )
                != "current"
                or self._state != "ready"
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            self._state = "consumption_claimed"

    def _exact_plans_for_consumption_fence(
        self,
        *,
        prepare_result: SequentialRunResponseConstructionPrepareResult,
        binding: SequentialAgentRunBinding,
        authority_scope: SequentialAgentRunAuthorityScope,
    ) -> tuple[PreparedMemoryRecallPlan, PreparedMemoryObservePlan]:
        """Return the unchanged ADR-123 plans while exact custody is live."""

        self._require_thread()
        with self._lock:
            if (
                self._state not in {"ready", "consumption_claimed"}
                or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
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
        consumed_claim: SequentialRunResponseConstructionConsumedChallengeClaim,
    ) -> SequentialResponseConstructionBoundMemoryRunCustody:
        """Transfer only the exact consumed-v2 claim retained by this owner."""

        self._require_thread()
        with self._lock:
            if type(consumed_claim) is not SequentialRunResponseConstructionConsumedChallengeClaim:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            challenge = consumed_claim.challenge
            prepare_result = self._prepare_result
            if (
                self._state != "consumption_claimed"
                or type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
                or consumed_claim.prepare_result is not prepare_result
                or challenge.challenge_id != self._challenge_id
                or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
                or not _consumed_challenge_matches_host(
                    challenge=challenge,
                    binding=self._binding,
                    authority_scope=self._authority_scope,
                )
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            run_custody = SequentialResponseConstructionBoundMemoryRunCustody(
                _guard=_RUN_CUSTODY_GUARD,
                app_home=self._app_home,
                source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                pair_seal=self._pair_seal,
                recall_owner=self._recall_owner,
                observe_owner=self._observe_owner,
                execution_identity=self._execution_identity,
                generation_fence=self._generation_fence,
                observe_plan=self._observe_plan,
                binding=self._binding,
                authority_scope=self._authority_scope,
                envelope=self._envelope,
                challenge_id=challenge.challenge_id,
                invocation_id=challenge.payload["invocation_id"],
                job_id=challenge.payload["job_id"],
                run_id=challenge.payload["run_id"],
                delegation_id=challenge.payload["delegation_id"],
                command_origin=challenge.payload["command_origin"],
                initial_owner=self,
            )
            if (
                self._state != "run_retained"
                or self._run_cleanup_delegate is not run_custody
                or run_custody._generation_fence is not self._generation_fence
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            completion_failed = False
            try:
                self._prepare_result = None
                self._generation_fence = None
                self._recall_owner = None
                self._observe_owner = None
                self._clear_sensitive_fields()
                self._state = "transferred"
            except BaseException:
                completion_failed = True
            del consumed_claim, challenge, prepare_result
            if completion_failed:
                del run_custody
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            return run_custody

    def revoke(self) -> None:
        """Retry every exact local owner until pre-live cleanup is proven."""
        self._revoke_for_live_challenge_registry()

    def _revoke_for_live_challenge_registry(self) -> None:
        """Registry-safe destructive cleanup with independently retained failures."""

        with self._lock:
            if self._state == "revoked":
                return
            delegate = self._run_cleanup_delegate
            if delegate is None and self._state == "transferred":
                return
        if delegate is not None:
            delegate._revoke_for_live_challenge_registry()
            with self._lock:
                if self._run_cleanup_delegate is not delegate:
                    raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
                self._run_cleanup_delegate = None
                self._clear_after_cleanup()
                self._state = "revoked"
            return
        with self._lock:
            if self._state not in {"ready", "consumption_claimed", "cleanup_pending"}:
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)
            self._state = "cleanup_pending"
            self._prepare_result = None
            generation_fence = self._generation_fence
            recall = self._recall_owner
            observe = self._observe_owner
            remaining_fence, remaining_recall, remaining_observe = (
                _revoke_sequential_response_construction_initial_memory_resources(
                    generation_fence=generation_fence,
                    recall=recall,
                    observe=observe,
                )
            )
            if self._generation_fence is generation_fence:
                self._generation_fence = remaining_fence
            if self._recall_owner is recall:
                self._recall_owner = remaining_recall
            if self._observe_owner is observe:
                self._observe_owner = remaining_observe
            if (
                self._generation_fence is None
                and remaining_recall is None
                and remaining_observe is None
            ):
                self._clear_after_cleanup()
                self._state = "revoked"
                return
        raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None

    def _clear_after_cleanup(self) -> None:
        self._clear_sensitive_fields()
        self._run_cleanup_delegate = None

    def _clear_sensitive_fields(self) -> None:
        self._app_home = None
        self._source_roots = ()
        self._mounted_runtime = None
        self._pair_seal = None
        self._execution_identity = None
        self._observe_plan = None
        self._binding = None
        self._authority_scope = None
        self._envelope = None
        self._source_fence_receipt = None

    def _require_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 bound Memory initial owner token=redacted>"


__all__: tuple[str, ...] = ()
