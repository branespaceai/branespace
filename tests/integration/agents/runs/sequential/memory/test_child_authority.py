from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.services.agents.runs.sequential.memory.preparation.child_authority import (
    SequentialMemoryChildAuthorityUnavailable,
    prepare_sequential_memory_child_authority,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    read_scoped_permission_grant_snapshot,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from tests.support.memory.operations.operation_plan_dependencies import (
    MODEL_EMBED_PROVIDER_ID,
    MODEL_EMBED_PROVIDER_PLUGIN_ID,
    MODEL_ID,
    MODEL_INFER_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    PROVIDER_ONE_PLUGIN_ID,
    RETENTION_MODEL_ID,
    _build_dependency_fixture,
)
from tests.support.memory.operations.operation_plans import _provider_id
from tests.support.models import provider_options
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider


class SequentialMemoryChildAuthorityTests(unittest.TestCase):
    def test_retention_model_rejection_survives_unactivated_source_edit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, call_log = _build_dependency_fixture(
                Path(temporary),
                with_retention_settings=True,
            )
            plugin_dir = fixture.source_root / "provider.options"
            plugin_dir.mkdir()
            manifest_path = plugin_dir / "plugin.json"
            manifest = provider_options._provider_manifest(
                capability_name="model.infer", include_owned_connection=True
            )
            manifest_path.write_text(json.dumps(manifest))
            available_path = Path(temporary) / "available-retention-model"
            available_path.touch()
            query_log = Path(temporary) / "retention-options-queries"
            (plugin_dir / "runtime.py").write_text(
                provider_options._provider_runtime_source(
                    capability_name="model.infer",
                    connection_type_id=provider_options.CONNECTION_TYPE_ID,
                    provider_call_log_path=call_log,
                    resolver_source=f"""from pathlib import Path
def resolve_options(query, context):
    context.require_bound_connection_settings()
    available = Path({str(available_path)!r}).exists()
    with open({str(query_log)!r}, "a") as log:
        log.write(str(available) + "\\n")
    options = []
    if available and query.requested_model_id == "exact-retention-model":
        options.append({{"model_id": query.requested_model_id,
                        "availability": "available", "resolved_target": None}})
    return _envelope(options)
""",
                )
            )
            install_enable_activate_plugin(
                fixture.app_home, provider_options.PROVIDER_PLUGIN_ID, fixture.source_root
            )
            connection = create_connection(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                connection_type_id=provider_options.CONNECTION_TYPE_ID,
                display_name="Exact retention model metadata",
                settings=provider_options._expected_settings(),
                secret_refs={"api_key": "env:FIXTURE_API_KEY"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            set_global_default_connection(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                connection_type_id=provider_options.CONNECTION_TYPE_ID,
                connection_id=connection.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            fixture = replace(
                fixture,
                runtime=load_plugin_runtime_providers(
                    home=fixture.app_home, plugin_source_roots=(fixture.source_root,)
                ),
            )
            current = get_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
            )
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
                settings={
                    "retention_target": {
                        "provider_id": provider_options.PROVIDER_ID,
                        "model_id": "exact-retention-model",
                    },
                    "embedding_target": {
                        "provider_id": MODEL_EMBED_PROVIDER_ID,
                        "model_id": MODEL_ID,
                    },
                },
                expected_revision=current.snapshot.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
            for source_edited in (False, True):
                if source_edited:
                    manifest["name"] += " unactivated edit"
                    manifest_path.write_text(json.dumps(manifest))
                for available in (True, False):
                    with self.subTest(source_edited=source_edited, available=available):
                        if available:
                            available_path.touch()
                        else:
                            available_path.unlink(missing_ok=True)
                        before = query_log.read_text().splitlines()
                        if available:
                            self.assertEqual(
                                _prepare(fixture).requirements[0].model_id,
                                "exact-retention-model",
                            )
                        else:
                            with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                                _prepare(fixture)
                        self.assertEqual(
                            query_log.read_text().splitlines(), [*before, str(available)]
                        )
            before = query_log.read_text()
            available_path.touch()
            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider_options.PROVIDER_PLUGIN_ID,
                plugin_source_roots=(fixture.source_root,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                _prepare(fixture)
            self.assertEqual(query_log.read_text(), before)
            self.assertFalse(call_log.exists())

    def test_canonical_disable_rejects_each_previously_loaded_child_participant(self) -> None:
        for plugin_id in (
            PROVIDER_ONE_PLUGIN_ID,
            MODEL_PROVIDER_PLUGIN_ID,
            MODEL_EMBED_PROVIDER_PLUGIN_ID,
        ):
            with self.subTest(plugin_id=plugin_id), tempfile.TemporaryDirectory() as temporary:
                fixture, _ = _build_dependency_fixture(
                    Path(temporary),
                    with_memory_provider_database=True,
                    with_retention_settings=True,
                )
                _prepare(fixture)
                disable_plugin(
                    home=fixture.app_home,
                    plugin_id=plugin_id,
                    plugin_source_roots=(fixture.source_root,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                    _prepare(fixture)

    def test_current_saved_selectors_are_not_replaced_by_loaded_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )
            self.assertEqual(_prepare(fixture).requirements[0].model_id, RETENTION_MODEL_ID)
            current = get_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
            )
            replace_plugin_settings(
                storage_provider=sqlite_storage_provider(fixture.app_home),
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
                settings={
                    "retention_target": {
                        "provider_id": MODEL_INFER_PROVIDER_ID,
                        "model_id": "retention-v2",
                    },
                    "embedding_target": {
                        "provider_id": MODEL_EMBED_PROVIDER_ID,
                        "model_id": MODEL_ID,
                    },
                },
                expected_revision=current.snapshot.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                runtime_snapshot=fixture.runtime,
            )
            self.assertEqual(_prepare(fixture).requirements[0].model_id, "retention-v2")

    def test_new_loading_rejects_tampered_staged_memory_bytes_before_execution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )
            _prepare(fixture)
            activation = next(
                item
                for item in fixture.runtime.activated_manifest_digests
                if item.plugin_id == PROVIDER_ONE_PLUGIN_ID
            )
            stage = verify_plugin_runtime_artifact_stage(
                app_home=fixture.app_home,
                plugin_id=PROVIDER_ONE_PLUGIN_ID,
                runtime_artifact_revision=activation.runtime_artifact_revision,
            )
            marker = fixture.app_home / "tampered-runtime-executed"
            staged = stage.root_path / "runtime.py"
            original_mode = staged.stat().st_mode & 0o777
            staged.chmod(0o600)
            staged.write_text(f"from pathlib import Path\nPath({str(marker)!r}).touch()\n")
            staged.chmod(original_mode)
            loaded = load_plugin_runtime_providers(
                home=fixture.app_home,
                plugin_source_roots=(fixture.source_root,),
            )
            self.assertFalse(
                any(
                    item.provider_plugin_id == PROVIDER_ONE_PLUGIN_ID
                    for item in loaded.active_capabilities.descriptors()
                )
            )
            self.assertFalse(marker.exists())

    def test_loaded_child_authority_survives_unactivated_source_edits(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )
            expected = _prepare(fixture)
            discovery = fixture.runtime._published_source_discovery
            self.assertIsNotNone(discovery)
            for plugin_id in (
                PROVIDER_ONE_PLUGIN_ID,
                MODEL_PROVIDER_PLUGIN_ID,
                MODEL_EMBED_PROVIDER_PLUGIN_ID,
            ):
                with self.subTest(plugin_id=plugin_id):
                    record = next(
                        item for item in discovery.records if item.manifest.id == plugin_id
                    )
                    manifest_path = Path(record.manifest_path)
                    manifest = json.loads(manifest_path.read_text())
                    manifest["name"] += " unactivated source edit"
                    manifest_path.write_text(json.dumps(manifest))
                    self.assertEqual(_prepare(fixture), expected)
                    legacy = replace(
                        fixture, runtime=replace(fixture.runtime, _publication_metadata=None)
                    )
                    with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                        _prepare(legacy)

    def test_clean_home_derives_exact_settings_children_without_granting_them(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )

            prepared = prepare_sequential_memory_child_authority(
                app_home=fixture.app_home,
                source_roots=(fixture.source_root,),
                runtime_snapshot=fixture.runtime,
                memory_plugin_id=PROVIDER_ONE_PLUGIN_ID,
                memory_recall_provider_id=_provider_id(1, "recall"),
                memory_observe_provider_id=_provider_id(1, "observe"),
                memory_scope_id="fixture.memory.scope.clean_home.v1",
            )
            legacy = replace(fixture, runtime=replace(fixture.runtime, _publication_metadata=None))
            with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                _prepare(legacy)

            self.assertEqual(
                tuple(requirement.kind for requirement in prepared.requirements),
                ("memory_retention", "memory_embedding"),
            )
            self.assertEqual(
                tuple(requirement.caller_plugin_id for requirement in prepared.requirements),
                (PROVIDER_ONE_PLUGIN_ID, PROVIDER_ONE_PLUGIN_ID),
            )
            self.assertEqual(
                tuple(requirement.capability_name for requirement in prepared.requirements),
                ("model.infer", "model.embed"),
            )
            self.assertEqual(
                tuple(requirement.provider_id for requirement in prepared.requirements),
                (MODEL_INFER_PROVIDER_ID, MODEL_EMBED_PROVIDER_ID),
            )
            self.assertEqual(
                tuple(requirement.model_id for requirement in prepared.requirements),
                (RETENTION_MODEL_ID, MODEL_ID),
            )
            records = read_scoped_permission_grant_snapshot(
                database_path(fixture.app_home),
                grants=tuple(
                    ScopedPermissionGrant(
                        caller_plugin_id=requirement.caller_plugin_id,
                        capability_name=requirement.capability_name,
                        risk_class=requirement.risk_class,
                        authority_scope_schema_id=requirement.authority_scope_schema_id,
                        authority_scope_digest=requirement.authority_scope_digest,
                    )
                    for requirement in prepared.requirements
                ),
            )
            self.assertEqual(records, (None, None))

    def test_bound_memory_pair_must_belong_to_the_exact_selected_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            fixture, _ = _build_dependency_fixture(
                Path(temporary),
                with_memory_provider_database=True,
                with_retention_settings=True,
            )

            with self.assertRaises(SequentialMemoryChildAuthorityUnavailable):
                prepare_sequential_memory_child_authority(
                    app_home=fixture.app_home,
                    source_roots=(fixture.source_root,),
                    runtime_snapshot=fixture.runtime,
                    memory_plugin_id="ai.branespace.fixture.other_memory",
                    memory_recall_provider_id=_provider_id(1, "recall"),
                    memory_observe_provider_id=_provider_id(1, "observe"),
                    memory_scope_id="fixture.memory.scope.clean_home.v1",
                )


def _prepare(fixture):
    return prepare_sequential_memory_child_authority(
        app_home=fixture.app_home,
        source_roots=(fixture.source_root,),
        runtime_snapshot=fixture.runtime,
        memory_plugin_id=PROVIDER_ONE_PLUGIN_ID,
        memory_recall_provider_id=_provider_id(1, "recall"),
        memory_observe_provider_id=_provider_id(1, "observe"),
        memory_scope_id="fixture.memory.scope.clean_home.v1",
    )


if __name__ == "__main__":
    unittest.main()
