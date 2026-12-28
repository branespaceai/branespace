from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.views.catalog import (
    list_activated_plugin_view_types,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.plugins.lifecycle import initialized_home

PLUGIN_ID = "ai.example.board"


class PluginViewCatalogTests(unittest.TestCase):
    def test_empty_or_importing_script_fails_activation(self) -> None:
        for script in ("", 'import "https://example.invalid/view.js";\n'):
            with (
                self.subTest(script=script),
                tempfile.TemporaryDirectory() as temp_dir,
                ExitStack() as resources,
            ):
                root = Path(temp_dir)
                app_home = initialized_home(root)
                source_root = root / "plugins"
                _write_plugin(source_root, script=script)

                result = _activate(app_home, source_root)

                self.assertFalse(result.activated)
                self.assertEqual(result.failure_code, "activation_runtime_artifact_phase_failed")
                storage = resources.enter_context(
                    select_core_storage(app_home)
                ).conversation_storage()
                self.assertEqual(
                    list_activated_plugin_view_types(
                        app_home=app_home,
                        plugin_source_roots=(source_root,),
                        storage_provider=storage,
                    ),
                    (),
                )


def _write_plugin(
    source_root: Path,
    *,
    script: str,
    plugin_id: str = PLUGIN_ID,
    directory_name: str = "board",
    name: str = "Example Board",
    view_type_id: str = "example.board.v1",
) -> None:
    plugin_dir = source_root / directory_name
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": plugin_id,
        "name": name,
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {"provides": [], "requires": []},
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "runtime_artifacts": ["view.js"],
        "domain_record_types": [],
        "domain_record_presentations": [],
        "view_types": [
            {
                "view_type_id": view_type_id,
                "title": "Board",
                "description": "A bounded example view.",
                "script_path": "view.js",
                "record_access": [],
            }
        ],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / "view.js").write_text(script, encoding="utf-8")


def _activate(app_home: Path, source_root: Path, *, plugin_id: str = PLUGIN_ID):
    arguments = dict(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    install_plugin(**arguments)
    enable_plugin(**arguments)
    result = activate_plugin(**arguments)
    from branespace.kernel.services.extensions.plugins.activation import (
        ACTIVATION_RECORD_SCHEMA_REQUIRED,
    )

    if result.failure_code != ACTIVATION_RECORD_SCHEMA_REQUIRED:
        return result
    from branespace.app.services.extensions.management.lifecycle.record_preparation import (
        prepare_record_schema_under_maintenance,
    )
    from branespace.bootstrap.storage.runtime import personal_storage_maintenance

    with personal_storage_maintenance(app_home) as custody:
        prepare_record_schema_under_maintenance(
            home=app_home, plugin_id=plugin_id, plugin_source_roots=(source_root,), custody=custody
        )
    return activate_plugin(**arguments)


if __name__ == "__main__":
    unittest.main()
