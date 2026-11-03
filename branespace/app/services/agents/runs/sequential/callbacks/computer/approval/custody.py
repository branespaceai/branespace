"""One-use approval consumption and pre-effect invalidation custody."""

from __future__ import annotations

from threading import RLock, get_ident
from typing import TYPE_CHECKING, NoReturn

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalInvalidationCode,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    invalidate_sequential_computer_operation_approval,
    validate_sequential_computer_operation_approval_packet_record,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalStore,
)
from branespace.kernel.ports.substrate.transactions import (
    RollbackVerifyingTransactionManager,
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .errors import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalUnavailable,
)
from .persistence import ApprovalPersistence
from .validation import (
    require_preparation as _require_preparation,
)
from .validation import require_timestamp as _require_timestamp
from .validation import (
    revalidate_approval as _revalidate_approval,
)
from .validation import (
    revalidate_delegation as _revalidate_delegation,
)
from .validation import (
    revalidate_packet as _revalidate_packet,
)
from .validation import (
    revalidate_request as _revalidate_request,
)
from .validation import (
    validate_operation_approval_for_t1 as _validate_operation_approval_for_t1,
)

if TYPE_CHECKING:
    from .approval import SequentialComputerOperationApprovalPreparation

_CUSTODY_GUARD = object()


class _OperationApprovalStructuralInvalid(RuntimeError):
    pass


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
        "_persistence",
    )

    def __init__(
        self,
        *,
        _guard: object,
        packet: SequentialComputerOperationApprovalPacket,
        approval: SequentialComputerOperationApproval,
        approvals: SequentialComputerOperationApprovalStore | None = None,
        transactions: RollbackVerifyingTransactionManager | None = None,
        storage=None,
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
        self._persistence = ApprovalPersistence(
            storage=storage, transactions=transactions, approvals=approvals
        )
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
        storage_phase=None,
    ) -> SequentialComputerOperationApproval:
        """Consume approval once inside the transaction that creates T1 facts."""

        participants = self._persistence.for_phase(storage_phase, scope=scope)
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
        current = participants.approvals.access_by_id(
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
                transactions=participants.transactions,
                scope=scope,
            )
            consumed = participants.approvals.consume_in_current_transaction(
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

    def require_consumed_readback(self, *, storage_phase=None) -> None:
        """Validate exact consumption; the lifecycle acknowledges the T1 commit."""

        participants = self._persistence.for_phase(
            storage_phase, scope=None if storage_phase is None else storage_phase.scope,
        )
        with self._lock:
            self._require_owner_thread()
            consumed = self._consumed
            if not self._claimed or consumed is None:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval consumption is uncertain."
                )
        if participants.approvals.get_by_id(self.approval_id) != consumed:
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
        phase = None
        scope: TransactionScope | None = None
        terminal: SequentialComputerOperationApproval | None = None
        try:
            with self._persistence.write("computer_approval_invalidate") as (phase, active_scope, participants):
                scope = active_scope
                current = participants.approvals.access_by_id(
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
                    persisted = participants.approvals.compare_and_set(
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
                self._persistence.require_rolled_back(phase, scope)
            except Exception as rollback_error:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval invalidation outcome is uncertain."
                ) from rollback_error
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval invalidation outcome is uncertain."
            ) from exc
        try:
            with self._persistence.read("computer_approval_invalidation_readback") as participants:
                if terminal is None or participants.approvals.get_by_id(self.approval_id) != terminal:
                    raise SequentialComputerOperationApprovalOutcomeUnknown(
                        "computer operation approval invalidation readback is uncertain."
                    )
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval invalidation readback is uncertain."
            ) from exc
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

