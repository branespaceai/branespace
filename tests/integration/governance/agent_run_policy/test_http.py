"""Authenticated capability policy lifecycle, canonical revisions, and failure handling."""

import asyncio
import json
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.governance.agent_run_policy import (
    AppAgentRunPolicyEndpoint,
)
from branespace.app.services.governance.agent_run_policy import (
    AgentRunPolicyRejected,
    inspect_agent_run_policy,
    replace_agent_run_policy,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.agent_run_policy import (
    MAX_EXACT_INTEGER,
    agent_run_policy_from_value,
    agent_run_policy_schema,
)
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

PATH = "/api/v1/agent-run-policy"
HEADERS = {"Authorization": "Bearer disposable-policy-authority"}
BASELINE = {
    "maximum_model_rounds": 33,
}
CUSTOM = {
    "maximum_model_rounds": 60,
}


class AgentRunPolicyHttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        initialize_selected_core(self.home)
        self.endpoint = AppAgentRunPolicyEndpoint(app_home=self.home)
        self.addCleanup(self.endpoint.close)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            agent_run_policy_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def put(self, values, revision=None):
        return self.client.put(
            PATH, headers=HEADERS, json={"expected_revision": revision, "policy": values}
        )

    def events(self):
        with closing(connect_readonly_database(database_path(self.home))) as db:
            return tuple(
                db.execute(
                    "SELECT event_type, payload_json FROM events "
                    "WHERE event_type = 'kernel.setting.set' ORDER BY sequence"
                )
            )

    def test_absent_read_is_pure_and_save_survives_fresh_endpoint_and_cas(self):
        response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_id": "agent.run.policy.v1",
                "revision": None,
                "capability_name": "agent.run",
                "authority_profile_id": "agent.run.policy.execution.v1",
                "policy": BASELINE,
                "policy_schema": agent_run_policy_schema(),
            },
        )
        self.assertEqual(self.events(), ())
        saved = self.put(CUSTOM)
        self.assertEqual(saved.status_code, 200, saved.text)
        revision = saved.json()["revision"]
        self.assertGreater(revision, 0)
        with AppAgentRunPolicyEndpoint(app_home=self.home) as reopened:
            recovered = reopened.inspect()
        self.assertEqual((recovered.revision, recovered.policy), (revision, CUSTOM))
        self.assertEqual(self.put(BASELINE).status_code, 409)
        self.assertEqual(self.put(CUSTOM, revision).json(), saved.json())
        self.assertEqual(len(self.events()), 1)
        replaced = self.put(BASELINE, revision)
        self.assertEqual(replaced.status_code, 200)
        self.assertGreater(replaced.json()["revision"], revision)
        self.assertEqual([row[0] for row in self.events()], ["kernel.setting.set"] * 2)
        payload = json.loads(self.events()[-1][1])
        self.assertEqual(
            payload,
            {
                "scope_type": "capability_policy",
                "scope_id": "agent.run",
                "key": "execution.v1",
                "value": BASELINE,
            },
        )

    def test_policy_schema_is_read_only_and_matches_owner_validation(self):
        response = self.client.get(PATH, headers=HEADERS)
        schema = response.json()["policy_schema"]
        self.assertEqual(schema, agent_run_policy_schema())
        self.assertEqual(schema["type"], "object")
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(set(schema["required"]), set(BASELINE))
        self.assertEqual(set(schema["properties"]), set(BASELINE))
        for name, definition in schema["properties"].items():
            self.assertEqual(set(definition), {"type", "title", "description", "minimum"})
            self.assertEqual(definition["type"], "integer")
            self.assertTrue(definition["title"])
            self.assertTrue(definition["description"])
            for value in (definition["minimum"], CUSTOM[name], MAX_EXACT_INTEGER):
                values = BASELINE | {name: value}
                self.assertEqual(agent_run_policy_from_value(values).value(), values)
            for value in (
                definition["minimum"] - 1,
                MAX_EXACT_INTEGER + 1,
                True,
                float(definition["minimum"]),
            ):
                values = BASELINE | {name: value}
                with self.subTest(name=name, value=value):
                    with self.assertRaises(ValueError):
                        agent_run_policy_from_value(values)
                    self.assertEqual(self.put(values).status_code, 422)

        modified = agent_run_policy_schema()
        modified["properties"]["maximum_model_rounds"]["maximum"] = 100_000
        self.assertEqual(agent_run_policy_schema(), schema)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy_schema"], schema)
        self.assertEqual(
            self.client.put(
                PATH,
                headers=HEADERS,
                json={"expected_revision": None, "policy": BASELINE, "policy_schema": modified},
            ).status_code,
            422,
        )
        self.assertEqual(self.put(BASELINE | {"policy_schema": modified}).status_code, 422)
        self.assertEqual(self.events(), ())
        self.assertEqual(self.put(CUSTOM).json()["policy_schema"], schema)

    def test_schema_projection_failure_after_write_stays_unknown(self):
        with patch(
            "branespace.surfaces.http.features.governance.agent_run_policy."
            "routes.agent_run_policy_schema",
            side_effect=ValueError("unavailable schema projection"),
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)

    def test_production_composition_binds_authenticated_policy_to_selected_home(self):
        from branespace.app.server.application.main import create_server_app

        with (
            patch(
                "branespace.app.server.application.main.AppAgentRunPolicyEndpoint",
                wraps=AppAgentRunPolicyEndpoint,
            ) as endpoint,
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="disposable-policy-authority",
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")),
        ):
            app = create_server_app(app_home=self.home)
            endpoint.assert_called_once()
            self.assertEqual(endpoint.call_args.kwargs["app_home"], self.home)
            self.assertIsNotNone(endpoint.call_args.kwargs["storage_provider"])
            with TestClient(app) as client:
                self.assertEqual(client.get(PATH).status_code, 401)
                self.assertEqual(client.put(PATH, content="PRIVATE_NOT_JSON").status_code, 401)
                response = client.get(PATH, headers=HEADERS)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["policy"], BASELINE)
                self.assertIsNone(response.json()["revision"])
        self.assertEqual(self.events(), ())

    def test_closed_ranges_and_identifiers_reject_before_write(self):
        for update in (
            {"maximum_model_rounds": True},
            {"maximum_model_rounds": 0},
            {"maximum_model_rounds": MAX_EXACT_INTEGER + 1},
            {"maximum_model_rounds": 1.0},
            {"extra": True},
        ):
            with self.subTest(update=update):
                self.assertEqual(self.put(BASELINE | update).status_code, 422)
        self.assertEqual(self.put(BASELINE, True).status_code, 422)
        self.assertEqual(self.put(BASELINE, 2**53).status_code, 422)
        self.assertEqual(self.events(), ())
        with self.assertRaises(AgentRunPolicyRejected):
            replace_agent_run_policy(
                home=self.home, expected_revision=None, policy=BASELINE, command_origin="plugin"
            )
        self.assertEqual(self.events(), ())

    def test_authority_precedes_body_and_nonclosed_transport_is_rejected(self):
        with patch.object(
            self.endpoint, "replace", side_effect=AssertionError("untrusted dispatch")
        ):
            self.assertEqual(self.client.put(PATH, content="x" * 20_000).status_code, 401)
        self.assertEqual(
            self.client.get(PATH + "?scope_id=other", headers=HEADERS).status_code, 422
        )
        self.assertEqual(
            self.client.request("GET", PATH, headers=HEADERS, content="{}").status_code, 422
        )
        response = self.client.put(
            PATH,
            headers=HEADERS | {"Idempotency-Key": "unaccepted"},
            json={"expected_revision": None, "policy": BASELINE},
        )
        self.assertEqual(response.status_code, 422)
        raw = json.dumps({"expected_revision": None, "policy": BASELINE})
        duplicate = raw.replace(
            '"expected_revision": null', '"expected_revision": null, "expected_revision": 1'
        )
        self.assertEqual(self.client.put(PATH, headers=HEADERS, content=duplicate).status_code, 400)
        self.assertEqual(
            self.client.put(PATH, headers=HEADERS, content="x" * 20_000).status_code, 413
        )
        self.assertEqual(self.events(), ())

    def test_unknown_commit_is_inspectable_and_never_retried(self):
        real_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain(unit, *, defer_unstarted: bool = False):
            with real_transaction(unit, defer_unstarted=defer_unstarted) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement lost")

        with patch.object(SQLiteUnitOfWork, "transaction", uncertain):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        inspected = inspect_agent_run_policy(home=self.home)
        self.assertEqual(inspected.policy.value(), CUSTOM)
        self.assertEqual(self.put(CUSTOM).status_code, 409)
        self.assertEqual(len(self.events()), 1)

    def test_database_or_unconfigured_service_errors_never_fallback(self):
        with patch(
            "branespace.app.server.features.governance.agent_run_policy.endpoint.select_core_storage",
            side_effect=OSError("synthetic private failure"),
        ):
            response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        with TestClient(
            create_asgi_app(services=replace(self.services, agent_run_policy_endpoint=None))
        ) as client:
            self.assertEqual(client.get(PATH, headers=HEADERS).status_code, 503)

    def test_invalid_write_acknowledgement_stays_unknown(self):
        saved = self.put(BASELINE).json()
        self.assertIsInstance(saved["revision"], int)
        with patch.object(
            self.endpoint, "replace", return_value=SimpleNamespace(revision=None, policy=BASELINE)
        ):
            response = self.put(BASELINE, saved["revision"])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)

    def test_post_commit_projection_failure_stays_unknown(self):
        operation = replace_agent_run_policy

        def lost_projection(**arguments):
            result = operation(**arguments)
            return SimpleNamespace(revision=result.revision, policy=None)

        with patch(
            "branespace.app.server.features.governance.agent_run_policy.endpoint."
            "replace_agent_run_policy",
            side_effect=lost_projection,
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)
        self.assertEqual(len(self.events()), 1)

    def test_response_encoding_failure_after_commit_stays_unknown(self):
        with patch(
            "branespace.surfaces.http.features.governance.agent_run_policy.routes.no_store_model",
            side_effect=RuntimeError("synthetic encoding failure"),
        ):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)

    def test_cancelled_write_acknowledgement_stays_unknown(self):
        operation = self.endpoint.replace

        def cancelled_after_commit(**arguments):
            operation(**arguments)
            raise asyncio.CancelledError

        with patch.object(self.endpoint, "replace", side_effect=cancelled_after_commit):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_policy_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(self.client.get(PATH, headers=HEADERS).json()["policy"], CUSTOM)
