"""Private live T0 ceremony for ADR-123 per-operation computer approval."""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import RLock, get_ident
from typing import Any, Protocol

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
    expire_sequential_run_delegation_at_access,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalPacket,
    approve_sequential_computer_operation_approval,
    deny_sequential_computer_operation_approval,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)
from branespace.kernel.domain.computer.resources.execution_limits_policies import (
    ComputerExecutionLimits,
    revalidate_computer_execution_request_against_limits,
)
from branespace.kernel.ports.agents.sequential_computer_operation_approvals import (
    SequentialComputerOperationApprovalActiveError,
    SequentialComputerOperationApprovalCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScope,
)

from .custody import (
    _CUSTODY_GUARD,
)
from .custody import (
    SequentialComputerOperationApprovalCustody as SequentialComputerOperationApprovalCustody,
)
from .decisions import (
    _classify_existing_decision,
    _DecisionKind,
    _DecisionOutcome,
)
from .errors import (
    SequentialComputerOperationApprovalCancelled,
    SequentialComputerOperationApprovalDenied,
    SequentialComputerOperationApprovalError,
    SequentialComputerOperationApprovalExpired,
    SequentialComputerOperationApprovalOutcomeUnknown,
    SequentialComputerOperationApprovalUnavailable,
    SequentialComputerOperationDelegationExpired,
)
from .persistence import ApprovalPersistence
from .presenter import (
    LocalSequentialComputerOperationApprovalPresenter,
    render_sequential_computer_operation_approval,
)
from .validation import (
    OPERATION_APPROVAL_NONCE_BYTES as _NONCE_BYTES,
)
from .validation import canonical_nonce as _canonical_nonce
from .validation import (
    create_operation_approval as _create_operation_approval,
)
from .validation import new_uuid as _uuid
from .validation import (
    preparation_presenter_session_id as _preparation_presenter_session_id,
)
from .validation import (
    require_bounded_predicate_ordinal as _require_bounded_predicate_ordinal,
)
from .validation import (
    require_positive_ordinal as _require_positive_ordinal,
)
from .validation import (
    require_preparation as _require_preparation,
)
from .validation import (
    require_prepared_material as _require_prepared_material,
)
from .validation import (
    require_t0_delegation as _require_t0_delegation,
)
from .validation import require_timestamp as _require_timestamp
from .validation import require_uuid as _require_uuid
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
from .validation import utc_timestamp as _utc_timestamp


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


class SequentialComputerOperationApprovalCeremony:
    """Prepare T0, park the live callback, and return only approved custody."""

    __slots__ = (
        "_identity",
        "_in_flight",
        "_lock",
        "_new_uuid",
        "_nonce_entropy",
        "_owner_thread_id",
        "_presenter",
        "_process_gates",
        "_timestamp_now",
        "_persistence",
    )

    def __init__(
        self,
        *,
        identity: SequentialComputerOperationApprovalOwnerIdentity,
        storage,
        process_gates: SequentialComputerOperationApprovalProcessGate,
        presenter: SequentialComputerOperationApprovalPresenter | None = None,
        allow_absent_presenter: bool = False,
        timestamp_now: Callable[[], str] | None = None,
        new_uuid: Callable[[], str] | None = None,
        nonce_entropy: Callable[[], bytes] | None = None,
    ) -> None:
        if type(identity) is not SequentialComputerOperationApprovalOwnerIdentity:
            raise TypeError("operation approval owner identity is not exact.")
        self._persistence = ApprovalPersistence(storage=storage)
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
                    storage=self._persistence.storage,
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
                storage=self._persistence.storage,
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
        phase = None
        scope: TransactionScope | None = None
        packet: SequentialComputerOperationApprovalPacket | None = None
        approval: SequentialComputerOperationApproval | None = None
        expired: SequentialRunDelegation | None = None
        try:
            with self._persistence.write("computer_approval_prepare") as (
                phase,
                active_scope,
                participants,
            ):
                scope = active_scope
                current = participants.delegations.get(delegation.delegation_id)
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
                    persisted_delegation = participants.delegations.compare_and_set(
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
                    persisted = participants.approvals.create_prepared(
                        scope=active_scope,
                        approval=approval,
                    )
                    if (
                        persisted != approval
                        or participants.delegations.get(delegation.delegation_id) != delegation
                    ):
                        raise _OperationApprovalStructuralInvalid
        except TransactionOutcomeUnknownError as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation T0 outcome is uncertain."
            ) from exc
        except SequentialComputerOperationApprovalActiveError as exc:
            self._require_rolled_back(scope, phase=phase)
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "another computer operation approval already owns this Run."
            ) from exc
        except _OperationApprovalCurrentnessChanged as exc:
            self._require_rolled_back(scope, phase=phase)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer delegation changed before T0."
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            self._require_rolled_back(scope, phase=phase)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation T0 is unavailable."
            ) from exc
        try:
            with self._persistence.read("computer_approval_prepare_readback") as participants:
                current_delegation = participants.delegations.get(delegation.delegation_id)
                current_approval = (
                    None
                    if approval is None
                    else participants.approvals.get_by_id(approval.approval_id)
                )
        except Exception as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation T0 readback is uncertain."
            ) from exc
        if expired is not None:
            if current_delegation != expired:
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
        if current_approval != approval or (current_delegation != delegation):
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
        if presenter_approved is None:
            # Stop has already invalidated the packet and revoked its delegation in one
            # transaction. Reading that proof must work while another writer is active.
            try:
                with self._persistence.read("computer_approval_cancellation_readback") as records:
                    existing = _classify_existing_decision(
                        current=records.approvals.get_by_id(prepared.approval_id),
                        current_delegation=records.delegations.get(delegation.delegation_id),
                        expected_delegation=delegation,
                        packet=packet,
                    )
            except Exception as exc:
                raise SequentialComputerOperationApprovalOutcomeUnknown(
                    "computer operation approval classification is uncertain."
                ) from exc
            if existing.kind is _DecisionKind.CANCELLED:
                raise SequentialComputerOperationApprovalCancelled(
                    "computer operation approval was cancelled."
                )
        phase = None
        scope: TransactionScope | None = None
        outcome: _DecisionOutcome | None = None
        try:
            with self._persistence.write("computer_approval_decide") as (
                phase,
                active_scope,
                participants,
            ):
                scope = active_scope
                transitioned_at = _require_timestamp("transitioned_at", self._timestamp_now())
                current = participants.approvals.access_by_id(
                    scope=active_scope,
                    approval_id=prepared.approval_id,
                    observed_at=transitioned_at,
                )
                current_delegation = participants.delegations.get(delegation.delegation_id)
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
                    persisted = participants.approvals.compare_and_set(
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
            self._require_rolled_back(scope, phase=phase)
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision lost its one-use nonce."
            ) from exc
        except SequentialComputerOperationApprovalOutcomeUnknown:
            raise
        except Exception as exc:
            self._require_rolled_back(scope, phase=phase)
            raise SequentialComputerOperationApprovalUnavailable(
                "computer operation approval decision is unavailable."
            ) from exc
        if outcome is None or outcome.approval is None:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision is uncertain."
            )
        try:
            with self._persistence.read("computer_approval_decision_readback") as participants:
                current_approval = participants.approvals.get_by_id(prepared.approval_id)
        except Exception as exc:
            raise SequentialComputerOperationApprovalOutcomeUnknown(
                "computer operation approval decision readback is uncertain."
            ) from exc
        if current_approval != outcome.approval:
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

    def _require_rolled_back(self, scope: TransactionScope | None, *, phase=None) -> None:
        try:
            self._persistence.require_rolled_back(phase, scope)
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
