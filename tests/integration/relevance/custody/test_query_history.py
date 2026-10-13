"""Real query admission/settlement must retain canonical transition history."""

import unittest
from contextlib import closing
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.relevance.query.startup_recovery import recover_prior_runtime
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.relevance.queries.journal import SQLiteQueryJournal
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from tests.integration.relevance.federation import test_query_operations_sqlite as contracts
from tests.integration.substrate.operational_failures import test_query_reporting_recovery as report
from tests.support.substrate.home import sqlite_storage_provider

SOURCE = "kernel.relevance.query"


class QueryHistoryTests(unittest.TestCase):
    setUpClass = classmethod(contracts.SQLiteRelevanceQueryOperationStoreTests.setUpClass.__func__)
    setUp = contracts.SQLiteRelevanceQueryOperationStoreTests.setUp
    _create = contracts.SQLiteRelevanceQueryOperationStoreTests._create
    _dispatch = contracts.SQLiteRelevanceQueryOperationStoreTests._dispatch

    def history(self):
        return tuple(
            e for e in SQLiteEventStore(self._connection).list_events() if e.source == SOURCE
        )

    def test_query_lifecycle_is_inspectable_as_a_brane_and_canonical_events(self):
        prepared = self._create(provider_plugin_id="example.provider")
        dispatched = self._dispatch(prepared)
        settled = self._store.terminalize(
            operation_id=prepared.operation_id,
            expected_state=dispatched.state,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            now="2026-10-07T12:00:00.000Z",
        )
        self.assertEqual(
            [e.payload["record"]["state"] for e in self.history()],
            ["prepared", "prepared", "in_flight", "succeeded"],
        )
        brane = SQLiteBraneStore(self._connection).get_brane(prepared.operation_id)
        self.assertEqual(brane.brane_type, "kernel.relevance.query_operation.v1")
        self.assertEqual(self._store.get(prepared.operation_id), settled)
        history = self.history()
        self.assertEqual(brane.source_event_id, history[0].id)
        self.assertEqual(
            [e.payload["previous_event_id"] for e in history],
            [None, *(e.id for e in history[:-1])],
        )
        with closing(connect_existing_database(self._database_path)) as connection:
            self.assertEqual(
                SQLiteRelevanceQueryOperationStore(connection).get(prepared.operation_id), settled
            )
        # A duplicate completion cannot append another outcome or alter its time.
        self.assertEqual(
            self._store.terminalize(
                operation_id=prepared.operation_id,
                expected_state=dispatched.state,
                terminal_state=settled.state,
                failure_code=None,
                now="later",
            ),
            settled,
        )
        self.assertEqual(self.history(), history)

    def test_failed_create_rolls_back_event_row_and_brane_before_retry(self):
        operation_id = str(uuid4())
        with (
            patch.object(
                SQLiteBraneStore, "create_brane", side_effect=RuntimeError("fixture fault")
            ),
            self.assertRaises(RuntimeError),
        ):
            self._create(operation_id=operation_id)
        self.assertEqual(self.history(), ())
        self.assertIsNone(self._store.get(operation_id))
        self.assertFalse(self._connection.in_transaction)
        self.assertEqual(self._create(operation_id=operation_id).operation_id, operation_id)

    def test_caught_publication_failure_cannot_commit_half_a_terminal_receipt(self):
        operation = self._dispatch(self._create())
        before = self.history()
        append = SQLiteQueryJournal.append

        def fail_after_append(journal, record, previous):
            append(journal, record, previous)
            raise RuntimeError("fixture fault after event insert")

        with SQLiteUnitOfWork(self._connection).transaction():
            with (
                patch.object(SQLiteQueryJournal, "append", fail_after_append),
                self.assertRaises(RuntimeError),
            ):
                self._store.terminalize(
                    operation_id=operation.operation_id,
                    expected_state=operation.state,
                    terminal_state=RelevanceQueryOperationState.SUCCEEDED,
                    failure_code=None,
                    now="completed",
                )
            self.assertEqual(self._store.get(operation.operation_id), operation)
            self.assertEqual(self.history(), before)
        self.assertEqual(self._store.get(operation.operation_id), operation)
        self.assertEqual(self.history(), before)

    def test_projection_damage_cannot_hide_pending_restart_work(self):
        for mutation in ("deleted", "closed", "foreign_runtime"):
            with self.subTest(mutation=mutation):
                operation = self._create()
                before = self.history()
                runtime = str(uuid4())
                with SQLiteUnitOfWork(self._connection).transaction():
                    if mutation == "deleted":
                        self._connection.execute(
                            "DELETE FROM relevance_query_operations WHERE operation_id = ?",
                            (operation.operation_id,),
                        )
                    elif mutation == "closed":
                        self._connection.execute(
                            "UPDATE relevance_query_operations SET state='failed', "
                            "failure_code='fixture.invalid',terminal_at='fixture' WHERE operation_id=?",
                            (operation.operation_id,),
                        )
                    else:
                        self._connection.execute(
                            "UPDATE relevance_query_operations SET runtime_generation=? WHERE operation_id=?",
                            (runtime, operation.operation_id),
                        )
                    with self.assertRaises(RelevanceQueryOperationValidationError):
                        self._store.list_prior_runtime_pending(runtime_generation=runtime)
                    with self.assertRaises(RelevanceQueryOperationValidationError):
                        self._store.recover_prior_runtime(runtime_generation=runtime, now="restart")
                    with self.assertRaises(RelevanceQueryOperationValidationError):
                        self._store.get(operation.operation_id)
                    self.assertEqual(self.history(), before)
                    # Restore the intentionally damaged projection from this
                    # test's known record, without inventing canonical facts.
                    self._connection.execute(
                        "DELETE FROM relevance_query_operations WHERE operation_id=?",
                        (operation.operation_id,),
                    )
                    values = asdict(operation)
                    self._connection.execute(
                        f"INSERT INTO relevance_query_operations ({','.join(values)}) "
                        f"VALUES ({','.join('?' for _ in values)})",
                        tuple(values.values()),
                    )
                self._store.terminalize(
                    operation_id=operation.operation_id,
                    expected_state=operation.state,
                    terminal_state=RelevanceQueryOperationState.FAILED,
                    failure_code="fixture.finished",
                    now="finished",
                )

    def test_canonical_chain_rejects_foreign_history_and_changed_immutable_identity(self):
        operation = self._create()
        for change in ("parent", "caller", "provider", "kind"):
            with self.subTest(change=change):
                head = self.history()[-1]
                record = replace(
                    operation, authority_scope_digest="sha256:" + "d" * 64, updated_at="bound"
                )
                payload = {
                    "schema_version": 1,
                    "operation_id": operation.operation_id,
                    "previous_event_id": head.id,
                    "record": asdict(record),
                }
                if change == "parent":
                    payload["previous_event_id"] = str(uuid4())
                elif change == "caller":
                    payload["record"]["caller_plugin_id"] = "another.caller"
                elif change == "provider":
                    payload["record"]["provider_plugin_id"] = "another.provider"
                else:
                    payload["record"]["operation_kind"] = "readiness"
                # The ledger itself stays append-only; each forged suffix lives
                # in a transaction that the test then rolls back.
                self._connection.execute("BEGIN IMMEDIATE")
                try:
                    SQLiteEventStore(self._connection).append(
                        event_type=head.event_type,
                        source=SOURCE,
                        actor_id=operation.caller_plugin_id,
                        payload=payload,
                    )
                    with self.assertRaises(RelevanceQueryOperationValidationError):
                        self._store.get(operation.operation_id)
                finally:
                    self._connection.execute("ROLLBACK")
        self.assertEqual(self._store.get(operation.operation_id), operation)

    def test_restart_unknown_receipt_and_status_retain_the_same_query_history(self):
        fixture = report.QueryReportingRecoveryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        operation = fixture.operation()
        fixture.owner._runtime_generation = str(uuid4())
        fixture.owner._recovered = False
        recover_prior_runtime(fixture.owner)
        self.assertEqual(
            fixture.receipt(operation).state, RelevanceQueryOperationState.OUTCOME_UNKNOWN
        )
        with fixture.sessions.readonly() as connection:
            history = tuple(
                e for e in SQLiteEventStore(connection).list_events() if e.source == SOURCE
            )
        self.assertEqual(len(history), 4)
        self.assertEqual(history[-1].payload["record"]["state"], "outcome_unknown")
        endpoint = AppOperationalEndpoint(
            storage_provider=sqlite_storage_provider(fixture.home), app_home=fixture.home
        )
        self.assertEqual(endpoint.status()["unresolved_count"], 1)
        recover_prior_runtime(fixture.owner)
        with fixture.sessions.readonly() as connection:
            self.assertEqual(
                tuple(e for e in SQLiteEventStore(connection).list_events() if e.source == SOURCE),
                history,
            )
