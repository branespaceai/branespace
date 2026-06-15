from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.plugins import (
    PluginLifecycleState,
    PluginLifecycleValidationError,
)
from branespace.kernel.services.plugins.lifecycle import PluginLifecycleService

from .dtos import PluginInstallResult, PluginLifecycleChangeResult


class PluginInstallError(RuntimeError):
    """Raised when a plugin cannot be installed through application composition."""


class PluginLifecycleChangeError(RuntimeError):
    """Raised when a plugin lifecycle transition cannot be applied."""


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
