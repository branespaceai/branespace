"""Exact private validation helpers for ADR-123 operation approval."""

from __future__ import annotations

import base64
import binascii
from datetime import UTC, datetime
from typing import Protocol
from uuid import RFC_4122, UUID, uuid4

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
    SequentialComputerOperationApproval,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalState,
    validate_sequential_computer_operation_approval_packet_record,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    ComputerExecutionRequest,
)

from .errors import (
    SequentialComputerOperationApprovalUnavailable,
)

OPERATION_APPROVAL_NONCE_BYTES = 32
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_MISSING = object()


class _ApprovalOwnerIdentity(Protocol):
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    worker_generation_id: str


def require_prepared_material(
    *,
    packet: SequentialComputerOperationApprovalPacket,
    approval: SequentialComputerOperationApproval,
    identity: _ApprovalOwnerIdentity,
    delegation: SequentialRunDelegation,
    operation_id: str,
    callback_ordinal: int,
    predicate_ordinal: int,
    presenter_session_id: str | None,
    request: ComputerExecutionRequest,
) -> None:
    validate_sequential_computer_operation_approval_packet_record(
        approval,
        packet=packet,
    )
    plan = packet.plan.payload
    scope = delegation.scope.payload
    if (
        approval.state is not SequentialComputerOperationApprovalState.PREPARED
        or plan["invocation_id"] != identity.invocation_id
        or plan["job_id"] != identity.job_id
        or plan["run_id"] != identity.run_id
        or plan["delegation_id"] != identity.delegation_id
        or plan["worker_generation_id"] != identity.worker_generation_id
        or plan["callback_ordinal"] != callback_ordinal
        or plan["predicate_ordinal"] != predicate_ordinal
        or plan["operation_id"] != operation_id
        or plan["prospective_allowance_ordinal"] != delegation.next_allowance_ordinal
        or plan["request"] != request.payload
        or plan["computer_output_flow_id"] != scope["computer_output_flow_id"]
        or plan["principal_class"] != "current_user"
        or plan["presenter_session_id"] != presenter_session_id
    ):
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation approval material is invalid."
        )


def require_t0_delegation(delegation: SequentialRunDelegation) -> None:
    if (
        delegation.state is not SequentialRunDelegationState.ACTIVE
        or delegation.active_operation_id is not None
        or delegation.allowance_reserved >= delegation.scope.allowance_total
        or delegation.next_allowance_ordinal != delegation.allowance_reserved + 1
    ):
        raise SequentialComputerOperationApprovalUnavailable(
            "computer delegation cannot prepare T0."
        )


def require_preparation(value: object) -> None:
    required = (
        "binding",
        "provider_limits",
        "physical_resource_lock_id",
        "operation_id",
    )
    try:
        for name in required:
            getattr(value, name)
    except Exception as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation preparation is incomplete."
        ) from exc
    generic_methods = (
        "create_operation_approval",
        "validate_operation_approval_for_t1",
    )
    legacy_cli_methods = (
        "create_cli_operation_approval",
        "validate_cli_operation_approval_for_t1",
    )
    if not any(
        all(callable(getattr(value, name, None)) for name in method_pair)
        for method_pair in (generic_methods, legacy_cli_methods)
    ):
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation preparation is incomplete."
        )


def preparation_presenter_session_id(value: object) -> str | None:
    """Return the exact selected presenter pair, preserving legacy CLI fixtures."""

    require_preparation(value)
    if getattr(type(value), "operation_presenter_session_id", _MISSING) is _MISSING:
        return None
    try:
        session_id = value.operation_presenter_session_id
    except Exception as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation presenter selection is unavailable."
        ) from exc
    if session_id is None:
        return None
    try:
        return require_uuid("presenter_session_id", session_id)
    except (TypeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer operation presenter selection is unavailable."
        ) from exc


def create_operation_approval(
    value: object,
    **kwargs: object,
) -> tuple[
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApproval,
]:
    """Invoke the generalized seam or its CLI-only compatibility alias."""

    require_preparation(value)
    method = getattr(value, "create_operation_approval", None)
    if not callable(method):
        method = value.create_cli_operation_approval
    return method(**kwargs)


def validate_operation_approval_for_t1(
    value: object,
    *,
    transactions=None,
    scope=None,
    **kwargs: object,
) -> None:
    """Invoke the generalized seam or its CLI-only compatibility alias."""

    require_preparation(value)
    if "remote_channel" in kwargs["approval"].payload:
        from branespace.app.services.governance.remote_channels.computer_presenter import (
            require_remote_computer_approval,
        )

        require_remote_computer_approval(
            value,
            transactions=transactions,
            scope=scope,
            approval=kwargs["approval"],
            packet=kwargs["packet"],
        )
    method = getattr(value, "validate_operation_approval_for_t1", None)
    if not callable(method):
        method = value.validate_cli_operation_approval_for_t1
    method(**kwargs)


def revalidate_packet(value: object) -> SequentialComputerOperationApprovalPacket:
    if type(value) is not SequentialComputerOperationApprovalPacket:
        raise TypeError("operation approval packet is not exact.")
    snapshot = SequentialComputerOperationApprovalPacket.from_payload(
        value.payload,
        contract_id=value.plan.contract_id,
    )
    if snapshot != value:
        raise TypeError("operation approval packet is invalid.")
    return value


def revalidate_approval(value: object) -> SequentialComputerOperationApproval:
    if type(value) is not SequentialComputerOperationApproval:
        raise TypeError("operation approval is not exact.")
    snapshot = SequentialComputerOperationApproval.from_payload(value.payload)
    if snapshot != value:
        raise TypeError("operation approval is invalid.")
    return value


def revalidate_delegation(value: object) -> SequentialRunDelegation:
    if type(value) is not SequentialRunDelegation:
        raise SequentialComputerOperationApprovalUnavailable("computer delegation is not exact.")
    try:
        snapshot = SequentialRunDelegation.from_payload(value.to_payload())
    except Exception as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer delegation is invalid."
        ) from exc
    if snapshot != value:
        raise SequentialComputerOperationApprovalUnavailable("computer delegation is invalid.")
    return value


def revalidate_request(value: object) -> ComputerExecutionRequest:
    if type(value) is not ComputerExecutionRequest:
        raise SequentialComputerOperationApprovalUnavailable("computer request is not exact.")
    try:
        snapshot = ComputerExecutionRequest.from_payload(
            value.payload,
            contract_id=value.contract_id,
        )
    except Exception as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "computer request is invalid."
        ) from exc
    if snapshot != value:
        raise SequentialComputerOperationApprovalUnavailable("computer request is invalid.")
    return value


def require_transactions(value: object) -> None:
    if any(
        not callable(getattr(value, name, None)) for name in ("transaction", "require_rolled_back")
    ):
        raise TypeError("operation approval transactions are incomplete.")


def require_delegation_store(value: object) -> None:
    if any(not callable(getattr(value, name, None)) for name in ("get", "compare_and_set")):
        raise TypeError("operation approval delegation store is incomplete.")


def require_approval_store(value: object) -> None:
    required = (
        "create_prepared",
        "get_by_id",
        "access_by_id",
        "compare_and_set",
        "consume_in_current_transaction",
    )
    if any(not callable(getattr(value, name, None)) for name in required):
        raise TypeError("operation approval store is incomplete.")


def require_uuid(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ValueError(f"{field_name} must be a canonical RFC 4122 UUID.")
    return value


def require_positive_ordinal(field_name: str, value: object) -> int:
    if type(value) is not int or value < 1:
        raise SequentialComputerOperationApprovalUnavailable(f"{field_name} is invalid.")
    return value


def require_bounded_predicate_ordinal(value: object) -> int:
    if type(value) is not int or not 1 <= value <= 16:
        raise SequentialComputerOperationApprovalUnavailable("predicate_ordinal is invalid.")
    return value


def canonical_nonce(value: object) -> str:
    if type(value) is not bytes or len(value) != OPERATION_APPROVAL_NONCE_BYTES:
        raise SequentialComputerOperationApprovalUnavailable(
            "operation approval nonce entropy is invalid."
        )
    encoded = base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
    try:
        decoded = base64.b64decode(encoded + "=", altchars=b"-_", validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalUnavailable(
            "operation approval nonce entropy is invalid."
        ) from exc
    if decoded != value or len(encoded) != 43:
        raise SequentialComputerOperationApprovalUnavailable(
            "operation approval nonce entropy is invalid."
        )
    return encoded


def require_timestamp(field_name: str, value: object) -> str:
    if type(value) is not str:
        raise SequentialComputerOperationApprovalUnavailable(f"{field_name} is invalid.")
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise SequentialComputerOperationApprovalUnavailable(f"{field_name} is invalid.") from exc
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise SequentialComputerOperationApprovalUnavailable(f"{field_name} is invalid.")
    return value


def utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime(_TIMESTAMP_FORMAT)


def new_uuid() -> str:
    return str(uuid4())


__all__ = ()
