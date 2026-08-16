"""Checked process-local Memory capsule cleanup for selected response construction."""

from __future__ import annotations


class _MemoryProfileSelectedCleanupMixin:
    """Own retryable retirement of the exact capsule's process-local authorities."""

    __slots__ = ()

    def _revoke_for_sequential_response_construction_cleanup(self) -> None:
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _pin_unavailable,
        )

        if not self._response_construction_cleanup_attempt():
            raise _pin_unavailable() from None

    def _response_construction_cleanup_attempt(self) -> bool:
        """Retire exact local authorities; never claim a provider effect was cancelled."""

        from branespace.app.services.memory.operation_authority.caller_owners import (
            _FinalizedMemoryObserveCallerSeal,
            _FinalizedMemoryRecallCallerSeal,
        )
        from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
            _VolatileMemoryActiveGenerationPin,
            _VolatileMemorySemanticInvocationClaim,
        )

        capsule = self
        lock = capsule._VolatileMemoryProfilePlanCoordinationCapsule__lock
        try:
            with lock:
                state = capsule._VolatileMemoryProfilePlanCoordinationCapsule__state
                if state not in {
                    "unbound",
                    "ready",
                    "prepared",
                    "claimed",
                    "revoking",
                    "revoked",
                    "cleanup_pending",
                }:
                    return False
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state = "cleanup_pending"
                lane_custodies = (
                    capsule._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies
                )
                admissions = (
                    capsule._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody
                )
                caller_seal = capsule._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal
            failed = not capsule._revoke_profile_provider_databases_for_sequential_response_construction_cleanup()
            if type(lane_custodies) is tuple:
                for lane_custody in lane_custodies:
                    try:
                        lane_custody._revoke_from_capsule()
                    except BaseException:
                        failed = True
            for admission in admissions:
                active_pin = admission.active_pin
                semantic_claim = admission.semantic_claim
                if type(active_pin) is _VolatileMemoryActiveGenerationPin:
                    try:
                        active_pin._revoke()
                    except BaseException:
                        failed = True
                if type(semantic_claim) is _VolatileMemorySemanticInvocationClaim:
                    try:
                        semantic_claim._revoke()
                    except BaseException:
                        failed = True
            if type(caller_seal) in {
                _FinalizedMemoryRecallCallerSeal,
                _FinalizedMemoryObserveCallerSeal,
            }:
                try:
                    caller_seal._revoke()
                except BaseException:
                    failed = True
            if failed:
                return False
            with lock:
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__admissions = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__caller_seal = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__execution_identity = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__lanes = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__lane_execution_custodies = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__owner = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__participant_seals = ()
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__prepared_owner = None
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__state = "revoked"
            return True
        except BaseException:
            return False


__all__: tuple[str, ...] = ()
