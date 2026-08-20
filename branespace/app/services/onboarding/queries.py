from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.agent_run_composition_presets import (
    AgentRunCompositionPresetQueryError,
    list_agent_run_composition_presets,
)
from branespace.app.services.connections import (
    ConnectionQueryError,
    list_connections,
    resolve_global_default_connection,
)
from branespace.app.services.plugin_management.lifecycle import list_plugins

ONBOARDING_CONTRIBUTION_ID = "ai.branespace.shell.onboarding"
AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
AGENT_PROVIDER_ID = "ai.branespace.core.agentic_engine.agent_run"
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download"


@dataclass(frozen=True, slots=True)
class OnboardingPluginResult:
    plugin_id: str
    label: str
    required: bool
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool


@dataclass(frozen=True, slots=True)
class OnboardingProviderResult:
    provider_key: str
    label: str
    required: bool
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool
    connection_configured: bool
    default_connection_available: bool


@dataclass(frozen=True, slots=True)
class OnboardingResult:
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: tuple[OnboardingPluginResult, ...]
    providers: tuple[OnboardingProviderResult, ...]


class OnboardingQueryError(RuntimeError):
    pass


_FOUNDATIONS = (
    ("ai.branespace.core.models", "Core model contracts"),
    ("ai.branespace.core.agent_runtime", "Core agent runtime"),
    (AGENT_PLUGIN_ID, "Agentic engine"),
)
_PROVIDERS = (
    (
        "openai",
        "OpenAI",
        "cloud",
        "supported",
        "ai.branespace.provider.openai",
        "ai.branespace.provider.openai.default",
        "ai.branespace.provider.openai.connection.account",
        ("api_key",),
        ("gpt-5.5",),
    ),
    (
        "ollama",
        "Ollama",
        "local",
        "supported",
        "ai.branespace.provider.ollama",
        "ai.branespace.provider.ollama.local",
        "ai.branespace.provider.ollama.connection.runtime",
        (),
        (),
    ),
    (
        "anthropic",
        "Anthropic",
        "cloud",
        "contract_only",
        "ai.branespace.provider.anthropic",
        None,
        "ai.branespace.provider.anthropic.connection.account",
        ("api_key",),
        (),
    ),
    (
        "google",
        "Google Gemini",
        "cloud",
        "contract_only",
        "ai.branespace.provider.gemini",
        None,
        "ai.branespace.provider.gemini.connection.account",
        ("api_key",),
        (),
    ),
)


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
    except (ConnectionQueryError, AgentRunCompositionPresetQueryError) as exc:
        raise OnboardingQueryError("onboarding status is temporarily unavailable.") from exc

    active_connection_types = {
        connection.connection_type_id
        for connection in connections
        if connection.status == "active"
    }
    providers: list[OnboardingProviderResult] = []
    for (
        provider_key,
        label,
        kind,
        support_state,
        plugin_id,
        model_provider_id,
        connection_type_id,
        required_secret_names,
        suggested_model_ids,
    ) in _PROVIDERS:
        plugin = by_plugin_id.get(plugin_id)
        try:
            default = resolve_global_default_connection(
                home=home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=connection_type_id,
            )
            default_available = default.available
        except ConnectionQueryError as exc:
            raise OnboardingQueryError("onboarding status is temporarily unavailable.") from exc
        providers.append(
            OnboardingProviderResult(
                provider_key=provider_key,
                label=label,
                required=True,
                kind=kind,
                support_state=support_state,
                plugin_id=plugin_id,
                model_provider_id=model_provider_id,
                connection_type_id=connection_type_id,
                required_secret_names=required_secret_names,
                suggested_model_ids=suggested_model_ids,
                source_discovered=bool(plugin and plugin.source_discovered),
                installed=None if plugin is None else plugin.installed,
                enabled=None if plugin is None else plugin.enabled,
                activated=bool(plugin and plugin.activated),
                runtime_loaded=bool(plugin and plugin.runtime_loaded),
                connection_configured=connection_type_id in active_connection_types,
                default_connection_available=default_available,
            )
        )

    foundations = tuple(
        _plugin_result(by_plugin_id.get(plugin_id), plugin_id, label)
        for plugin_id, label in _FOUNDATIONS
    )
    has_default = presets.default is not None
    restart_required = any(
        item.activated and not item.runtime_loaded for item in (*foundations, *providers)
    )
    return OnboardingResult(
        schema_version=1,
        contribution_id=ONBOARDING_CONTRIBUTION_ID,
        state="configured" if has_default else "needs_setup",
        has_default_preset=has_default,
        restart_required=restart_required,
        agent_plugin_id=AGENT_PLUGIN_ID,
        agent_provider_id=AGENT_PROVIDER_ID,
        ollama_cli_available=executable_lookup("ollama") is not None,
        ollama_download_url=OLLAMA_DOWNLOAD_URL,
        foundations=foundations,
        providers=tuple(providers),
    )


def _plugin_result(entry, plugin_id: str, label: str) -> OnboardingPluginResult:
    return OnboardingPluginResult(
        plugin_id=plugin_id,
        label=label,
        required=True,
        source_discovered=bool(entry and entry.source_discovered),
        installed=None if entry is None else entry.installed,
        enabled=None if entry is None else entry.enabled,
        activated=bool(entry and entry.activated),
        runtime_loaded=bool(entry and entry.runtime_loaded),
    )
