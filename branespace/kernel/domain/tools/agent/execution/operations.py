"""Closed tool invocation reservation and budget values; none is effect authority."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as private_field
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    detached_value,
    owned_json_unchanged,
    owned_json_witness,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.authority.execution_authority import (
    TypedToolExecutionAuthorityScope,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.domain.tools.agent.execution.exchange import MALFORMED_PROPOSAL_CODES
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    LOCAL_STORAGE_BUSY_BEFORE_DISPATCH,
    ToolObservation,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_ARGUMENT_BYTES,
    MAX_PROPOSALS,
    MAX_RESULT_BYTES,
    MAX_TOOL_CALLS,
    MAX_TOOL_OPERATION_SECONDS,
    MAX_TOOL_RESULT_BUDGET_BYTES,
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    tool_timestamp,
)

TOOL_INVOCATION_EVENT_SOURCE = "kernel.agent_tools"
TOOL_INVOCATION_RESERVED_EVENT = "kernel.agent_tool.invocation.reserved"
TOOL_INVOCATION_DISPATCH_EVENT = "kernel.agent_tool.invocation.dispatch_started"
TOOL_INVOCATION_SETTLED_EVENT = "kernel.agent_tool.invocation.settled"
TOOL_PROPOSAL_REJECTED_EVENT = "kernel.agent_tool.proposal.rejected"
TOOL_INVOCATION_MOVE_TYPE = "agent.run.tool_invocation.v1"
TOOL_INVOCATION_RESERVATION_SCHEMA_ID = "agent.run.tool_invocation.reservation.v1"
TOOL_INVOCATION_RELATION_TYPE = "agent.run.tool_invocation.causal.v1"
TOOL_RUN_LIMITS_SCHEMA_ID = "agent.run.tool_limits.v1"
_APPROVAL_READER = (
    ToolOperationApproval,
    ToolOperationApproval.__init__,
    ToolOperationApproval.__post_init__,
)
_RESERVATION_ENCODER = tool_value_digest
_LIMIT_FIELDS = frozenset({"maximum_calls", "maximum_argument_bytes", "maximum_result_bytes"})
_LIMIT_CEILINGS = (
    MAX_TOOL_CALLS,
    MAX_TOOL_CALLS * MAX_ARGUMENT_BYTES,
    MAX_TOOL_RESULT_BUDGET_BYTES,
)
_OAUTH_FIELDS = frozenset(
    {"credential_revision", "access_token_release_seal_digest", "credential_use_fence_digest"}
)
_RESERVATION_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "invocation_id",
        "move_id",
        "approved_record",
        "limits",
        "argument_bytes",
        "result_limit_bytes",
        "issued_at",
        "deadline",
        "nonce",
        "oauth_fences",
    }
)
_RESERVED_FACT_FIELDS = frozenset(
    {
        "schema_version",
        "revision",
        "invocation_id",
        "run_id",
        "move_id",
        "source_model_move_id",
        "binding_digest",
        "request_commitment_digest",
        "approval_record_digest",
        "allowance_digest",
        "leaf_requirement_digest",
        "operation_seal_digest",
        "call_ordinal",
        "record",
        "record_digest",
    }
)


def validate_tool_proposal_rejection_fact(payload: Any) -> Mapping[str, Any]:
    """Closed immutable receipt, shared by the canonical writer and reader."""
    value = bounded_json_value(payload, maximum_bytes=4096)
    if not isinstance(value, Mapping) or set(value) != {
        "schema_version",
        "revision",
        "run_id",
        "source_model_move_id",
        "proposal_ordinal",
        "binding_digest",
        "diagnostic_code",
    }:
        raise AgentToolContractValidationError("tool_proposal_rejection_invalid")
    unbound = MALFORMED_PROPOSAL_CODES | {"unknown_tool_alias"}
    bound = {
        "invalid_arguments_json",
        "arguments_schema_invalid",
        "arguments_limit_exceeded",
        "tool_unavailable",
        "binding_drifted",
        "authority_denied",
        "approval_denied",
        "approval_expired",
        "presenter_unavailable",
        "budget_exhausted",
        "catalog_stale",
        "authorization_required",
        "authorization_reconciliation_required",
        "provider_unavailable",
    }
    if (
        type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or value["revision"] != 1
        or type(value["proposal_ordinal"]) is not int
        or not 1 <= value["proposal_ordinal"] <= MAX_PROPOSALS
        or type(value["diagnostic_code"]) is not str
        or value["diagnostic_code"] not in unbound | bound
        or (value["binding_digest"] is None) != (value["diagnostic_code"] in unbound)
    ):
        raise AgentToolContractValidationError("tool_proposal_rejection_invalid")
    require_correlation_id(value["run_id"])
    require_correlation_id(value["source_model_move_id"])
    if value["binding_digest"] is not None:
        require_digest(value["binding_digest"])
    return value


def _original_approval_reader():
    return (
        ToolOperationApproval is _APPROVAL_READER[0]
        and ToolOperationApproval.__init__ is _APPROVAL_READER[1]
        and ToolOperationApproval.__post_init__ is _APPROVAL_READER[2]
    )


def _invalid() -> None:
    raise AgentToolContractValidationError("tool_invocation_reservation_invalid")


def _integer(value: Any, maximum: int, *, minimum: int = 1) -> None:
    if type(value) is not int or not minimum <= value <= maximum:
        _invalid()


def _limits(value: Mapping[str, Any]) -> None:
    for field, ceiling in zip(
        ("maximum_calls", "maximum_argument_bytes", "maximum_result_bytes"),
        _LIMIT_CEILINGS,
        strict=True,
    ):
        _integer(value[field], ceiling)


@dataclass(frozen=True, slots=True, repr=False)
class RunToolLimits:
    """Finite limits sealed before proposals; narrower limits never confer permission."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=16_384)
        if (
            not isinstance(value, Mapping)
            or set(value)
            != _LIMIT_FIELDS
            | {
                "schema_id",
                "schema_version",
                "binding_set_digest",
                "per_tool",
                "issued_at",
                "deadline",
            }
            or value["schema_id"] != TOOL_RUN_LIMITS_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            _invalid()
        require_digest(value["binding_set_digest"])
        _limits(value)
        if tool_timestamp(value["issued_at"]) >= tool_timestamp(value["deadline"]):
            _invalid()
        entries = value["per_tool"]
        if not isinstance(entries, FrozenJsonArray) or len(entries) > MAX_TOOL_CALLS:
            _invalid()
        if not entries and value["binding_set_digest"] != SavedToolBindingSet(()).digest:
            _invalid()
        seen = set()
        for item in entries:
            if not isinstance(item, Mapping) or set(item) != _LIMIT_FIELDS | {"binding_digest"}:
                _invalid()
            require_digest(item["binding_digest"])
            if item["binding_digest"] in seen:
                _invalid()
            seen.add(item["binding_digest"])
            _limits(item)
            if any(item[field] > value[field] for field in _LIMIT_FIELDS):
                _invalid()
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_bindings(
        cls, bindings: SavedToolBindingSet, *, issued_at: str, deadline: str
    ) -> RunToolLimits:
        if type(bindings) is not SavedToolBindingSet:
            _invalid()
        common = dict(
            zip(
                ("maximum_calls", "maximum_argument_bytes", "maximum_result_bytes"),
                _LIMIT_CEILINGS,
                strict=True,
            )
        )
        return cls(
            {
                "schema_id": TOOL_RUN_LIMITS_SCHEMA_ID,
                "schema_version": 1,
                "binding_set_digest": bindings.digest,
                **common,
                "per_tool": [
                    {"binding_digest": item.digest, **common} for item in bindings.bindings
                ],
                "issued_at": issued_at,
                "deadline": deadline,
            }
        )

    def require_bindings(self, bindings: SavedToolBindingSet) -> None:
        if (
            type(bindings) is not SavedToolBindingSet
            or bindings.digest != self.payload["binding_set_digest"]
            or tuple(item.digest for item in bindings.bindings)
            != tuple(item["binding_digest"] for item in self.payload["per_tool"])
        ):
            _invalid()

    @property
    def digest(self) -> str:
        return tool_value_digest(TOOL_RUN_LIMITS_SCHEMA_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class ToolInvocationReservation:
    """Replayable intent metadata. The host's one-use seal has separate identity custody."""

    payload: Mapping[str, Any]
    _derivation_witness: object = private_field(default=None, init=False, repr=False, compare=False)
    _approved: object = private_field(default=None, init=False, repr=False, compare=False)
    _digests: object = private_field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=32_768)
        if (
            not isinstance(value, Mapping)
            or set(value) != _RESERVATION_FIELDS
            or value["schema_id"] != TOOL_INVOCATION_RESERVATION_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            _invalid()
        for key in ("invocation_id", "move_id", "nonce"):
            require_correlation_id(value[key])
        approved = ToolOperationApproval(value["approved_record"])
        if approved.payload["state"] != "approved":
            _invalid()
        limits = RunToolLimits(value["limits"])
        if limits.payload["binding_set_digest"] != approved.payload[
            "saved_profile_tool_binding_set_digest"
        ] or approved.payload["saved_profile_tool_binding_digest"] not in {
            item["binding_digest"] for item in limits.payload["per_tool"]
        }:
            _invalid()
        _integer(value["argument_bytes"], MAX_ARGUMENT_BYTES, minimum=2)
        _integer(value["result_limit_bytes"], MAX_RESULT_BYTES)
        issued, deadline = tool_timestamp(value["issued_at"]), tool_timestamp(value["deadline"])
        if (
            not max(
                tool_timestamp(limits.payload["issued_at"]),
                tool_timestamp(approved.payload["issued_at"]),
            )
            <= issued
            < deadline
            or deadline
            > min(
                tool_timestamp(limits.payload["deadline"]),
                tool_timestamp(approved.payload["deadline"]),
            )
            or (deadline - issued).total_seconds() > MAX_TOOL_OPERATION_SECONDS
        ):
            _invalid()
        oauth = value["oauth_fences"]
        if not isinstance(oauth, Mapping) or set(oauth) != _OAUTH_FIELDS:
            _invalid()
        if approved.payload["authentication_class"] == "oauth_bearer":
            _integer(oauth["credential_revision"], (1 << 63) - 1)
            for key in _OAUTH_FIELDS - {"credential_revision"}:
                require_digest(oauth[key])
        elif any(item is not None for item in oauth.values()):
            _invalid()
        object.__setattr__(self, "payload", value)
        object.__setattr__(self, "_derivation_witness", owned_json_witness(value))
        object.__setattr__(self, "_approved", (approved, owned_json_witness(approved.payload)))

    @property
    def approval(self) -> ToolOperationApproval:
        if (
            owned_json_unchanged(self._derivation_witness, self.payload)
            and _original_approval_reader()
            and type(self._approved) is tuple
            and len(self._approved) == 2
            and type(self._approved[0]) is ToolOperationApproval
            and owned_json_unchanged(self._approved[1], self._approved[0].payload)
        ):
            # The constructor already validated this record. The retained DTO
            # stays private; callers receive independent mutable backing.
            return detached_value(self._approved[0])
        return ToolOperationApproval(self.payload["approved_record"])

    @property
    def digest(self) -> str:
        if tool_value_digest is _RESERVATION_ENCODER and owned_json_unchanged(
            self._derivation_witness, self.payload
        ):
            memo = self._digests
            if memo is None:
                memo = (
                    tool_value_digest(TOOL_INVOCATION_RESERVATION_SCHEMA_ID, self.payload),
                    None,
                )
                object.__setattr__(self, "_digests", memo)
            return memo[0]
        return tool_value_digest(TOOL_INVOCATION_RESERVATION_SCHEMA_ID, self.payload)

    @property
    def operation_seal_digest(self) -> str:
        reusable = (
            tool_value_digest is _RESERVATION_ENCODER
            and owned_json_unchanged(self._derivation_witness, self.payload)
            and _original_approval_reader()
        )
        if reusable and self._digests is not None and self._digests[1] is not None:
            return self._digests[1]
        result = tool_value_digest(
            "agent.run.tool_invocation.operation_seal.v1",
            {
                "reservation": self.payload,
                "approved_record_digest": self.approval.digest,
                "consumed_revision": 3,
                "dispatch_fence_revision": 1,
            },
        )
        if reusable:
            object.__setattr__(self, "_digests", (self.digest, result))
        return result

    @property
    def tool_alias(self) -> str:
        digest = self.approval.payload["saved_profile_tool_binding_digest"]
        return next(
            f"tool_{index:04d}"
            for index, item in enumerate(self.payload["limits"]["per_tool"], 1)
            if item["binding_digest"] == digest
        )

    def reserved_fact(self) -> Mapping[str, Any]:
        approved = self.approval
        return bounded_json_value(
            {
                "schema_version": 1,
                "revision": 1,
                "invocation_id": self.payload["invocation_id"],
                "move_id": self.payload["move_id"],
                "run_id": approved.payload["run_id"],
                "source_model_move_id": approved.payload["source_model_move_id"],
                "binding_digest": approved.payload["saved_profile_tool_binding_digest"],
                "request_commitment_digest": approved.payload["canonical_request_digest"],
                "approval_record_digest": approved.digest,
                "allowance_digest": approved.payload.get("delegation_allowance_digest"),
                "leaf_requirement_digest": approved.payload["leaf_consumer_requirement_digest"],
                "operation_seal_digest": self.operation_seal_digest,
                "call_ordinal": approved.payload["call_ordinal"],
                "record": self.payload,
                "record_digest": self.digest,
            },
            maximum_bytes=49_152,
        )

    @classmethod
    def from_reserved_fact(cls, fact: Mapping[str, Any]) -> ToolInvocationReservation:
        if not isinstance(fact, Mapping) or set(fact) != _RESERVED_FACT_FIELDS:
            _invalid()
        result = cls(fact["record"])
        if canonical_json_bytes(result.reserved_fact()) != canonical_json_bytes(fact):
            _invalid()
        return result


def tool_invocation_move_metadata(
    *, invocation_id: str, approval: ToolOperationApproval
) -> Mapping[str, Any]:
    require_correlation_id(invocation_id)
    if type(approval) is not ToolOperationApproval or approval.payload["state"] != "approved":
        _invalid()
    value = approval.payload
    return bounded_json_value(
        {
            "schema_id": "agent.run.tool_invocation.move_metadata.v1",
            "schema_version": 1,
            "invocation_id": invocation_id,
            "approval_id": value["approval_id"],
            "approval_record_digest": approval.digest,
            **{
                key: value[key]
                for key in (
                    "job_id",
                    "run_id",
                    "source_model_move_id",
                    "proposal_id",
                    "call_ordinal",
                )
            },
            "binding_digest": value["saved_profile_tool_binding_digest"],
            "request_commitment_digest": value["canonical_request_digest"],
            "payload_persisted": False,
            "response_data_persisted": False,
        }
    )


def tool_invocation_dispatch_fact(
    reservation: ToolInvocationReservation,
    *,
    dispatched_at: str,
    protected_resource_dispatch: Mapping[str, Any] | None = None,
) -> Mapping[str, Any]:
    value = reservation.payload
    if (
        not tool_timestamp(value["issued_at"])
        <= tool_timestamp(dispatched_at)
        < tool_timestamp(value["deadline"])
    ):
        _invalid()
    fact = {
        "schema_version": 1,
        "revision": 2,
        "expected_revision": 1,
        "invocation_id": value["invocation_id"],
        "run_id": reservation.approval.payload["run_id"],
        "move_id": value["move_id"],
        "dispatched_at": dispatched_at,
        "credential_use_fence_digest": value["oauth_fences"]["credential_use_fence_digest"],
    }
    approval = reservation.approval.payload
    if (
        approval["source_class"] == "typed_capability"
        and approval["authentication_class"] == "oauth_bearer"
    ):
        fact["protected_resource_dispatch"] = _protected_resource_dispatch(
            protected_resource_dispatch, approval
        )
    elif protected_resource_dispatch is not None:
        _invalid()
    return bounded_json_value(
        fact
        | {
            "dispatch_fence_digest": tool_value_digest(
                "agent.run.tool_invocation.dispatch_fence.v1",
                {
                    "reservation_digest": reservation.digest,
                    "operation_seal_digest": reservation.operation_seal_digest,
                    "fact": fact,
                },
            )
        }
    )


def _protected_resource_dispatch(record, approval):
    """Retain typed resource metadata in the existing operation; never new authority."""
    record = bounded_json_value(record, maximum_bytes=4096)
    joins = {
        "compatibility_digest": "oauth_protected_resource_compatibility_digest",
        "network_policy_digest": "oauth_protected_resource_network_policy_digest",
        "bearer_response_guard_digest": "bearer_response_guard_digest",
        "recipient_confidentiality_acceptance_digest": "recipient_confidentiality_acceptance_digest",
    }
    fields = {
        "target_digest",
        "request_commitment_digest",
        "approved_address_binding_digest",
    } | set(joins)
    if not isinstance(record, Mapping) or set(record) != fields | {"schema_id", "schema_version"}:
        _invalid()
    if (
        record["schema_id"] != "connection.authorization.oauth.protected_resource_dispatch.v1"
        or type(record["schema_version"]) is not int
        or record["schema_version"] != 1
        or any(record[field] != approval[parent] for field, parent in joins.items())
    ):
        _invalid()
    for field in fields:
        require_digest(record[field])
    return record


def tool_invocation_settlement_fact(
    reservation: ToolInvocationReservation,
    *,
    observation: ToolObservation,
    dispatched: bool,
    response_admission_digest: str | None,
    result_bytes: int,
    settled_at: str,
) -> Mapping[str, Any]:
    if type(observation) is not ToolObservation or type(dispatched) is not bool:
        _invalid()
    approval = reservation.approval.payload
    value = observation.payload
    if (
        value["model_call_id"] != approval["proposal_id"]
        or value["tool_alias"] != reservation.tool_alias
        or tool_timestamp(settled_at) < tool_timestamp(reservation.payload["issued_at"])
    ):
        _invalid()
    _integer(result_bytes, reservation.payload["result_limit_bytes"], minimum=0)
    succeeded = value["settlement"] == "succeeded"
    if (
        not succeeded
        and result_bytes != 0
        or not dispatched
        and (succeeded or value["effect_certainty"] != "no_effect" or value["stage"] == "response")
        or dispatched
        and (
            value["stage"] not in ("dispatch", "response")
            or value["diagnostic_code"] == LOCAL_STORAGE_BUSY_BEFORE_DISPATCH
        )
    ):
        _invalid()
    if (
        dispatched
        and approval["source_class"] == "remote_mcp"
        and (not succeeded or value["effect_certainty"] != "confirmed")
    ):
        _invalid()
    if succeeded:
        expected_certainty = "no_effect" if approval["effect_class"] == "read_only" else "confirmed"
        acknowledged_no_op = (
            approval["source_class"] == "typed_capability"
            and approval["authentication_class"] == "none"
            and approval["leaf_scope_schema_id"] == TypedToolExecutionAuthorityScope.schema_id
            and value["effect_certainty"] == "no_effect"
        )
        # A context acknowledgement describes the actual call; its conservative
        # registered effect floor still governs admission and approval.
        if value["effect_certainty"] != expected_certainty and not acknowledged_no_op:
            _invalid()
    if approval["effect_class"] == "read_only" and value["effect_certainty"] != "no_effect":
        _invalid()
    if dispatched and approval["authentication_class"] != "none":
        require_digest(response_admission_digest)
    elif response_admission_digest is not None:
        _invalid()
    return bounded_json_value(
        {
            "schema_version": 1,
            "revision": 3 if dispatched else 2,
            "expected_revision": 2 if dispatched else 1,
            "invocation_id": reservation.payload["invocation_id"],
            "run_id": approval["run_id"],
            "move_id": reservation.payload["move_id"],
            **{
                key: value[key]
                for key in (
                    "settlement",
                    "failure_kind",
                    "effect_certainty",
                    "stage",
                    "recovery",
                    "diagnostic_code",
                )
            },
            "response_admission_digest": response_admission_digest,
            "result_bytes": result_bytes,
            "settled_at": settled_at,
        }
    )


def validate_tool_invocation_dispatch_fact(
    reservation: ToolInvocationReservation, fact: Mapping[str, Any]
) -> None:
    fact = bounded_json_value(fact, maximum_bytes=16_384)
    try:
        expected = tool_invocation_dispatch_fact(
            reservation,
            dispatched_at=fact["dispatched_at"],
            protected_resource_dispatch=fact.get("protected_resource_dispatch"),
        )
        if canonical_json_bytes(expected) != canonical_json_bytes(fact):
            _invalid()
    except KeyError, TypeError:
        _invalid()


def validate_tool_invocation_settlement_fact(
    reservation: ToolInvocationReservation, fact: Mapping[str, Any], *, dispatched: bool
) -> ToolObservation:
    try:
        observation = ToolObservation(
            {
                "schema_id": "agent.run.sequential.tool_observation.v1",
                "schema_version": 1,
                "model_call_id": reservation.approval.payload["proposal_id"],
                "tool_alias": reservation.tool_alias,
                **{
                    key: fact[key]
                    for key in (
                        "settlement",
                        "failure_kind",
                        "effect_certainty",
                        "stage",
                        "recovery",
                        "diagnostic_code",
                    )
                },
            }
        )
        expected = tool_invocation_settlement_fact(
            reservation,
            observation=observation,
            dispatched=dispatched,
            response_admission_digest=fact["response_admission_digest"],
            result_bytes=fact["result_bytes"],
            settled_at=fact["settled_at"],
        )
        if canonical_json_bytes(expected) != canonical_json_bytes(fact):
            _invalid()
    except KeyError, TypeError:
        _invalid()
    return observation
