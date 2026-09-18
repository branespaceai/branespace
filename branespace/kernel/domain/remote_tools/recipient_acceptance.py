"""Exact static-MCP recipient consent metadata; replay never grants live authority."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agent_tools.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import validate_connection_id

STATIC_MCP_RECIPIENT_SCHEMA_ID = "agent.tool.recipient_acceptance.static_mcp.v1"
RECIPIENT_ACCEPTANCE_RELATION = "agent.tool.recipient_acceptance.connection.v1"
RECIPIENT_ACCEPTANCE_EVENT_SOURCE = "kernel.agent_tools"
RECIPIENT_ACCEPTANCE_EVENTS = (
    "kernel.agent_tool.recipient_acceptance.accepted",
    "kernel.agent_tool.recipient_acceptance.invalidated",
)
_DIGEST_FIELDS = frozenset(
    (
        "source_binding_digest",
        "client_binding_digest",
        "connection_binding_digest",
        "endpoint_projection_digest",
        "bearer_response_guard_digest",
        "trusted_rendering_digest",
    )
)
_FIELDS = _DIGEST_FIELDS | {
    "schema_id",
    "schema_version",
    "acceptance_id",
    "revision",
    "state",
    "source_id",
    "connection_id",
    "connection_revision",
    "connection_event_id",
}
_EVENT_FIELDS = frozenset(
    (
        "schema_version",
        "revision",
        "acceptance_id",
        "source_binding_digest",
        "acceptance_digest",
        "expected_revision",
    )
)


def _invalid():
    raise AgentToolContractValidationError("recipient_acceptance_invalid")


def static_mcp_recipient_acceptance_id(*, connection_id: str, source_id: str) -> str:
    validate_connection_id(connection_id)
    try:
        require_identifier(source_id)
    except AgentToolContractValidationError:
        require_correlation_id(source_id)
    return str(
        uuid.uuid5(
            uuid.UUID(hex=connection_id[5:]), STATIC_MCP_RECIPIENT_SCHEMA_ID + "/" + source_id
        )
    )


@dataclass(frozen=True, slots=True, repr=False)
class StaticMcpRecipientAcceptance:
    payload: Mapping[str, Any]

    def __post_init__(self):
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if (
            not isinstance(value, Mapping)
            or set(value) != _FIELDS
            or value["schema_id"] != STATIC_MCP_RECIPIENT_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["state"] not in ("accepted", "invalidated")
        ):
            _invalid()
        for name in ("revision", "connection_revision"):
            if type(value[name]) is not int or not 1 <= value[name] < 2**63:
                _invalid()
        for name in ("acceptance_id", "connection_event_id"):
            require_correlation_id(value[name])
        for name in _DIGEST_FIELDS:
            require_digest(value[name])
        if value["acceptance_id"] != static_mcp_recipient_acceptance_id(
            connection_id=value["connection_id"], source_id=value["source_id"]
        ):
            _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(STATIC_MCP_RECIPIENT_SCHEMA_ID, self.payload)

    @property
    def relation_id(self) -> str:
        return str(
            uuid.uuid5(uuid.UUID(self.payload["acceptance_id"]), RECIPIENT_ACCEPTANCE_RELATION)
        )

    @property
    def relation_participants(self) -> tuple[RelationParticipant, ...]:
        return (
            RelationParticipant(
                "acceptance", RelationTargetType.BRANE, self.payload["acceptance_id"], 1
            ),
            RelationParticipant(
                "connection", RelationTargetType.EVENT, self.payload["connection_event_id"], 2
            ),
        )


def replay_recipient_acceptance(current, event_type, payload) -> StaticMcpRecipientAcceptance:
    value = bounded_json_value(payload, maximum_bytes=8192)
    accepted = event_type == RECIPIENT_ACCEPTANCE_EVENTS[0]
    if (
        event_type not in RECIPIENT_ACCEPTANCE_EVENTS
        or not isinstance(value, Mapping)
        or set(value)
        != _EVENT_FIELDS
        | (
            {
                "record",
                "presenter_origin",
                "presenter_decision_proof_digest",
                "catalog_grant_event_id",
            }
            if accepted
            else {"diagnostic_code"}
        )
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
        or type(value["expected_revision"]) is not int
        or (current is not None and type(current) is not StaticMcpRecipientAcceptance)
    ):
        _invalid()
    previous = 0 if current is None else current.payload["revision"]
    if value["expected_revision"] != previous or value["revision"] != previous + 1:
        _invalid()
    if accepted:
        record = StaticMcpRecipientAcceptance(value["record"])
        require_digest(value["presenter_decision_proof_digest"])
        require_correlation_id(value["catalog_grant_event_id"])
        if (
            record.payload["state"] != "accepted"
            or value["presenter_origin"] not in ("cli_tty", "web_shell")
            or value["acceptance_digest"] != record.digest
        ):
            _invalid()
    else:
        if (
            current is None
            or current.payload["state"] != "accepted"
            or value["acceptance_digest"] != current.digest
            or value["diagnostic_code"] != "credential_reflection_blocked"
        ):
            _invalid()
        record = StaticMcpRecipientAcceptance(
            dict(current.payload, state="invalidated", revision=previous + 1)
        )
    if (
        record.payload["revision"] != value["revision"]
        or record.payload["acceptance_id"] != value["acceptance_id"]
        or record.payload["source_binding_digest"] != value["source_binding_digest"]
        or (
            current is not None
            and any(
                record.payload[name] != current.payload[name]
                for name in ("acceptance_id", "source_id", "connection_id")
            )
        )
    ):
        _invalid()
    return record


def recipient_accepted_event(
    current,
    replacement,
    *,
    presenter_origin,
    presenter_decision_proof_digest,
    catalog_grant_event_id,
):
    if type(replacement) is not StaticMcpRecipientAcceptance or (
        current is not None and type(current) is not StaticMcpRecipientAcceptance
    ):
        _invalid()
    payload = {
        "schema_version": 1,
        "revision": replacement.payload["revision"],
        "acceptance_id": replacement.payload["acceptance_id"],
        "source_binding_digest": replacement.payload["source_binding_digest"],
        "acceptance_digest": replacement.digest,
        "expected_revision": 0 if current is None else current.payload["revision"],
        "record": replacement.payload,
        "presenter_origin": presenter_origin,
        "presenter_decision_proof_digest": presenter_decision_proof_digest,
        "catalog_grant_event_id": catalog_grant_event_id,
    }
    if replay_recipient_acceptance(current, RECIPIENT_ACCEPTANCE_EVENTS[0], payload) != replacement:
        _invalid()
    return payload


def recipient_invalidated_event(current):
    if type(current) is not StaticMcpRecipientAcceptance:
        _invalid()
    payload = {
        "schema_version": 1,
        "revision": current.payload["revision"] + 1,
        "acceptance_id": current.payload["acceptance_id"],
        "source_binding_digest": current.payload["source_binding_digest"],
        "acceptance_digest": current.digest,
        "expected_revision": current.payload["revision"],
        "diagnostic_code": "credential_reflection_blocked",
    }
    replay_recipient_acceptance(current, RECIPIENT_ACCEPTANCE_EVENTS[1], payload)
    return payload
