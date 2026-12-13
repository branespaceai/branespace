from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from .dtos import PluginRuntimeLoadResult, PluginRuntimeLoadState

RUNTIME_SOURCE_UNCERTAIN_REASON = "plugin runtime source state is uncertain."
RUNTIME_LIFECYCLE_UNCERTAIN_REASON = "plugin runtime lifecycle state is uncertain."
RUNTIME_ACTIVATION_UNCERTAIN_REASON = "plugin runtime activation state is uncertain."
CALLER_RUNTIME_FAILED_REASON = "caller plugin runtime contribution failed."

_FAILED_RUNTIME_STATES = frozenset(
    {
        PluginRuntimeLoadState.FAILED_IMPORT,
        PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
    }
)


class PluginRuntimeHealthSnapshot(Protocol):
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None


def runtime_admission_unavailable_reason(
    snapshot: PluginRuntimeHealthSnapshot,
    *,
    caller_plugin_id: str | None,
) -> str | None:
    if snapshot.source_error_count > 0 or snapshot.source_conflict_count > 0:
        return RUNTIME_SOURCE_UNCERTAIN_REASON
    if snapshot.lifecycle_error is not None:
        return RUNTIME_LIFECYCLE_UNCERTAIN_REASON
    if snapshot.activation_error is not None:
        return RUNTIME_ACTIVATION_UNCERTAIN_REASON
    if caller_plugin_id is not None and plugin_runtime_contribution_failed(
        snapshot.plugin_results,
        plugin_id=caller_plugin_id,
    ):
        return CALLER_RUNTIME_FAILED_REASON
    return None


def plugin_runtime_contribution_failed(
    plugin_results: tuple[PluginRuntimeLoadResult, ...],
    *,
    plugin_id: str,
) -> bool:
    return any(
        result.plugin_id == plugin_id and result.state in _FAILED_RUNTIME_STATES
        for result in plugin_results
    )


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


def runtime_failure_diagnostics(
    plugin_results: Iterable[PluginRuntimeLoadResult],
) -> RuntimeFailureDiagnostics:
    results = tuple(plugin_results)
    return RuntimeFailureDiagnostics(
        failed_import_count=count_plugin_results(
            results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_plugin_results(
            results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_plugin_results(
            results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
    )


def count_plugin_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)
