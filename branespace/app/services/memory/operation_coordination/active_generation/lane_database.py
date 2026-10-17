from __future__ import annotations

from collections.abc import Callable
from typing import Any

from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinUnavailable,
    _pin_unavailable,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
)

from .admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MEMORY_PROFILE_PROVIDER_DATABASE_ACTIVATION_GUARD,
    _MEMORY_PROFILE_PROVIDER_DATABASE_ADMISSION_GUARD,
    _MEMORY_PROFILE_PROVIDER_DATABASE_TRANSACTION_GUARD,
    _AdmittedMemoryObserveLane,
    _AdmittedMemoryRecallLane,
    _MemoryProfilePreparedCoordinationOwner,
    _MemoryProfileProviderDatabaseActivationAttempt,
    _MemoryProfileProviderDatabaseTransactionAttempt,
    _PreparedMemoryProfileProviderDatabaseAdmission,
)
from .binding_resolution import _validate_memory_profile_provider_database_snapshot


class _MemoryProfileLaneDatabaseMixin:
    __slots__ = ()

    def _prepare_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
    ) -> _PreparedMemoryProfileProviderDatabaseAdmission:
        """Mint one opaque database admission under this exact effect custody."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise
        admission = _PreparedMemoryProfileProviderDatabaseAdmission(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_ADMISSION_GUARD,
        )
        try:
            prepared_result = capsule._prepare_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            if prepared_result is not None:
                raise _pin_unavailable()
            capsule._revalidate_profile_provider_database_admission_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            current_identity = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
            return admission
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("preparing", "prepared"),
            )
            raise

    def _revalidate_profile_provider_database_admission_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        """Revalidate one registered token without exposing database preparation."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise
        try:
            capsule._revalidate_profile_provider_database_admission_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            current_identity = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("prepared",),
            )
            raise

    def _activate_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        corpus_binding,
    ) -> None:
        self._activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            admitted_lane=admitted_lane,
            admission=admission,
            corpus_binding=corpus_binding,
        )

    def _activate_profile_provider_database_and_retain_terminal_claim_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        corpus_binding,
    ) -> _MemoryProfileProviderDatabaseActivationAttempt:
        """Consume one token while the capsule retains the Task-7 operation."""

        activation_attempt = _MemoryProfileProviderDatabaseActivationAttempt(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_ACTIVATION_GUARD,
        )

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            capsule._activate_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                activation_attempt=activation_attempt,
                corpus_binding=corpus_binding,
            )
            return activation_attempt
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("consuming",),
                activation_attempt=activation_attempt,
            )
            raise

    def _revalidate_active_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> None:
        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            capsule._revalidate_active_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
            current_identity = self._local_claimed_effect_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            if (
                current_identity[0] is not capsule
                or current_identity[1] is not bound_owner
                or current_identity[2] is not participant_seal
                or current_identity[3] != ordinal
            ):
                raise _pin_unavailable()
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active",),
            )
            raise

    def _reserve_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> _MemoryProfileProviderDatabaseTransactionAttempt:
        """Atomically reserve one transaction before the outer facet can close."""

        transaction_attempt = _MemoryProfileProviderDatabaseTransactionAttempt(
            _guard=_MEMORY_PROFILE_PROVIDER_DATABASE_TRANSACTION_GUARD,
        )
        exact_cancellation = False

        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            expected_claim_mode = (
                "recall"
                if self._is_exact_memory_recall_profile_lane_execution_custody(self)
                else "observe"
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                if self._MemoryProfileLaneExecutionCustody__claim_mode != expected_claim_mode:
                    raise _pin_unavailable()
                if self._MemoryProfileLaneExecutionCustody__state in ("releasing", "spent"):
                    exact_cancellation = True
                    raise _pin_unavailable()
                if self._MemoryProfileLaneExecutionCustody__state != "effect_taken":
                    raise _pin_unavailable()
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
                reserved = (
                    capsule._reserve_profile_provider_database_transaction_for_claimed_effect(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=bound_owner,
                        lane_custody=self,
                        participant_seal=participant_seal,
                        ordinal=ordinal,
                        admitted_lane=admitted_lane,
                        admission=admission,
                        transaction_attempt=transaction_attempt,
                    )
                )
                if not reserved:
                    exact_cancellation = True
                    raise _pin_unavailable()
            return transaction_attempt
        except _MemoryActiveGenerationPinUnavailable:
            if not exact_cancellation:
                self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _with_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        work: Callable[[Any], Any],
    ) -> Any:
        """Reserve and run one transaction for compatibility with direct hosts."""

        transaction_attempt = (
            self._reserve_profile_provider_database_transaction_for_claimed_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
                admitted_lane=admitted_lane,
                admission=admission,
            )
        )
        return self._with_reserved_profile_provider_database_transaction_for_claimed_effect(
            _guard=_guard,
            prepared_owner=prepared_owner,
            admitted_lane=admitted_lane,
            admission=admission,
            transaction_attempt=transaction_attempt,
            work=work,
        )

    def _with_reserved_profile_provider_database_transaction_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        transaction_attempt: _MemoryProfileProviderDatabaseTransactionAttempt,
        work: Callable[[Any], Any],
    ) -> Any:
        """Run provider work only under an exact capsule-registered reservation."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_reserved_transaction_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
                transaction_attempt=transaction_attempt,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        # Task 7 records known commit/read/rollback/unknown before this call
        # returns or raises. Keep the capsule live on delegated failure so the
        # profile facet can freeze and retain that terminal evidence first.
        try:
            return capsule._with_reserved_profile_provider_database_transaction_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                transaction_attempt=transaction_attempt,
                work=work,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=(
                    "active",
                    "closing",
                    "closed",
                    "releasing",
                    "spent_pending_transaction",
                ),
                transaction_attempt=transaction_attempt,
            )
            raise

    def _profile_provider_database_failure_is_release_owned_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
    ) -> bool:
        """Classify exact cleanup custody without reviving database authority."""

        try:
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_profile_database_failure_cleanup_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            return capsule._profile_provider_database_failure_is_release_owned_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _close_profile_provider_database_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
        admitted_lane: _AdmittedMemoryRecallLane | _AdmittedMemoryObserveLane,
        admission: _PreparedMemoryProfileProviderDatabaseAdmission,
        interrupt: bool,
        terminal_claim: _MemoryProfileProviderDatabaseActivationAttempt | None = None,
    ) -> MemoryProviderDatabaseOperationSnapshot | None:
        """Close the capsule-owned Task-7 operation and return content-free evidence."""

        try:
            self._require_lane_guard(_guard)
            if type(interrupt) is not bool or (
                terminal_claim is not None
                and type(terminal_claim) is not _MemoryProfileProviderDatabaseActivationAttempt
            ):
                raise _pin_unavailable()
            (
                capsule,
                bound_owner,
                participant_seal,
                ordinal,
            ) = self._local_profile_database_cleanup_identity(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise

        try:
            snapshot = capsule._close_profile_provider_database_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                interrupt=interrupt,
                terminal_claim=terminal_claim,
            )
            if snapshot is None:
                return None
            return _validate_memory_profile_provider_database_snapshot(snapshot)
        except _MemoryActiveGenerationPinUnavailable:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise
        except Exception:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise _pin_unavailable() from None
        except BaseException:
            self._preserve_lane_local_database_failure_or_revoke(
                capsule=capsule,
                prepared_owner=bound_owner,
                participant_seal=participant_seal,
                ordinal=ordinal,
                admitted_lane=admitted_lane,
                admission=admission,
                allowed_states=("active", "closing"),
                terminal_claim=terminal_claim,
            )
            raise

    def _require_current_profile_database_authority_for_claimed_effect(
        self,
        *,
        _guard: object,
        prepared_owner: _MemoryProfilePreparedCoordinationOwner,
    ) -> None:
        try:
            self._require_lane_guard(_guard)
            self._require_lane_prepared_owner(prepared_owner)
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
            with self._MemoryProfileLaneExecutionCustody__lock:
                capsule = self._MemoryProfileLaneExecutionCustody__capsule
                bound_owner = self._MemoryProfileLaneExecutionCustody__prepared_owner
                participant_seal = self._MemoryProfileLaneExecutionCustody__participant_seal
                ordinal = self._MemoryProfileLaneExecutionCustody__ordinal
            capsule._require_current_profile_database_authority_for_claimed_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=bound_owner,
                lane_custody=self,
                participant_seal=participant_seal,
                ordinal=ordinal,
            )
            self._revalidate_claimed_for_effect(
                _guard=_guard,
                prepared_owner=prepared_owner,
            )
        except _MemoryActiveGenerationPinUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _pin_unavailable() from None
        except BaseException:
            self._revoke()
            raise


__all__: tuple[str, ...] = ()
