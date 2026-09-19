from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.views.catalog import (
    PluginViewAssetNotFound,
    list_activated_plugin_view_types,
    read_activated_plugin_view_asset,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.plugins.lifecycle import initialized_home

PLUGIN_ID = "ai.example.board"


class PluginViewCatalogTests(unittest.TestCase):
    def test_activated_view_catalog_and_exact_asset_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            _write_plugin(source_root, script="globalThis.branespaceView = {};\n")
            result = _activate(app_home, source_root)
            self.assertTrue(result.activated, result.failure_detail)

            views = list_activated_plugin_view_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )

            self.assertEqual(len(views), 1)
            view = views[0]
            self.assertEqual(view.declaring_plugin_id, PLUGIN_ID)
            self.assertEqual(view.record_access, ())
            self.assertEqual(tuple(asset.role for asset in view.assets), ("script",))
            asset = view.assets[0]
            read = read_activated_plugin_view_asset(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                declaring_plugin_id=view.declaring_plugin_id,
                plugin_version=view.plugin_version,
                view_type_id=view.view_type_id,
                declaration_digest=view.declaration_digest,
                manifest_digest=view.manifest_digest,
                activation_lifecycle_revision=view.activation_lifecycle_revision,
                runtime_artifact_revision=view.runtime_artifact_revision,
                asset_role=asset.role,
                path=asset.path,
                size_bytes=asset.size_bytes,
                content_digest=asset.content_digest,
            )
            self.assertEqual(read.content, b"globalThis.branespaceView = {};\n")
            projected = AppPluginViewEndpoint(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            ).read_asset(
                declaring_plugin_id=view.declaring_plugin_id,
                plugin_version=view.plugin_version,
                view_type_id=view.view_type_id,
                declaration_digest=view.declaration_digest,
                manifest_digest=view.manifest_digest,
                activation_lifecycle_revision=view.activation_lifecycle_revision,
                runtime_artifact_revision=view.runtime_artifact_revision,
                asset_role=asset.role,
                path=asset.path,
                size_bytes=asset.size_bytes,
                content_digest=asset.content_digest,
            )
            self.assertEqual(
                base64.b64decode(projected.bytes_base64, validate=True),
                read.content,
            )

            with self.assertRaises(PluginViewAssetNotFound):
                read_activated_plugin_view_asset(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                    declaring_plugin_id=view.declaring_plugin_id,
                    plugin_version=view.plugin_version,
                    view_type_id=view.view_type_id,
                    declaration_digest=view.declaration_digest,
                    manifest_digest=view.manifest_digest,
                    activation_lifecycle_revision=view.activation_lifecycle_revision,
                    runtime_artifact_revision=view.runtime_artifact_revision,
                    asset_role=asset.role,
                    path="../view.js",
                    size_bytes=asset.size_bytes,
                    content_digest=asset.content_digest,
                )

            manifest_path = source_root / "board" / "plugin.json"
            manifest_value = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_value["name"] = "Changed after activation"
            manifest_path.write_text(
                json.dumps(manifest_value, indent=2) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                list_activated_plugin_view_types(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                ),
                (),
            )

    def test_empty_or_importing_script_fails_activation(self) -> None:
        for script in ("", 'import "https://example.invalid/view.js";\n'):
            with self.subTest(script=script), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                app_home = initialized_home(root)
                source_root = root / "plugins"
                _write_plugin(source_root, script=script)

                result = _activate(app_home, source_root)

                self.assertFalse(result.activated)
                self.assertEqual(result.failure_code, "activation_runtime_artifact_phase_failed")
                self.assertEqual(
                    list_activated_plugin_view_types(
                        app_home=app_home,
                        plugin_source_roots=(source_root,),
                    ),
                    (),
                )

    def test_invalid_projection_does_not_hide_unrelated_activated_view(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            _write_plugin(
                source_root,
                script="globalThis.branespaceView = {};\n",
                plugin_id="ai.example.valid_board",
                directory_name="valid",
                name="Valid Board",
                view_type_id="example.valid_board.v1",
            )
            _write_plugin(
                source_root,
                script="globalThis.branespaceView = {};\n",
                plugin_id="ai.example.invalid_board",
                directory_name="invalid",
                name="X" * 129,
                view_type_id="example.invalid_board.v1",
            )
            for plugin_id in ("ai.example.valid_board", "ai.example.invalid_board"):
                result = _activate(app_home, source_root, plugin_id=plugin_id)
                self.assertTrue(result.activated, result.failure_detail)

            views = list_activated_plugin_view_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
            )

            self.assertEqual(
                tuple(view.declaring_plugin_id for view in views), ("ai.example.valid_board",)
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
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    return activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


if __name__ == "__main__":
    unittest.main()
