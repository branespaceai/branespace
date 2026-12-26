"""Closed, content-free Web decisions for one prepared Agent-tool operation."""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_OPERATION_APPROVAL_SECONDS,
    require_correlation_id,
    require_digest,
)

from .dtos import (
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
    _authority_scope,
    _hmac_sha256,
    _shell_origin,
    _text,
    _timestamp,
)
from .session_records import WebShellPresenterProofRejectedError


class ToolProofExpiredBeforeWrite(WebShellPresenterProofRejectedError):
    """The owner refused the click before attempting any mutation."""


def apply_tool_decision(record, used, proof, approval, timestamp, cas, rejected):
    """Both presenters hold the registry lock through verification and the owner's CAS."""
    try:
        replacement = proof.decision_record(
            approval=approval, binding=record.binding, now=timestamp
        )
    except ValueError, TypeError:
        raise rejected() from None
    computed = hmac.digest(bytes(record.key), proof.mac_preimage(), "sha256")
    supplied = bytes.fromhex(proof.payload["mac"].removeprefix("hmac-sha256:"))
    if not hmac.compare_digest(computed, supplied):
        raise rejected()
    nonce = proof.payload["presenter_nonce"]
    used.add(nonce)
    try:
        return cas(approval, replacement, timestamp)
    except ToolProofExpiredBeforeWrite:
        # Only a proven pre-write refusal permits a new click on this challenge.
        # Unknown outcomes must keep the nonce spent.
        used.discard(nonce)
        raise


TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID = "agent.run.web_shell_tool_operation_presenter_proof.v1"
TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID = "agent.run.web_shell_tool_operation_presenter_proof.v2"
MAX_TOOL_OPERATION_PRESENTER_DECISIONS = 4096
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "presenter_session_id",
        "target_kind",
        "approval_id",
        "challenge_id",
        "decision",
        "canonical_request_digest",
        "trusted_rendering_digest",
        "fingerprint",
        "actor_id",
        "authority_scope",
        "shell_origin",
        "issued_at",
        "expires_at",
        "presenter_nonce",
        "mac",
    }
)


@dataclass(frozen=True, slots=True, repr=False)
class ToolOperationPresenterProof:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            remembered = (
                isinstance(value, Mapping)
                and value.get("schema_id") == TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID
            )
            if (
                not isinstance(value, Mapping)
                or set(value) != (_FIELDS | {"remember_scope"} if remembered else _FIELDS)
                or value["schema_id"]
                not in (
                    TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
                    TOOL_REMEMBERED_PRESENTER_PROOF_SCHEMA_ID,
                )
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["target_kind"] != "tool_operation"
                or value["decision"] not in ("approve", "deny")
            ):
                raise ValueError
            if remembered and (
                value["remember_scope"]
                not in (
                    "request",
                    "request_connection",
                    "conversation",
                    "conversation_connection",
                    "profile",
                )
                or value["decision"] != "approve"
            ):
                raise ValueError
            for key in ("presenter_session_id", "approval_id", "challenge_id", "presenter_nonce"):
                require_correlation_id(value[key])
            for key in ("canonical_request_digest", "trusted_rendering_digest"):
                require_digest(value[key])
            if (
                value["fingerprint"]
                != value["trusted_rendering_digest"].removeprefix("sha256:")[:16]
            ):
                raise ValueError
            _text("actor_id", value["actor_id"])
            _authority_scope(value["authority_scope"])
            _shell_origin(value["shell_origin"])
            _hmac_sha256("mac", value["mac"])
            issued = _timestamp("issued_at", value["issued_at"])
            expires = _timestamp("expires_at", value["expires_at"])
            if not 0 < (expires - issued).total_seconds() <= MAX_OPERATION_APPROVAL_SECONDS:
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise WebShellPresenterValidationError(
                "tool operation presenter proof is invalid."
            ) from None
        object.__setattr__(self, "payload", value)

    def unsigned_payload(self) -> dict[str, Any]:
        return {key: value for key, value in self.payload.items() if key != "mac"}

    def mac_preimage(self) -> bytes:
        return (self.payload["schema_id"] + "\0").encode("ascii") + canonical_json_bytes(
            self.unsigned_payload()
        )

    @property
    def digest(self) -> str:
        return tool_value_digest(self.payload["schema_id"] + ".digest", self.payload)

    def decision_record(
        self, *, approval: ToolOperationApproval, binding: WebShellPresenterSessionBinding, now: str
    ) -> ToolOperationApproval:
        """Join the trusted target; this value check does not authenticate the MAC."""
        value = self.payload
        target = approval.payload
        if (
            target["state"] != "prepared"
            or self.payload.get("remember_scope") is not None
            and not (
                target["source_class"] == "remote_mcp"
                or target["source_class"] == "typed_capability"
                and target["authentication_class"] == "none"
                and target["leaf_scope_schema_id"] == "agent.tool.execution.authority_scope.v1"
                and self.payload["remember_scope"] in ("request", "conversation")
            )
            or target["presenter_origin"] != "local.http"
            or any(
                value[key] != target[key]
                for key in (
                    "presenter_session_id",
                    "approval_id",
                    "challenge_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                )
            )
            or value["presenter_nonce"] != target["nonce"]
            or any(
                value[key] != getattr(binding, key)
                for key in (
                    "presenter_session_id",
                    "actor_id",
                    "authority_scope",
                    "shell_origin",
                )
            )
            or not (
                max(
                    _timestamp("issued_at", binding.issued_at),
                    _timestamp("issued_at", target["issued_at"]),
                )
                <= _timestamp("issued_at", value["issued_at"])
                <= _timestamp("now", now)
                < _timestamp("expires_at", value["expires_at"])
                <= min(
                    _timestamp("expires_at", binding.expires_at),
                    _timestamp("deadline", target["deadline"]),
                )
            )
        ):
            raise WebShellPresenterValidationError("tool operation presenter target changed.")
        return approval.transition(
            "approved" if value["decision"] == "approve" else "denied",
            expected_revision=1,
            now=now,
            presenter_decision_proof_digest=self.digest,
        )

    def __repr__(self) -> str:
        return "<ToolOperationPresenterProof material=redacted>"
