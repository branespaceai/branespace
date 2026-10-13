from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from branespace.app.runtime.computer.platforms import UnsupportedComputerHostPlatform
from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetQueryError,
    AgentRunCompositionPresetResult,
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetQueryError,
    list_sequential_agent_run_composition_presets,
)
from branespace.app.services.extensions.management.lifecycle import PluginListEntry, list_plugins
from branespace.app.services.extensions.management.settings import (
    PluginSettingsQueryError,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
)
from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    OnboardingRuntimeExpansionError,
    current_onboarding_runtime_plugin_ids,
)
from branespace.app.services.governance.connections import (
    ConnectionQueryError,
    list_connections,
    resolve_global_default_connection,
)
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetQueryError,
    ModelEmbeddingTargetPresetResult,
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

from .dtos import (
    OnboardingDefaultSelectionResult,
    OnboardingPluginResult,
    OnboardingProviderResult,
    OnboardingReadinessBlockerResult,
    OnboardingResult,
)
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    COMPUTER_RESOURCES_STEWARD_PLUGIN_ID,
    LOCAL_MEMORY_PLUGIN_ID,
    ONBOARDING_COMMON_FOUNDATIONS,
    ONBOARDING_PROVIDERS,
    RUNTIME_READINESS,
    OnboardingFoundationDefinition,
    onboarding_foundations,
)
from .standard_memory_settings import (
    StandardMemorySettingsState,
    inspect_standard_memory_settings_currentness,
)
from .storage import select_onboarding_storage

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
) -> OnboardingResult:
    try:
        selected_provider = select_onboarding_storage(home, storage_provider).provider
    except CoreStorageUnavailable:
        raise OnboardingQueryError("onboarding storage is unavailable.") from None
    roots = tuple(Path(root) for root in plugin_source_roots)
    if mounted_runtime is not None:
        try:
            runtime_loaded_plugin_ids = current_onboarding_runtime_plugin_ids(
                home=home, plugin_source_roots=roots, mounted_runtime=mounted_runtime
            )
        except OnboardingRuntimeExpansionError:
            raise OnboardingQueryError("onboarding runtime currentness is unavailable.") from None
    plugin_result = list_plugins(
        home=home,
        plugin_source_roots=roots,
        runtime_loaded_plugin_ids=runtime_loaded_plugin_ids,
        storage_provider=selected_provider,
    )
    by_plugin_id = {entry.plugin_id: entry for entry in plugin_result.entries}
    try:
        connections = list_connections(home=home, storage_provider=selected_provider).connections
        presets = list_agent_run_composition_presets(
            home=home, limit=1, storage_provider=selected_provider
        )
        embedding_presets = list_model_embedding_target_presets(
            home=home, limit=1, storage_provider=selected_provider
        )
        sequential_presets = list_sequential_agent_run_composition_presets(
            home=home, limit=1, storage_provider=selected_provider
        )
        memory_plugin = by_plugin_id.get(LOCAL_MEMORY_PLUGIN_ID)
        memory_settings_state: StandardMemorySettingsState = "missing"
        if memory_plugin is not None and memory_plugin.activated:
            memory_settings_state = inspect_standard_memory_settings_currentness(
                home=home, plugin_source_roots=roots, storage_provider=selected_provider
            ).state
        default_inference = (
            None
            if presets.default is None
            else _inference_default_selection(
                get_agent_run_composition_preset(
                    home=home,
                    preset_id=presets.default.preset_id,
                    storage_provider=selected_provider,
                )
            )
        )
        default_embedding = (
            None
            if embedding_presets.default is None
            else _embedding_default_selection(
                get_model_embedding_target_preset(
                    home=home,
                    preset_id=embedding_presets.default.preset_id,
                    storage_provider=selected_provider,
                )
            )
        )
    except (
        ConnectionQueryError,
        AgentRunCompositionPresetQueryError,
        ModelEmbeddingTargetPresetQueryError,
        PluginSettingsContractResolutionError,
        PluginSettingsQueryError,
        SequentialAgentRunCompositionPresetQueryError,
    ) as exc:
        raise OnboardingQueryError("onboarding status is temporarily unavailable.") from exc

    active_connection_types = {
        connection.connection_type_id for connection in connections if connection.status == "active"
    }
    providers: list[OnboardingProviderResult] = []
    for provider in ONBOARDING_PROVIDERS:
        plugin = by_plugin_id.get(provider.plugin_id)
        try:
            default = resolve_global_default_connection(
                home=home,
                plugin_source_roots=roots,
                connection_type_id=provider.connection_type_id,
                storage_provider=selected_provider,
            )
            default_available = default.available
        except ConnectionQueryError as exc:
            raise OnboardingQueryError("onboarding status is temporarily unavailable.") from exc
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
                required_secret_names=provider.required_secret_names,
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
    has_default = presets.default is not None
    has_embedding_default = embedding_presets.default is not None
    readiness_state, readiness_blockers, restart_required = _onboarding_readiness(
        configured=has_default and has_embedding_default,
        plugin_entries=by_plugin_id,
        lifecycle_available=plugin_result.lifecycle_error is None,
        activation_available=plugin_result.activation_error is None,
        default_inference=default_inference,
        default_embedding=default_embedding,
        memory_settings_state=memory_settings_state,
        has_default_sequential=sequential_presets.default is not None,
        foundations=foundation_definitions,
        platform_supported=platform_supported,
    )
    return OnboardingResult(
        schema_version=6,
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
        ollama_cli_available=executable_lookup("ollama") is not None,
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
    for provider in ONBOARDING_PROVIDERS:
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
