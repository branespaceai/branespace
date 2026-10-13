"""Closed durable Run-delegation values for the sequential agent profile."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import RFC_4122, UUID

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_primitives import CANONICAL_JSON_PROTOCOL
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

SEQUENTIAL_RUN_DELEGATION_SCOPE_SCHEMA_ID = "computer.execute.run_delegation_scope.v1"
SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID = "computer.execute.run_delegation.v1"
SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION = 1
SEQUENTIAL_RUN_DELEGATION_SCOPE_DIGEST_PROTOCOL = "computer.execute.run_delegation_scope_digest.v1"
SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID = (
    "computer.output_to_agent_bound_model_and_local_operator.v1"
)
SEQUENTIAL_RUN_ACTOR_ID = "local.node.operator"

_SCOPE_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "delegation_id",
        "actor_id",
        "command_origin",
        "authority_scope",
        "challenge_id",
        "invocation_id",
        "job_id",
        "run_id",
        "execution_profile",
        "agent_binding_digest",
        "computer_binding_digest",
        "physical_resource_lock_id",
        "principal_digest",
        "policy_digest",
        "limits_digest",
        "predicate_count",
        "plan_commitment",
        "computer_output_flow_id",
        "allowance_total",
        "concurrency",
        "issued_at",
        "approved_at",
        "consumed_at",
        "expires_at",
    }
)
_RECORD_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "scope",
        "delegation_scope_digest",
        "state",
        "revision",
        "allowance_reserved",
        "next_allowance_ordinal",
        "active_operation_id",
        "state_changed_at",
        "terminal_at",
        "terminal_reason",
    }
)
_SHA256_PATTERN = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"hmac-sha256:[0-9a-f]{64}", re.ASCII)
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_MAX_TEXT_UTF8_BYTES = 8_192


class SequentialRunDelegationValidationError(ValueError):
    """Raised when a sequential Run-delegation value is not exact."""


class SequentialRunDelegationState(StrEnum):
    ACTIVE = "active"
    EXHAUSTED = "exhausted"
    EXPIRED = "expired"
    REVOKED = "revoked"
    CLOSED = "closed"
    QUARANTINED = "quarantined"


class SequentialRunDelegationTerminalReason(StrEnum):
    RUN_COMPLETED = "run_completed"
    RUN_FAILED = "run_failed"
    RUN_CANCELLED = "run_cancelled"
    COMPUTER_OUTCOME_UNKNOWN = "computer_outcome_unknown"


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunDelegationScope:
    """The immutable, content-free scope of one finite computer delegation."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(self, "payload", validate_sequential_run_delegation_scope(self.payload))

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialRunDelegationScope:
        return cls(payload)

    @property
    def delegation_id(self) -> str:
        return self.payload["delegation_id"]

    @property
    def challenge_id(self) -> str:
        return self.payload["challenge_id"]

    @property
    def invocation_id(self) -> str:
        return self.payload["invocation_id"]

    @property
    def job_id(self) -> str:
        return self.payload["job_id"]

    @property
    def run_id(self) -> str:
        return self.payload["run_id"]

    @property
    def allowance_total(self) -> int:
        return self.payload["allowance_total"]

    @property
    def consumed_at(self) -> str:
        return self.payload["consumed_at"]

    @property
    def expires_at(self) -> str:
        return self.payload["expires_at"]

    @property
    def digest(self) -> str:
        return sequential_run_delegation_scope_digest(self)


@dataclass(frozen=True, slots=True, repr=False)
class SequentialRunDelegation:
    """The exact mutable state record around an immutable delegation scope."""

    scope: SequentialRunDelegationScope
    delegation_scope_digest: str
    state: SequentialRunDelegationState
    revision: int
    allowance_reserved: int
    next_allowance_ordinal: int
    active_operation_id: str | None
    state_changed_at: str
    terminal_at: str | None
    terminal_reason: SequentialRunDelegationTerminalReason | None
    schema_id: str = SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID
    schema_version: int = SEQUENTIAL_RUN_DELEGATION_SCHEMA_VERSION

    def __post_init__(self) -> None:
        exact = validate_sequential_run_delegation_payload(self.to_payload())
        object.__setattr__(self, "scope", SequentialRunDelegationScope(exact["scope"]))
        object.__setattr__(self, "delegation_scope_digest", exact["delegation_scope_digest"])
        object.__setattr__(self, "state", SequentialRunDelegationState(exact["state"]))
        object.__setattr__(self, "revision", exact["revision"])
        object.__setattr__(self, "allowance_reserved", exact["allowance_reserved"])
        object.__setattr__(self, "next_allowance_ordinal", exact["next_allowance_ordinal"])
        object.__setattr__(self, "active_operation_id", exact["active_operation_id"])
        object.__setattr__(self, "state_changed_at", exact["state_changed_at"])
        object.__setattr__(self, "terminal_at", exact["terminal_at"])
        terminal_reason = exact["terminal_reason"]
        object.__setattr__(
            self,
            "terminal_reason",
            None
            if terminal_reason is None
            else SequentialRunDelegationTerminalReason(terminal_reason),
        )

    @classmethod
    def from_payload(cls, payload: Any) -> SequentialRunDelegation:
        exact = validate_sequential_run_delegation_payload(payload)
        return cls(
            scope=SequentialRunDelegationScope(exact["scope"]),
            delegation_scope_digest=exact["delegation_scope_digest"],
            state=SequentialRunDelegationState(exact["state"]),
            revision=exact["revision"],
            allowance_reserved=exact["allowance_reserved"],
            next_allowance_ordinal=exact["next_allowance_ordinal"],
            active_operation_id=exact["active_operation_id"],
            state_changed_at=exact["state_changed_at"],
            terminal_at=exact["terminal_at"],
            terminal_reason=(
                None
                if exact["terminal_reason"] is None
                else SequentialRunDelegationTerminalReason(exact["terminal_reason"])
            ),
        )

    @property
    def delegation_id(self) -> str:
        return self.scope.delegation_id

    def to_payload(self) -> Mapping[str, Any]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "scope": self.scope.payload,
            "delegation_scope_digest": self.delegation_scope_digest,
            "state": self.state.value,
            "revision": self.revision,
            "allowance_reserved": self.allowance_reserved,
            "next_allowance_ordinal": self.next_allowance_ordinal,
            "active_operation_id": self.active_operation_id,
            "state_changed_at": self.state_changed_at,
            "terminal_at": self.terminal_at,
            "terminal_reason": (
                None if self.terminal_reason is None else self.terminal_reason.value
            ),
        }


def new_active_sequential_run_delegation(
    scope: SequentialRunDelegationScope,
) -> SequentialRunDelegation:
    if type(scope) is not SequentialRunDelegationScope:
        raise SequentialRunDelegationValidationError("delegation scope is not exact.")
    return SequentialRunDelegation(
        scope=scope,
        delegation_scope_digest=scope.digest,
        state=SequentialRunDelegationState.ACTIVE,
        revision=1,
        allowance_reserved=0,
        next_allowance_ordinal=1,
        active_operation_id=None,
        state_changed_at=scope.consumed_at,
        terminal_at=None,
        terminal_reason=None,
    )


def expire_sequential_run_delegation_at_access(
    current: SequentialRunDelegation,
    *,
    expected_revision: int,
    observed_at: str,
) -> SequentialRunDelegation:
    """Apply the admission-only expiry transition for one ordered host time."""

    _require_transition_source(
        current,
        frozenset({SequentialRunDelegationState.ACTIVE}),
        "expiry",
    )
    _require_expected_revision(current, expected_revision)
    observed = _require_ordered_transition_time(current, observed_at)
    expires = _require_timestamp("expires_at", current.scope.expires_at)
    if observed < expires:
        raise SequentialRunDelegationValidationError(
            "delegation is not expired at the observed host time."
        )
    return replace(
        current,
        state=SequentialRunDelegationState.EXPIRED,
        revision=current.revision + 1,
        state_changed_at=observed_at,
    )


def reserve_sequential_run_delegation_operation(
    current: SequentialRunDelegation,
    *,
    expected_revision: int,
    operation_id: str,
    transitioned_at: str,
) -> SequentialRunDelegation:
    """Permanently reserve the next allowance ordinal at computer T1."""

    _require_transition_source(
        current,
        frozenset({SequentialRunDelegationState.ACTIVE}),
        "operation reservation",
    )
    _require_expected_revision(current, expected_revision)
    operation_id = _require_uuid("operation_id", operation_id)
    if current.active_operation_id is not None:
        raise SequentialRunDelegationValidationError("delegation already has an active operation.")
    if current.allowance_reserved >= current.scope.allowance_total:
        raise SequentialRunDelegationValidationError(
            "delegation has no remaining operation allowance."
        )
    transitioned = _require_ordered_transition_time(current, transitioned_at)
    expires = _require_timestamp("expires_at", current.scope.expires_at)
    if transitioned >= expires:
        raise SequentialRunDelegationValidationError(
            "expired delegation cannot reserve an operation."
        )
    next_reserved = current.allowance_reserved + 1
    next_state = (
        SequentialRunDelegationState.EXHAUSTED
        if next_reserved == current.scope.allowance_total
        else SequentialRunDelegationState.ACTIVE
    )
    return replace(
        current,
        state=next_state,
        revision=current.revision + 1,
        allowance_reserved=next_reserved,
        next_allowance_ordinal=current.next_allowance_ordinal + 1,
        active_operation_id=operation_id,
        state_changed_at=transitioned_at,
    )


def clear_sequential_run_delegation_active_operation(
    current: SequentialRunDelegation,
    *,
    expected_revision: int,
    operation_id: str,
    transitioned_at: str,
) -> SequentialRunDelegation:
    """Clear one known-terminal T1 operation without changing delegation state."""

    _require_transition_source(
        current,
        frozenset(
            {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
                SequentialRunDelegationState.REVOKED,
            }
        ),
        "active-operation clearance",
    )
    _require_expected_revision(current, expected_revision)
    operation_id = _require_uuid("operation_id", operation_id)
    if current.active_operation_id != operation_id:
        raise SequentialRunDelegationValidationError(
            "active operation does not match the terminalized operation."
        )
    _require_ordered_transition_time(current, transitioned_at)
    return replace(
        current,
        revision=current.revision + 1,
        active_operation_id=None,
        state_changed_at=transitioned_at,
    )


def quarantine_sequential_run_delegation_outcome_unknown(
    current: SequentialRunDelegation,
    *,
    expected_revision: int,
    operation_id: str,
    transitioned_at: str,
) -> SequentialRunDelegation:
    """Terminally quarantine one admitted operation whose outcome is unknown."""

    _require_transition_source(
        current,
        frozenset(
            {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
                SequentialRunDelegationState.REVOKED,
            }
        ),
        "outcome-unknown quarantine",
    )
    _require_expected_revision(current, expected_revision)
    operation_id = _require_uuid("operation_id", operation_id)
    if current.active_operation_id != operation_id:
        raise SequentialRunDelegationValidationError(
            "quarantine must preserve the exact uncertain operation."
        )
    _require_ordered_transition_time(current, transitioned_at)
    return replace(
        current,
        state=SequentialRunDelegationState.QUARANTINED,
        revision=current.revision + 1,
        state_changed_at=transitioned_at,
        terminal_at=transitioned_at,
        terminal_reason=SequentialRunDelegationTerminalReason.COMPUTER_OUTCOME_UNKNOWN,
    )


def revoke_sequential_run_delegation(
    current: SequentialRunDelegation,
    *,
    transitioned_at: str,
) -> SequentialRunDelegation:
    _require_transition_source(
        current,
        frozenset(
            {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        ),
        "revocation",
    )
    _require_ordered_transition_time(current, transitioned_at)
    return replace(
        current,
        state=SequentialRunDelegationState.REVOKED,
        revision=current.revision + 1,
        state_changed_at=transitioned_at,
    )


def close_sequential_run_delegation(
    current: SequentialRunDelegation,
    *,
    terminal_reason: SequentialRunDelegationTerminalReason,
    transitioned_at: str,
) -> SequentialRunDelegation:
    if current.active_operation_id is not None:
        raise SequentialRunDelegationValidationError(
            "delegation with an active operation cannot close."
        )
    if terminal_reason in {
        SequentialRunDelegationTerminalReason.RUN_COMPLETED,
        SequentialRunDelegationTerminalReason.RUN_FAILED,
    }:
        allowed = frozenset(
            {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        )
    elif terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED:
        allowed = frozenset({SequentialRunDelegationState.REVOKED})
    else:
        raise SequentialRunDelegationValidationError(
            "computer outcome uncertainty must quarantine the delegation."
        )
    _require_transition_source(current, allowed, "closure")
    _require_ordered_transition_time(current, transitioned_at)
    return replace(
        current,
        state=SequentialRunDelegationState.CLOSED,
        revision=current.revision + 1,
        state_changed_at=transitioned_at,
        terminal_at=transitioned_at,
        terminal_reason=terminal_reason,
    )


def validate_sequential_run_delegation_scope(payload: Any) -> Mapping[str, Any]:
    from .remote_channels import REMOTE_DELEGATION_SCOPE_SCHEMA_ID, remote_actor

    exact = _json_object(payload, "delegation scope")
    remote = exact.get("schema_id") == REMOTE_DELEGATION_SCOPE_SCHEMA_ID
    _require_exact_fields(
        exact, _SCOPE_FIELDS | ({"remote_channel"} if remote else set()), "delegation scope"
    )
    _require_literal(
        "schema_id",
        exact["schema_id"],
        REMOTE_DELEGATION_SCOPE_SCHEMA_ID if remote else SEQUENTIAL_RUN_DELEGATION_SCOPE_SCHEMA_ID,
    )
    _require_integer("schema_version", exact["schema_version"], minimum=1, maximum=1)
    for field_name in ("delegation_id", "challenge_id", "invocation_id", "job_id", "run_id"):
        _require_uuid(field_name, exact[field_name])
    _require_literal(
        "actor_id",
        exact["actor_id"],
        remote_actor(exact["remote_channel"]) if remote else SEQUENTIAL_RUN_ACTOR_ID,
    )
    if exact["command_origin"] not in (
        {"remote.channel"} if remote else {"local.cli", "local.http"}
    ):
        raise SequentialRunDelegationValidationError("command_origin is unsupported.")
    _require_text("authority_scope", exact["authority_scope"])
    if exact["execution_profile"] not in (
        AGENT_RUN_RECORDED_SEQUENTIAL_EXECUTION_PROFILES
        | AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
    ):
        raise SequentialRunDelegationValidationError("execution_profile is unsupported.")
    for field_name in (
        "agent_binding_digest",
        "computer_binding_digest",
        "physical_resource_lock_id",
        "principal_digest",
        "policy_digest",
        "limits_digest",
    ):
        _require_sha256(field_name, exact[field_name])
    _require_integer("predicate_count", exact["predicate_count"], minimum=1, maximum=16)
    _require_hmac_sha256("plan_commitment", exact["plan_commitment"])
    _require_literal(
        "computer_output_flow_id",
        exact["computer_output_flow_id"],
        SEQUENTIAL_RUN_COMPUTER_OUTPUT_FLOW_ID,
    )
    _require_integer(
        "allowance_total", exact["allowance_total"], minimum=1, maximum=MAX_EXACT_INTEGER
    )
    _require_integer("concurrency", exact["concurrency"], minimum=1, maximum=1)
    issued = _require_timestamp("issued_at", exact["issued_at"])
    approved = _require_timestamp("approved_at", exact["approved_at"])
    consumed = _require_timestamp("consumed_at", exact["consumed_at"])
    expires = _require_timestamp("expires_at", exact["expires_at"])
    lifetime_seconds = (expires - consumed).total_seconds()
    if (
        not issued <= approved <= consumed < expires
        or not 1 <= lifetime_seconds <= MAX_EXACT_INTEGER
    ):
        raise SequentialRunDelegationValidationError(
            "delegation timestamps are not monotonically ordered."
        )
    return freeze_json_like(exact)


def sequential_run_delegation_scope_digest(
    scope: SequentialRunDelegationScope | Mapping[str, Any],
) -> str:
    exact = scope.payload if type(scope) is SequentialRunDelegationScope else scope
    validated = validate_sequential_run_delegation_scope(exact)
    envelope = {
        "canonical_json_protocol": CANONICAL_JSON_PROTOCOL,
        "digest_protocol": SEQUENTIAL_RUN_DELEGATION_SCOPE_DIGEST_PROTOCOL,
        "delegation_scope": validated,
    }
    return "sha256:" + hashlib.sha256(canonical_json_bytes(envelope)).hexdigest()


def validate_sequential_run_delegation_payload(payload: Any) -> Mapping[str, Any]:
    exact = _json_object(payload, "run delegation")
    _require_exact_fields(exact, _RECORD_FIELDS, "run delegation")
    _require_literal("schema_id", exact["schema_id"], SEQUENTIAL_RUN_DELEGATION_SCHEMA_ID)
    _require_integer("schema_version", exact["schema_version"], minimum=1, maximum=1)
    scope = validate_sequential_run_delegation_scope(exact["scope"])
    scope_digest = _require_sha256("delegation_scope_digest", exact["delegation_scope_digest"])
    if scope_digest != sequential_run_delegation_scope_digest(scope):
        raise SequentialRunDelegationValidationError(
            "delegation_scope_digest does not match the immutable scope."
        )
    try:
        state = SequentialRunDelegationState(exact["state"])
    except (TypeError, ValueError) as exc:
        raise SequentialRunDelegationValidationError("delegation state is unsupported.") from exc
    _require_integer("revision", exact["revision"], minimum=1)
    reserved = _require_integer("allowance_reserved", exact["allowance_reserved"], minimum=0)
    next_ordinal = _require_integer(
        "next_allowance_ordinal", exact["next_allowance_ordinal"], minimum=1
    )
    if next_ordinal != reserved + 1 or reserved > scope["allowance_total"]:
        raise SequentialRunDelegationValidationError("delegation allowance counters are invalid.")
    active_operation_id = exact["active_operation_id"]
    if active_operation_id is not None:
        _require_uuid("active_operation_id", active_operation_id)
    state_changed = _require_timestamp("state_changed_at", exact["state_changed_at"])
    if state_changed < _require_timestamp("consumed_at", scope["consumed_at"]):
        raise SequentialRunDelegationValidationError(
            "state_changed_at cannot precede delegation consumption."
        )
    terminal_at = exact["terminal_at"]
    terminal_reason = exact["terminal_reason"]
    if state in {SequentialRunDelegationState.CLOSED, SequentialRunDelegationState.QUARANTINED}:
        terminal_time = _require_timestamp("terminal_at", terminal_at)
        if terminal_time != state_changed:
            raise SequentialRunDelegationValidationError(
                "terminal_at must equal the terminal state transition time."
            )
        try:
            parsed_reason = SequentialRunDelegationTerminalReason(terminal_reason)
        except (TypeError, ValueError) as exc:
            raise SequentialRunDelegationValidationError(
                "terminal delegation reason is unsupported."
            ) from exc
        if state is SequentialRunDelegationState.CLOSED:
            if active_operation_id is not None or parsed_reason not in {
                SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                SequentialRunDelegationTerminalReason.RUN_FAILED,
                SequentialRunDelegationTerminalReason.RUN_CANCELLED,
            }:
                raise SequentialRunDelegationValidationError(
                    "closed delegation grammar is invalid."
                )
        elif (
            active_operation_id is None
            or parsed_reason is not SequentialRunDelegationTerminalReason.COMPUTER_OUTCOME_UNKNOWN
        ):
            raise SequentialRunDelegationValidationError(
                "quarantined delegation grammar is invalid."
            )
    elif terminal_at is not None or terminal_reason is not None:
        raise SequentialRunDelegationValidationError(
            "nonterminal delegation cannot carry terminal fields."
        )
    total = scope["allowance_total"]
    if state is SequentialRunDelegationState.ACTIVE and reserved >= total:
        raise SequentialRunDelegationValidationError("active delegation must have allowance.")
    if state is SequentialRunDelegationState.EXHAUSTED and reserved != total:
        raise SequentialRunDelegationValidationError("exhausted delegation counters are invalid.")
    if state is SequentialRunDelegationState.EXPIRED and reserved >= total:
        raise SequentialRunDelegationValidationError("expired delegation counters are invalid.")
    return freeze_json_like(exact)


def _require_transition_source(
    current: SequentialRunDelegation,
    allowed: frozenset[SequentialRunDelegationState],
    label: str,
) -> None:
    if type(current) is not SequentialRunDelegation or current.state not in allowed:
        raise SequentialRunDelegationValidationError(f"delegation does not permit {label}.")


def _require_ordered_transition_time(
    current: SequentialRunDelegation,
    transitioned_at: str,
) -> datetime:
    next_time = _require_timestamp("transitioned_at", transitioned_at)
    prior_time = _require_timestamp("state_changed_at", current.state_changed_at)
    if next_time < prior_time:
        raise SequentialRunDelegationValidationError(
            "delegation transition time cannot move backwards."
        )
    return next_time


def _require_expected_revision(
    current: SequentialRunDelegation,
    expected_revision: int,
) -> None:
    _require_integer("expected_revision", expected_revision, minimum=1)
    if expected_revision != current.revision:
        raise SequentialRunDelegationValidationError(
            "expected delegation revision does not match current state."
        )


def _json_object(value: Any, label: str) -> dict[str, Any]:
    try:
        compatible = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise SequentialRunDelegationValidationError(f"{label} must be JSON-compatible.") from exc
    if not isinstance(compatible, dict):
        raise SequentialRunDelegationValidationError(f"{label} must be an object.")
    return compatible


def _require_exact_fields(
    value: Mapping[str, Any],
    fields: frozenset[str],
    label: str,
) -> None:
    if set(value) != fields:
        raise SequentialRunDelegationValidationError(f"{label} fields are not exact.")


def _require_literal(field_name: str, value: Any, expected: str) -> str:
    if type(value) is not str or value != expected:
        raise SequentialRunDelegationValidationError(f"{field_name} must be {expected}.")
    return value


def _require_text(field_name: str, value: Any) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or "\x00" in value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_UTF8_BYTES
    ):
        raise SequentialRunDelegationValidationError(f"{field_name} is invalid.")
    return value


def _require_uuid(field_name: str, value: Any) -> str:
    if type(value) is not str:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        )
    return value


def _require_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical SHA-256 digest."
        )
    return value


def _require_hmac_sha256(field_name: str, value: Any) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical HMAC-SHA-256 commitment."
        )
    return value


def _require_integer(
    field_name: str,
    value: Any,
    *,
    minimum: int,
    maximum: int | None = None,
) -> int:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise SequentialRunDelegationValidationError(f"{field_name} is invalid.")
    return value


def _require_timestamp(field_name: str, value: Any) -> datetime:
    if type(value) is not str:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        ) from exc
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise SequentialRunDelegationValidationError(
            f"{field_name} must be a canonical UTC timestamp."
        )
    return parsed


def require_sequential_run_delegation_replacement(
    *,
    current: SequentialRunDelegation,
    replacement: SequentialRunDelegation,
) -> None:
    if (
        replacement.scope != current.scope
        or replacement.delegation_scope_digest != current.delegation_scope_digest
        or replacement.revision != current.revision + 1
        or replacement.state_changed_at < current.state_changed_at
    ):
        raise SequentialRunDelegationValidationError(
            "delegation replacement does not preserve exact CAS lineage."
        )
    if current.state in {
        SequentialRunDelegationState.CLOSED,
        SequentialRunDelegationState.QUARANTINED,
    }:
        raise SequentialRunDelegationValidationError("terminal delegation cannot be replaced.")
    if replacement.state is SequentialRunDelegationState.REVOKED:
        if current.state is SequentialRunDelegationState.REVOKED:
            if (
                current.active_operation_id is None
                or replacement.active_operation_id is not None
                or replacement.allowance_reserved != current.allowance_reserved
                or replacement.next_allowance_ordinal != current.next_allowance_ordinal
                or replacement.terminal_at != current.terminal_at
                or replacement.terminal_reason is not current.terminal_reason
            ):
                raise SequentialRunDelegationValidationError(
                    "revoked delegation replacement is not an exact active-operation clearance."
                )
        elif current.state not in {
            SequentialRunDelegationState.ACTIVE,
            SequentialRunDelegationState.EXHAUSTED,
            SequentialRunDelegationState.EXPIRED,
        }:
            raise SequentialRunDelegationValidationError("delegation revocation source is invalid.")
    if replacement.state is SequentialRunDelegationState.CLOSED and (
        (
            replacement.terminal_reason is SequentialRunDelegationTerminalReason.RUN_CANCELLED
            and current.state is not SequentialRunDelegationState.REVOKED
        )
        or (
            replacement.terminal_reason
            in {
                SequentialRunDelegationTerminalReason.RUN_COMPLETED,
                SequentialRunDelegationTerminalReason.RUN_FAILED,
            }
            and current.state
            not in {
                SequentialRunDelegationState.ACTIVE,
                SequentialRunDelegationState.EXHAUSTED,
                SequentialRunDelegationState.EXPIRED,
            }
        )
    ):
        raise SequentialRunDelegationValidationError("delegation closure source is invalid.")
