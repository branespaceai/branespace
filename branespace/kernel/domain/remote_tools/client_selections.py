"""Closed gateway-choice intent and deterministic replay, without live authority."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.agent_tools.declarations.facets import (
    AgentToolRemoteClientBinding,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.agent_tools.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import validate_connection_id

REMOTE_CLIENT_SELECTION_SCHEMA_ID = "agent.tool.remote_client.selection.v1"
REMOTE_CLIENT_SELECTION_RELATION = "agent.tool.remote_client.selection.connection.v1"
REMOTE_CLIENT_SELECTION_EVENT_SOURCE = "kernel.agent_tools"
REMOTE_CLIENT_SELECTION_EVENTS = (
    "kernel.agent_tool.remote_client.selected",
    "kernel.agent_tool.remote_client.cleared",
)
_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "selection_id",
        "revision",
        "state",
        "source_binding",
        "client_binding",
        "connection_id",
        "connection_revision",
        "connection_event_id",
        "connection_binding_digest",
        "endpoint_projection_digest",
        "remote_client_options_snapshot_id",
        "option_id",
    )
)


def _invalid():
    raise AgentToolContractValidationError("remote_client_selection_invalid")


def remote_client_selection_id(*, connection_id: str, source_id: str) -> str:
    validate_connection_id(connection_id)
    if type(source_id) is not str or not 1 <= len(source_id) <= 255:
        _invalid()
    return str(
        uuid.uuid5(
            uuid.UUID(hex=connection_id[5:]), REMOTE_CLIENT_SELECTION_SCHEMA_ID + "/" + source_id
        )
    )


@dataclass(frozen=True, slots=True, repr=False)
class SavedRemoteClientSelection:
    payload: Mapping[str, Any]

    def __post_init__(self):
        value = bounded_json_value(self.payload, maximum_bytes=32_768)
        if (
            not isinstance(value, Mapping)
            or set(value) != _FIELDS
            or value["schema_id"] != REMOTE_CLIENT_SELECTION_SCHEMA_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["state"] not in ("selected", "cleared")
        ):
            _invalid()
        for name in ("revision", "connection_revision"):
            if type(value[name]) is not int or not 1 <= value[name] < 2**63:
                _invalid()
        for name in (
            "selection_id",
            "connection_event_id",
            "remote_client_options_snapshot_id",
            "option_id",
        ):
            require_correlation_id(value[name])
        validate_connection_id(value["connection_id"])
        for name in ("connection_binding_digest", "endpoint_projection_digest"):
            require_digest(value[name])
        source = AgentToolRemoteSourceBinding(value["source_binding"])
        client = AgentToolRemoteClientBinding(value["client_binding"])
        if value["selection_id"] != remote_client_selection_id(
            connection_id=value["connection_id"], source_id=source.payload["source_id"]
        ) or any(
            source.payload[name] != client.payload[name]
            for name in ("connection_type_id", "transport_class")
        ):
            _invalid()
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(REMOTE_CLIENT_SELECTION_SCHEMA_ID, self.payload)

    @property
    def relation_id(self) -> str:
        return str(
            uuid.uuid5(uuid.UUID(self.payload["selection_id"]), REMOTE_CLIENT_SELECTION_RELATION)
        )

    @property
    def relation_participants(self) -> tuple[RelationParticipant, ...]:
        return (
            RelationParticipant(
                "selection", RelationTargetType.BRANE, self.payload["selection_id"], 1
            ),
            RelationParticipant(
                "connection", RelationTargetType.EVENT, self.payload["connection_event_id"], 2
            ),
        )


def replay_remote_client_selection(current, event_type, payload) -> SavedRemoteClientSelection:
    value = bounded_json_value(payload, maximum_bytes=65_536)
    if (
        event_type not in REMOTE_CLIENT_SELECTION_EVENTS
        or not isinstance(value, Mapping)
        or set(value)
        != {
            "schema_version",
            "revision",
            "selection_id",
            "expected_revision",
            "record",
            "record_digest",
        }
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["expected_revision"]) is not int
        or type(value["revision"]) is not int
        or (current is not None and type(current) is not SavedRemoteClientSelection)
    ):
        _invalid()
    record = SavedRemoteClientSelection(value["record"])
    expected = 0 if current is None else current.payload["revision"]
    if (
        value["expected_revision"] != expected
        or value["revision"] != expected + 1
        or value["revision"] != record.payload["revision"]
        or value["selection_id"] != record.payload["selection_id"]
        or value["record_digest"] != record.digest
        or (current is not None and current.payload["selection_id"] != value["selection_id"])
    ):
        _invalid()
    clearing = event_type == REMOTE_CLIENT_SELECTION_EVENTS[1]
    if record.payload["state"] != ("cleared" if clearing else "selected"):
        _invalid()
    if clearing and (
        current is None
        or current.payload["state"] != "selected"
        or record.payload != dict(current.payload, revision=expected + 1, state="cleared")
    ):
        _invalid()
    return record


def remote_client_selection_event(current, replacement) -> tuple[str, Mapping[str, Any]]:
    if type(replacement) is not SavedRemoteClientSelection:
        _invalid()
    event_type = REMOTE_CLIENT_SELECTION_EVENTS[replacement.payload["state"] == "cleared"]
    payload = {
        "schema_version": 1,
        "revision": replacement.payload["revision"],
        "selection_id": replacement.payload["selection_id"],
        "expected_revision": 0 if current is None else current.payload["revision"],
        "record": replacement.payload,
        "record_digest": replacement.digest,
    }
    if replay_remote_client_selection(current, event_type, payload) != replacement:
        _invalid()
    return event_type, payload
