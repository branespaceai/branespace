from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from branespace.app.services.agent_run_composition_presets import (
    AgentRunCompositionPresetQueryError,
    AgentRunCompositionPresetResult,
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.app.services.connections import (
    ConnectionQueryError,
    list_connections,
    resolve_global_default_connection,
)
from branespace.app.services.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetQueryError,
    ModelEmbeddingTargetPresetResult,
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from branespace.app.services.plugin_management.lifecycle import PluginListEntry, list_plugins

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
    ONBOARDING_FOUNDATIONS,
    ONBOARDING_PROVIDERS,
    RUNTIME_READINESS,
    OnboardingFoundationDefinition,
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
    executable_lookup: Callable[[str], str | None] = shutil.which,
) -> OnboardingResult:
    plugin_result = list_plugins(
        home=home,
        plugin_source_roots=plugin_source_roots,
        runtime_loaded_plugin_ids=runtime_loaded_plugin_ids,
    )
    by_plugin_id = {entry.plugin_id: entry for entry in plugin_result.entries}
    try:
        connections = list_connections(home=home).connections
        presets = list_agent_run_composition_presets(home=home, limit=1)
        embedding_presets = list_model_embedding_target_presets(home=home, limit=1)
        default_inference = (
            None
            if presets.default is None
            else _inference_default_selection(
                get_agent_run_composition_preset(
                    home=home,
                    preset_id=presets.default.preset_id,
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
                )
            )
        )
    except (
        ConnectionQueryError,
        AgentRunCompositionPresetQueryError,
        ModelEmbeddingTargetPresetQueryError,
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
                plugin_source_roots=plugin_source_roots,
                connection_type_id=provider.connection_type_id,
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

    foundations = tuple(
        _plugin_result(by_plugin_id.get(foundation.plugin_id), foundation)
        for foundation in ONBOARDING_FOUNDATIONS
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
) -> tuple[
    Literal["ready", "repair_required", "indeterminate"],
    tuple[OnboardingReadinessBlockerResult, ...],
    bool,
]:
    if not configured:
        return "indeterminate", (), False
    if not lifecycle_available or not activation_available:
        return "indeterminate", (), False

    requirements = {
        foundation.plugin_id: foundation.readiness_requirement
        for foundation in ONBOARDING_FOUNDATIONS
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
    if requirement != RUNTIME_READINESS:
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
    if not entry.runtime_loaded:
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
