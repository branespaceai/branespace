"""Read-only setup inspection through its HTTP surface and composed endpoint."""

from __future__ import annotations

import hashlib
import json
import os
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.update_setup.endpoint import AppUpdateSetupEndpoint
from branespace.app.server.features.governance.connections.composition import AppConnectionCommand
from branespace.app.services.agents.sequential_presets import function_tool_grant_reviews
from branespace.app.services.extensions.management.settings import replace_plugin_settings
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.app.services.governance.connections import (
    create_connection,
    resolve_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.app.services.relevance.maintenance.authorization_ceremony import (
    RelevanceMaintenanceAuthorizationRouteInspection,
    RelevanceMaintenanceAuthorizationState,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.agents.presets.composition_presets import new_preset_id
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY,
)
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import document
from tests.integration.extensions.settings import test_update_setup as setup_fixture
from tests.integration.extensions.settings.update_setup_relevance import (
    relevance_owner,
    retained_relevance,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import sqlite_storage_provider

ORIGIN = "http://127.0.0.1:5173"
PRESENTER = "10000000-0000-4000-8000-000000000001"
GENERATION = "10000000-0000-4000-8000-000000000002"
SESSION = "10000000-0000-4000-8000-000000000003"
TURN = "10000000-0000-4000-8000-000000000004"
HEADERS = {
    "Authorization": "Bearer fixture-authority",
    "Origin": ORIGIN,
    "Branespace-Presenter-Session-Id": PRESENTER,
}
PATH = "/api/v1/update-setup"
AUTHORITY_INSPECTION = (
    "branespace.app.services.extensions.management.update_setup.service."
    "inspect_agent_run_model_authority"
)


class HttpUpdateSetupTests(unittest.TestCase):
    fixture_type = setup_fixture.UpdateSetupInspectionTests

    def setUp(self):
        self.fixture = self.fixture_type(methodName="runTest")
        self.fixture.addCleanup = self.enterContext(ExitStack()).callback
        self.fixture.setUp()
        self.registry = Mock()
        self.registry.resolve_active_successor.return_value = object()
        self.reviews = Mock()
        self.reviews.inspect_status.return_value = self.grants("active")
        self.inspection = UpdateSetupInspection(
            storage_provider=self.fixture.provider,
            home=self.fixture.home,
            plugin_source_roots=(self.fixture.sources,),
            function_tool_reviews=self.reviews,
        )
        self.scope = f"app_home:{self.inspection.home}"
        self.endpoint = AppUpdateSetupEndpoint(
            inspection=self.inspection,
            presenter_registry=self.registry,
            shell_origin=ORIGIN,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=GENERATION)
            ),
        )
        self.verifier = FakeAuthorityVerifier(authority_scope=self.scope)
        self.client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=self.verifier,
                    connection_command=AppConnectionCommand(
                        storage_provider=self.fixture.provider,
                        app_home=self.fixture.home,
                        plugin_source_roots=(self.fixture.sources,),
                    ),
                    update_setup_endpoint=self.endpoint,
                )
            )
        )
        self.addCleanup(self.client.close)

    @staticmethod
    def grants(*states):
        return SimpleNamespace(
            inspection=SimpleNamespace(
                requirements=tuple(SimpleNamespace(grant_status=state) for state in states)
            )
        )

    def database_digest(self):
        with closing(connect_readonly_database(self.fixture.path)) as database:
            return hashlib.sha256(database.serialize()).hexdigest()

    def agent(self, *, name="Agent"):
        with self.fixture.provider.session() as session:
            return (
                SequentialAgentRunCompositionPresetService(
                    presets=session.agent_profile_presets,
                    events=session.events,
                    transactions=session.transactions,
                )
                .create(
                    preset_id=new_preset_id(),
                    document=replace(
                        document(empty=True),
                        display_name=name,
                        agent_provider_id=setup_fixture.AGENT + ".default",
                        agent_provider_plugin_id=setup_fixture.AGENT,
                        model_provider_id=setup_fixture.MODEL + ".default",
                        model_provider_plugin_id=setup_fixture.MODEL,
                    ),
                    timestamp=setup_fixture.TIME,
                    command_origin="local.cli",
                    actor_id="fixture",
                )
                .record
            )

    def get(self, *, ids=(), controls=True):
        params = [("updated_plugin_id", plugin_id) for plugin_id in ids]
        if controls:
            params.extend((("computer_allowance", "16"), ("delegation_lifetime_seconds", "1800")))
        return self.client.get(PATH, params=params, headers=HEADERS)

    def test_changed_connection_has_exact_safe_navigation_target(self):
        record, declaration = self.fixture.account()
        declaration["settings_schema"]["properties"]["action_budget"] = {
            "type": "integer",
            "minimum": 1,
            "maximum": 32,
            "default": 8,
            "title": "Action budget",
            "description": "Requested native action budget.",
        }
        self.fixture.upgrade(setup_fixture.MODEL)
        before = self.database_digest()
        result = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        row = next(row for row in result.json()["items"] if row["owner_kind"] == "connection")
        self.assertEqual(row["state"], "connection_review")
        self.assertEqual(row["owner_id"], record.connection_id)
        self.assertEqual(row["target"]["connection_id"], record.connection_id)
        self.assertEqual(row["target"]["connection_type_id"], record.connection_type_id)
        self.assertEqual(row["target"]["kind"], "connection")
        self.assertNotIn("Private connection setting", result.text)
        self.assertNotIn("SETUP_PRIVATE_KEY", result.text)
        self.assertEqual(self.database_digest(), before)

    def test_renewing_a_saved_connection_checks_the_reviewed_definition_and_configuration(self):
        record, declaration = self.fixture.account()
        declaration["settings_schema"]["properties"]["budget"] = {"type": "integer", "default": 4}
        self.fixture.upgrade(setup_fixture.MODEL)
        resolved = resolve_activated_connection_type(
            self.fixture.home,
            (self.fixture.sources,),
            record.connection_type_id,
            storage_provider=self.fixture.provider,
        )
        review = {
            "saved_digest": record.connection_type_digest,
            "current_digest": resolved.digest,
            "updated_at": record.updated_at,
        }
        body = {
            "display_name": record.display_name,
            "settings": dict(record.settings),
            "secret_refs": dict(record.secret_refs),
            "definition_review": review,
        }
        path = f"/api/v1/connections/{record.connection_id}"
        for index, change in enumerate(
            (
                {"definition_review": review | {"current_digest": record.connection_type_digest}},
                {"definition_review": review | {"saved_digest": resolved.digest}},
                {"definition_review": review | {"updated_at": "stale"}},
                {"secret_refs": {}},
                {"settings": dict(record.settings) | {"budget": 8}},
            )
        ):
            with self.subTest(index=index):
                headers = HEADERS | {"Idempotency-Key": f"stale-{index}"}
                response = self.client.put(path, headers=headers, json=body | change)
                self.assertEqual(response.status_code, 422, response.text)
        with self.fixture.provider.session(readonly=True) as session, session.read_snapshot():
            prior = session.connections.get(record.connection_id)
            self.assertEqual(prior.connection_type_digest, record.connection_type_digest)
            self.assertEqual(prior.updated_at, record.updated_at)
        response = self.client.put(
            path, headers=HEADERS | {"Idempotency-Key": "renew-reviewed"}, json=body
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["connection"]["secret_refs"], record.secret_refs)
        self.assertEqual(response.json()["connection"]["settings"], record.settings)
        self.assertEqual(response.json()["connection"]["connection_type_digest"], resolved.digest)
        snapshot = self.get(ids=(setup_fixture.MODEL,)).json()
        current = next(row for row in snapshot["items"] if row["owner_id"] == record.connection_id)
        self.assertEqual(current["state"], "ready")

    def test_indexing_sources_share_their_connection_review_but_keep_independent_failures(self):
        record, declaration = self.fixture.account()
        spare = create_connection(
            home=self.fixture.home,
            storage_provider=self.fixture.provider,
            plugin_source_roots=(self.fixture.sources,),
            connection_type_id=record.connection_type_id,
            display_name="Other account",
            settings=record.settings,
            secret_refs=record.secret_refs,
            command_origin="local.cli",
        )
        declaration["settings_schema"]["properties"]["new_option"] = {"type": "string"}
        self.fixture.upgrade(setup_fixture.MODEL)
        review = resolve_global_default_connection(
            home=self.fixture.home,
            storage_provider=self.fixture.provider,
            plugin_source_roots=(self.fixture.sources,),
            connection_type_id=record.connection_type_id,
        ).definition_review
        sources = ("fixture.index.first", "fixture.index.second", "fixture.index.offline")
        self.inspection.maintenance = Mock()
        self.inspection.maintenance.inspect.return_value = SimpleNamespace(
            routes=tuple(
                RelevanceMaintenanceAuthorizationRouteInspection(
                    source_plugin_id=source,
                    state=RelevanceMaintenanceAuthorizationState.UNAVAILABLE,
                    reason_code=(
                        "relevance.maintenance.route_unavailable"
                        if source == sources[-1]
                        else "relevance.maintenance.connection_definition_changed"
                    ),
                    connection_review=None if source == sources[-1] else review,
                )
                for source in sources
            )
        )
        declarations = [
            SimpleNamespace(
                source_plugin_id=source,
                relevance_routes=(SimpleNamespace(kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION),),
            )
            for source in sources
        ]
        before = self.database_digest()
        with patch(
            "branespace.app.services.extensions.management.update_setup.relevance."
            "list_activated_relevance_sources",
            return_value=declarations,
        ):
            for updates in (sources, (*sources, setup_fixture.MODEL)):
                with self.subTest(updates=updates):
                    response = self.get(ids=updates)
                    self.assertEqual(response.status_code, 200, response.text)
                    items = response.json()["items"]
                    accounts = {
                        row["owner_id"]: row for row in items if row["owner_kind"] == "connection"
                    }
                    if setup_fixture.MODEL in updates:
                        self.assertEqual(set(accounts), {record.connection_id, spare.connection_id})
                        self.assertEqual(
                            accounts[spare.connection_id]["reason_codes"],
                            ["connection_definition_changed"],
                        )
                    else:
                        self.assertEqual(set(accounts), {record.connection_id})
                    target = accounts[record.connection_id]
                    self.assertEqual(target["target"]["connection_id"], record.connection_id)
                    self.assertEqual(target["state"], "connection_review")
                    self.assertIn("indexing_connection_definition_changed", target["reason_codes"])
                    self.assertEqual(
                        [
                            (row["owner_id"], row["state"])
                            for row in items
                            if row["owner_kind"] == "semantic_indexing"
                        ],
                        [(sources[-1], "unavailable")],
                    )
                    self.assertFalse(response.json()["complete"])
                    self.assertNotIn("Private connection setting", response.text)
                    self.assertNotIn("SETUP_PRIVATE_KEY", response.text)
        self.assertEqual(self.database_digest(), before)

    def test_classifier_update_checks_other_provider_destination_before_completing_setup(self):
        destination = self.fixture.basic(model_plugin=setup_fixture.UNRELATED, name="Local model")
        unrelated = self.fixture.basic(model_plugin=setup_fixture.UNRELATED, name="Unused model")
        router = self.fixture.routing(destination)
        before = self.database_digest()
        with (
            patch.object(
                self.inspection,
                "_settings",
                return_value=({}, {setup_fixture.ROUTER: {setup_fixture.MODEL}}),
            ),
            patch.object(self.inspection, "_router", return_value=("ready", None)),
            patch(
                AUTHORITY_INSPECTION, return_value=SimpleNamespace(conjunction_active=False)
            ) as authority,
        ):
            result = self.get(ids=(setup_fixture.MODEL,))
            self.assertEqual(result.status_code, 200, result.text)
            payload = result.json()
            self.assertFalse(payload["complete"])
            rows = {row["owner_id"]: row for row in payload["items"]}
            self.assertEqual(set(rows), {router.profile_id, destination.preset_id})
            self.assertNotIn(unrelated.preset_id, rows)
            self.assertEqual(rows[router.profile_id]["state"], "ready")
            target = rows[destination.preset_id]
            self.assertEqual(target["state"], "permissions")
            self.assertEqual(target["target"]["profile_id"], destination.preset_id)
            self.assertEqual(target["target"]["profile_revision"], destination.revision)
            self.assertEqual(
                target["target"]["family"], setup_fixture.AGENT_RUN_COMPOSITION_PRESET_FAMILY
            )
            self.assertEqual(authority.call_count, 1)
            self.assertEqual(
                authority.call_args.kwargs["execution_profile"],
                "agent.run.single_move.conversation_history.model_only.v1",
            )
            authority.return_value = SimpleNamespace(conjunction_active=True)
            refreshed = self.get(ids=(setup_fixture.MODEL,))
            self.assertEqual(refreshed.status_code, 200, refreshed.text)
            self.assertTrue(refreshed.json()["complete"])
        self.assertEqual(self.database_digest(), before)

    def test_real_settings_release_review_is_fresh_filtered_and_never_writes(self):
        saved = self.fixture.plugin(setup_fixture.MODEL)
        self.fixture.plugin(setup_fixture.UNRELATED)
        self.fixture.upgrade(setup_fixture.MODEL)
        before = self.database_digest()
        result = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        payload = result.json()
        self.assertFalse(payload["complete"])
        self.assertEqual(payload["checked_owner_count"], 1)
        row = payload["items"][0]
        self.assertEqual(
            (row["owner_kind"], row["owner_id"]), ("plugin_settings", setup_fixture.MODEL)
        )
        self.assertEqual(row["state"], "settings_review")
        self.assertEqual(row["reason_codes"], ["settings_release_changed"])
        self.assertNotIn("Saved private setting", result.text)
        self.assertEqual(self.database_digest(), before)

        self.assertEqual(self.reviews.mock_calls, [])

        replace_plugin_settings(
            storage_provider=self.fixture.provider,
            home=self.fixture.home,
            plugin_source_roots=(self.fixture.sources,),
            plugin_id=setup_fixture.MODEL,
            settings={"label": "New private setting"},
            expected_revision=saved.revision,
            command_origin="local.cli",
        )
        before = self.database_digest()
        refreshed = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(refreshed.status_code, 200, refreshed.text)
        self.assertTrue(refreshed.json()["complete"])
        self.assertEqual(refreshed.json()["items"][0]["state"], "ready")
        self.assertNotIn("New private setting", refreshed.text)
        self.assertEqual(self.database_digest(), before)

    def test_retained_relevance_dependency_is_reported_without_starting_or_changing_work(self):
        record = retained_relevance(self.fixture, setup_fixture.MODEL)
        source_id = record.authorization.payload["source_plugin_id"]
        owner = relevance_owner(record)
        self.inspection.maintenance = owner
        before = self.database_digest()
        result = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(result.status_code, 200, result.text)
        row = next(
            item for item in result.json()["items"] if item["owner_kind"] == "semantic_indexing"
        )
        self.assertEqual(row["owner_id"], source_id)
        self.assertEqual(row["state"], "permissions")
        self.assertEqual(set(row["dependency_plugin_ids"]), {source_id, setup_fixture.MODEL})
        self.assertFalse(result.json()["complete"])
        owner.inspect.assert_called_once_with(source_plugin_ids=frozenset({source_id}))
        self.assertEqual(self.database_digest(), before)

    def test_cold_catalog_filters_unrelated_update_but_keeps_computer_dependents(self):
        agent = self.agent()
        router = self.fixture.routing(
            agent, family=SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
        )
        plugin_id = setup_fixture.UNRELATED
        self.fixture.plugin(plugin_id)
        before = self.database_digest()
        with patch.object(self.inspection, "_router", return_value=("ready", None)) as router_check:
            unrelated = self.get(ids=(plugin_id,))
            self.assertEqual(unrelated.status_code, 200, unrelated.text)
            self.assertTrue(unrelated.json()["complete"])
            self.assertFalse(
                any(
                    row["owner_kind"] in {"agent_profile", "routing_profile"}
                    for row in unrelated.json()["items"]
                )
            )
            router_check.assert_not_called()
            self.reviews.inspect_status.assert_not_called()

            # An inert current source contribution identifies a computer-provider update.
            manifest = self.fixture.manifests[plugin_id]
            manifest["capabilities"]["provides"] = [
                {"name": "computer.execute", "risk_class": "critical"}
            ]
            (self.fixture.sources / plugin_id / "plugin.json").write_text(json.dumps(manifest))
            computer = self.get(ids=(plugin_id,))
            self.assertEqual(computer.status_code, 200, computer.text)
            rows = {row["owner_id"]: row for row in computer.json()["items"]}
            self.assertEqual(rows[agent.preset_id]["state"], "unavailable")
            self.assertIn(router.profile_id, rows)
            self.assertFalse(computer.json()["complete"])
            router_check.assert_called_once()
            self.reviews.inspect_status.assert_not_called()
            path = self.fixture.sources / plugin_id / "plugin.json"
            for unavailable in ("absent", "malformed"):
                with self.subTest(manifest=unavailable):
                    if unavailable == "absent":
                        path.unlink()
                    else:
                        path.write_text("{ malformed")
                    unknown = self.get(ids=(plugin_id,))
                    self.assertEqual(unknown.status_code, 200, unknown.text)
                    rows = {row["owner_id"]: row for row in unknown.json()["items"]}
                    self.assertEqual(rows[agent.preset_id]["state"], "unavailable")
                    self.assertIn(router.profile_id, rows)
                    self.assertFalse(unknown.json()["complete"])
                    self.reviews.inspect_status.assert_not_called()
            self.assertEqual(router_check.call_count, 3)
        self.assertEqual(self.database_digest(), before)

    def test_agent_permission_owner_receives_exact_saved_revision_controls_and_surface(self):
        agent = self.agent()
        before = self.database_digest()
        for statuses, expected in (
            (("active", "missing"), "permissions"),
            (("active", "active"), "ready"),
        ):
            with self.subTest(statuses=statuses):
                self.reviews.inspect_status.return_value = self.grants(*statuses)
                result = self.get(ids=(setup_fixture.MODEL,))
                self.assertEqual(result.status_code, 200, result.text)
                (row,) = result.json()["items"]
                self.assertEqual(row["state"], expected)
                self.assertEqual(row["owner_kind"], "agent_profile")
                self.assertEqual(row["target"]["profile_id"], agent.preset_id)
                self.assertEqual(row["target"]["profile_revision"], agent.revision)
                self.assertEqual(
                    row["target"]["family"], SEQUENTIAL_AGENT_RUN_FUNCTION_TOOL_PRESET_FAMILY
                )
                self.reviews.inspect_status.assert_called_with(
                    authority_scope=self.scope,
                    shell_origin=ORIGIN,
                    presenter_session_id=PRESENTER,
                    preset_id=agent.preset_id,
                    expected_revision=agent.revision,
                    computer_allowance=16,
                    delegation_lifetime_seconds=1800,
                )
        self.assertEqual(self.database_digest(), before)

    def test_missing_controls_do_not_guess_an_agent_permission_review(self):
        self.agent()
        result = self.get(ids=(setup_fixture.MODEL,), controls=False)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()["items"][0]["state"], "unavailable")
        self.reviews.inspect_status.assert_not_called()

    def test_unavailable_agent_owner_does_not_hide_ready_basic_or_other_agent(self):
        basic = self.fixture.basic()
        failed = self.agent(name="Unavailable Agent")
        healthy = self.agent(name="Healthy Agent")

        def review(**query):
            if query["preset_id"] == failed.preset_id:
                raise RuntimeError("private exception detail")
            return self.grants("active")

        self.reviews.inspect_status.side_effect = review
        before = self.database_digest()
        with patch(AUTHORITY_INSPECTION, return_value=SimpleNamespace(conjunction_active=True)):
            result = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            {row["owner_id"]: row["state"] for row in result.json()["items"]},
            {basic.preset_id: "ready", failed.preset_id: "unavailable", healthy.preset_id: "ready"},
        )
        self.assertFalse(result.json()["complete"])
        self.assertNotIn("private exception detail", result.text)
        self.assertEqual(self.database_digest(), before)

    def test_authority_and_presenter_are_checked_before_owner_work_and_after_read(self):
        self.agent()
        self.verifier.allowed = False
        denied = self.client.get(PATH + "?unknown=secret-fixture", headers=HEADERS)
        self.assertEqual(denied.status_code, 401)
        self.reviews.inspect_status.assert_not_called()
        self.registry.resolve_active_successor.assert_not_called()
        self.verifier.allowed = True
        invalid_origin = self.client.get(
            PATH, headers=HEADERS | {"Origin": "http://127.0.0.1:5174"}
        )
        self.assertEqual(invalid_origin.status_code, 503)
        self.reviews.inspect_status.assert_not_called()
        self.registry.resolve_active_successor.side_effect = [object(), None]
        result = self.get()
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("items", result.json())
        self.reviews.inspect_status.assert_called_once()

    def test_inventory_read_failure_is_unavailable_without_changes_or_private_diagnostics(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        self.fixture.plugin(setup_fixture.MODEL)
        before = self.database_digest()
        with self.fixture.provider.session(readonly=True) as session:
            settings_type = type(session.settings)
        with patch.object(
            settings_type,
            "get",
            side_effect=ConversationStorageError("Private backend diagnostic"),
        ):
            response = self.get(ids=(setup_fixture.MODEL,))
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("Private backend diagnostic", response.text)
        self.assertEqual(self.database_digest(), before)

    def test_query_is_closed_and_only_get_can_inspect(self):
        for query in (
            "unknown=fixture",
            "updated_plugin_id=a&updated_plugin_id=a",
            "computer_allowance=16",
            "delegation_lifetime_seconds=1800",
            "computer_allowance=-1&delegation_lifetime_seconds=1800",
            "computer_allowance=16&delegation_lifetime_seconds=0",
            "computer_allowance=16&computer_allowance=17&delegation_lifetime_seconds=1800",
            f"focus_turn_id={TURN}",
        ):
            with self.subTest(query=query):
                response = self.client.get(PATH + "?" + query, headers=HEADERS)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            self.client.request("GET", PATH, headers=HEADERS, content="{}").status_code, 422
        )
        self.assertEqual(self.client.post(PATH, headers=HEADERS, json={}).status_code, 405)
        self.registry.resolve_active_successor.assert_not_called()
        self.assertEqual(self.reviews.mock_calls, [])

    def test_read_only_query_keeps_selected_plugins_and_optional_focus_exact(self):
        with patch.object(self.inspection, "inspect", wraps=self.inspection.inspect) as inspect:
            result = self.client.get(
                PATH,
                params=[
                    ("updated_plugin_id", setup_fixture.MODEL),
                    ("updated_plugin_id", setup_fixture.AGENT),
                    ("focus_session_id", SESSION),
                    ("focus_turn_id", TURN),
                ],
                headers=HEADERS,
            )
        self.assertEqual(result.status_code, 200, result.text)
        inspect.assert_called_once_with(
            updated_plugin_ids=(setup_fixture.MODEL, setup_fixture.AGENT),
            computer_allowance=None,
            delegation_lifetime_seconds=None,
            focus_session_id=SESSION,
            focus_turn_id=TURN,
            authority_scope=self.scope,
            shell_origin=ORIGIN,
            presenter_session_id=PRESENTER,
        )


class MountedUpdateSetupAgentTests(unittest.TestCase):
    harness = profile_fixture.FunctionToolProfilePreparationTests.harness
    arguments = profile_fixture.FunctionToolProfilePreparationTests.arguments
    web_review = profile_fixture.FunctionToolProfilePreparationTests.web_review

    def test_real_status_owner_does_not_retain_reviews_or_exhaust_manual_review_capacity(self):
        harness = self.harness()
        registry, reviews, _, request = self.web_review(harness)
        inspection = UpdateSetupInspection(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            function_tool_reviews=reviews,
        )
        endpoint = AppUpdateSetupEndpoint(
            inspection=inspection,
            presenter_registry=registry,
            shell_origin=request["shell_origin"],
            mounted_runtime=harness.mounted,
        )
        client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(
                        authority_scope=request["authority_scope"]
                    ),
                    update_setup_endpoint=endpoint,
                )
            )
        )
        self.addCleanup(client.close)
        # Browsers omit Origin on same-origin GET; presenter binding is server-owned.
        headers = {
            "Authorization": HEADERS["Authorization"],
            "Branespace-Presenter-Session-Id": request["presenter_session_id"],
        }
        params = {
            "updated_plugin_id": harness.preset.document.model_provider_plugin_id,
            "computer_allowance": request["computer_allowance"],
            "delegation_lifetime_seconds": request["delegation_lifetime_seconds"],
        }
        before = hashlib.sha256(harness.connection.serialize()).hexdigest()
        resources = harness.mounted.computer_resources
        preparations = set(resources._preparations)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("status performed DNS")),
            patch("subprocess.Popen", side_effect=AssertionError("status started a worker")),
        ):
            for _ in range(2):
                result = client.get(PATH, params=params, headers=headers)
                self.assertEqual(result.status_code, 200, result.text)
                row = next(
                    item
                    for item in result.json()["items"]
                    if item["owner_id"] == harness.preset.preset_id
                )
                self.assertEqual(row["state"], "permissions")
                self.assertEqual(row["target"]["profile_revision"], harness.preset.revision)
                self.assertEqual(reviews._reviews, {})
                self.assertEqual(set(resources._preparations), preparations)

            for overridden, expected in (
                ({"Origin": "http://127.0.0.1:5174"}, 503),
                ({"Origin": "malformed"}, 401),
                ({"Branespace-Presenter-Session-Id": PRESENTER}, 503),
            ):
                with self.subTest(headers=overridden):
                    refused = client.get(PATH, params=params, headers=headers | overridden)
                    self.assertEqual(refused.status_code, expected, refused.text)
                    self.assertEqual(reviews._reviews, {})
            absent_presenter = client.get(
                PATH, params=params, headers={"Authorization": headers["Authorization"]}
            )
            self.assertEqual(absent_presenter.status_code, 422, absent_presenter.text)
            absent_bearer = client.get(
                PATH,
                params=params,
                headers={"Branespace-Presenter-Session-Id": request["presenter_session_id"]},
            )
            self.assertEqual(absent_bearer.status_code, 401, absent_bearer.text)

            manual = reviews.inspect(**request)
            retained = dict(reviews._reviews)
            self.assertEqual(set(retained), {manual.inspection.grant_requirements_snapshot_id})
            with patch.object(function_tool_grant_reviews, "_MAX_REVIEWS", 1):
                result = client.get(PATH, params=params, headers=headers)
            self.assertEqual(result.status_code, 200, result.text)
            row = next(
                item
                for item in result.json()["items"]
                if item["owner_id"] == harness.preset.preset_id
            )
            self.assertEqual(row["state"], "permissions")
            self.assertEqual(reviews._reviews, retained)
        self.assertEqual(hashlib.sha256(harness.connection.serialize()).hexdigest(), before)
        self.assertEqual(harness.requests(), [])
        self.assertFalse(harness.computer_calls.exists())
        self.assertEqual(set(resources._preparations), preparations)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLHttpUpdateSetupTests(HttpUpdateSetupTests):
    fixture_type = setup_fixture.PostgreSQLUpdateSetupInspectionTests

    def database_digest(self):
        from psycopg import sql

        digest = hashlib.sha256()
        with self.fixture.provider.session(readonly=True) as session, session.read_snapshot():
            tables = session._connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = %s ORDER BY tablename",
                (self.fixture.destination.namespace,),
            ).fetchall()
            for row in tables:
                digest.update(row["tablename"].encode())
                rows = session._connection.execute(
                    sql.SQL("SELECT to_jsonb(t)::text AS value FROM {} AS t ORDER BY 1").format(
                        sql.Identifier(row["tablename"])
                    )
                ).fetchall()
                for value in rows:
                    digest.update(value["value"].encode())
                    digest.update(b"\n")
        return digest.hexdigest()
