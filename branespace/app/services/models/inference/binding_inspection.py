from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.app.services.models.inference.bindings import (
    CALLER_SUPPLIED_DOWNSTREAM_REQUIREMENT_REASON,
    ModelInferenceDownstreamProviderRequirementDeclaration,
    ModelInferenceProviderBindingContext,
    ModelInferenceProviderRoleBindingResult,
    model_inference_provider_binding_context_from_plan,
    plan_model_inference_provider_bindings,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.extensions.runtime_storage import PluginRuntimeStorageProvider
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionError


@dataclass(frozen=True)
class ModelInferenceRuntimeFailureDiagnostics:
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int

    @staticmethod
    def none() -> ModelInferenceRuntimeFailureDiagnostics:
        return ModelInferenceRuntimeFailureDiagnostics(
            failed_import_count=0,
            failed_entrypoint_count=0,
            failed_provider_validation_count=0,
        )

    @property
    def has_failures(self) -> bool:
        return (
            self.failed_import_count
            + self.failed_entrypoint_count
            + self.failed_provider_validation_count
        ) > 0


@dataclass(frozen=True)
class ModelInferenceDownstreamBindingInspectionResult:
    app_home: Path
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    binding_available: bool
    plan_state: str | None
    reason: str | None
    downstream_required: bool | None
    binding_context: ModelInferenceProviderBindingContext | None
    binding_count: int
    primary: ModelInferenceProviderRoleBindingResult | None
    downstream: ModelInferenceProviderRoleBindingResult | None
    bindings: tuple[ModelInferenceProviderRoleBindingResult, ...]


def inspect_model_inference_downstream_binding(
    *,
    home: Path | None,
    storage_provider: PluginRuntimeStorageProvider | None,
    primary_provider_id: str | None,
    downstream_provider_id: str | None,
    plugin_source_roots: Iterable[Path] = (),
    downstream_requirement_declarations: Iterable[
        ModelInferenceDownstreamProviderRequirementDeclaration
    ] = (),
) -> ModelInferenceDownstreamBindingInspectionResult:
    app_home = resolve_home(home)
    if tuple(downstream_requirement_declarations):
        return rejected_caller_requirement_result(app_home=app_home)

    try:
        runtime_result = load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
        )
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        PluginConfigurationStorageError,
        EventReadError,
        EventValidationError,
        TransactionError,
    ):
        return unavailable_result(
            app_home=app_home,
            database_error="Model binding storage is unavailable.",
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=ModelInferenceRuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
        )
    with runtime_result:
        return _inspect_loaded_binding(
            app_home,
            runtime_result,
            primary_provider_id,
            downstream_provider_id,
        )


def _inspect_loaded_binding(
    app_home: Path,
    runtime_result: PluginRuntimeLoadingResult,
    primary_provider_id: str | None,
    downstream_provider_id: str | None,
) -> ModelInferenceDownstreamBindingInspectionResult:
    runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)

    if runtime_result.source_error_count > 0 or runtime_result.source_conflict_count > 0:
        return unavailable_result(
            app_home=app_home,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
        )

    if (
        runtime_result.lifecycle_error is not None
        or runtime_result.activation_error is not None
        or runtime_failures.has_failures
    ):
        return unavailable_result(
            app_home=app_home,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
        )

    plan = plan_model_inference_provider_bindings(
        active_capabilities=runtime_result.active_capabilities,
        primary_provider_id=primary_provider_id,
        downstream_provider_id=downstream_provider_id,
        downstream_requirements=runtime_result.model_inference_downstream_requirements,
    )
    return ModelInferenceDownstreamBindingInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
        binding_available=True,
        plan_state=plan.state,
        reason=plan.reason,
        downstream_required=plan.downstream_required,
        binding_context=model_inference_provider_binding_context_from_plan(plan),
        binding_count=len(plan.bindings),
        primary=plan.primary,
        downstream=plan.downstream,
        bindings=plan.bindings,
    )


def runtime_failure_diagnostics(
    plugin_results: Iterable[PluginRuntimeLoadResult],
) -> ModelInferenceRuntimeFailureDiagnostics:
    results = tuple(plugin_results)
    return ModelInferenceRuntimeFailureDiagnostics(
        failed_import_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
    )


def count_runtime_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def unavailable_result(
    *,
    app_home: Path,
    database_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: ModelInferenceRuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> ModelInferenceDownstreamBindingInspectionResult:
    return ModelInferenceDownstreamBindingInspectionResult(
        app_home=app_home,
        database_error=database_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        binding_available=False,
        plan_state=None,
        reason=None,
        downstream_required=None,
        binding_context=None,
        binding_count=0,
        primary=None,
        downstream=None,
        bindings=(),
    )


def rejected_caller_requirement_result(
    *,
    app_home: Path,
) -> ModelInferenceDownstreamBindingInspectionResult:
    return ModelInferenceDownstreamBindingInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        binding_available=False,
        plan_state="blocked",
        reason=CALLER_SUPPLIED_DOWNSTREAM_REQUIREMENT_REASON,
        downstream_required=None,
        binding_context=None,
        binding_count=0,
        primary=None,
        downstream=None,
        bindings=(),
    )
