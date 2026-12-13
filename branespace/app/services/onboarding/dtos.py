from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class OnboardingPluginResult:
    plugin_id: str
    label: str
    required: bool
    readiness_requirement: Literal["source", "activation", "runtime"]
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
    readiness_requirement: Literal["source", "activation", "runtime"]
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    embedding_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    suggested_embedding_model_ids: tuple[str, ...]
    suggested_base_url: str | None
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool
    connection_configured: bool
    default_connection_available: bool
    connection_settings_schema: dict[str, Any] = field(default_factory=dict)
    connection_secret_requirements: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class OnboardingDefaultSelectionResult:
    preset_id: str
    provider_key: str | None
    provider_id: str
    provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class OnboardingReadinessBlockerResult:
    plugin_id: str
    phase: Literal["source", "lifecycle", "activation", "runtime"]
    code: str


@dataclass(frozen=True, slots=True)
class OnboardingResult:
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    has_default_embedding_preset: bool
    default_inference: OnboardingDefaultSelectionResult | None
    default_embedding: OnboardingDefaultSelectionResult | None
    readiness_state: Literal["ready", "repair_required", "indeterminate"]
    readiness_blockers: tuple[OnboardingReadinessBlockerResult, ...]
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: tuple[OnboardingPluginResult, ...]
    providers: tuple[OnboardingProviderResult, ...]
    chat_only_state: Literal["unavailable", "available", "profile_configured"] = "unavailable"
    windows_setup_choice: bool = False
    suggested_inference_provider_key: str | None = None
    suggested_embedding_provider_key: str | None = None


@dataclass(frozen=True, slots=True)
class OnboardingConnectionPlanResult:
    connection_type_id: str
    provider_keys: tuple[str, ...]
    display_name: str
    settings: dict[str, Any]
    required_secret_names: tuple[str, ...]
    provided_secret_names: tuple[str, ...]
    existing_default_may_be_reused: bool


@dataclass(frozen=True, slots=True)
class OnboardingInferencePresetPlanResult:
    display_name: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class OnboardingEmbeddingPresetPlanResult:
    display_name: str
    embedding_provider_id: str
    embedding_provider_plugin_id: str
    embedding_model_id: str


@dataclass(frozen=True, slots=True)
class OnboardingPlanResult:
    schema_version: int
    required_plugin_ids: tuple[str, ...]
    connections: tuple[OnboardingConnectionPlanResult, ...]
    inference_preset: OnboardingInferencePresetPlanResult
    embedding_preset: OnboardingEmbeddingPresetPlanResult


@dataclass(frozen=True, slots=True)
class OnboardingApplyResult:
    schema_version: int
    state: str
    completed_steps: tuple[str, ...]
    inference_preset_id: str
    embedding_preset_id: str
    restart_required: bool


@dataclass(frozen=True, slots=True)
class OnboardingProviderPreparationResult:
    schema_version: int
    state: str
    provider_key: str
    completed_steps: tuple[str, ...]
    restart_required: bool
