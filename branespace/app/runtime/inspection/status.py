from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from branespace.app.runtime.inspection.storage import read_selected_core_status
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeInspectionResult
from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS
from branespace.kernel.domain.extensions.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.kernel.services.capabilities.catalog import (
    CapabilityCatalog,
    CapabilityDeclarationDirection,
)
from branespace.kernel.services.extensions.plugins.activation import (
    PluginActivationStatus,
    plugin_is_currently_activated,
)
from branespace.kernel.services.extensions.plugins.activation_preflight import (
    PluginActivationPreflightReport,
    build_activation_preflight_report,
)
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)
from branespace.kernel.services.extensions.plugins.settings_schema_catalog import (
    DeclaredPluginSettingsSchemaCatalog,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginDiscovery
from branespace.kernel.services.status.service import StatusService


def local_status_service(
    app_home: Path,
    *,
    plugin_source_roots: Iterable[str | Path] = (),
    runtime_inspection: PluginRuntimeInspectionResult | None = None,
    runtime_inspection_reader: Callable[[], PluginRuntimeInspectionResult] | None = None,
    storage_provider=None,
) -> StatusService:
    return StatusService(
        probes=[
            LocalNodeStatusProbe(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                runtime_inspection=runtime_inspection,
                runtime_inspection_reader=runtime_inspection_reader,
                storage_provider=storage_provider,
            )
        ]
    )


def local_kernel_status(
    app_home: Path,
    *,
    plugin_source_roots: Iterable[str | Path] = (),
    runtime_inspection: PluginRuntimeInspectionResult | None = None,
    runtime_inspection_reader: Callable[[], PluginRuntimeInspectionResult] | None = None,
    storage_provider=None,
) -> KernelStatus:
    return local_status_service(
        app_home,
        plugin_source_roots=plugin_source_roots,
        runtime_inspection=runtime_inspection,
        runtime_inspection_reader=runtime_inspection_reader,
        storage_provider=storage_provider,
    ).status()


class LocalNodeStatusProbe:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path] = (),
        runtime_inspection: PluginRuntimeInspectionResult | None = None,
        runtime_inspection_reader: Callable[[], PluginRuntimeInspectionResult] | None = None,
        storage_provider=None,
    ) -> None:
        self._storage_provider = storage_provider
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_inspection = runtime_inspection
        self._runtime_inspection_reader = runtime_inspection_reader

    def checks(self) -> tuple[StatusCheck, ...]:
        runtime_inspection = (
            self._runtime_inspection_reader()
            if self._runtime_inspection_reader is not None
            else self._runtime_inspection
        )
        stored = read_selected_core_status(self._app_home, storage_provider=self._storage_provider)
        source_discovery = discover_source_plugins(self._plugin_source_roots)
        capability_catalog = CapabilityCatalog.from_manifests(
            record.manifest for record in source_discovery.records
        )
        plugin_contract_catalog = DeclaredPluginContractCatalog.from_manifests(
            record.manifest for record in source_discovery.records
        )
        settings_schema_catalog = DeclaredPluginSettingsSchemaCatalog.from_manifests(
            record.manifest for record in source_discovery.records
        )
        lifecycle_records = stored.lifecycle_records
        lifecycle_error = None if stored.available else "selected storage unavailable"
        activation_statuses = stored.activation_statuses or {}
        activation_error = lifecycle_error
        grant_counts = stored.grant_counts
        permission_grant_error = lifecycle_error
        activation_candidates = discover_activation_manifest_candidates(source_discovery)
        activation_preflight_report = build_activation_preflight_report(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            source_conflicts=source_discovery.conflicts,
        )
        checks = [
            directories_check(self._app_home),
            *selected_storage_checks(stored.available),
            object_store_check(self._app_home),
            source_plugin_manifests_check(source_discovery),
            installed_plugins_check(
                stored.available,
                lifecycle_records,
                lifecycle_error,
            ),
            enabled_plugins_check(
                stored.available,
                lifecycle_records,
                lifecycle_error,
            ),
            bounded_permission_grants_check(
                stored.available,
                grant_counts,
                permission_grant_error,
                stored.grant_count_bounded,
            ),
            activation_preflight_check(
                stored.available,
                lifecycle_error,
                activation_preflight_report,
            ),
            activated_plugins_check(
                lifecycle_records,
                lifecycle_error,
                source_discovery,
                activation_statuses,
                activation_error,
            ),
            runtime_loaded_plugins_check(runtime_inspection),
            declared_capabilities_check(capability_catalog),
            declared_plugin_contracts_check(plugin_contract_catalog),
            declared_settings_schemas_check(settings_schema_catalog),
            active_capability_providers_check(runtime_inspection),
        ]
        return tuple(checks)


def directories_check(app_home: Path) -> StatusCheck:
    missing = [
        relative_dir
        for relative_dir in BRANESPACE_HOME_DIRS
        if not (app_home / relative_dir).is_dir()
    ]
    if missing:
        return StatusCheck(
            name="home directories",
            state=StatusState.FAIL,
            detail=f"missing {', '.join(missing)}",
        )
    return StatusCheck(name="home directories", state=StatusState.PASS, detail="present")


def object_store_check(app_home: Path) -> StatusCheck:
    if not (app_home / "objects").is_dir():
        return StatusCheck(name="object store", state=StatusState.FAIL, detail="directory missing")
    return StatusCheck(name="object store", state=StatusState.PASS, detail="configured")


def source_plugin_manifests_check(discovery: SourcePluginDiscovery) -> StatusCheck:
    error_count = len(discovery.errors)
    conflict_count = len(discovery.conflicts)
    state = StatusState.FAIL if error_count or conflict_count else StatusState.PASS
    return StatusCheck(
        name="source plugin manifests",
        state=state,
        detail=(
            f"{len(discovery.records)} discovered, "
            f"{error_count} invalid, "
            f"{conflict_count} conflicts"
        ),
    )


def installed_plugins_check(
    available: bool,
    lifecycle_records: tuple[PluginLifecycleRecord, ...],
    lifecycle_error: str | None,
) -> StatusCheck:
    if not available:
        return StatusCheck(
            name="installed plugins",
            state=StatusState.FAIL,
            detail="database unavailable",
        )
    if lifecycle_error is not None:
        return StatusCheck(
            name="installed plugins",
            state=StatusState.FAIL,
            detail=f"registry invalid: {lifecycle_error}",
        )
    return StatusCheck(
        name="installed plugins",
        state=StatusState.PASS,
        detail=f"{len(lifecycle_records)} installed",
    )


def enabled_plugins_check(
    available: bool,
    lifecycle_records: tuple[PluginLifecycleRecord, ...],
    lifecycle_error: str | None,
) -> StatusCheck:
    if not available:
        return StatusCheck(
            name="enabled plugins",
            state=StatusState.FAIL,
            detail="database unavailable",
        )
    if lifecycle_error is not None:
        return StatusCheck(
            name="enabled plugins",
            state=StatusState.FAIL,
            detail=f"registry invalid: {lifecycle_error}",
        )
    enabled_count = sum(
        1 for record in lifecycle_records if record.state is PluginLifecycleState.ENABLED
    )
    return StatusCheck(
        name="enabled plugins",
        state=StatusState.PASS,
        detail=f"{enabled_count} enabled",
    )


def permission_grants_check(
    available: bool,
    grant_counts: tuple[int, int],
    grant_error: str | None,
) -> StatusCheck:
    if not available:
        return StatusCheck(
            name="permission grants",
            state=StatusState.FAIL,
            detail="database unavailable",
        )
    if grant_error is not None:
        return StatusCheck(
            name="permission grants",
            state=StatusState.FAIL,
            detail=f"registry invalid: {grant_error}",
        )
    active_count, total_count = grant_counts
    if active_count == total_count:
        return StatusCheck(
            name="permission grants",
            state=StatusState.PASS,
            detail=f"{active_count} active {grant_word(active_count)}",
        )
    return StatusCheck(
        name="permission grants",
        state=StatusState.PASS,
        detail=f"{active_count} active of {total_count} total grants",
    )


def grant_word(count: int) -> str:
    return "grant" if count == 1 else "grants"


def activation_preflight_check(
    available: bool,
    lifecycle_error: str | None,
    report: PluginActivationPreflightReport,
) -> StatusCheck:
    if not available:
        return StatusCheck(
            name="activation preflight",
            state=StatusState.FAIL,
            detail="database unavailable",
        )
    if lifecycle_error is not None:
        return StatusCheck(
            name="activation preflight",
            state=StatusState.FAIL,
            detail=f"registry invalid: {lifecycle_error}",
        )

    detail = f"{report.eligible_count} eligible, {report.blocked_count} blocked"
    state = StatusState.FAIL if report.blocked_count > 0 else StatusState.PASS
    return StatusCheck(
        name="activation preflight",
        state=state,
        detail=detail,
    )


def activation_error_detail(exc: Exception) -> str:
    if isinstance(exc, KeyError):
        return f"registry invalid: missing activation event payload field: {exc.args[0]}"
    detail = str(exc) or exc.__class__.__name__
    return f"registry invalid: {detail}"


def activated_plugins_check(
    lifecycle_records: tuple[PluginLifecycleRecord, ...],
    lifecycle_error: str | None,
    source_discovery: SourcePluginDiscovery,
    activation_statuses: Mapping[str, PluginActivationStatus],
    activation_error: str | None,
) -> StatusCheck:
    if activation_error is not None:
        return StatusCheck(
            name="activated plugins",
            state=StatusState.FAIL,
            detail=activation_error,
        )

    source_by_id = {record.manifest.id: record for record in source_discovery.records}
    if lifecycle_error is None:
        activated_count = sum(
            1
            for record in lifecycle_records
            if (source_record := source_by_id.get(record.plugin_id)) is not None
            and plugin_is_currently_activated(
                lifecycle_record=record,
                manifest_path=source_record.manifest_path,
                manifest=source_record.manifest,
                statuses=activation_statuses,
            )
        )
    else:
        activated_count = 0

    return StatusCheck(
        name="activated plugins",
        state=StatusState.PASS,
        detail=f"{activated_count} activated",
    )


def runtime_loaded_plugins_check(
    runtime_inspection: PluginRuntimeInspectionResult | None,
) -> StatusCheck:
    if runtime_inspection is not None:
        return StatusCheck(
            name="runtime-loaded plugins",
            state=StatusState.PASS,
            detail=(
                f"{runtime_inspection.loaded_plugin_count} loaded, "
                f"{runtime_inspection.skipped_not_activated_count} skipped not activated, "
                f"{runtime_inspection.skipped_no_runtime_entrypoint_count} "
                f"skipped no runtime entrypoint, "
                f"{runtime_inspection.failed_import_count} failed import, "
                f"{runtime_inspection.failed_entrypoint_count} failed entrypoint, "
                f"{runtime_inspection.failed_provider_validation_count} "
                f"failed provider validation"
            ),
        )
    return StatusCheck(
        name="runtime-loaded plugins",
        state=StatusState.PASS,
        detail="0 runtime loaded",
    )


def declared_capabilities_check(catalog: CapabilityCatalog) -> StatusCheck:
    declarations = catalog.declarations()
    provides_count = sum(
        1
        for declaration in declarations
        if declaration.direction is CapabilityDeclarationDirection.PROVIDES
    )
    requires_count = sum(
        1
        for declaration in declarations
        if declaration.direction is CapabilityDeclarationDirection.REQUIRES
    )
    return StatusCheck(
        name="declared capabilities",
        state=StatusState.PASS,
        detail=(
            f"{len(declarations)} declared ({provides_count} provides, {requires_count} requires)"
        ),
    )


def declared_plugin_contracts_check(catalog: DeclaredPluginContractCatalog) -> StatusCheck:
    declarations = catalog.declarations()
    brane_type_count = catalog.count_for_kind(PluginContractKind.BRANE_TYPE)
    relation_type_count = catalog.count_for_kind(PluginContractKind.RELATION_TYPE)
    event_type_count = catalog.count_for_kind(PluginContractKind.EVENT_TYPE)
    projection_count = catalog.count_for_kind(PluginContractKind.PROJECTION)
    stream_count = catalog.count_for_kind(PluginContractKind.STREAM)
    return StatusCheck(
        name="declared plugin contracts",
        state=StatusState.PASS,
        detail=(
            f"{len(declarations)} declared ("
            f"{brane_type_count} {contract_word(brane_type_count, 'brane type')}, "
            f"{relation_type_count} {contract_word(relation_type_count, 'relation type')}, "
            f"{event_type_count} {contract_word(event_type_count, 'event type')}, "
            f"{projection_count} {contract_word(projection_count, 'projection')}, "
            f"{stream_count} {contract_word(stream_count, 'stream')})"
        ),
    )


def contract_word(count: int, singular: str) -> str:
    return singular if count == 1 else f"{singular}s"


def declared_settings_schemas_check(
    catalog: DeclaredPluginSettingsSchemaCatalog,
) -> StatusCheck:
    return StatusCheck(
        name="declared settings schemas",
        state=StatusState.PASS,
        detail=f"{catalog.count()} declared",
    )


def active_capability_providers_check(
    runtime_inspection: PluginRuntimeInspectionResult | None,
) -> StatusCheck:
    if runtime_inspection is not None:
        count = runtime_inspection.active_provider_count
        return StatusCheck(
            name="active capability providers",
            state=StatusState.PASS,
            detail=f"{count} active {provider_word(count)}",
        )
    return StatusCheck(
        name="active capability providers",
        state=StatusState.PASS,
        detail="0 active providers",
    )


def provider_word(count: int) -> str:
    return "provider" if count == 1 else "providers"


def selected_storage_checks(available: bool) -> tuple[StatusCheck, ...]:
    state = StatusState.PASS if available else StatusState.FAIL
    return tuple(
        StatusCheck(
            name=name,
            state=state,
            detail=(
                detail if available else "selected Core storage unavailable; recovery required"
            ),
        )
        for name, detail in (
            ("database", "selected store reachable"),
            ("migrations", "selected schema current"),
            ("event ledger", "selected ledger readable"),
            ("brane registry", "selected graph readable"),
            ("runtime tables", "selected runtime readable"),
        )
    )


def bounded_permission_grants_check(available, counts, error, bounded):
    if bounded and error is None:
        return StatusCheck(
            name="permission grants",
            state=StatusState.WARN,
            detail="grant inventory reaches the bounded status limit",
        )
    return permission_grants_check(available, counts, error)
