from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from tests.support.substrate.command_idempotency import (
    EXPIRES_AT,
    LATER,
    NOW,
    command_scope,
    digest_for,
    initialize_home,
    reserved_record,
)


class CommandIdempotencyAppServiceTests(unittest.TestCase):
    def test_app_service_reserve_does_not_create_missing_home_or_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            scope = command_scope()

            with self.assertRaisesRegex(CommandIdempotencyCommandError, "not initialized"):
                reserve_command_idempotency(
                    home=app_home,
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest_for(scope, value=1),
                    selected_provider_id=None,
                    invocation_id=None,
                    now=NOW,
                    expires_at=EXPIRES_AT,
                )

            self.assertFalse(app_home.exists())

    def test_app_service_reserve_uses_existing_database_and_passes_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope(requested_provider_id="provider.requested")

            result = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                now=NOW,
                expires_at=EXPIRES_AT,
            )

        self.assertEqual(result.state, CommandIdempotencyReservationState.RESERVED)
        self.assertIsNotNone(result.record)
        assert result.record is not None
        self.assertEqual(result.record.selected_provider_id, "provider.selected")
        self.assertEqual(result.record.invocation_id, "invocation-1")

    def test_app_service_duplicate_reserve_does_not_overwrite_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope(requested_provider_id="provider.requested")
            digest = digest_for(scope, value=1)
            reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest,
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            duplicate = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest,
                selected_provider_id="provider.other",
                invocation_id="invocation-2",
                now=LATER,
                expires_at=EXPIRES_AT,
            )

        self.assertEqual(
            duplicate.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertIsNotNone(duplicate.record)
        assert duplicate.record is not None
        self.assertEqual(duplicate.record.selected_provider_id, "provider.selected")
        self.assertEqual(duplicate.record.invocation_id, "invocation-1")

    def test_app_service_complete_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope()
            reservation = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            completed = complete_command_idempotency(
                home=app_home,
                expected_reservation=reserved_record(reservation),
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id="event-1",
                trace_event_sequence=7,
                now=LATER,
            )

        self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(completed.selected_provider_id, "provider.selected")
        self.assertEqual(completed.trace_event_sequence, 7)

    def test_app_service_fail_updates_existing_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope()
            reservation = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )

            failed = fail_command_idempotency(
                home=app_home,
                expected_reservation=reserved_record(reservation),
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id="provider.selected",
                invocation_id="invocation-1",
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category="provider_invocation",
                failure_reason="provider_failed",
                now=LATER,
            )

        self.assertEqual(failed.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(failed.failure_category, "provider_invocation")
        self.assertEqual(failed.failure_reason, "provider_failed")

    def test_app_service_translates_a_stale_finalizer_to_command_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialize_home(tmpdir)
            scope = command_scope()
            reservation = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=digest_for(scope, value=1),
                selected_provider_id=None,
                invocation_id=None,
                now=NOW,
                expires_at=EXPIRES_AT,
            )
            expected = reservation.record
            complete_command_idempotency(
                home=app_home,
                expected_reservation=expected,
                scope=scope,
                idempotency_key="request-1",
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                now=LATER,
            )

            with self.assertRaisesRegex(
                CommandIdempotencyCommandError,
                "completion failed: command idempotency reservation is no longer current",
            ):
                complete_command_idempotency(
                    home=app_home,
                    expected_reservation=expected,
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id=None,
                    invocation_id=None,
                    trace_event_id=None,
                    trace_event_sequence=None,
                    now="2026-06-24T10:00:02Z",
                )


if __name__ == "__main__":
    unittest.main()
