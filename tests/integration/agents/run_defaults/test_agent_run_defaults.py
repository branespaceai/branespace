"""Real local HTTP settings lifecycle; saved defaults never confer Run authority."""

import json
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_runs.defaults import AppAgentRunDefaultsEndpoint
from branespace.app.services.agents.runs.defaults import (
    AgentRunDefaultsConflict,
    AgentRunDefaultsRejected,
    inspect_agent_run_defaults,
    replace_agent_run_defaults,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.settings.store import SQLiteSettingsStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.settings.service import SettingsService
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService

PATH = "/api/v1/agent-run-defaults"
HEADERS = {"Authorization": "Bearer disposable-defaults-authority"}
BASELINE = {
    "computer_allowance": 16,
    "delegation_lifetime_seconds": 1800,
    "response_operators": None,
}
CUSTOM = {
    "computer_allowance": 7,
    "delegation_lifetime_seconds": 600,
    "response_operators": ["example.filter.one", "example.filter.two", "example.filter.one"],
}


class AgentRunDefaultsHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.template = TemporaryDirectory()
        cls.template_home = Path(cls.template.name)
        initialize_database(cls.template_home)

    @classmethod
    def tearDownClass(cls):
        cls.template.cleanup()

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        database_path(self.home).parent.mkdir()
        shutil.copyfile(database_path(self.template_home), database_path(self.home))
        self.endpoint = AppAgentRunDefaultsEndpoint(app_home=self.home)
        self.services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=FakeAuthorityVerifier(),
            agent_run_defaults_endpoint=self.endpoint,
        )
        self.client = TestClient(create_asgi_app(services=self.services))
        self.addCleanup(self.client.close)

    def put(self, values, revision=None):
        return self.client.put(
            PATH, headers=HEADERS, json={"expected_revision": revision, "defaults": values}
        )

    def events(self):
        with closing(connect_readonly_database(database_path(self.home))) as db:
            return tuple(
                db.execute("SELECT event_type, payload_json FROM events ORDER BY sequence")
            )

    def test_absent_read_is_pure_and_save_survives_fresh_endpoint_and_cas(self):
        response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "schema_id": "agent.run.defaults.v1",
                "revision": None,
                "defaults": BASELINE,
            },
        )
        self.assertEqual(self.events(), ())
        saved = self.put(CUSTOM)
        self.assertEqual(saved.status_code, 200, saved.text)
        revision = saved.json()["revision"]
        self.assertGreater(revision, 0)
        recovered = AppAgentRunDefaultsEndpoint(app_home=self.home).inspect()
        self.assertEqual((recovered.revision, recovered.defaults), (revision, CUSTOM))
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
                "scope_type": "app",
                "scope_id": "agentic_engine",
                "key": "run_defaults.v1",
                "value": BASELINE,
            },
        )

    def test_production_composition_binds_authenticated_defaults_to_selected_home(self):
        from branespace.app.server.application.main import create_server_app

        with (
            patch(
                "branespace.app.server.application.main.AppAgentRunDefaultsEndpoint",
                wraps=AppAgentRunDefaultsEndpoint,
            ) as endpoint,
            patch(
                "branespace.app.server.application.main."
                "generate_local_http_command_authority_token",
                return_value="disposable-defaults-authority",
            ),
            patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS")),
        ):
            app = create_server_app(app_home=self.home)
            endpoint.assert_called_once_with(app_home=self.home)
            client = TestClient(app)
            self.addCleanup(client.close)
            self.assertEqual(client.get(PATH).status_code, 401)
            self.assertEqual(client.put(PATH, content="PRIVATE_NOT_JSON").status_code, 401)
            response = client.get(PATH, headers=HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["defaults"], BASELINE)
            self.assertIsNone(response.json()["revision"])
        self.assertEqual(self.events(), ())

    def test_initial_baseline_is_saved_and_empty_filter_selection_remains_distinct(self):
        first = self.put(BASELINE).json()
        self.assertIsInstance(first["revision"], int)
        selected = self.put(BASELINE | {"response_operators": []}, first["revision"])
        self.assertEqual(selected.status_code, 200)
        self.assertEqual(selected.json()["defaults"]["response_operators"], [])
        self.assertGreater(selected.json()["revision"], first["revision"])

    def test_closed_ranges_and_identifiers_reject_before_write(self):
        for update in (
            {"computer_allowance": True},
            {"computer_allowance": 0},
            {"computer_allowance": 17},
            {"computer_allowance": 1.0},
            {"delegation_lifetime_seconds": 3601},
            {"response_operators": ["bad provider"]},
            {"response_operators": ["x"] * 33},
            {"response_operators": ["x" * 256]},
            {"response_operators": "example.filter"},
            {"extra": True},
        ):
            with self.subTest(update=update):
                self.assertEqual(self.put(BASELINE | update).status_code, 422)
        self.assertEqual(self.put(BASELINE, True).status_code, 422)
        self.assertEqual(self.put(BASELINE, 2**53).status_code, 422)
        self.assertEqual(self.events(), ())
        with self.assertRaises(AgentRunDefaultsRejected):
            replace_agent_run_defaults(
                home=self.home, expected_revision=None, defaults=BASELINE, command_origin="plugin"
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
            json={"expected_revision": None, "defaults": BASELINE},
        )
        self.assertEqual(response.status_code, 422)
        raw = json.dumps({"expected_revision": None, "defaults": BASELINE})
        duplicate = raw.replace(
            '"expected_revision": null', '"expected_revision": null, "expected_revision": 1'
        )
        self.assertEqual(self.client.put(PATH, headers=HEADERS, content=duplicate).status_code, 400)
        self.assertEqual(
            self.client.put(PATH, headers=HEADERS, content="x" * 20_000).status_code, 413
        )
        self.assertEqual(self.events(), ())

    def test_projection_corruption_never_becomes_defaults_or_a_repair_write(self):
        saved = self.put(CUSTOM).json()
        with closing(connect_existing_database(database_path(self.home))) as db:
            db.execute("UPDATE settings SET value_json = ?", (json.dumps(BASELINE),))
        before = self.events()
        read = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(read.status_code, 503)
        self.assertEqual(read.json()["detail"], "agent_run_defaults_unavailable")
        self.assertEqual(self.put(BASELINE, saved["revision"]).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_concurrent_same_revision_has_one_winner(self):
        barrier = Barrier(2)

        def attempt(allowance):
            barrier.wait()
            try:
                return replace_agent_run_defaults(
                    home=self.home,
                    expected_revision=None,
                    defaults=BASELINE | {"computer_allowance": allowance},
                    command_origin="local.http",
                )
            except AgentRunDefaultsConflict:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            a, b = pool.submit(attempt, 2), pool.submit(attempt, 3)
            values = (a.result(), b.result())
        self.assertEqual(sum(value is not None for value in values), 1)
        self.assertEqual(len(self.events()), 1)

    def test_consistent_invalid_document_is_not_silently_replaced(self):
        self.assertEqual(self.put(BASELINE).status_code, 200)
        invalid = BASELINE | {"computer_allowance": 99}
        with closing(connect_existing_database(database_path(self.home))) as db:
            # A generic setting is valid JSON but invalid for this closed host key.
            SettingsService(
                settings=SQLiteSettingsStore(db),
                events=SQLiteEventStore(db),
                transactions=SQLiteUnitOfWork(db),
            ).set(
                scope_type="app",
                scope_id="agentic_engine",
                key="run_defaults.v1",
                value=invalid,
                actor_id="local.node.operator",
            )
            revision = db.execute("SELECT max(sequence) FROM events").fetchone()[0]
        before = self.events()
        self.assertEqual(self.client.get(PATH, headers=HEADERS).status_code, 503)
        self.assertEqual(self.put(BASELINE, revision).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_unknown_commit_is_inspectable_and_never_retried(self):
        real_transaction = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain(unit):
            with real_transaction(unit) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement lost")

        with patch.object(SQLiteUnitOfWork, "transaction", uncertain):
            response = self.put(CUSTOM)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_defaults_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        inspected = inspect_agent_run_defaults(home=self.home)
        self.assertEqual(inspected.defaults.value(), CUSTOM)
        self.assertEqual(self.put(CUSTOM).status_code, 409)
        self.assertEqual(len(self.events()), 1)

    def test_database_or_unconfigured_service_errors_never_fallback(self):
        with patch(
            "branespace.app.services.agents.runs.defaults.service.connect_readonly_database",
            side_effect=OSError("synthetic private failure"),
        ):
            response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        with TestClient(
            create_asgi_app(services=replace(self.services, agent_run_defaults_endpoint=None))
        ) as client:
            self.assertEqual(client.get(PATH, headers=HEADERS).status_code, 503)

    def test_failed_post_commit_acknowledgement_stays_unknown(self):
        with patch(
            "branespace.app.services.agents.runs.defaults.service._snapshot", side_effect=ValueError
        ):
            response = self.put(BASELINE)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_defaults_outcome_unknown")
        saved = self.client.get(PATH, headers=HEADERS).json()
        self.assertIsInstance(saved["revision"], int)
        with patch.object(
            self.endpoint, "replace", return_value=SimpleNamespace(revision=None, defaults=BASELINE)
        ):
            response = self.put(BASELINE, saved["revision"])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "agent_run_defaults_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
