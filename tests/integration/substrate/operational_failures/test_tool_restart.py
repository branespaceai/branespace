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
from branespace.kernel.domain.tools.agent.execution.operations import TOOL_INVOCATION_SETTLED_EVENT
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

    def test_remote_and_run_pages_read_receipts_in_the_selecting_snapshot(self):
        fixture = self.fixture
        dispatched = fixture.journal.mark_dispatch_started(fixture.reserve())
        store = SQLiteToolInvocationStore(fixture.connection, transactions=fixture.transactions)
        for read, arguments in (
            (store.list_remote_dispatches, ()),
            (store.list_for_run, (fixture.parents["run_id"],)),
        ):
            with self.subTest(page=read.__name__):
                trace = []
                fixture.connection.set_trace_callback(trace.append)
                try:
                    self.assertEqual(read(*arguments), (dispatched,))
                finally:
                    fixture.connection.set_trace_callback(None)
                self.assertEqual(trace[0], "BEGIN")
                self.assertEqual(trace[-1], "ROLLBACK")
                self.assertEqual(trace.count("BEGIN"), 1)
                self.assertEqual(trace.count("ROLLBACK"), 1)

    def assert_restart_ignores_journal(self):
        fixture = self.fixture
        fixture.journal.close()
        before = fixture.events.list_events()
        status = self.endpoint().status()
        self.assertEqual((status["mode"], status["unresolved_count"]), ("normal", 0))
        self.assertEqual(fixture.events.list_events(), before)

    def test_startup_ignores_reserved_remote_work_without_dispatch(self):
        self.fixture.reserve()
        self.assert_restart_ignores_journal()

    def test_startup_ignores_settled_remote_dispatch(self):
        fixture = self.fixture
        seal = fixture.reserve()
        fixture.journal.mark_dispatch_started(seal)
        fixture.journal.settle(seal, observation=fixture.observation(success=True, confirmed=True))
        self.assert_restart_ignores_journal()

    def test_startup_does_not_settle_existing_unknown_when_terminal_proof_now_exists(self):
        fixture = self.fixture
        seal = fixture.reserve()
        record = fixture.journal.mark_dispatch_started(seal)
        failure = uncertainty.report_unknown_tool(
            home=fixture.home,
            storage_provider=fixture.provider,
            expected_history=fixture.history,
            invocation_id=record.reservation.payload["invocation_id"],
        )
        fixture.journal.settle(seal, observation=fixture.observation(success=True, confirmed=True))
        fixture.journal.close()
        before = fixture.events.list_events()
        status = self.endpoint().status()
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual(status["failures"][0]["id"], failure.failure_id)
        self.assertEqual(status["failures"][0]["status"], "outcome_unknown")
        self.assertEqual(fixture.events.list_events(), before)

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

    def test_startup_ignores_other_invocation_owners(self):
        fixture = self.fixture
        fixture.journal.close()
        fixture.configure()
        seal = fixture.reserve()
        fixture.journal.mark_dispatch_started(seal)
        self.assert_restart_ignores_journal()

    def test_startup_validates_settlement_lineage_before_excluding_dispatch(self):
        fixture = self.fixture
        seal = fixture.reserve()
        record = fixture.journal.mark_dispatch_started(seal)
        fixture.journal.close()
        # Corrupt history beyond the normal append-time projection guard.
        with (
            patch("branespace.data_layer.sqlite.substrate.events.store.project_resource_event"),
            fixture.transactions.transaction(),
        ):
            fixture.events.append(
                event_type=TOOL_INVOCATION_SETTLED_EVENT,
                source="kernel.agent_tools",
                actor_id="local.node.operator",
                payload={"invocation_id": record.reservation.payload["invocation_id"]},
            )
        with self.assertRaises(OperationalStatusUnavailable):
            self.endpoint().status()

    def test_startup_pages_past_settled_records_without_silently_dropping_uncertainty(self):
        fixture = self.fixture
        first = fixture.reserve()
        fixture.journal.mark_dispatch_started(first)
        fixture.journal.settle(first, observation=fixture.observation(success=True, confirmed=True))
        fixture.next_proposal()
        second = fixture.reserve()
        second_record = fixture.journal.mark_dispatch_started(second)
        fixture.journal.close()
        page = SQLiteToolInvocationStore.list_remote_dispatches
        seen = []

        def read(store, **kwargs):
            result = page(store, **kwargs)
            seen.append((kwargs, result))
            return result

        with (
            patch.object(uncertainty, "_RECONCILIATION_PAGE_SIZE", 1),
            patch.object(SQLiteToolInvocationStore, "list_remote_dispatches", read),
        ):
            status = self.endpoint().status()
        self.assertEqual(status["unresolved_count"], 1)
        self.assertEqual([len(result) for _, result in seen], [1, 1, 0])
        self.assertTrue(all(arguments["limit"] == 1 for arguments, _ in seen))
        with closing(connect_readonly_database(fixture.path)) as connection:
            store = SQLiteToolInvocationStore(connection, transactions=SQLiteUnitOfWork(connection))
            self.assertEqual(
                store.get(second_record.reservation.payload["invocation_id"]), second_record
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
