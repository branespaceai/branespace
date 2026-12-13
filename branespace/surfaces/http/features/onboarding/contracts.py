from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class OnboardingReaderUnavailable(RuntimeError):
    pass


class OnboardingSelectionChanged(RuntimeError):
    """The reviewed Computer or the stored selection is no longer current."""


class OnboardingCommandRejected(RuntimeError):
    def __init__(
        self,
        *,
        failure_code: str = "onboarding_rejected",
        completed_steps: tuple[str, ...] = (),
        repair_plugin_ids: tuple[str, ...] = (),
    ) -> None:
        super().__init__(failure_code)
        self.failure_code = failure_code
        self.completed_steps = completed_steps
        self.repair_plugin_ids = repair_plugin_ids


class OnboardingCommandOutcomeUnknown(OnboardingCommandRejected):
    pass


@dataclass(frozen=True, slots=True)
class OnboardingPluginProjection:
    plugin_id: str
    label: str
    required: bool
    readiness_requirement: str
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
    embedding_provider_id: str | None
    connection_type_id: str
    required_secret_names: tuple[str, ...]
    suggested_model_ids: tuple[str, ...]
    suggested_embedding_model_ids: tuple[str, ...]
    suggested_base_url: str | None
    connection_configured: bool
    default_connection_available: bool
    connection_settings_schema: dict[str, Any]
    connection_secret_requirements: dict[str, Any]


@dataclass(frozen=True, slots=True)
class OnboardingDefaultSelectionProjection:
    preset_id: str
    provider_key: str | None
    provider_id: str
    provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class OnboardingReadinessBlockerProjection:
    plugin_id: str
    phase: str
    code: str


@dataclass(frozen=True, slots=True)
class OnboardingProjection:
    schema_version: int
    contribution_id: str
    state: str
    has_default_preset: bool
    has_default_embedding_preset: bool
    default_inference: OnboardingDefaultSelectionProjection | None
    default_embedding: OnboardingDefaultSelectionProjection | None
    readiness_state: str
    readiness_blockers: tuple[OnboardingReadinessBlockerProjection, ...]
    restart_required: bool
    agent_plugin_id: str
    agent_provider_id: str
    ollama_cli_available: bool
    ollama_download_url: str
    foundations: tuple[OnboardingPluginProjection, ...]
    providers: tuple[OnboardingProviderProjection, ...]
    chat_only_state: str = "unavailable"
    windows_setup_choice: bool = False
    suggested_inference_provider_key: str | None = None
    suggested_embedding_provider_key: str | None = None


@dataclass(frozen=True, slots=True)
class NativeToolOptionProjection:
    capability_name: str
    provider_id: str
    provider_plugin_id: str
    model_id: str


@dataclass(frozen=True, slots=True)
class NativeToolCandidateProjection(NativeToolOptionProjection):
    compatibility: str
    check_scope_digest: str | None
    evidence: str = "declared"
    catalog_provider_id: str | None = None


@dataclass(frozen=True, slots=True)
class NativeToolCandidatePageProjection:
    options: tuple[NativeToolCandidateProjection, ...]
    catalog_digest: str
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class NativeToolCheckProjection:
    operation_id: str
    state: str
    schema_version: int = 1


class OnboardingReader(Protocol):
    def inspect_windows_shell(self) -> dict[str, Any] | None: ...

    def profile_shell_review(
        self, *, preset_id: str, preset_revision: str
    ) -> tuple[bool, dict[str, Any] | None]: ...

    def runtime_setup_status(self) -> dict[str, Any]: ...

    def runtime_setup_plan(
        self, *, inference_model: str, embedding_model: str
    ) -> dict[str, Any]: ...

    def runtime_setup_approve(
        self,
        *,
        operation_id: str,
        plan_digest: str,
        approve: bool,
        acknowledge_interrupted: bool = False,
    ) -> dict[str, Any]: ...

    def runtime_setup_cancel(self, *, operation_id: str) -> dict[str, Any]: ...

    def inspect(self) -> OnboardingProjection: ...

    def list_native_tool_options(self) -> tuple[NativeToolOptionProjection, ...]: ...

    def query_native_tool_options(
        self,
        *,
        cursor: str | None = None,
        include_evidence: bool = False,
        selections: tuple[dict, ...] = (),
    ) -> NativeToolCandidatePageProjection: ...

    def review_function_model(
        self, *, provider_id: str, provider_plugin_id: str, model_id: str, contract_id: str
    ) -> dict[str, str]: ...

    def check_native_tool_compatibility(
        self,
        *,
        operation_id: str,
        capability_name: str,
        provider_id: str,
        provider_plugin_id: str,
        model_id: str,
        expected_scope_digest: str,
        allow_billable_check: bool,
        contract_id: str | None = None,
    ) -> NativeToolCheckProjection: ...


@dataclass(frozen=True, slots=True)
class OnboardingApplyProjection:
    schema_version: int
    state: str
    completed_steps: tuple[str, ...]
    inference_preset_id: str
    embedding_preset_id: str
    restart_required: bool


@dataclass(frozen=True, slots=True)
class OnboardingProviderPreparationProjection:
    schema_version: int
    state: str
    provider_key: str
    completed_steps: tuple[str, ...]
    restart_required: bool


class OnboardingCommand(Protocol):
    def save_windows_shell(
        self,
        *,
        choice: str,
        review_token: str,
        expected_revision: int,
        profile: dict[str, str] | None = None,
    ) -> dict[str, Any]: ...

    def apply_chat_only(self, *, provider_key: str, model_id: str) -> str: ...

    def prepare_provider(
        self,
        *,
        provider_key: str,
        settings: dict[str, object],
        secret_values: dict[str, str],
    ) -> OnboardingProviderPreparationProjection: ...

    def apply(
        self,
        *,
        inference_provider_key: str,
        inference_model_id: str,
        inference_settings: dict[str, object],
        inference_secret_values: dict[str, str],
        embedding_provider_key: str,
        embedding_model_id: str,
        embedding_settings: dict[str, object],
        embedding_secret_values: dict[str, str],
    ) -> OnboardingApplyProjection: ...
