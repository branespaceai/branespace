from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class OnboardingReaderUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class OnboardingPluginProjection:
    plugin_id: str
    label: str
    required: bool
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool


@dataclass(frozen=True, slots=True)
class OnboardingProviderProjection(OnboardingPluginProjection):
    provider_key: str
    kind: str
    support_state: str
    model_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    connection_configured: bool
    default_connection_available: bool


@dataclass(frozen=True, slots=True)
class OnboardingProjection:
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: tuple[OnboardingPluginProjection, ...]
    providers: tuple[OnboardingProviderProjection, ...]


class OnboardingReader(Protocol):
    def inspect(self) -> OnboardingProjection: ...
