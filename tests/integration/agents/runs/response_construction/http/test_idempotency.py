from __future__ import annotations

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpFreshRowDisposition,
    SequentialHttpIdempotencyCoordinator,
    SequentialHttpIdempotencyUnavailableError,
    SequentialHttpIdempotencyValidationError,
)
from branespace.app.services.agents.runs.sequential.http.construction.idempotency import (
    SequentialHttpConstructionIdempotencyReservationEvidence,
    SequentialHttpConstructionIdempotencyTerminalEvidence,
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
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialResponseConstructionCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
)
from tests.support.substrate.home import initialized_home

_CONSTRUCTION_MODULE = (
    "branespace.app.services.agents.runs.sequential.http.construction.idempotency"
)
_RESERVE_COMMAND = f"{_CONSTRUCTION_MODULE}.reserve_command_idempotency"
_COMPLETE_COMMAND = f"{_CONSTRUCTION_MODULE}.complete_command_idempotency"
_READ_COMMAND = f"{_CONSTRUCTION_MODULE}.read_command_idempotency"
_FAIL_COMMAND = f"{_CONSTRUCTION_MODULE}.fail_command_idempotency"

NOW = "2026-08-02T12:00:00Z"
LATER = "2026-08-02T12:00:01Z"
AFTER_EXPIRY = "2026-08-03T12:00:01Z"
AFTER_EXPIRY_LATER = "2026-08-03T12:00:02Z"
AUTHORITY_SCOPE = "app_home:/tmp/brane"
CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
INVOCATION_ID = "00000000-0000-4000-8000-000000000002"


@contextmanager
def selected_storage():
    with tempfile.TemporaryDirectory() as tmpdir:
        home = initialized_home(Path(tmpdir))
        with select_core_storage(home) as selected:
            yield home, selected.conversation_storage()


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


@contextmanager
def reserved_construction(idempotency_key: str):
    with selected_storage() as (home, storage_provider):
        coordinator = SequentialHttpIdempotencyCoordinator(storage_provider=storage_provider)
        reservation = coordinator.reserve_construction_start(
            value=construction_input(),
            idempotency_key=idempotency_key,
            now=NOW,
        )
        yield home, coordinator, reservation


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
    @contextmanager
    def _check_live_traceback(self):
        # Inspect the exception before assertRaises clears its frames.
        try:
            yield
        except (
            SequentialHttpIdempotencyValidationError,
            SequentialHttpIdempotencyUnavailableError,
        ) as error:
            traceback = error.__traceback__
            found = False
            while traceback is not None:
                if traceback.tb_frame.f_globals.get("__name__") == _CONSTRUCTION_MODULE:
                    found = True
                self.assertNotIn("PRIVATE_PATH_CANARY", repr(traceback.tb_frame.f_locals))
                traceback = traceback.tb_next
            self.assertTrue(found, "missing construction frame")
            raise

    def test_poisoned_reservation_result_is_fixed_without_authority_path_retention(self) -> None:
        with selected_storage() as (home, storage_provider):
            coordinator = SequentialHttpIdempotencyCoordinator(storage_provider=storage_provider)
            with (
                patch(_RESERVE_COMMAND, return_value=object()),
                self.assertRaises(SequentialHttpIdempotencyUnavailableError) as captured,
                self._check_live_traceback(),
            ):
                coordinator.reserve_construction_start(
                    value=construction_input(authority_scope="app_home:/tmp/PRIVATE_PATH_CANARY"),
                    idempotency_key="poisoned-reservation-result",
                    now=NOW,
                )

        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)

    def test_commit_outcome_unknown_burns_attempt_and_never_reads_or_falls_back(self) -> None:
        with reserved_construction("commit-unknown") as (home, coordinator, reservation):

            def commit_then_raise(**kwargs):
                complete_command_idempotency(**kwargs)
                raise CommandIdempotencyCommandError("private database outcome")

            with (
                patch(_COMPLETE_COMMAND, side_effect=commit_then_raise),
                patch(_READ_COMMAND) as strict_read,
            ):
                uncertain = coordinator.claim_construction_start_release(
                    reservation=reservation, now=LATER
                )
            persisted = read_record(home, reservation)
            with (
                patch(_FAIL_COMMAND) as fail,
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

    def test_concurrent_terminal_attempts_have_one_proven_winner(self) -> None:
        with reserved_construction("terminal-race") as (home, coordinator, reservation):
            barrier = Barrier(2)

            def release():
                barrier.wait()
                return coordinator.claim_construction_start_release(
                    reservation=reservation, now=LATER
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
        with reserved_construction("expiry-replacement") as (home, coordinator, stale):
            replacement = coordinator.reserve_construction_start(
                value=construction_input(),
                idempotency_key="expiry-replacement",
                now=AFTER_EXPIRY,
            )
            uncertain = coordinator.claim_construction_start_release(
                reservation=stale, now=AFTER_EXPIRY_LATER
            )
            persisted = read_record(home, replacement)

        self.assertTrue(replacement.is_fresh)
        self.assertFalse(uncertain.finalization_proven)
        self.assertFalse(uncertain.strict_readback_attempted)
        self.assertEqual(uncertain.disposition, SequentialHttpFreshRowDisposition.IN_PROGRESS)
        self.assertEqual(persisted.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertEqual(persisted.created_at, AFTER_EXPIRY)

    def test_mutated_evidence_rejects_before_registry_write(self) -> None:
        with reserved_construction("mutated-evidence") as (home, coordinator, reservation):
            object.__setattr__(
                reservation,
                "_requested_at",
                "PRIVATE_PATH_CANARY /private/database.sqlite3",
            )
            with (
                patch(_COMPLETE_COMMAND) as complete,
                self.assertRaisesRegex(
                    SequentialHttpIdempotencyValidationError,
                    "cannot be reconstructed",
                ) as captured,
                self._check_live_traceback(),
            ):
                coordinator.claim_construction_start_release(reservation=reservation, now=LATER)

        complete.assert_not_called()
        self.assertIsNone(captured.exception.__cause__)
        self.assertIsNone(captured.exception.__context__)


if __name__ == "__main__":
    unittest.main()
