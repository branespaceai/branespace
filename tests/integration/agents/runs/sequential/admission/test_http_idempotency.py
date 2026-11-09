from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SEQUENTIAL_HTTP_CANCEL_COMMAND_NAME,
    SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS,
    SEQUENTIAL_HTTP_START_COMMAND_NAME,
    SequentialHttpCancellationFreshOutcome,
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyUnavailableError,
    SequentialHttpIdempotencyValidationError,
    SequentialHttpStartFreshOutcome,
    sequential_http_cancellation_fresh_row_disposition,
    sequential_http_idempotency_window,
    sequential_http_start_fresh_row_disposition,
    validate_sequential_http_idempotency_key,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
    sequential_http_cancel_request_digest,
    sequential_http_start_request_digest,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

NOW = "2026-08-02T12:00:00Z"
LATER = "2026-08-02T12:00:01Z"
EXPIRES_AT = "2026-08-03T12:00:00Z"
AUTHORITY_SCOPE = "app_home:/tmp/brane"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
INVOCATION_ID = "00000000-0000-4000-8000-000000000002"
JOB_ID = "00000000-0000-4000-8000-000000000020"
RUN_ID = "00000000-0000-4000-8000-000000000021"
DELEGATION_ID = "00000000-0000-4000-8000-000000000011"


def start_input(**changes: object) -> SequentialHttpStartIdempotencyInput:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "challenge_id": CHALLENGE_ID,
        "invocation_id": INVOCATION_ID,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "binding_digest": "sha256:" + "3" * 64,
        "plan_commitment": "hmac-sha256:" + "7" * 64,
    }
    payload.update(changes)
    return SequentialHttpStartIdempotencyInput(payload)


def cancellation_input(**changes: object) -> SequentialHttpCancelIdempotencyInput:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "job_id": JOB_ID,
        "run_id": RUN_ID,
        "delegation_id": DELEGATION_ID,
        "expected_delegation_revision": 7,
    }
    payload.update(changes)
    return SequentialHttpCancelIdempotencyInput(payload)


def read_record(
    home: Path,
    *,
    evidence,
) -> CommandIdempotencyRecord | None:
    with closing(connect_existing_database(database_path(home))) as connection:
        return SQLiteCommandIdempotencyRegistry(connection).get(
            scope=evidence.scope,
            idempotency_key=evidence.record.idempotency_key,
        )


class SequentialAgentHttpIdempotencyTests(unittest.TestCase):
    def test_start_and_cancellation_use_exact_independent_namespaces(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )

            start = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="shared-request-key",
                now=NOW,
            )
            cancellation = coordinator.reserve_cancellation(
                value=cancellation_input(),
                idempotency_key="shared-request-key",
                now=NOW,
            )

        self.assertEqual(start.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(cancellation.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(start.namespace, AgentRunSequentialCommandNamespace.START)
        self.assertEqual(
            cancellation.namespace,
            AgentRunSequentialCommandNamespace.CANCELLATION,
        )
        self.assertEqual(start.scope.command_name, SEQUENTIAL_HTTP_START_COMMAND_NAME)
        self.assertEqual(
            cancellation.scope.command_name,
            SEQUENTIAL_HTTP_CANCEL_COMMAND_NAME,
        )
        self.assertNotEqual(start.scope, cancellation.scope)
        self.assertNotEqual(start.request_digest, cancellation.request_digest)
        self.assertEqual(start.scope.caller_plugin_id, None)
        self.assertEqual(start.scope.capability_name, None)
        self.assertEqual(start.scope.requested_provider_id, None)

    def test_start_same_key_classifies_all_duplicate_states_and_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            value = start_input()

            in_progress = coordinator.reserve_start(
                value=value,
                idempotency_key="start-in-progress",
                now=NOW,
            )
            duplicate_in_progress = coordinator.reserve_start(
                value=value,
                idempotency_key="start-in-progress",
                now=LATER,
            )
            completed = coordinator.reserve_start(
                value=value,
                idempotency_key="start-completed",
                now=NOW,
            )
            coordinator.finalize_start(
                reservation=completed,
                outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                now=LATER,
            )
            duplicate_completed = coordinator.reserve_start(
                value=value,
                idempotency_key="start-completed",
                now=LATER,
            )
            failed = coordinator.reserve_start(
                value=value,
                idempotency_key="start-failed",
                now=NOW,
            )
            coordinator.finalize_start(
                reservation=failed,
                outcome=SequentialHttpStartFreshOutcome.ALREADY_RUNNING,
                now=LATER,
            )
            duplicate_failed = coordinator.reserve_start(
                value=value,
                idempotency_key="start-failed",
                now=LATER,
            )
            conflict = coordinator.reserve_start(
                value=start_input(plan_commitment="hmac-sha256:" + "8" * 64),
                idempotency_key="start-in-progress",
                now=LATER,
            )

        self.assertTrue(in_progress.is_fresh)
        self.assertEqual(
            duplicate_in_progress.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertEqual(
            duplicate_completed.state,
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
        )
        self.assertEqual(
            duplicate_failed.state,
            CommandIdempotencyReservationState.DUPLICATE_FAILED,
        )
        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertNotEqual(conflict.request_digest, conflict.record.request_digest)

    def test_cancellation_same_key_classifies_all_duplicate_states_and_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            value = cancellation_input()

            in_progress = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-in-progress",
                now=NOW,
            )
            duplicate_in_progress = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-in-progress",
                now=LATER,
            )
            completed = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-completed",
                now=NOW,
            )
            coordinator.finalize_cancellation(
                reservation=completed,
                outcome=SequentialHttpCancellationFreshOutcome.CANCELLED,
                now=LATER,
            )
            duplicate_completed = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-completed",
                now=LATER,
            )
            failed = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-failed",
                now=NOW,
            )
            coordinator.finalize_cancellation(
                reservation=failed,
                outcome=(SequentialHttpCancellationFreshOutcome.REVISION_CONFLICT),
                now=LATER,
            )
            duplicate_failed = coordinator.reserve_cancellation(
                value=value,
                idempotency_key="cancel-failed",
                now=LATER,
            )
            conflict = coordinator.reserve_cancellation(
                value=cancellation_input(expected_delegation_revision=8),
                idempotency_key="cancel-in-progress",
                now=LATER,
            )

        self.assertTrue(in_progress.is_fresh)
        self.assertEqual(
            duplicate_in_progress.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertEqual(
            duplicate_completed.state,
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
        )
        self.assertEqual(
            duplicate_failed.state,
            CommandIdempotencyReservationState.DUPLICATE_FAILED,
        )
        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertNotEqual(conflict.request_digest, conflict.record.request_digest)

    def test_start_fresh_row_disposition_table_is_exhaustive(self) -> None:
        expected = {
            SequentialHttpStartFreshOutcome.SUCCEEDED: (
                SequentialHttpFreshRowDisposition.COMPLETED
            ),
            SequentialHttpStartFreshOutcome.FAILED: SequentialHttpFreshRowDisposition.FAILED,
            SequentialHttpStartFreshOutcome.CANCELLED: (SequentialHttpFreshRowDisposition.FAILED),
            SequentialHttpStartFreshOutcome.ALREADY_RUNNING: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpStartFreshOutcome.ALREADY_TERMINAL: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpStartFreshOutcome.CHALLENGE_EXPIRED: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpStartFreshOutcome.PROVEN_PRECONSUMPTION_ROLLBACK: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpStartFreshOutcome.UNAVAILABLE: (SequentialHttpFreshRowDisposition.FAILED),
            SequentialHttpStartFreshOutcome.OUTCOME_UNKNOWN: (
                SequentialHttpFreshRowDisposition.IN_PROGRESS
            ),
        }

        self.assertEqual(set(expected), set(SequentialHttpStartFreshOutcome))
        for outcome, disposition in expected.items():
            with self.subTest(outcome=outcome):
                self.assertEqual(
                    sequential_http_start_fresh_row_disposition(outcome),
                    disposition,
                )

    def test_cancellation_fresh_row_disposition_table_is_exhaustive(self) -> None:
        expected = {
            SequentialHttpCancellationFreshOutcome.CANCELLED: (
                SequentialHttpFreshRowDisposition.COMPLETED
            ),
            SequentialHttpCancellationFreshOutcome.CANCELLATION_IN_PROGRESS: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpCancellationFreshOutcome.REVISION_CONFLICT: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpCancellationFreshOutcome.ALREADY_TERMINAL: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpCancellationFreshOutcome.PROVEN_NO_EFFECT_ROLLBACK: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpCancellationFreshOutcome.UNAVAILABLE: (
                SequentialHttpFreshRowDisposition.FAILED
            ),
            SequentialHttpCancellationFreshOutcome.OUTCOME_UNKNOWN: (
                SequentialHttpFreshRowDisposition.IN_PROGRESS
            ),
        }

        self.assertEqual(set(expected), set(SequentialHttpCancellationFreshOutcome))
        for outcome, disposition in expected.items():
            with self.subTest(outcome=outcome):
                self.assertEqual(
                    sequential_http_cancellation_fresh_row_disposition(outcome),
                    disposition,
                )

    def test_finalization_persists_exact_completed_failed_and_leave_in_progress_states(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            completed_reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="completed-key",
                now=NOW,
            )
            failed_reservation = coordinator.reserve_cancellation(
                value=cancellation_input(),
                idempotency_key="failed-key",
                now=NOW,
            )
            pending_reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="pending-key",
                now=NOW,
            )

            completed = coordinator.finalize_start(
                reservation=completed_reservation,
                outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                now=LATER,
            )
            failed = coordinator.finalize_cancellation(
                reservation=failed_reservation,
                outcome=(SequentialHttpCancellationFreshOutcome.CANCELLATION_IN_PROGRESS),
                now=LATER,
            )
            pending = coordinator.finalize_start(
                reservation=pending_reservation,
                outcome=SequentialHttpStartFreshOutcome.OUTCOME_UNKNOWN,
                now=LATER,
            )

            persisted_completed = read_record(home, evidence=completed_reservation)
            persisted_failed = read_record(home, evidence=failed_reservation)
            persisted_pending = read_record(home, evidence=pending_reservation)

        self.assertEqual(completed.disposition, SequentialHttpFreshRowDisposition.COMPLETED)
        self.assertTrue(completed.registry_write_attempted)
        self.assertTrue(completed.finalization_proven)
        self.assertEqual(persisted_completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(failed.disposition, SequentialHttpFreshRowDisposition.FAILED)
        self.assertTrue(failed.finalization_proven)
        self.assertEqual(persisted_failed.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(
            persisted_failed.failure_reason,
            SequentialHttpCancellationFreshOutcome.CANCELLATION_IN_PROGRESS.value,
        )
        self.assertEqual(pending.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertFalse(pending.registry_write_attempted)
        self.assertFalse(pending.finalization_proven)
        self.assertIsNone(pending.record)
        self.assertEqual(persisted_pending.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_exact_ttl_and_timestamp_validation_precede_registry_mutation(self) -> None:
        self.assertEqual(SEQUENTIAL_HTTP_IDEMPOTENCY_TTL_SECONDS, 24 * 60 * 60)
        self.assertEqual(sequential_http_idempotency_window(NOW), (NOW, EXPIRES_AT))
        for invalid in (
            "2026-08-02T12:00:00.000Z",
            "2026-08-02T12:00:00+00:00",
            "2026-08-02T12:00:00z",
        ):
            with (
                self.subTest(invalid=invalid),
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                sequential_http_idempotency_window(invalid)

        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="timestamp-key",
                now=NOW,
            )
            self.assertEqual(reservation.record.expires_at, EXPIRES_AT)
            with self.assertRaisesRegex(
                SequentialHttpIdempotencyValidationError,
                "precedes",
            ):
                coordinator.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                    now="2026-08-02T11:59:59Z",
                )
            persisted = read_record(home, evidence=reservation)

        self.assertEqual(persisted.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_stale_expected_reservation_never_overwrites_terminal_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="stale-key",
                now=NOW,
            )
            first = coordinator.finalize_start(
                reservation=reservation,
                outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                now=LATER,
            )
            stale = coordinator.finalize_start(
                reservation=reservation,
                outcome=SequentialHttpStartFreshOutcome.FAILED,
                now="2026-08-02T12:00:02Z",
            )
            persisted = read_record(home, evidence=reservation)

        self.assertTrue(first.finalization_proven)
        self.assertFalse(stale.finalization_proven)
        self.assertTrue(stale.registry_write_attempted)
        self.assertEqual(stale.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertIsNone(stale.record)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)

    def test_reservation_evidence_reconstructs_input_scope_digest_and_state_correlation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            evidence = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="evidence-key",
                now=NOW,
            )

        wrong_scope = CommandIdempotencyScope(
            command_name=SEQUENTIAL_HTTP_START_COMMAND_NAME,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE + "-other",
            profile_namespace="agent.run.sequential.trusted_host.v1",
        )
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "input, scope, and digest",
        ):
            replace(evidence, scope=wrong_scope)
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "input, scope, and digest",
        ):
            replace(evidence, request_digest="sha256:" + "9" * 64)
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "start reservation input",
        ):
            replace(evidence, command_input=cancellation_input())

        forged_reservation = CommandIdempotencyReservationResult(
            state=evidence.reservation.state,
            record=evidence.record,
            reason=evidence.reservation.reason,
        )
        object.__setattr__(
            forged_reservation,
            "state",
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
        )
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "cannot be reconstructed",
        ):
            replace(evidence, reservation=forged_reservation)
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "coordinator reservation",
        ):
            replace(evidence, _seal=object())

    def test_registry_result_for_another_valid_key_is_rejected_for_both_namespaces(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            other_start = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="other-start-key",
                now=NOW,
            )
            other_cancellation = coordinator.reserve_cancellation(
                value=cancellation_input(),
                idempotency_key="other-cancellation-key",
                now=NOW,
            )

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.commands.idempotency.reserve_command_idempotency",
                    return_value=other_start.reservation,
                ),
                self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "idempotency key drifted",
                ),
            ):
                coordinator.reserve_start(
                    value=start_input(),
                    idempotency_key="requested-start-key",
                    now=NOW,
                )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.commands.idempotency.reserve_command_idempotency",
                    return_value=other_cancellation.reservation,
                ),
                self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "idempotency key drifted",
                ),
            ):
                coordinator.reserve_cancellation(
                    value=cancellation_input(),
                    idempotency_key="requested-cancellation-key",
                    now=NOW,
                )

            with closing(connect_existing_database(database_path(home))) as connection:
                persisted_keys = frozenset(
                    row["idempotency_key"]
                    for row in connection.execute("SELECT idempotency_key FROM command_idempotency")
                )

        self.assertNotIn("other-start-key", repr(other_start))
        self.assertNotIn("other-cancellation-key", repr(other_cancellation))
        self.assertEqual(
            persisted_keys,
            frozenset({"other-start-key", "other-cancellation-key"}),
        )

    def test_successful_finalization_with_invalid_returned_evidence_is_not_rewritten(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="readback-uncertain",
                now=NOW,
            )
            calls = 0

            def complete_then_drift(**kwargs):
                nonlocal calls
                calls += 1
                completed = complete_command_idempotency(**kwargs)
                return replace(completed, updated_at="2026-08-02T12:00:02Z")

            with patch(
                "branespace.app.services.agents.runs.sequential.http.commands.idempotency.complete_command_idempotency",
                side_effect=complete_then_drift,
            ):
                uncertain = coordinator.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                    now=LATER,
                )
            persisted = read_record(home, evidence=reservation)

        self.assertEqual(calls, 1)
        self.assertFalse(uncertain.finalization_proven)
        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertIsNone(uncertain.record)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)

    def test_reservation_failure_is_safe_and_finalization_uncertainty_is_conservative(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.commands.idempotency.reserve_command_idempotency",
                    side_effect=CommandIdempotencyCommandError("private sqlite path"),
                ),
                self.assertRaises(SequentialHttpIdempotencyUnavailableError) as captured,
            ):
                coordinator.reserve_start(
                    value=start_input(),
                    idempotency_key="reservation-failure",
                    now=NOW,
                )
            self.assertNotIn("sqlite", str(captured.exception))

            reservation = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="finalization-uncertain",
                now=NOW,
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.http.commands.idempotency.complete_command_idempotency",
                side_effect=CommandIdempotencyCommandError("commit outcome unknown"),
            ):
                uncertain = coordinator.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                    now=LATER,
                )
            persisted = read_record(home, evidence=reservation)

        self.assertEqual(
            uncertain.requested_disposition,
            SequentialHttpFreshRowDisposition.COMPLETED,
        )
        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertFalse(uncertain.finalization_proven)
        self.assertIsNone(uncertain.record)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.IN_PROGRESS)

    def test_challenge_token_namespace_rejects_before_registry_access(self) -> None:
        token_shaped_key = "A" * 43
        with self.assertRaisesRegex(
            SequentialHttpIdempotencyValidationError,
            "challenge-token namespace",
        ):
            validate_sequential_http_idempotency_key(token_shaped_key)

        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.commands.idempotency.reserve_command_idempotency"
                ) as reserve,
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                coordinator.reserve_cancellation(
                    value=cancellation_input(),
                    idempotency_key=token_shaped_key,
                    now=NOW,
                )
            reserve.assert_not_called()

    def test_goal_challenge_token_hmac_key_and_content_hash_never_enter_rows_or_digests(
        self,
    ) -> None:
        forbidden = (
            "goal:run-the-private-command",
            "challenge-token:private",
            "hmac-key:private",
            "content-hash:private",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            first = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="content-free-key-one",
                now=NOW,
            )
            second = coordinator.reserve_start(
                value=start_input(),
                idempotency_key="content-free-key-two",
                now=NOW,
            )
            cancellation = coordinator.reserve_cancellation(
                value=cancellation_input(),
                idempotency_key="content-free-cancel-key",
                now=NOW,
            )
            with closing(connect_existing_database(database_path(home))) as connection:
                rows = tuple(
                    dict(row)
                    for row in connection.execute(
                        "SELECT * FROM command_idempotency ORDER BY command_name, idempotency_key"
                    )
                )

        self.assertEqual(first.request_digest, second.request_digest)
        self.assertEqual(first.request_digest, sequential_http_start_request_digest(start_input()))
        self.assertEqual(
            cancellation.request_digest,
            sequential_http_cancel_request_digest(cancellation_input()),
        )
        durable_text = json.dumps(rows, sort_keys=True)
        digest_text = first.request_digest + cancellation.request_digest
        for private_value in forbidden:
            self.assertNotIn(private_value, durable_text)
            self.assertNotIn(private_value, digest_text)
        self.assertNotIn("goal", start_input().to_payload())
        self.assertNotIn("token", start_input().to_payload())
        self.assertNotIn("idempotency_key", start_input().to_payload())
        self.assertNotIn("content_hash", start_input().to_payload())


if __name__ == "__main__":
    unittest.main()
