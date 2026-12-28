"""Passive post-update classification over disposable canonical configuration."""

from __future__ import annotations

import os
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.extensions.management.settings import (
    get_plugin_settings,
)
from branespace.app.services.extensions.management.update_setup.inventory import read_inventory
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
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
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

from .update_setup_plugins import PluginReleaseFixture

TIME = "2026-10-01T12:00:00.000Z"
AGENT = "fixture.setup.agent"
MODEL = "fixture.setup.model"
ROUTER = "fixture.setup.router"
UNRELATED = "fixture.setup.unrelated"
COMPACTION = "fixture.setup.compaction"


def _basic_service(session):
    return AgentRunCompositionPresetService(
        presets=session.presets, events=session.events, transactions=session.transactions
    )


def _create_basic(service, *, name, model_plugin=MODEL, compaction=None):
    document = AgentRunCompositionPresetDocument(
        name,
        AGENT + ".default",
        AGENT,
        model_plugin + ".default",
        model_plugin,
        "synthetic-model",
        compaction_provider_id=compaction + ".default" if compaction else None,
        compaction_provider_plugin_id=compaction,
    )
    return service.create(
        preset_id=new_preset_id(),
        document=document,
        timestamp=TIME,
        command_origin="local.cli",
        actor_id="fixture",
    ).record


class UpdateSetupInspectionTests(PluginReleaseFixture, unittest.TestCase):
    activate = runtime_fixture.RuntimeStorageContract.activate

    def setUp(self):
        temporary = TemporaryDirectory(prefix="update-setup-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = initialized_home(self.root)
        self.path = database_path(self.home)
        self.provider = sqlite_storage_provider(self.home)
        self.sources = self.root / "plugins"
        self.sources.mkdir()
        self.manifests = {}

    def basic(self, *, model_plugin=MODEL, name="Basic", compaction=None):
        with self.provider.session() as session:
            return _create_basic(
                _basic_service(session), name=name, model_plugin=model_plugin, compaction=compaction
            )

    def _replace_basic(self, target, **changes):
        with self.provider.session() as session:
            service = _basic_service(session)
            return service.replace(
                preset_id=target.preset_id,
                expected_revision=target.revision,
                document=replace(target.document, **changes),
                timestamp=TIME,
                command_origin="local.cli",
                actor_id="fixture",
            ).record

    def create_agent(self, document):
        with self.provider.session() as session:
            service = SequentialAgentRunCompositionPresetService(
                presets=session.agent_profile_presets,
                events=session.events,
                transactions=session.transactions,
            )
            return service.create(
                preset_id=new_preset_id(),
                document=document,
                timestamp=TIME,
                command_origin="local.cli",
                actor_id="fixture",
            ).record

    def native_agent(self, *, compaction=None):
        return self.create_agent(
            SequentialAgentRunCompositionPresetDocumentV5(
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
            )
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
        replacement = self._replace_basic(target, display_name="Changed Basic")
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
