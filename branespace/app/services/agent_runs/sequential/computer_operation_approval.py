"""Private live T0 ceremony for ADR-123 per-operation computer approval."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import RLock, get_ident
from typing import Any, NoReturn, Protocol

from branespace.kernel.domain.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    approve_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
    invalidate_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_packet_record,
)
from branespace.kernel.domain.agents.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.ports.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.sequential_run_delegations import (
    SequentialRunDelegationStore,
)
from branespace.kernel.ports.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .computer_operation_approval_decisions import (
    _classify_existing_decision,
    _DecisionKind,
    _DecisionOutcome,
)
from .computer_operation_approval_errors import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalDenied,
    SequentialComputerOperationApprovalError,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalUnavailable,
    SequentialComputerOperationDelegationExpired,
)
from .computer_operation_approval_presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
    render_sequential_computer_operation_approval,
)
from .computer_operation_approval_validation import (
    OPERATION_APPROVAL_NONCE_BYTES as _NONCE_BYTES,
)
from .computer_operation_approval_validation import canonical_nonce as _canonical_nonce
from .computer_operation_approval_validation import (
    create_operation_approval as _create_operation_approval,
)
from .computer_operation_approval_validation import new_uuid as _uuid
from .computer_operation_approval_validation import (
    preparation_presenter_session_id as _preparation_presenter_session_id,
)
from .computer_operation_approval_validation import (
    require_approval_store as _require_approval_store,
)
from .computer_operation_approval_validation import (
    require_bounded_predicate_ordinal as _require_bounded_predicate_ordinal,
)
from .computer_operation_approval_validation import (
    require_delegation_store as _require_delegation_store,
)
from .computer_operation_approval_validation import (
    require_positive_ordinal as _require_positive_ordinal,
)
from .computer_operation_approval_validation import (
    require_preparation as _require_preparation,
)
from .computer_operation_approval_validation import (
    require_prepared_material as _require_prepared_material,
)
from .computer_operation_approval_validation import (
    require_t0_delegation as _require_t0_delegation,
)
from .computer_operation_approval_validation import require_timestamp as _require_timestamp
from .computer_operation_approval_validation import (
    require_transactions as _require_transactions,
)
from .computer_operation_approval_validation import require_uuid as _require_uuid
from .computer_operation_approval_validation import (
    revalidate_approval as _revalidate_approval,
)
from .computer_operation_approval_validation import (
    revalidate_delegation as _revalidate_delegation,
)
from .computer_operation_approval_validation import (
    revalidate_packet as _revalidate_packet,
)
from .computer_operation_approval_validation import (
    revalidate_request as _revalidate_request,
)
from .computer_operation_approval_validation import utc_timestamp as _utc_timestamp
from .computer_operation_approval_validation import (
    validate_operation_approval_for_t1 as _validate_operation_approval_for_t1,
)


class SequentialComputerOperationApprovalPresenter(Protocol):
    """One live no-store presenter; returning ``False`` is exact denial."""

    def present(self, packet: SequentialComputerOperationApprovalPacket) -> bool: ...


class _SequentialComputerOperationApprovalClassificationRequired(RuntimeError):
    """A live presenter wake whose durable state must be classified, not mutated."""


class SequentialComputerOperationApprovalPreparation(Protocol):
    """Challenge-token-sealed mounted-resource seam used by T0 and T1."""

    @property
    def binding(self) -> Mapping[str, Any]: ...

    @property
    def provider_limits(self) -> ComputerExecutionLimits: ...

    @property
    def physical_resource_lock_id(self) -> str: ...

    @property
    def operation_id(self) -> str | None: ...

    @property
    def operation_presenter_session_id(self) -> str | None: ...

    def create_operation_approval(
        self,
        *,
        delegation: SequentialRunDelegation,
        approval_id: str,
        worker_generation_id: str,
        callback_ordinal: int,
        predicate_ordinal: int,
        presenter_nonce: str,
        issued_at: str,
        request: ComputerExecutionRequest,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]: ...

    def validate_operation_approval_for_t1(
        self,
        *,
        approval: SequentialComputerOperationApproval,
        packet: SequentialComputerOperationApprovalPacket,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        observed_at: str,
    ) -> None: ...


class SequentialComputerOperationApprovalProcessGate(Protocol):
    """Read-only process-quarantine check used before T0."""

    def is_physical_resource_quarantined(
        self,
        *,
        physical_resource_lock_id: str,
    ) -> bool: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerOperationApprovalOwnerIdentity:
    """Content-free identity of the sole live callback owner."""

    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    worker_generation_id: str

    def __post_init__(self) -> None:
        for field_name in (
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "worker_generation_id",
        ):
            _require_uuid(field_name, getattr(self, field_name))

    def __repr__(self) -> str:
        return "<SequentialComputerOperationApprovalOwnerIdentity redacted>"


class SequentialComputerOperationApprovalCustody:
    """One-use, process-local authority to consume one exact approved record."""

    __slots__ = (
        "_approval",
        "_approvals",
        "_claimed",
        "_consumed",
        "_lock",
        "_owner_thread_id",
        "_packet",
        "_transactions",
    )

    def __init__(
        self,
        *,
        _guard: object,
        packet: SequentialComputerOperationApprovalPacket,
        approval: SequentialComputerOperationApproval,
        approvals: SequentialComputerOperationApprovalStore,
        transactions: RollbackVerifyingTransactionManager,
    ) -> None:
        if _guard is not _CUSTODY_GUARD:
            raise TypeError("operation approval custody must follow exact approval.")
        exact_packet = _revalidate_packet(packet)
        exact_approval = _revalidate_approval(approval)
        validate_sequential_computer_operation_approval_packet_record(
            exact_approval,
            packet=exact_packet,
        )
        if exact_approval.state is not SequentialComputerOperationApprovalState.APPROVED:
            raise TypeError("operation approval custody requires approved state.")
        _require_approval_store(approvals)
        _require_transactions(transactions)
        self._packet = exact_packet
        self._approval = exact_approval
        self._approvals = approvals
        self._transactions = transactions
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._claimed = False
        self._consumed: SequentialComputerOperationApproval | None = None

    @property
    def approval_id(self) -> str:
        return self._approval.approval_id

    @property
    def operation_id(self) -> str:
        return self._approval.payload["operation_id"]

    @property
    def callback_ordinal(self) -> int:
        return self._approval.payload["callback_ordinal"]

    @property
    def predicate_ordinal(self) -> int:
        return self._approval.payload["predicate_ordinal"]

    @property
    def prospective_allowance_ordinal(self) -> int:
        return self._approval.payload["prospective_allowance_ordinal"]

    @property
    def operation_request_commitment(self) -> str:
        return self._approval.payload["operation_request_commitment"]

    def consume_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        preparation: SequentialComputerOperationApprovalPreparation,
        delegation: SequentialRunDelegation,
        request: ComputerExecutionRequest,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval:
        """Consume approval once inside the transaction that creates T1 facts."""

        with self._lock:
            self._require_owner_thread()
            if self._claimed:
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer operation approval custody was already claimed."
                )
            self._claimed = True
        exact_delegation = _revalidate_delegation(delegation)
        exact_request = _revalidate_request(request)
        exact_time = _require_timestamp("transitioned_at", transitioned_at)
        _require_preparation(preparation)
        if (
            preparation.operation_id != self.operation_id
            or exact_delegation.delegation_id != self._approval.payload["delegation_id"]
            or exact_delegation.revision != self._approval.payload["expected_delegation_revision"]
            or exact_delegation.next_allowance_ordinal != self.prospective_allowance_ordinal
        ):
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval changed before T1."
            )
        current = self._approvals.access_by_id(
            scope=scope,
            approval_id=self.approval_id,
            observed_at=exact_time,
        )
        if (
            current is not None
            and current.state is SequentialComputerOperationApprovalState.EXPIRED
        ):
            raise SequentialComputerOperationApprovalExpired(
                "computer operation approval expired before T1."
            )
        if current != self._approval:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval currentness is uncertain."
            )
        try:
            _validate_operation_approval_for_t1(
                preparation,
                approval=self._approval,
                packet=self._packet,
                delegation=exact_delegation,
                request=exact_request,
                observed_at=exact_time,
            )
            consumed = self._approvals.consume_in_current_transaction(
                scope=scope,
                expected=self._approval,
                transitioned_at=exact_time,
            )
        except SequentialComputerOperationApprovalExpired:
            raise
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval could not enter T1."
            ) from exc
        if (
            consumed.state is not SequentialComputerOperationApprovalState.CONSUMED
            or consumed.payload["operation_id"] != self.operation_id
        ):
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval consumption is uncertain."
            )
        self._consumed = consumed
        return consumed

    def require_consumed_readback(self) -> None:
        """Prove the approval consumption after the surrounding T1 commit."""

        with self._lock:
            self._require_owner_thread()
            consumed = self._consumed
            if not self._claimed or consumed is None:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval consumption is uncertain."
                )
        if self._approvals.get_by_id(self.approval_id) != consumed:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval readback is uncertain."
            )

    def invalidate_before_t1(
        self,
        *,
        invalidation_code: SequentialComputerOperationApprovalInvalidationCode,
        transitioned_at: str,
    ) -> SequentialComputerOperationApproval:
        """Terminalize approved custody after one proven pre-T1 failure."""

        if invalidation_code not in {
            SequentialComputerOperationApprovalInvalidationCode.GENERATION_CHANGED,
            SequentialComputerOperationApprovalInvalidationCode.BINDING_CHANGED,
            SequentialComputerOperationApprovalInvalidationCode.DELEGATION_CHANGED,
            SequentialComputerOperationApprovalInvalidationCode.WORKER_UNAVAILABLE,
        }:
            raise ValueError("pre-T1 approval invalidation code is invalid.")
        with self._lock:
            self._require_owner_thread()
            self._claimed = True
        exact_time = _require_timestamp("transitioned_at", transitioned_at)
        scope: TransactionScope | None = None
        terminal: SequentialComputerOperationApproval | None = None
        try:
            with self._transactions.transaction() as active_scope:
                scope = active_scope
                current = self._approvals.access_by_id(
                    scope=active_scope,
                    approval_id=self.approval_id,
                    observed_at=exact_time,
                )
                if current == self._approval:
                    replacement = invalidate_sequential_computer_operation_approval(
                        current,
                        invalidation_code=invalidation_code,
                        transitioned_at=exact_time,
                    )
                    persisted = self._approvals.compare_and_set(
                        scope=active_scope,
                        expected=current,
                        replacement=replacement,
                    )
                    if persisted != replacement:
                        raise _OperationApprovalStructuralInvalid
                    terminal = replacement
                else:
                    terminal = current
        except TransactionOutcomeUnknownError as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval invalidation outcome is uncertain."
            ) from exc
        except Exception as exc:
            try:
                self._transactions.require_rolled_back(scope)
            except Exception as rollback_error:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval invalidation outcome is uncertain."
                ) from rollback_error
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval invalidation outcome is uncertain."
            ) from exc
        if terminal is None or self._approvals.get_by_id(self.approval_id) != terminal:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval invalidation readback is uncertain."
            )
        if (
            terminal.state is SequentialComputerOperationApprovalState.INVALIDATED
            and terminal.invalidation_code is invalidation_code
        ):
            return terminal
        if terminal.state is SequentialComputerOperationApprovalState.EXPIRED:
            raise SequentialComputerOperationApprovalExpired(
                "computer operation approval expired before T1."
            )
        if (
            terminal.state is SequentialComputerOperationApprovalState.INVALIDATED
            and terminal.invalidation_code
            is SequentialComputerOperationApprovalInvalidationCode.RUN_CANCELLED
        ):
            raise SequentialComputerOperationApprovalCancelled(
                "computer operation approval was cancelled before T1."
            )
        raise SequentialComputerOperationApprovalOutcomeUnknown(
            "computer operation approval invalidation currentness is uncertain."
        )

    def _require_owner_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval owner is unavailable."
            )

    def __repr__(self) -> str:
        return "<SequentialComputerOperationApprovalCustody redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("operation approval custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("operation approval custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("operation approval custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("operation approval custody is nonserializable.")


class SequentialComputerOperationApprovalCeremony:
    """Prepare T0, park the live callback, and return only approved custody."""

    __slots__ = (
        "_approvals",
        "_delegations",
        "_identity",
        "_in_flight",
        "_lock",
        "_new_uuid",
        "_nonce_entropy",
        "_owner_thread_id",
        "_presenter",
        "_process_gates",
        "_timestamp_now",
        "_transactions",
    )

    def __init__(
        self,
        *,
        identity: SequentialComputerOperationApprovalOwnerIdentity,
        transactions: RollbackVerifyingTransactionManager,
        delegations: SequentialRunDelegationStore,
        approvals: SequentialComputerOperationApprovalStore,
        process_gates: SequentialComputerOperationApprovalProcessGate,
        presenter: SequentialComputerOperationApprovalPresenter | None = None,
        allow_absent_presenter: bool = False,
        timestamp_now: Callable[[], str] | None = None,
        new_uuid: Callable[[], str] | None = None,
        nonce_entropy: Callable[[], bytes] | None = None,
    ) -> None:
        if type(identity) is not SequentialComputerOperationApprovalOwnerIdentity:
            raise TypeError("operation approval owner identity is not exact.")
        _require_transactions(transactions)
        _require_delegation_store(delegations)
        _require_approval_store(approvals)
        if not callable(getattr(process_gates, "is_physical_resource_quarantined", None)):
            raise TypeError("operation approval process gate is incomplete.")
        if type(allow_absent_presenter) is not bool:
            raise TypeError("operation approval presenter absence policy is invalid.")
        exact_presenter = presenter
        if presenter is None and not allow_absent_presenter:
            exact_presenter = LocalSequentialComputerOperationApprovalPresenter()
        if exact_presenter is not None and not callable(getattr(exact_presenter, "present", None)):
            raise TypeError("operation approval presenter is incomplete.")
        self._identity = identity
        self._transactions = transactions
        self._delegations = delegations
        self._approvals = approvals
        self._process_gates = process_gates
        self._presenter = exact_presenter
        self._timestamp_now = _utc_timestamp if timestamp_now is None else timestamp_now
        self._new_uuid = _uuid if new_uuid is None else new_uuid
        self._nonce_entropy = secrets.token_bytes if nonce_entropy is None else nonce_entropy
        if not all(
            callable(value) for value in (self._timestamp_now, self._new_uuid, self._nonce_entropy)
        ):
            raise TypeError("operation approval clocks or entropy are invalid.")
        self._owner_thread_id = get_ident()
        self._lock = RLock()
        self._in_flight = False

    def approve_operation(
        self,
        *,
        delegation: SequentialRunDelegation,
        preparation: SequentialComputerOperationApprovalPreparation,
        request: ComputerExecutionRequest,
        callback_ordinal: int,
        predicate_ordinal: int,
    ) -> SequentialComputerOperationApprovalCustody:
        """Perform one exact live-presenter T0 ceremony without any T1 fact."""

        self._begin()
        try:
            exact_delegation = _revalidate_delegation(delegation)
            exact_request = _revalidate_request(request)
            _require_positive_ordinal("callback_ordinal", callback_ordinal)
            _require_bounded_predicate_ordinal(predicate_ordinal)
            _require_preparation(preparation)
            selected_presenter_session_id = _preparation_presenter_session_id(preparation)
            if _presenter_session_id(self._presenter) != selected_presenter_session_id:
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer operation presenter selection changed before T0."
                )
            self._require_owner_matches_delegation(exact_delegation)
            _require_t0_delegation(exact_delegation)
            if self._presenter is None:
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer operation presenter is unavailable."
                )
            operation_id = _require_uuid("operation_id", preparation.operation_id)
            revalidated = revalidate_computer_execution_request_against_limits(
                exact_request,
                limits=preparation.provider_limits,
            )
            if revalidated != exact_request:
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer operation request changed before T0."
                )
            physical_lock_id = preparation.physical_resource_lock_id
            if self._physical_resource_is_quarantined(physical_lock_id):
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer resource is quarantined."
                )
            approval_id = _require_uuid("approval_id", self._new_uuid())
            presenter_nonce = _canonical_nonce(self._nonce_entropy(_NONCE_BYTES))
            if self._physical_resource_is_quarantined(physical_lock_id):
                raise SequentialComputerOperationApprovalUnavailable(
                    "computer resource is quarantined."
                )
            packet, prepared = self._insert_prepared(
                delegation=exact_delegation,
                preparation=preparation,
                approval_id=approval_id,
                worker_generation_id=self._identity.worker_generation_id,
                callback_ordinal=callback_ordinal,
                predicate_ordinal=predicate_ordinal,
                presenter_nonce=presenter_nonce,
                request=exact_request,
                operation_id=operation_id,
            )
            try:
                presenter_approved = self._presenter.present(packet)
            except SequentialComputerOperationApprovalCancelled:
                self._decide(
                    delegation=exact_delegation,
                    packet=packet,
                    prepared=prepared,
                    presenter_approved=None,
                )
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation cancellation currentness is uncertain."
                ) from None
            except _SequentialComputerOperationApprovalClassificationRequired:
                decided = self._decide(
                    delegation=exact_delegation,
                    packet=packet,
                    prepared=prepared,
                    presenter_approved=None,
                )
                return SequentialComputerOperationApprovalCustody(
                    _guard=_CUSTODY_GUARD,
                    packet=packet,
                    approval=decided,
                    approvals=self._approvals,
                    transactions=self._transactions,
                )
            except SequentialComputerOperationApprovalOutcomeUnknown:
                raise
            except SequentialComputerOperationApprovalUnavailable as exc:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation presenter custody was lost."
                ) from exc
            except Exception as exc:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation presenter outcome is uncertain."
                ) from exc
            if type(presenter_approved) is not bool:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation presenter outcome is uncertain."
                )
            decided = self._decide(
                delegation=exact_delegation,
                packet=packet,
                prepared=prepared,
                presenter_approved=presenter_approved,
            )
            return SequentialComputerOperationApprovalCustody(
                _guard=_CUSTODY_GUARD,
                packet=packet,
                approval=decided,
                approvals=self._approvals,
                transactions=self._transactions,
            )
        finally:
            with self._lock:
                self._in_flight = False

    def _insert_prepared(
        self,
        *,
        delegation: SequentialRunDelegation,
        preparation: SequentialComputerOperationApprovalPreparation,
        approval_id: str,
        worker_generation_id: str,
        callback_ordinal: int,
        predicate_ordinal: int,
        presenter_nonce: str,
        request: ComputerExecutionRequest,
        operation_id: str,
    ) -> tuple[
        SequentialComputerOperationApprovalPacket,
        SequentialComputerOperationApproval,
    ]:
        scope: TransactionScope | None = None
        packet: SequentialComputerOperationApprovalPacket | None = None
        approval: SequentialComputerOperationApproval | None = None
        expired: SequentialRunDelegation | None = None
        try:
            with self._transactions.transaction() as active_scope:
                scope = active_scope
                current = self._delegations.get(delegation.delegation_id)
                if current != delegation:
                    raise _OperationApprovalCurrentnessChanged
                issued_at = _require_timestamp("issued_at", self._timestamp_now())
                if (
                    current.state is SequentialRunDelegationState.ACTIVE
                    and issued_at >= current.scope.expires_at
                ):
                    expired = expire_sequential_run_delegation_at_access(
                        current,
                        expected_revision=current.revision,
                        observed_at=issued_at,
                    )
                    persisted_delegation = self._delegations.compare_and_set(
                        scope=active_scope,
                        expected_revision=current.revision,
                        expected_state=current.state,
                        replacement=expired,
                    )
                    if persisted_delegation != expired:
                        raise _OperationApprovalStructuralInvalid
                else:
                    packet, approval = _create_operation_approval(
                        preparation,
                        delegation=current,
                        approval_id=approval_id,
                        worker_generation_id=worker_generation_id,
                        callback_ordinal=callback_ordinal,
                        predicate_ordinal=predicate_ordinal,
                        presenter_nonce=presenter_nonce,
                        issued_at=issued_at,
                        request=request,
                    )
                    packet = _revalidate_packet(packet)
                    approval = _revalidate_approval(approval)
                    _require_prepared_material(
                        packet=packet,
                        approval=approval,
                        identity=self._identity,
                        delegation=current,
                        operation_id=operation_id,
                        callback_ordinal=callback_ordinal,
                        predicate_ordinal=predicate_ordinal,
                        presenter_session_id=(_preparation_presenter_session_id(preparation)),
                        request=request,
                    )
                    persisted = self._approvals.create_prepared(
                        scope=active_scope,
                        approval=approval,
                    )
                    if (
                        persisted != approval
                        or self._delegations.get(delegation.delegation_id) != delegation
                    ):
                        raise _OperationApprovalStructuralInvalid
        except TransactionOutcomeUnknownError as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation T0 outcome is uncertain."
            ) from exc
        except SequentialComputerOperationApprovalActiveError as exc:
            self._require_rolled_back(scope)
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "another computer operation approval already owns this Run."
            ) from exc
        except _OperationApprovalCurrentnessChanged as exc:
            self._require_rolled_back(scope)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer delegation changed before T0."
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            self._require_rolled_back(scope)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation T0 is unavailable."
            ) from exc
        if expired is not None:
            if self._delegations.get(delegation.delegation_id) != expired:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer delegation expiry readback is uncertain."
                )
            raise SequentialComputerOperationDelegationExpired(
                "computer delegation expired before operation approval T0."
            )
        if packet is None or approval is None:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation T0 result is uncertain."
            )
        if self._approvals.get_by_id(approval.approval_id) != approval or (
            self._delegations.get(delegation.delegation_id) != delegation
        ):
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation T0 readback is uncertain."
            )
        return packet, approval

    def _decide(
        self,
        *,
        delegation: SequentialRunDelegation,
        packet: SequentialComputerOperationApprovalPacket,
        prepared: SequentialComputerOperationApproval,
        presenter_approved: bool | None,
    ) -> SequentialComputerOperationApproval:
        scope: TransactionScope | None = None
        outcome: _DecisionOutcome | None = None
        try:
            with self._transactions.transaction() as active_scope:
                scope = active_scope
                transitioned_at = _require_timestamp("transitioned_at", self._timestamp_now())
                current = self._approvals.access_by_id(
                    scope=active_scope,
                    approval_id=prepared.approval_id,
                    observed_at=transitioned_at,
                )
                current_delegation = self._delegations.get(delegation.delegation_id)
                outcome = _classify_existing_decision(
                    current=current,
                    current_delegation=current_delegation,
                    expected_delegation=delegation,
                    packet=packet,
                )
                if outcome.kind is _DecisionKind.PREPARED and presenter_approved is not None:
                    assert current is not None
                    replacement = (
                        approve_sequential_computer_operation_approval(
                            current,
                            approval_id=prepared.approval_id,
                            approval_plan_commitment=packet.approval_plan_commitment,
                            presenter_nonce=packet.plan.payload["presenter_nonce"],
                            transitioned_at=transitioned_at,
                        )
                        if presenter_approved
                        else deny_sequential_computer_operation_approval(
                            current,
                            approval_id=prepared.approval_id,
                            approval_plan_commitment=packet.approval_plan_commitment,
                            presenter_nonce=packet.plan.payload["presenter_nonce"],
                            transitioned_at=transitioned_at,
                        )
                    )
                    persisted = self._approvals.compare_and_set(
                        scope=active_scope,
                        expected=current,
                        replacement=replacement,
                    )
                    if persisted != replacement:
                        raise _OperationApprovalStructuralInvalid
                    outcome = _DecisionOutcome(
                        kind=(
                            _DecisionKind.APPROVED if presenter_approved else _DecisionKind.DENIED
                        ),
                        approval=replacement,
                    )
        except TransactionOutcomeUnknownError as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision outcome is uncertain."
            ) from exc
        except SequentialComputerOperationApprovalCompareAndSetError as exc:
            self._require_rolled_back(scope)
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision lost its one-use nonce."
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            self._require_rolled_back(scope)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval decision is unavailable."
            ) from exc
        if outcome is None or outcome.approval is None:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision is uncertain."
            )
        if self._approvals.get_by_id(prepared.approval_id) != outcome.approval:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision readback is uncertain."
            )
        if outcome.kind is _DecisionKind.APPROVED:
            return outcome.approval
        if outcome.kind is _DecisionKind.DENIED:
            raise SequentialComputerOperationApprovalDenied(
                "computer operation approval was denied."
            )
        if outcome.kind is _DecisionKind.EXPIRED:
            raise SequentialComputerOperationApprovalExpired("computer operation approval expired.")
        if outcome.kind is _DecisionKind.CANCELLED:
            raise SequentialComputerOperationApprovalCancelled(
                "computer operation approval was cancelled."
            )
        if outcome.kind is _DecisionKind.UNAVAILABLE:
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval is no longer current."
            )
        raise SequentialComputerOperationApprovalOutcomeUnknown(
            "computer operation approval decision is uncertain."
        )

    def _require_owner_matches_delegation(
        self,
        delegation: SequentialRunDelegation,
    ) -> None:
        scope = delegation.scope.payload
        if (
            scope["invocation_id"] != self._identity.invocation_id
            or scope["job_id"] != self._identity.job_id
            or scope["run_id"] != self._identity.run_id
            or scope["delegation_id"] != self._identity.delegation_id
        ):
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval owner changed."
            )

    def owns_live_callback(
        self,
        *,
        identity: SequentialComputerOperationApprovalOwnerIdentity,
        process_gates: object,
    ) -> bool:
        """Prove exact owner and process-gate affinity at composition time."""

        return (
            get_ident() == self._owner_thread_id
            and type(identity) is SequentialComputerOperationApprovalOwnerIdentity
            and identity == self._identity
            and process_gates is self._process_gates
        )

    def _physical_resource_is_quarantined(self, physical_lock_id: object) -> bool:
        if type(physical_lock_id) is not str or not physical_lock_id:
            raise SequentialComputerOperationApprovalUnavailable(
                "computer resource identity is unavailable."
            )
        try:
            result = self._process_gates.is_physical_resource_quarantined(
                physical_resource_lock_id=physical_lock_id,
            )
        except Exception as exc:
            raise SequentialComputerOperationApprovalUnavailable(
                "computer resource quarantine is unavailable."
            ) from exc
        if type(result) is not bool:
            raise SequentialComputerOperationApprovalUnavailable(
                "computer resource quarantine is unavailable."
            )
        return result

    def _begin(self) -> None:
        with self._lock:
            if get_ident() != self._owner_thread_id or self._in_flight:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval owner is unavailable."
                )
            self._in_flight = True

    def _require_rolled_back(self, scope: TransactionScope | None) -> None:
        try:
            self._transactions.require_rolled_back(scope)
        except Exception as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval rollback is uncertain."
            ) from exc

    def __repr__(self) -> str:
        return "<SequentialComputerOperationApprovalCeremony redacted>"


class _OperationApprovalCurrentnessChanged(RuntimeError):
    pass


class _OperationApprovalStructuralInvalid(RuntimeError):
    pass


_CUSTODY_GUARD = object()


def _presenter_session_id(
    presenter: SequentialComputerOperationApprovalPresenter | None,
) -> str | None:
    try:
        value = getattr(presenter, "presenter_session_id", None)
    except Exception as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation presenter selection is unavailable."
        ) from exc
    if value is None:
        return None
    try:
        return _require_uuid("presenter_session_id", value)
    except (TypeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation presenter selection is unavailable."
        ) from exc


__all__ = (
    "LocalSequentialComputerOperationApprovalPresenter",
    "SequentialComputerOperationApprovalCancelled",
    "SequentialComputerOperationApprovalCeremony",
    "SequentialComputerOperationApprovalCustody",
    "SequentialComputerOperationApprovalDenied",
    "SequentialComputerOperationDelegationExpired",
    "SequentialComputerOperationApprovalError",
    "SequentialComputerOperationApprovalExpired",
    "SequentialComputerOperationApprovalOutcomeUnknown",
    "SequentialComputerOperationApprovalOwnerIdentity",
    "SequentialComputerOperationApprovalUnavailable",
    "render_sequential_computer_operation_approval",
)
