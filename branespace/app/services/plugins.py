from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import (
    PluginLifecycleReadError,
    SQLitePluginLifecycleStore,
    read_plugin_lifecycle_records,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.plugins import (
    PluginLifecycleRecord,
    PluginLifecycleState,
    PluginLifecycleValidationError,
)
from branespace.kernel.services.plugins.lifecycle import PluginLifecycleService
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord


@dataclass(frozen=True)
class PluginSourceErrorResult:
    manifest_path: str
    message: str


@dataclass(frozen=True)
class PluginSourceConflictResult:
    canonical_id: str
    manifest_paths: tuple[str, ...]


@dataclass(frozen=True)
class PluginListEntry:
    plugin_id: str
    name: str
    version: str
    source_discovered: bool
    manifest_path: str | None
    installed: bool | None
    lifecycle_state: str | None
    enabled: bool | None
    activated: bool = False
    runtime_loaded: bool = False


@dataclass(frozen=True)
class PluginListResult:
    app_home: Path
    source_roots: tuple[Path, ...]
    source_discovered_count: int
    source_error_count: int
    source_conflict_count: int
    source_errors: tuple[PluginSourceErrorResult, ...]
    source_conflicts: tuple[PluginSourceConflictResult, ...]
    lifecycle_record_count: int
    lifecycle_error: str | None
    entries: tuple[PluginListEntry, ...]


@dataclass(frozen=True)
class PluginInstallResult:
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    already_installed: bool


@dataclass(frozen=True)
class PluginLifecycleChangeResult:
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    changed: bool


class PluginInstallError(RuntimeError):
    """Raised when a plugin cannot be installed through application composition."""


class PluginLifecycleChangeError(RuntimeError):
    """Raised when a plugin lifecycle transition cannot be applied."""


def list_plugins(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> PluginListResult:
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)

    source_by_id = {record.manifest.id: record for record in discovery.records}
    lifecycle_by_id = {record.plugin_id: record for record in lifecycle_records}
    plugin_ids = tuple(sorted(set(source_by_id) | set(lifecycle_by_id)))

    return PluginListResult(
        app_home=app_home,
        source_roots=source_roots,
        source_discovered_count=len(discovery.records),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        source_errors=tuple(
            PluginSourceErrorResult(
                manifest_path=error.manifest_path,
                message=error.message,
            )
            for error in discovery.errors
        ),
        source_conflicts=tuple(
            PluginSourceConflictResult(
                canonical_id=conflict.canonical_id,
                manifest_paths=conflict.manifest_paths,
            )
            for conflict in discovery.conflicts
        ),
        lifecycle_record_count=len(lifecycle_records),
        lifecycle_error=lifecycle_error,
        entries=tuple(
            plugin_list_entry(
                plugin_id=plugin_id,
                source_record=source_by_id.get(plugin_id),
                lifecycle_record=lifecycle_by_id.get(plugin_id),
                lifecycle_unavailable=lifecycle_error is not None,
            )
            for plugin_id in plugin_ids
        ),
    )


def install_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None = None,
) -> PluginInstallResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginInstallError("Branespace home is not initialized; run `branespace init` first.")

    discovery = discover_source_plugins(plugin_source_roots)
    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            already_installed = lifecycle.get(plugin_id) is not None
            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            record = service.install_from_source_catalog(
                plugin_id=plugin_id,
                source_catalog=discovery,
                actor_id=actor_id,
            )
    except PluginLifecycleValidationError as exc:
        raise PluginInstallError(str(exc)) from exc

    return PluginInstallResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        state=record.state.value,
        enabled=record.state is PluginLifecycleState.ENABLED,
        already_installed=already_installed,
    )


def enable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    actor_id: str | None = None,
) -> PluginLifecycleChangeResult:
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.ENABLED,
    )


def disable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    actor_id: str | None = None,
) -> PluginLifecycleChangeResult:
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.DISABLED,
    )


def _change_plugin_lifecycle_state(
    *,
    home: Path | None,
    plugin_id: str,
    actor_id: str | None,
    target_state: PluginLifecycleState,
) -> PluginLifecycleChangeResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PluginLifecycleChangeError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        with closing(connect_database(db_path)) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            before = lifecycle.get(plugin_id)
            service = PluginLifecycleService(
                lifecycle=lifecycle,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            if target_state is PluginLifecycleState.ENABLED:
                record = service.enable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            elif target_state is PluginLifecycleState.DISABLED:
                record = service.disable_plugin(plugin_id=plugin_id, actor_id=actor_id)
            else:
                raise PluginLifecycleChangeError(
                    f"unsupported durable lifecycle target: {target_state.value}."
                )
    except PluginLifecycleValidationError as exc:
        raise PluginLifecycleChangeError(str(exc)) from exc

    return PluginLifecycleChangeResult(
        plugin_id=record.plugin_id,
        name=record.name,
        version=record.version,
        state=record.state.value,
        enabled=record.state is PluginLifecycleState.ENABLED,
        changed=before is not None and before.state is not record.state,
    )


def lifecycle_records_for_home(
    app_home: Path,
) -> tuple[tuple[PluginLifecycleRecord, ...], str | None]:
    db_path = database_path(app_home)
    if not db_path.exists():
        return (), "database missing"
    try:
        return read_plugin_lifecycle_records(db_path), None
    except PluginLifecycleReadError as exc:
        return (), str(exc)


def plugin_list_entry(
    *,
    plugin_id: str,
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
    lifecycle_unavailable: bool,
) -> PluginListEntry:
    if lifecycle_unavailable:
        installed = None
        enabled = None
    elif lifecycle_record is None:
        installed = False
        enabled = False
    else:
        installed = True
        enabled = lifecycle_record.state is PluginLifecycleState.ENABLED

    return PluginListEntry(
        plugin_id=plugin_id,
        name=plugin_name(source_record, lifecycle_record),
        version=plugin_version(source_record, lifecycle_record),
        source_discovered=source_record is not None,
        manifest_path=None if source_record is None else source_record.manifest_path,
        installed=installed,
        lifecycle_state=None if lifecycle_record is None else lifecycle_record.state.value,
        enabled=enabled,
    )


def plugin_name(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.name
    if lifecycle_record is not None:
        return lifecycle_record.name
    return "unknown"


def plugin_version(
    source_record: SourcePluginRecord | None,
    lifecycle_record: PluginLifecycleRecord | None,
) -> str:
    if source_record is not None:
        return source_record.manifest.version
    if lifecycle_record is not None:
        return lifecycle_record.version
    return "unknown"
