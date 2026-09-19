"""Non-authorizing exact compatibility projection for closed agent tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.extensions.runtime.facets.agent_tool_facets import (
    AGENT_TOOL_CAPABILITIES,
    AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS,
    AgentToolProviderAuthorityDescriptor,
    AgentToolProviderOption,
    AgentToolProviderOptionsResolverReference,
    agent_tool_provider_options_query,
    validate_agent_tool_provider_options,
)
from branespace.app.services.extensions.runtime.loading.dtos import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.governance.connection_context import ModelProviderOptionsContext
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.secrets import SecretRef
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    ActivationManifestCandidate,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedAgentToolProviderOption:
    provider: ActiveCapabilityProviderDescriptor
    authority: AgentToolProviderAuthorityDescriptor
    activation: ActivatedPluginManifestDigest
    contract: ProviderContractSidecarResult
    option: AgentToolProviderOption
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    resolver: AgentToolProviderOptionsResolverReference = field(repr=False, compare=False)


def resolve_agent_tool_provider_option(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    capability_name: str,
    provider_id: str,
    provider_plugin_id: str,
    model_id: str,
    vault: SecretVault | None = None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> ResolvedAgentToolProviderOption | None:
    """Resolve one exact currently available model/tool pair without granting it."""

    resolved = _resolve_agent_tool_provider_options(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        capability_name=capability_name,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        requested_model_id=model_id,
        max_options=1,
        vault=vault,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    if len(resolved) != 1 or resolved[0].option.model_id != model_id:
        return None
    return resolved[0]


def list_available_agent_tool_provider_options(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    capability_name: str,
    provider_id: str,
    provider_plugin_id: str,
    max_options: int = AGENT_TOOL_PROVIDER_OPTIONS_MAX_OPTIONS,
    vault: SecretVault | None = None,
) -> tuple[ResolvedAgentToolProviderOption, ...]:
    """List one provider's explicitly available tool targets without granting them."""

    return _resolve_agent_tool_provider_options(
        home=home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        capability_name=capability_name,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        requested_model_id=None,
        max_options=max_options,
        vault=vault,
    )


def _resolve_agent_tool_provider_options(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    capability_name: str,
    provider_id: str,
    provider_plugin_id: str,
    requested_model_id: str | None,
    max_options: int,
    vault: SecretVault | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> tuple[ResolvedAgentToolProviderOption, ...]:
    if capability_name not in AGENT_TOOL_CAPABILITIES:
        return ()
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).resolve(strict=False) for root in plugin_source_roots)
        runtime = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if runtime is None:
            return ()
        provider = _exact_one(
            item
            for item in runtime.active_capabilities.descriptors_for(capability_name)
            if item.provider_id == provider_id and item.provider_plugin_id == provider_plugin_id
        )
        authority = _exact_one(
            item
            for item in runtime.agent_tool_authorities
            if item.provider_id == provider_id
            and item.provider_plugin_id == provider_plugin_id
            and item.capability_name == capability_name
        )
        handler = _exact_one(
            item
            for item in runtime.provider_handlers
            if item.provider_id == provider_id
            and item.provider_plugin_id == provider_plugin_id
            and item.capability_name == capability_name
        )
        resolver = _exact_one(
            item
            for item in runtime.agent_tool_provider_option_resolvers
            if item.provider_id == provider_id
            and item.provider_plugin_id == provider_plugin_id
            and item.capability_name == capability_name
        )
        activation = _exact_one(
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == provider_plugin_id
        )
        contract = _exact_one(
            item
            for item in runtime.provider_contract_sidecars
            if item.provider_id == provider_id
            and item.provider_plugin_id == provider_plugin_id
            and item.capability_name == capability_name
        )
        if (
            type(provider) is not ActiveCapabilityProviderDescriptor
            or type(authority) is not AgentToolProviderAuthorityDescriptor
            or type(handler) is not ProviderHandlerReference
            or handler.accepts_context is not True
            or type(resolver) is not AgentToolProviderOptionsResolverReference
            or type(activation) is not ActivatedPluginManifestDigest
            or type(contract) is not ProviderContractSidecarResult
            or activation.runtime_artifact_revision is None
            or contract.activated_manifest_digest != activation.manifest_digest
            or contract.runtime_artifact_revision != activation.runtime_artifact_revision
        ):
            return ()
        if not _connection_is_ready(
            app_home=app_home,
            plugin_source_roots=source_roots,
            authority=authority,
            vault=vault,
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        ):
            return ()
        context = ModelProviderOptionsContext(
            app_home=app_home,
            plugin_source_roots=source_roots,
            selected_provider_plugin_id=provider_plugin_id,
            bound_connection_type_id=authority.connection_type_id,
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        )
        try:
            raw = resolver.resolve(
                agent_tool_provider_options_query(
                    requested_model_id=requested_model_id,
                    max_options=max_options,
                ),
                context,
            )
            settings_requested, settings_available = context._connection_settings_outcome()
            if settings_requested and not settings_available:
                return ()
            options = validate_agent_tool_provider_options(
                raw,
                provider_id=provider_id,
                provider_plugin_id=provider_plugin_id,
                capability_name=capability_name,
            )
        finally:
            context._invalidate_operation_scope()
        return tuple(
            ResolvedAgentToolProviderOption(
                provider=provider,
                authority=authority,
                activation=activation,
                contract=contract,
                option=option,
                handler=handler,
                resolver=resolver,
            )
            for option in options.options
            if option.availability == "available"
        )
    except Exception:
        return ()


def _connection_is_ready(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    authority: AgentToolProviderAuthorityDescriptor,
    vault: SecretVault | None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> bool:
    connection_type_id = authority.connection_type_id
    if connection_type_id is None:
        return True
    connection_type = resolve_activated_connection_type(
        app_home,
        plugin_source_roots,
        connection_type_id,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    if connection_type.plugin_id != authority.provider_plugin_id:
        return False
    default = resolve_global_default_connection(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
        connection_type_id=connection_type_id,
        _resolved_connection_type=connection_type,
    )
    connection = default.connection
    if (
        not default.available
        or default.connection_type_id != connection_type_id
        or connection is None
        or connection.connection_type_id != connection_type_id
        or connection.declaring_plugin_id != authority.provider_plugin_id
    ):
        return False
    secret_vault = vault if vault is not None else default_secret_vault_registry()
    for requirement_name in sorted(connection_type.required_secret_names):
        raw_ref = connection.secret_refs.get(requirement_name)
        if not isinstance(raw_ref, str) or not secret_vault.has_secret(SecretRef.parse(raw_ref)):
            return False
    return True


def _exact_one(values):
    values = tuple(values)
    return values[0] if len(values) == 1 else None
