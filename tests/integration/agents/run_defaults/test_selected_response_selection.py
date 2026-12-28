"""Saved response-construction preferences through each native Core provider."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from threading import Barrier, Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.response_construction_selection import (
    AppResponseConstructionSelectionEndpoint,
)
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.onboarding import test_selected_server as server
from tests.integration.substrate.status import test_selected_notifications as native
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

PATH = "/api/v1/response-construction-selection"
COORDINATE = {"scope_type": "app", "scope_id": "response_construction", "key": "selection.v1"}


class CloseFailureProvider:
    def __init__(self, provider):
        self.provider = provider
        self.opens = 0

    def __bool__(self):
        return False

    @contextmanager
    def session(self, *, readonly=False):
        self.opens += 1
        with self.provider.session(readonly=readonly) as session:
            yield session
        raise OSError("private-close-sentinel")


class ResponseSelectionRouteContract:
    def http_client(self, provider=None):
        provider = self.provider if provider is None else provider
        return self.enterContext(
            TestClient(
                create_asgi_app(
                    services=HttpServices(
                        status_service=StaticStatusService(
                            KernelStatus(
                                checks=(
                                    StatusCheck(
                                        name="database", state=StatusState.PASS, detail="ok"
                                    ),
                                )
                            )
                        ),
                        local_http_command_authority_verifier=FakeAuthorityVerifier(),
                        response_construction_selection_endpoint=AppResponseConstructionSelectionEndpoint(
                            storage_provider=provider
                        ),
                    )
                ),
                headers=server.foundation.AUTHORIZATION,
            )
        )

    def save(self, client, operators, revision=None):
        return client.put(
            PATH,
            json={
                "expected_revision": revision,
                "operator_provider_ids": operators,
            },
        )

    def events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_absence_null_empty_order_and_noop_keep_their_canonical_meaning(self):
        client = self.http_client()
        before = self.events()
        self.assertIsNone(client.get(PATH).json()["revision"])
        self.assertEqual(self.events(), before)
        revision = None
        for operators in (None, [], ["example.a", "example.b", "example.a"]):
            saved = self.save(client, operators, revision)
            self.assertEqual(saved.status_code, 200, saved.text)
            self.assertIsNotNone(saved.json()["revision"])
            self.assertNotEqual(saved.json()["revision"], revision)
            revision = saved.json()["revision"]
            reopened = self.http_client(self.reopen())
            self.assertEqual(reopened.get(PATH).json(), saved.json())
            current_events = self.events()
            same = self.save(client, operators, revision)
            self.assertEqual(same.json(), saved.json())
            self.assertEqual(self.events(), current_events)
        self.assertEqual(self.events()[: len(before)], before)
        self.assertEqual(len(self.events()) - len(before), 3)
        self.assertEqual(
            dict(self.events()[-1].payload),
            COORDINATE
            | {"value": {"operator_provider_ids": ["example.a", "example.b", "example.a"]}},
        )

    def test_concurrent_http_replacement_has_one_canonical_winner(self):
        clients = [self.http_client(self.reopen()) for _ in range(2)]
        before = self.events()
        barrier = Barrier(2)

        def save(index):
            barrier.wait(timeout=10)
            return self.save(clients[index], [("example.a", "example.b")[index]])

        with ThreadPoolExecutor(max_workers=2) as pool:
            pending = [pool.submit(save, index) for index in range(2)]
            responses = [item.result(timeout=15) for item in pending]
        self.assertEqual(
            sorted(r.status_code for r in responses), [200, 409], [r.text for r in responses]
        )
        winner = next(r.json() for r in responses if r.status_code == 200)
        self.assertEqual(clients[0].get(PATH).json(), winner)
        self.assertEqual(len(self.events()) - len(before), 1)

    def test_snapshot_stays_coherent_while_another_writer_attempts_replacement(self):
        opened = Event()
        provider = self.provider

        class ObservedWriter:
            @contextmanager
            def session(self, *, readonly=False):
                with provider.session(readonly=readonly) as session:
                    opened.set()
                    yield session

        client = self.http_client(ObservedWriter())
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                first = session.response_construction_selection.inspect()
                pending = pool.submit(self.save, client, ["example.a"])
                self.assertTrue(opened.wait(timeout=5))
                self.assertEqual(session.response_construction_selection.inspect(), first)
            # An adapter may serialize the writer behind the stable read.
            saved = pending.result(timeout=10)
            self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.http_client().get(PATH).json(), saved.json())

    def test_projection_corruption_is_unavailable_and_cannot_be_overwritten(self):
        client = self.http_client()
        saved = self.save(client, ["example.a"]).json()
        with self.provider.session() as session, session.transaction():
            session.settings_registry.set_value(**COORDINATE, value={"operator_provider_ids": []})
        before = self.events()
        self.assertEqual(client.get(PATH).status_code, 503)
        self.assertEqual(self.save(client, [], saved["revision"]).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_legacy_canonical_values_require_their_separate_conversion(self):
        client = self.http_client()
        coordinate = {"scope_type": "app", "scope_id": "agentic_engine", "key": "run_defaults.v1"}
        value = {
            "computer_allowance": 4,
            "delegation_lifetime_seconds": 900,
            "response_operators": None,
        }
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=SETTING_EVENT_TYPE,
                source=SETTING_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=coordinate | {"value": value},
            )
            session.settings_registry.set_value(**coordinate, value=value)
        before = self.events()
        self.assertEqual(client.get(PATH).status_code, 503)
        self.assertEqual(self.save(client, []).status_code, 503)
        self.assertEqual(self.events(), before)

    def test_caller_failure_rolls_back_both_fact_and_projection(self):
        before = self.events()
        with (
            self.assertRaises(RuntimeError),
            self.provider.session() as session,
            session.transaction() as scope,
        ):
            session.response_construction_selection.replace_selection(
                expected_revision=None,
                selection=ResponseConstructionSelection(("example.a",)),
                scope=scope,
            )
            raise RuntimeError("caller failed before commit")
        self.assertEqual(self.events(), before)
        self.assertIsNone(self.http_client().get(PATH).json()["revision"])

    def test_missing_snapshot_and_foreign_participants_or_scope_are_rejected(self):
        with self.provider.session() as session, self.assertRaises(ValueError):
            session.response_construction_selection.inspect()
        foreign = self.provider
        if getattr(foreign, "connection_owner", None) is not None:
            foreign = replace(foreign, connection_owner=None)
        with self.provider.session() as first, foreign.session() as other:
            self.assertIsNot(first._connection, other._connection)
            with first.transaction() as scope:
                first.require_active(scope)
                with self.assertRaises((ValueError, TransactionScopeError)):
                    other.response_construction_selection.replace_selection(
                        expected_revision=None,
                        selection=ResponseConstructionSelection(()),
                        scope=scope,
                    )
            first.response_construction_selection = other.response_construction_selection
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign participant was read")
            with self.assertRaises(TransactionScopeError), first.transaction():
                self.fail("foreign participant was written")

    def test_lost_commit_acknowledgement_stays_unknown_without_retry(self):
        client = self.http_client()
        before = self.events()
        with self.provider.session() as session:
            manager = type(session.transactions)
        transaction = manager.transaction

        @contextmanager
        def unknown(unit, **options):
            with transaction(unit, **options) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("private-commit-sentinel")

        with patch.object(manager, "transaction", unknown):
            response = self.save(client, ["example.a"])
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(
            response.json()["detail"], "response_construction_selection_outcome_unknown"
        )
        self.assertNotIn("private-commit-sentinel", response.text)
        self.assertEqual(client.get(PATH).json()["operator_provider_ids"], ["example.a"])
        self.assertEqual(len(self.events()) - len(before), 1)
        self.assertEqual(self.save(client, ["example.a"]).status_code, 409)

    def test_falsey_provider_retains_commit_custody_when_close_fails(self):
        before = self.events()
        provider = CloseFailureProvider(self.provider)
        client = self.http_client(provider)
        response = self.save(client, ["example.a"])
        self.assertEqual(provider.opens, 1)
        self.assertEqual(
            response.json()["detail"], "response_construction_selection_outcome_unknown"
        )
        self.assertNotIn("private-close-sentinel", response.text)
        response = client.get(PATH)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("example.a", response.text)
        self.assertEqual(
            self.http_client().get(PATH).json()["operator_provider_ids"], ["example.a"]
        )
        self.assertEqual(len(self.events()) - len(before), 1)

    def test_post_commit_response_failure_reports_unknown_and_preserves_the_save(self):
        client = self.http_client()
        before = self.events()
        with patch(
            "branespace.app.server.features.agents.response_construction_selection.endpoint."
            "ResponseConstructionSelectionProjection",
            side_effect=ValueError("private-result-sentinel"),
        ):
            response = self.save(client, ["example.a"])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json()["detail"], "response_construction_selection_outcome_unknown"
        )
        self.assertNotIn("private-result-sentinel", response.text)
        self.assertEqual(client.get(PATH).json()["operator_provider_ids"], ["example.a"])
        self.assertEqual(len(self.events()) - len(before), 1)


class SelectedResponseSelectionContract(ResponseSelectionRouteContract):
    client = server.SelectedServerContract.client

    def test_assembled_server_saves_and_reopens_ordered_response_preferences(self):
        with self.client() as client:
            response = client.get(PATH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(response.json()["revision"])
            self.assertIsNone(response.json()["operator_provider_ids"])
            response = client.put(
                PATH,
                json={
                    "expected_revision": None,
                    "operator_provider_ids": ["example.a", "example.b", "example.a"],
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            saved = response.json()
        self.provider = self.reopen()
        with self.client() as client:
            response = client.get(PATH)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), saved)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleResponseSelectionTests(ResponseSelectionRouteContract, unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture
        from tests.support.substrate.oracle_policy import OraclePolicyFixtureProvider

        self.native = initialize_fixture(self)
        self.provider = OraclePolicyFixtureProvider(self.native)

    def reopen(self):
        from tests.support.substrate.oracle_policy import OraclePolicyFixtureProvider

        return OraclePolicyFixtureProvider(self.native)


class SQLiteSelectedResponseSelectionTests(SelectedResponseSelectionContract, unittest.TestCase):
    setUp = native.SQLiteInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.SQLiteInboxTests.reopen
    statistics = server.SQLiteSelectedServerTests.statistics


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedResponseSelectionTests(
    SelectedResponseSelectionContract, unittest.TestCase
):
    setUp = native.PostgreSQLInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.PostgreSQLInboxTests.reopen
    statistics = server.PostgreSQLSelectedServerTests.statistics
