from __future__ import annotations

import tempfile
import unittest
from contextlib import closing

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyValidationError,
)
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    LATER,
    NOW,
    command_idempotency_count,
    command_scope,
    digest_for,
    initialize_home,
    reserved_record,
    table_columns,
)


class CommandIdempotencySQLiteIntegrationTests(unittest.TestCase):
    def test_reserve_creates_in_progress_record_without_payload_response_or_token_columns(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)

                result = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                columns = table_columns(connection)
                row_count = command_idempotency_count(connection)

        self.assertEqual(result.state, CommandIdempotencyReservationState.RESERVED)
        self.assertIsNotNone(result.record)
        self.assertEqual(result.reason, "idempotency key reserved.")
        assert result.record is not None
        self.assertEqual(result.record.scope, scope)
        self.assertEqual(result.record.idempotency_key, "request-1")
        self.assertEqual(result.record.request_digest, digest)
        self.assertEqual(result.record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertIsNone(result.record.selected_provider_id)
        self.assertIsNone(result.record.invocation_id)
        self.assertEqual(result.record.created_at, NOW)
        self.assertEqual(result.record.updated_at, NOW)
        self.assertEqual(result.record.expires_at, EXPIRES_AT)
        self.assertEqual(row_count, 1)
        for forbidden in ("payload", "response", "token"):
            self.assertFalse(any(forbidden in column for column in columns))

    def test_reserve_rejects_raw_secret_shaped_idempotency_key_without_writing_row(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()

                with self.assertRaises(CommandIdempotencyValidationError):
                    registry.reserve(
                        scope=scope,
                        idempotency_key="sk-live-not-metadata",
                        request_digest=digest_for(scope, value=1),
                        selected_provider_id=None,
                        invocation_id=None,
                        now=NOW,
                        expires_at=EXPIRES_AT,
                    )

                row_count = command_idempotency_count(connection)

            self.assertEqual(row_count, 0)

    def test_reserve_requires_a_canonical_strictly_positive_expiration_window(self) -> None:
        invalid_windows = (
            (NOW, NOW),
            (NOW, "2026-06-24T09:59:59Z"),
            ("2026-06-24T10:00:00+00:00", EXPIRES_AT),
            (NOW, "2026-06-25T10:00:00.000Z"),
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                for index, (now, expires_at) in enumerate(invalid_windows):
                    with (
                        self.subTest(now=now, expires_at=expires_at),
                        self.assertRaises(CommandIdempotencyValidationError),
                    ):
                        registry.reserve(
                            scope=scope,
                            idempotency_key=f"request-{index}",
                            request_digest=digest_for(scope, value=index),
                            selected_provider_id=None,
                            invocation_id=None,
                            now=now,
                            expires_at=expires_at,
                        )
                row_count = command_idempotency_count(connection)

        self.assertEqual(row_count, 0)

    def test_reserve_stores_selected_provider_and_invocation_ids_when_supplied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope(requested_provider_id="provider.requested")

                result = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id="provider.selected",
                    invocation_id="invocation-1",
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

        self.assertIsNotNone(result.record)
        assert result.record is not None
        self.assertEqual(result.record.selected_provider_id, "provider.selected")
        self.assertEqual(result.record.invocation_id, "invocation-1")

    def test_profile_namespace_is_part_of_the_persisted_reservation_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                legacy_scope = command_scope()
                memory_scope = command_scope(
                    profile_namespace="agent.run.single_move.memory_aware.v1"
                )

                legacy = registry.reserve(
                    scope=legacy_scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(legacy_scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                memory = registry.reserve(
                    scope=memory_scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(memory_scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                row_count = command_idempotency_count(connection)

        self.assertEqual(legacy.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(memory.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(row_count, 2)
        self.assertIsNotNone(legacy.record)
        self.assertIsNotNone(memory.record)
        assert legacy.record is not None
        assert memory.record is not None
        self.assertIsNone(legacy.record.scope.profile_namespace)
        self.assertEqual(
            memory.record.scope.profile_namespace,
            "agent.run.single_move.memory_aware.v1",
        )

    def test_duplicate_same_request_is_classified_without_new_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)
                registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                changes_after_reservation = connection.total_changes
                duplicate = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id="provider.selected",
                    invocation_id="invocation-duplicate",
                    now=LATER,
                    expires_at=EXPIRES_AT,
                )
                self.assertEqual(connection.total_changes, changes_after_reservation)
                row_count = command_idempotency_count(connection)

        self.assertEqual(
            duplicate.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertEqual(duplicate.reason, "idempotency key already has matching request.")
        self.assertIsNotNone(duplicate.record)
        assert duplicate.record is not None
        self.assertIsNone(duplicate.record.selected_provider_id)
        self.assertIsNone(duplicate.record.invocation_id)
        self.assertEqual(row_count, 1)

    def test_same_key_different_request_is_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                original_digest = digest_for(scope, value=1)
                registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=original_digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                changes_after_reservation = connection.total_changes
                conflict = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=2),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=LATER,
                    expires_at=EXPIRES_AT,
                )
                self.assertEqual(connection.total_changes, changes_after_reservation)
                row_count = command_idempotency_count(connection)

        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertEqual(conflict.reason, "idempotency key reused for different request.")
        self.assertIsNotNone(conflict.record)
        assert conflict.record is not None
        self.assertEqual(conflict.record.request_digest, original_digest)
        self.assertEqual(row_count, 1)

    def test_complete_then_duplicate_returns_bounded_completed_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                completed = registry.complete(
                    expected_reservation=reserved_record(reservation),
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id="provider.selected",
                    invocation_id="invocation-1",
                    trace_event_id="event-1",
                    trace_event_sequence=7,
                    now=LATER,
                )
                duplicate = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now="2026-06-24T10:00:02Z",
                    expires_at=EXPIRES_AT,
                )

        self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(duplicate.state, CommandIdempotencyReservationState.DUPLICATE_COMPLETED)
        self.assertIsNotNone(duplicate.record)
        assert duplicate.record is not None
        self.assertEqual(duplicate.record.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(duplicate.record.selected_provider_id, "provider.selected")
        self.assertEqual(duplicate.record.invocation_id, "invocation-1")
        self.assertEqual(duplicate.record.trace_event_id, "event-1")
        self.assertEqual(duplicate.record.trace_event_sequence, 7)
        self.assertIsNone(duplicate.record.failure_category)
        self.assertIsNone(duplicate.record.failure_reason)

    def test_complete_missing_record_raises_clear_validation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="missing",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                connection.execute(
                    "DELETE FROM command_idempotency WHERE idempotency_key = ?",
                    ("missing",),
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "reservation is no longer current",
                ):
                    registry.complete(
                        expected_reservation=reserved_record(reservation),
                        scope=scope,
                        idempotency_key="missing",
                        selected_provider_id="provider.selected",
                        invocation_id="invocation-1",
                        trace_event_id="event-1",
                        trace_event_sequence=7,
                        now=LATER,
                    )

    def test_failed_then_duplicate_returns_bounded_failed_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                failed = registry.fail(
                    expected_reservation=reserved_record(reservation),
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id="provider.selected",
                    invocation_id="invocation-1",
                    trace_event_id="event-1",
                    trace_event_sequence=8,
                    failure_category="provider_error",
                    failure_reason="timeout",
                    now=LATER,
                )
                duplicate = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now="2026-06-24T10:00:02Z",
                    expires_at=EXPIRES_AT,
                )

        self.assertEqual(failed.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(duplicate.state, CommandIdempotencyReservationState.DUPLICATE_FAILED)
        self.assertIsNotNone(duplicate.record)
        assert duplicate.record is not None
        self.assertEqual(duplicate.record.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(duplicate.record.selected_provider_id, "provider.selected")
        self.assertEqual(duplicate.record.invocation_id, "invocation-1")
        self.assertEqual(duplicate.record.trace_event_id, "event-1")
        self.assertEqual(duplicate.record.trace_event_sequence, 8)
        self.assertEqual(duplicate.record.failure_category, "provider_error")
        self.assertEqual(duplicate.record.failure_reason, "timeout")

    def test_fail_missing_record_raises_clear_validation_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="missing",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                connection.execute(
                    "DELETE FROM command_idempotency WHERE idempotency_key = ?",
                    ("missing",),
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "reservation is no longer current",
                ):
                    registry.fail(
                        expected_reservation=reserved_record(reservation),
                        scope=scope,
                        idempotency_key="missing",
                        selected_provider_id="provider.selected",
                        invocation_id="invocation-1",
                        trace_event_id="event-1",
                        trace_event_sequence=8,
                        failure_category="provider_error",
                        failure_reason="timeout",
                        now=LATER,
                    )

    def test_fail_rejects_oversized_failure_metadata_before_writing(self) -> None:
        invalid_failures = (
            ("category", {"failure_category": "c" * 65, "failure_reason": "timeout"}),
            ("reason", {"failure_category": "provider_error", "failure_reason": "r" * 257}),
        )

        for label, overrides in invalid_failures:
            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = initialize_home(tmpdir)
                with closing(connect_database(database_path(app_home))) as connection:
                    registry = SQLiteCommandIdempotencyRegistry(connection)
                    scope = command_scope()
                    reservation = registry.reserve(
                        scope=scope,
                        idempotency_key="request-1",
                        request_digest=digest_for(scope, value=1),
                        selected_provider_id=None,
                        invocation_id=None,
                        now=NOW,
                        expires_at=EXPIRES_AT,
                    )

                    with (
                        self.subTest(label=label),
                        self.assertRaises(CommandIdempotencyValidationError),
                    ):
                        registry.fail(
                            expected_reservation=reserved_record(reservation),
                            scope=scope,
                            idempotency_key="request-1",
                            selected_provider_id="provider.selected",
                            invocation_id="invocation-1",
                            trace_event_id="event-1",
                            trace_event_sequence=8,
                            now=LATER,
                            **overrides,
                        )

                    record = registry.get(scope=scope, idempotency_key="request-1")

            self.assertIsNotNone(record)
            assert record is not None
            self.assertEqual(record.state, CommandIdempotencyRecordState.IN_PROGRESS)
            self.assertIsNone(record.failure_category)
            self.assertIsNone(record.failure_reason)

    def test_fail_rejects_traceback_like_failure_reason_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "failure_reason",
                ):
                    registry.fail(
                        expected_reservation=reserved_record(reservation),
                        scope=scope,
                        idempotency_key="request-1",
                        selected_provider_id="provider.selected",
                        invocation_id="invocation-1",
                        trace_event_id="event-1",
                        trace_event_sequence=8,
                        failure_category="provider_error",
                        failure_reason="Traceback /Users/example/plugin.py SECRET=abc",
                        now=LATER,
                    )

                record = registry.get(scope=scope, idempotency_key="request-1")

        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertIsNone(record.failure_category)
        self.assertIsNone(record.failure_reason)

    def test_reserve_prunes_expired_records_opportunistically_during_registry_access(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                expired_scope = command_scope(authority_scope="app_home:/tmp/expired")
                fresh_scope = command_scope(authority_scope="app_home:/tmp/fresh")
                registry.reserve(
                    scope=expired_scope,
                    idempotency_key="expired",
                    request_digest=digest_for(expired_scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now="2026-06-24T09:00:00Z",
                    expires_at="2026-06-24T09:30:00Z",
                )

                registry.reserve(
                    scope=fresh_scope,
                    idempotency_key="fresh",
                    request_digest=digest_for(fresh_scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                expired = registry.get(scope=expired_scope, idempotency_key="expired")
                fresh = registry.get(scope=fresh_scope, idempotency_key="fresh")
                row_count = command_idempotency_count(connection)

        self.assertIsNone(expired)
        self.assertIsNotNone(fresh)
        self.assertEqual(row_count, 1)

    def test_stale_completion_cannot_overwrite_same_digest_null_identity_replacement(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)
                original = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now="2026-06-24T09:00:00Z",
                    expires_at="2026-06-24T09:30:00Z",
                )
                replacement = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "reservation is no longer current",
                ):
                    registry.complete(
                        expected_reservation=reserved_record(original),
                        scope=scope,
                        idempotency_key="request-1",
                        selected_provider_id="provider.stale",
                        invocation_id="invocation-stale",
                        trace_event_id=None,
                        trace_event_sequence=None,
                        now=LATER,
                    )
                current = registry.get(scope=scope, idempotency_key="request-1")

        self.assertEqual(replacement.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(current, replacement.record)

    def test_stale_failure_cannot_overwrite_same_digest_null_identity_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                digest = digest_for(scope, value=1)
                original = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now="2026-06-24T09:00:00Z",
                    expires_at="2026-06-24T09:30:00Z",
                )
                replacement = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "reservation is no longer current",
                ):
                    registry.fail(
                        expected_reservation=reserved_record(original),
                        scope=scope,
                        idempotency_key="request-1",
                        selected_provider_id="provider.stale",
                        invocation_id="invocation-stale",
                        trace_event_id=None,
                        trace_event_sequence=None,
                        failure_category="provider_error",
                        failure_reason="timeout",
                        now=LATER,
                    )
                current = registry.get(scope=scope, idempotency_key="request-1")

        self.assertEqual(replacement.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(current, replacement.record)

    def test_terminal_record_cannot_be_rewritten_by_a_second_finalizer(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                scope = command_scope()
                reservation = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )
                expected = reserved_record(reservation)
                completed = registry.complete(
                    expected_reservation=expected,
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id="provider.selected",
                    invocation_id="invocation-1",
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now=LATER,
                )

                with self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "reservation is no longer current",
                ):
                    registry.fail(
                        expected_reservation=expected,
                        scope=scope,
                        idempotency_key="request-1",
                        selected_provider_id="provider.other",
                        invocation_id="invocation-2",
                        trace_event_id=None,
                        trace_event_sequence=None,
                        failure_category="provider_error",
                        failure_reason="timeout",
                        now="2026-06-24T10:00:02Z",
                    )
                current = registry.get(scope=scope, idempotency_key="request-1")

        self.assertEqual(current, completed)

    def test_rows_do_not_include_forbidden_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                columns = table_columns(connection)

        forbidden_fragments = (
            "payload",
            "response",
            "token",
            "secret",
            "handler",
            "module",
            "traceback",
            "locals",
            "source_path",
            "permission",
        )
        for column in columns:
            for fragment in forbidden_fragments:
                with self.subTest(column=column, fragment=fragment):
                    self.assertNotIn(fragment, column)


if __name__ == "__main__":
    unittest.main()
