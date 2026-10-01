"""Typed, non-authorizing runtime metadata for closed agent tool providers."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_DATA_EGRESS_CLASSES,
    MODEL_INFER_PROVIDER_CLASSES,
)
from branespace.kernel.domain.tools.agent.declarations.facets import (
    AgentToolContractFamily,
    AgentToolProjection,
    AgentToolRemoteClient,
    AgentToolRemoteSource,
    ModelToolContractCompatibility,
    validate_agent_tool_projection_declaration,
    validate_remote_client_declaration,
)
from branespace.kernel.domain.tools.agent.declarations.policy import (
    RISK_ORDER,
    AgentToolProviderPolicy,
    combine_agent_tool_policy,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_digest,
)
from branespace.kernel.domain.tools.capabilities.image_generation_authority_v2 import (
    ImageGenerationAuthorityScope,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.web_search_authority import WebSearchAuthorityScope
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    CapabilityRegistrationError,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)

from ..loading.dtos import (
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    require_non_empty,
)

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
    catalog_provider_id: str | None = None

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
        if self.catalog_provider_id is not None:
            object.__setattr__(
                self,
                "catalog_provider_id",
                require_non_empty("catalog_provider_id", self.catalog_provider_id),
            )

    def resolve(self, query: Any, context: Any) -> Any:
        return self.resolver(query, context)


@dataclass(frozen=True, slots=True)
class AgentToolProviderOption:
    model_id: str
    availability: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_id", require_non_empty("model_id", self.model_id))
        if self.availability not in {"available", "unavailable", "unverified"}:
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
    version: int = 1,
) -> Mapping[str, Any]:
    if requested_model_id is not None:
        requested_model_id = require_non_empty("requested_model_id", requested_model_id)
    if (
        type(max_options) is not int
        or not 1 <= max_options <= AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS
    ):
        raise ValueError("agent tool provider option limit is invalid.")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("agent tool provider option version is invalid.")
    return {
        "schema_id": f"agent.tool.provider_options.query.v{version}",
        "schema_version": version,
        "requested_model_id": requested_model_id,
        "max_options": max_options,
    }


def validate_agent_tool_provider_options(
    payload: Any,
    *,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    version: int = 1,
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
        type(version) is not int
        or version not in (1, 2)
        or value["schema_id"] != f"agent.tool.provider_options.v{version}"
        or type(value["schema_version"]) is not int
        or value["schema_version"] != version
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
        if version == 1 and option.availability == "unverified":
            raise ValueError("unverified options require version 2.")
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


@dataclass(frozen=True)
class AgentToolRuntimeRegistration:
    """Finite staging only. Publication independently validates every contribution."""

    plugin_id: str
    _function_tool_contracts: list[AgentToolContractFamily] = field(
        default_factory=list, init=False, repr=False
    )
    _function_tool_projections: list[Mapping[str, Any]] = field(
        default_factory=list, init=False, repr=False
    )
    _function_tool_policies: list[Mapping[str, Any]] = field(
        default_factory=list, init=False, repr=False
    )
    _model_tool_compatibilities: list[ModelToolContractCompatibility] = field(
        default_factory=list, init=False, repr=False
    )
    _remote_tool_sources: list[AgentToolRemoteSource] = field(
        default_factory=list, init=False, repr=False
    )
    _remote_tool_clients: list[Mapping[str, Any]] = field(
        default_factory=list, init=False, repr=False
    )

    def declare_agent_tool_remote_source(self, *, facet: AgentToolRemoteSource) -> None:
        if type(facet) is not AgentToolRemoteSource:
            raise CapabilityRegistrationError("remote source declaration is invalid.")
        self._stage_tool_value(self._remote_tool_sources, facet)

    def declare_agent_tool_remote_client(self, *, declaration: Mapping[str, Any]) -> None:
        try:
            declaration = validate_remote_client_declaration(declaration)
        except AgentToolContractValidationError:
            raise CapabilityRegistrationError("remote client declaration is invalid.") from None
        self._stage_tool_value(self._remote_tool_clients, declaration)

    def declare_agent_tool_contract(self, *, family: AgentToolContractFamily) -> None:
        if (
            type(family) is not AgentToolContractFamily
            or family.policy.payload["contract_steward_plugin_id"] != self.plugin_id
        ):
            raise CapabilityRegistrationError("agent tool contract must belong to its steward.")
        self._stage_tool_value(self._function_tool_contracts, family)

    def declare_agent_tool_projection(self, *, declaration: Mapping[str, Any]) -> None:
        try:
            declaration = validate_agent_tool_projection_declaration(declaration)
        except AgentToolContractValidationError:
            raise CapabilityRegistrationError(
                "agent tool projection declaration is invalid."
            ) from None
        self._stage_tool_value(self._function_tool_projections, declaration)

    def declare_agent_tool_policy(self, *, declaration: Mapping[str, Any]) -> None:
        try:
            parsed = AgentToolProviderPolicy.from_registration(
                declaration,
                activated_manifest_digest="sha256:" + "0" * 64,
                runtime_artifact_revision="sha256:" + "0" * 64,
            )
            if parsed.payload["provider_plugin_id"] != self.plugin_id:
                raise AgentToolContractValidationError("tool_policy_invalid")
            declaration = bounded_json_value(declaration, maximum_bytes=16_384)
        except AgentToolContractValidationError:
            raise CapabilityRegistrationError("agent tool policy declaration is invalid.") from None
        self._stage_tool_value(self._function_tool_policies, declaration)

    def declare_model_tool_contract_compatibility(
        self, *, facet: ModelToolContractCompatibility
    ) -> None:
        if type(facet) is not ModelToolContractCompatibility:
            raise CapabilityRegistrationError("model tool compatibility declaration is invalid.")
        self._stage_tool_value(self._model_tool_compatibilities, facet)

    @staticmethod
    def _stage_tool_value(collection: list, value: object) -> None:
        if len(collection) >= 256:
            raise CapabilityRegistrationError("agent tool contribution limit exceeded.")
        collection.append(value)

    def declare_agent_tool_authority(
        self,
        *,
        provider_id: str,
        capability_name: str,
        provider_class: str,
        data_egress_class: str,
        connection_type_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        normalized_capability = require_non_empty("capability_name", capability_name)
        if normalized_capability not in AGENT_TOOL_CAPABILITIES:
            raise CapabilityRegistrationError("agent tool capability is unsupported.")
        matching = tuple(
            provider
            for provider in self._provider_descriptors
            if provider.provider_id == normalized_provider_id
            and provider.provider_plugin_id == self.plugin_id
        )
        if (
            len(matching) != 1
            or matching[0].capability_name != normalized_capability
            or matching[0].risk_class is not AGENT_TOOL_REQUIRED_RISK_CLASS
        ):
            raise CapabilityRegistrationError(
                "agent tool authority must match one exact high-risk provider."
            )
        if any(
            item.provider_id == normalized_provider_id
            and item.capability_name == normalized_capability
            for item in self._agent_tool_authorities
        ):
            raise CapabilityRegistrationError("agent tool authority is already declared.")
        try:
            authority_type = (
                ImageGenerationAuthorityScope
                if normalized_capability == "image.generate"
                else WebSearchAuthorityScope
            )
            authority_type.from_parts(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                provider_class=provider_class,
                model_id="runtime-authority-validation",
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
            descriptor = AgentToolProviderAuthorityDescriptor(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=normalized_capability,
                provider_class=provider_class,
                data_egress_class=data_egress_class,
                connection_type_id=connection_type_id,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_tool_authorities.append(descriptor)

    def declare_agent_tool_provider_options(
        self,
        *,
        provider_id: str,
        capability_name: str,
        resolver: Callable[[Any, Any], Any],
        catalog_provider_id: str | None = None,
    ) -> None:
        normalized_provider_id = require_non_empty("provider_id", provider_id)
        normalized_capability = require_non_empty("capability_name", capability_name)
        matching = tuple(
            provider
            for provider in self._provider_descriptors
            if provider.provider_id == normalized_provider_id
            and provider.provider_plugin_id == self.plugin_id
        )
        if (
            len(matching) != 1
            or matching[0].capability_name != normalized_capability
            or normalized_capability not in AGENT_TOOL_CAPABILITIES
        ):
            raise CapabilityRegistrationError(
                "agent tool provider options must match one exact provider."
            )
        if any(
            item.provider_id == normalized_provider_id
            and item.capability_name == normalized_capability
            for item in self._agent_tool_provider_option_resolvers
        ):
            raise CapabilityRegistrationError("agent tool provider options are already declared.")
        try:
            reference = AgentToolProviderOptionsResolverReference(
                provider_id=normalized_provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=normalized_capability,
                resolver=resolver,
                catalog_provider_id=catalog_provider_id,
            )
        except (TypeError, ValueError) as exc:
            raise CapabilityRegistrationError(str(exc)) from exc
        self._agent_tool_provider_option_resolvers.append(reference)


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolRuntimeContribution:
    plugin_id: str
    activated_manifest_digest: str
    runtime_artifact_revision: str
    contract_families: tuple[AgentToolContractFamily, ...]
    projections: tuple[AgentToolProjection, ...]
    policies: tuple[AgentToolProviderPolicy, ...]
    model_compatibilities: tuple[ModelToolContractCompatibility, ...]
    remote_sources: tuple[AgentToolRemoteSource, ...] = ()
    remote_clients: tuple[AgentToolRemoteClient, ...] = ()


def materialize_function_tool_contributions(
    activated: ActivatedPluginManifest,
    *,
    context: object,
    providers: Iterable[ActiveCapabilityProviderDescriptor],
    handlers: Iterable[ProviderHandlerReference],
    sidecars: Iterable[ProviderContractSidecarResult],
) -> tuple[FunctionToolRuntimeContribution, ...]:
    """Atomic release-local checks. Cross-steward eligibility is a later exact join."""

    def invalid():
        raise AgentToolContractValidationError("agent_tool_runtime_contribution_invalid")

    def staged(name):
        value = getattr(context, name, ())
        if not isinstance(value, list | tuple) or len(value) > 256:
            invalid()
        return tuple(value)

    families = staged("_function_tool_contracts")
    declarations = staged("_function_tool_projections")
    policy_declarations = staged("_function_tool_policies")
    compatibilities = staged("_model_tool_compatibilities")
    source_facets = staged("_remote_tool_sources")
    client_declarations = staged("_remote_tool_clients")
    if not any(
        (
            families,
            declarations,
            policy_declarations,
            compatibilities,
            source_facets,
            client_declarations,
        )
    ):
        return ()
    require_digest(activated.manifest_digest)
    require_digest(activated.runtime_artifact_revision)
    providers, handlers, sidecars = tuple(providers), tuple(handlers), tuple(sidecars)

    def exact_provider(provider_id, capability):
        matches = [
            item
            for item in providers
            if (item.provider_id, item.provider_plugin_id, item.capability_name)
            == (provider_id, activated.plugin_id, capability)
        ]
        matching_handlers = [
            item
            for item in handlers
            if (item.provider_id, item.provider_plugin_id, item.capability_name)
            == (provider_id, activated.plugin_id, capability)
        ]
        if len(matches) != 1 or len(matching_handlers) != 1:
            invalid()
        return matches[0]

    def exact_sidecar(provider_id, capability, steward, contract_id, digest):
        matches = [
            item
            for item in sidecars
            if (
                item.provider_id,
                item.provider_plugin_id,
                item.capability_name,
                item.steward_plugin_id,
                item.contract_id,
                item.contract_digest,
                item.activated_manifest_digest,
                item.runtime_artifact_revision,
            )
            == (
                provider_id,
                activated.plugin_id,
                capability,
                steward,
                contract_id,
                digest,
                activated.manifest_digest,
                activated.runtime_artifact_revision,
            )
        ]
        if len(matches) != 1:
            invalid()

    seen = set()
    for family in families:
        if type(family) is not AgentToolContractFamily:
            invalid()
        identity = family.policy.payload
        if (
            identity["contract_steward_plugin_id"] != activated.plugin_id
            or family.request_projection.package not in activated.manifest.capabilities.contracts
        ):
            invalid()
        key = identity["contract_id"]
        if key in seen:
            invalid()
        seen.add(key)
    policies = []
    policy_by_key = {}
    for declaration in policy_declarations:
        policy = AgentToolProviderPolicy.from_registration(
            declaration,
            activated_manifest_digest=activated.manifest_digest,
            runtime_artifact_revision=activated.runtime_artifact_revision,
        )
        value = policy.payload
        if value["provider_plugin_id"] != activated.plugin_id:
            invalid()
        provider = exact_provider(value["provider_id"], value["capability_name"])
        exact_sidecar(
            value["provider_id"],
            value["capability_name"],
            value["contract_steward_plugin_id"],
            value["contract_id"],
            value["contract_digest"],
        )
        if provider.risk_class not in RISK_ORDER or RISK_ORDER.index(
            value["risk_floor"]
        ) < RISK_ORDER.index(provider.risk_class):
            invalid()
        if value["source_class"] == "remote_mcp":
            combine_agent_tool_policy(
                policy, active_provider_risk=provider.risk_class, contract=None
            )
        key = (
            value["provider_id"],
            value["contract_steward_plugin_id"],
            value["contract_id"],
            value["contract_digest"],
        )
        if key in policy_by_key:
            invalid()
        policy_by_key[key] = policy
        policies.append(policy)
    projections = []
    seen.clear()
    for declaration in declarations:
        declaration = validate_agent_tool_projection_declaration(declaration)
        key = tuple(
            declaration[name]
            for name in (
                "provider_id",
                "contract_steward_plugin_id",
                "contract_id",
                "contract_digest",
            )
        )
        policy = policy_by_key.get(key)
        if (
            policy is None
            or policy.payload["source_class"] != "typed_capability"
            or policy.payload["contract_policy_digest"]
            != declaration["agent_tool_contract_policy_digest"]
            or policy.payload["capability_name"] != declaration["capability_name"]
        ):
            invalid()
        projection = AgentToolProjection(
            dict(declaration) | {"agent_tool_policy_digest": policy.digest}
        )
        if declaration["projection_id"] in seen:
            invalid()
        seen.add(declaration["projection_id"])
        projections.append(projection)
    # A typed policy cannot publish without its matching projection.
    projection_keys = {
        (
            p.payload["provider_id"],
            p.payload["contract_steward_plugin_id"],
            p.payload["contract_id"],
            p.payload["contract_digest"],
        )
        for p in projections
    }
    if any(
        key not in projection_keys
        for key, policy in policy_by_key.items()
        if policy.payload["source_class"] == "typed_capability"
    ):
        invalid()
    seen.clear()
    for compatibility in compatibilities:
        if type(compatibility) is not ModelToolContractCompatibility:
            invalid()
        value = compatibility.payload
        exact_provider(value["provider_id"], "model.infer")
        exact_sidecar(
            value["provider_id"],
            "model.infer",
            value["contract_steward_plugin_id"],
            value["contract_id"],
            value["contract_digest"],
        )
        key = (value["provider_id"], value["model_id"], value["contract_id"])
        if key in seen:
            invalid()
        seen.add(key)
    return (
        FunctionToolRuntimeContribution(
            plugin_id=activated.plugin_id,
            activated_manifest_digest=activated.manifest_digest,
            runtime_artifact_revision=activated.runtime_artifact_revision,
            contract_families=families,
            projections=tuple(projections),
            policies=tuple(policies),
            model_compatibilities=compatibilities,
            remote_sources=materialize_remote_sources(activated, source_facets),
            remote_clients=materialize_remote_clients(client_declarations, policies=policies),
        ),
    )


def materialize_remote_clients(
    declarations: Sequence[Mapping], *, policies: Sequence[AgentToolProviderPolicy]
) -> tuple[AgentToolRemoteClient, ...]:
    """Policies must already have passed exact provider, handler and sidecar joins."""
    clients, seen = [], set()
    for declaration in declarations:
        declaration = validate_remote_client_declaration(declaration)
        policy_digests = {}
        for role, capability in (("catalog", "mcp.catalog.read"), ("invoke", "mcp.tool.invoke")):
            matches = [
                policy
                for policy in policies
                if (
                    policy.payload["provider_id"] == declaration[f"{role}_provider_id"]
                    and policy.payload["capability_name"] == capability
                    and policy.payload["contract_steward_plugin_id"] == "ai.branespace.core.tools"
                    and policy.payload["contract_id"] == declaration[f"{role}_contract_id"]
                    and policy.payload["contract_digest"] == declaration[f"{role}_contract_digest"]
                    and policy.payload["source_class"] == "remote_mcp"
                )
            ]
            if len(matches) != 1:
                raise AgentToolContractValidationError("remote_client_provider_join_invalid")
            policy_digests[f"{role}_agent_tool_policy_digest"] = matches[0].digest
        client = AgentToolRemoteClient(dict(declaration) | policy_digests)
        if client.payload["client_id"] in seen:
            raise AgentToolContractValidationError("remote_client_duplicate")
        seen.add(client.payload["client_id"])
        clients.append(client)
    return tuple(clients)


def materialize_remote_sources(
    activated: ActivatedPluginManifest, facets: Sequence[AgentToolRemoteSource]
) -> tuple[AgentToolRemoteSource, ...]:
    if activated.manifest.id != activated.plugin_id:
        raise AgentToolContractValidationError("remote_source_owner_invalid")
    seen = set()
    for facet in facets:
        if type(facet) is not AgentToolRemoteSource:
            raise AgentToolContractValidationError("remote_source_invalid")
        value = facet.payload
        matches = [
            item
            for item in activated.manifest.connection_types
            if item.id == value["connection_type_id"]
        ]
        if (
            len(matches) != 1
            or connection_type_digest(matches[0]) != value["connection_type_declaration_digest"]
        ):
            raise AgentToolContractValidationError("remote_source_connection_join_invalid")
        connection_type = matches[0]
        schema = connection_type.settings_schema
        endpoint_field = value["endpoint_setting_field"]
        properties = schema.get("properties", {})
        required = schema.get("required", ())
        if (
            not isinstance(properties, Mapping)
            or not isinstance(required, Sequence)
            or isinstance(required, str | bytes)
        ):
            raise AgentToolContractValidationError("remote_source_endpoint_field_invalid")
        endpoint_schema = properties.get(endpoint_field, {})
        if (
            schema.get("type") != "object"
            or schema.get("additionalProperties") is not False
            or endpoint_field not in required
            or endpoint_field in connection_type.secret_requirements
            or not isinstance(endpoint_schema, Mapping)
            or endpoint_schema.get("type") != "string"
            or type(endpoint_schema.get("maxLength")) is not int
            or not 1 <= endpoint_schema["maxLength"] <= 2048
            or type(endpoint_schema.get("minLength", 0)) is not int
            or not 0 <= endpoint_schema.get("minLength", 0) <= endpoint_schema["maxLength"]
        ):
            raise AgentToolContractValidationError("remote_source_endpoint_field_invalid")
        authentication = value["authentication_class"]
        requirements = connection_type.secret_requirements
        if authentication == "none" and requirements:
            raise AgentToolContractValidationError("remote_source_secret_shape_invalid")
        if authentication == "static_bearer" and (
            set(requirements) != {"bearer_token"} or not requirements["bearer_token"].required
        ):
            raise AgentToolContractValidationError("remote_source_secret_shape_invalid")
        if authentication == "oauth_bearer":
            from branespace.app.services.governance.authorizations.registration.plugins import (
                validate_plugin_registration_declarations,
            )

            declarations = tuple(
                item
                for item in validate_plugin_registration_declarations(activated.manifest)
                if item.payload["declaration_id"] == value["client_registration_declaration_id"]
                and item.digest == value["client_registration_declaration_digest"]
            )
            if len(declarations) != 1 or any(
                declarations[0].payload[name] != value[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                    "endpoint_setting_field",
                )
            ):
                raise AgentToolContractValidationError("remote_source_oauth_evidence_unavailable")
        if value["source_id"] in seen:
            raise AgentToolContractValidationError("remote_source_duplicate")
        seen.add(value["source_id"])
    return tuple(facets)
