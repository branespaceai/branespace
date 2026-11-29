"""Inert contribution evidence for exact typed tools and tool-aware models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_ID,
)
from branespace.kernel.domain.tools.agent.declarations.execution_context import (
    EXECUTION_CONTEXT_SCHEMA_ID,
    validate_execution_context,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    POLICY_CHOICES,
    AgentToolContractPolicy,
)
from branespace.kernel.domain.tools.agent.declarations.projections import (
    AgentToolRequestProjection,
    AgentToolResponseProjection,
)
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.remote.catalog import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
    MCP_CATALOG_READ_CONTRACT_ID,
)
from branespace.kernel.domain.tools.remote.invocation import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    MCP_TOOL_INVOKE_CONTRACT_ID,
)

TOOL_PROJECTION_FACET_ID = "agent.tool.projection.v1"
MODEL_TOOL_COMPATIBILITY_FACET_ID = "model.infer.tool_contract_compatibility.v1"
_PROJECTION_FIELDS = frozenset(
    {
        "projection_id",
        "provider_id",
        "capability_name",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
        "public_name",
        "public_description",
        "request_projection_digest",
        "response_projection_digest",
        "agent_tool_contract_policy_digest",
        "agent_tool_policy_digest",
    }
)
_MODEL_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "provider_id",
        "model_id",
        "contract_steward_plugin_id",
        "contract_id",
        "contract_digest",
    }
)
_MODEL_PACKAGES = {
    MODEL_INFER_TOOLS_CONTRACT_ID: MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID: MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_ID: MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID: MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID: MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
}


def model_tool_package_digest(contract_id):
    """Resolve only a closed, Core-owned function-tool inference package."""
    return _MODEL_PACKAGES.get(contract_id)


def validate_agent_tool_projection_declaration(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=8192)
    if not isinstance(value, Mapping) or set(value) != _PROJECTION_FIELDS - {
        "agent_tool_policy_digest"
    }:
        raise AgentToolContractValidationError("tool_projection_declaration_invalid")
    # The temporary value checks only shape. It is never published or admitted.
    AgentToolProjection(dict(value) | {"agent_tool_policy_digest": "sha256:" + "0" * 64})
    return value


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolProjection:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=8192)
        if not isinstance(value, Mapping) or set(value) != _PROJECTION_FIELDS:
            raise AgentToolContractValidationError("tool_projection_facet_invalid")
        bounded_text(value["public_name"], 128, minimum=1)
        bounded_text(value["public_description"], 2048)
        for key in _PROJECTION_FIELDS - {"public_name", "public_description"}:
            if key.endswith("digest"):
                require_digest(value[key])
            else:
                require_identifier(value[key], versioned=key == "contract_id")
        if not value["contract_id"].startswith(value["capability_name"] + "."):
            raise AgentToolContractValidationError("tool_projection_facet_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(TOOL_PROJECTION_FACET_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolContractFamily:
    """One atomic steward declaration; the host separately verifies activation."""

    request_projection: AgentToolRequestProjection
    response_projection: AgentToolResponseProjection
    policy: AgentToolContractPolicy
    execution_context: Mapping[str, Any] | None = None

    @classmethod
    def from_declaration(
        cls, value: Mapping[str, Any], *, steward_plugin_id: str
    ) -> AgentToolContractFamily:
        value = bounded_json_value(value, maximum_bytes=196_608, maximum_depth=40)
        if not isinstance(value, Mapping) or set(value) - {"execution_context"} != {
            "package",
            "model_authorable_fields",
            "model_disclosable_fields",
            "policy",
        }:
            raise AgentToolContractValidationError("tool_contract_family_invalid")
        if not isinstance(value["policy"], Mapping) or set(value["policy"]) != set(POLICY_CHOICES):
            raise AgentToolContractValidationError("tool_contract_family_invalid")
        try:
            (package,) = parse_capability_contract_packages([value["package"]])
        except CapabilityContractDeclarationValidationError:
            raise AgentToolContractValidationError("tool_contract_family_invalid") from None
        request = AgentToolRequestProjection.from_package(
            package,
            steward_plugin_id=steward_plugin_id,
            model_authorable_fields=value["model_authorable_fields"],
        )
        response = AgentToolResponseProjection.from_package(
            package,
            steward_plugin_id=steward_plugin_id,
            model_disclosable_fields=value["model_disclosable_fields"],
        )
        coordinates = {
            key: request.payload[key]
            for key in (
                "contract_steward_plugin_id",
                "capability_name",
                "contract_id",
                "contract_digest",
            )
        }
        policy = AgentToolContractPolicy(
            dict(value["policy"])
            | coordinates
            | {
                "schema_id": "agent.tool.contract_policy.v1",
                "schema_version": 1,
                "request_projection_digest": request.digest,
                "response_projection_digest": response.digest,
            }
        )
        return cls(
            request,
            response,
            policy,
            validate_execution_context(value["execution_context"])
            if "execution_context" in value
            else None,
        )

    def __post_init__(self) -> None:
        if self.execution_context is not None:
            object.__setattr__(
                self, "execution_context", validate_execution_context(self.execution_context)
            )
        if (
            type(self.request_projection) is not AgentToolRequestProjection
            or type(self.response_projection) is not AgentToolResponseProjection
            or type(self.policy) is not AgentToolContractPolicy
        ):
            raise AgentToolContractValidationError("tool_contract_family_invalid")

        request = self.request_projection
        response = self.response_projection
        if (
            request.package != response.package
            or any(
                request.payload[key] != self.policy.payload[key]
                or response.payload[key] != self.policy.payload[key]
                for key in (
                    "capability_name",
                    "contract_id",
                    "contract_digest",
                    "contract_steward_plugin_id",
                )
            )
            or (request.digest, response.digest)
            != (
                self.policy.payload["request_projection_digest"],
                self.policy.payload["response_projection_digest"],
            )
        ):
            raise AgentToolContractValidationError("tool_contract_family_invalid")

    @property
    def execution_context_digest(self) -> str | None:
        if self.execution_context is None:
            return None
        return tool_value_digest(EXECUTION_CONTEXT_SCHEMA_ID, self.execution_context)


@dataclass(frozen=True, slots=True, repr=False)
class ModelToolContractCompatibility:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if not isinstance(value, Mapping) or set(value) != _MODEL_FIELDS:
            raise AgentToolContractValidationError("model_tool_compatibility_invalid")
        if (
            value["schema_id"] != MODEL_TOOL_COMPATIBILITY_FACET_ID
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
        ):
            raise AgentToolContractValidationError("model_tool_compatibility_invalid")
        require_identifier(value["provider_id"])
        require_identifier(value["contract_id"], versioned=True)
        require_digest(value["contract_digest"])
        bounded_text(value["model_id"], 255, minimum=1)
        if value["model_id"] != value["model_id"].strip() or value["model_id"] == "*":
            raise AgentToolContractValidationError("model_tool_compatibility_invalid")
        if (
            value["contract_steward_plugin_id"] != "ai.branespace.core.models"
            or value["contract_id"] not in _MODEL_PACKAGES
            or value["contract_digest"] != _MODEL_PACKAGES[value["contract_id"]]
        ):
            raise AgentToolContractValidationError("model_tool_compatibility_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(MODEL_TOOL_COMPATIBILITY_FACET_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteEndpointProjection:
    """One declared endpoint value. Neither settings access nor network authority.

    Host policy and the gateway separately check DNS, approved addresses, TLS,
    and operation currentness. This value only closes the cross-plugin data shape.
    """

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=4096)
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "connection_type_id",
            "connection_type_declaration_digest",
            "endpoint_field_projection_digest",
            "transport_class",
            "authentication_class",
            "endpoint",
        }:
            raise AgentToolContractValidationError("remote_endpoint_projection_invalid")
        if (
            type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["transport_class"] != "streamable_http"
            or type(value["authentication_class"]) is not str
            or value["authentication_class"] not in {"none", "static_bearer", "oauth_bearer"}
        ):
            raise AgentToolContractValidationError("remote_endpoint_projection_invalid")
        require_identifier(value["connection_type_id"])
        require_digest(value["connection_type_declaration_digest"])
        require_digest(value["endpoint_field_projection_digest"])
        endpoint = bounded_text(value["endpoint"], 2048, minimum=1)
        try:
            parts = urlsplit(endpoint)
            valid = (
                endpoint.startswith("https://")
                and parts.scheme == "https"
                and parts.hostname
                and (not parts.path or parts.path.startswith("/"))
                and parts.username is None
                and parts.password is None
                and "?" not in endpoint
                and "#" not in endpoint
                and "\\" not in endpoint
                and all(33 <= ord(char) <= 126 for char in endpoint)
                and (parts.port is None or 1 <= parts.port <= 65535)
                and not parts.netloc.endswith(":")
            )
        except ValueError:
            valid = False
        if not valid:
            raise AgentToolContractValidationError("remote_endpoint_projection_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest("agent.tool.remote_endpoint_projection.v1", self.payload)

    @property
    def endpoint_digest(self) -> str:
        """Commit the exact destination value; this grants no network authority."""
        return tool_value_digest(
            "connection.endpoint.v1",
            {"schema_version": 1, "endpoint": self.payload["endpoint"]},
        )


REMOTE_SOURCE_FACET_ID = "agent.tool.remote_source.v1"
REMOTE_CLIENT_FACET_ID = "agent.tool.remote_client.v1"
REMOTE_PACKAGE_COORDINATES = MappingProxyType(
    {
        "catalog_contract_id": MCP_CATALOG_READ_CONTRACT_ID,
        "catalog_contract_digest": MCP_CATALOG_READ_CONTRACT_DIGEST,
        "invoke_contract_id": MCP_TOOL_INVOKE_CONTRACT_ID,
        "invoke_contract_digest": MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    }
)
_COMMON_FIELDS = frozenset(REMOTE_PACKAGE_COORDINATES) | {
    "schema_id",
    "schema_version",
    "transport_class",
}
_OAUTH_FIELDS = frozenset(
    {
        "authorization_profile_id",
        "authorization_profile_digest",
        "registration_requirement_class",
        "client_registration_declaration_id",
        "client_registration_declaration_digest",
    }
)
_SOURCE_FIELDS = (
    _COMMON_FIELDS
    | _OAUTH_FIELDS
    | {
        "source_id",
        "public_name",
        "connection_type_id",
        "connection_type_declaration_digest",
        "endpoint_setting_field",
        "authentication_class",
    }
)
_CLIENT_POLICY_FIELDS = frozenset(
    {"catalog_agent_tool_policy_digest", "invoke_agent_tool_policy_digest"}
)
_CLIENT_FIELDS = (
    _COMMON_FIELDS
    | _CLIENT_POLICY_FIELDS
    | {
        "client_id",
        "catalog_provider_id",
        "invoke_provider_id",
        "connection_type_ids",
    }
)


def _base(value, fields, schema_id):
    if (
        not isinstance(value, Mapping)
        or set(value) != fields
        or value["schema_id"] != schema_id
        or type(value["schema_version"]) is not int
        or value["schema_version"] != 1
        or value["transport_class"] != "streamable_http"
        or any(value[key] != expected for key, expected in REMOTE_PACKAGE_COORDINATES.items())
    ):
        raise AgentToolContractValidationError("remote_tool_facet_invalid")


def validate_remote_source_content(value: Any, *, custom: bool) -> Mapping[str, Any]:
    """The two accepted source origins share metadata, never provenance or authority."""
    value = bounded_json_value(value, maximum_bytes=8192)
    _base(
        value,
        _SOURCE_FIELDS - {"source_id"} if custom else _SOURCE_FIELDS,
        "agent.tool.remote_source.custom.v1" if custom else REMOTE_SOURCE_FACET_ID,
    )
    if not custom:
        require_identifier(value["source_id"])
    require_identifier(value["connection_type_id"])
    bounded_text(value["endpoint_setting_field"], 128, minimum=1)
    bounded_text(value["public_name"], 128, minimum=1)
    require_digest(value["connection_type_declaration_digest"])
    authentication = value["authentication_class"]
    if authentication not in ("none", "static_bearer", "oauth_bearer"):
        raise AgentToolContractValidationError("remote_tool_facet_invalid")
    if authentication == "oauth_bearer":
        if value["registration_requirement_class"] != (
            "local_operator" if custom else "plugin_declaration"
        ):
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        for name in _OAUTH_FIELDS - {"registration_requirement_class"}:
            if custom and name.startswith("client_registration_"):
                if value[name] is not None:
                    raise AgentToolContractValidationError("remote_tool_facet_invalid")
            else:
                (require_digest if name.endswith("digest") else require_identifier)(value[name])
    elif any(value[name] is not None for name in _OAUTH_FIELDS):
        raise AgentToolContractValidationError("remote_tool_facet_invalid")
    return value


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteSource:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "payload", validate_remote_source_content(self.payload, custom=False)
        )

    @property
    def digest(self) -> str:
        return tool_value_digest(REMOTE_SOURCE_FACET_ID, self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteClient:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=65_536)
        _base(value, _CLIENT_FIELDS, REMOTE_CLIENT_FACET_ID)
        for name in ("client_id", "catalog_provider_id", "invoke_provider_id"):
            require_identifier(value[name])
        if value["catalog_provider_id"] == value["invoke_provider_id"]:
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        for name in _CLIENT_POLICY_FIELDS:
            require_digest(value[name])
        if value["catalog_agent_tool_policy_digest"] == value["invoke_agent_tool_policy_digest"]:
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        types = value["connection_type_ids"]
        if not isinstance(types, Sequence) or isinstance(types, str) or not 1 <= len(types) <= 256:
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        for connection_type in types:
            require_identifier(connection_type)
        if tuple(sorted(set(types))) != tuple(types):
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        object.__setattr__(self, "payload", value)

    @property
    def digest(self) -> str:
        return tool_value_digest(REMOTE_CLIENT_FACET_ID, self.payload)


def validate_remote_client_declaration(value: Any) -> Mapping[str, Any]:
    value = bounded_json_value(value, maximum_bytes=65_536)
    if not isinstance(value, Mapping) or set(value) != _CLIENT_FIELDS - _CLIENT_POLICY_FIELDS:
        raise AgentToolContractValidationError("remote_client_declaration_invalid")
    # Shape validation only. Publication derives the two actual release-bound policies.
    AgentToolRemoteClient(
        dict(value)
        | {
            "catalog_agent_tool_policy_digest": "sha256:" + "0" * 64,
            "invoke_agent_tool_policy_digest": "sha256:" + "1" * 64,
        }
    )
    return value


_SOURCE_PLUGIN_FIELDS = frozenset(
    {
        "owner_plugin_id",
        "activated_manifest_digest",
        "runtime_artifact_revision",
        "source_facet_digest",
    }
)
_SOURCE_BRANE_FIELDS = frozenset(
    {
        "source_brane_id",
        "source_revision",
        "source_content_digest",
        "source_relation_digest",
    }
)
_SOURCE_BINDING_FIELDS = (
    _OAUTH_FIELDS
    | _SOURCE_PLUGIN_FIELDS
    | _SOURCE_BRANE_FIELDS
    | {
        "schema_id",
        "schema_version",
        "origin_class",
        "source_id",
        "connection_type_id",
        "connection_type_declaration_digest",
        "transport_class",
        "authentication_class",
        "endpoint_field_projection_digest",
    }
)
_CLIENT_BINDING_FIELDS = _CLIENT_FIELDS - {"connection_type_ids"} | {
    "provider_plugin_id",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "client_facet_digest",
    "connection_type_id",
}


def remote_endpoint_field_projection_digest(
    *, connection_type_id: str, connection_type_declaration_digest: str, endpoint_setting_field: str
) -> str:
    require_identifier(connection_type_id)
    require_digest(connection_type_declaration_digest)
    bounded_text(endpoint_setting_field, 128, minimum=1)
    return tool_value_digest(
        "agent.tool.remote_endpoint_field_projection.v1",
        {
            "schema_version": 1,
            "connection_type_id": connection_type_id,
            "connection_type_declaration_digest": connection_type_declaration_digest,
            "endpoint_setting_field": endpoint_setting_field,
        },
    )


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteSourceBinding:
    """Normalized provenance metadata; durable currentness is checked by the host."""

    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=8192)
        if (
            not isinstance(value, Mapping)
            or set(value) != _SOURCE_BINDING_FIELDS
            or value["schema_id"] != "agent.tool.remote_source.binding.v1"
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["origin_class"] not in ("plugin_facet", "custom_brane")
            or value["transport_class"] != "streamable_http"
            or value["authentication_class"] not in ("none", "static_bearer", "oauth_bearer")
        ):
            raise AgentToolContractValidationError("remote_source_binding_invalid")
        require_identifier(value["connection_type_id"])
        require_digest(value["connection_type_declaration_digest"])
        require_digest(value["endpoint_field_projection_digest"])
        plugin = value["origin_class"] == "plugin_facet"
        for fields, present in (
            (_SOURCE_PLUGIN_FIELDS, plugin),
            (_SOURCE_BRANE_FIELDS, not plugin),
        ):
            for name in fields:
                if (value[name] is not None) != present:
                    raise AgentToolContractValidationError("remote_source_binding_invalid")
        if plugin:
            require_identifier(value["source_id"])
            require_identifier(value["owner_plugin_id"])
            for name in _SOURCE_PLUGIN_FIELDS - {"owner_plugin_id"}:
                require_digest(value[name])
        else:
            require_correlation_id(value["source_brane_id"])
            if (
                value["source_id"] != value["source_brane_id"]
                or type(value["source_revision"]) is not int
                or not 1 <= value["source_revision"] < 2**63
            ):
                raise AgentToolContractValidationError("remote_source_binding_invalid")
            require_digest(value["source_content_digest"])
            require_digest(value["source_relation_digest"])
        if value["authentication_class"] == "oauth_bearer":
            require_identifier(value["authorization_profile_id"])
            require_digest(value["authorization_profile_digest"])
            if value["registration_requirement_class"] != (
                "plugin_declaration" if plugin else "local_operator"
            ):
                raise AgentToolContractValidationError("remote_source_binding_invalid")
            for name in (
                "client_registration_declaration_id",
                "client_registration_declaration_digest",
            ):
                if plugin:
                    (require_digest if name.endswith("digest") else require_identifier)(value[name])
                elif value[name] is not None:
                    raise AgentToolContractValidationError("remote_source_binding_invalid")
        elif any(value[name] is not None for name in _OAUTH_FIELDS):
            raise AgentToolContractValidationError("remote_source_binding_invalid")
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_plugin(
        cls,
        facet: AgentToolRemoteSource,
        *,
        owner_plugin_id: str,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
    ) -> AgentToolRemoteSourceBinding:
        if type(facet) is not AgentToolRemoteSource:
            raise AgentToolContractValidationError("remote_source_binding_invalid")
        return cls(
            {
                "schema_id": "agent.tool.remote_source.binding.v1",
                "schema_version": 1,
                "origin_class": "plugin_facet",
                **{
                    name: facet.payload[name]
                    for name in _OAUTH_FIELDS
                    | {
                        "source_id",
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "transport_class",
                        "authentication_class",
                    }
                },
                "endpoint_field_projection_digest": remote_endpoint_field_projection_digest(
                    **{
                        name: facet.payload[name]
                        for name in (
                            "connection_type_id",
                            "connection_type_declaration_digest",
                            "endpoint_setting_field",
                        )
                    }
                ),
                "owner_plugin_id": owner_plugin_id,
                "activated_manifest_digest": activated_manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
                "source_facet_digest": facet.digest,
                **dict.fromkeys(_SOURCE_BRANE_FIELDS),
            }
        )

    @property
    def digest(self) -> str:
        return tool_value_digest("agent.tool.remote_source.binding.v1", self.payload)


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteClientBinding:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=8192)
        _base(value, _CLIENT_BINDING_FIELDS, "agent.tool.remote_client.binding.v1")
        for name in ("provider_plugin_id", "connection_type_id"):
            require_identifier(value[name])
        for name in (
            "activated_manifest_digest",
            "runtime_artifact_revision",
            "client_facet_digest",
        ):
            require_digest(value[name])
        AgentToolRemoteClient(
            {
                **{
                    name: value[name]
                    for name in _CLIENT_FIELDS - {"schema_id", "connection_type_ids"}
                },
                "schema_id": REMOTE_CLIENT_FACET_ID,
                "connection_type_ids": [value["connection_type_id"]],
            }
        )
        object.__setattr__(self, "payload", value)

    @classmethod
    def from_client(
        cls,
        client: AgentToolRemoteClient,
        *,
        provider_plugin_id: str,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        connection_type_id: str,
    ) -> AgentToolRemoteClientBinding:
        if (
            type(client) is not AgentToolRemoteClient
            or connection_type_id not in client.payload["connection_type_ids"]
        ):
            raise AgentToolContractValidationError("remote_client_binding_invalid")
        return cls(
            {
                **{
                    name: value
                    for name, value in client.payload.items()
                    if name != "connection_type_ids"
                },
                "schema_id": "agent.tool.remote_client.binding.v1",
                "connection_type_id": connection_type_id,
                "provider_plugin_id": provider_plugin_id,
                "activated_manifest_digest": activated_manifest_digest,
                "runtime_artifact_revision": runtime_artifact_revision,
                "client_facet_digest": client.digest,
            }
        )

    @property
    def digest(self) -> str:
        return tool_value_digest("agent.tool.remote_client.binding.v1", self.payload)
