"""Restart observation over real invocation facts, without providers or servers."""

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures import uncertainty
from branespace.data_layer.sqlite.agents.delegations.tool_invocations import (
    SQLiteToolInvocationStore,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.operational_failures import OperationalStatusUnavailable
from tests.contract.tools.agent.test_binding_authority import remote_binding_payload
from tests.integration.agents.function_tools.admission import (
    test_invocation_journal as journal_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


class ToolOperationalRestartTests(unittest.TestCase):
    def setUp(self):
        self.fixture = journal_fixture.ToolInvocationJournalTests()
        # Register directly so the running case reports cleanup errors.
        self.fixture.addCleanup = self.addCleanup
        self.fixture.setUp()
        self.fixture.journal.close()
        remote = remote_binding_payload()
        with patch.object(journal_fixture, "typed_binding_payload", return_value=remote):
            self.fixture.configure(effect=remote["effective_policy"]["effect_floor"])

    def endpoint(self):
        home = self.fixture.home
        return AppOperationalEndpoint(storage_provider=sqlite_storage_provider(home), app_home=home)

    def test_restart_observes_dispatched_remote_without_replaying_or_changing_its_journal(self):
        fixture = self.fixture
        seal = fixture.reserve()
        dispatched = fixture.journal.mark_dispatch_started(seal)
        invocation_id = dispatched.reservation.payload["invocation_id"]
        fixture.journal.close()
        original_events = fixture.events.list_events()

        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("unexpected network")),
            patch.object(
                journal_fixture.FunctionToolInvocationJournal,
                "mark_dispatch_started",
                side_effect=AssertionError("unexpected dispatch"),
            ),
        ):
            endpoint = self.endpoint()
            status = endpoint.status()
            self.assertEqual((status["mode"], status["unresolved_count"]), ("alternate", 1))
            failure = status["failures"][0]
            self.assertEqual(failure["status"], "outcome_unknown")
            self.assertEqual(failure["operation"], "mcp.tool.invoke.v1")
            observed_events = fixture.events.list_events()
            endpoint.status()
            endpoint.history(failure_id=failure["id"])
            self.assertEqual(fixture.events.list_events(), observed_events)
            reopened = self.endpoint()
            self.assertEqual(reopened.status()["failures"], status["failures"])
            self.assertEqual(fixture.events.list_events(), observed_events)

        with closing(connect_readonly_database(fixture.path)) as connection:
            store = SQLiteToolInvocationStore(connection, transactions=SQLiteUnitOfWork(connection))
            self.assertEqual(store.get(invocation_id), dispatched)
        self.assertIsNone(dispatched.settlement)
        self.assertEqual(
            tuple(
                event for event in observed_events if event.source != "kernel.operational_failures"
            ),
            tuple(original_events),
        )

    def test_concurrent_settlement_is_rechecked_before_publishing_uncertainty(self):
        fixture = self.fixture
        seal = fixture.reserve()
        fixture.journal.mark_dispatch_started(seal)
        page = SQLiteToolInvocationStore.list_remote_dispatches

        def read(store, **kwargs):
            records = page(store, **kwargs)
            fixture.journal.settle(
                seal, observation=fixture.observation(success=True, confirmed=True)
            )
            return records

        with patch.object(SQLiteToolInvocationStore, "list_remote_dispatches", read):
            status = self.endpoint().status()
        self.assertEqual((status["mode"], status["unresolved_count"]), ("normal", 0))
        self.assertFalse(
            any(
                event.source == "kernel.operational_failures"
                for event in fixture.events.list_events()
            )
        )

    def test_partial_startup_scan_withholds_status_until_complete_restart(self):
        fixture = self.fixture
        seal = fixture.reserve()
        fixture.journal.mark_dispatch_started(seal)
        fixture.journal.close()
        page = SQLiteToolInvocationStore.list_remote_dispatches

        def read(store, **kwargs):
            if kwargs["after_invocation_id"]:
                raise RuntimeError("unavailable page")
            return page(store, **kwargs)

        with (
            patch.object(uncertainty, "_RECONCILIATION_PAGE_SIZE", 1),
            patch.object(SQLiteToolInvocationStore, "list_remote_dispatches", read),
        ):
            endpoint = self.endpoint()
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertEqual(
            self.endpoint().status()["unresolved_count"],
            1,
        )


if __name__ == "__main__":
    unittest.main()
