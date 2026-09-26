"""Domain-separated Web decisions for exact acquisition and model disclosure."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.artifact_approvals import ComputerArtifactApproval
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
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

ARTIFACT_PRESENTER_PROOF_SCHEMA_ID = "agent.run.web_shell_computer_artifact_presenter_proof.v1"
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "presenter_session_id",
        "target_kind",
        "stage",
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
class ComputerArtifactPresenterProof:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            if (
                not isinstance(value, Mapping)
                or set(value) != _FIELDS
                or value["schema_id"] != ARTIFACT_PRESENTER_PROOF_SCHEMA_ID
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["target_kind"] != "computer_artifact"
                or value["stage"] not in ("read", "disclose")
                or value["decision"] not in ("approve", "deny")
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
            if _timestamp("issued_at", value["issued_at"]) >= _timestamp(
                "expires_at", value["expires_at"]
            ):
                raise ValueError
        except ValueError, TypeError, KeyError:
            raise WebShellPresenterValidationError(
                "computer artifact presenter proof is invalid."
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
        self,
        *,
        approval: ComputerArtifactApproval,
        binding: WebShellPresenterSessionBinding,
        now: str,
    ) -> ComputerArtifactApproval:
        """Join the trusted target; this value check does not authenticate the MAC."""
        value = self.payload
        target = approval.payload
        if (
            target["state"] != "prepared"
            or any(
                value[key] != target[key]
                for key in (
                    "stage",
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
            raise WebShellPresenterValidationError("computer artifact presenter target changed.")
        return approval.transition(
            "approved" if value["decision"] == "approve" else "denied",
            now=now,
            presenter_decision_proof_digest=self.digest,
        )

    def __repr__(self) -> str:
        return "<ComputerArtifactPresenterProof material=redacted>"


def apply_artifact_proof(registry, *, proof, approval, host_generation_id, approval_cas):
    """Reuse Job-session cryptography, never its tool-approval authority."""
    from .registry import WebShellPresenterProofRejectedError

    try:
        if (
            type(proof) is not ComputerArtifactPresenterProof
            or type(approval) is not ComputerArtifactApproval
            or not callable(approval_cas)
        ):
            raise ValueError
        exact = ComputerArtifactPresenterProof(proof.payload)
        target = ComputerArtifactApproval(approval.payload)
        require_correlation_id(host_generation_id)
    except ValueError, TypeError:
        raise WebShellPresenterProofRejectedError("computer_artifact_proof_rejected") from None
    with registry._lock:
        return registry._tool_presenters._apply_locked(
            proof=exact,
            approval=target,
            host_generation_id=host_generation_id,
            approval_cas=approval_cas,
            now=registry._utc_snapshot(),
        )
