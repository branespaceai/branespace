"""Restart observation over real invocation facts, without providers or servers."""

import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core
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
        self.addCleanup(self.fixture.doCleanups)
        with patch.object(
            journal_fixture.store_fixture, "initialize_database", initialize_selected_core
        ):
            self.fixture.setUp()
        self.fixture.journal.close()
        remote = remote_binding_payload()
        with patch.object(journal_fixture, "typed_binding_payload", return_value=remote):
            self.fixture.configure(effect=remote["effective_policy"]["effect_floor"])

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
            endpoint = AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            )
            status = endpoint.status()
            self.assertEqual((status["mode"], status["unresolved_count"]), ("alternate", 1))
            failure = status["failures"][0]
            self.assertEqual(failure["status"], "outcome_unknown")
            self.assertEqual(failure["operation"], "mcp.tool.invoke.v1")
            observed_events = fixture.events.list_events()
            endpoint.status()
            endpoint.history(failure_id=failure["id"])
            self.assertEqual(fixture.events.list_events(), observed_events)
            reopened = AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            )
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

    def test_startup_ignores_reserved_remote_work_without_dispatch(self):
        self.fixture.reserve()
        self.fixture.journal.close()
        before = self.fixture.events.list_events()
        status = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(self.fixture.home), app_home=self.fixture.home
        ).status()
        self.assertEqual((status["mode"], status["unresolved_count"]), ("normal", 0))
        self.assertEqual(self.fixture.events.list_events(), before)

    def test_startup_ignores_settled_remote_dispatch(self):
        fixture = self.fixture
        seal = fixture.reserve()
        fixture.journal.mark_dispatch_started(seal)
        fixture.journal.settle(seal, observation=fixture.observation(success=True, confirmed=True))
        fixture.journal.close()
        before = fixture.events.list_events()
        status = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
        ).status()
        self.assertEqual((status["mode"], status["unresolved_count"]), ("normal", 0))
        self.assertEqual(fixture.events.list_events(), before)

    def test_startup_does_not_settle_existing_unknown_when_terminal_proof_now_exists(self):
        fixture = self.fixture
        seal = fixture.reserve()
        record = fixture.journal.mark_dispatch_started(seal)
        with sqlite_storage_provider(fixture.home).session() as storage:
            with storage.read_snapshot():
                history = storage.history.current()
            failure = uncertainty.report_unknown_tool(
                home=fixture.home,
                storage=storage,
                expected_history=history,
                invocation_id=record.reservation.payload["invocation_id"],
            )
        fixture.journal.settle(seal, observation=fixture.observation(success=True, confirmed=True))
        fixture.journal.close()
        before = fixture.events.list_events()
        status = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
        ).status()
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
            status = AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            ).status()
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
        fixture.journal.close()
        before = fixture.events.list_events()
        status = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
        ).status()
        self.assertEqual((status["mode"], status["unresolved_count"]), ("normal", 0))
        self.assertEqual(fixture.events.list_events(), before)

    def test_startup_validates_settlement_lineage_before_excluding_dispatch(self):
        fixture = self.fixture
        seal = fixture.reserve()
        record = fixture.journal.mark_dispatch_started(seal)
        fixture.journal.close()
        fixture.events.append(
            event_type=TOOL_INVOCATION_SETTLED_EVENT,
            source="kernel.agent_tools",
            actor_id="local.node.operator",
            payload={"invocation_id": record.reservation.payload["invocation_id"]},
        )
        with self.assertRaises(OperationalStatusUnavailable):
            AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            ).status()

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
            status = AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            ).status()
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
            endpoint = AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            )
        with self.assertRaises(OperationalStatusUnavailable):
            endpoint.status()
        self.assertEqual(
            AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
            ).status()["unresolved_count"],
            1,
        )


if __name__ == "__main__":
    unittest.main()
