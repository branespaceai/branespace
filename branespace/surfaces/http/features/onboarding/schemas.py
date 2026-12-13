from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from branespace.surfaces.http.features.onboarding.contracts import (
    OnboardingApplyProjection,
    OnboardingProjection,
    OnboardingProviderPreparationProjection,
)


class WindowsShellProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    preset_id: str = Field(pattern=r"^preset_[0-9a-f]{32}$")
    preset_revision: str = Field(pattern=r"^rev_[0-9a-f]{32}$")


class WindowsShellChoiceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    choice: Literal["powershell", "disabled"]
    review_token: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    expected_revision: int = Field(ge=0, le=9_007_199_254_740_991)
    profile: WindowsShellProfileRequest | None = None


class WindowsShellSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    state: Literal["not_selected", "selected", "disabled", "stale", "unavailable"]
    computer_selection_id: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    selection_revision: int = Field(ge=0, le=9_007_199_254_740_991)
    review_token: str | None = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    shell_profile_id: str | None
    dialect_id: str | None
    executable: str | None
    executable_revision: str | None = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class WindowsShellChoiceResponse(BaseModel):
    schema_version: Literal[1] = 1
    selection: WindowsShellSelection | None


class WindowsShellProfileResponse(WindowsShellChoiceResponse):
    required: bool


class OnboardingRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider_key: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=512)
    settings: dict[str, Any]
    secret_values: dict[str, SecretStr]

    @field_validator("settings", "secret_values")
    @classmethod
    def require_bounded_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 16:
            raise ValueError("onboarding role object exceeds its supported size.")
        return value


class NativeToolOptionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    capability_name: Literal["image.generate", "web.search"]
    provider_id: str = Field(min_length=1, max_length=255)
    provider_plugin_id: str = Field(min_length=1, max_length=255)
    model_id: str = Field(min_length=1, max_length=255)

    @field_validator("provider_id", "provider_plugin_id", "model_id")
    @classmethod
    def require_identifier(cls, value: str) -> str:
        if value != value.strip() or "\x00" in value or len(value.encode("utf-8")) > 255:
            raise ValueError("Native tool identifier is invalid.")
        return value


class NativeToolOptionsResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    options: list[NativeToolOptionResponse] = Field(max_length=256)


class NativeToolCandidateResponse(NativeToolOptionResponse):
    evidence: Literal["checked", "declared", "suggested", "account"] = "declared"
    catalog_provider_id: str | None = Field(default=None, min_length=1, max_length=255)
    compatibility: Literal["supported", "unverified"]
    check_scope_digest: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}$")


class NativeToolCandidatesResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    options: list[NativeToolCandidateResponse] = Field(max_length=512)
    catalog_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    next_cursor: str | None = Field(pattern=r"^sha256:[0-9a-f]{64}:[1-9][0-9]{0,9}$")


class NativeToolCatalogRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    cursor: str | None = Field(default=None, pattern=r"^sha256:[0-9a-f]{64}:[1-9][0-9]{0,9}$")
    selections: list[NativeToolOptionResponse] | None = Field(
        default=None, min_length=1, max_length=2
    )

    @model_validator(mode="after")
    def exact_selections(self):
        if self.selections and (
            self.cursor is not None
            or len({item.capability_name for item in self.selections}) != len(self.selections)
        ):
            raise ValueError("Saved native tools require one exact selection per capability.")
        return self

    @field_validator("cursor")
    @classmethod
    def require_page_boundary(cls, value):
        if value is not None:
            offset = int(value.rsplit(":", 1)[1])
            if offset % 256 or offset > 2_147_483_392:
                raise ValueError("Native tool cursor is invalid.")
        return value


class FunctionModelSelection(NativeToolOptionResponse):
    capability_name: Literal["model.infer"] = "model.infer"
    contract_id: Literal[
        "model.infer.tools.v1",
        "model.infer.contextual_tools.v1",
        "model.infer.contextual_tools.v2",
        "model.infer.contextual_tools.v3",
        "model.infer.contextual_tools.v4",
    ]

    @field_validator("model_id")
    @classmethod
    def exact_model(cls, value):
        if "*" in value or any(ord(char) < 32 for char in value):
            raise ValueError("An exact model ID is required.")
        return value


class FunctionModelReviewResponse(FunctionModelSelection):
    connection_id: str = Field(min_length=1, max_length=255)
    scope_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")


class NativeToolCheckRequest(NativeToolOptionResponse):
    operation_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    expected_scope_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    allow_billable_check: Literal[True]

    @field_validator("allow_billable_check", mode="before")
    @classmethod
    def require_explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Explicit check consent is required.")
        return value


class FunctionModelCheckRequest(FunctionModelSelection, NativeToolCheckRequest):
    pass


class NativeToolCheckResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    operation_id: str = Field(
        pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
    )
    state: Literal["supported", "not_confirmed", "outcome_unknown", "unavailable", "access_denied"]


class OnboardingChatOnlyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    provider_key: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=255)


class OnboardingChatOnlyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal[1] = 1
    state: Literal["profile_configured"] = "profile_configured"
    inference_preset_id: str = Field(pattern=r"^preset_[0-9a-f]{32}$")


class OnboardingApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    inference: OnboardingRoleRequest
    embedding: OnboardingRoleRequest


class OnboardingProviderPreparationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    provider_key: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any]
    secret_values: dict[str, SecretStr]

    @field_validator("settings", "secret_values")
    @classmethod
    def require_bounded_object(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > 16:
            raise ValueError("onboarding provider object exceeds its supported size.")
        return value


class OnboardingApplyResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    state: str
    completed_steps: list[str]
    inference_preset_id: str
    embedding_preset_id: str
    restart_required: bool

    @classmethod
    def from_result(
        cls,
        result: OnboardingApplyProjection,
    ) -> OnboardingApplyResponse:
        return cls.model_validate(result, from_attributes=True)


class OnboardingProviderPreparationResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: int
    state: str
    provider_key: str
    completed_steps: list[str]
    restart_required: bool

    @classmethod
    def from_result(
        cls,
        result: OnboardingProviderPreparationProjection,
    ) -> OnboardingProviderPreparationResponse:
        return cls.model_validate(result, from_attributes=True)


class OnboardingPluginResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plugin_id: str
    label: str
    required: bool
    readiness_requirement: Literal["source", "activation", "runtime"]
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
    readiness_requirement: Literal["source", "activation", "runtime"]
    kind: str
    support_state: str
    plugin_id: str
    model_provider_id: str | None
    embedding_provider_id: str | None
    connection_type_id: str
    required_secret_names: list[str]
    suggested_model_ids: list[str]
    suggested_embedding_model_ids: list[str]
    suggested_base_url: str | None
    source_discovered: bool
    installed: bool | None
    enabled: bool | None
    activated: bool
    runtime_loaded: bool
    connection_configured: bool
    default_connection_available: bool
    connection_settings_schema: dict[str, Any]
    connection_secret_requirements: dict[str, Any]


class OnboardingDefaultSelectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset_id: str
    provider_key: str | None
    provider_id: str
    provider_plugin_id: str
    model_id: str


class OnboardingReadinessBlockerResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plugin_id: str
    phase: Literal["source", "lifecycle", "activation", "runtime"]
    code: str


class OnboardingRejectedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1
    state: Literal["rejected"] = "rejected"
    failure_code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    completed_steps: list[str] = Field(max_length=128)
    repair_plugin_ids: list[str] = Field(default_factory=list, max_length=32)


class OnboardingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    has_default_embedding_preset: bool
    default_inference: OnboardingDefaultSelectionResponse | None
    default_embedding: OnboardingDefaultSelectionResponse | None
    readiness_state: Literal["ready", "repair_required", "indeterminate"]
    readiness_blockers: list[OnboardingReadinessBlockerResponse]
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: list[OnboardingPluginResponse]
    providers: list[OnboardingProviderResponse]
    chat_only_state: Literal["unavailable", "available", "profile_configured"] = "unavailable"
    windows_setup_choice: bool = False
    suggested_inference_provider_key: str | None = None
    suggested_embedding_provider_key: str | None = None

    @classmethod
    def from_result(cls, result: OnboardingProjection) -> OnboardingResponse:
        return cls.model_validate(result, from_attributes=True)
