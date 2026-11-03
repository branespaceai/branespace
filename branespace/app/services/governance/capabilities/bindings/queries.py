from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_binding import (
    CapabilityBindingPlan,
    CapabilityRoleBinding,
    CapabilityRoleBindingProvider,
    CapabilityRoleBindingRequirement,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.extensions.configuration import PluginConfigurationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionError
from branespace.kernel.services.capabilities.binding import CapabilityBindingPolicy

from .dtos import (
    CapabilityBindingInspectionResult,
    CapabilityBindingProviderResult,
    CapabilityRoleBindingInspectionResult,
)

PROVIDER_DIAGNOSTIC_LIMIT = 50


@dataclass(frozen=True)
class RuntimeFailureDiagnostics:
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int

    @staticmethod
    def none() -> RuntimeFailureDiagnostics:
        return RuntimeFailureDiagnostics(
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


def inspect_capability_bindings(
    *,
    home: Path | None,
    requirements: Iterable[CapabilityRoleBindingRequirement],
    plugin_source_roots: Iterable[Path] = (),
    storage_provider=None,
) -> CapabilityBindingInspectionResult:
    normalized_requirements = tuple(requirements)
    app_home = resolve_home(home)
    try:
        with conversation_storage_scope(app_home, storage_provider) as provider:
            with provider.session(readonly=True) as session, session.read_snapshot():
                session.require_coherent_read()
                history = session.history.require_current(session.admitted_history)
            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                storage_provider=provider,
                expected_history=history,
            )
    except (
        CoreStorageUnavailable,
        ConversationStorageError,
        PluginConfigurationStorageError,
        TransactionError,
        OSError,
    ):
        return unavailable_result(
            app_home=app_home,
            database_error="Core storage unavailable",
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
        )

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

    plan = CapabilityBindingPolicy(runtime_result.active_capabilities).plan(normalized_requirements)
    return inspection_result_from_plan(
        app_home=app_home,
        plan=plan,
        runtime_failures=runtime_failures,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
    )


def runtime_failure_diagnostics(
    plugin_results: Iterable[PluginRuntimeLoadResult],
) -> RuntimeFailureDiagnostics:
    results = tuple(plugin_results)
    return RuntimeFailureDiagnostics(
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


def inspection_result_from_plan(
    *,
    app_home: Path,
    plan: CapabilityBindingPlan,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> CapabilityBindingInspectionResult:
    bindings = tuple(binding_result(binding) for binding in plan.bindings)
    return CapabilityBindingInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        binding_available=True,
        plan_state=plan.state.value,
        reason=plan.reason,
        binding_count=len(bindings),
        bindings=bindings,
    )


def binding_result(binding: CapabilityRoleBinding) -> CapabilityRoleBindingInspectionResult:
    providers = tuple(
        provider_result(provider) for provider in binding.providers[:PROVIDER_DIAGNOSTIC_LIMIT]
    )
    selected_provider = binding.selected_provider
    return CapabilityRoleBindingInspectionResult(
        capability_name=binding.capability_name,
        required=binding.required,
        requested_provider_id=binding.requested_provider_id,
        binding_state=binding.state.value,
        reason=binding.reason,
        provider_count=binding.provider_count,
        provider_omitted_count=max(binding.provider_count - len(providers), 0),
        selected_provider_id=selected_provider.provider_id if selected_provider else None,
        selected_provider_plugin_id=(
            selected_provider.provider_plugin_id if selected_provider else None
        ),
        selected_capability_name=selected_provider.capability_name if selected_provider else None,
        selected_risk_class=selected_provider.risk_class if selected_provider else None,
        providers=providers,
    )


def provider_result(
    provider: CapabilityRoleBindingProvider,
) -> CapabilityBindingProviderResult:
    return CapabilityBindingProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )


def unavailable_result(
    *,
    app_home: Path,
    database_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> CapabilityBindingInspectionResult:
    return CapabilityBindingInspectionResult(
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
        binding_count=0,
        bindings=(),
    )
