"""One exact static-MCP recipient decision under the private root presenter."""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)

from .dtos import _authority_scope, _hmac_sha256, _shell_origin, _text, _timestamp
from .tool_operation_proof import MAX_TOOL_OPERATION_PRESENTER_DECISIONS

STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID = "agent.tool.web_shell_static_mcp_recipient_proof.v1"
_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "presenter_session_id",
        "host_generation_id",
        "target_kind",
        "authority_requirement_id",
        "decision",
        "canonical_request_digest",
        "trusted_rendering_digest",
        "fingerprint",
        "actor_id",
        "authority_scope",
        "shell_origin",
        "issued_at",
        "expires_at",
        "mac",
    )
)


@dataclass(frozen=True, slots=True, repr=False)
class StaticMcpRecipientProof:
    payload: Mapping[str, Any]

    def __post_init__(self):
        try:
            value = bounded_json_value(self.payload, maximum_bytes=16_384)
            if (
                not isinstance(value, Mapping)
                or set(value) != _FIELDS
                or value["schema_id"] != STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID
                or type(value["schema_version"]) is not int
                or value["schema_version"] != 1
                or value["target_kind"] != "static_mcp_recipient"
                or value["decision"] != "accept"
            ):
                raise ValueError
            for name in ("presenter_session_id", "host_generation_id", "authority_requirement_id"):
                require_correlation_id(value[name])
            for name in ("canonical_request_digest", "trusted_rendering_digest"):
                require_digest(value[name])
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
            raise ValueError("static_mcp_recipient_proof_invalid") from None
        object.__setattr__(self, "payload", value)

    def mac_preimage(self):
        return (STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID + "\0").encode("ascii") + canonical_json_bytes(
            {key: value for key, value in self.payload.items() if key != "mac"}
        )

    @property
    def digest(self):
        return tool_value_digest(STATIC_MCP_RECIPIENT_PROOF_SCHEMA_ID + ".digest", self.payload)

    def __repr__(self):
        return "<StaticMcpRecipientProof material=redacted>"


def apply_recipient_proof(registry, *, proof, review, acceptance_cas):
    """Registry delegate. The callback only persists metadata; no effects/reentry."""
    from .registry import WebShellPresenterProofRejectedError

    verified = False
    try:
        if type(proof) is not StaticMcpRecipientProof or not callable(acceptance_cas):
            raise ValueError
        exact = StaticMcpRecipientProof(proof.payload)
        value = exact.payload
        with registry._lock:
            now = registry._utc_snapshot()
            record = registry._active_record(value["presenter_session_id"], now=now)
            nonce = value["authority_requirement_id"]
            if (
                record is None
                or value["host_generation_id"] != registry._host_generation_id
                or not registry._presenter_authority_is_active(record.binding)
                or nonce in record.used_tool_nonces
                or len(record.used_tool_nonces) >= MAX_TOOL_OPERATION_PRESENTER_DECISIONS
            ):
                raise ValueError
            if any(
                value[key] != review[key]
                for key in (
                    "authority_requirement_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                    "fingerprint",
                )
            ) or any(
                value[key] != getattr(record.binding, key)
                for key in ("presenter_session_id", "actor_id", "authority_scope", "shell_origin")
            ):
                raise ValueError

            def stamp(name, item):
                return _timestamp(name, item[name])

            if not (
                max(stamp("issued_at", review), _timestamp("issued_at", record.binding.issued_at))
                <= stamp("issued_at", value)
                <= now
                < stamp("expires_at", value)
                <= min(
                    stamp("expires_at", review), _timestamp("expires_at", record.binding.expires_at)
                )
            ):
                raise ValueError
            if not hmac.compare_digest(
                hmac.digest(bytes(record.key), exact.mac_preimage(), "sha256"),
                bytes.fromhex(value["mac"].removeprefix("hmac-sha256:")),
            ):
                raise ValueError
            record.used_tool_nonces.add(nonce)
            # Keep callback failures distinct; consumed nonces are never restored.
            verified = True
            return acceptance_cas(exact.digest)
    except ValueError, TypeError, KeyError, AttributeError:
        if verified:
            raise
        raise WebShellPresenterProofRejectedError("static_mcp_recipient_proof_rejected") from None
