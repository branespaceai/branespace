"""Typed, non-authorizing runtime metadata for closed agent tool providers."""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
)
from branespace.kernel.domain.tools.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

from .dtos import ProviderContractSidecarResult, ProviderHandlerReference, require_non_empty

AGENT_TOOL_CAPABILITIES = frozenset({"image.generate", "web.search"})
AGENT_TOOL_REQUIRED_RISK_CLASS = RiskClass.HIGH
AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID = "agent.tool.provider_options.query.v1"
AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID = "agent.tool.provider_options.v1"
AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS = 256

_CONTRACT_IDS = {
    "image.generate": IMAGE_GENERATE_CONTRACT_ID,
    "web.search": WEB_SEARCH_CONTRACT_ID,
}
_CONTRACT_DIGESTS = {
    "image.generate": IMAGE_GENERATE_CONTRACT_DIGEST,
    "web.search": WEB_SEARCH_CONTRACT_DIGEST,
}


@dataclass(frozen=True, slots=True)
class AgentToolProviderAuthorityDescriptor:
    """Trusted provider-owned facts used to derive one exact tool authority scope."""

    provider_id: str
    provider_plugin_id: str
    capability_name: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None = None

    def __post_init__(self) -> None:
        for field_name in ("provider_id", "provider_plugin_id"):
            object.__setattr__(
                self,
                field_name,
                require_non_empty(field_name, getattr(self, field_name)),
            )
        capability_name = require_non_empty("capability_name", self.capability_name)
        if capability_name not in AGENT_TOOL_CAPABILITIES:
            raise ValueError("agent tool authority capability is unsupported.")
        object.__setattr__(self, "capability_name", capability_name)
        provider_class = require_non_empty("provider_class", self.provider_class)
        if provider_class not in MODEL_INFER_PROVIDER_CLASSES:
            raise ValueError("agent tool authority provider class is unsupported.")
        object.__setattr__(self, "provider_class", provider_class)
        data_egress_class = require_non_empty("data_egress_class", self.data_egress_class)
        if data_egress_class not in MODEL_INFER_DATA_EGRESS_CLASSES:
            raise ValueError("agent tool authority data egress class is unsupported.")
        object.__setattr__(self, "data_egress_class", data_egress_class)
        if self.connection_type_id is not None:
            object.__setattr__(
                self,
                "connection_type_id",
                require_non_empty("connection_type_id", self.connection_type_id),
            )


AgentToolProviderOptionsResolver = Any


@dataclass(frozen=True, slots=True)
class AgentToolProviderOptionsResolverReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    resolver: AgentToolProviderOptionsResolver = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        for field_name in ("provider_id", "provider_plugin_id"):
            object.__setattr__(
                self,
                field_name,
                require_non_empty(field_name, getattr(self, field_name)),
            )
        capability_name = require_non_empty("capability_name", self.capability_name)
        if capability_name not in AGENT_TOOL_CAPABILITIES:
            raise ValueError("agent tool options capability is unsupported.")
        object.__setattr__(self, "capability_name", capability_name)
        _validate_resolver(self.resolver)

    def resolve(self, query: Any, context: Any) -> Any:
        return self.resolver(query, context)


@dataclass(frozen=True, slots=True)
class AgentToolProviderOption:
    model_id: str
    availability: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_id", require_non_empty("model_id", self.model_id))
        if self.availability not in {"available", "unavailable"}:
            raise ValueError("agent tool provider option availability is invalid.")


@dataclass(frozen=True, slots=True)
class AgentToolProviderOptions:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    options: tuple[AgentToolProviderOption, ...]


def agent_tool_provider_options_query(
    *,
    requested_model_id: str | None,
    max_options: int = AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS,
) -> Mapping[str, Any]:
    if requested_model_id is not None:
        requested_model_id = require_non_empty("requested_model_id", requested_model_id)
    if (
        type(max_options) is not int
        or not 1 <= max_options <= AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise ValueError("agent tool provider option limit is invalid.")
    return {
        "schema_id": AGENT_TOOL_PROVIDER_OPTIONS_QUERY_SCHEMA_ID,
        "schema_version": 1,
        "requested_model_id": requested_model_id,
        "max_options": max_options,
    }


def validate_agent_tool_provider_options(
    payload: Any,
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
) -> AgentToolProviderOptions:
    if not isinstance(payload, Mapping):
        raise ValueError("agent tool provider options must be an object.")
    value = dict(payload)
    if set(value) != {
        "schema_id",
        "schema_version",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "options",
    }:
        raise ValueError("agent tool provider options fields are invalid.")
    if (
        value["schema_id"] != AGENT_TOOL_PROVIDER_OPTIONS_SCHEMA_ID
        or value["schema_version"] != 1
        or value["provider_id"] != provider_id
        or value["provider_plugin_id"] != provider_plugin_id
        or value["capability_name"] != capability_name
        or not isinstance(value["options"], Sequence)
        or isinstance(value["options"], (str, bytes, bytearray))
        or len(value["options"]) > AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise ValueError("agent tool provider options identity is invalid.")
    options: list[AgentToolProviderOption] = []
    seen: set[str] = set()
    for item in value["options"]:
        if type(item) is not dict or set(item) != {"model_id", "availability"}:
            raise ValueError("agent tool provider option is invalid.")
        option = AgentToolProviderOption(**item)
        if option.model_id in seen:
            raise ValueError("agent tool provider options repeat a model.")
        seen.add(option.model_id)
        options.append(option)
    return AgentToolProviderOptions(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        options=tuple(options),
    )


def validate_agent_tool_runtime_facets(
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    sidecars: Iterable[ProviderContractSidecarResult],
    authorities: Iterable[AgentToolProviderAuthorityDescriptor],
    option_resolvers: Iterable[AgentToolProviderOptionsResolverReference],
) -> str | None:
    providers_by_identity = {
        (provider.provider_id, provider.provider_plugin_id, provider.capability_name): provider
        for provider in providers
    }
    handlers_by_identity: dict[tuple[str, str, str], list[ProviderHandlerReference]] = {}
    for handler in handlers:
        handlers_by_identity.setdefault(
            (handler.provider_id, handler.provider_plugin_id, handler.capability_name), []
        ).append(handler)
    sidecars_by_identity = {
        (sidecar.provider_id, sidecar.provider_plugin_id, sidecar.capability_name): sidecar
        for sidecar in sidecars
    }
    authorities = tuple(authorities)
    option_resolvers = tuple(option_resolvers)
    if len({(item.provider_id, item.capability_name) for item in authorities}) != len(authorities):
        return "agent tool authority is declared more than once."
    if len({(item.provider_id, item.capability_name) for item in option_resolvers}) != len(
        option_resolvers
    ):
        return "agent tool provider options are declared more than once."
    authority_keys = {
        (item.provider_id, item.provider_plugin_id, item.capability_name) for item in authorities
    }
    resolver_keys = {
        (item.provider_id, item.provider_plugin_id, item.capability_name)
        for item in option_resolvers
    }
    if authority_keys != resolver_keys:
        return "agent tool authorities and provider options must be exact pairs."
    for identity in authority_keys:
        provider = providers_by_identity.get(identity)
        matching_handlers = handlers_by_identity.get(identity, [])
        sidecar = sidecars_by_identity.get(identity)
        if (
            provider is None
            or provider.risk_class is not AGENT_TOOL_REQUIRED_RISK_CLASS
            or len(matching_handlers) != 1
            or not matching_handlers[0].accepts_context
            or sidecar is None
            or sidecar.steward_plugin_id != "ai.branespace.core.tools"
            or sidecar.contract_id != _CONTRACT_IDS[identity[2]]
            or sidecar.contract_digest != _CONTRACT_DIGESTS[identity[2]]
        ):
            return "agent tool runtime facet does not match its exact provider contract."
    return None


def typed_agent_tool_contributions_from_context(
    context: object,
    *,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
) -> tuple[
    tuple[AgentToolProviderAuthorityDescriptor, ...],
    tuple[AgentToolProviderOptionsResolverReference, ...],
    str | None,
]:
    try:
        authorities = tuple(context.agent_tool_authorities)  # type: ignore[attr-defined]
        resolvers = tuple(context.agent_tool_provider_option_resolvers)  # type: ignore[attr-defined]
    except Exception:
        return (), (), "agent tool runtime facets are malformed."
    if any(type(item) is not AgentToolProviderAuthorityDescriptor for item in authorities) or any(
        type(item) is not AgentToolProviderOptionsResolverReference for item in resolvers
    ):
        return (), (), "agent tool runtime facets are malformed."
    provider_identities = {
        (provider.provider_id, provider.provider_plugin_id, provider.capability_name)
        for provider in providers
    }
    handler_identities = {
        (handler.provider_id, handler.provider_plugin_id, handler.capability_name)
        for handler in handlers
    }
    identities = {
        (item.provider_id, item.provider_plugin_id, item.capability_name)
        for item in (*authorities, *resolvers)
    }
    if not identities <= provider_identities or not identities <= handler_identities:
        return (), (), "agent tool runtime facet provider route is unavailable."
    return authorities, resolvers, None


def _validate_resolver(resolver: object) -> None:
    if not callable(resolver) or inspect.iscoroutinefunction(resolver):
        raise TypeError("agent tool provider options resolver must be synchronous.")
    try:
        parameters = tuple(inspect.signature(resolver).parameters.values())
    except (TypeError, ValueError) as exc:
        raise TypeError("agent tool provider options resolver is not inspectable.") from exc
    if len(parameters) != 2 or any(
        parameter.kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters
    ):
        raise TypeError("agent tool provider options resolver must accept query and context.")
