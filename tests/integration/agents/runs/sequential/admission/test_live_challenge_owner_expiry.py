from __future__ import annotations

import tempfile
import time
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.preparation.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    apply_cli_sequential_run_challenge_decision,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.custody import (
    live_challenge_owners as live_owner_registry,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    claim_live_computer_challenge_owner_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)
from branespace.app.services.computer_executions.direct.commands import (
    DirectSupervisedComputerExecutionService,
)
from branespace.app.services.computer_executions.direct.dtos import (
    PrepareSupervisedComputerCommandState,
)
from branespace.app.services.computer_executions.persistence.operations import (
    access_durable_challenge,
    read_durable_challenge,
)
from branespace.data_layer.common.memory_corpus.coordination import (
    acquire_memory_active_generation_exclusive_scope_fence,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionPrepareResult,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerSupervisedChallengeState,
)
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)
from tests.integration.agents.runs.sequential.admission.test_initial_live_custody import (
    _arranged_live_bound,
    _lifecycle_counts,
    _present,
)
from tests.integration.agents.runs.sequential.admission.test_live_challenge_owner_registry import (
    _direct_command,
    _prepare_sequential,
    _sequential_replacement,
)


class _ControlledTimer:
    def __init__(
        self,
        interval: float,
        function: Callable[..., None],
        args: tuple[object, ...] | None = None,
        kwargs: dict[str, object] | None = None,
        *,
        fail_start: bool = False,
    ) -> None:
        self.interval = interval
        self.function = function
        self.args = () if args is None else args
        self.kwargs = {} if kwargs is None else kwargs
        self.daemon = False
        self.started = False
        self.cancelled = False
        self.fired = False
        self.fail_start = fail_start

    def start(self) -> None:
        if self.started:
            raise RuntimeError("controlled timer started twice")
        if self.fail_start:
            raise RuntimeError("forced controlled timer start failure")
        self.started = True

    def cancel(self) -> None:
        self.cancelled = True

    def fire(self, *, despite_cancellation: bool = False) -> None:
        if not self.started or self.fired:
            raise RuntimeError("controlled timer is unavailable")
        if self.cancelled and not despite_cancellation:
            raise RuntimeError("controlled timer was cancelled")
        self.fired = True
        self.function(*self.args, **self.kwargs)


class _ControlledTimerFactory:
    def __init__(self) -> None:
        self.timers: list[_ControlledTimer] = []
        self.fail_next_start = False

    def __call__(
        self,
        interval: float,
        function: Callable[..., None],
        args: tuple[object, ...] | None = None,
        kwargs: dict[str, object] | None = None,
    ) -> _ControlledTimer:
        timer = _ControlledTimer(
            interval,
            function,
            args,
            kwargs,
            fail_start=self.fail_next_start,
        )
        self.fail_next_start = False
        self.timers.append(timer)
        return timer


class _ControlledUtcClock:
    def __init__(self, value: datetime | None = None) -> None:
        self.value = value
        self.error: Exception | None = None

    def __call__(self) -> datetime:
        if self.error is not None:
            raise self.error
        return datetime.now(UTC) if self.value is None else self.value

    def set_timestamp(self, timestamp: str) -> None:
        self.value = _parse_timestamp(timestamp)
        self.error = None


class _FlakyLiveOwner:
    def __init__(self) -> None:
        self.attempts = 0
        self.revoke_count = 0

    def _revoke_for_live_challenge_registry(self) -> None:
        self.attempts += 1
        if self.attempts == 1:
            raise RuntimeError("forced first revocation failure")
        self.revoke_count += 1


class LiveChallengeOwnerExpiryTests(unittest.TestCase):
    def test_stalled_prepared_or_approved_owner_releases_exact_memory_fence(self) -> None:
        for approved in (False, True):
            clock = _ControlledUtcClock()
            timers = _ControlledTimerFactory()
            with (
                self.subTest(approved=approved),
                patch.object(
                    challenge_service,
                    "_live_challenge_registry_utc_clock",
                    clock,
                ),
                patch.object(live_owner_registry, "Timer", timers),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary)) as arranged,
            ):
                challenge = arranged.prepared.challenge
                if approved:
                    with patch(
                        "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                        return_value=arranged.accessed_at,
                    ):
                        decision = apply_cli_sequential_run_challenge_decision(
                            app_home=arranged.base.app_home,
                            expected=challenge,
                            prepare_result=arranged.prepare_result,
                            approval_phrase=sequential_run_cli_approval_phrase(
                                arranged.prepare_result.plan_commitment
                            ),
                            transitioned_at=arranged.accessed_at,
                        )
                    self.assertIs(
                        decision.state,
                        SequentialRunSupervisedChallengeState.APPROVED,
                    )

                self.assertEqual(len(timers.timers), 1)
                timer = timers.timers[0]
                self.assertEqual(timer.interval, 30.0)
                self.assertTrue(timer.daemon)
                clock.set_timestamp(challenge.payload["expires_at"])
                _fire_timer_in_worker(timer)

                self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
                self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
                self.assertTrue(timer.cancelled)
                started = time.monotonic()
                fence = acquire_memory_active_generation_exclusive_scope_fence(
                    app_home=arranged.base.app_home,
                    provider_plugin_id=arranged.binding.payload["memory_plugin_id"],
                    memory_scope_id=arranged.binding.payload["memory_scope_id"],
                )
                elapsed = time.monotonic() - started
                fence.release()
                self.assertLess(elapsed, 1.0)

    def test_capped_wakeup_rechecks_forward_utc_jump(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary) / "unrelated") as unrelated,
            _arranged_live_bound(Path(temporary) / "selected") as arranged,
        ):
            challenge = arranged.prepared.challenge

            # Another live owner can arm or rearm a timer while this fixture
            # is being prepared. Select this owner's timer, not its list position.
            def owned_timers():
                return tuple(
                    timer
                    for timer in timers.timers
                    if timer.args[0][0] == arranged.base.app_home.resolve()
                )

            (timer,) = owned_timers()
            self.assertEqual(timer.interval, 30.0)
            clock.value = _parse_timestamp(challenge.payload["expires_at"]) + timedelta(seconds=60)
            _fire_timer_in_worker(timer)

            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
            self.assertEqual(owned_timers(), (timer,))
            self.assertEqual(unrelated.currentness._state, "ready")
            self.assertEqual(unrelated.memory_owner._state, "ready")

    def test_timer_start_failure_fails_closed_and_child_pid_callback_is_noop(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            expiry = _parse_timestamp(arranged.prepared.challenge.payload["expires_at"])
            clock.value = expiry - timedelta(seconds=10)
            timers.fail_next_start = True
            _fire_timer_in_worker(timers.timers[0])

            self.assertEqual(len(timers.timers), 2)
            self.assertFalse(timers.timers[1].started)
            self.assertTrue(timers.timers[1].cancelled)
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            challenge = arranged.prepared.challenge
            with patch.object(
                live_owner_registry.os,
                "getpid",
                return_value=live_owner_registry._REGISTRY_PID + 1,  # noqa: SLF001
            ):
                _fire_timer_in_worker(timers.timers[0])
            self.assertEqual(arranged.currentness._state, "ready")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "ready")  # noqa: SLF001
            custody = claim_live_computer_challenge_owner_transition(
                app_home=arranged.base.app_home,
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                challenge_id=challenge.challenge_id,
                profile="sequential",
            )
            with (
                patch.object(
                    live_owner_registry.os,
                    "getpid",
                    return_value=live_owner_registry._REGISTRY_PID + 1,  # noqa: SLF001
                ),
                self.assertRaisesRegex(RuntimeError, "custody is unavailable"),
            ):
                custody.release()
            custody.release()
            revoke_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                challenge_id=challenge.challenge_id,
                profile="sequential",
            )

    def test_initial_start_and_revoke_failure_remains_reconcilable(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            replacement = _sequential_replacement(original)
            persistence = _prepare_sequential(arranged.base.app_home, replacement)
            self.assertIs(persistence.state, SequentialRunChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
            )
            flaky = _FlakyLiveOwner()
            clock.value = _parse_timestamp(replacement.payload["issued_at"])
            timers.fail_next_start = True
            with self.assertRaisesRegex(RuntimeError, "expiry is unavailable"):
                register_sequential_live_computer_challenge_owner(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                    challenge_id=replacement.challenge_id,
                    expires_at=replacement.payload["expires_at"],
                    owner=flaky,
                    utc_clock=clock,
                )
            self.assertEqual(flaky.attempts, 1)
            self.assertFalse(timers.timers[-2].started)
            self.assertTrue(timers.timers[-1].started)
            self.assertEqual(timers.timers[-1].interval, 1.0)
            with self.assertRaisesRegex(RuntimeError, "owner is unavailable"):
                claim_live_computer_challenge_owner_transition(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                    challenge_id=replacement.challenge_id,
                    profile="sequential",
                )
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
            )
            self.assertEqual(flaky.attempts, 2)
            self.assertEqual(flaky.revoke_count, 1)
            with self.assertRaises(RuntimeError):
                claim_live_computer_challenge_owner_transition(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                    challenge_id=replacement.challenge_id,
                    profile="sequential",
                )

    def test_preexpiry_revoke_failure_retries_without_restoring_deadline_wait(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            replacement = _sequential_replacement(original)
            persistence = _prepare_sequential(arranged.base.app_home, replacement)
            self.assertIs(persistence.state, SequentialRunChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
            )
            flaky = _FlakyLiveOwner()
            clock.value = _parse_timestamp(replacement.payload["issued_at"])
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                challenge_id=replacement.challenge_id,
                expires_at=replacement.payload["expires_at"],
                owner=flaky,
                utc_clock=clock,
            )
            with self.assertRaisesRegex(RuntimeError, "forced first revocation failure"):
                revoke_live_computer_challenge_owner(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                    challenge_id=replacement.challenge_id,
                    profile="sequential",
                )
            retry = timers.timers[-1]
            self.assertEqual(retry.interval, 1.0)
            self.assertEqual(
                clock.value,
                _parse_timestamp(replacement.payload["issued_at"]),
            )
            _fire_timer_in_worker(retry)
            self.assertEqual(flaky.attempts, 2)
            self.assertEqual(flaky.revoke_count, 1)

    def test_timer_blocks_on_consumption_gate_then_noops_after_transfer(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            baseline = _lifecycle_counts(arranged.base.app_home)
            attempted = Event()
            finished = Event()
            failures: list[BaseException] = []
            timer = timers.timers[0]

            def fire_timer() -> None:
                attempted.set()
                try:
                    timer.fire()
                except BaseException as error:
                    failures.append(error)
                finally:
                    finished.set()

            worker = Thread(target=fire_timer, daemon=True)
            original = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

            def after_commit(**kwargs: object):
                initialized = original(**kwargs)
                worker.start()
                if not attempted.wait(timeout=2):
                    raise AssertionError("expiry timer did not reach the tuple gate")
                if finished.wait(timeout=0.1):
                    raise AssertionError("expiry timer crossed the held tuple gate")
                return initialized

            with patch.object(
                challenge_service,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                side_effect=after_commit,
            ):
                initialized = _present(arranged)
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            if failures:
                raise failures[0]
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertEqual(arranged.currentness._state, "transferred")  # noqa: SLF001
            self.assertEqual(
                _lifecycle_counts(arranged.base.app_home),
                tuple(value + 1 for value in baseline),
            )

    def test_claim_blocks_on_expiry_gate_then_fails_without_lifecycle(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            challenge = arranged.prepared.challenge
            baseline = _lifecycle_counts(arranged.base.app_home)
            revoke_entered = Event()
            allow_revoke = Event()
            claim_attempted = Event()
            claim_finished = Event()
            timer_failures: list[BaseException] = []
            claim_results: list[BaseException | object] = []
            owner_type = type(arranged.currentness)
            original_revoke = owner_type._revoke_for_live_challenge_registry  # noqa: SLF001

            def blocking_revoke(owner: object) -> None:
                revoke_entered.set()
                if not allow_revoke.wait(timeout=5):
                    raise AssertionError("expiry revocation was not released")
                original_revoke(owner)

            def fire_timer() -> None:
                try:
                    timers.timers[0].fire()
                except BaseException as error:
                    timer_failures.append(error)

            def claim_owner() -> None:
                claim_attempted.set()
                try:
                    claim_results.append(
                        claim_live_computer_challenge_owner_transition(
                            app_home=arranged.base.app_home,
                            authority_scope=challenge.payload["authority_scope"],
                            physical_resource_lock_id=challenge.payload[
                                "physical_resource_lock_id"
                            ],
                            challenge_id=challenge.challenge_id,
                            profile="sequential",
                        )
                    )
                except BaseException as error:
                    claim_results.append(error)
                finally:
                    claim_finished.set()

            clock.set_timestamp(challenge.payload["expires_at"])
            timer_worker = Thread(target=fire_timer, daemon=True)
            claim_worker = Thread(target=claim_owner, daemon=True)
            with patch.object(
                owner_type,
                "_revoke_for_live_challenge_registry",
                new=blocking_revoke,
            ):
                timer_worker.start()
                self.assertTrue(revoke_entered.wait(timeout=2))
                claim_worker.start()
                self.assertTrue(claim_attempted.wait(timeout=2))
                self.assertFalse(claim_finished.wait(timeout=0.1))
                allow_revoke.set()
                timer_worker.join(timeout=5)
                claim_worker.join(timeout=5)
            self.assertFalse(timer_worker.is_alive())
            self.assertFalse(claim_worker.is_alive())
            if timer_failures:
                raise timer_failures[0]
            self.assertEqual(len(claim_results), 1)
            self.assertIsInstance(claim_results[0], RuntimeError)
            refused = _present(arranged)
            self.assertIs(refused.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), baseline)

    def test_consumption_and_expiry_linearize_in_both_orders(self) -> None:
        consume_clock = _ControlledUtcClock()
        consume_timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                consume_clock,
            ),
            patch.object(live_owner_registry, "Timer", consume_timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            baseline = _lifecycle_counts(arranged.base.app_home)
            timer = consume_timers.timers[0]
            initialized = _present(arranged)
            self.assertIs(initialized.state, SequentialRunInitialChallengeState.INITIALIZED)
            after_consumption = _lifecycle_counts(arranged.base.app_home)
            self.assertEqual(after_consumption, tuple(value + 1 for value in baseline))
            self.assertEqual(arranged.currentness._state, "transferred")  # noqa: SLF001
            self.assertTrue(timer.cancelled)

            _fire_timer_in_worker(timer, despite_cancellation=True)
            self.assertEqual(arranged.currentness._state, "transferred")  # noqa: SLF001
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), after_consumption)

        expiry_clock = _ControlledUtcClock()
        expiry_timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                expiry_clock,
            ),
            patch.object(live_owner_registry, "Timer", expiry_timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            baseline = _lifecycle_counts(arranged.base.app_home)
            expiry_clock.set_timestamp(arranged.prepared.challenge.payload["expires_at"])
            _fire_timer_in_worker(expiry_timers.timers[0])
            refused = _present(arranged)
            self.assertIs(refused.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), baseline)

    def test_early_fire_rearms_and_stale_timer_cannot_revoke_successor(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary) / "unrelated") as unrelated,
            _arranged_live_bound(Path(temporary) / "selected") as arranged,
        ):

            def owned_timers():
                return tuple(
                    timer
                    for timer in timers.timers
                    if timer.args[0][0] == arranged.base.app_home.resolve()
                )

            self.assertNotEqual(unrelated.base.app_home, arranged.base.app_home)
            original = arranged.prepared.challenge
            (first_timer,) = owned_timers()
            expiry = _parse_timestamp(original.payload["expires_at"])
            clock.value = expiry - timedelta(seconds=10)
            _fire_timer_in_worker(first_timer)
            self.assertEqual(arranged.currentness._state, "ready")  # noqa: SLF001
            self.assertEqual(len(owned_timers()), 2)
            rearmed = owned_timers()[1]
            self.assertEqual(rearmed.interval, 10.0)

            replacement = _sequential_replacement(original)
            persistence = _prepare_sequential(arranged.base.app_home, replacement)
            self.assertIs(persistence.state, SequentialRunChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
            )
            successor = _FlakyLiveOwner()
            successor.attempts = 1
            clock.value = _parse_timestamp(replacement.payload["issued_at"])
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                challenge_id=replacement.challenge_id,
                expires_at=replacement.payload["expires_at"],
                owner=successor,
                utc_clock=clock,
            )
            self.assertEqual(len(owned_timers()), 3)
            successor_timer = owned_timers()[2]
            self.assertTrue(rearmed.cancelled)

            _fire_timer_in_worker(rearmed, despite_cancellation=True)
            self.assertEqual(successor.revoke_count, 0)
            clock.set_timestamp(replacement.payload["expires_at"])
            _fire_timer_in_worker(successor_timer)
            self.assertEqual(successor.revoke_count, 1)

    def test_clock_failure_fails_closed_and_revoke_failure_retries_nonclaimably(self) -> None:
        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            clock.error = RuntimeError("forced clock failure")
            _fire_timer_in_worker(timers.timers[0])
            self.assertEqual(arranged.currentness._state, "revoked")  # noqa: SLF001
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

        clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            original = arranged.prepared.challenge
            replacement = _sequential_replacement(original)
            persistence = _prepare_sequential(arranged.base.app_home, replacement)
            self.assertIs(persistence.state, SequentialRunChallengePreparationState.PREPARED)
            reconcile_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
            )
            flaky = _FlakyLiveOwner()
            clock.value = _parse_timestamp(replacement.payload["issued_at"])
            register_sequential_live_computer_challenge_owner(
                app_home=arranged.base.app_home,
                authority_scope=replacement.payload["authority_scope"],
                physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                challenge_id=replacement.challenge_id,
                expires_at=replacement.payload["expires_at"],
                owner=flaky,
                utc_clock=clock,
            )
            clock.set_timestamp(replacement.payload["expires_at"])
            _fire_timer_in_worker(timers.timers[1])
            self.assertEqual(flaky.attempts, 1)
            self.assertEqual(len(timers.timers), 3)
            retry = timers.timers[2]
            self.assertEqual(retry.interval, 1.0)
            with self.assertRaisesRegex(RuntimeError, "owner is unavailable"):
                claim_live_computer_challenge_owner_transition(
                    app_home=arranged.base.app_home,
                    authority_scope=replacement.payload["authority_scope"],
                    physical_resource_lock_id=replacement.payload["physical_resource_lock_id"],
                    challenge_id=replacement.challenge_id,
                    profile="sequential",
                )
            _fire_timer_in_worker(retry)
            self.assertEqual(flaky.attempts, 2)
            self.assertEqual(flaky.revoke_count, 1)

    def test_direct_expiry_revokes_only_live_preparation_not_durable_metadata(self) -> None:
        sequential_clock = _ControlledUtcClock()
        direct_clock = _ControlledUtcClock()
        timers = _ControlledTimerFactory()
        with (
            patch.object(
                challenge_service,
                "_live_challenge_registry_utc_clock",
                sequential_clock,
            ),
            patch.object(live_owner_registry, "Timer", timers),
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            storage = runtime_storage_provider(
                arranged.base.app_home, arranged.base.mounted_runtime.loading_result
            )
            service = DirectSupervisedComputerExecutionService(
                app_home=arranged.base.app_home,
                storage_provider=storage,
                catalog=arranged.base.mounted_runtime.computer_resources,
                process_gates=arranged.base.computer_process_gates,
                utc_clock=direct_clock,
            )
            result = service.prepare_supervised(_direct_command(arranged))
            self.assertIs(result.state, PrepareSupervisedComputerCommandState.PREPARED)
            self.assertIsInstance(result.prepare_result, ComputerExecutionPrepareResult)
            assert isinstance(result.prepare_result, ComputerExecutionPrepareResult)
            challenge_id = result.prepare_result.plan.challenge_id
            challenge = read_durable_challenge(
                app_home=arranged.base.app_home,
                storage_provider=storage,
                challenge_id=challenge_id,
            )
            assert challenge is not None
            self.assertIs(challenge.state, ComputerSupervisedChallengeState.PREPARED)
            catalog = arranged.base.mounted_runtime.computer_resources
            ready = tuple(
                preparation
                for preparation in catalog._preparations.values()  # noqa: SLF001
                if object.__getattribute__(preparation, "_state") == "ready"
            )
            self.assertEqual(len(ready), 1)

            direct_clock.set_timestamp(challenge.expires_at)
            _fire_timer_in_worker(timers.timers[-1])
            self.assertEqual(object.__getattribute__(ready[0], "_state"), "invalidated")
            durable = read_durable_challenge(
                app_home=arranged.base.app_home,
                storage_provider=storage,
                challenge_id=challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, ComputerSupervisedChallengeState.PREPARED)
            accessed = access_durable_challenge(
                app_home=arranged.base.app_home,
                storage_provider=storage,
                challenge_id=challenge_id,
                now=challenge.expires_at,
            )
            assert accessed is not None
            self.assertIs(accessed.state, ComputerSupervisedChallengeState.EXPIRED)


def _parse_timestamp(timestamp: str) -> datetime:
    return datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def _fire_timer_in_worker(
    timer: _ControlledTimer,
    *,
    despite_cancellation: bool = False,
) -> None:
    failures: list[BaseException] = []

    def fire() -> None:
        try:
            timer.fire(despite_cancellation=despite_cancellation)
        except BaseException as error:
            failures.append(error)

    worker = Thread(target=fire, daemon=True)
    worker.start()
    worker.join(timeout=5)
    if worker.is_alive():
        raise AssertionError("controlled expiry timer did not finish")
    if failures:
        raise failures[0]


if __name__ == "__main__":
    unittest.main()
