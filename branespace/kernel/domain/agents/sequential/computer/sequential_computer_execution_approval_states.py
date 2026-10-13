"""Durable per-operation approval state for the ADR-123 sequential profile."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegation,
    SequentialRunDelegationState,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_execution_approval_plans import (
    SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS,
    SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_SCHEMA_ID,
    SequentialComputerOperationApprovalPacket,
    SequentialComputerOperationApprovalValidationError,
    _commitments_equal,
    _optional_time,
    _presenter_pair,
    _require_fingerprint,
    _require_hmac_sha256,
    _require_nonce,
    _require_optional_uuid,
    _revalidate_packet,
    _time,
    sequential_computer_operation_approval_fingerprint,
    validate_sequential_computer_operation_approval_packet_commitments,
    validate_sequential_computer_operation_approval_plan_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    exact_object,
    freeze,
    integer,
    schema,
    strict_json_snapshot,
    uuid,
)
from branespace.kernel.domain.extensions.runtime import Job, Run
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER

__all__ = (
    "SequentialComputerOperationApproval",
    "SequentialComputerOperationApprovalInvalidationCode",
    "SequentialComputerOperationApprovalState",
    "approve_sequential_computer_operation_approval",
    "consume_sequential_computer_operation_approval",
    "deny_sequential_computer_operation_approval",
    "expire_sequential_computer_operation_approval",
    "invalidate_sequential_computer_operation_approval",
    "new_prepared_sequential_computer_operation_approval",
    "pending_computer_approval_matches_root",
    "validate_sequential_computer_operation_approval_for_t1",
    "validate_sequential_computer_operation_approval_packet_record",
    "validate_sequential_computer_operation_approval_payload",
)

_APPROVAL_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "approval_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "worker_generation_id",
        "callback_ordinal",
        "predicate_ordinal",
        "expected_delegation_revision",
        "operation_id",
        "prospective_allowance_ordinal",
        "operation_request_commitment",
        "approval_plan_commitment",
        "fingerprint",
        "presenter_session_id",
        "presenter_nonce",
        "presenter_id",
        "approval_method",
        "state",
        "issued_at",
        "expires_at",
        "state_changed_at",
        "approved_at",
        "consumed_at",
        "invalidation_code",
    }
)


class SequentialComputerOperationApprovalState(StrEnum):
    PREPARED = "prepared"
    APPROVED = "approved"
    CONSUMED = "consumed"
    EXPIRED = "expired"
    INVALIDATED = "invalidated"


class SequentialComputerOperationApprovalInvalidationCode(StrEnum):
    PRESENTER_DENIED = "presenter_denied"
    RUN_CANCELLED = "run_cancelled"
    GENERATION_CHANGED = "generation_changed"
    BINDING_CHANGED = "binding_changed"
    DELEGATION_CHANGED = "delegation_changed"
    WORKER_UNAVAILABLE = "worker_unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialComputerOperationApproval:
    """Content-free durable T0 state; never standalone execution authority."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "payload",
            validate_sequential_computer_operation_approval_payload(self.payload),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialComputerOperationApproval:
        return cls(payload)

    @property
    def approval_id(self) -> str:
        return self.payload["approval_id"]

    @property
    def state(self) -> SequentialComputerOperationApprovalState:
        return SequentialComputerOperationApprovalState(self.payload["state"])

    @property
    def invalidation_code(
        self,
    ) -> SequentialComputerOperationApprovalInvalidationCode | None:
        value = self.payload["invalidation_code"]
        return None if value is None else SequentialComputerOperationApprovalInvalidationCode(value)


def new_prepared_sequential_computer_operation_approval(
    packet: SequentialComputerOperationApprovalPacket,
    *,
    challenge_token: str,
    delegation: SequentialRunDelegation,
    presenter_session_expires_at: str | None = None,
) -> SequentialComputerOperationApproval:
    exact_packet = _revalidate_packet(packet)
    validate_sequential_computer_operation_approval_packet_commitments(
        exact_packet,
        challenge_token=challenge_token,
    )
    validate_sequential_computer_operation_approval_plan_delegation(
        exact_packet.plan,
        delegation=delegation,
        presenter_session_expires_at=presenter_session_expires_at,
    )
    plan = exact_packet.plan.payload
    from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
        REMOTE_COMPUTER_APPROVAL_SCHEMA_ID,
    )

    remote = "remote_channel" in plan
    presenter_id, approval_method = _presenter_pair(plan["presenter_session_id"], remote=remote)
    return SequentialComputerOperationApproval(
        {
            "schema_id": REMOTE_COMPUTER_APPROVAL_SCHEMA_ID
            if remote
            else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_SCHEMA_ID,
            **(
                {"remote_channel": plan["remote_channel"], "presenter_decision_proof_digest": None}
                if remote
                else {}
            ),
            "schema_version": 1,
            "approval_id": plan["approval_id"],
            "invocation_id": plan["invocation_id"],
            "job_id": plan["job_id"],
            "run_id": plan["run_id"],
            "delegation_id": plan["delegation_id"],
            "worker_generation_id": plan["worker_generation_id"],
            "callback_ordinal": plan["callback_ordinal"],
            "predicate_ordinal": plan["predicate_ordinal"],
            "expected_delegation_revision": plan["expected_delegation_revision"],
            "operation_id": plan["operation_id"],
            "prospective_allowance_ordinal": plan["prospective_allowance_ordinal"],
            "operation_request_commitment": plan["operation_request_commitment"],
            "approval_plan_commitment": exact_packet.approval_plan_commitment,
            "fingerprint": exact_packet.fingerprint,
            "presenter_session_id": plan["presenter_session_id"],
            "presenter_nonce": plan["presenter_nonce"],
            "presenter_id": presenter_id,
            "approval_method": approval_method,
            "state": SequentialComputerOperationApprovalState.PREPARED.value,
            "issued_at": plan["issued_at"],
            "expires_at": plan["expires_at"],
            "state_changed_at": plan["issued_at"],
            "approved_at": None,
            "consumed_at": None,
            "invalidation_code": None,
        }
    )


def validate_sequential_computer_operation_approval_payload(value: Any) -> Mapping[str, Any]:
    from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
        REMOTE_COMPUTER_APPROVAL_SCHEMA_ID,
    )
    from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
        sha256,
    )
    from branespace.kernel.domain.governance.remote_channels import require_remote_approval_context

    value = strict_json_snapshot(value, "computer operation approval")
    remote = (
        isinstance(value, Mapping) and value.get("schema_id") == REMOTE_COMPUTER_APPROVAL_SCHEMA_ID
    )
    payload = exact_object(
        value,
        _APPROVAL_FIELDS
        | ({"remote_channel", "presenter_decision_proof_digest"} if remote else set()),
        "computer operation approval",
    )
    schema(
        payload,
        REMOTE_COMPUTER_APPROVAL_SCHEMA_ID
        if remote
        else SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_SCHEMA_ID,
    )
    if remote:
        require_remote_approval_context(payload["remote_channel"])
        proof = payload["presenter_decision_proof_digest"]
        if (
            payload["state"] in ("approved", "consumed")
            or payload["invalidation_code"] == "presenter_denied"
        ):
            sha256("presenter_decision_proof_digest", proof)
        elif proof is not None:
            if payload["approved_at"] is None:
                raise SequentialComputerOperationApprovalValidationError("unexpected remote proof")
            sha256("presenter_decision_proof_digest", proof)
    for field_name in (
        "approval_id",
        "invocation_id",
        "job_id",
        "run_id",
        "delegation_id",
        "worker_generation_id",
        "operation_id",
    ):
        uuid(field_name, payload[field_name])
    integer("callback_ordinal", payload["callback_ordinal"], minimum=1)
    integer("predicate_ordinal", payload["predicate_ordinal"], minimum=1, maximum=16)
    integer(
        "expected_delegation_revision",
        payload["expected_delegation_revision"],
        minimum=1,
    )
    integer(
        "prospective_allowance_ordinal",
        payload["prospective_allowance_ordinal"],
        minimum=1,
        maximum=MAX_EXACT_INTEGER,
    )
    _require_hmac_sha256(
        "operation_request_commitment",
        payload["operation_request_commitment"],
    )
    commitment = _require_hmac_sha256(
        "approval_plan_commitment",
        payload["approval_plan_commitment"],
    )
    fingerprint = _require_fingerprint(payload["fingerprint"])
    if fingerprint != sequential_computer_operation_approval_fingerprint(commitment):
        raise SequentialComputerOperationApprovalValidationError(
            "approval fingerprint does not match its plan commitment."
        )
    presenter_session_id = _require_optional_uuid(
        "presenter_session_id",
        payload["presenter_session_id"],
    )
    _require_nonce("presenter_nonce", payload["presenter_nonce"])
    if (payload["presenter_id"], payload["approval_method"]) != _presenter_pair(
        presenter_session_id,
        remote=remote,
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "approval presenter pair does not match its session mode."
        )
    try:
        state = SequentialComputerOperationApprovalState(payload["state"])
    except (TypeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval state is unsupported."
        ) from exc
    issued = _time("issued_at", payload["issued_at"])
    expires = _time("expires_at", payload["expires_at"])
    changed = _time("state_changed_at", payload["state_changed_at"])
    if (
        not issued + timedelta(seconds=1)
        <= expires
        <= issued + timedelta(seconds=SEQUENTIAL_COMPUTER_OPERATION_APPROVAL_LIFETIME_SECONDS)
        or changed < issued
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval timestamps are invalid."
        )
    approved = _optional_time("approved_at", payload["approved_at"])
    consumed = _optional_time("consumed_at", payload["consumed_at"])
    invalidation = _optional_invalidation_code(payload["invalidation_code"])
    _validate_approval_state_grammar(
        state=state,
        issued=issued,
        expires=expires,
        changed=changed,
        approved=approved,
        consumed=consumed,
        invalidation=invalidation,
    )
    return freeze(payload)


def validate_sequential_computer_operation_approval_packet_record(
    approval: SequentialComputerOperationApproval,
    *,
    packet: SequentialComputerOperationApprovalPacket,
) -> None:
    exact_approval = _revalidate_approval(approval)
    exact_packet = _revalidate_packet(packet)
    record = exact_approval.payload
    plan = exact_packet.plan.payload
    comparisons = (
        (record.get("remote_channel"), plan.get("remote_channel")),
        (record["approval_id"], plan["approval_id"]),
        (record["invocation_id"], plan["invocation_id"]),
        (record["job_id"], plan["job_id"]),
        (record["run_id"], plan["run_id"]),
        (record["delegation_id"], plan["delegation_id"]),
        (record["worker_generation_id"], plan["worker_generation_id"]),
        (record["callback_ordinal"], plan["callback_ordinal"]),
        (record["predicate_ordinal"], plan["predicate_ordinal"]),
        (
            record["expected_delegation_revision"],
            plan["expected_delegation_revision"],
        ),
        (record["operation_id"], plan["operation_id"]),
        (
            record["prospective_allowance_ordinal"],
            plan["prospective_allowance_ordinal"],
        ),
        (
            record["operation_request_commitment"],
            plan["operation_request_commitment"],
        ),
        (
            record["approval_plan_commitment"],
            exact_packet.approval_plan_commitment,
        ),
        (record["fingerprint"], exact_packet.fingerprint),
        (record["presenter_session_id"], plan["presenter_session_id"]),
        (record["presenter_nonce"], plan["presenter_nonce"]),
        (record["issued_at"], plan["issued_at"]),
        (record["expires_at"], plan["expires_at"]),
    )
    if any(left != right for left, right in comparisons):
        raise SequentialComputerOperationApprovalValidationError(
            "durable operation approval does not match its transient packet."
        )


def validate_sequential_computer_operation_approval_for_t1(
    approval: SequentialComputerOperationApproval,
    *,
    packet: SequentialComputerOperationApprovalPacket,
    delegation: SequentialRunDelegation,
    challenge_token: str,
    observed_at: str,
    presenter_session_expires_at: str | None = None,
) -> None:
    exact_approval = _revalidate_approval(approval)
    if exact_approval.state is not SequentialComputerOperationApprovalState.APPROVED:
        raise SequentialComputerOperationApprovalValidationError(
            "computer T1 requires an approved operation approval."
        )
    validate_sequential_computer_operation_approval_packet_record(
        exact_approval,
        packet=packet,
    )
    validate_sequential_computer_operation_approval_packet_commitments(
        packet,
        challenge_token=challenge_token,
    )
    validate_sequential_computer_operation_approval_plan_delegation(
        packet.plan,
        delegation=delegation,
        presenter_session_expires_at=presenter_session_expires_at,
    )
    observed = _transition_time(exact_approval, observed_at)
    if observed >= _time("expires_at", exact_approval.payload["expires_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "expired operation approval cannot enter computer T1."
        )


def approve_sequential_computer_operation_approval(
    current: SequentialComputerOperationApproval,
    *,
    approval_id: str,
    approval_plan_commitment: str,
    presenter_nonce: str,
    transitioned_at: str,
    _remote_proof=None,
) -> SequentialComputerOperationApproval:
    exact = _require_approval_state(
        current,
        SequentialComputerOperationApprovalState.PREPARED,
    )
    _require_decision_correlation(
        exact,
        approval_id=approval_id,
        approval_plan_commitment=approval_plan_commitment,
        presenter_nonce=presenter_nonce,
    )
    transitioned = _transition_time(exact, transitioned_at)
    if transitioned >= _time("expires_at", exact.payload["expires_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "expired operation approval cannot be approved."
        )
    payload = dict(exact.payload)
    if "remote_channel" in payload:
        payload["presenter_decision_proof_digest"] = _remote_proof
    elif _remote_proof is not None:
        raise SequentialComputerOperationApprovalValidationError("unexpected remote proof")
    payload.update(
        state=SequentialComputerOperationApprovalState.APPROVED.value,
        state_changed_at=transitioned_at,
        approved_at=transitioned_at,
    )
    return SequentialComputerOperationApproval(payload)


def deny_sequential_computer_operation_approval(
    current: SequentialComputerOperationApproval,
    *,
    approval_id: str,
    approval_plan_commitment: str,
    presenter_nonce: str,
    transitioned_at: str,
    _remote_proof=None,
) -> SequentialComputerOperationApproval:
    exact = _require_approval_state(
        current,
        SequentialComputerOperationApprovalState.PREPARED,
    )
    _require_decision_correlation(
        exact,
        approval_id=approval_id,
        approval_plan_commitment=approval_plan_commitment,
        presenter_nonce=presenter_nonce,
    )
    transitioned = _transition_time(exact, transitioned_at)
    if transitioned >= _time("expires_at", exact.payload["expires_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "expired operation approval cannot be denied."
        )
    payload = dict(exact.payload)
    if "remote_channel" in payload:
        payload["presenter_decision_proof_digest"] = _remote_proof
    elif _remote_proof is not None:
        raise SequentialComputerOperationApprovalValidationError("unexpected remote proof")
    payload.update(
        state=SequentialComputerOperationApprovalState.INVALIDATED.value,
        state_changed_at=transitioned_at,
        invalidation_code=(
            SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED.value
        ),
    )
    return SequentialComputerOperationApproval(payload)


def consume_sequential_computer_operation_approval(
    current: SequentialComputerOperationApproval,
    *,
    transitioned_at: str,
) -> SequentialComputerOperationApproval:
    exact = _require_approval_state(
        current,
        SequentialComputerOperationApprovalState.APPROVED,
    )
    transitioned = _transition_time(exact, transitioned_at)
    if transitioned >= _time("expires_at", exact.payload["expires_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "expired operation approval cannot be consumed."
        )
    payload = dict(exact.payload)
    payload.update(
        state=SequentialComputerOperationApprovalState.CONSUMED.value,
        state_changed_at=transitioned_at,
        consumed_at=transitioned_at,
    )
    return SequentialComputerOperationApproval(payload)


def expire_sequential_computer_operation_approval(
    current: SequentialComputerOperationApproval,
    *,
    transitioned_at: str,
) -> SequentialComputerOperationApproval:
    exact = _require_nonterminal_approval(current)
    transitioned = _transition_time(exact, transitioned_at)
    if transitioned < _time("expires_at", exact.payload["expires_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval cannot expire before expires_at."
        )
    payload = dict(exact.payload)
    payload.update(
        state=SequentialComputerOperationApprovalState.EXPIRED.value,
        state_changed_at=transitioned_at,
    )
    return SequentialComputerOperationApproval(payload)


def invalidate_sequential_computer_operation_approval(
    current: SequentialComputerOperationApproval,
    *,
    invalidation_code: SequentialComputerOperationApprovalInvalidationCode,
    transitioned_at: str,
) -> SequentialComputerOperationApproval:
    exact = _require_nonterminal_approval(current)
    if type(invalidation_code) is not SequentialComputerOperationApprovalInvalidationCode:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval invalidation code is not exact."
        )
    if invalidation_code is SequentialComputerOperationApprovalInvalidationCode.PRESENTER_DENIED:
        raise SequentialComputerOperationApprovalValidationError(
            "presenter denial must consume the exact decision nonce."
        )
    _transition_time(exact, transitioned_at)
    payload = dict(exact.payload)
    payload.update(
        state=SequentialComputerOperationApprovalState.INVALIDATED.value,
        state_changed_at=transitioned_at,
        invalidation_code=invalidation_code.value,
    )
    return SequentialComputerOperationApproval(payload)


def _validate_approval_state_grammar(
    *,
    state: SequentialComputerOperationApprovalState,
    issued: datetime,
    expires: datetime,
    changed: datetime,
    approved: datetime | None,
    consumed: datetime | None,
    invalidation: SequentialComputerOperationApprovalInvalidationCode | None,
) -> None:
    if approved is not None and not issued <= approved < expires:
        raise SequentialComputerOperationApprovalValidationError(
            "approved_at is outside the operation approval lifetime."
        )
    if state is SequentialComputerOperationApprovalState.PREPARED:
        if changed != issued or approved is not None or consumed is not None or invalidation:
            raise SequentialComputerOperationApprovalValidationError(
                "prepared operation approval grammar is invalid."
            )
        return
    if state is SequentialComputerOperationApprovalState.APPROVED:
        if approved is None or changed != approved or consumed is not None or invalidation:
            raise SequentialComputerOperationApprovalValidationError(
                "approved operation approval grammar is invalid."
            )
        return
    if state is SequentialComputerOperationApprovalState.CONSUMED:
        if (
            approved is None
            or consumed is None
            or not approved <= consumed < expires
            or changed != consumed
            or invalidation is not None
        ):
            raise SequentialComputerOperationApprovalValidationError(
                "consumed operation approval grammar is invalid."
            )
        return
    if state is SequentialComputerOperationApprovalState.EXPIRED:
        if consumed is not None or invalidation is not None or changed < expires:
            raise SequentialComputerOperationApprovalValidationError(
                "expired operation approval grammar is invalid."
            )
        if approved is not None and approved > changed:
            raise SequentialComputerOperationApprovalValidationError(
                "expired operation approval precedes approval."
            )
        return
    if consumed is not None or invalidation is None:
        raise SequentialComputerOperationApprovalValidationError(
            "invalidated operation approval grammar is invalid."
        )
    if approved is not None and approved > changed:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval invalidation precedes approval."
        )


def _require_decision_correlation(
    approval: SequentialComputerOperationApproval,
    *,
    approval_id: str,
    approval_plan_commitment: str,
    presenter_nonce: str,
) -> None:
    uuid("approval_id", approval_id)
    commitment = _require_hmac_sha256(
        "approval_plan_commitment",
        approval_plan_commitment,
    )
    nonce = _require_nonce("presenter_nonce", presenter_nonce)
    if (
        approval.approval_id != approval_id
        or not _commitments_equal(
            approval.payload["approval_plan_commitment"],
            commitment,
        )
        or approval.payload["presenter_nonce"] != nonce
    ):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval decision does not match its one-use target."
        )


def _require_approval_state(
    value: Any,
    expected: SequentialComputerOperationApprovalState,
) -> SequentialComputerOperationApproval:
    approval = _revalidate_approval(value)
    if approval.state is not expected:
        raise SequentialComputerOperationApprovalValidationError(
            f"operation approval must be {expected.value}."
        )
    return approval


def _require_nonterminal_approval(value: Any) -> SequentialComputerOperationApproval:
    approval = _revalidate_approval(value)
    if approval.state not in {
        SequentialComputerOperationApprovalState.PREPARED,
        SequentialComputerOperationApprovalState.APPROVED,
    }:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval is no longer mutable."
        )
    return approval


def _transition_time(
    approval: SequentialComputerOperationApproval,
    transitioned_at: str,
) -> datetime:
    transitioned = _time("transitioned_at", transitioned_at)
    if transitioned < _time("state_changed_at", approval.payload["state_changed_at"]):
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval transition time cannot move backwards."
        )
    return transitioned


def _revalidate_approval(value: Any) -> SequentialComputerOperationApproval:
    if type(value) is not SequentialComputerOperationApproval:
        raise SequentialComputerOperationApprovalValidationError("operation approval is not exact.")
    snapshot = SequentialComputerOperationApproval(value.payload)
    if snapshot != value:
        raise SequentialComputerOperationApprovalValidationError("operation approval is invalid.")
    return value


def _optional_invalidation_code(
    value: Any,
) -> SequentialComputerOperationApprovalInvalidationCode | None:
    if value is None:
        return None
    try:
        return SequentialComputerOperationApprovalInvalidationCode(value)
    except (TypeError, ValueError) as exc:
        raise SequentialComputerOperationApprovalValidationError(
            "operation approval invalidation code is unsupported."
        ) from exc


def pending_computer_approval_matches_root(
    approval: SequentialComputerOperationApproval,
    *,
    job: Job,
    run: Run,
    delegation: SequentialRunDelegation,
    next_callback_ordinal: int,
) -> bool:
    if (
        type(approval) is not SequentialComputerOperationApproval
        or approval.state
        not in {
            SequentialComputerOperationApprovalState.PREPARED,
            SequentialComputerOperationApprovalState.APPROVED,
        }
        or type(next_callback_ordinal) is not int
        or next_callback_ordinal < 1
    ):
        return False
    payload = approval.payload
    scope = delegation.scope.payload
    return (
        payload["invocation_id"] == scope["invocation_id"]
        and payload["job_id"] == job.id
        and payload["run_id"] == run.id
        and payload["delegation_id"] == delegation.delegation_id
        and payload["expected_delegation_revision"] == delegation.revision
        and payload["callback_ordinal"] == next_callback_ordinal
        and payload["prospective_allowance_ordinal"] == delegation.next_allowance_ordinal
        and delegation.state is SequentialRunDelegationState.ACTIVE
        and delegation.active_operation_id is None
    )
