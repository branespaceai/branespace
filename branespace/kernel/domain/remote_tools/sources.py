"""Closed custom-source metadata and deterministic lifecycle replay. No effects."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from branespace.kernel.domain.agent_tools.declarations.facets import (
    AgentToolRemoteSourceBinding,
    remote_endpoint_field_projection_digest,
    validate_remote_source_content,
)
from branespace.kernel.domain.agent_tools.values.json_values import (
    bounded_json_value,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.connections import validate_connection_id

CUSTOM_REMOTE_SOURCE_SCHEMA_ID = "agent.tool.remote_source.custom.v1"
REMOTE_SOURCE_CONNECTION_RELATION = "agent.tool.remote_source.connection.v1"
REMOTE_SOURCE_EVENT_SOURCE = "kernel.agent_tools"
REMOTE_SOURCE_EVENTS = tuple(
    "kernel.agent_tool.remote_source." + name
    for name in ("created", "updated", "disabled", "deleted")
)


def _invalid():
    raise AgentToolContractValidationError("custom_remote_source_invalid")


@dataclass(frozen=True, slots=True, repr=False)
class CustomRemoteSourceContent:
    payload: Mapping[str, Any]

    def __post_init__(self):
        object.__setattr__(
            self, "payload", validate_remote_source_content(self.payload, custom=True)
        )

    @property
    def digest(self) -> str:
        return tool_value_digest(CUSTOM_REMOTE_SOURCE_SCHEMA_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class CustomRemoteSource:
    source_brane_id: str
    revision: int
    state: str
    content: CustomRemoteSourceContent
    connection_id: str
    connection_created_event_id: str

    def __post_init__(self):
        require_correlation_id(self.source_brane_id)
        require_correlation_id(self.connection_created_event_id)
        validate_connection_id(self.connection_id)
        if (
            type(self.revision) is not int
            or not 1 <= self.revision < 2**63
            or self.state not in ("active", "disabled", "deleted")
            or type(self.content) is not CustomRemoteSourceContent
        ):
            _invalid()

    @property
    def relation_id(self) -> str:
        return str(uuid.uuid5(uuid.UUID(self.source_brane_id), REMOTE_SOURCE_CONNECTION_RELATION))

    @property
    def relation_digest(self) -> str:
        return tool_value_digest(
            REMOTE_SOURCE_CONNECTION_RELATION,
            {
                "schema_version": 1,
                "source_brane_id": self.source_brane_id,
                "connection_id": self.connection_id,
                "connection_created_event_id": self.connection_created_event_id,
            },
        )

    @property
    def relation_participants(self) -> tuple[RelationParticipant, ...]:
        return (
            RelationParticipant("source", RelationTargetType.BRANE, self.source_brane_id, 1),
            RelationParticipant(
                "connection", RelationTargetType.EVENT, self.connection_created_event_id, 2
            ),
        )

    @property
    def binding(self) -> AgentToolRemoteSourceBinding:
        value = self.content.payload
        return AgentToolRemoteSourceBinding(
            {
                "schema_id": "agent.tool.remote_source.binding.v1",
                "schema_version": 1,
                "origin_class": "custom_brane",
                "source_id": self.source_brane_id,
                "source_brane_id": self.source_brane_id,
                "source_revision": self.revision,
                "source_content_digest": self.content.digest,
                "source_relation_digest": self.relation_digest,
                **{
                    name: value[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "transport_class",
                        "authentication_class",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "registration_requirement_class",
                        "client_registration_declaration_id",
                        "client_registration_declaration_digest",
                    )
                },
                "endpoint_field_projection_digest": remote_endpoint_field_projection_digest(
                    **{
                        name: value[name]
                        for name in (
                            "connection_type_id",
                            "connection_type_declaration_digest",
                            "endpoint_setting_field",
                        )
                    }
                ),
                **dict.fromkeys(
                    (
                        "owner_plugin_id",
                        "activated_manifest_digest",
                        "runtime_artifact_revision",
                        "source_facet_digest",
                    )
                ),
            }
        )


def replay_remote_source_event(
    current: CustomRemoteSource | None, event_type: str, payload: Mapping[str, Any]
) -> CustomRemoteSource:
    value = bounded_json_value(payload, maximum_bytes=16_384)
    if event_type not in REMOTE_SOURCE_EVENTS or not isinstance(value, Mapping):
        _invalid()
    creating = event_type == REMOTE_SOURCE_EVENTS[0]
    replacing = event_type == REMOTE_SOURCE_EVENTS[1]
    fields = {"schema_version", "revision", "source_brane_id"}
    if not creating:
        fields.add("expected_revision")
    if creating or replacing:
        fields |= {
            "content",
            "content_digest",
            "connection_id",
            "connection_created_event_id",
            "source_binding_digest",
        }
    if (
        set(value) != fields
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or type(value["revision"]) is not int
    ):
        _invalid()
    if creating:
        if current is not None or value["revision"] != 1:
            _invalid()
    elif (
        type(current) is not CustomRemoteSource
        or current.state == "deleted"
        or current.source_brane_id != value["source_brane_id"]
        or type(value["expected_revision"]) is not int
        or current.revision != value["expected_revision"]
        or value["revision"] != current.revision + 1
        or (event_type != REMOTE_SOURCE_EVENTS[3] and current.state != "active")
    ):
        _invalid()
    if creating or replacing:
        result = CustomRemoteSource(
            value["source_brane_id"],
            value["revision"],
            "active",
            CustomRemoteSourceContent(value["content"]),
            value["connection_id"],
            value["connection_created_event_id"],
        )
        if (
            result.content.digest != value["content_digest"]
            or result.binding.digest != value["source_binding_digest"]
        ):
            _invalid()
        return result
    return replace(
        current,
        revision=value["revision"],
        state="disabled" if event_type == REMOTE_SOURCE_EVENTS[2] else "deleted",
    )


def remote_source_event_payload(
    current: CustomRemoteSource | None, replacement: CustomRemoteSource
) -> tuple[str, Mapping[str, Any]]:
    if type(replacement) is not CustomRemoteSource or (
        current is not None and type(current) is not CustomRemoteSource
    ):
        _invalid()
    action = (
        "created"
        if current is None
        else "updated"
        if replacement.state == "active"
        else replacement.state
    )
    event_type = "kernel.agent_tool.remote_source." + action
    payload = {
        "schema_version": 1,
        "revision": replacement.revision,
        "source_brane_id": replacement.source_brane_id,
    }
    if current is not None:
        payload["expected_revision"] = current.revision
    if action in ("created", "updated"):
        payload.update(
            content=replacement.content.payload,
            content_digest=replacement.content.digest,
            connection_id=replacement.connection_id,
            connection_created_event_id=replacement.connection_created_event_id,
            source_binding_digest=replacement.binding.digest,
        )
    if replay_remote_source_event(current, event_type, payload) != replacement:
        _invalid()
    return event_type, bounded_json_value(payload, maximum_bytes=16_384)
