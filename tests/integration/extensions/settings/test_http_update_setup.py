"""Read-only setup inspection through its HTTP surface and composed endpoint."""

from __future__ import annotations

import hashlib
import json as json
import os
import unittest
from contextlib import ExitStack, closing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from branespace.app.server.features.extensions.update_setup.endpoint import AppUpdateSetupEndpoint
from branespace.app.server.features.governance.connections.composition import AppConnectionCommand
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    resolve_activated_connection_type,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.kernel.domain.substrate.status import KernelStatus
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

ORIGIN = "http://127.0.0.1:5173"
PRESENTER = "10000000-0000-4000-8000-000000000001"
GENERATION = "10000000-0000-4000-8000-000000000002"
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
        return self.fixture.create_agent(
            replace(
                document(empty=True),
                display_name=name,
                agent_provider_id=setup_fixture.AGENT + ".default",
                agent_provider_plugin_id=setup_fixture.AGENT,
                model_provider_id=setup_fixture.MODEL + ".default",
                model_provider_plugin_id=setup_fixture.MODEL,
            )
        )

    def get(self, *, ids=(), controls=True):
        params = [("updated_plugin_id", plugin_id) for plugin_id in ids]
        if controls:
            params.extend((("computer_allowance", "16"), ("delegation_lifetime_seconds", "1800")))
        return self.client.get(PATH, params=params, headers=HEADERS)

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


class MountedUpdateSetupAgentTests(unittest.TestCase):
    harness = profile_fixture.FunctionToolProfilePreparationTests.harness
    arguments = profile_fixture.FunctionToolProfilePreparationTests.arguments
    web_review = profile_fixture.FunctionToolProfilePreparationTests.web_review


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
