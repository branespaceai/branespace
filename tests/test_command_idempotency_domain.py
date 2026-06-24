from __future__ import annotations

import math
import unittest

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
    validate_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN


def command_scope(
    *,
    command_name: str = "kernel.capability_invocations.invoke",
    authority_scope: str = "app_home:/tmp/branespace",
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id="ai.branespace.system.caller_probe",
        capability_name="system.provider_probe.observe",
    )


class CommandIdempotencyDomainTests(unittest.TestCase):
    def test_scope_requires_non_empty_unpadded_required_fields(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "command_name"):
            CommandIdempotencyScope(
                command_name=" ",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="app_home:/tmp/branespace",
            )
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "authority_scope"):
            CommandIdempotencyScope(
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=" app_home:/tmp/branespace ",
            )

    def test_optional_scope_fields_must_be_non_empty_when_present(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "caller_plugin_id"):
            CommandIdempotencyScope(
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="app_home:/tmp/branespace",
                caller_plugin_id="",
            )

    def test_idempotency_key_is_a_bounded_unpadded_string(self) -> None:
        self.assertEqual(validate_idempotency_key("abc-123"), "abc-123")
        for key in ("", " ", " padded ", "a" * 129):
            with self.subTest(key=key), self.assertRaises(CommandIdempotencyValidationError):
                validate_idempotency_key(key)

    def test_request_digest_is_canonical_and_rejects_non_json_payload(self) -> None:
        scope = command_scope()

        first = command_idempotency_request_digest(
            scope=scope,
            payload={"b": [2, 1], "a": {"nested": True}},
        )
        second = command_idempotency_request_digest(
            scope=scope,
            payload={"a": {"nested": True}, "b": [2, 1]},
        )

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))
        with self.assertRaises(CommandIdempotencyValidationError):
            command_idempotency_request_digest(scope=scope, payload={"bad": math.nan})

    def test_digest_validation_accepts_only_lowercase_sha256_hex(self) -> None:
        valid_digest = command_idempotency_request_digest(
            scope=command_scope(),
            payload={"value": 1},
        )

        self.assertEqual(validate_digest(valid_digest), valid_digest)
        invalid_digests = (
            "sha256:",
            f"sha256:{'a' * 63}",
            f"sha256:{'g' * 64}",
            f"sha256:{'A' * 64}",
            f" {valid_digest}",
            f"{valid_digest} ",
        )
        for digest in invalid_digests:
            with self.subTest(digest=digest), self.assertRaises(CommandIdempotencyValidationError):
                validate_digest(digest)

    def test_request_digest_changes_when_payload_or_scope_changes(self) -> None:
        scope = command_scope()
        baseline = command_idempotency_request_digest(
            scope=scope,
            payload={"value": 1},
        )
        changed_payload = command_idempotency_request_digest(
            scope=scope,
            payload={"value": 2},
        )
        changed_scope = command_idempotency_request_digest(
            scope=command_scope(authority_scope="app_home:/tmp/branespace-other"),
            payload={"value": 1},
        )

        self.assertNotEqual(baseline, changed_payload)
        self.assertNotEqual(baseline, changed_scope)

    def test_record_requires_scope_value(self) -> None:
        digest = command_idempotency_request_digest(
            scope=command_scope(),
            payload={"value": 1},
        )

        with self.assertRaisesRegex(CommandIdempotencyValidationError, "scope"):
            CommandIdempotencyRecord(
                scope="not-a-scope",  # type: ignore[arg-type]
                idempotency_key="abc-123",
                request_digest=digest,
                state=CommandIdempotencyRecordState.IN_PROGRESS,
                selected_provider_id=None,
                invocation_id=None,
                trace_event_id=None,
                trace_event_sequence=None,
                failure_category=None,
                failure_reason=None,
                created_at="2026-06-24T00:00:00Z",
                updated_at="2026-06-24T00:00:00Z",
                expires_at="2026-06-25T00:00:00Z",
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
