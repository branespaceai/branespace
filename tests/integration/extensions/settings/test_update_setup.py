"""Passive post-update classification over disposable canonical configuration."""

from __future__ import annotations

import json
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.app.services.governance.connections import (
    create_connection,
    disable_connection,
    resolve_global_default_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.data_layer.sqlite.agents.composition_presets.store import (
    SQLiteAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.agents.routing_presets.store import SQLiteRoutingProfileStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.presets.composition_presets import (
    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
    AgentRunCompositionPresetDocument,
    new_preset_id,
)
from branespace.kernel.domain.agents.presets.routing_presets import (
    RoutingProfileCandidate,
    RoutingProfileDocument,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from tests.support.plugins.lifecycle import install_enable_activate_plugin

TIME = "2026-10-01T12:00:00.000Z"
AGENT = "fixture.setup.agent"
MODEL = "fixture.setup.model"
ROUTER = "fixture.setup.router"
UNRELATED = "fixture.setup.unrelated"


class UpdateSetupInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.baseline_directory = TemporaryDirectory(prefix="update-setup-baseline-")
        cls.baseline_path = initialize_database(Path(cls.baseline_directory.name))

    @classmethod
    def tearDownClass(cls):
        cls.baseline_directory.cleanup()

    def setUp(self):
        temporary = TemporaryDirectory(prefix="update-setup-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.path = database_path(self.home)
        self.path.parent.mkdir(parents=True)
        with (
            closing(connect_existing_database(self.baseline_path)) as baseline,
            closing(connect_database(self.path)) as database,
        ):
            baseline.backup(database)
        self.sources = self.root / "plugins"
        self.sources.mkdir()
        self.manifests = {}

    def plugin(self, plugin_id, *, save_settings=True, connection_types=()):
        folder = self.sources / plugin_id
        folder.mkdir()
        (folder / "provider.py").write_text("def register(context):\n    pass\n")
        manifest = {
            "id": plugin_id,
            "name": plugin_id,
            "version": "1.0.0",
            "type": "feature",
            "entrypoints": {"python": "provider:register"},
            "runtime_artifacts": ["provider.py"],
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {
                "type": "object",
                "properties": {"label": {"type": "string"}},
                "required": ["label"],
                "additionalProperties": False,
            },
        }
        self.manifests[plugin_id] = manifest
        if connection_types:
            manifest["connection_types"] = list(connection_types)
        (folder / "plugin.json").write_text(json.dumps(manifest))
        install_enable_activate_plugin(self.home, plugin_id, self.sources)
        if save_settings:
            return replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.sources,),
                plugin_id=plugin_id,
                settings={"label": "Saved private setting"},
                expected_revision=None,
                command_origin="local.cli",
            )

    def upgrade(self, plugin_id):
        self.manifests[plugin_id]["version"] = "1.0.1"
        (self.sources / plugin_id / "plugin.json").write_text(json.dumps(self.manifests[plugin_id]))
        install_enable_activate_plugin(self.home, plugin_id, self.sources)
        result = activate_plugin(
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=plugin_id,
            command_origin="local.cli",
        )
        self.assertTrue(result.activated, result)

    def basic(self, *, model_plugin=MODEL, name="Basic"):
        with closing(connect_existing_database(self.path)) as database:
            return (
                AgentRunCompositionPresetService(
                    presets=SQLiteAgentRunCompositionPresetStore(database),
                    events=SQLiteEventStore(database),
                    transactions=SQLiteUnitOfWork(database),
                )
                .create(
                    preset_id=new_preset_id(),
                    document=AgentRunCompositionPresetDocument(
                        name,
                        AGENT + ".default",
                        AGENT,
                        model_plugin + ".default",
                        model_plugin,
                        "synthetic-model",
                    ),
                    timestamp=TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )

    def routing(
        self, target, *, family=AGENT_RUN_COMPOSITION_PRESET_FAMILY, additional_candidates=()
    ):
        with closing(connect_existing_database(self.path)) as database:
            return (
                RoutingProfileCommands(
                    profiles=SQLiteRoutingProfileStore(database),
                    events=SQLiteEventStore(database),
                    transactions=SQLiteUnitOfWork(database),
                )
                .mutate(
                    operation="create",
                    profile_id=new_preset_id(),
                    document=RoutingProfileDocument(
                        "Route",
                        ROUTER + ".default",
                        ROUTER,
                        "sha256:" + "1" * 64,
                        "sha256:" + "2" * 64,
                        None,
                        (
                            RoutingProfileCandidate(
                                "basic",
                                family,
                                target.preset_id,
                                target.revision,
                                "Use Basic",
                            ),
                            *additional_candidates,
                        ),
                        None,
                    ),
                    expected_revision=None,
                    timestamp=TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )

    def events(self):
        with closing(connect_existing_database(self.path)) as database:
            return tuple(SQLiteEventStore(database).list_events())

    def inspect(self, **kwargs):
        return UpdateSetupInspection(home=self.home, plugin_source_roots=(self.sources,)).inspect(
            **kwargs
        )

    def account(self, plugin_id=MODEL):
        declaration = {
            "id": plugin_id + ".account",
            "display_name": "Fixture account",
            "aliases": [],
            "advertised_roles": [],
            "default_recommended": False,
            "settings_schema": {
                "type": "object",
                "properties": {"label": {"type": "string"}},
                "additionalProperties": False,
                "required": [],
            },
            "secret_requirements": {
                "api_key": {"kind": "api_key", "required": True, "display_name": "API key"}
            },
        }
        self.plugin(plugin_id, connection_types=(declaration,))
        record = create_connection(
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_type_id=declaration["id"],
            display_name="Saved account",
            settings={"label": "Private connection setting"},
            secret_refs={"api_key": "env:SETUP_PRIVATE_KEY"},
            command_origin="local.cli",
        )
        set_global_default_connection(
            home=self.home,
            connection_type_id=record.connection_type_id,
            connection_id=record.connection_id,
            command_origin="local.cli",
        )
        return record, declaration

    def test_changed_connection_is_reviewed_before_it_can_be_used_again(self):
        record, declaration = self.account()
        declaration["settings_schema"]["properties"]["action_budget"] = {
            "type": "integer",
            "minimum": 1,
            "maximum": 32,
            "default": 8,
            "title": "Action budget",
            "description": "Requested native action budget.",
        }
        self.upgrade(MODEL)
        before = self.events()
        for _ in range(2):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
            row = next(row for row in snapshot.items if row.owner_kind == "connection")
            self.assertEqual(row.state, "connection_review")
            self.assertEqual(row.reason_codes, ("connection_definition_changed",))
            self.assertEqual(row.target.connection_id, record.connection_id)
            self.assertEqual(row.target.connection_type_id, record.connection_type_id)
            self.assertEqual(row.target.plugin_id, MODEL)
            self.assertNotIn("Private connection setting", repr(snapshot))
            self.assertNotIn("SETUP_PRIVATE_KEY", repr(snapshot))
        self.assertEqual(self.events(), before)
        resolved = resolve_global_default_connection(
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_type_id=record.connection_type_id,
        )
        self.assertFalse(resolved.available)
        update_connection(
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_id=record.connection_id,
            display_name=record.display_name,
            settings=record.settings,
            secret_refs=record.secret_refs,
            command_origin="local.cli",
        )
        row = next(row for row in self.inspect().items if row.owner_kind == "connection")
        self.assertEqual(row.state, "ready")
        self.assertTrue(
            resolve_global_default_connection(
                home=self.home,
                plugin_source_roots=(self.sources,),
                connection_type_id=record.connection_type_id,
            ).available
        )

    def test_connection_inventory_filters_unrelated_and_disabled_accounts(self):
        selected, _ = self.account()
        unrelated, _ = self.account(UNRELATED)
        rows = [
            row
            for row in self.inspect(updated_plugin_ids=(MODEL,)).items
            if row.owner_kind == "connection"
        ]
        self.assertEqual([row.owner_id for row in rows], [selected.connection_id])
        self.assertNotEqual(selected.connection_id, unrelated.connection_id)
        disable_connection(
            home=self.home, connection_id=selected.connection_id, command_origin="local.cli"
        )
        self.assertFalse(
            any(
                row.owner_kind == "connection"
                for row in self.inspect(updated_plugin_ids=(MODEL,)).items
            )
        )

    def test_connection_inspection_failure_is_not_ready_or_raw_diagnostic(self):
        record, _ = self.account()
        with patch(
            "branespace.app.services.extensions.management.update_setup.connections."
            "resolve_activated_connection_type",
            side_effect=RuntimeError("Private details"),
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        row = next(row for row in snapshot.items if row.owner_kind == "connection")
        self.assertEqual((row.owner_id, row.state), (record.connection_id, "unavailable"))
        self.assertEqual(row.reason_codes, ("connection_owner_unavailable",))
        self.assertFalse(snapshot.complete)
        self.assertNotIn("Private details", repr(snapshot))

    def test_stale_settings_are_classified_without_rewriting_or_invoking_owners(self):
        saved = self.plugin(MODEL)
        self.plugin(UNRELATED)
        self.upgrade(MODEL)
        owner = Mock()
        inspection = UpdateSetupInspection(
            home=self.home,
            plugin_source_roots=(self.sources,),
            function_tool_reviews=owner,
            maintenance_authorization=owner,
            relevance_query=owner,
        )
        before = self.events()
        forbidden = (
            "socket.getaddrinfo",
            "subprocess.Popen",
            "branespace.app.services.extensions.runtime.load_plugin_runtime_providers",
            "branespace.app.services.agents.composition_presets.availability.inspect_model_provider_option",
            "branespace.app.services.models.embedding.multimodal_binding.resolve_model_provider_option",
        )
        with ExitStack() as stack:
            callbacks = [
                stack.enter_context(patch(name, side_effect=AssertionError(name)))
                for name in forbidden
            ]
            snapshot = inspection.inspect(updated_plugin_ids=(MODEL,))
        for callback in callbacks:
            callback.assert_not_called()
        owner.assert_not_called()
        self.assertEqual(owner.mock_calls, [])
        self.assertFalse(snapshot.complete)
        self.assertEqual(snapshot.checked_owner_count, 1)
        (row,) = snapshot.items
        self.assertEqual((row.owner_kind, row.owner_id), ("plugin_settings", MODEL))
        self.assertEqual(row.state, "settings_review")
        self.assertEqual(row.reason_codes, ("settings_release_changed",))
        self.assertEqual(row.target.plugin_id, MODEL)
        self.assertEqual(
            get_plugin_settings(home=self.home, plugin_id=MODEL).snapshot.revision,
            saved.revision,
        )
        self.assertEqual(self.events(), before)
        self.assertNotIn("Saved private setting", repr(snapshot))

    def test_required_settings_missing_is_review_needed_and_current_settings_are_ready(self):
        self.plugin(MODEL, save_settings=False)
        self.plugin(UNRELATED)
        before = self.events()
        missing = self.inspect(updated_plugin_ids=(MODEL,))
        current = self.inspect(updated_plugin_ids=(UNRELATED,))
        self.assertEqual(missing.items[0].state, "settings_review")
        self.assertEqual(missing.items[0].reason_codes, ("settings_incomplete",))
        self.assertFalse(missing.complete)
        self.assertEqual(current.items[0].state, "ready")
        self.assertTrue(current.complete)
        self.assertEqual(self.events(), before)

    def test_activated_plugin_without_settings_schema_is_skipped_without_resolving_schema(self):
        self.plugin(MODEL, save_settings=False)
        self.manifests[MODEL]["settings_schema"] = {}
        self.upgrade(MODEL)
        before = self.events()
        with patch(
            "branespace.app.services.extensions.management.update_setup.service."
            "resolve_activated_plugin_settings_schema",
            side_effect=AssertionError("schema-free plugin must be skipped"),
        ) as resolver:
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        resolver.assert_not_called()
        self.assertEqual(snapshot.items, ())
        self.assertEqual(snapshot.checked_owner_count, 0)
        self.assertTrue(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_relevance_owner_failure_preserves_settings_and_reports_global_unavailability(self):
        self.plugin(MODEL)
        before = self.events()
        with patch(
            "branespace.app.services.extensions.management.update_setup.service."
            "inspect_relevance_setup",
            side_effect=RuntimeError("private relevance failure detail"),
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        self.assertEqual(snapshot.checked_owner_count, 2)
        rows = {row.owner_kind: row for row in snapshot.items}
        self.assertEqual(set(rows), {"plugin_settings", "semantic_indexing"})
        self.assertEqual(rows["plugin_settings"].owner_id, MODEL)
        self.assertEqual(rows["plugin_settings"].state, "ready")
        indexing = rows["semantic_indexing"]
        self.assertEqual(indexing.owner_id, "semantic_indexing")
        self.assertEqual(indexing.state, "unavailable")
        self.assertEqual(indexing.reason_codes, ("owner_unavailable",))
        self.assertIsNone(indexing.target.source_plugin_id)
        self.assertEqual(indexing.dependency_plugin_ids, ())
        self.assertFalse(snapshot.complete)
        self.assertNotIn("private relevance failure detail", repr(snapshot))
        self.assertEqual(self.events(), before)

    def test_filter_includes_router_through_its_candidate_model_and_excludes_other_profiles(self):
        target = self.basic()
        unrelated = self.basic(model_plugin=UNRELATED, name="Other")
        router = self.routing(target)
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic", return_value=("ready", None)) as basic,
            patch.object(
                UpdateSetupInspection,
                "_router",
                return_value=("permissions", "permissions_required"),
            ) as routing,
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_called_once_with(target)
        routing.assert_called_once_with(router)
        self.assertEqual(
            {row.owner_id for row in snapshot.items}, {target.preset_id, router.profile_id}
        )
        self.assertNotIn(unrelated.preset_id, {row.owner_id for row in snapshot.items})
        row = next(row for row in snapshot.items if row.owner_id == router.profile_id)
        self.assertEqual(set(row.dependency_plugin_ids), {AGENT, MODEL, ROUTER})
        self.assertEqual(row.target.profile_id, router.profile_id)
        self.assertEqual(row.target.profile_revision, router.revision)
        self.assertEqual(row.target.family, "profile.routing.preset.v1")
        self.assertFalse(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_selected_routers_inspect_shared_other_provider_destination_once(self):
        target = self.basic()
        local = self.basic(model_plugin=UNRELATED, name="Local destination")
        standalone = self.basic(model_plugin=UNRELATED, name="Unrelated standalone")
        candidate = RoutingProfileCandidate(
            "local",
            AGENT_RUN_COMPOSITION_PRESET_FAMILY,
            local.preset_id,
            local.revision,
            "Use local",
        )
        routers = (
            self.routing(target, additional_candidates=(candidate,)),
            self.routing(target, additional_candidates=(candidate,)),
        )
        before = self.events()
        authority = (
            "branespace.app.services.extensions.management.update_setup.service."
            "inspect_agent_run_model_authority"
        )
        for local_state in ("permissions", "unavailable", "ready"):

            def inspect_authority(*, local_state=local_state, **kwargs):
                if kwargs["expected_model_provider_plugin_id"] == UNRELATED:
                    if local_state == "unavailable":
                        raise RuntimeError("private destination failure")
                    return SimpleNamespace(conjunction_active=local_state == "ready")
                return SimpleNamespace(conjunction_active=True)

            with (
                self.subTest(local_state=local_state),
                patch(authority, side_effect=inspect_authority) as inspect,
                patch.object(UpdateSetupInspection, "_router", return_value=("ready", None)),
            ):
                snapshot = self.inspect(updated_plugin_ids=(MODEL,))
                rows = {row.owner_id: row for row in snapshot.items}
                self.assertEqual(
                    set(rows), {target.preset_id, local.preset_id, *(r.profile_id for r in routers)}
                )
                self.assertNotIn(standalone.preset_id, rows)
                self.assertEqual(rows[local.preset_id].state, local_state)
                self.assertEqual(rows[local.preset_id].target.family, candidate.family)
                self.assertEqual(rows[local.preset_id].target.profile_revision, local.revision)
                self.assertTrue(all(rows[r.profile_id].state == "ready" for r in routers))
                self.assertEqual(snapshot.complete, local_state == "ready")
                self.assertEqual(inspect.call_count, 2)
                self.assertTrue(
                    all(
                        call.kwargs["execution_profile"]
                        == "agent.run.single_move.conversation_history.model_only.v1"
                        for call in inspect.call_args_list
                    )
                )
                self.assertNotIn("private destination failure", repr(snapshot))
                self.assertEqual(self.events(), before)

    def test_selected_router_includes_other_destination_settings_prerequisite(self):
        self.plugin(UNRELATED)
        self.upgrade(UNRELATED)
        target = self.basic()
        local = self.basic(model_plugin=UNRELATED, name="Local destination")
        self.routing(
            target,
            additional_candidates=(
                RoutingProfileCandidate(
                    "local",
                    AGENT_RUN_COMPOSITION_PRESET_FAMILY,
                    local.preset_id,
                    local.revision,
                    "Use local",
                ),
            ),
        )
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic", return_value=("ready", None)) as basic,
            patch.object(UpdateSetupInspection, "_router") as routing,
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_called_once_with(target)
        routing.assert_not_called()
        rows = {row.owner_id: row for row in snapshot.items}
        self.assertEqual(set(rows), {target.preset_id, UNRELATED})
        self.assertEqual(rows[UNRELATED].state, "settings_review")
        self.assertFalse(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_same_id_in_other_family_does_not_hide_stale_router_destination(self):
        local = self.basic(model_plugin=UNRELATED)
        router = self.routing(local, family=SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY)
        before = self.events()
        with patch.object(UpdateSetupInspection, "_basic") as basic:
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_not_called()
        self.assertEqual({row.owner_id for row in snapshot.items}, {router.profile_id})
        self.assertEqual(snapshot.items[0].state, "profile_review")
        self.assertFalse(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_stale_candidate_revision_needs_profile_review_before_router_preparation(self):
        target = self.basic()
        router = self.routing(target)
        with closing(connect_existing_database(self.path)) as database:
            replacement = (
                AgentRunCompositionPresetService(
                    presets=SQLiteAgentRunCompositionPresetStore(database),
                    events=SQLiteEventStore(database),
                    transactions=SQLiteUnitOfWork(database),
                )
                .replace(
                    preset_id=target.preset_id,
                    expected_revision=target.revision,
                    document=replace(target.document, display_name="Changed Basic"),
                    timestamp=TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )
        self.assertNotEqual(target.revision, replacement.revision)
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic", return_value=("ready", None)),
            patch(
                "branespace.app.services.extensions.management.update_setup.service.RoutingProfiles.binding",
                side_effect=AssertionError("stale candidate must not prepare router"),
            ) as binding,
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        binding.assert_not_called()
        row = next(row for row in snapshot.items if row.owner_id == router.profile_id)
        self.assertEqual(row.state, "profile_review")
        self.assertEqual(row.reason_codes, ("profile_binding_changed",))
        self.assertEqual(row.target.profile_revision, router.revision)
        with closing(connect_existing_database(self.path)) as database:
            self.assertEqual(SQLiteRoutingProfileStore(database).get(router.profile_id), router)
        self.assertEqual(self.events(), before)

    def test_stale_dependency_emits_only_settings_owner_before_basic_permission_inspection(self):
        self.plugin(MODEL)
        self.upgrade(MODEL)
        target = self.basic()
        router = self.routing(target)
        with (
            patch.object(
                UpdateSetupInspection, "_basic", side_effect=AssertionError("stale dependency")
            ) as basic,
            patch.object(
                UpdateSetupInspection, "_router", side_effect=AssertionError("stale dependency")
            ) as routing,
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_not_called()
        routing.assert_not_called()
        self.assertEqual({row.owner_id for row in snapshot.items}, {MODEL})
        self.assertNotIn(target.preset_id, {row.owner_id for row in snapshot.items})
        self.assertNotIn(router.profile_id, {row.owner_id for row in snapshot.items})
        (row,) = snapshot.items
        self.assertEqual(row.owner_kind, "plugin_settings")
        self.assertEqual(row.state, "settings_review")
        self.assertEqual(row.reason_codes, ("settings_release_changed",))

    def test_router_pinned_to_old_provider_is_not_lost_when_destination_changes_provider(self):
        target = self.basic()
        router = self.routing(target)
        with closing(connect_existing_database(self.path)) as database:
            AgentRunCompositionPresetService(
                presets=SQLiteAgentRunCompositionPresetStore(database),
                events=SQLiteEventStore(database),
                transactions=SQLiteUnitOfWork(database),
            ).replace(
                preset_id=target.preset_id,
                expected_revision=target.revision,
                document=replace(
                    target.document,
                    model_provider_id=UNRELATED + ".default",
                    model_provider_plugin_id=UNRELATED,
                ),
                timestamp=TIME,
                command_origin="local.cli",
                actor_id="fixture",
            )
        with patch.object(
            UpdateSetupInspection, "_basic", side_effect=AssertionError("unrelated current profile")
        ) as basic:
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_not_called()
        self.assertEqual({row.owner_id for row in snapshot.items}, {router.profile_id})
        self.assertEqual(snapshot.items[0].state, "profile_review")
        self.assertFalse(snapshot.complete)

    def test_basic_permission_result_includes_history_and_cannot_claim_readiness_on_failure(self):
        target = self.basic()
        before = self.events()
        authority = (
            "branespace.app.services.extensions.management.update_setup.service."
            "inspect_agent_run_model_authority"
        )
        for active, expected in ((False, "permissions"), (True, "ready")):
            with (
                self.subTest(active=active),
                patch(
                    authority, return_value=SimpleNamespace(conjunction_active=active)
                ) as inspect,
            ):
                snapshot = self.inspect(updated_plugin_ids=(MODEL,))
                self.assertEqual(snapshot.items[0].state, expected)
                self.assertEqual(snapshot.complete, active)
                self.assertEqual(inspect.call_args.kwargs["model_id"], target.document.model_id)
                self.assertEqual(
                    inspect.call_args.kwargs["execution_profile"],
                    "agent.run.single_move.conversation_history.model_only.v1",
                )
        with patch(authority, side_effect=RuntimeError("private provider detail")):
            failed = self.inspect(updated_plugin_ids=(MODEL,))
        self.assertEqual(failed.items[0].state, "unavailable")
        self.assertFalse(failed.complete)
        self.assertNotIn("private provider detail", repr(failed))
        self.assertEqual(self.events(), before)
