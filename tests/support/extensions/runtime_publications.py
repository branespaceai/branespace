"""Two installed plugins with independently observable activation and source history."""

from __future__ import annotations

import asyncio
import json
import tempfile
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted import mounted_currentness as currentness
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from tests.support.extensions.runtime_loading import (
    install_enabled,
    load_manifest,
    write_manifest,
    write_runtime_module,
)

SELECTED_PLUGIN = "fixture.selected"
OTHER_PLUGIN = "fixture.other"


class RuntimePublicationFixture:
    @classmethod
    def setUpClass(cls):
        # Migration coverage belongs to the database tests. Each scenario gets
        # a separate initialized database without replaying every migration.
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / "template")
            initialize_selected_core(home)
            cls._blank_database = database_path(home).read_bytes()
            cls._blank_bindings = {
                path.name: path.read_bytes() for path in (home / "config").iterdir()
            }

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(root / "home")
        self.roots = (root / "plugins",)
        database_path(self.home).write_bytes(self._blank_database)
        for name, content in self._blank_bindings.items():
            target = self.home / "config" / name
            target.write_bytes(content)
            target.chmod(0o600)
        self.paths = {}
        self.stages = {}
        for plugin_id in (SELECTED_PLUGIN, OTHER_PLUGIN):
            directory = self.roots[0] / plugin_id
            write_runtime_module(
                directory,
                "runtime",
                "def register(context):\n"
                f"    context.provide_capability(provider_id='{plugin_id}.provider', "
                "capability_name='fixture.call', risk_class='low')\n",
            )
            path = write_manifest(
                directory / "plugin.json",
                plugin_id=plugin_id,
                entrypoint="runtime:register",
                provides=("fixture.call",),
            )
            value = json.loads(path.read_text())
            value["runtime_artifacts"] = ["runtime.py"]
            value["settings_schema"] = {"type": "object", "properties": {"mode": {"enum": ["one"]}}}
            path.write_text(json.dumps(value))
            stage = stage_plugin_runtime_artifacts(
                app_home=self.home,
                plugin_id=plugin_id,
                source_root=directory,
                artifact_paths=("runtime.py",),
            )
            with closing(connect_database(database_path(self.home))) as connection:
                install_enabled(SQLitePluginLifecycleStore(connection), path)
                manifest = load_manifest(path)
                SQLiteEventStore(connection).append(
                    event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                    actor_id=None,
                    source=PLUGIN_EVENT_SOURCE,
                    payload={
                        "plugin_id": plugin_id,
                        "name": manifest.name,
                        "version": manifest.version,
                        "manifest_path": str(path),
                        "manifest_digest": manifest_contract_digest(manifest),
                        "runtime_artifact_revision": stage.runtime_artifact_revision,
                    },
                )
            self.paths[plugin_id] = path
            self.stages[plugin_id] = stage
        self.mounted = load_and_mount_plugin_runtime(home=self.home, plugin_source_roots=self.roots)
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.loading = self.mounted.loading_result
        self.assertEqual(
            tuple(item.state for item in self.loading.plugin_results),
            (PluginRuntimeLoadState.LOADED,) * 2,
        )

    def load_generation(self, *, included_plugin_ids=None):
        publication = self.loading._publication_metadata
        return load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=self.roots,
            included_plugin_ids=included_plugin_ids,
            storage_provider=publication.storage_provider,
            native_stats_repository=publication.native_stats_repository,
            memory_native_vector_layouts=publication.memory_native_vector_layouts,
            expected_history=publication.history,
        )

    def mount(self, loading):
        mounted = mount_plugin_runtime(
            home=self.home, loading_result=loading, source_roots=self.roots
        )
        self.addCleanup(lambda: asyncio.run(mounted.stop()))
        return mounted

    def inspect(self, *, mounted=None, strict=False):
        return currentness._require_mounted_runtime_current(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=mounted or self.mounted,
            selected_plugin_ids=(SELECTED_PLUGIN,),
            require_unchanged_activation_namespace=strict,
        )

    def disable(self, plugin_id):
        return disable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.roots,
        )

    def enable(self, plugin_id):
        return enable_plugin(
            home=self.home,
            plugin_id=plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.roots,
        )
