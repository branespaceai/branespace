from __future__ import annotations

import base64
import json
import shutil
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.server.features.extensions.plugin_views.composition import AppPluginViewEndpoint
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.views.agent_tools import prepare_app_document_tools
from branespace.app.services.extensions.views.catalog import (
    PluginViewAssetNotFound,
    PluginViewCatalogUnavailable,
    activated_plugin_view_type_value,
    list_activated_plugin_view_types,
    read_activated_plugin_view_asset,
)
from branespace.kernel.domain.extensions.domain_records import domain_record_declaration_digest
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference_tools import validate_unified_tool_definitions
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from tests.contract.extensions.catalogs.manifests.test_plugin_view_types_manifest import (
    BOARD_FIXTURE,
    board_contracts,
    contextual_view_type,
    manifest_data,
)
from tests.support.plugins.lifecycle import initialized_home

PLUGIN_ID = "ai.example.board"


class PluginViewCatalogTests(unittest.TestCase):
    def test_view_only_entrypoint_exception_excludes_unrelated_capability_packages(self):
        from branespace.kernel.domain.extensions.plugins import PluginManifestValidationError

        with tempfile.TemporaryDirectory() as temporary:
            sources = Path(temporary)
            _write_plugin(sources, script="window.board = true;")
            data = json.loads((sources / "board/plugin.json").read_text())
            data["view_types"][0].update(
                bridge_version=6,
                agent_access={"describe": "board.inspect.v1", "propose": "board.preview.v1"},
            )
            extra = json.loads(
                json.dumps(board_contracts()[0]).replace("board.inspect", "board.extra")
            )
            data["capabilities"]["contracts"] = [*board_contracts(), extra]
            with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints"):
                PluginManifest.from_mapping(data)

    def test_frontend_only_board_advertises_its_own_agent_contracts(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            root = Path(temporary)
            home, sources = initialized_home(root), root / "plugins"
            shutil.copytree(BOARD_FIXTURE, sources / "board")
            access = {"describe": "board.inspect.v1", "propose": "board.preview.v1"}
            activation = _activate(home, sources)
            self.assertTrue(activation.activated, activation.failure_detail)
            storage = resources.enter_context(select_core_storage(home)).conversation_storage()
            (admitted,) = list_activated_plugin_view_types(
                app_home=home,
                plugin_source_roots=(sources,),
                storage_provider=storage,
            )
            value = activated_plugin_view_type_value(admitted)
            self.assertEqual((value["bridge_version"], value["agent_access"]), (6, access))
            coordinate = {
                field: value[field]
                for field in (
                    "declaring_plugin_id",
                    "plugin_version",
                    "view_type_id",
                    "declaration_digest",
                    "manifest_digest",
                    "activation_lifecycle_revision",
                    "runtime_artifact_revision",
                )
            }

            def prepare(selected):
                return prepare_app_document_tools(
                    app_home=home,
                    plugin_source_roots=(sources,),
                    storage_provider=storage,
                    coordinate=selected,
                )

            inspect, preview = prepare(coordinate)
            definitions = validate_unified_tool_definitions(
                [
                    inspect.model_definition("tool_0002").payload,
                    preview.model_definition("tool_0003").payload,
                ]
            )
            self.assertEqual(
                [tool["public_name"] for tool in definitions], ["app.describe", "app.propose"]
            )
            self.assertNotEqual(inspect.contract_digest, preview.contract_digest)
            self.assertEqual(
                inspect.request.parse_arguments('{"page":"selection"}')["page"], "selection"
            )
            self.assertEqual(
                preview.response.parse_arguments('{"status":"previewed"}')["status"], "previewed"
            )
            with self.assertRaises(AgentToolContractValidationError):
                preview.request.parse_arguments('{"change":"x","save":true}')
            with self.assertRaises(AgentToolContractValidationError):
                inspect.response.parse_arguments('{"cards":[],"cards":["two"]}')
            with self.assertRaises(PluginViewCatalogUnavailable):
                prepare(coordinate | {"activation_lifecycle_revision": 0})

    def test_v5_catalog_and_named_binary_resources_retain_exact_release_custody(self):
        with tempfile.TemporaryDirectory() as temporary, ExitStack() as resources:
            root = Path(temporary)
            home = initialized_home(root)
            sources = root / "plugins"
            _write_plugin(sources, script="globalThis.editor = true;")
            manifest_path = sources / "board/plugin.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["runtime_artifacts"] += ["mesh.bin", "compute.js"]
            manifest["view_types"][0].update(
                bridge_version=5,
                file_access=["save", "open"],
                worker_access=True,
                resources=[
                    {"resource_id": "mesh", "path": "mesh.bin", "kind": "data"},
                    {"resource_id": "compute", "path": "compute.js", "kind": "worker"},
                ],
            )
            manifest_path.write_text(json.dumps(manifest))
            (sources / "board/mesh.bin").write_bytes(b"\xff\x00\x80")
            (sources / "board/compute.js").write_text("onmessage = () => postMessage(42);")
            activation = _activate(home, sources)
            self.assertTrue(activation.activated, activation.failure_detail)
            storage = resources.enter_context(select_core_storage(home)).conversation_storage()
            endpoint = AppPluginViewEndpoint(
                app_home=home,
                plugin_source_roots=(sources,),
                storage_provider=storage,
            )
            (view,) = endpoint.list_view_types().view_types
            self.assertEqual(view["file_access"], ["open", "save"])
            self.assertTrue(view["worker_access"])
            self.assertNotIn("resource_id", view["assets"][0])
            asset = next(item for item in view["assets"] if item.get("resource_id") == "mesh")
            coordinate = {
                key: view[key]
                for key in (
                    "declaring_plugin_id",
                    "plugin_version",
                    "view_type_id",
                    "declaration_digest",
                    "manifest_digest",
                    "activation_lifecycle_revision",
                    "runtime_artifact_revision",
                )
            }
            coordinate.update(
                {
                    "asset_role": asset["role"],
                    **{key: value for key, value in asset.items() if key != "role"},
                }
            )
            result = endpoint.read_asset(**coordinate)
            self.assertEqual(result.resource_id, "mesh")
            self.assertEqual(base64.b64decode(result.bytes_base64), b"\xff\x00\x80")
            for change in (
                {"resource_id": "compute"},
                {"resource_id": None},
                {"asset_role": "worker"},
                {"content_digest": "sha256:" + "0" * 64},
            ):
                with self.subTest(change=change), self.assertRaises(PluginViewAssetNotFound):
                    read_activated_plugin_view_asset(
                        app_home=home,
                        plugin_source_roots=(sources,),
                        storage_provider=storage,
                        **(coordinate | change),
                    )
            manifest["view_types"][0]["file_access"] = ["open"]
            manifest_path.write_text(json.dumps(manifest))
            self.assertEqual(endpoint.list_view_types().view_types, ())

    def test_contextual_catalog_binds_subject_to_current_record_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, ExitStack() as resources:
            root = Path(temp_dir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            plugin_dir = source_root / "contextual"
            (plugin_dir / "web").mkdir(parents=True)
            declaration = contextual_view_type()
            declaration.pop("style_path")
            data = manifest_data(
                view_types=[declaration], presentations=[], runtime_artifacts=["web/entries.js"]
            )
            (plugin_dir / "plugin.json").write_text(json.dumps(data), encoding="utf-8")
            (plugin_dir / "web" / "entries.js").write_text(
                "globalThis.contextualFixture = {};\n", encoding="utf-8"
            )
            result = _activate(app_home, source_root, plugin_id=data["id"])
            self.assertTrue(result.activated, result.failure_detail)

            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            (view,) = list_activated_plugin_view_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                storage_provider=storage,
            )
            (subject,) = view.subject_access
            manifest = PluginManifest.from_source_mapping(data)
            expected_digest = domain_record_declaration_digest(
                data["id"], manifest.domain_record_types[0]
            )
            self.assertEqual(subject.kind, "domain_record")
            self.assertEqual(subject.record_type_id, "fixture.entry.v1")
            self.assertEqual(subject.declaration_digest, expected_digest)
            value = activated_plugin_view_type_value(view)
            self.assertEqual(value["bridge_version"], 3)
            self.assertEqual(value["placement"], "contextual")
            self.assertEqual(value["operation_access"], [])
            self.assertEqual(
                value["subject_access"],
                [
                    {
                        "kind": "domain_record",
                        "record_type_id": "fixture.entry.v1",
                        "declaration_digest": expected_digest,
                    }
                ],
            )

    def test_activated_view_catalog_and_exact_asset_read(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, ExitStack() as resources:
            root = Path(temp_dir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            _write_plugin(source_root, script="globalThis.branespaceView = {};\n")
            result = _activate(app_home, source_root)
            self.assertTrue(result.activated, result.failure_detail)

            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            views = list_activated_plugin_view_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                storage_provider=storage,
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
                storage_provider=storage,
            )
            self.assertEqual(read.content, b"globalThis.branespaceView = {};\n")
            projected = AppPluginViewEndpoint(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                storage_provider=storage,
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
                    storage_provider=storage,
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
                    storage_provider=storage,
                ),
                (),
            )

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

    def test_invalid_projection_does_not_hide_unrelated_activated_view(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir, ExitStack() as resources:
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

            storage = resources.enter_context(select_core_storage(app_home)).conversation_storage()
            views = list_activated_plugin_view_types(
                app_home=app_home,
                plugin_source_roots=(source_root,),
                storage_provider=storage,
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
    arguments = dict(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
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
