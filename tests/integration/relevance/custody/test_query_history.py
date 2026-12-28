"""Real query admission/settlement must retain canonical transition history."""

import unittest
from dataclasses import asdict
from uuid import uuid4

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.relevance.query.startup_recovery import recover_prior_runtime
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
