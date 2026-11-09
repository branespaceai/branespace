from __future__ import annotations

import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationDurablePreflightResult,
    SequentialHttpCancellationDurablePreflightState,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpCancellationCommand,
    SequentialHttpChallengeCancellationDisposition,
    SequentialHttpChallengeCancellationError,
    SequentialHttpChallengeCustodyManager,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpStartCommand,
    SequentialHttpStartPreflight,
)
from branespace.app.services.agents.runs.sequential.http.commands.idempotency import (
    SequentialHttpIdempotencyCoordinator,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    new_sequential_run_approval_decision_result,
)
from tests.integration.agents.runs.sequential.http import challenge_custody_fixtures as custody
from tests.support.agents.sequential.http_cancellation import (
    FakeSequentialHttpCancellationPreflightReader,
)
from tests.support.substrate.home import initialized_home, sqlite_storage_provider


class _OwnerFactory:
    def __init__(self, behavior: custody._Behavior, owner_type: type[custody._FakeOwner]) -> None:
        self.behavior = behavior
        self._owner_type = owner_type

    def create_owner(self) -> custody._FakeOwner:
        owner = self._owner_type(self.behavior)
        self.behavior.record_owner_call("create_owner")
        self.behavior.created.set()
        return owner


class _BlockingPreflightOwner(custody._FakeOwner):
    def preflight_start(
        self,
        _command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpStartIdempotencyInput:
        self._record("preflight_start")
        with self._behavior.lock:
            self._behavior.start_preflight_count += 1
        self._behavior.preflight_entered.set()
        if not self._behavior.finish_preflight.wait(2.0):
            raise RuntimeError("fixture preflight was not released")
        result = self._behavior.preparation.prepare_result
        if result is None or verified_authority_scope != "app_home:/tmp/brane":
            raise RuntimeError("fixture start authority mismatch")
        return custody._start_idempotency_input(result)


class _RepeatedApprovalOwner(custody._FakeOwner):
    def decide_initial_approval(
        self,
        _command: custody.SequentialHttpInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome:
        self._record("decide_initial_approval")
        with self._behavior.lock:
            self._behavior.decide_count += 1
            decision_count = self._behavior.decide_count
        if decision_count == 1:
            return custody._approved_initial_outcome(self._behavior.preparation)
        challenge_id = self._behavior.preparation.challenge_id
        assert challenge_id is not None
        return SequentialHttpInitialApprovalOutcome(
            result=new_sequential_run_approval_decision_result(
                challenge_id=challenge_id,
                state=SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
            ),
            ownership_disposition=(SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED),
        )


class _MismatchedCancellationReader:
    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancellationDurablePreflightResult:
        return SequentialHttpCancellationDurablePreflightResult(
            state=SequentialHttpCancellationDurablePreflightState.LIVE_OWNER,
            idempotency_input=SequentialHttpCancelIdempotencyInput(
                {
                    "command_origin": "local.http",
                    "authority_scope": verified_authority_scope,
                    "job_id": custody._id(99),
                    "run_id": command.run_id,
                    "delegation_id": custody._id(5),
                    "expected_delegation_revision": command.expected_delegation_revision,
                }
            ),
        )


def _manager_with_owner(
    behavior: custody._Behavior,
    owner_type: type[custody._FakeOwner],
) -> SequentialHttpChallengeCustodyManager:
    return SequentialHttpChallengeCustodyManager(
        owner_factory=_OwnerFactory(behavior, owner_type),
        cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
            delegation_id=custody._id(5)
        ),
        utc_now=custody._UtcClock(custody.datetime(2026, 8, 2, 10, 0, 1, tzinfo=custody.UTC)),
        max_wake_seconds=0.01,
        abandon_retry_seconds=0.001,
        shutdown_wait_seconds=0.5,
    )


def _prepare_and_approve(
    manager: SequentialHttpChallengeCustodyManager,
    preparation: custody.SequentialHttpChallengePreparationResult,
):
    result = preparation.prepare_result
    assert result is not None
    manager.prepare(result.challenge_packet.prepare_request)
    manager.decide_initial_approval(
        challenge_id=result.challenge_packet.challenge_id,
        command=custody._initial_command(result),
    )
    return result


def _reserve_start(
    value: SequentialHttpStartIdempotencyInput,
    *,
    key: str,
    coordinator: SequentialHttpIdempotencyCoordinator,
):
    return coordinator.reserve_start(
        value=value,
        idempotency_key=key,
        now="2026-08-02T10:00:03Z",
    )


def _reserve_cancellation(
    value: SequentialHttpCancelIdempotencyInput,
    *,
    key: str,
    coordinator: SequentialHttpIdempotencyCoordinator,
):
    return coordinator.reserve_cancellation(
        value=value,
        idempotency_key=key,
        now="2026-08-02T10:00:04Z",
    )


class SequentialHttpChallengeIdempotencyGateTests(unittest.TestCase):
    def test_direct_start_and_token_shaped_keys_never_reach_owner_preflight(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        manager = custody._manager(behavior)
        self.addCleanup(custody._safe_close, manager)
        result = _prepare_and_approve(manager, preparation)
        command = SequentialHttpStartCommand(result.challenge_packet)

        with self.assertRaises(TypeError):
            manager.start_run(command=command)  # type: ignore[call-arg]
        for key in (custody._TOKEN, "B" * 43):
            with self.assertRaises(ValueError):
                manager.preflight_start(
                    command=command,
                    verified_authority_scope="app_home:/tmp/brane",
                    idempotency_key=key,
                )
        with self.assertRaises(TypeError):
            SequentialHttpStartPreflight(
                command=command,
                idempotency_input=custody._start_idempotency_input(result),
                idempotency_key="forged-start-ticket",
                _seal=object(),
            )

        self.assertEqual(behavior.start_preflight_count, 0)
        self.assertEqual(behavior.start_count, 0)

    def test_duplicate_and_mismatched_start_evidence_leave_fresh_ticket_usable(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        manager = custody._manager(behavior)
        self.addCleanup(custody._safe_close, manager)
        result = _prepare_and_approve(manager, preparation)
        command = SequentialHttpStartCommand(result.challenge_packet)
        first = manager.preflight_start(
            command=command,
            verified_authority_scope="app_home:/tmp/brane",
            idempotency_key="start-gate-first",
        )
        second = manager.preflight_start(
            command=command,
            verified_authority_scope="app_home:/tmp/brane",
            idempotency_key="start-gate-second",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(initialized_home(Path(tmpdir)))
            )
            fresh_first = _reserve_start(
                first.idempotency_input,
                key="start-gate-first",
                coordinator=coordinator,
            )
            duplicate_first = _reserve_start(
                first.idempotency_input,
                key="start-gate-first",
                coordinator=coordinator,
            )
            fresh_second = _reserve_start(
                second.idempotency_input,
                key="start-gate-second",
                coordinator=coordinator,
            )

        for evidence in (duplicate_first, fresh_second):
            with self.assertRaises(SequentialHttpChallengeStartError) as raised:
                manager.start_run(preflight=first, reservation=evidence)
            self.assertIs(
                raised.exception.disposition,
                SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE,
            )
            self.assertEqual(behavior.start_count, 0)

        started = manager.start_run(preflight=first, reservation=fresh_first)
        self.assertIs(started.state, AgentRunSequentialCommandResultState.FAILED)
        self.assertEqual(behavior.start_count, 1)

    def test_two_fresh_start_keys_race_and_only_one_claims(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation, block_start=True)
        manager = custody._manager(behavior)
        self.addCleanup(custody._safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = _prepare_and_approve(manager, preparation)
        command = SequentialHttpStartCommand(result.challenge_packet)
        preflights = [
            manager.preflight_start(
                command=command,
                verified_authority_scope="app_home:/tmp/brane",
                idempotency_key=f"racing-start-{ordinal}",
            )
            for ordinal in range(2)
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            coordinator = SequentialHttpIdempotencyCoordinator(
                storage_provider=sqlite_storage_provider(initialized_home(Path(tmpdir)))
            )
            reservations = [
                _reserve_start(
                    preflight.idempotency_input,
                    key=f"racing-start-{ordinal}",
                    coordinator=coordinator,
                )
                for ordinal, preflight in enumerate(preflights)
            ]

        barrier = threading.Barrier(3)

        def launch(ordinal: int) -> AgentRunSequentialCommandResult:
            barrier.wait()
            return manager.start_run(
                preflight=preflights[ordinal],
                reservation=reservations[ordinal],
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(launch, ordinal) for ordinal in range(2)]
            barrier.wait()
            self.assertTrue(behavior.start_entered.wait(1.0))
            behavior.finish_start.set()
            outcomes: list[object] = []
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=1.0))
                except SequentialHttpChallengeStartError as error:
                    outcomes.append(error)

        self.assertEqual(behavior.start_count, 1)
        self.assertEqual(
            sum(type(item) is AgentRunSequentialCommandResult for item in outcomes),
            1,
        )
        loser = next(item for item in outcomes if type(item) is SequentialHttpChallengeStartError)
        self.assertIs(
            loser.disposition,
            SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE,
        )

    def test_start_preflight_admission_is_bounded_at_sixteen(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        behavior.preflight_entered = threading.Event()
        behavior.finish_preflight = threading.Event()
        manager = _manager_with_owner(behavior, _BlockingPreflightOwner)
        self.addCleanup(custody._safe_close, manager)
        self.addCleanup(behavior.finish_preflight.set)
        result = _prepare_and_approve(manager, preparation)
        command = SequentialHttpStartCommand(result.challenge_packet)

        with ThreadPoolExecutor(max_workers=16) as pool:
            futures = [
                pool.submit(
                    manager.preflight_start,
                    command=command,
                    verified_authority_scope="app_home:/tmp/brane",
                    idempotency_key=f"bounded-start-{ordinal}",
                )
                for ordinal in range(16)
            ]
            self.assertTrue(behavior.preflight_entered.wait(1.0))
            deadline = time.monotonic() + 1.0
            while time.monotonic() < deadline:
                with manager._lock:
                    lane = manager._challenges[custody._id(1)]
                with lane._lock:
                    pending = lane._start_preflight_pending + len(lane._start_preflights)
                if pending == 16:
                    break
                time.sleep(0.001)
            self.assertEqual(pending, 16)
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                manager.preflight_start(
                    command=command,
                    verified_authority_scope="app_home:/tmp/brane",
                    idempotency_key="bounded-start-overflow",
                )
            behavior.finish_preflight.set()
            issued = [future.result(timeout=1.0) for future in futures]

        self.assertEqual(len(issued), 16)
        self.assertEqual(behavior.start_preflight_count, 16)

    def test_repeated_already_approved_decision_retains_start_custody(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        manager = _manager_with_owner(behavior, _RepeatedApprovalOwner)
        self.addCleanup(custody._safe_close, manager)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        first = manager.decide_initial_approval(
            challenge_id=custody._id(1),
            command=custody._initial_command(result),
        )
        repeated = manager.decide_initial_approval(
            challenge_id=custody._id(1),
            command=custody._initial_command(result),
        )

        self.assertIs(first.state, SequentialRunApprovalDecisionResultState.APPROVED)
        self.assertIs(
            repeated.state,
            SequentialRunApprovalDecisionResultState.ALREADY_DECIDED,
        )
        preflight, reservation = custody._start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="repeated-approval-start",
        )
        self.assertIs(
            manager.start_run(preflight=preflight, reservation=reservation).state,
            AgentRunSequentialCommandResultState.FAILED,
        )

    def test_cancellation_requires_exact_fresh_evidence_before_one_signal(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation, block_start=True)
        manager = custody._manager(behavior)
        self.addCleanup(custody._safe_close, manager)
        self.addCleanup(behavior.finish_start.set)
        result = _prepare_and_approve(manager, preparation)
        start_preflight, start_reservation = custody._start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="cancel-gate-start",
        )

        # Database setup must finish before the bounded live-owner interval.
        tmpdir = self.enterContext(tempfile.TemporaryDirectory())
        coordinator = SequentialHttpIdempotencyCoordinator(
            storage_provider=sqlite_storage_provider(initialized_home(Path(tmpdir)))
        )
        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=start_preflight,
                reservation=start_reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            command = SequentialHttpCancellationCommand(
                job_id=custody._id(3),
                run_id=custody._id(4),
                expected_delegation_revision=1,
            )
            first = manager.preflight_cancellation(
                command=command,
                verified_authority_scope="app_home:/tmp/brane",
                idempotency_key="cancel-gate-first",
            )
            second = manager.preflight_cancellation(
                command=command,
                verified_authority_scope="app_home:/tmp/brane",
                idempotency_key="cancel-gate-second",
            )
            fresh_first = _reserve_cancellation(
                first.idempotency_input,
                key="cancel-gate-first",
                coordinator=coordinator,
            )
            duplicate_first = _reserve_cancellation(
                first.idempotency_input,
                key="cancel-gate-first",
                coordinator=coordinator,
            )
            fresh_second = _reserve_cancellation(
                second.idempotency_input,
                key="cancel-gate-second",
                coordinator=coordinator,
            )

            for evidence in (duplicate_first, fresh_second):
                with self.assertRaises(SequentialHttpChallengeCancellationError) as raised:
                    manager.cancel_run(preflight=first, reservation=evidence)
                self.assertIs(
                    raised.exception.disposition,
                    SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE,
                )
                self.assertEqual(behavior.cancel_count, 0)

            cancelled = manager.cancel_run(preflight=first, reservation=fresh_first)
            self.assertIs(cancelled.state, AgentRunSequentialCommandResultState.CANCELLED)
            self.assertEqual(behavior.cancel_count, 1)
            self.assertIs(
                start.result(timeout=1.0).state,
                AgentRunSequentialCommandResultState.FAILED,
            )

    def test_terminal_no_owner_reserves_then_classifies_without_signal(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        reader = FakeSequentialHttpCancellationPreflightReader(
            delegation_id=custody._id(5),
            state=SequentialHttpCancellationDurablePreflightState.ALREADY_TERMINAL,
        )
        manager = custody._manager(behavior, cancellation_preflight_reader=reader)
        self.addCleanup(custody._safe_close, manager)
        command = SequentialHttpCancellationCommand(
            job_id=custody._id(3),
            run_id=custody._id(4),
            expected_delegation_revision=1,
        )
        preflight = manager.preflight_cancellation(
            command=command,
            verified_authority_scope="app_home:/tmp/brane",
            idempotency_key="terminal-without-owner",
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            reservation = _reserve_cancellation(
                preflight.idempotency_input,
                key="terminal-without-owner",
                coordinator=SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(initialized_home(Path(tmpdir)))
                ),
            )

        with self.assertRaises(SequentialHttpChallengeCancellationError) as raised:
            manager.cancel_run(preflight=preflight, reservation=reservation)
        self.assertIs(
            raised.exception.disposition,
            SequentialHttpChallengeCancellationDisposition.CLASSIFY_DURABLE_STATE,
        )
        self.assertEqual(behavior.cancel_count, 0)
        self.assertEqual(reader.read_count, 1)

    def test_lost_live_owner_reserves_then_reports_unknown_without_signal(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        reader = FakeSequentialHttpCancellationPreflightReader(
            delegation_id=custody._id(5),
            state=SequentialHttpCancellationDurablePreflightState.LIVE_OWNER,
        )
        manager = custody._manager(behavior, cancellation_preflight_reader=reader)
        self.addCleanup(custody._safe_close, manager)
        command = SequentialHttpCancellationCommand(
            job_id=custody._id(3),
            run_id=custody._id(4),
            expected_delegation_revision=1,
        )
        preflight = manager.preflight_cancellation(
            command=command,
            verified_authority_scope="app_home:/tmp/brane",
            idempotency_key="lost-owner-cancel",
        )
        self.assertIs(
            preflight.durable_state,
            SequentialHttpCancellationDurablePreflightState.OUTCOME_UNKNOWN,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            reservation = _reserve_cancellation(
                preflight.idempotency_input,
                key="lost-owner-cancel",
                coordinator=SequentialHttpIdempotencyCoordinator(
                    storage_provider=sqlite_storage_provider(initialized_home(Path(tmpdir)))
                ),
            )

        with self.assertRaises(SequentialHttpChallengeCancellationError) as raised:
            manager.cancel_run(preflight=preflight, reservation=reservation)
        self.assertIs(
            raised.exception.disposition,
            SequentialHttpChallengeCancellationDisposition.OUTCOME_UNKNOWN,
        )
        self.assertEqual(behavior.cancel_count, 0)

    def test_unavailable_or_mismatched_durable_read_cannot_mint_preflight(self) -> None:
        preparation = custody._preparation(web=True)
        behavior = custody._Behavior(preparation)
        command = SequentialHttpCancellationCommand(
            job_id=custody._id(3),
            run_id=custody._id(4),
            expected_delegation_revision=1,
        )
        unavailable = custody._manager(
            behavior,
            cancellation_preflight_reader=FakeSequentialHttpCancellationPreflightReader(
                delegation_id=custody._id(5),
                state=SequentialHttpCancellationDurablePreflightState.UNAVAILABLE,
            ),
        )
        mismatched = SequentialHttpChallengeCustodyManager(
            owner_factory=custody._FakeOwnerFactory(behavior),
            cancellation_preflight_reader=_MismatchedCancellationReader(),
            utc_now=custody._UtcClock(custody.datetime(2026, 8, 2, 10, 0, 1, tzinfo=custody.UTC)),
            max_wake_seconds=0.01,
            abandon_retry_seconds=0.001,
            shutdown_wait_seconds=0.5,
        )
        self.addCleanup(custody._safe_close, unavailable)
        self.addCleanup(custody._safe_close, mismatched)

        for manager in (unavailable, mismatched):
            with self.assertRaises(SequentialHttpChallengeOwnerUnavailableError):
                manager.preflight_cancellation(
                    command=command,
                    verified_authority_scope="app_home:/tmp/brane",
                    idempotency_key="unmintable-cancel",
                )


if __name__ == "__main__":
    unittest.main()
