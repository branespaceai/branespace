from __future__ import annotations

import shutil
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.relevance.queries import (
    RelevanceQueryOperationConflict,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.data_layer.sqlite.transactions import write_queue
from branespace.data_layer.sqlite.transactions.native import native_sqlite_connection
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.relevance.query_operations import (
    RelevanceQueryOperationKind,
    RelevanceQueryOperationState,
    RelevanceQueryOperationValidationError,
)
from tests.integration.relevance.federation import test_stale_query_admission as fixture


def _uuid() -> str:
    return str(uuid.uuid4())


def _sha(character: str) -> str:
    return "sha256:" + character * 64


class SQLiteRelevanceQueryOperationStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._baseline_directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._baseline_directory.cleanup)
        cls._baseline_path = initialize_database(Path(cls._baseline_directory.name))

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        self._database_path = Path(self._temporary.name) / "relevance.sqlite3"
        shutil.copyfile(self._baseline_path, self._database_path)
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
        focus_session_id: str | None = None,
        provider_plugin_id: str | None = None,
        runtime_generation: str | None = None,
    ):
        return self._store.create(
            operation_id=operation_id or _uuid(),
            operation_nonce=_uuid(),
            operation_kind=kind,
            runtime_generation=runtime_generation or self._runtime,
            route_key_digest=_sha(route),
            operation_route_digest=_sha("b"),
            source_plugin_id="example.records",
            authority_id="example.records/local",
            caller_plugin_id="ai.branespace.shell.spatial",
            purpose_id="spatial.conversation.relevance.v1",
            focus_digest=_sha("c"),
            now="2026-09-04T10:00:00.000Z",
            focus_session_id=focus_session_id,
            provider_plugin_id=provider_plugin_id,
        )

    def _dispatch(self, prepared):
        self._store.bind_authority_scope(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:01.000Z",
        )
        return self._store.consume_nonce(
            operation_id=prepared.operation_id,
            operation_nonce=prepared.operation_nonce,
            operation_kind=prepared.operation_kind,
            authority_scope_digest=_sha("d"),
            now="2026-09-04T10:00:02.000Z",
        )

    def _finish_in_flight(self, operation, state, *, failure_code=None, now="later", **options):
        return self._store.terminalize(
            operation_id=operation.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=state,
            failure_code=failure_code,
            now=now,
            **options,
        )

    def test_known_query_rejection_and_focus_survive_reopen_and_restart(self) -> None:
        focus = _uuid()
        prepared = self._create(focus_session_id=focus)
        self._dispatch(prepared)
        rejected = self._finish_in_flight(
            prepared,
            RelevanceQueryOperationState.RESPONSE_REJECTED,
            failure_code="relevance.response_invalid",
            now="2026-09-04T10:00:03.000Z",
        )
        self.assertTrue(rejected.is_terminal)
        self.assertEqual(rejected.focus_session_id, focus)
        self.assertEqual(rejected.focus_digest, prepared.focus_digest)
        connection = connect_existing_database(self._database_path)
        try:
            store = SQLiteRelevanceQueryOperationStore(connection)
            self.assertEqual(store.get(rejected.operation_id), rejected)
            self.assertEqual(
                store.recover_prior_runtime(
                    runtime_generation=_uuid(),
                    now="2026-09-04T11:00:00.000Z",
                ),
                (0, 0),
            )
            self.assertEqual(store.get(rejected.operation_id), rejected)
        finally:
            connection.close()
        self.assertIs(self._create().state, RelevanceQueryOperationState.PREPARED)

    def test_exact_provider_identity_survives_lifecycle_reopen_and_route_reuse(self) -> None:
        provider = "example.vector_provider"
        prepared = self._create(provider_plugin_id=provider)
        self.assertEqual(prepared.provider_plugin_id, provider)
        self.assertNotEqual(prepared.source_plugin_id, provider)
        dispatched = self._dispatch(prepared)
        self.assertEqual(dispatched.provider_plugin_id, provider)
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._create(
                route="b",
                operation_id=prepared.operation_id,
                provider_plugin_id="example.replacement_provider",
            )
        self.assertEqual(self._store.get(dispatched.operation_id), dispatched)
        succeeded = self._finish_in_flight(
            prepared, RelevanceQueryOperationState.SUCCEEDED, now="completed"
        )
        self.assertEqual(succeeded.provider_plugin_id, provider)
        replacement = self._create(provider_plugin_id="example.replacement_provider")
        self.assertEqual(replacement.provider_plugin_id, "example.replacement_provider")
        with closing(connect_existing_database(self._database_path)) as connection:
            store = SQLiteRelevanceQueryOperationStore(connection)
            self.assertEqual(store.get(succeeded.operation_id), succeeded)
            self.assertEqual(
                store.recover_prior_runtime(runtime_generation=_uuid(), now="restart"), (1, 0)
            )
            self.assertEqual(store.get(succeeded.operation_id), succeeded)
            self.assertEqual(
                store.get(replacement.operation_id).provider_plugin_id,
                "example.replacement_provider",
            )
        for invalid in ("", "Example.Provider", "example/provider", 1):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(RelevanceQueryOperationValidationError),
            ):
                self._create(route="c", provider_plugin_id=invalid)

    def test_proven_availability_is_explicit_query_success_and_replay_bound(self) -> None:
        dispatched = self._dispatch(self._create(focus_session_id=_uuid()))
        arguments = dict(
            operation_id=dispatched.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            availability_proven=True,
        )
        succeeded = self._store.terminalize(**arguments, now="later")
        self.assertTrue(succeeded.availability_proven)
        self.assertEqual(self._store.get(succeeded.operation_id), succeeded)
        self.assertEqual(self._store.terminalize(**arguments, now="later still"), succeeded)
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.terminalize(
                **{**arguments, "availability_proven": False}, now="later still"
            )
        self.assertEqual(
            self._store.recover_prior_runtime(runtime_generation=_uuid(), now="restart"), (0, 0)
        )
        self.assertEqual(self._store.get(succeeded.operation_id), succeeded)
        unavailable = self._dispatch(self._create())
        completed = self._finish_in_flight(unavailable, RelevanceQueryOperationState.SUCCEEDED)
        self.assertFalse(completed.availability_proven)
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.terminalize(
                **{**arguments, "operation_id": completed.operation_id}, now="later"
            )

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


class QueryWriteAdmissionTests(fixture._QueryAdmissionFixture):
    def _before_later_writer(self, callback, *, statement_prefix):
        db_path = database_path(self.home)
        key = str(db_path.resolve())
        registry = write_queue._registry
        raw_started, later_entered, finished = Event(), Event(), Event()
        provider = self.service._storage_provider
        opened = []

        def wait_for_tickets(count, *, raw_is_ready=False):
            with registry.condition:
                self.assertTrue(
                    registry.condition.wait_for(
                        lambda: (
                            (
                                key in registry.entries
                                and len(registry.entries[key].tickets) >= count
                            )
                            or (raw_is_ready and raw_started.is_set())
                        ),
                        timeout=1,
                    ),
                    "query writer did not reach its controlled handoff",
                )

        class TracedStorage:
            @contextmanager
            def session(self, *, readonly=False, wait_for_locks=True):
                with provider.session(readonly=readonly, wait_for_locks=wait_for_locks) as session:
                    opened.append(readonly)
                    connection = native_sqlite_connection(session._connection)
                    original_timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

                    def before_statement(statement):
                        if not connection.in_transaction and statement.strip().startswith(
                            statement_prefix
                        ):
                            # Model preemption before an unadmitted write. The
                            # competing writer and SQLite failure are both real.
                            raw_started.set()
                            with registry.condition:
                                registry.condition.notify_all()
                            later_entered.wait(2)

                    connection.execute("PRAGMA busy_timeout = 500")
                    try:
                        connection.set_trace_callback(before_statement)
                        yield session
                    finally:
                        connection.set_trace_callback(None)
                        connection.execute(f"PRAGMA busy_timeout = {original_timeout}")

        def write():
            try:
                return callback()
            finally:
                finished.set()

        def later_writer():
            with (
                closing(connect_existing_database(db_path)) as connection,
                SQLiteUnitOfWork(connection).transaction(),
            ):
                row = connection.execute(
                    "SELECT state, authority_scope_digest, nonce_consumed_at "
                    "FROM relevance_query_operations"
                ).fetchone()
                observed = None if row is None else tuple(row)
                later_entered.set()
                self.assertTrue(finished.wait(2))
                return observed

        with (
            closing(connect_existing_database(db_path)) as holder,
            ThreadPoolExecutor(max_workers=2) as executor,
            patch.object(self.service, "_storage_provider", TracedStorage()),
        ):
            with SQLiteUnitOfWork(holder).transaction():
                mutation = executor.submit(write)
                wait_for_tickets(2, raw_is_ready=True)
                later = executor.submit(later_writer)
                wait_for_tickets(2 if raw_started.is_set() else 3)
            result = mutation.result(timeout=2)
            observed = later.result(timeout=2)
        self.assertEqual(self.dispatched, [])
        self.assertIn(False, opened)
        return result, observed


if __name__ == "__main__":
    unittest.main()
