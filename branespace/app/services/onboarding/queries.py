from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from branespace.app.runtime.computer.platforms import UnsupportedComputerHostPlatform
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.agents.chat_onboarding.profile import (
    chat_state,
    offers_standard_windows_setup,
    previous_computer_stage_current,
)
from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetResult,
)
from branespace.app.services.agents.composition_presets.queries import (
    preset_result as inference_preset_result,
)
from branespace.app.services.extensions.management.lifecycle import PluginListEntry
from branespace.app.services.extensions.management.lifecycle.queries import project_plugin_list
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
    project_plugin_settings_schema,
)
from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    current_onboarding_runtime_plugin_ids,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    _resolve_connection_type_from_activated,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    connection_record_result,
    project_global_default_connection,
)
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetResult,
)
from branespace.app.services.models.embedding_presets.queries import (
    preset_result as embedding_preset_result,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    currently_activated_plugin_manifests,
)
from branespace.kernel.services.extensions.plugins.activation import activation_statuses_from_events
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    DeclaredPluginConnectionTypeCatalog,
)

from .dtos import (
    OnboardingDefaultSelectionResult,
    OnboardingPluginResult,
    OnboardingProviderResult,
    OnboardingReadinessBlockerResult,
    OnboardingResult,
)
from .observation import OnboardingObservation, acquire_onboarding_observation
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
    LOCAL_MEMORY_PLUGIN_ID,
    ONBOARDING_COMMON_FOUNDATIONS,
    RUNTIME_READINESS,
    OnboardingFoundationDefinition,
    catalog_onboarding_providers,
    onboarding_foundations,
    onboarding_provider_policy,
    onboarding_providers,
)
from .standard_memory_settings import (
    StandardMemorySettingsState,
    project_standard_memory_settings_currentness,
)

ONBOARDING_CONTRIBUTION_ID = "ai.branespace.shell.onboarding"
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"


class OnboardingQueryError(RuntimeError):
    pass


def inspect_onboarding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    runtime_loaded_plugin_ids: Iterable[str] = (),
    mounted_runtime: MountedPluginRuntime | None = None,
    executable_lookup: Callable[[str], str | None] = shutil.which,
    storage_provider=None,
    chat_only_eligible: bool = False,
) -> OnboardingResult:
    """Acquire one configuration observation, then project detached facts.

    Mounted-runtime validation remains an explicit independent currentness
    boundary. It runs before acquisition and never inside its database lease.
    """
    roots = tuple(Path(root) for root in plugin_source_roots)
    if mounted_runtime is not None:
        try:
            runtime_loaded_plugin_ids = current_onboarding_runtime_plugin_ids(
                home=home, plugin_source_roots=roots, mounted_runtime=mounted_runtime
            )
        except OnboardingRuntimeExpansionError:
            raise OnboardingQueryError("onboarding runtime currentness is unavailable.") from None
    try:
        with conversation_storage_scope(home, storage_provider) as selected_provider:
            observation = acquire_onboarding_observation(selected_provider)
        # Neither inert discovery nor any callback inherits a native lease.
        discovery = discover_source_plugins(roots)
        candidates = discover_activation_manifest_candidates(discovery)
        return project_onboarding_observation(
            home=home,
            roots=roots,
            observation=observation,
            discovery=discovery,
            activation_candidates=candidates,
            runtime_loaded_plugin_ids=frozenset(runtime_loaded_plugin_ids),
            executable_lookup=executable_lookup,
            chat_only_eligible=chat_only_eligible
            and previous_computer_stage_current(resolve_home(home), observation),
        )
    except (
        ConversationStorageError,
        PluginConfigurationStorageError,
        TransactionError,
        PluginSettingsContractResolutionError,
        ConnectionQueryError,
        ValueError,
    ) as exc:
        raise OnboardingQueryError("onboarding status is temporarily unavailable.") from exc

    except CoreStorageUnavailable:
        raise OnboardingQueryError("onboarding storage is unavailable.") from None


def project_onboarding_observation(
    *,
    home,
    roots,
    observation: OnboardingObservation,
    discovery,
    activation_candidates,
    runtime_loaded_plugin_ids,
    executable_lookup,
    chat_only_eligible=False,
) -> OnboardingResult:
    """Project supplied stored/source facts; no storage participant is accepted.

    This describes readiness at the acquired snapshot. It grants no setup or
    execution authority and is never retained between requests.
    """
    app_home = resolve_home(home)
    statuses = activation_statuses_from_events(
        item.activation_event
        for item in observation.activation_facts
        if item.activation_event is not None
    )
    plugins = project_plugin_list(
        app_home=app_home,
        source_roots=roots,
        discovery=discovery,
        lifecycle_records=observation.lifecycle_records,
        lifecycle_error=observation.lifecycle_error,
        activation_statuses=statuses,
        activation_error=observation.activation_error,
        runtime_loaded_plugin_ids=runtime_loaded_plugin_ids,
    )
    activated = currently_activated_plugin_manifests(
        lifecycle_records=observation.lifecycle_records,
        activation_candidates=activation_candidates,
        activation_statuses=statuses,
    )
    memory = next(
        (item for item in plugins.entries if item.plugin_id == LOCAL_MEMORY_PLUGIN_ID), None
    )
    memory_state = "missing"
    if memory is not None and memory.activated:
        if observation.memory_settings_error:
            raise OnboardingQueryError("onboarding status is temporarily unavailable.")
        memory_state = project_standard_memory_settings_currentness(
            snapshot=(
                None
                if observation.memory_settings is None
                else plugin_settings_snapshot_result(observation.memory_settings)
            ),
            schema=project_plugin_settings_schema(activated, LOCAL_MEMORY_PLUGIN_ID),
        ).state
    records = {record.connection_id: record for record in observation.connections}
    defaults = {default.connection_type_id: default for default in observation.connection_defaults}
    default_connections = {}
    for provider in onboarding_providers():
        type_id = provider.connection_type_id
        default = defaults.get(type_id)
        if default is None:
            default_connections[type_id] = False
            continue
        if observation.activation_error is not None:
            raise ConnectionQueryError("selected connection contracts are unavailable.")
        try:
            resolved = _resolve_connection_type_from_activated(activated, type_id)
        except ConnectionContractResolutionError:
            default_connections[type_id] = False
            continue
        default_connections[type_id] = project_global_default_connection(
            app_home=app_home,
            default=default,
            record=records.get(default.connection_id),
            resolved=resolved,
        ).available
    if (
        observation.inference_default is not None
        and observation.inference_record is None
        or observation.embedding_default is not None
        and observation.embedding_record is None
    ):
        raise OnboardingQueryError("onboarding status is temporarily unavailable.")
    return _project_onboarding_status(
        plugin_result=plugins,
        chat_only_state=chat_state(observation, plugins, default_connections)
        if chat_only_eligible
        else "unavailable",
        windows_setup_choice=chat_only_eligible and offers_standard_windows_setup(plugins),
        connections=tuple(connection_record_result(record) for record in observation.connections),
        default_inference=(
            None
            if observation.inference_default is None
            else _inference_default_selection(inference_preset_result(observation.inference_record))
        ),
        default_embedding=(
            None
            if observation.embedding_default is None
            else _embedding_default_selection(embedding_preset_result(observation.embedding_record))
        ),
        has_default=observation.inference_default is not None,
        has_embedding_default=observation.embedding_default is not None,
        has_default_sequential=observation.sequential_default is not None,
        memory_settings_state=memory_state,
        discovery=discovery,
        default_connections=default_connections,
        executable_lookup=executable_lookup,
    )


def _project_onboarding_status(
    *,
    plugin_result,
    chat_only_state="unavailable",
    windows_setup_choice=False,
    connections,
    default_inference,
    default_embedding,
    has_default,
    has_embedding_default,
    has_default_sequential,
    memory_settings_state,
    discovery,
    default_connections,
    executable_lookup,
):
    by_plugin_id = {entry.plugin_id: entry for entry in plugin_result.entries}
    active_connection_types = {
        connection.connection_type_id for connection in connections if connection.status == "active"
    }
    # Inert declarations drive presentation only. Prepare revalidates the exact
    # activated contract before persisting settings or resolving credentials.
    declared = DeclaredPluginConnectionTypeCatalog.from_manifests(
        record.manifest for record in discovery.records
    )
    connection_types = {
        (item.plugin_id, item.connection_type_id): item for item in declared.connection_types()
    }
    policy = onboarding_provider_policy()
    catalog_keys = {item.provider_key for item in policy.catalog_providers}
    providers: list[OnboardingProviderResult] = []
    for provider in policy.providers:
        plugin = by_plugin_id.get(provider.plugin_id)
        if provider.provider_key in catalog_keys and not (
            plugin and (plugin.source_discovered or plugin.installed)
        ):
            continue
        approved = policy.by_plugin_id[provider.plugin_id]
        connection_type = (
            connection_types.get((provider.plugin_id, provider.connection_type_id))
            if plugin and plugin.source_manifest_digest == approved.manifest_contract_digest
            else None
        )
        default_available = default_connections[provider.connection_type_id]
        providers.append(
            OnboardingProviderResult(
                provider_key=provider.provider_key,
                label=provider.label,
                required=True,
                readiness_requirement=RUNTIME_READINESS,
                kind=provider.kind,
                support_state=provider.support_state,
                plugin_id=provider.plugin_id,
                model_provider_id=provider.model_provider_id,
                embedding_provider_id=provider.embedding_provider_id,
                connection_type_id=provider.connection_type_id,
                required_secret_names=tuple(
                    name
                    for name, requirement in connection_type.secret_requirements.items()
                    if requirement["required"]
                )
                if connection_type
                else provider.required_secret_names,
                connection_settings_schema=to_json_compatible(connection_type.settings_schema)
                if connection_type
                else {},
                connection_secret_requirements=to_json_compatible(
                    connection_type.secret_requirements
                )
                if connection_type
                else {},
                suggested_model_ids=provider.suggested_model_ids,
                suggested_embedding_model_ids=provider.suggested_embedding_model_ids,
                suggested_base_url=provider.suggested_base_url,
                source_discovered=bool(plugin and plugin.source_discovered),
                installed=None if plugin is None else plugin.installed,
                enabled=None if plugin is None else plugin.enabled,
                activated=bool(plugin and plugin.activated),
                runtime_loaded=bool(plugin and plugin.runtime_loaded),
                connection_configured=provider.connection_type_id in active_connection_types,
                default_connection_available=default_available,
            )
        )

    try:
        foundation_definitions = onboarding_foundations()
        platform_supported = True
    except UnsupportedComputerHostPlatform:
        foundation_definitions = ONBOARDING_COMMON_FOUNDATIONS
        platform_supported = False
    foundations = tuple(
        _plugin_result(by_plugin_id.get(foundation.plugin_id), foundation)
        for foundation in foundation_definitions
    )
    readiness_state, readiness_blockers, restart_required = _onboarding_readiness(
        configured=has_default and has_embedding_default,
        plugin_entries=by_plugin_id,
        lifecycle_available=plugin_result.lifecycle_error is None,
        activation_available=plugin_result.activation_error is None,
        default_inference=default_inference,
        default_embedding=default_embedding,
        memory_settings_state=memory_settings_state,
        has_default_sequential=has_default_sequential,
        foundations=foundation_definitions,
        platform_supported=platform_supported,
    )
    ollama_cli_available = executable_lookup("ollama") is not None
    prefs = policy.initial_preferences
    projected_by_key = {item.provider_key: item for item in providers}
    suggested_inference = (
        prefs.inference_provider_key
        if (inf_item := projected_by_key.get(prefs.inference_provider_key)) is not None
        and inf_item.support_state == "supported"
        and inf_item.model_provider_id is not None
        else None
    )
    suggested_embedding = next(
        (
            candidate_key
            for candidate_key in (
                prefs.embedding_provider_key,
                prefs.embedding_fallback_provider_key,
            )
            if (emb_item := projected_by_key.get(candidate_key)) is not None
            and emb_item.support_state == "supported"
            and emb_item.embedding_provider_id is not None
            and (
                emb_item.kind != "local"
                or ollama_cli_available
                or emb_item.default_connection_available
                or bool(emb_item.suggested_embedding_model_ids)
            )
        ),
        None,
    )
    return OnboardingResult(
        schema_version=7,
        chat_only_state=chat_only_state,
        windows_setup_choice=windows_setup_choice,
        suggested_inference_provider_key=suggested_inference,
        suggested_embedding_provider_key=suggested_embedding,
        contribution_id=ONBOARDING_CONTRIBUTION_ID,
        state="configured" if has_default and has_embedding_default else "needs_setup",
        has_default_preset=has_default,
        has_default_embedding_preset=has_embedding_default,
        default_inference=default_inference,
        default_embedding=default_embedding,
        readiness_state=readiness_state,
        readiness_blockers=readiness_blockers,
        restart_required=restart_required,
        agent_plugin_id=AGENT_PLUGIN_ID,
        agent_provider_id=AGENT_PROVIDER_ID,
        ollama_cli_available=ollama_cli_available,
        ollama_download_url=OLLAMA_DOWNLOAD_URL,
        foundations=foundations,
        providers=tuple(providers),
    )


def _onboarding_readiness(
    *,
    configured: bool,
    plugin_entries: dict[str, PluginListEntry],
    lifecycle_available: bool,
    activation_available: bool,
    default_inference: OnboardingDefaultSelectionResult | None,
    default_embedding: OnboardingDefaultSelectionResult | None,
    memory_settings_state: StandardMemorySettingsState,
    has_default_sequential: bool,
    foundations: tuple[OnboardingFoundationDefinition, ...],
    platform_supported: bool,
) -> tuple[
    Literal["ready", "repair_required", "indeterminate"],
    tuple[OnboardingReadinessBlockerResult, ...],
    bool,
]:
    if not platform_supported:
        return (
            "repair_required",
            (
                OnboardingReadinessBlockerResult(
                    plugin_id=COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
                    phase="runtime",
                    code="host_platform_unsupported",
                ),
            ),
            False,
        )
    if not configured:
        return "indeterminate", (), False
    if not lifecycle_available or not activation_available:
        return "indeterminate", (), False

    requirements = {
        foundation.plugin_id: foundation.readiness_requirement for foundation in foundations
    }
    for default in (default_inference, default_embedding):
        if default is not None:
            requirements[default.provider_plugin_id] = RUNTIME_READINESS

    blockers: list[OnboardingReadinessBlockerResult] = []
    restart_required = False
    for plugin_id, requirement in sorted(requirements.items()):
        entry = plugin_entries.get(plugin_id)
        blocker = _readiness_blocker(
            plugin_id=plugin_id,
            requirement=requirement,
            entry=entry,
        )
        if blocker is not None:
            blockers.append(blocker)
        if (
            requirement == RUNTIME_READINESS
            and entry is not None
            and entry.activated
            and not entry.runtime_loaded
        ):
            restart_required = True
    blocked_plugin_ids = {blocker.plugin_id for blocker in blockers}
    if LOCAL_MEMORY_PLUGIN_ID not in blocked_plugin_ids:
        settings_blocker_code = {
            "missing": "plugin_settings_missing",
            "stale": "plugin_settings_release_stale",
        }.get(memory_settings_state)
        if settings_blocker_code is not None:
            blockers.append(
                OnboardingReadinessBlockerResult(
                    plugin_id=LOCAL_MEMORY_PLUGIN_ID,
                    phase="runtime",
                    code=settings_blocker_code,
                )
            )
    standard_runtime_plugin_ids = {
        foundation.plugin_id
        for foundation in foundations
        if foundation.readiness_requirement == RUNTIME_READINESS
    }
    if (
        not has_default_sequential
        and memory_settings_state == "current"
        and not blocked_plugin_ids.intersection(standard_runtime_plugin_ids)
    ):
        blockers.append(
            OnboardingReadinessBlockerResult(
                plugin_id=AGENT_PLUGIN_ID,
                phase="runtime",
                code="sequential_default_missing",
            )
        )
    return (
        "ready" if not blockers else "repair_required",
        tuple(blockers),
        restart_required,
    )


def _readiness_blocker(
    *,
    plugin_id: str,
    requirement: str,
    entry: PluginListEntry | None,
) -> OnboardingReadinessBlockerResult | None:
    if entry is None or not entry.source_discovered:
        return OnboardingReadinessBlockerResult(
            plugin_id=plugin_id,
            phase="source",
            code="source_not_discovered",
        )
    if requirement == "source":
        return None
    if entry.installed is not True:
        return OnboardingReadinessBlockerResult(
            plugin_id=plugin_id,
            phase="lifecycle",
            code="plugin_not_installed",
        )
    if entry.enabled is not True:
        return OnboardingReadinessBlockerResult(
            plugin_id=plugin_id,
            phase="lifecycle",
            code="plugin_not_enabled",
        )
    if not entry.activated:
        return OnboardingReadinessBlockerResult(
            plugin_id=plugin_id,
            phase="activation",
            code=entry.activation_failure_code or "activation_not_current",
        )
    if requirement == RUNTIME_READINESS and not entry.runtime_loaded:
        return OnboardingReadinessBlockerResult(
            plugin_id=plugin_id,
            phase="runtime",
            code="runtime_not_loaded",
        )
    return None


def _inference_default_selection(
    preset: AgentRunCompositionPresetResult,
) -> OnboardingDefaultSelectionResult:
    return OnboardingDefaultSelectionResult(
        preset_id=preset.preset_id,
        provider_key=_provider_key(
            provider_id=preset.model_provider_id,
            provider_plugin_id=preset.model_provider_plugin_id,
            role="inference",
        ),
        provider_id=preset.model_provider_id,
        provider_plugin_id=preset.model_provider_plugin_id,
        model_id=preset.model_id,
    )


def _embedding_default_selection(
    preset: ModelEmbeddingTargetPresetResult,
) -> OnboardingDefaultSelectionResult:
    return OnboardingDefaultSelectionResult(
        preset_id=preset.preset_id,
        provider_key=_provider_key(
            provider_id=preset.embedding_provider_id,
            provider_plugin_id=preset.embedding_provider_plugin_id,
            role="embedding",
        ),
        provider_id=preset.embedding_provider_id,
        provider_plugin_id=preset.embedding_provider_plugin_id,
        model_id=preset.embedding_model_id,
    )


def _provider_key(
    *,
    provider_id: str,
    provider_plugin_id: str,
    role: Literal["inference", "embedding"],
) -> str | None:
    for provider in onboarding_providers():
        expected_provider_id = (
            provider.model_provider_id if role == "inference" else provider.embedding_provider_id
        )
        if expected_provider_id == provider_id and provider.plugin_id == provider_plugin_id:
            return provider.provider_key
    return None


def _plugin_result(
    entry,
    foundation: OnboardingFoundationDefinition,
) -> OnboardingPluginResult:
    return OnboardingPluginResult(
        plugin_id=foundation.plugin_id,
        label=foundation.label,
        required=True,
        readiness_requirement=foundation.readiness_requirement,
        source_discovered=bool(entry and entry.source_discovered),
        installed=None if entry is None else entry.installed,
        enabled=None if entry is None else entry.enabled,
        activated=bool(entry and entry.activated),
        runtime_loaded=bool(entry and entry.runtime_loaded),
    )


def __getattr__(name: str):
    if name == "ONBOARDING_PROVIDERS":
        return onboarding_providers()
    if name == "CATALOG_ONBOARDING_PROVIDERS":
        return catalog_onboarding_providers()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
