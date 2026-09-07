"""Inert contribution evidence for exact typed tools and tool-aware models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from branespace.kernel.domain.agent_tools.json_values import (
    bounded_json_value,
    bounded_text,
    tool_value_digest,
)
from branespace.kernel.domain.agent_tools.policy import POLICY_CHOICES, AgentToolContractPolicy
from branespace.kernel.domain.agent_tools.primitives import (
    AgentToolContractValidationError,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.agent_tools.projections import (
    AgentToolRequestProjection,
    AgentToolResponseProjection,
)
from branespace.kernel.domain.agent_tools.remote_catalog import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
    MCP_CATALOG_READ_CONTRACT_ID,
)
from branespace.kernel.domain.agent_tools.remote_invocation import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    MCP_TOOL_INVOKE_CONTRACT_ID,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractDeclarationValidationError,
)
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_ID,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_ID,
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
}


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

    @classmethod
    def from_declaration(
        cls, value: Mapping[str, Any], *, steward_plugin_id: str
    ) -> AgentToolContractFamily:
        value = bounded_json_value(value, maximum_bytes=196_608, maximum_depth=40)
        if not isinstance(value, Mapping) or set(value) != {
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
        return cls(request, response, policy)

    def __post_init__(self) -> None:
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
                and parts.path.startswith("/")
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


@dataclass(frozen=True, slots=True, repr=False)
class AgentToolRemoteSource:
    payload: Mapping[str, Any]

    def __post_init__(self) -> None:
        value = bounded_json_value(self.payload, maximum_bytes=8192)
        _base(value, _SOURCE_FIELDS, REMOTE_SOURCE_FACET_ID)
        for name in ("source_id", "connection_type_id"):
            require_identifier(value[name])
        bounded_text(value["endpoint_setting_field"], 128, minimum=1)
        bounded_text(value["public_name"], 128, minimum=1)
        require_digest(value["connection_type_declaration_digest"])
        authentication = value["authentication_class"]
        if authentication not in {"none", "static_bearer", "oauth_bearer"}:
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        if authentication == "oauth_bearer":
            if value["registration_requirement_class"] != "plugin_declaration":
                raise AgentToolContractValidationError("remote_tool_facet_invalid")
            for name in _OAUTH_FIELDS - {"registration_requirement_class"}:
                if name.endswith("digest"):
                    require_digest(value[name])
                else:
                    require_identifier(value[name])
        elif any(value[name] is not None for name in _OAUTH_FIELDS):
            raise AgentToolContractValidationError("remote_tool_facet_invalid")
        object.__setattr__(self, "payload", value)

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
