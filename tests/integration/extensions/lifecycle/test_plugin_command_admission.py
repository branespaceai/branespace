from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path

from branespace.app.services.plugin_management.lifecycle.commands import (
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState

PLUGIN_ID = "ai.branespace.fixture.provider"
HTTP_ORIGIN = "local.http"


class PluginCommandAdmissionTests(unittest.TestCase):
    def test_plugin_command_constants_are_exported(self) -> None:
        import branespace.app.services.plugin_management.lifecycle as plugins

        self.assertEqual(plugins.PLUGIN_INSTALL_COMMAND, "kernel.plugins.install")
        self.assertEqual(plugins.PLUGIN_ENABLE_COMMAND, "kernel.plugins.enable")
        self.assertEqual(plugins.PLUGIN_DISABLE_COMMAND, "kernel.plugins.disable")
        self.assertEqual(plugins.PLUGIN_ACTIVATE_COMMAND, "kernel.plugins.activate")

    def test_install_denies_http_origin_before_lifecycle_or_event_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )

            with self.assertRaisesRegex(
                PluginInstallError,
                "command kernel.plugins.install is not allowed from origin local.http",
            ):
                install_plugin(
                    home=app_home,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=(plugin_source_root,),
                    command_origin=HTTP_ORIGIN,
                )

            self.assertEqual(lifecycle_records(app_home), ())
            self.assertEqual(event_types(app_home), ())

    def test_enable_denies_http_origin_before_lifecycle_or_event_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.INSTALLED,
            )

            with self.assertRaisesRegex(
                PluginLifecycleChangeError,
                "command kernel.plugins.enable is not allowed from origin local.http",
            ):
                enable_plugin(
                    home=app_home,
                    plugin_id=PLUGIN_ID,
                    command_origin=HTTP_ORIGIN,
                )

            self.assertEqual(
                lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.INSTALLED}
            )
            self.assertEqual(event_types(app_home), ())

    def test_disable_denies_http_origin_before_lifecycle_or_event_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.ENABLED,
            )

            with self.assertRaisesRegex(
                PluginLifecycleChangeError,
                "command kernel.plugins.disable is not allowed from origin local.http",
            ):
                disable_plugin(
                    home=app_home,
                    plugin_id=PLUGIN_ID,
                    command_origin=HTTP_ORIGIN,
                )

            self.assertEqual(lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.ENABLED})
            self.assertEqual(event_types(app_home), ())

    def test_activate_denies_http_origin_before_plugin_migration_database_is_created(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugin-sources"
            manifest_path = write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id=PLUGIN_ID,
                migrations=("migrations/0001_init.sql",),
            )
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                """
                CREATE TABLE plugin_notes (
                    id TEXT PRIMARY KEY,
                    body TEXT NOT NULL
                );
                """,
                encoding="utf-8",
            )
            install_lifecycle_record(
                app_home=app_home,
                source_root=plugin_source_root,
                manifest_path=manifest_path,
                state=PluginLifecycleState.ENABLED,
            )
            plugin_db_path = plugin_database_path(app_home, plugin_id=PLUGIN_ID)

            with self.assertRaisesRegex(
                PluginActivationCommandError,
                "command kernel.plugins.activate is not allowed from origin local.http",
            ):
                activate_plugin(
                    home=app_home,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=(plugin_source_root,),
                    command_origin=HTTP_ORIGIN,
                )

            self.assertFalse(plugin_db_path.exists())
            self.assertEqual(lifecycle_states(app_home), {PLUGIN_ID: PluginLifecycleState.ENABLED})
            self.assertEqual(event_types(app_home), ())


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    migrations: tuple[str, ...] = (),
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": "Fixture Provider",
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {},
                "capabilities": {
                    "provides": [],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": list(migrations),
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )
    return path


def install_lifecycle_record(
    *,
    app_home: Path,
    source_root: Path,
    manifest_path: Path,
    state: PluginLifecycleState,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=PLUGIN_ID,
            name="Fixture Provider",
            version="0.1.0",
            source_root=str(source_root),
            manifest_path=str(manifest_path),
        )
        if state is not PluginLifecycleState.INSTALLED:
            store.update_state(plugin_id=PLUGIN_ID, state=state)


def lifecycle_records(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLitePluginLifecycleStore(connection).list_records()


def lifecycle_states(app_home: Path) -> dict[str, PluginLifecycleState]:
    return {record.plugin_id: record.state for record in lifecycle_records(app_home)}


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
