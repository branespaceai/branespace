from __future__ import annotations

import tempfile
import unittest
import uuid
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    initialize_database,
)
from branespace.data_layer.sqlite.relevance.queries import (
    RelevanceQueryOperationConflict,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.data_layer.sqlite.relevance.queries.store import RelevanceQueryRouteBusy
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
)


def _uuid() -> str:
    return str(uuid.uuid4())


def _sha(character: str) -> str:
    return "sha256:" + character * 64


class SQLiteRelevanceQueryOperationStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self._database_path = initialize_database(Path(self._temporary.name))
        self._connection = connect_existing_database(self._database_path)
        self.addCleanup(self._connection.close)
        self._store = SQLiteRelevanceQueryOperationStore(self._connection)
        self._runtime = _uuid()

    def _create(
        self,
        *,
        route: str = "a",
        kind: RelevanceQueryOperationKind = RelevanceQueryOperationKind.QUERY,
        operation_id: str | None = None,
    ):
        return self._store.create(
            operation_id=operation_id or _uuid(),
            operation_nonce=_uuid(),
            operation_kind=kind,
            runtime_generation=self._runtime,
            route_key_digest=_sha(route),
            operation_route_digest=_sha("b"),
            source_plugin_id="example.records",
            authority_id="example.records/local",
            caller_plugin_id="ai.branespace.shell.spatial",
            purpose_id="spatial.conversation.relevance.v1",
            focus_digest=_sha("c"),
            now="2026-09-04T10:00:00.000Z",
        )

    def test_scope_binding_nonce_consumption_and_success_are_exact_cas_steps(self) -> None:
        prepared = self._create()
        scoped = self._store.bind_authority_scope(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:01.000Z",
        )
        self.assertIs(scoped.state, RelevanceQueryOperationState.PREPARED)
        self.assertIs(scoped.operation_kind, RelevanceQueryOperationKind.QUERY)
        in_flight = self._store.consume_nonce(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            operation_kind=RelevanceQueryOperationKind.QUERY,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:02.000Z",
        )
        self.assertIs(in_flight.state, RelevanceQueryOperationState.IN_FLIGHT)
        succeeded = self._store.terminalize(
            operation_id=prepared.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            now="2026-09-04T10:00:03.000Z",
        )
        self.assertIs(succeeded.state, RelevanceQueryOperationState.SUCCEEDED)
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.consume_nonce(
                operation_id=prepared.operation_id,
                operation_nonce=prepared.operation_nonce,
                operation_kind=RelevanceQueryOperationKind.QUERY,
                authority_scope_digest=_sha("d"),
                now="2026-09-04T10:00:04.000Z",
            )

    def test_one_durable_active_operation_is_allowed_per_route(self) -> None:
        first = self._create()
        with self.assertRaises(RelevanceQueryRouteBusy):
            self._create()
        self.assertEqual(self._store.get(first.operation_id), first)
        self._store.terminalize(
            operation_id=first.operation_id,
            expected_state=RelevanceQueryOperationState.PREPARED,
            terminal_state=RelevanceQueryOperationState.FAILED,
            failure_code="relevance.permission_needed",
            now="2026-09-04T10:00:01.000Z",
        )
        self.assertIs(self._create().state, RelevanceQueryOperationState.PREPARED)

    def test_unrelated_insert_constraint_is_not_safe_query_backpressure(self) -> None:
        first = self._create()
        with self.assertRaises(RelevanceQueryOperationConflict) as raised:
            self._create(route="b", operation_id=first.operation_id)
        self.assertNotIsInstance(raised.exception, RelevanceQueryRouteBusy)

    def test_prior_runtime_in_flight_is_recorded_unknown_without_redispatch(self) -> None:
        prepared = self._create()
        self._store.bind_authority_scope(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:01.000Z",
        )
        self._store.consume_nonce(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            operation_kind=RelevanceQueryOperationKind.QUERY,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:02.000Z",
        )

        failed, unknown = self._store.recover_prior_runtime(
            runtime_generation=_uuid(),
            now="2026-09-04T10:01:00.000Z",
        )

        self.assertEqual((failed, unknown), (0, 1))
        recovered = self._store.get(prepared.operation_id)
        assert recovered is not None
        self.assertIs(recovered.state, RelevanceQueryOperationState.OUTCOME_UNKNOWN)
        self.assertEqual(recovered.failure_code, "relevance.runtime_restarted")

    def test_readiness_and_query_operations_have_disjoint_nonce_custody(self) -> None:
        readiness = self._create(
            route="d",
            kind=RelevanceQueryOperationKind.READINESS,
        )
        query = self._create(
            route="e",
            kind=RelevanceQueryOperationKind.QUERY,
        )
        for operation in (readiness, query):
            self._store.bind_authority_scope(
                operation_id=operation.operation_id,
                operation_nonce=operation.operation_nonce,
                authority_scope_digest=_sha("f"),
                now="2026-09-04T10:00:01.000Z",
            )

        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.consume_nonce(
                operation_id=readiness.operation_id,
                operation_nonce=readiness.operation_nonce,
                operation_kind=RelevanceQueryOperationKind.QUERY,
                authority_scope_digest=_sha("f"),
                now="2026-09-04T10:00:02.000Z",
            )
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.consume_nonce(
                operation_id=query.operation_id,
                operation_nonce=query.operation_nonce,
                operation_kind=RelevanceQueryOperationKind.READINESS,
                authority_scope_digest=_sha("f"),
                now="2026-09-04T10:00:02.000Z",
            )

        self.assertIs(
            self._store.get(readiness.operation_id).state,
            RelevanceQueryOperationState.PREPARED,
        )
        self.assertIs(
            self._store.get(query.operation_id).state,
            RelevanceQueryOperationState.PREPARED,
        )


if __name__ == "__main__":
    unittest.main()
