"""Catalog snapshots against actual staged, activated and mounted fixture plugins."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.agents.tools.preparation import options as tool_options
from branespace.app.services.agents.tools.preparation.options import (
    FunctionToolOptionsCatalog,
    FunctionToolOptionsConflict,
    FunctionToolOptionsUnavailable,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    disable_plugin,
    enable_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CONTRACT_DIGEST
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
    MODEL_INFER_TOOLS_CONTRACT_DIGEST,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import (
    ORIGIN,
    PRESET,
    TIME,
    document,
)
from tests.integration.extensions.runtime_agents.test_function_tool_contributions import (
    PROJECTION,
    PROVIDER,
    PROVIDER_PLUGIN,
    STEWARD,
    declaration,
    manifest_data,
    provider_declarations,
)
from tests.support.extensions.contract_sidecars import base_manifest_data, install_and_activate
from tools.repository.repository_paths import REPOSITORY_ROOT

MODEL_PLUGIN = "ai.branespace.fixture.tool_model"
MODEL_PROVIDER = MODEL_PLUGIN + ".default"
MODEL_ID = "fixture.tools"
QUERY = {
    "model_provider_id": MODEL_PROVIDER,
    "model_id": MODEL_ID,
    "model_contract_id": "model.infer.tools.v1",
}


def _install(root, home, plugin_id, manifest, source, *, extra_files=None):
    folder = root / plugin_id
    folder.mkdir(parents=True)
    (folder / "runtime.py").write_text(source)
    for name, content in (extra_files or {}).items():
        (folder / name).write_text(content)
    path = folder / "plugin.json"
    path.write_text(json.dumps(manifest))
    stage = stage_plugin_runtime_artifacts(
        app_home=home,
        plugin_id=plugin_id,
        source_root=folder,
        artifact_paths=("runtime.py", *(extra_files or {})),
    )
    install_and_activate(
        app_home=home,
        source_root=root,
        manifest_path=path,
        manifest=PluginManifest.from_mapping(manifest),
        runtime_artifact_revision=stage.runtime_artifact_revision,
    )


class FunctionToolOptionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name).resolve()
        self.home = ensure_home(self.directory / "home")
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        initialize_selected_core(self.home)
        self.root = self.directory / "plugins"
        shutil.copytree(REPOSITORY_ROOT / "plugins" / "core.models", self.root / "core.models")
        family, policy, projection = provider_declarations()
        tool_handler_source = getattr(
            self,
            "tool_handler_source",
            (
                "def handle(request):\n"
                '    raise AssertionError("Catalogs must never invoke a tool.")'
            ),
        )
        _install(
            self.root,
            self.home,
            STEWARD,
            manifest_data(STEWARD, steward=True),
            f"""
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
def register(context):
    context.declare_agent_tool_contract(family=AgentToolContractFamily.from_declaration(
        {declaration()!r}, steward_plugin_id={STEWARD!r}))
""",
        )
        _install(
            self.root,
            self.home,
            PROVIDER_PLUGIN,
            manifest_data(PROVIDER_PLUGIN),
            f"""
{tool_handler_source}
def register(context):
    context.provide_capability(provider_id={PROVIDER!r}, capability_name="document.read",
        risk_class="low", handler=handle)
    context.declare_provider_contract(provider_id={PROVIDER!r}, steward_plugin_id={STEWARD!r},
        contract_id="document.read.v1", contract_digest={family.policy.payload["contract_digest"]!r})
    context.declare_agent_tool_policy(declaration={policy!r})
    context.declare_agent_tool_projection(declaration={projection!r})
    context.declare_agent_tool_projection(declaration={dict(projection, projection_id=PROJECTION + "_second")!r})
""",
        )
        refs = [
            {
                "steward_plugin_id": "ai.branespace.core.models",
                "contract_id": contract_id,
                "contract_digest": digest,
            }
            for contract_id, digest in (
                ("model.infer.v1", MODEL_INFER_CONTRACT_DIGEST),
                ("model.infer.tools.v1", MODEL_INFER_TOOLS_CONTRACT_DIGEST),
                ("model.infer.contextual_tools.v1", MODEL_INFER_CONTEXTUAL_TOOLS_CONTRACT_DIGEST),
                (
                    "model.infer.contextual_tools.v2",
                    MODEL_INFER_CONTEXTUAL_TOOLS_V2_CONTRACT_DIGEST,
                ),
                (
                    "model.infer.contextual_tools.v3",
                    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_DIGEST,
                ),
                (
                    "model.infer.contextual_tools.v4",
                    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_DIGEST,
                ),
            )
        ]
        model_manifest = base_manifest_data(
            plugin_id=MODEL_PLUGIN,
            plugin_type="model_provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {"name": "model.infer", "risk_class": "high", "contract_references": refs}
                ],
                "requires": [],
            },
        )
        model_manifest["runtime_artifacts"] = ["runtime.py"]
        self.unavailable = self.directory / "model-unavailable"
        model_handler_source = getattr(
            self,
            "model_handler_source",
            (
                "def handle(request, context):\n"
                '    raise AssertionError("Catalogs must never invoke a model.")'
            ),
        )
        _install(
            self.root,
            self.home,
            MODEL_PLUGIN,
            model_manifest,
            f"""
from pathlib import Path
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import ModelToolContractCompatibility
{model_handler_source}
def options(query, context):
    return {{"schema_id": "model.provider_options.v1", "provider_id": {MODEL_PROVIDER!r},
        "capability_name": "model.infer", "options": [{{"model_id": {MODEL_ID!r},
        "availability": "unavailable" if Path({str(self.unavailable)!r}).exists() else "available",
        "resolved_target": None}}]}}
def register(context):
    context.provide_capability(provider_id={MODEL_PROVIDER!r}, capability_name="model.infer",
        risk_class="high", handler=handle)
    for reference in {refs!r}:
        context.declare_provider_contract(provider_id={MODEL_PROVIDER!r}, **reference)
    context.declare_model_inference_authority(provider_id={MODEL_PROVIDER!r}, provider_class="deterministic_test",
        data_egress_class="none", connection_type_id=None)
    context.declare_model_provider_options(provider_id={MODEL_PROVIDER!r}, resolver=options)
    for reference in {refs[1:]!r}:
        context.declare_model_tool_contract_compatibility(facet=ModelToolContractCompatibility({{
            "schema_id": "model.infer.tool_contract_compatibility.v1", "schema_version": 1,
            "provider_id": {MODEL_PROVIDER!r}, "model_id": {MODEL_ID!r},
            "contract_steward_plugin_id": reference["steward_plugin_id"],
            "contract_id": reference["contract_id"], "contract_digest": reference["contract_digest"]}}))
""",
        )
        runtime = load_plugin_runtime_providers(home=self.home, plugin_source_roots=(self.root,))
        self.assertEqual(
            {
                item.plugin_id: item.state
                for item in runtime.plugin_results
                if item.plugin_id != "ai.branespace.core.models"
            },
            {STEWARD: "loaded", PROVIDER_PLUGIN: "loaded", MODEL_PLUGIN: "loaded"},
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=(self.root,), loading_result=runtime
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.now = 100.0
        self.catalog = FunctionToolOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now,
        )
        self.addCleanup(self.catalog.close)

    def test_missing_connection_contents_fail_before_runtime_loading(self):
        from threading import RLock
        from unittest.mock import Mock

        from branespace.app.services.agents.tools.preparation.options import (
            FunctionToolConnectionOptionsUnavailable,
        )
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
        )

        remote = object.__new__(RemoteCatalogDiscovery)
        remote._lock, remote._observations = RLock(), {}
        remote._expire = Mock()
        self.catalog._remote_catalog = remote
        with (
            patch(
                "branespace.app.services.agents.tools.preparation.options.load_plugin_runtime_providers",
                side_effect=AssertionError("expired contents must fail first"),
            ) as load,
            self.assertRaises(FunctionToolConnectionOptionsUnavailable),
        ):
            self.catalog.issue(
                **QUERY, remote_catalog_operation_ids=("11111111-1111-4111-8111-111111111111",)
            )
        load.assert_not_called()
        remote._expire.assert_called_once()

        # Presence is not approval: a surviving transient entry must still pass
        # the ordinary binding/currentness check after runtime preparation.
        identity = "11111111-1111-4111-8111-111111111111"
        remote._observations[identity] = object()
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscoveryUnavailable,
        )

        with (
            patch(
                "branespace.app.services.agents.tools.preparation.options.remote_catalog_binding_choices",
                side_effect=RemoteCatalogDiscoveryUnavailable(
                    "remote_catalog_observation_unavailable"
                ),
            ) as current,
            self.assertRaises(FunctionToolConnectionOptionsUnavailable),
        ):
            self.catalog.issue(**QUERY, remote_catalog_operation_ids=(identity,))
        current.assert_called_once()

    def resolve(self, snapshot, ids, **values):
        return self.catalog.resolve(
            tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
            binding_ids=ids,
            **(QUERY | values),
        )

    def test_real_catalog_resolves_explicit_order_and_persists_exact_bindings_without_effects(self):
        with closing(connect_database(database_path(self.home))) as connection:
            events = SQLiteEventStore(connection)
            before = events.list_events()
            snapshot = self.catalog.issue(**QUERY)
            self.assertEqual(len(snapshot.options), 2)
            selected = self.resolve(
                snapshot, [item.binding_id for item in reversed(snapshot.options)]
            )
            self.assertEqual(
                [item.payload["projection_id"] for item in selected.bindings],
                [PROJECTION + "_second", PROJECTION],
            )
            self.assertEqual(
                [item.definition.payload["tool_alias"] for item in selected.bindings],
                ["tool_0001", "tool_0002"],
            )
            self.assertEqual(events.list_events(), before)
            store = SQLiteSequentialAgentRunCompositionPresetStore(connection)
            service = SequentialAgentRunCompositionPresetService(
                presets=store, events=events, transactions=SQLiteUnitOfWork(connection)
            )
            record = service.create(
                preset_id=PRESET,
                document=replace(
                    document(),
                    model_provider_id=MODEL_PROVIDER,
                    model_provider_plugin_id=MODEL_PLUGIN,
                    model_id=MODEL_ID,
                    function_tool_bindings=selected,
                ),
                timestamp=TIME,
                **ORIGIN,
            ).record
            self.assertEqual(store.get(PRESET), record)
            self.assertEqual(len(events.list_events()), len(before) + 1)

    def test_editor_comparisons_preserve_freshness_and_order_but_detect_definition_and_account_changes(
        self,
    ):
        from branespace.app.services.agents.tools.preparation.selection import (
            tool_selection_metadata,
        )

        first = self.catalog.issue(**QUERY)
        selected = self.resolve(first, [item.binding_id for item in reversed(first.options)])
        refreshed = self.catalog.issue(**QUERY)
        self.assertNotEqual(first.tool_options_snapshot_id, refreshed.tool_options_snapshot_id)
        for saved in selected.bindings:
            current = next(
                item
                for item in refreshed.options
                if item.projection_id == saved.payload["projection_id"]
            )
            metadata = tool_selection_metadata(saved.payload)
            self.assertNotEqual(saved.payload["binding_id"], current.binding_id)
            self.assertEqual(
                metadata,
                {
                    "selection_key": current.selection_key,
                    "review_digest": current.review_digest,
                    "tool_scope_digest": current.tool_scope_digest,
                },
            )
        value = dict(selected.bindings[0].payload)
        original = tool_selection_metadata(value)
        for field, changed in (
            ("public_description", "Changed behavior"),
            ("arguments_schema_digest", "sha256:" + "b" * 64),
            ("runtime_artifact_revision", "sha256:" + "b" * 64),
            ("authorization_binding_digest", "sha256:" + "b" * 64),
            ("model_tool_compatibility_digest", "sha256:" + "b" * 64),
            ("model_options_observation_digest", "sha256:" + "b" * 64),
            ("effective_policy", {**value["effective_policy"], "risk_floor": "critical"}),
        ):
            with self.subTest(field=field):
                metadata = tool_selection_metadata({**value, field: changed})
                self.assertEqual(metadata["selection_key"], original["selection_key"])
                self.assertNotEqual(metadata["review_digest"], original["review_digest"])
                self.assertEqual(
                    metadata["tool_scope_digest"] == original["tool_scope_digest"],
                    field
                    in {"model_tool_compatibility_digest", "model_options_observation_digest"},
                )
        other_account = tool_selection_metadata(
            {**value, "connection_binding_digest": "sha256:" + "c" * 64}
        )
        self.assertNotEqual(other_account["selection_key"], original["selection_key"])
        self.assertNotEqual(other_account["review_digest"], original["review_digest"])

    def test_empty_selection_unknown_ids_duplicates_and_model_or_profile_mismatch(self):
        snapshot = self.catalog.issue(**QUERY)
        self.assertEqual(self.resolve(snapshot, []).bindings, ())
        identity = snapshot.options[0].binding_id
        for ids, changes in (
            ([identity, identity], {}),
            (["00000000-0000-4000-8000-000000000000"], {}),
            ([identity], {"model_id": "different"}),
            ([identity], {"preset_id": PRESET, "preset_revision": "rev_" + "a" * 32}),
            ([identity], {"model_contract_id": "model.infer.contextual_tools.v1"}),
        ):
            with self.subTest(changes=changes), self.assertRaises(FunctionToolOptionsConflict):
                self.resolve(snapshot, ids, **changes)

    def test_review_previews_do_not_consume_editor_capacity_or_authorize_a_save(self):
        with patch("branespace.app.services.agents.tools.preparation.options.MAX_SNAPSHOTS", 1):
            current = self.catalog.issue(**QUERY)
            preview = self.catalog.issue(**QUERY, preview_only=True)
            self.assertEqual(preview.model_scope_digest, current.model_scope_digest)
            self.assertEqual(preview.options[0].review_digest, current.options[0].review_digest)
            with self.assertRaises(FunctionToolOptionsConflict):
                self.resolve(preview, [preview.options[0].binding_id])
            self.assertEqual(self.resolve(current, []).bindings, ())
            self.catalog.discard(current.tool_options_snapshot_id)
            self.catalog.issue(**QUERY)

    def test_snapshot_expiry_capacity_close_and_cross_catalog_ids_fail_closed(self):
        snapshot = self.catalog.issue(**QUERY)
        other = FunctionToolOptionsCatalog(
            home=self.home,
            plugin_source_roots=(self.root,),
            mounted_runtime=self.mounted,
        )
        self.addCleanup(other.close)
        with self.assertRaises(FunctionToolOptionsConflict):
            other.resolve(
                tool_options_snapshot_id=snapshot.tool_options_snapshot_id, binding_ids=[], **QUERY
            )
        with (
            patch("branespace.app.services.agents.tools.preparation.options.MAX_SNAPSHOTS", 1),
            self.assertRaisesRegex(FunctionToolOptionsUnavailable, "capacity"),
        ):
            self.catalog.issue(**QUERY)
        self.now += 60
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [])
        replacement = self.catalog.issue(**QUERY)
        self.assertNotEqual(snapshot.tool_options_snapshot_id, replacement.tool_options_snapshot_id)
        self.catalog.close()
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.resolve(replacement, [])

    def test_model_unavailability_and_unclaimed_model_cannot_resolve_a_snapshot(self):
        snapshot = self.catalog.issue(**QUERY)
        self.unavailable.touch()
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.resolve(snapshot, [snapshot.options[0].binding_id])
        self.unavailable.unlink()
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [])
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.catalog.issue(**(QUERY | {"model_id": "fixture.tools.guessed"}))

    def test_disabled_provider_invalidates_the_whole_snapshot_including_empty_selection(self):
        snapshot = self.catalog.issue(**QUERY)
        disable_plugin(
            home=self.home, plugin_source_roots=(self.root,), plugin_id=PROVIDER_PLUGIN, **ORIGIN
        )
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.resolve(snapshot, [])
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [])

    def test_source_edits_retain_the_loaded_release_but_stopped_runtime_blocks_selection(self):
        snapshot = self.catalog.issue(**QUERY)
        path = self.root / PROVIDER_PLUGIN / "plugin.json"
        original = path.read_text()
        raw = json.loads(original)
        raw["name"] = "Changed source"
        path.write_text(json.dumps(raw))
        selected = self.resolve(snapshot, [snapshot.options[0].binding_id])
        self.assertEqual(
            selected.bindings[0].payload["public_name"], snapshot.options[0].public_name
        )
        path.write_text(original)
        replacement = self.catalog.issue(**QUERY)
        asyncio.run(self.mounted.stop())
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.resolve(replacement, [])

    def test_options_and_save_use_the_published_release_without_registration_or_source_scan(self):
        with (
            patch.object(
                tool_options,
                "load_plugin_runtime_providers",
                side_effect=AssertionError(
                    "A profile metadata check must not execute plugin registration."
                ),
            ),
            patch.object(
                tool_options,
                "discover_source_plugins",
                side_effect=AssertionError(
                    "A published release must not be reconstructed from mutable sources."
                ),
            ),
            patch.object(
                tool_options, "_typed_bindings", wraps=tool_options._typed_bindings
            ) as typed,
        ):
            snapshot = self.catalog.issue(**QUERY)
            selected = self.resolve(snapshot, [item.binding_id for item in snapshot.options])
        self.assertEqual(len(selected.bindings), 2)
        # Each observation still validates current bindings, exactly once.
        self.assertEqual(typed.call_count, 2)

    def test_lifecycle_change_during_options_read_and_change_back_do_not_publish_a_snapshot(self):
        resolve = tool_options.resolve_model_provider_option

        def change_after_model_read(**query):
            result = resolve(**query)
            for command in (disable_plugin, enable_plugin):
                command(
                    home=self.home,
                    plugin_source_roots=(self.root,),
                    plugin_id=PROVIDER_PLUGIN,
                    **ORIGIN,
                )
            return result

        with (
            patch.object(tool_options, "resolve_model_provider_option", change_after_model_read),
            self.assertRaises(FunctionToolOptionsUnavailable),
        ):
            self.catalog.issue(**QUERY)
        self.assertEqual(self.catalog._snapshots, {})
        with self.assertRaises(FunctionToolOptionsUnavailable):
            self.catalog.issue(**QUERY)

    def test_unreadable_publication_changes_cannot_reuse_or_reload_positive_choices(self):
        snapshot = self.catalog.issue(**QUERY)
        reader = self.mounted._published_currentness.reader
        with (
            patch.object(type(reader), "read", side_effect=ProfilePreparationChangesUnavailable),
            patch.object(tool_options, "load_plugin_runtime_providers") as reload,
            self.assertRaises(FunctionToolOptionsUnavailable),
        ):
            self.resolve(snapshot, [snapshot.options[0].binding_id])
        reload.assert_not_called()
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [snapshot.options[0].binding_id])

    def test_unknown_binding_rejection_does_not_invoke_an_options_resolver(self):
        snapshot = self.catalog.issue(**QUERY)
        with (
            patch(
                "branespace.app.services.agents.tools.preparation.options.resolve_model_provider_option",
                side_effect=AssertionError("invalid choices must reject before provider work"),
            ),
            self.assertRaises(FunctionToolOptionsConflict),
        ):
            self.resolve(snapshot, ["00000000-0000-4000-8000-000000000000"])

    def test_runtime_replacement_invalidates_even_identical_public_options(self):
        snapshot = self.catalog.issue(**QUERY)
        current = self.mounted.loading_result
        candidate = load_plugin_runtime_providers(
            home=self.home,
            plugin_source_roots=(self.root,),
            storage_provider=current._publication_metadata.storage_provider,
        )
        self.assertTrue(
            self.mounted._publish_bounded_onboarding_expansion(
                expected_loading_result=current,
                candidate_loading_result=candidate,
            )
        )
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(snapshot, [snapshot.options[0].binding_id])
        refreshed = self.catalog.issue(**QUERY)
        self.assertEqual(len(refreshed.options), 2)
        with self.assertRaises(FunctionToolOptionsConflict):
            self.resolve(refreshed, [snapshot.options[0].binding_id])

    def test_option_count_and_incomplete_profile_coordinates_reject_whole_catalog(self):
        with (
            patch("branespace.app.services.agents.tools.preparation.options.MAX_OPTIONS", 1),
            self.assertRaises(FunctionToolOptionsUnavailable),
        ):
            self.catalog.issue(**QUERY)
        for values in ({"preset_id": PRESET}, {"preset_revision": "rev_" + "a" * 32}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.catalog.issue(**(QUERY | values))
        snapshot = self.catalog.issue(
            **(QUERY | {"preset_id": PRESET, "preset_revision": "rev_" + "a" * 32})
        )
        self.assertEqual(
            self.resolve(
                snapshot, [], preset_id=PRESET, preset_revision="rev_" + "a" * 32
            ).bindings,
            (),
        )
