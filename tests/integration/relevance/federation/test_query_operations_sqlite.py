from __future__ import annotations

import shutil
import sqlite3
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_existing_database,
    database_path,
    initialize_database,
    load_migrations,
    run_migrations,
)
from branespace.data_layer.sqlite.relevance.queries import (
    RelevanceQueryOperationConflict,
    SQLiteRelevanceQueryOperationStore,
)
from branespace.data_layer.sqlite.relevance.queries.store import RelevanceQueryRouteBusy
from branespace.data_layer.sqlite.transactions import write_queue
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

    def test_availability_revision_requires_same_store_and_current_writer_transaction(self):
        revision = self._store.capture_availability_revision()
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.availability_revision_matches(revision)
        with SQLiteUnitOfWork(self._connection).transaction():
            self.assertTrue(self._store.availability_revision_matches(revision))
            self.assertFalse(self._store.availability_revision_matches(object()))
            self.assertFalse(
                SQLiteRelevanceQueryOperationStore(self._connection).availability_revision_matches(
                    revision
                )
            )
            with self.assertRaises(RelevanceQueryOperationConflict):
                self._store.capture_availability_revision()

    def test_availability_revision_rejects_intervening_foreign_commit_and_change_back(self):
        revision = self._store.capture_availability_revision()
        with closing(connect_existing_database(self._database_path)) as writer:
            with SQLiteUnitOfWork(writer).transaction():
                writer.execute("CREATE TABLE availability_probe (value TEXT)")
                writer.execute("INSERT INTO availability_probe VALUES ('before')")
            revision = self._store.capture_availability_revision()
            for value in ("changed", "before"):
                with SQLiteUnitOfWork(writer).transaction():
                    writer.execute("UPDATE availability_probe SET value = ?", (value,))
            with SQLiteUnitOfWork(self._connection).transaction():
                self.assertFalse(self._store.availability_revision_matches(revision))

    def test_availability_revision_rejects_same_connection_changes(self):
        revision = self._store.capture_availability_revision()
        with SQLiteUnitOfWork(self._connection).transaction():
            self._create()
            self.assertFalse(self._store.availability_revision_matches(revision))

    def test_known_query_rejection_and_focus_survive_reopen_and_restart(self) -> None:
        focus = _uuid()
        prepared = self._create(focus_session_id=focus)
        self._dispatch(prepared)
        rejected = self._store.terminalize(
            operation_id=prepared.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.RESPONSE_REJECTED,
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
        succeeded = self._store.terminalize(
            operation_id=prepared.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            now="completed",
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

    def test_prior_runtime_pending_batches_are_bounded_ordered_and_nonmutating(self) -> None:
        current_runtime = _uuid()
        pending = []
        for number in (5, 1, 3, 2, 4):
            record = self._create(
                route=f"{number:x}",
                operation_id=str(uuid.UUID(int=number, version=4)),
                provider_plugin_id="example.vector_provider" if number % 2 else None,
                kind=RelevanceQueryOperationKind.QUERY
                if number % 2
                else RelevanceQueryOperationKind.READINESS,
            )
            pending.append(self._dispatch(record) if number % 2 else record)
        current = (
            self._create(route="6", runtime_generation=current_runtime),
            self._dispatch(self._create(route="7", runtime_generation=current_runtime)),
        )
        terminal = []
        for number, state in enumerate(
            (
                RelevanceQueryOperationState.FAILED,
                RelevanceQueryOperationState.SUCCEEDED,
                RelevanceQueryOperationState.OUTCOME_UNKNOWN,
                RelevanceQueryOperationState.RESPONSE_REJECTED,
            ),
            start=8,
        ):
            record = self._create(route=f"{number:x}")
            if state is not RelevanceQueryOperationState.FAILED:
                record = self._dispatch(record)
            terminal.append(
                self._store.terminalize(
                    operation_id=record.operation_id,
                    expected_state=record.state,
                    terminal_state=state,
                    failure_code=None
                    if state is RelevanceQueryOperationState.SUCCEEDED
                    else "relevance.fixture_failure",
                    now="completed",
                )
            )
        ordered = tuple(sorted(pending, key=lambda record: record.operation_id))
        self.assertEqual(
            self._store.list_prior_runtime_pending(runtime_generation=current_runtime), ordered
        )
        collected = []
        while batch := self._store.list_prior_runtime_pending(
            runtime_generation=current_runtime, limit=2
        ):
            self.assertLessEqual(len(batch), 2)
            self.assertEqual(batch, ordered[len(collected) : len(collected) + 2])
            self.assertEqual(
                self._store.list_prior_runtime_pending(runtime_generation=current_runtime, limit=2),
                batch,
            )
            for record in batch:
                self.assertEqual(self._store.get(record.operation_id), record)
                settled = self._store.terminalize(
                    operation_id=record.operation_id,
                    expected_state=record.state,
                    terminal_state=RelevanceQueryOperationState.FAILED
                    if record.state is RelevanceQueryOperationState.PREPARED
                    else RelevanceQueryOperationState.OUTCOME_UNKNOWN,
                    failure_code="relevance.runtime_restarted",
                    now="restart",
                )
                self.assertEqual(settled.provider_plugin_id, record.provider_plugin_id)
            collected.extend(batch)
        self.assertEqual(tuple(collected), ordered)
        for record in (*current, *terminal):
            self.assertEqual(self._store.get(record.operation_id), record)
        for invalid in (0, -1, 101, True, False, 1.0, "2", None):
            with (
                self.subTest(limit=invalid),
                self.assertRaises(RelevanceQueryOperationValidationError),
            ):
                self._store.list_prior_runtime_pending(
                    runtime_generation=current_runtime, limit=invalid
                )

    def test_rejection_requires_dispatched_query_evidence(self) -> None:
        prepared = self._create()
        with self.assertRaises(RelevanceQueryOperationValidationError):
            self._store.terminalize(
                operation_id=prepared.operation_id,
                expected_state=RelevanceQueryOperationState.PREPARED,
                terminal_state=RelevanceQueryOperationState.RESPONSE_REJECTED,
                failure_code="relevance.response_invalid",
                now="later",
            )
        dispatched = self._dispatch(prepared)
        rejected = replace(
            dispatched,
            state=RelevanceQueryOperationState.RESPONSE_REJECTED,
            terminal_at="later",
            failure_code="relevance.response_invalid",
        )
        self.assertTrue(rejected.is_terminal)
        for fields in (
            {"operation_kind": RelevanceQueryOperationKind.READINESS},
            {"authority_scope_digest": None},
            {"nonce_consumed_at": None},
            {"failure_code": None},
            {"terminal_at": None},
        ):
            with (
                self.subTest(fields=fields),
                self.assertRaises(RelevanceQueryOperationValidationError),
            ):
                replace(rejected, **fields)
        readiness = self._dispatch(
            self._create(route="e", kind=RelevanceQueryOperationKind.READINESS)
        )
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.terminalize(
                operation_id=readiness.operation_id,
                expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                terminal_state=RelevanceQueryOperationState.RESPONSE_REJECTED,
                failure_code="relevance.response_invalid",
                now="later",
            )
        self.assertEqual(self._store.get(readiness.operation_id), readiness)

    def test_unknown_cannot_be_reclassified_as_known_rejection_or_success(self) -> None:
        dispatched = self._dispatch(self._create())
        unknown = self._store.terminalize(
            operation_id=dispatched.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.OUTCOME_UNKNOWN,
            failure_code="relevance.response_lost",
            now="later",
        )
        for terminal in (
            RelevanceQueryOperationState.RESPONSE_REJECTED,
            RelevanceQueryOperationState.SUCCEEDED,
        ):
            with (
                self.subTest(terminal=terminal),
                self.assertRaises(RelevanceQueryOperationConflict),
            ):
                self._store.terminalize(
                    operation_id=unknown.operation_id,
                    expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                    terminal_state=terminal,
                    failure_code=None
                    if terminal is RelevanceQueryOperationState.SUCCEEDED
                    else "relevance.response_invalid",
                    now="later still",
                )
        self.assertEqual(self._store.get(unknown.operation_id), unknown)
        self.assertEqual(
            self._store.recover_prior_runtime(runtime_generation=_uuid(), now="restart"), (0, 0)
        )
        self.assertEqual(self._store.get(unknown.operation_id), unknown)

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
        completed = self._store.terminalize(
            operation_id=unavailable.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            now="later",
        )
        self.assertFalse(completed.availability_proven)
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.terminalize(
                **{**arguments, "operation_id": completed.operation_id}, now="later"
            )

    def test_invalid_availability_proof_never_mutates_custody(self) -> None:
        prepared = self._create()
        for proof in (True, 1, "true"):
            with (
                self.subTest(proof=proof),
                self.assertRaises(RelevanceQueryOperationValidationError),
            ):
                replace(prepared, availability_proven=proof)
        query = self._dispatch(prepared)
        with self.assertRaises(RelevanceQueryOperationValidationError):
            self._store.terminalize(
                operation_id=query.operation_id,
                expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                terminal_state=RelevanceQueryOperationState.RESPONSE_REJECTED,
                failure_code="relevance.response_invalid",
                availability_proven=True,
                now="later",
            )
        with self.assertRaises(RelevanceQueryOperationValidationError):
            self._store.terminalize(
                operation_id=query.operation_id,
                expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                terminal_state=RelevanceQueryOperationState.SUCCEEDED,
                failure_code=None,
                availability_proven=1,
                now="later",
            )
        readiness = self._dispatch(
            self._create(route="e", kind=RelevanceQueryOperationKind.READINESS)
        )
        with self.assertRaises(RelevanceQueryOperationConflict):
            self._store.terminalize(
                operation_id=readiness.operation_id,
                expected_state=RelevanceQueryOperationState.IN_FLIGHT,
                terminal_state=RelevanceQueryOperationState.SUCCEEDED,
                failure_code=None,
                availability_proven=True,
                now="later",
            )
        self.assertEqual(self._store.get(query.operation_id), query)
        self.assertEqual(self._store.get(readiness.operation_id), readiness)

    def test_database_constraints_reject_invalid_new_receipts_and_focus(self) -> None:
        query = self._dispatch(self._create())
        for mutation in (
            "state='response_rejected',terminal_at='later',failure_code=NULL",
            "state='response_rejected',terminal_at='later',failure_code='bad',nonce_consumed_at=NULL",
            "state='response_rejected',terminal_at='later',failure_code='bad',authority_scope_digest=NULL",
            "state='response_rejected',terminal_at='later',failure_code='bad',operation_kind='readiness'",
            "state='response_rejected',terminal_at='later',failure_code='bad',availability_proven=1",
            "state='failed',terminal_at='later',failure_code='bad'",
            "state='succeeded',terminal_at='later',availability_proven=1,operation_kind='readiness'",
            "availability_proven=1",
            "availability_proven=2",
            "focus_session_id='not-a-uuid'",
        ):
            with self.subTest(mutation=mutation), self.assertRaises(sqlite3.IntegrityError):
                self._connection.execute(
                    f"UPDATE relevance_query_operations SET {mutation} WHERE operation_id=?",
                    (query.operation_id,),
                )
        self.assertEqual(self._store.get(query.operation_id), query)
        for focus in (
            "",
            "not-a-uuid",
            str(uuid.uuid5(uuid.NAMESPACE_URL, "focus")),
            "ABCDEFAB-CDEF-4ABC-8ABC-ABCDEFABCDEF",
        ):
            with (
                self.subTest(focus=focus),
                self.assertRaises(RelevanceQueryOperationValidationError),
            ):
                self._create(route="f", focus_session_id=focus)

    def test_forward_migration_preserves_old_rows_indexes_and_unknown_facts(self) -> None:
        path = Path(self._temporary.name) / "legacy.sqlite3"
        connection = connect_database(path)
        try:
            migrations = load_migrations()
            prior = tuple(item for item in migrations if int(item.version) < 71)
            run_migrations(connection, prior)
            for number, state in enumerate(
                ("prepared", "in_flight", "succeeded", "failed", "outcome_unknown")
            ):
                dispatched = state in ("in_flight", "succeeded", "outcome_unknown")
                connection.execute(
                    """INSERT INTO relevance_query_operations VALUES
                       (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        _uuid(),
                        _uuid(),
                        "query",
                        self._runtime,
                        _sha("abcde"[number]),
                        _sha("f"),
                        "example.records",
                        "example.records/local",
                        "example.caller",
                        "example.purpose",
                        _sha("a"),
                        _sha("b") if dispatched else None,
                        state,
                        "relevance.legacy_failure"
                        if state in ("failed", "outcome_unknown")
                        else None,
                        "created",
                        "updated",
                        "dispatched" if dispatched else None,
                        "terminal" if state in ("succeeded", "failed", "outcome_unknown") else None,
                    ),
                )
            legacy = tuple(
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM relevance_query_operations ORDER BY operation_id"
                )
            )
            indexes = {
                row["name"]: row["sql"]
                for row in connection.execute(
                    "SELECT name,sql FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='relevance_query_operations' AND sql IS NOT NULL"
                )
            }
            run_migrations(connection, migrations)
            upgraded = tuple(
                dict(row)
                for row in connection.execute(
                    "SELECT * FROM relevance_query_operations ORDER BY operation_id"
                )
            )
            self.assertEqual(
                upgraded,
                tuple(
                    {
                        **row,
                        "focus_session_id": None,
                        "availability_proven": 0,
                        "provider_plugin_id": None,
                    }
                    for row in legacy
                ),
            )
            self.assertEqual(
                indexes,
                {
                    row["name"]: row["sql"]
                    for row in connection.execute(
                        "SELECT name,sql FROM sqlite_master WHERE type='index' "
                        "AND tbl_name='relevance_query_operations' AND sql IS NOT NULL"
                    )
                },
            )
            store = SQLiteRelevanceQueryOperationStore(connection)
            for row in legacy:
                # New instances require canonical custody. Historical schema
                # upgrades retain rows but cannot invent their missing history.
                with self.assertRaises(RelevanceQueryOperationValidationError):
                    store.get(row["operation_id"])
            prepared = next(row for row in legacy if row["state"] == "prepared")
            repeated_route = {
                key: prepared[key]
                for key in (
                    "operation_kind",
                    "runtime_generation",
                    "route_key_digest",
                    "operation_route_digest",
                    "source_plugin_id",
                    "authority_id",
                    "caller_plugin_id",
                    "purpose_id",
                    "focus_digest",
                )
            }
            with self.assertRaises(RelevanceQueryRouteBusy):
                store.create(
                    **repeated_route,
                    operation_id=_uuid(),
                    operation_nonce=_uuid(),
                    now="after migration",
                )
            with self.assertRaises(RelevanceQueryOperationConflict):
                store.create(
                    **{**repeated_route, "route_key_digest": _sha("f")},
                    operation_id=_uuid(),
                    operation_nonce=prepared["operation_nonce"],
                    now="after migration",
                )
            with self.assertRaises(RelevanceQueryOperationValidationError):
                store.recover_prior_runtime(runtime_generation=_uuid(), now="restart")
            self.assertEqual(
                tuple(
                    dict(row)
                    for row in connection.execute(
                        "SELECT * FROM relevance_query_operations ORDER BY operation_id"
                    )
                ),
                upgraded,
            )
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
        finally:
            connection.close()

    def test_provider_migration_preserves_existing_focus_and_availability_proof(self) -> None:
        prepared = self._create(focus_session_id=_uuid(), provider_plugin_id="example.vector")
        self._dispatch(prepared)
        succeeded = self._store.terminalize(
            operation_id=prepared.operation_id,
            expected_state=RelevanceQueryOperationState.IN_FLIGHT,
            terminal_state=RelevanceQueryOperationState.SUCCEEDED,
            failure_code=None,
            availability_proven=True,
            now="completed",
        )
        path = Path(self._temporary.name) / "before-provider-identity.sqlite3"
        connection = connect_database(path)
        try:
            migrations = load_migrations()
            run_migrations(connection, tuple(item for item in migrations if int(item.version) < 77))
            fields = asdict(succeeded)
            del fields["provider_plugin_id"]
            connection.execute(
                f"INSERT INTO relevance_query_operations ({','.join(fields)}) "
                f"VALUES ({','.join('?' for _ in fields)})",
                tuple(fields.values()),
            )
            before = dict(connection.execute("SELECT * FROM relevance_query_operations").fetchone())
            run_migrations(connection, migrations)
            after = dict(connection.execute("SELECT * FROM relevance_query_operations").fetchone())
            self.assertEqual(after, before | {"provider_plugin_id": None})
            with self.assertRaises(RelevanceQueryOperationValidationError):
                SQLiteRelevanceQueryOperationStore(connection).get(succeeded.operation_id)
        finally:
            connection.close()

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


class QueryWriteAdmissionTests(unittest.TestCase):
    # Reuse real service/SQLite fixture setup without inheriting its other tests.
    setUpClass = classmethod(fixture.StaleQueryAdmissionTests.setUpClass.__func__)
    tearDownClass = classmethod(fixture.StaleQueryAdmissionTests.tearDownClass.__func__)
    setUp = fixture.StaleQueryAdmissionTests.setUp
    event = fixture.StaleQueryAdmissionTests.event
    message = fixture.StaleQueryAdmissionTests.message
    discover = fixture.StaleQueryAdmissionTests.discover
    prepare = fixture.StaleQueryAdmissionTests.prepare

    _create = fixture.StaleQueryAdmissionTests._create
    _scope = fixture.StaleQueryAdmissionTests._scope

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
                    connection = session._connection
                    connection.execute("PRAGMA busy_timeout = 500")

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

                    connection.set_trace_callback(before_statement)
                    yield session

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

    def test_create_commits_before_a_later_writer(self):
        operation, observed = self._before_later_writer(
            self._create, statement_prefix="INSERT INTO relevance_query_operations"
        )
        self.assertEqual(observed, ("prepared", None, None))
        self.assertTrue(self.service._settlement_recovery.has_custody(operation.operation_id))

    def test_scope_binding_commits_before_a_later_writer(self):
        operation, scope = self._create(), self._scope()
        bound, observed = self._before_later_writer(
            lambda: self.service._bind_operation_scope(operation, authority_scope=scope),
            statement_prefix="UPDATE relevance_query_operations",
        )
        self.assertEqual(bound.authority_scope_digest, scope.digest)
        self.assertEqual(observed, ("prepared", scope.digest, None))

    def test_nonce_consumption_commits_before_a_later_writer(self):
        operation, scope = self._create(), self._scope()
        operation = self.service._bind_operation_scope(operation, authority_scope=scope)
        consumed, observed = self._before_later_writer(
            lambda: self.service._consume_operation_nonce(
                operation, nonce=operation.operation_nonce, authority_scope=scope
            ),
            statement_prefix="UPDATE relevance_query_operations",
        )
        self.assertTrue(consumed)
        self.assertEqual(observed[:2], ("in_flight", scope.digest))
        self.assertIsNotNone(observed[2])


if __name__ == "__main__":
    unittest.main()
