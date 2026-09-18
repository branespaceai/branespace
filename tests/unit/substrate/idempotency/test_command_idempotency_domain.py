from __future__ import annotations

import inspect
import math
import unittest

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
    validate_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.governance.command_idempotency import CommandIdempotencyRegistry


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

    def test_profile_namespace_is_an_optional_bounded_non_content_identifier(self) -> None:
        self.assertIsNone(command_scope().profile_namespace)
        namespace = "agent.run.single_move.memory_aware.v1"
        self.assertEqual(
            command_scope(profile_namespace=namespace).profile_namespace,
            namespace,
        )

        invalid_namespaces = (
            "",
            " ",
            " padded.identifier ",
            "Agent.run.v1",
            "agent-run.v1",
            "agent..run.v1",
            "agent.1run.v1",
            "a" * 256,
        )
        for namespace in invalid_namespaces:
            with (
                self.subTest(namespace=namespace),
                self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "profile_namespace",
                ),
            ):
                command_scope(profile_namespace=namespace)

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

    def test_none_profile_namespace_preserves_the_existing_canonical_digest(self) -> None:
        digest = command_idempotency_request_digest(
            scope=command_scope(profile_namespace=None),
            payload={"value": 1},
        )

        self.assertEqual(
            digest,
            "sha256:f194bc8c1ff11f533bbdd62c683f94d1e2b8b9bbcc1f8eb7b468918ac1befb5d",
        )

    def test_profile_namespace_participates_in_the_canonical_digest(self) -> None:
        payload = {"value": 1}
        legacy = command_idempotency_request_digest(scope=command_scope(), payload=payload)
        memory_aware = command_idempotency_request_digest(
            scope=command_scope(profile_namespace="agent.run.single_move.memory_aware.v1"),
            payload=payload,
        )

        self.assertNotEqual(memory_aware, legacy)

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

    def test_record_trace_event_sequence_accepts_none_or_positive_int_only(self) -> None:
        self.assertIsNone(command_record(trace_event_sequence=None).trace_event_sequence)
        self.assertEqual(command_record(trace_event_sequence=1).trace_event_sequence, 1)

        invalid_sequences = (True, False, "1", 0, -1)
        for sequence in invalid_sequences:
            with (
                self.subTest(sequence=sequence),
                self.assertRaisesRegex(
                    CommandIdempotencyValidationError,
                    "trace_event_sequence",
                ),
            ):
                command_record(trace_event_sequence=sequence)  # type: ignore[arg-type]

    def test_record_wraps_invalid_state_as_domain_validation_error(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "state"):
            command_record(state="unknown")

    def test_failure_metadata_accepts_only_conservative_codes(self) -> None:
        valid_codes = ("provider_error", "timeout", "provider.error-1", "4xx_timeout")
        for code in valid_codes:
            with self.subTest(code=code):
                record = command_record(failure_category=code, failure_reason=code)

            self.assertEqual(record.failure_category, code)
            self.assertEqual(record.failure_reason, code)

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

    def test_failure_reason_rejects_free_text_and_path_like_values(self) -> None:
        invalid_codes = (
            "",
            " timeout",
            "timeout ",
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
            "r" * 257,
        )
        for code in invalid_codes:
            with (
                self.subTest(code=code),
                self.assertRaisesRegex(CommandIdempotencyValidationError, "failure_reason"),
            ):
                command_record(failure_category="provider_error", failure_reason=code)

    def test_reservation_result_validates_record_when_present(self) -> None:
        record = command_record()

        result = CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.RESERVED,
            record=record,
            reason="reserved",
        )

        self.assertIs(result.record, record)
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "record"):
            CommandIdempotencyReservationResult(
                state=CommandIdempotencyReservationState.RESERVED,
                record="not-a-record",  # type: ignore[arg-type]
                reason="reserved",
            )

    def test_reservation_result_wraps_invalid_state_as_domain_validation_error(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "state"):
            CommandIdempotencyReservationResult(
                state="unknown",  # type: ignore[arg-type]
                record=command_record(),
                reason="reserved",
            )

    def test_every_reservation_result_requires_the_exact_record_snapshot(self) -> None:
        for state in CommandIdempotencyReservationState:
            with (
                self.subTest(state=state),
                self.assertRaisesRegex(CommandIdempotencyValidationError, "record"),
            ):
                CommandIdempotencyReservationResult(
                    state=state,
                    record=None,  # type: ignore[arg-type]
                    reason="bounded result",
                )

    def test_reservation_state_requires_a_coherent_record_state(self) -> None:
        incoherent = (
            (
                CommandIdempotencyReservationState.RESERVED,
                CommandIdempotencyRecordState.COMPLETED,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
                CommandIdempotencyRecordState.FAILED,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
                CommandIdempotencyRecordState.IN_PROGRESS,
            ),
            (
                CommandIdempotencyReservationState.DUPLICATE_FAILED,
                CommandIdempotencyRecordState.COMPLETED,
            ),
        )
        for reservation_state, record_state in incoherent:
            with (
                self.subTest(
                    reservation_state=reservation_state,
                    record_state=record_state,
                ),
                self.assertRaisesRegex(CommandIdempotencyValidationError, "coherent"),
            ):
                CommandIdempotencyReservationResult(
                    state=reservation_state,
                    record=command_record(state=record_state),
                    reason="bounded result",
                )

        conflict = CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.CONFLICT,
            record=command_record(state=CommandIdempotencyRecordState.COMPLETED),
            reason="bounded conflict",
        )
        self.assertEqual(conflict.record.state, CommandIdempotencyRecordState.COMPLETED)

    def test_registry_port_preserves_optional_reservation_and_failure_metadata(self) -> None:
        get_signature = inspect.signature(CommandIdempotencyRegistry.get)
        reserve_signature = inspect.signature(CommandIdempotencyRegistry.reserve)
        fail_signature = inspect.signature(CommandIdempotencyRegistry.fail)
        self.assertEqual(
            set(get_signature.parameters),
            {"self", "scope", "idempotency_key"},
        )
        self.assertIn("expected_reservation", fail_signature.parameters)
        for parameter_name in ("selected_provider_id", "invocation_id"):
            self.assertIn(parameter_name, reserve_signature.parameters)
        for parameter_name in (
            "selected_provider_id",
            "invocation_id",
            "trace_event_id",
            "trace_event_sequence",
        ):
            self.assertIn(parameter_name, fail_signature.parameters)

        class RecordingCommandIdempotencyRegistry:
            def __init__(self) -> None:
                self.reserved_metadata: dict[str, object] = {}
                self.failed_metadata: dict[str, object] = {}

            def get(
                self,
                *,
                scope: CommandIdempotencyScope,
                idempotency_key: str,
            ) -> CommandIdempotencyRecord | None:
                if scope == command_scope() and idempotency_key == "abc-123":
                    return command_record()
                return None

            def reserve(
                self,
                *,
                scope: CommandIdempotencyScope,
                idempotency_key: str,
                request_digest: str,
                selected_provider_id: str | None,
                invocation_id: str | None,
                now: str,
                expires_at: str,
            ) -> CommandIdempotencyReservationResult:
                self.reserved_metadata = {
                    "scope": scope,
                    "idempotency_key": idempotency_key,
                    "request_digest": request_digest,
                    "selected_provider_id": selected_provider_id,
                    "invocation_id": invocation_id,
                    "now": now,
                    "expires_at": expires_at,
                }
                return CommandIdempotencyReservationResult(
                    state=CommandIdempotencyReservationState.RESERVED,
                    record=command_record(),
                    reason="reserved",
                )

            def complete(
                self,
                *,
                expected_reservation: CommandIdempotencyRecord,
                scope: CommandIdempotencyScope,
                idempotency_key: str,
                selected_provider_id: str | None,
                invocation_id: str | None,
                trace_event_id: str | None,
                trace_event_sequence: int | None,
                now: str,
            ) -> CommandIdempotencyRecord:
                return command_record(trace_event_sequence=trace_event_sequence)

            def fail(
                self,
                *,
                expected_reservation: CommandIdempotencyRecord,
                scope: CommandIdempotencyScope,
                idempotency_key: str,
                selected_provider_id: str | None,
                invocation_id: str | None,
                trace_event_id: str | None,
                trace_event_sequence: int | None,
                failure_category: str,
                failure_reason: str,
                now: str,
            ) -> CommandIdempotencyRecord:
                self.failed_metadata = {
                    "expected_reservation": expected_reservation,
                    "scope": scope,
                    "idempotency_key": idempotency_key,
                    "selected_provider_id": selected_provider_id,
                    "invocation_id": invocation_id,
                    "trace_event_id": trace_event_id,
                    "trace_event_sequence": trace_event_sequence,
                    "failure_category": failure_category,
                    "failure_reason": failure_reason,
                    "now": now,
                }
                return command_record(trace_event_sequence=trace_event_sequence)

        registry: CommandIdempotencyRegistry = RecordingCommandIdempotencyRegistry()
        scope = command_scope()
        digest = command_idempotency_request_digest(scope=scope, payload={"value": 1})
        expected_reservation = command_record()

        looked_up = registry.get(scope=scope, idempotency_key="abc-123")
        registry.reserve(
            scope=scope,
            idempotency_key="abc-123",
            request_digest=digest,
            selected_provider_id="provider-1",
            invocation_id="invocation-1",
            now="2026-06-24T00:00:00Z",
            expires_at="2026-06-25T00:00:00Z",
        )
        registry.fail(
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key="abc-123",
            selected_provider_id="provider-1",
            invocation_id="invocation-1",
            trace_event_id="event-1",
            trace_event_sequence=7,
            failure_category="provider_error",
            failure_reason="failed",
            now="2026-06-24T00:00:01Z",
        )

        self.assertIsNotNone(looked_up)
        assert looked_up is not None
        self.assertEqual(looked_up.scope, scope)
        self.assertEqual(looked_up.idempotency_key, "abc-123")
        self.assertEqual(registry.reserved_metadata["selected_provider_id"], "provider-1")
        self.assertEqual(registry.reserved_metadata["invocation_id"], "invocation-1")
        self.assertEqual(registry.failed_metadata["selected_provider_id"], "provider-1")
        self.assertEqual(registry.failed_metadata["invocation_id"], "invocation-1")
        self.assertEqual(registry.failed_metadata["trace_event_id"], "event-1")
        self.assertEqual(registry.failed_metadata["trace_event_sequence"], 7)
        self.assertIs(registry.failed_metadata["expected_reservation"], expected_reservation)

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
