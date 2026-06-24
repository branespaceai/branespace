from __future__ import annotations

import math
import unittest

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN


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
        scope = CommandIdempotencyScope(
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="app_home:/tmp/branespace",
            caller_plugin_id="ai.branespace.system.caller_probe",
            capability_name="system.provider_probe.observe",
        )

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

    def test_states_are_exact_operational_values(self) -> None:
        self.assertEqual(CommandIdempotencyRecordState.IN_PROGRESS.value, "in_progress")
        self.assertEqual(CommandIdempotencyRecordState.COMPLETED.value, "completed")
        self.assertEqual(CommandIdempotencyRecordState.FAILED.value, "failed")
        self.assertEqual(CommandIdempotencyReservationState.RESERVED.value, "reserved")
        self.assertEqual(
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS.value,
            "duplicate_in_progress",
        )
        self.assertEqual(CommandIdempotencyReservationState.CONFLICT.value, "conflict")


if __name__ == "__main__":
    unittest.main()
