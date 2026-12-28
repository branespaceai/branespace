from __future__ import annotations

import unittest

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN


def command_scope(
    *,
    command_name: str = "kernel.capability_invocations.invoke",
    authority_scope: str = "app_home:/tmp/branespace",
    profile_namespace: str | None = None,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id="ai.branespace.system.caller_probe",
        capability_name="system.provider_probe.observe",
        profile_namespace=profile_namespace,
    )


def command_record(
    *,
    state: CommandIdempotencyRecordState | str = CommandIdempotencyRecordState.IN_PROGRESS,
    trace_event_sequence: int | None = None,
    failure_category: str | None = None,
    failure_reason: str | None = None,
) -> CommandIdempotencyRecord:
    scope = command_scope()
    return CommandIdempotencyRecord(
        scope=scope,
        idempotency_key="abc-123",
        request_digest=command_idempotency_request_digest(
            scope=scope,
            payload={"value": 1},
        ),
        state=state,  # type: ignore[arg-type]
        selected_provider_id=None,
        invocation_id=None,
        trace_event_id="event-1" if trace_event_sequence is not None else None,
        trace_event_sequence=trace_event_sequence,
        failure_category=failure_category,
        failure_reason=failure_reason,
        created_at="2026-06-24T00:00:00Z",
        updated_at="2026-06-24T00:00:00Z",
        expires_at="2026-06-25T00:00:00Z",
    )


class CommandIdempotencyDomainTests(unittest.TestCase):
    def test_record_wraps_invalid_state_as_domain_validation_error(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "state"):
            command_record(state="unknown")

    def test_failure_category_rejects_free_text_and_path_like_values(self) -> None:
        invalid_codes = (
            "",
            " provider_error",
            "provider_error ",
            "provider error",
            "ProviderError",
            "x:y",
            "secret=abc",
            "/tmp/plugin.py",
            r"tmp\plugin.py",
            ".hidden",
            "Traceback /Users/example/plugin.py SECRET=abc",
            "line\nbreak",
            "123",
            "c" * 65,
        )
        for code in invalid_codes:
            with (
                self.subTest(code=code),
                self.assertRaisesRegex(CommandIdempotencyValidationError, "failure_category"),
            ):
                command_record(failure_category=code, failure_reason="timeout")

    def test_reservation_result_wraps_invalid_state_as_domain_validation_error(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "state"):
            CommandIdempotencyReservationResult(
                state="unknown",  # type: ignore[arg-type]
                record=command_record(),
                reason="reserved",
            )

    def test_states_are_exact_operational_values(self) -> None:
        self.assertEqual(CommandIdempotencyRecordState.IN_PROGRESS.value, "in_progress")
        self.assertEqual(CommandIdempotencyRecordState.COMPLETED.value, "completed")
        self.assertEqual(CommandIdempotencyRecordState.FAILED.value, "failed")
        self.assertEqual(CommandIdempotencyReservationState.RESERVED.value, "reserved")
        self.assertEqual(
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS.value,
            "duplicate_in_progress",
        )
        self.assertEqual(
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED.value,
            "duplicate_completed",
        )
        self.assertEqual(
            CommandIdempotencyReservationState.DUPLICATE_FAILED.value,
            "duplicate_failed",
        )
        self.assertEqual(CommandIdempotencyReservationState.CONFLICT.value, "conflict")


if __name__ == "__main__":
    unittest.main()
