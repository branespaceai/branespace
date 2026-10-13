from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SEQUENTIAL_HTTP_START_COMMAND_NAME,
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyUnavailableError,
    SequentialHttpIdempotencyValidationError,
    SequentialHttpStartFreshOutcome,
)
from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
    SequentialHttpConstructionIdempotencyTerminalEvidence,
    _canonical_timestamp,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    read_command_idempotency,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
    sequential_http_construction_start_request_digest,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
)
from tests.support.substrate.command_idempotency import initialize_home
from tests.support.substrate.home import sqlite_storage_provider

NOW = "2026-08-02T12:00:00Z"
LATER = "2026-08-02T12:00:01Z"
AFTER_EXPIRY = "2026-08-03T12:00:01Z"
AFTER_EXPIRY_LATER = "2026-08-03T12:00:02Z"
AUTHORITY_SCOPE = "app_home:/tmp/brane"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
INVOCATION_ID = "00000000-0000-4000-8000-000000000002"


def construction_input(
    **changes: object,
) -> SequentialHttpConstructionStartIdempotencyInput:
    payload: dict[str, object] = {
        "command_origin": "local.http",
        "authority_scope": AUTHORITY_SCOPE,
        "challenge_id": CHALLENGE_ID,
        "invocation_id": INVOCATION_ID,
        "execution_profile": "agent.run.sequential.trusted_host.v1",
        "binding_digest": "sha256:" + "3" * 64,
        "plan_commitment": "hmac-sha256:" + "7" * 64,
        "response_construction_display_digest": "sha256:" + "8" * 64,
        "sink_adapter_id": AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
    }
    payload.update(changes)
    return SequentialHttpConstructionStartIdempotencyInput(payload)


def v1_start_input() -> SequentialHttpStartIdempotencyInput:
    return SequentialHttpStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": AUTHORITY_SCOPE,
            "challenge_id": CHALLENGE_ID,
            "invocation_id": INVOCATION_ID,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "binding_digest": "sha256:" + "3" * 64,
            "plan_commitment": "hmac-sha256:" + "7" * 64,
        }
    )


def read_record(
    home: Path,
    evidence: SequentialHttpConstructionIdempotencyReservationEvidence,
) -> CommandIdempotencyRecord | None:
    with closing(connect_existing_database(database_path(home))) as connection:
        return SQLiteCommandIdempotencyRegistry(connection).get(
            scope=evidence.scope,
            idempotency_key=evidence.record.idempotency_key,
        )


class SequentialResponseConstructionHttpIdempotencyTests(unittest.TestCase):
    def test_invalid_timestamp_drops_inner_context_and_traceback_value(self) -> None:
        with self.assertRaises(SequentialHttpIdempotencyValidationError) as captured:
            _canonical_timestamp(
                "now",
                "PRIVATE_PATH_CANARY /private/database.sqlite3",
            )

        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)
        traceback = captured.exception.__traceback__
        while traceback is not None:
            if traceback.tb_frame.f_globals.get("__name__", "").endswith(
                "http_response_construction_idempotency"
            ):
                self.assertNotIn("PRIVATE_PATH_CANARY", repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next

    def test_v2_reservation_error_is_fixed_and_has_no_retained_inner_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.reserve_command_idempotency",
                    side_effect=CommandIdempotencyCommandError(
                        "PRIVATE_PATH_CANARY /private/database.sqlite3"
                    ),
                ),
                self.assertRaises(SequentialHttpIdempotencyUnavailableError) as captured,
            ):
                coordinator.reserve_construction_start(
                    value=construction_input(),
                    idempotency_key="reservation-error",
                    now=NOW,
                )

        self.assertEqual(
            str(captured.exception),
            "sequential HTTP idempotency is unavailable.",
        )
        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)
        self.assertNotIn("PRIVATE_PATH_CANARY", repr(captured.exception))

    def test_poisoned_reservation_result_is_fixed_without_authority_path_retention(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.reserve_command_idempotency",
                    return_value=object(),
                ),
                self.assertRaises(SequentialHttpIdempotencyUnavailableError) as captured,
            ):
                coordinator.reserve_construction_start(
                    value=construction_input(authority_scope="app_home:/tmp/PRIVATE_PATH_CANARY"),
                    idempotency_key="poisoned-reservation-result",
                    now=NOW,
                )

        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)
        traceback = captured.exception.__traceback__
        while traceback is not None:
            self.assertNotIn("PRIVATE_PATH_CANARY", repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next

    def test_exact_v2_reservation_digest_scope_duplicates_and_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            value = construction_input()
            fresh = coordinator.reserve_construction_start(
                value=value,
                idempotency_key="construction-key",
                now=NOW,
            )
            duplicate = coordinator.reserve_construction_start(
                value=value,
                idempotency_key="construction-key",
                now=LATER,
            )
            conflict = coordinator.reserve_construction_start(
                value=construction_input(response_construction_display_digest="sha256:" + "9" * 64),
                idempotency_key="construction-key",
                now=LATER,
            )

        self.assertIsInstance(
            fresh,
            SequentialHttpConstructionIdempotencyReservationEvidence,
        )
        self.assertTrue(fresh.is_fresh)
        self.assertEqual(fresh.scope.command_name, SEQUENTIAL_HTTP_START_COMMAND_NAME)
        self.assertEqual(fresh.scope.command_origin, "local.http")
        self.assertEqual(fresh.scope.authority_scope, AUTHORITY_SCOPE)
        self.assertEqual(fresh.scope.profile_namespace, "agent.run.sequential.trusted_host.v1")
        self.assertEqual(
            fresh.request_digest, sequential_http_construction_start_request_digest(value)
        )
        self.assertEqual(
            duplicate.state,
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS,
        )
        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertNotEqual(conflict.request_digest, conflict.record.request_digest)
        self.assertNotIn("construction-key", repr(fresh))
        self.assertNotIn(value.response_construction_display_digest, repr(fresh))

    def test_release_claim_requires_completed_cas_and_fresh_exact_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="release-key",
                now=NOW,
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency",
                wraps=read_command_idempotency,
            ) as strict_read:
                evidence = coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )
            persisted = read_record(home, reservation)

        self.assertIsInstance(
            evidence,
            SequentialHttpConstructionIdempotencyTerminalEvidence,
        )
        self.assertEqual(evidence.disposition, SequentialHttpFreshRowDisposition.COMPLETED)
        self.assertTrue(evidence.registry_write_attempted)
        self.assertTrue(evidence.strict_readback_attempted)
        self.assertTrue(evidence.finalization_proven)
        self.assertTrue(evidence.release_claim_proven)
        self.assertEqual(evidence.record, persisted)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)
        strict_read.assert_called_once()
        with self.assertRaises((TypeError, ValueError)):
            replace(evidence, disposition=SequentialHttpFreshRowDisposition.FAILED)

    def test_reservation_is_bound_to_its_exact_coordinator(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            other = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="coordinator-bound",
                now=NOW,
            )
            with self.assertRaisesRegex(
                SequentialHttpIdempotencyValidationError,
                "belongs to another coordinator",
            ):
                other.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )
            released = coordinator.claim_construction_start_release(
                reservation=reservation,
                now=LATER,
            )

        self.assertTrue(released.release_claim_proven)

    def test_known_failure_cas_is_strictly_read_and_cannot_follow_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="failure-key",
                now=NOW,
            )
            evidence = coordinator.fail_construction_start(
                reservation=reservation,
                failure_state=(
                    AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
                ),
                now=LATER,
            )
            with self.assertRaisesRegex(
                SequentialHttpIdempotencyValidationError,
                "terminal attempt is unavailable",
            ):
                coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now="2026-08-02T12:00:02Z",
                )
            persisted = read_record(home, reservation)

        self.assertEqual(evidence.disposition, SequentialHttpFreshRowDisposition.FAILED)
        self.assertTrue(evidence.finalization_proven)
        self.assertFalse(evidence.release_claim_proven)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.FAILED)
        self.assertEqual(persisted.failure_category, "agent_run_sequential_start")
        self.assertEqual(persisted.failure_reason, "disclosure_withheld")

    def test_nonterminal_or_postclaim_failure_state_rejects_without_burning_claim(self) -> None:
        for state in (
            AgentRunSequentialResponseConstructionCommandResultState.SUCCEEDED,
            AgentRunSequentialResponseConstructionCommandResultState.OUTCOME_UNKNOWN,
            AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_FAILED,
            AgentRunSequentialResponseConstructionCommandResultState.DUPLICATE_FAILED,
        ):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as tmpdir:
                home = initialize_home(tmpdir)
                coordinator = SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(home)
                )
                reservation = coordinator.reserve_construction_start(
                    value=construction_input(),
                    idempotency_key="invalid-failure-state",
                    now=NOW,
                )
                with self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "not a known pre-claim failure",
                ):
                    coordinator.fail_construction_start(
                        reservation=reservation,
                        failure_state=state,
                        now=LATER,
                    )
                released = coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )
                self.assertTrue(released.release_claim_proven)

    def test_commit_outcome_unknown_burns_attempt_and_never_reads_or_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="commit-unknown",
                now=NOW,
            )

            def commit_then_raise(**kwargs):
                complete_command_idempotency(**kwargs)
                raise CommandIdempotencyCommandError("private database outcome")

            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.complete_command_idempotency",
                    side_effect=commit_then_raise,
                ),
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency",
                ) as strict_read,
            ):
                uncertain = coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )
            persisted = read_record(home, reservation)
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.fail_command_idempotency"
                ) as fail,
                self.assertRaises(SequentialHttpIdempotencyValidationError),
            ):
                coordinator.fail_construction_start(
                    reservation=reservation,
                    failure_state=(AgentRunSequentialResponseConstructionCommandResultState.FAILED),
                    now="2026-08-02T12:00:02Z",
                )

        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertFalse(uncertain.finalization_proven)
        self.assertFalse(uncertain.strict_readback_attempted)
        self.assertIsNone(uncertain.record)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)
        strict_read.assert_not_called()
        fail.assert_not_called()

    def test_readback_error_after_completed_cas_is_unproven_and_burns_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="readback-error",
                now=NOW,
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency",
                side_effect=CommandIdempotencyCommandError("private read path"),
            ):
                uncertain = coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )
            persisted = read_record(home, reservation)
            with self.assertRaises(SequentialHttpIdempotencyValidationError):
                coordinator.fail_construction_start(
                    reservation=reservation,
                    failure_state=(AgentRunSequentialResponseConstructionCommandResultState.FAILED),
                    now="2026-08-02T12:00:02Z",
                )

        self.assertFalse(uncertain.finalization_proven)
        self.assertTrue(uncertain.strict_readback_attempted)
        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)

    def test_returning_or_fresh_readback_drift_is_never_proven(self) -> None:
        for drift_point in ("returning", "readback"):
            with self.subTest(drift_point=drift_point), tempfile.TemporaryDirectory() as tmpdir:
                home = initialize_home(tmpdir)
                coordinator = SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(home)
                )
                reservation = coordinator.reserve_construction_start(
                    value=construction_input(),
                    idempotency_key=f"{drift_point}-drift",
                    now=NOW,
                )

                if drift_point == "returning":

                    def complete_then_drift(**kwargs):
                        completed = complete_command_idempotency(**kwargs)
                        return replace(completed, updated_at="2026-08-02T12:00:02Z")

                    target = "complete_command_idempotency"
                    side_effect = complete_then_drift
                else:

                    def read_then_drift(**kwargs):
                        completed = read_command_idempotency(**kwargs)
                        assert completed is not None
                        return replace(completed, updated_at="2026-08-02T12:00:02Z")

                    target = "read_command_idempotency"
                    side_effect = read_then_drift

                with patch(
                    f"branespace.app.services.agents.runs.sequential.http.construction.idempotency.{target}",
                    side_effect=side_effect,
                ):
                    uncertain = coordinator.claim_construction_start_release(
                        reservation=reservation,
                        now=LATER,
                    )
                persisted = read_record(home, reservation)

                self.assertFalse(uncertain.finalization_proven)
                self.assertTrue(uncertain.strict_readback_attempted)
                self.assertEqual(persisted.state, CommandIdempotencyRecordState.COMPLETED)

    def test_concurrent_terminal_attempts_have_one_proven_winner(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="terminal-race",
                now=NOW,
            )
            barrier = Barrier(2)

            def release():
                barrier.wait()
                return coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )

            def fail():
                barrier.wait()
                return coordinator.fail_construction_start(
                    reservation=reservation,
                    failure_state=(
                        AgentRunSequentialResponseConstructionCommandResultState.DISCLOSURE_WITHHELD
                    ),
                    now=LATER,
                )

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = (pool.submit(release), pool.submit(fail))
                outcomes: list[object] = []
                for future in futures:
                    try:
                        outcomes.append(future.result())
                    except SequentialHttpIdempotencyValidationError as exc:
                        outcomes.append(exc)
            persisted = read_record(home, reservation)

        proven = [
            value
            for value in outcomes
            if type(value) is SequentialHttpConstructionIdempotencyTerminalEvidence
        ]
        rejected = [
            value for value in outcomes if type(value) is SequentialHttpIdempotencyValidationError
        ]
        self.assertEqual(len(proven), 1)
        self.assertTrue(proven[0].finalization_proven)
        self.assertEqual(len(rejected), 1)
        self.assertIn(
            persisted.state,
            {CommandIdempotencyRecordState.COMPLETED, CommandIdempotencyRecordState.FAILED},
        )

    def test_pruned_and_replaced_row_makes_stale_release_unproven(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            stale = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="expiry-replacement",
                now=NOW,
            )
            replacement = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="expiry-replacement",
                now=AFTER_EXPIRY,
            )
            uncertain = coordinator.claim_construction_start_release(
                reservation=stale,
                now=AFTER_EXPIRY_LATER,
            )
            persisted = read_record(home, replacement)

        self.assertTrue(replacement.is_fresh)
        self.assertFalse(uncertain.finalization_proven)
        self.assertFalse(uncertain.strict_readback_attempted)
        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertEqual(persisted.created_at, AFTER_EXPIRY)

    def test_mutated_evidence_rejects_before_registry_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="mutated-evidence",
                now=NOW,
            )
            object.__setattr__(
                reservation,
                "_requested_at",
                "PRIVATE_PATH_CANARY /private/database.sqlite3",
            )
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.complete_command_idempotency"
                ) as complete,
                self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "cannot be reconstructed",
                ) as captured,
            ):
                coordinator.claim_construction_start_release(
                    reservation=reservation,
                    now=LATER,
                )

        complete.assert_not_called()
        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)
        traceback = captured.exception.__traceback__
        while traceback is not None:
            self.assertNotIn("PRIVATE_PATH_CANARY", repr(traceback.tb_frame.f_locals))
            traceback = traceback.tb_next

    def test_uninitialized_exact_type_is_fixed_error_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            forged = object.__new__(SequentialHttpConstructionIdempotencyReservationEvidence)
            with (
                patch(
                    "branespace.app.services.agents.runs.sequential.http.construction.idempotency.complete_command_idempotency"
                ) as complete,
                self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "cannot be reconstructed",
                ) as captured,
            ):
                coordinator.claim_construction_start_release(
                    reservation=forged,
                    now=LATER,
                )

        complete.assert_not_called()
        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)

    def test_v1_finalization_remains_unchanged_and_does_not_use_v2_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialize_home(tmpdir)
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(home)
            )
            reservation = coordinator.reserve_start(
                value=v1_start_input(),
                idempotency_key="v1-control",
                now=NOW,
            )
            with patch(
                "branespace.app.services.agents.runs.sequential.http.construction.idempotency.read_command_idempotency"
            ) as v2_read:
                evidence = coordinator.finalize_start(
                    reservation=reservation,
                    outcome=SequentialHttpStartFreshOutcome.SUCCEEDED,
                    now=LATER,
                )

        self.assertTrue(evidence.finalization_proven)
        self.assertEqual(evidence.disposition, SequentialHttpFreshRowDisposition.COMPLETED)
        v2_read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
