"""Restoring query availability never rewrites or replays uncertain attempts."""

import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.server.features.operational_status import AppOperationalEndpoint
from branespace.app.services.operational_failures.query import (
    capture_query_failure,
)
from branespace.data_layer.sqlite.operational_failures.store import SQLiteOperationalFailureStore
from branespace.data_layer.sqlite.relevance.queries.store import SQLiteRelevanceQueryOperationStore
from branespace.kernel.domain.extensions.relevance_declarations import RelevanceRouteKind
from tests.integration.substrate.operational_failures import test_query_settlement as query_fixture
from tests.support.substrate.home import sqlite_storage_provider


class QueryAvailabilityTests(unittest.TestCase):
    setUp = query_fixture.QuerySettlementTests.setUp
    operation = query_fixture.QuerySettlementTests.operation
    settle = query_fixture.QuerySettlementTests.settle
    reject = query_fixture.QuerySettlementTests.reject
    available = query_fixture.QuerySettlementTests.available
    active = query_fixture.QuerySettlementTests.active

    def capture(self, record, *, host_local_read_only=True, connection_type_id=None):
        return capture_query_failure(
            record,
            storage_provider=sqlite_storage_provider(self.home),
            route=SimpleNamespace(
                operation_route_digest=record.operation_route_digest,
                provider=SimpleNamespace(
                    route_kind=RelevanceRouteKind.HOST_LOCAL_PROJECTION
                    if host_local_read_only
                    else RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER,
                    connection_type_id=connection_type_id,
                    provider_plugin_id=record.provider_plugin_id,
                ),
            ),
        )

    def receipt(self, operation):
        with self.sessions.readonly() as connection:
            return SQLiteRelevanceQueryOperationStore(connection).get(operation.operation_id)

    def test_six_unknown_attempts_and_other_conversation_recover_independently(self):
        conversation, other = str(uuid.uuid4()), str(uuid.uuid4())
        originals = []
        for _ in range(6):
            operation = self.operation(conversation=conversation)
            self.settle(operation)
            originals.append(self.receipt(operation))
        self.reject(self.operation(conversation=other))
        failures = self.active()
        self.assertEqual(len(failures), 7)
        successor = self.operation(conversation=conversation, focus="f")
        captured = self.capture(successor)
        self.assertEqual(len(captured.failures), 6)
        with patch(
            "branespace.app.services.relevance.query.preparation.coordinate_relevance_query"
        ) as provider:
            self.available(successor, captured=captured)
        provider.assert_not_called()
        self.assertEqual([self.receipt(item) for item in originals], originals)
        (remaining,) = self.active()
        self.assertEqual(remaining.outcome, "failed")
        with self.sessions.existing() as connection:
            store = SQLiteOperationalFailureStore(connection)
            for failure in captured.failures:
                resolved = store.get(failure.failure_id)
                self.assertFalse(resolved.active)
                self.assertEqual(resolved.observation, failure.observation)
                history = store.history(failure.failure_id)
                self.assertEqual(len(history), 2)
                self.assertTrue(history[-1].event_type.endswith("resolved"))
                self.assertEqual(
                    history[-1].payload["evidence"][0]["target_id"],
                    f"capability-invocation:{successor.operation_id}",
                )
            # Canonical replay retains the same active set and uncertain history.
            connection.execute("BEGIN IMMEDIATE")
            store.rebuild()
            connection.commit()
            self.assertEqual(store.list_active(), (remaining,))
        final = self.operation(conversation=other)
        self.available(final, captured=self.capture(final))
        self.assertEqual(
            AppOperationalEndpoint(
                storage_provider=sqlite_storage_provider(self.home), app_home=self.home
            ).status()["mode"],
            "normal",
        )

    def test_failed_partial_stale_or_unconfirmed_new_query_keeps_old_incidents(self):
        conversation = str(uuid.uuid4())
        self.settle(self.operation(conversation=conversation))
        (original,) = self.active()
        for flags in (
            {"coverage": "partial"},
            {"freshness": "stale"},
            {"state": "unavailable"},
            {"current": False},
            {"completion": False},
        ):
            with self.subTest(flags=flags):
                record = self.operation(conversation=conversation)
                self.available(record, captured=self.capture(record), **flags)
                self.assertIn(original, self.active())
        record = self.operation(conversation=conversation)
        captured = self.capture(record)
        self.settle(record)
        self.available(record, captured=captured)
        self.assertIn(original, self.active())


if __name__ == "__main__":
    unittest.main()
