from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from branespace.surfaces.http.features.onboarding.contracts import OnboardingProjection


class OnboardingPluginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plugin_id: str
    label: str
    required: bool
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool


class OnboardingProviderResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider_key: str
    label: str
    required: bool
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    connection_type_id: str
    required_secret_names: list[str]
    suggested_model_ids: list[str]
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool
    connection_configured: bool
    default_connection_available: bool


class OnboardingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: list[OnboardingPluginResponse]
    providers: list[OnboardingProviderResponse]

    @classmethod
    def from_result(cls, result: OnboardingProjection) -> OnboardingResponse:
        return cls.model_validate(result, from_attributes=True)
