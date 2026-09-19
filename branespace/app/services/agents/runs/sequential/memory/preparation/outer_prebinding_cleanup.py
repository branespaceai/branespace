"""Retryable local cleanup for sequential Memory outer prebinding."""

from __future__ import annotations

from threading import get_ident


class _SequentialResponseConstructionFenceSourceMixin:
    """Selected-v2 source retention for one outer generation fence."""

    __slots__ = ()

    def _deposit_response_construction_outer_source(self, handoff: object | None) -> None:
        if handoff is None:
            return
        from branespace.app.services.agents.runs.sequential.construction.memory.preparation_handoff import (
            _deposit_response_construction_memory_outer_source_from_constructor,
        )

        from .outer_prebinding import (
            _unavailable,
        )

        if not _deposit_response_construction_memory_outer_source_from_constructor(
            handoff,
            outer=self,
        ):
            raise _unavailable()

    def _transfer_memory_active_generation_fence_for_initial_challenge(self) -> object:
        from .outer_prebinding import (
            _unavailable,
        )

        lock = self._AgentRunSequentialMemoryOuterPrebinding__lock
        with lock:
            if self._AgentRunSequentialMemoryOuterPrebinding__state != "live":
                raise _unavailable()
            fence = self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
            if fence is None:
                raise _unavailable()
            fence._require_active()
            self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence = None
            return fence

    def _retain_response_construction_generation_fence(self) -> tuple[object, object]:
        from .outer_prebinding import (
            _unavailable,
        )

        lock = self._AgentRunSequentialMemoryOuterPrebinding__lock
        with lock:
            fence = self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
            if self._AgentRunSequentialMemoryOuterPrebinding__state != "live" or fence is None:
                raise _unavailable()
            fence._require_active()
            receipt = (
                self._AgentRunSequentialMemoryOuterPrebinding__response_construction_fence_receipt
            )
            if receipt is None:
                receipt = object()
                self._AgentRunSequentialMemoryOuterPrebinding__response_construction_fence_receipt = receipt
            return fence, receipt

    def _acknowledge_response_construction_generation_fence_transfer(
        self,
        *,
        fence: object,
        receipt: object,
    ) -> None:
        from .outer_prebinding import (
            _unavailable,
        )

        lock = self._AgentRunSequentialMemoryOuterPrebinding__lock
        with lock:
            current = self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
            expected = (
                self._AgentRunSequentialMemoryOuterPrebinding__response_construction_fence_receipt
            )
            pair = self._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody
            if (
                self._AgentRunSequentialMemoryOuterPrebinding__state != "live"
                or expected is not receipt
            ):
                raise _unavailable()
            if current is None:
                self._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody = None
                return
            if current is not fence:
                raise _unavailable()
            fence._require_active()
            if pair is None:
                self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence = None
                return
        pair._acknowledge_response_construction_admission_transfer()
        with lock:
            if (
                self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
                is not fence
                or self._AgentRunSequentialMemoryOuterPrebinding__response_construction_fence_receipt
                is not receipt
                or self._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody
                is not pair
            ):
                raise _unavailable()
            self._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody = None
            self._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence = None

    def _revoke_for_response_construction_preparation_handoff(self) -> None:
        _revoke_sequential_memory_outer_prebinding_checked(self)


class _SequentialResponseConstructionPairSourceMixin:
    """Aggregate exact selected-v2 Recall/Observe admission cleanup claims."""

    __slots__ = ()

    def _register_response_construction_admission_claim(
        self,
        *,
        role: str,
        claim: object,
    ) -> None:
        from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
            _VolatileMemoryProfilePlanAdmissionClaim,
        )

        from .outer_prebinding import (
            _unavailable,
        )

        ordinal = {"recall": 0, "observe": 1}.get(role)
        if ordinal is None or type(claim) is not _VolatileMemoryProfilePlanAdmissionClaim:
            raise _unavailable()
        lock = self._SequentialMemoryProfileCallerConstructionPairCustody__lock
        with lock:
            claims = self._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims
            if (
                self._SequentialMemoryProfileCallerConstructionPairCustody__state != "ready"
                or type(claims) is not list
                or len(claims) != 2
                or (claims[ordinal] is not None and claims[ordinal] is not claim)
            ):
                raise _unavailable()
            claims[ordinal] = claim

    def _cleanup_response_construction_admission_claims(self) -> None:
        from .outer_prebinding import (
            _unavailable,
        )

        lock = self._SequentialMemoryProfileCallerConstructionPairCustody__lock
        with lock:
            state = self._SequentialMemoryProfileCallerConstructionPairCustody__state
            if state == "revoked":
                return
            if state not in {"assembling", "ready", "transferred", "cleanup_pending"}:
                raise _unavailable()
            self._SequentialMemoryProfileCallerConstructionPairCustody__state = "cleanup_pending"
            claims = tuple(
                self._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims
            )
        failed = False
        for ordinal, claim in enumerate(claims):
            if claim is None:
                continue
            try:
                claim._revoke_for_sequential_response_construction_cleanup()
            except BaseException:
                failed = True
                continue
            with lock:
                retained = self._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims  # noqa: E501
                if retained[ordinal] is claim:
                    retained[ordinal] = None
        if failed:
            raise _unavailable()

    def _acknowledge_response_construction_admission_transfer(self) -> None:
        from .outer_prebinding import (
            _unavailable,
        )

        lock = self._SequentialMemoryProfileCallerConstructionPairCustody__lock
        with lock:
            if self._SequentialMemoryProfileCallerConstructionPairCustody__state == "revoked":
                raise _unavailable()
            self._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims = [
                None,
                None,
            ]
            self._SequentialMemoryProfileCallerConstructionPairCustody__state = "transferred"

    def _complete_response_construction_source_cleanup(self) -> None:
        lock = self._SequentialMemoryProfileCallerConstructionPairCustody__lock
        with lock:
            retained = self._SequentialMemoryProfileCallerConstructionPairCustody__response_construction_admission_claims  # noqa: E501
            if any(claim is not None for claim in retained):
                raise RuntimeError(
                    "sequential agent Memory outer prebinding unavailable."
                ) from None
            self._SequentialMemoryProfileCallerConstructionPairCustody__state = "revoked"


class _SequentialResponseConstructionPrebindingAdmissionMixin:
    """Selected-v2 fence claim that leaves source cleanup armed."""

    __slots__ = (
        "_response_construction_fence",
        "_response_construction_fence_receipt",
        "_response_construction_source_state",
    )

    def _claim_finalized_pair_for_response_construction(
        self,
        *,
        execution_identity: object,
        recall_owner: object,
        observe_owner: object,
    ) -> tuple[object, object]:
        from branespace.app.services.memory.operation_coordination.profiles.coordination import (
            _PreparedMemoryObserveProfileCoordination,
            _PreparedMemoryRecallProfileCoordination,
        )
        from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
            SequentialAgentRunAuthorityScope,
            SequentialAgentRunBinding,
        )

        from .initial_owner import (
            _MEMORY_OWNER_UNAVAILABLE,
        )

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
            retained = self._outer_prebinding._retain_response_construction_generation_fence()
            self._response_construction_fence = retained[0]
            self._response_construction_fence_receipt = retained[1]
            self._response_construction_source_state = "retained"
            self._claimed = True
            return retained

    def _acknowledge_response_construction_initial_owner_transfer(
        self,
        *,
        fence: object,
        receipt: object,
    ) -> None:
        """Clear the outer alias only after its exact destination retained custody."""

        from .initial_owner import (
            _MEMORY_OWNER_UNAVAILABLE,
        )

        with self._lock:
            if (
                get_ident() != self._owner_thread_id
                or self._response_construction_source_state
                not in {"retained", "transfer_pending", "transferred"}
                or self._response_construction_fence_receipt is not receipt
                or (
                    self._response_construction_source_state != "transferred"
                    and self._response_construction_fence is not fence
                )
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            if self._response_construction_source_state == "transferred":
                self._response_construction_fence = None
                return
            outer = self._outer_prebinding
            self._response_construction_source_state = "transfer_pending"
        outer._acknowledge_response_construction_generation_fence_transfer(
            fence=fence,
            receipt=receipt,
        )
        with self._lock:
            if (
                self._response_construction_source_state != "transfer_pending"
                or self._response_construction_fence is not fence
                or self._response_construction_fence_receipt is not receipt
                or self._outer_prebinding is not outer
            ):
                raise RuntimeError(_MEMORY_OWNER_UNAVAILABLE) from None
            self._response_construction_source_state = "transferred"
            self._response_construction_fence = None


def _revoke_sequential_memory_outer_prebinding_checked(owner: object) -> None:
    from .outer_prebinding import (
        _AgentRunSequentialMemoryOuterPrebinding,
    )

    if type(owner) is not _AgentRunSequentialMemoryOuterPrebinding:
        raise TypeError("sequential agent Memory outer prebinding unavailable.") from None
    lock = owner._AgentRunSequentialMemoryOuterPrebinding__lock
    with lock:
        fence = owner._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
        pair = owner._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody
        if (
            owner._AgentRunSequentialMemoryOuterPrebinding__state == "revoked"
            and fence is None
            and pair is None
        ):
            return
        owner._AgentRunSequentialMemoryOuterPrebinding__state = "cleanup_pending"
    if pair is not None:
        pair._cleanup_response_construction_admission_claims()
    if fence is not None:
        fence._release_for_sequential_response_construction_cleanup()
    if pair is not None:
        pair._complete_response_construction_source_cleanup()
    with lock:
        if owner._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence is fence:
            owner._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence = None
        if (
            owner._AgentRunSequentialMemoryOuterPrebinding__memory_active_generation_fence
            is not None
        ):
            raise RuntimeError("sequential agent Memory outer prebinding unavailable.") from None
        owner._AgentRunSequentialMemoryOuterPrebinding__response_construction_fence_receipt = None
        if owner._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody is pair:
            owner._AgentRunSequentialMemoryOuterPrebinding__construction_pair_custody = None
        owner._AgentRunSequentialMemoryOuterPrebinding__state = "revoked"


__all__: tuple[str, ...] = ()
