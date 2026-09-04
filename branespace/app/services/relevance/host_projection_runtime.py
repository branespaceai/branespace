"""Production lifecycle composition for host-local relevance maintenance."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.services.plugin_runtime.mount import MountedPluginRuntime
from branespace.data_layer.sqlite.database.manager import DatabaseSessionFactory
from branespace.kernel.ports.secrets import SecretVault

from .host_projection_contracts import (
    RelevanceHostProjectionEmbeddingPreplanResolver,
    RelevanceHostProjectionProviderPlanCompleter,
)
from .host_projection_maintenance import (
    RelevanceHostProjectionMaintenanceAttempt,
    RelevanceHostProjectionMaintenanceService,
    RelevanceHostProjectionReconciliation,
)
from .maintenance_worker import (
    RelevanceHostProjectionMaintenanceWorker,
    RelevanceMaintenanceWorkerSnapshot,
)


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionMaintenanceRuntime:
    """One process-local shell around durable reconciliation and attempts."""

    service: RelevanceHostProjectionMaintenanceService = field(repr=False)
    worker: RelevanceHostProjectionMaintenanceWorker = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.service) is not RelevanceHostProjectionMaintenanceService
            or type(self.worker) is not RelevanceHostProjectionMaintenanceWorker
        ):
            raise ValueError("relevance maintenance runtime is unavailable")

    def start(self) -> None:
        """Start startup reconciliation and bounded background polling."""

        self.worker.start()

    def stop(self, *, timeout_seconds: float = 5.0) -> None:
        self.worker.stop(timeout_seconds=timeout_seconds)

    def wake(self) -> None:
        """Wake the worker after an authorized source/configuration change."""

        self.worker.wake()

    def reconcile(self) -> RelevanceHostProjectionReconciliation:
        """Manually discover/coalesce Jobs without doing projection work."""

        return self.service.reconcile()

    def run_once(self) -> RelevanceHostProjectionMaintenanceAttempt:
        """Manually execute at most one durable transition."""

        return self.service.run_once()

    @property
    def snapshot(self) -> RelevanceMaintenanceWorkerSnapshot:
        return self.worker.snapshot


def create_relevance_host_projection_maintenance_runtime(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    database_sessions: DatabaseSessionFactory,
    resolve_embedding_preplan: RelevanceHostProjectionEmbeddingPreplanResolver,
    complete_provider_plan: RelevanceHostProjectionProviderPlanCompleter,
    vault: SecretVault | None = None,
    poll_interval_seconds: float = 5.0,
    max_attempts_per_cycle: int = 4,
) -> RelevanceHostProjectionMaintenanceRuntime:
    """Compose the stable server-owned maintenance service and worker shell."""

    service = RelevanceHostProjectionMaintenanceService(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        database_sessions=database_sessions,
        resolve_embedding_preplan=resolve_embedding_preplan,
        complete_provider_plan=complete_provider_plan,
        vault=vault,
    )

    def reconcile() -> None:
        service.reconcile()

    worker = RelevanceHostProjectionMaintenanceWorker(
        reconcile=reconcile,
        run_once=service.run_once_more_work,
        poll_interval_seconds=poll_interval_seconds,
        max_attempts_per_cycle=max_attempts_per_cycle,
    )
    return RelevanceHostProjectionMaintenanceRuntime(service=service, worker=worker)


__all__ = (
    "RelevanceHostProjectionMaintenanceRuntime",
    "create_relevance_host_projection_maintenance_runtime",
)
