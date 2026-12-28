"""Response-construction preferences have separate canonical custody and no authority."""

import unittest
from contextlib import closing, contextmanager
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.response_construction_selection import (
    AppResponseConstructionSelectionEndpoint,
)
from branespace.app.services.agents.construction.response_selection import (
    ResponseConstructionSelectionRejected,
    replace_response_construction_selection,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import initialized_home

PATH = "/api/v1/response-construction-selection"
HEADERS = {"Authorization": "Bearer disposable-authority"}


class ResponseConstructionSelectionHttpTests(unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(TemporaryDirectory()))
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))
        with closing(connect_readonly_database(database_path(self.home))) as db:
            self.initial_events = tuple(
                db.execute("SELECT payload_json FROM events ORDER BY sequence")
            )
        self.endpoint = AppResponseConstructionSelectionEndpoint(storage_provider=self.provider)
        self.client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(
                        KernelStatus(
                            checks=(
                                StatusCheck(name="database", state=StatusState.PASS, detail="ok"),
                            )
                        )
                    ),
                    local_http_command_authority_verifier=FakeAuthorityVerifier(),
                    response_construction_selection_endpoint=self.endpoint,
                )
            )
        )
        self.addCleanup(self.client.close)

    def put(self, operators, revision=None):
        return self.client.put(
            PATH,
            headers=HEADERS,
            json={
                "expected_revision": revision,
                "operator_provider_ids": operators,
            },
        )

    def events(self):
        with closing(connect_readonly_database(database_path(self.home))) as db:
            events = tuple(db.execute("SELECT payload_json FROM events ORDER BY sequence"))
        self.assertEqual(events[: len(self.initial_events)], self.initial_events)
        return events[len(self.initial_events) :]

    def test_auth_and_closed_validation_precede_dispatch(self):
        self.assertEqual(self.client.put(PATH, content="invalid").status_code, 401)
        for operators in ("example.a", ["bad id"], ["x"] * 33, ["x" * 256], [1]):
            with self.subTest(operators=operators):
                self.assertEqual(self.put(operators).status_code, 422)
        self.assertEqual(self.put([], True).status_code, 422)
        self.assertEqual(self.client.get(PATH + "?x=y", headers=HEADERS).status_code, 422)
        self.assertEqual(
            self.client.request("GET", PATH, headers=HEADERS, content="{}").status_code, 422
        )
        self.assertEqual(
            self.client.put(
                PATH,
                headers=HEADERS,
                content='{"expected_revision":null,"expected_revision":1,"operator_provider_ids":[]}',
            ).status_code,
            400,
        )
        with self.assertRaises(ResponseConstructionSelectionRejected):
            replace_response_construction_selection(
                storage_provider=self.provider,
                expected_revision=None,
                operator_provider_ids=[],
                command_origin="plugin",
            )
        self.assertEqual(self.events(), ())

    def test_projection_corruption_is_not_a_default_or_repaired_by_write(self):
        saved = self.put(["example.a"]).json()
        with closing(connect_existing_database(database_path(self.home))) as db:
            db.execute("UPDATE settings SET value_json = ?", ('{"operator_provider_ids":[]}',))
        before = self.events()
        self.assertEqual(self.client.get(PATH, headers=HEADERS).status_code, 503)
        self.assertEqual(self.put([], saved["revision"]).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_uncertain_commit_does_not_retry_and_can_be_inspected(self):
        original = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain(unit, **options):
            with original(unit, **options) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("lost acknowledgement")

        with patch.object(SQLiteUnitOfWork, "transaction", uncertain):
            saved = self.put(["example.a"])
        self.assertEqual(saved.status_code, 503)
        self.assertEqual(saved.json()["detail"], "response_construction_selection_outcome_unknown")
        self.assertEqual(len(self.events()), 1)
        self.assertEqual(
            self.client.get(PATH, headers=HEADERS).json()["operator_provider_ids"], ["example.a"]
        )
        self.assertEqual(self.put(["example.a"]).status_code, 409)

    def test_unexpected_transport_failure_is_sanitized_and_never_cached(self):
        with patch.object(
            self.endpoint, "inspect", side_effect=RuntimeError("PRIVATE_FAILURE_DETAIL")
        ):
            response = self.client.get(PATH, headers=HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("PRIVATE_FAILURE_DETAIL", response.text)
