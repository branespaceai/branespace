"""Non-authorizing exact compatibility projection for closed agent tools."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.tools.preparation.storage import (
    profile_read_session,
    runtime_storage_provider,
)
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
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _require_mounted_runtime_current,
)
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
class AgentToolProviderRoute:
    provider: ActiveCapabilityProviderDescriptor
    authority: AgentToolProviderAuthorityDescriptor
    activation: ActivatedPluginManifestDigest
    contract: ProviderContractSidecarResult
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    resolver: AgentToolProviderOptionsResolverReference = field(repr=False, compare=False)


@dataclass(frozen=True, slots=True, repr=False)
class ResolvedAgentToolProviderOption(AgentToolProviderRoute):
    option: AgentToolProviderOption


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
    _include_unverified: bool = False,
) -> ResolvedAgentToolProviderOption | None:
    """Resolve one exact available pair; host preparation may inspect unverified metadata."""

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
        _include_unverified=_include_unverified,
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
    home,
    plugin_source_roots,
    mounted_runtime,
    capability_name,
    provider_id,
    provider_plugin_id,
    requested_model_id,
    max_options,
    vault,
    _source_discovery=None,
    _activation_candidates=None,
    _include_unverified=False,
) -> tuple[ResolvedAgentToolProviderOption, ...]:
    if capability_name not in AGENT_TOOL_CAPABILITIES:
        return ()
    try:
        app_home = resolve_home(home)
        source_roots = tuple(Path(root).resolve(strict=False) for root in plugin_source_roots)
        runtime = mounted_runtime.loading_result_for_host(
            app_home=app_home, source_roots=source_roots
        )
        if runtime is None:
            return ()
        route = select_agent_tool_provider_route(
            app_home=app_home,
            source_roots=source_roots,
            runtime=runtime,
            capability_name=capability_name,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            vault=vault,
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        )
        if (
            route.resolver.catalog_provider_id is not None
            and _require_mounted_runtime_current(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=(provider_plugin_id,),
            )
            is not runtime
        ):
            return ()
        options = read_agent_tool_candidates(
            app_home=app_home,
            source_roots=source_roots,
            route=route,
            model_ids=(requested_model_id,),
            max_options=max_options,
            storage_provider=(
                runtime_storage_provider(app_home, runtime)
                if runtime._publication_metadata is not None
                else None
            ),
            _source_discovery=_source_discovery,
            _activation_candidates=_activation_candidates,
        )
        if any(item.availability == "unverified" for item in options):
            from branespace.kernel.domain.governance.scoped_permissions import (
                scoped_authority_scope_digest,
            )

            from .check_scope import native_tool_check_route

            fingerprint = native_tool_check_route(
                storage_provider=runtime_storage_provider(app_home, runtime),
                app_home=app_home,
                plugin_source_roots=source_roots,
                resolved=route,
            )
            with profile_read_session(app_home, runtime) as session:
                supported = session.native_tool_checks.supported_models(
                    scoped_authority_scope_digest(fingerprint)
                )
            options = tuple(
                replace(item, availability="available")
                if item.availability == "unverified" and item.model_id in supported
                else item
                for item in options
            )
        if (
            _include_unverified
            and any(item.availability == "unverified" for item in options)
            and _require_mounted_runtime_current(
                home=app_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=(provider_plugin_id,),
            )
            is not runtime
        ):
            return ()
        return tuple(
            ResolvedAgentToolProviderOption(
                provider=route.provider,
                authority=route.authority,
                activation=route.activation,
                contract=route.contract,
                handler=route.handler,
                resolver=route.resolver,
                option=option,
            )
            for option in options
            if option.availability == "available"
            or (_include_unverified and option.availability == "unverified")
        )
    except Exception:
        return ()


def read_agent_tool_candidates(
    *,
    app_home,
    source_roots,
    route,
    model_ids,
    max_options=256,
    storage_provider=None,
    _source_discovery=None,
    _activation_candidates=None,
):
    """One settings context per batch, no authenticated catalog or paid request."""
    if not 1 <= len(model_ids) <= 256:
        raise ValueError("native tool candidates invalid")
    version = 2 if route.resolver.catalog_provider_id is not None else 1
    context = ModelProviderOptionsContext(
        app_home=app_home,
        storage_provider=storage_provider,
        plugin_source_roots=source_roots,
        selected_provider_plugin_id=route.provider.provider_plugin_id,
        bound_connection_type_id=route.authority.connection_type_id,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    result = []
    try:
        for model_id in model_ids:
            raw = route.resolver.resolve(
                agent_tool_provider_options_query(
                    requested_model_id=model_id,
                    max_options=max_options if model_id is None else 1,
                    version=version,
                ),
                context,
            )
            options = validate_agent_tool_provider_options(
                raw,
                provider_id=route.provider.provider_id,
                provider_plugin_id=route.provider.provider_plugin_id,
                capability_name=route.provider.capability_name,
                version=version,
            ).options
            if model_id is not None and (len(options) != 1 or options[0].model_id != model_id):
                raise ValueError("native tool candidate substituted")
            result.extend(options)
        requested, available = context._connection_settings_outcome()
        if requested and not available:
            raise ValueError("native tool connection unavailable")
        return tuple(result)
    finally:
        context._invalidate_operation_scope()


def select_agent_tool_provider_route(
    *,
    app_home,
    source_roots,
    runtime,
    capability_name,
    provider_id,
    provider_plugin_id,
    vault=None,
    _source_discovery=None,
    _activation_candidates=None,
) -> AgentToolProviderRoute:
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
        item for item in runtime.activated_manifest_digests if item.plugin_id == provider_plugin_id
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
        raise ValueError("native tool provider unavailable")
    if not _connection_is_ready(
        app_home=app_home,
        plugin_source_roots=source_roots,
        authority=authority,
        vault=vault,
        storage_provider=(
            runtime_storage_provider(app_home, runtime)
            if runtime._publication_metadata is not None
            else None
        ),
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    ):
        raise ValueError("native tool provider unavailable")
    return AgentToolProviderRoute(provider, authority, activation, contract, handler, resolver)


def _connection_is_ready(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    authority: AgentToolProviderAuthorityDescriptor,
    vault: SecretVault | None,
    storage_provider=None,
    _source_discovery: SourcePluginDiscovery | None = None,
    _activation_candidates: tuple[ActivationManifestCandidate, ...] | None = None,
) -> bool:
    connection_type_id = authority.connection_type_id
    if connection_type_id is None:
        return True
    if _source_discovery is None:
        _source_discovery = discover_source_plugins(plugin_source_roots)
    connection_type = resolve_activated_connection_type(
        app_home,
        plugin_source_roots,
        connection_type_id,
        storage_provider=storage_provider,
        _source_discovery=_source_discovery,
        _activation_candidates=_activation_candidates,
    )
    if connection_type.plugin_id != authority.provider_plugin_id:
        return False
    default = resolve_global_default_connection(
        _activation_candidates=_activation_candidates,
        _source_discovery=_source_discovery,
        home=app_home,
        storage_provider=storage_provider,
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
