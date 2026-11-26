"""Passive post-update classification over disposable canonical configuration."""

from __future__ import annotations

import json
import os
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.update_setup.inventory import read_inventory
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.app.services.governance.connections import (
    create_connection,
    disable_connection,
    resolve_global_default_connection,
    set_global_default_connection,
)
from branespace.app.services.governance.local_access.http_connections import (
    update_connection_from_local_http,
)
from branespace.data_layer.sqlite.database.manager import database_path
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
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
    SequentialAgentRunCompositionPresetDocumentV5,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.services.composition_presets.agent_run import (
    AgentRunCompositionPresetService,
)
from branespace.kernel.services.composition_presets.routing import RoutingProfileCommands
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.substrate.home import sqlite_storage_provider

from .update_setup_relevance import relevance_owner, retained_relevance

TIME = "2026-10-01T12:00:00.000Z"
AGENT = "fixture.setup.agent"
MODEL = "fixture.setup.model"
ROUTER = "fixture.setup.router"
UNRELATED = "fixture.setup.unrelated"
COMPACTION = "fixture.setup.compaction"


class UpdateSetupInspectionTests(unittest.TestCase):
    activate = runtime_fixture.RuntimeStorageContract.activate

    def setUp(self):
        temporary = TemporaryDirectory(prefix="update-setup-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        initialize_selected_core(self.home)
        self.path = database_path(self.home)
        self.provider = sqlite_storage_provider(self.home)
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
        activated = self.activate(plugin_id, (self.sources,))
        self.assertTrue(activated.activated, activated.failure_detail)
        if save_settings:
            return replace_plugin_settings(
                storage_provider=self.provider,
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
        activated = self.activate(plugin_id, (self.sources,))
        self.assertTrue(activated.activated, activated.failure_detail)
        result = activate_plugin(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
            plugin_id=plugin_id,
            command_origin="local.cli",
        )
        self.assertTrue(result.activated, result)

    def basic(self, *, model_plugin=MODEL, name="Basic", compaction=None):
        with self.provider.session() as session:
            return (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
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
                        compaction_provider_id=compaction + ".default" if compaction else None,
                        compaction_provider_plugin_id=compaction,
                    ),
                    timestamp=TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )

    def native_agent(self, *, compaction=None):
        with self.provider.session() as session:
            return (
                SequentialAgentRunCompositionPresetService(
                    presets=session.agent_profile_presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id=new_preset_id(),
                    document=SequentialAgentRunCompositionPresetDocumentV5(
                        display_name="Native Agent",
                        agent_provider_id=AGENT + ".native",
                        agent_provider_plugin_id=AGENT,
                        model_provider_id=MODEL + ".default",
                        model_provider_plugin_id=MODEL,
                        model_id="synthetic-model",
                        compaction_provider_id=compaction + ".default" if compaction else None,
                        compaction_provider_plugin_id=compaction,
                        memory_mode="bound",
                        memory_plugin_id="fixture.memory",
                        memory_recall_provider_id="fixture.memory.recall",
                        memory_observe_provider_id="fixture.memory.observe",
                        memory_scope_id="fixture.scope",
                        computer_selection_id=ComputerSelectionId("sha256:" + "a" * 64),
                        image_generation_provider_id="fixture.image.default",
                        image_generation_provider_plugin_id="fixture.image",
                        image_generation_model_id="image-model",
                        web_search_provider_id="fixture.search.default",
                        web_search_provider_plugin_id="fixture.search",
                        web_search_model_id="search-model",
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
        with self.provider.session() as session:
            return (
                RoutingProfileCommands(
                    profiles=session.routing_profiles,
                    events=session.events,
                    transactions=session.transactions,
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
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(session.events.list_events())

    def inspect(self, **kwargs):
        return UpdateSetupInspection(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
        ).inspect(**kwargs)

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
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_type_id=declaration["id"],
            display_name="Saved account",
            settings={"label": "Private connection setting"},
            secret_refs={"api_key": "env:SETUP_PRIVATE_KEY"},
            command_origin="local.cli",
        )
        set_global_default_connection(
            storage_provider=self.provider,
            home=self.home,
            connection_type_id=record.connection_type_id,
            connection_id=record.connection_id,
            command_origin="local.cli",
        )
        return record, declaration

    def test_changed_connection_is_reviewed_before_it_can_be_used_again(self):
        record, declaration = self.account()
        declaration["settings_schema"]["properties"]["reasoning_effort"] = {
            "type": "string",
            "enum": ["default", "high"],
            "default": "default",
            "title": "Reasoning effort",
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
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_type_id=record.connection_type_id,
        )
        self.assertFalse(resolved.available)
        settings = {**record.settings, "reasoning_effort": "high"}
        saved = update_connection_from_local_http(
            storage_provider=self.provider,
            home=self.home,
            plugin_source_roots=(self.sources,),
            connection_id=record.connection_id,
            display_name=record.display_name,
            settings=settings,
            secret_refs=record.secret_refs,
            authority_scope="local.http",
            idempotency_key="review-connection",
        )
        self.assertEqual(saved.result_state, "completed")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            current = session.connections.get(record.connection_id)
            self.assertEqual(current.settings, settings)
            self.assertEqual(current.secret_refs, record.secret_refs)
        row = next(row for row in self.inspect().items if row.owner_kind == "connection")
        self.assertEqual(row.state, "ready")
        self.assertTrue(
            resolve_global_default_connection(
                storage_provider=self.provider,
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
            storage_provider=self.provider,
            home=self.home,
            connection_id=selected.connection_id,
            command_origin="local.cli",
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
            storage_provider=self.provider,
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
            get_plugin_settings(
                home=self.home, plugin_id=MODEL, storage_provider=self.provider
            ).snapshot.revision,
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

    def test_retained_relevance_provider_dependency_uses_selected_canonical_inventory(self):
        record = retained_relevance(self, MODEL)
        self.plugin(UNRELATED)
        source_id = record.authorization.payload["source_plugin_id"]
        owner = relevance_owner(record)
        inspection = UpdateSetupInspection(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(self.sources,),
            maintenance_authorization=owner,
        )
        before = self.events()
        for updated in ((MODEL,), ()):
            with self.subTest(updated=updated):
                owner.reset_mock()
                result = inspection.inspect(updated_plugin_ids=updated)
                row = next(
                    value for value in result.items if value.owner_kind == "semantic_indexing"
                )
                self.assertEqual(row.owner_id, source_id)
                self.assertEqual(row.state, "permissions")
                self.assertEqual(set(row.dependency_plugin_ids), {source_id, MODEL})
                self.assertFalse(result.complete)
                owner.inspect.assert_called_once_with(source_plugin_ids=frozenset({source_id}))
        owner.reset_mock()
        unrelated = inspection.inspect(updated_plugin_ids=(UNRELATED,))
        self.assertTrue(unrelated.complete)
        owner.inspect.assert_not_called()
        self.assertEqual(self.events(), before)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.relevance_projections.get_latest_for_source(source_plugin_id=source_id),
                record,
            )

    def test_record_source_waits_for_its_settings_while_other_indexes_are_inspected(self):
        self.plugin(MODEL)
        self.plugin(UNRELATED)
        self.upgrade(MODEL)
        route = SimpleNamespace(kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION)
        sources = [
            SimpleNamespace(source_plugin_id=pid, authority=object(), relevance_routes=(route,))
            for pid in (MODEL, UNRELATED)
        ]
        maintenance = Mock()
        maintenance.inspect.return_value = SimpleNamespace(routes=())
        query = Mock()
        query.inspect_authorization.return_value = SimpleNamespace(
            routes=(
                SimpleNamespace(source_plugin_id=MODEL, state=SimpleNamespace(value="unavailable")),
            )
        )
        inspection = UpdateSetupInspection(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=(self.sources,),
            maintenance_authorization=maintenance,
            relevance_query=query,
        )
        before = self.events()
        with patch(
            "branespace.app.services.extensions.management.update_setup.relevance."
            "list_activated_relevance_sources",
            return_value=sources,
        ):
            values = inspection.inspect(
                updated_plugin_ids=(MODEL, UNRELATED), focus_session_id="focus"
            )
        rows = {(row.owner_kind, row.owner_id): row for row in values.items}
        self.assertEqual(rows["plugin_settings", MODEL].reason_codes, ("settings_release_changed",))
        for kind in ("semantic_indexing", "conversation_relevance"):
            self.assertEqual(rows[kind, MODEL].reason_codes, ("settings_review_required",))
        self.assertEqual(rows["semantic_indexing", UNRELATED].reason_codes, ("owner_unavailable",))
        maintenance.inspect.assert_called_once_with(source_plugin_ids=frozenset({UNRELATED}))
        self.assertEqual(self.events(), before)

    def test_inspection_requires_storage_but_accepts_a_falsey_selected_provider(self):
        with self.assertRaisesRegex(ValueError, "storage provider is required"):
            UpdateSetupInspection(home=self.home, storage_provider=None)
        self.plugin(MODEL)
        delegate = self.provider

        class FalseyProvider:
            def __bool__(self):
                return False

            def __getattr__(self, name):
                return getattr(delegate, name)

        before = self.events()
        inspection = UpdateSetupInspection(
            home=self.home,
            storage_provider=FalseyProvider(),
            plugin_source_roots=(self.sources,),
        )
        snapshot = inspection.inspect(updated_plugin_ids=(MODEL,))
        self.assertTrue(snapshot.complete)
        self.assertEqual([(row.owner_id, row.state) for row in snapshot.items], [(MODEL, "ready")])
        self.assertEqual(self.events(), before)

    def test_profile_inventory_crosses_page_boundary_without_omitting_or_repeating_owners(self):
        self.plugin(MODEL)
        profiles = [self.basic(name=f"Basic {index}") for index in range(101)]
        router = self.routing(profiles[-1])
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic", return_value=("ready", None)) as basic,
            patch.object(UpdateSetupInspection, "_router", return_value=("ready", None)),
        ):
            result = self.inspect(updated_plugin_ids=(MODEL,))
        rows = [row for row in result.items if row.owner_kind == "basic_profile"]
        self.assertEqual({row.owner_id for row in rows}, {record.preset_id for record in profiles})
        self.assertEqual(len(rows), 101)
        self.assertEqual(basic.call_count, 101)
        self.assertIn(router.profile_id, {row.owner_id for row in result.items})
        self.assertTrue(result.complete)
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
        router = self.routing(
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
        self.assertEqual(
            set(rows), {target.preset_id, local.preset_id, router.profile_id, UNRELATED}
        )
        for key in (local.preset_id, router.profile_id):
            self.assertEqual(rows[key].reason_codes, ("settings_review_required",))
        self.assertEqual(rows[UNRELATED].state, "settings_review")
        self.assertFalse(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_same_id_in_other_family_does_not_hide_stale_router_destination(self):
        local = self.basic(model_plugin=UNRELATED)
        saved = self.routing(local)
        candidate = replace(
            saved.document.candidates[0], family=SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        )
        router = replace(saved, document=replace(saved.document, candidates=(candidate,)))
        settings, profiles, _ = read_inventory(self.provider, ())
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic") as basic,
            patch(
                "branespace.app.services.extensions.management.update_setup.service.read_inventory",
                return_value=(settings, profiles, (router,)),
            ),
        ):
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_not_called()
        self.assertEqual({row.owner_id for row in snapshot.items}, {router.profile_id})
        self.assertEqual(snapshot.items[0].state, "profile_review")
        self.assertFalse(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_stale_candidate_revision_needs_profile_review_before_router_preparation(self):
        target = self.basic()
        router = self.routing(target)
        with self.provider.session() as session:
            replacement = (
                AgentRunCompositionPresetService(
                    presets=session.presets,
                    events=session.events,
                    transactions=session.transactions,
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
        with self.provider.session() as session:
            self.assertEqual(session.routing_profiles.get(router.profile_id), router)
        self.assertEqual(self.events(), before)

    def test_stale_settings_list_dependent_profiles_without_inspecting_their_permissions(self):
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
        rows = {row.owner_id: row for row in snapshot.items}
        self.assertEqual(set(rows), {MODEL, target.preset_id, router.profile_id})
        for key in (target.preset_id, router.profile_id):
            self.assertEqual(rows[key].state, "unavailable")
            self.assertEqual(rows[key].reason_codes, ("settings_review_required",))
        row = rows[MODEL]
        self.assertEqual(row.owner_kind, "plugin_settings")
        self.assertEqual(row.state, "settings_review")
        self.assertEqual(row.reason_codes, ("settings_release_changed",))

    def test_router_pinned_to_old_provider_is_not_lost_when_destination_changes_provider(self):
        target = self.basic()
        router = self.routing(target)
        with self.provider.session() as session:
            AgentRunCompositionPresetService(
                presets=session.presets,
                events=session.events,
                transactions=session.transactions,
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
            UpdateSetupInspection, "_basic", return_value=("permissions", "permissions_required")
        ) as basic:
            snapshot = self.inspect(updated_plugin_ids=(MODEL,))
        basic.assert_called_once()
        rows = {row.owner_id: row for row in snapshot.items}
        self.assertEqual(set(rows), {target.preset_id, router.profile_id})
        self.assertEqual(rows[router.profile_id].state, "profile_review")
        self.assertEqual(rows[target.preset_id].state, "permissions")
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
                self.assertEqual(inspect.call_args.kwargs["preset_id"], target.preset_id)
                self.assertEqual(
                    inspect.call_args.kwargs["expected_preset_revision"], target.revision
                )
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

    def test_native_agent_uses_existing_text_authority_owner_with_all_saved_selections(self):
        companion = self.basic()
        target = self.native_agent(compaction=COMPACTION)
        before = self.events()
        authority = (
            "branespace.app.services.extensions.management.update_setup.service."
            "inspect_agent_run_model_authority"
        )
        for active, expected in ((False, "permissions"), (True, "ready")):
            with (
                self.subTest(active=active),
                patch(authority, return_value=SimpleNamespace(conjunction_active=active)) as owner,
            ):
                snapshot = self.inspect(updated_plugin_ids=(COMPACTION,))
            (row,) = snapshot.items
            self.assertEqual(
                (row.owner_kind, row.owner_id, row.state),
                ("agent_profile", target.preset_id, expected),
            )
            self.assertEqual(row.target.family, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5)
            self.assertEqual(row.target.profile_revision, target.revision)
            self.assertIn(COMPACTION, row.dependency_plugin_ids)
            self.assertEqual(snapshot.complete, active)
            inputs = owner.call_args.kwargs
            self.assertEqual(
                inputs["execution_profile"],
                "agent.run.sequential.conversation_tools_trusted_host.v4",
            )
            self.assertEqual(
                inputs["conversation_authority_agent_provider_id"],
                companion.document.agent_provider_id,
            )
            self.assertEqual(
                inputs["expected_conversation_authority_agent_provider_plugin_id"], AGENT
            )
            self.assertEqual(inputs["preset_id"], target.preset_id)
            self.assertEqual(inputs["expected_preset_revision"], target.revision)
            for name in (
                "memory_mode",
                "memory_plugin_id",
                "memory_scope_id",
                "memory_recall_provider_id",
                "memory_observe_provider_id",
                "image_generation_provider_id",
                "image_generation_provider_plugin_id",
                "image_generation_model_id",
                "web_search_provider_id",
                "web_search_provider_plugin_id",
                "web_search_model_id",
            ):
                self.assertEqual(inputs[name], getattr(target.document, name))
        self.assertEqual(self.events(), before)

    def test_missing_native_companion_needs_profile_review_without_inspecting_permissions(self):
        target = self.native_agent(compaction=COMPACTION)
        with patch(
            "branespace.app.services.extensions.management.update_setup.service.inspect_agent_run_model_authority"
        ) as owner:
            snapshot = self.inspect(updated_plugin_ids=(COMPACTION,))
        owner.assert_not_called()
        (row,) = snapshot.items
        self.assertEqual((row.owner_id, row.state), (target.preset_id, "profile_review"))
        self.assertFalse(snapshot.complete)

    def test_compaction_update_selects_basic_and_native_profiles_and_exact_router_destination(self):
        basic = self.basic(compaction=COMPACTION)
        native = self.native_agent(compaction=COMPACTION)
        router = self.routing(native, family=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5)
        self.basic(model_plugin=UNRELATED, name="Unrelated")
        before = self.events()
        with (
            patch.object(UpdateSetupInspection, "_basic", return_value=("ready", None)),
            patch.object(UpdateSetupInspection, "_agent", return_value=("ready", None)),
            patch.object(UpdateSetupInspection, "_router", return_value=("ready", None)),
        ):
            snapshot = self.inspect(updated_plugin_ids=(COMPACTION,))
        self.assertEqual(
            {row.owner_id for row in snapshot.items},
            {basic.preset_id, native.preset_id, router.profile_id},
        )
        self.assertTrue(snapshot.complete)
        self.assertEqual(self.events(), before)

    def test_router_readiness_includes_compaction_permissions_without_retaining_consent(self):
        from tests.integration.agents.routing.test_profiles import RoutingProfilesTests

        fixture = RoutingProfilesTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        record, _ = fixture.create()
        review = fixture.review(record)
        fixture.authorize(record, review)
        _, model, destination, egress = review.requests[1]
        summary = replace(model, grant=replace(model.grant, caller_plugin_id="fixture.compaction"))
        inspection = UpdateSetupInspection(home=fixture.home, storage_provider=fixture.provider)
        with patch(
            "branespace.app.services.agents.routing_profiles.reviews.compaction_grants",
            return_value=((("compaction_summary", summary, destination, egress),), "policy"),
        ):
            with fixture.profiles.read() as session:
                before = tuple(session.events.list_events())
            self.assertEqual(inspection._router(record), ("permissions", "permissions_required"))
            with fixture.profiles.read() as session:
                self.assertEqual(tuple(session.events.list_events()), before)
            fixture.authorize(record, fixture.review(record), key="allow-summary")
            self.assertEqual(inspection._router(record), ("ready", None))


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLUpdateSetupInspectionTests(UpdateSetupInspectionTests):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.root = self.home
        self.sources = self.root / "plugins"
        self.sources.mkdir()
        self.manifests = {}
