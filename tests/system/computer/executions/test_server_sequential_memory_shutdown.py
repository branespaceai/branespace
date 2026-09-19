from __future__ import annotations

import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS,
)
from branespace.app.services.agents.runs.sequential.http.challenge.custody import (
    SequentialHttpChallengeStartError,
)
from tests.integration.agents.runs.sequential.http.challenge_custody_fixtures import (
    _Behavior,
    _initial_command,
    _manager,
    _preparation,
    _safe_close,
    _start_preflight_and_reservation,
)

_PHASES = (
    "active_role_inference",
    "terminal_observe_retention_inference",
    "terminal_observe_embedding",
)
_REAL_PHASE_CEILINGS = (
    SEQUENTIAL_HTTP_ROLE_EFFECT_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_INFERENCE_TIMEOUT_CEILING_SECONDS,
    SEQUENTIAL_HTTP_TERMINAL_OBSERVATION_EMBEDDING_TIMEOUT_CEILING_SECONDS,
)
_TIME_SCALE = 0.0002


class SequentialBoundMemoryShutdownProofTests(unittest.TestCase):
    def test_shutdown_keeps_owner_through_scaled_bound_memory_terminal_chain(self) -> None:
        phase_delays = tuple(value * _TIME_SCALE for value in _REAL_PHASE_CEILINGS)
        shutdown_wait_seconds = sum(phase_delays) + 0.15
        preparation = _preparation(web=True)
        behavior = _Behavior(
            preparation,
            block_start=True,
            ignore_host_shutdown=True,
        )
        chain = _ScaledBoundMemoryChain()
        behavior.finish_start = chain  # type: ignore[assignment]
        manager = _manager(
            behavior,
            shutdown_wait_seconds=shutdown_wait_seconds,
        )
        self.addCleanup(_safe_close, manager)
        self.addCleanup(chain.set)
        result = preparation.prepare_result
        assert result is not None
        manager.prepare(result.challenge_packet.prepare_request)
        manager.decide_initial_approval(
            challenge_id=result.challenge_packet.challenge_id,
            command=_initial_command(result),
        )
        preflight, reservation = _start_preflight_and_reservation(
            manager,
            result,
            idempotency_key="scaled-bound-memory-terminal-chain",
        )
        driver_failures: list[BaseException] = []

        def drive_provider_deadlines() -> None:
            try:
                for phase, delay in zip(_PHASES, phase_delays, strict=True):
                    if not chain.entered[phase].wait(1.0):
                        raise AssertionError(f"scaled phase did not begin: {phase}")
                    time.sleep(delay)
                    chain.release[phase].set()
            except BaseException as error:
                driver_failures.append(error)
                chain.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            start = pool.submit(
                manager.start_run,
                preflight=preflight,
                reservation=reservation,
            )
            self.assertTrue(behavior.start_entered.wait(1.0))
            self.assertTrue(chain.entered[_PHASES[0]].wait(1.0))
            manager.begin_shutdown()
            driver = threading.Thread(target=drive_provider_deadlines, daemon=True)
            driver.start()
            settlement_started = time.monotonic()
            evidence = manager.finish_shutdown()
            elapsed = time.monotonic() - settlement_started
            driver.join(timeout=1.0)

            with self.assertRaises(SequentialHttpChallengeStartError):
                start.result(timeout=1.0)

        self.assertEqual(driver_failures, [])
        self.assertFalse(driver.is_alive())
        self.assertTrue(evidence.complete)
        self.assertEqual(chain.completed, list(_PHASES))
        self.assertGreaterEqual(elapsed, sum(phase_delays) * 0.75)
        self.assertLess(elapsed, shutdown_wait_seconds)
        self.assertGreater(behavior.host_shutdown_count, 0)


class _ScaledBoundMemoryChain:
    def __init__(self) -> None:
        self.entered = {phase: threading.Event() for phase in _PHASES}
        self.release = {phase: threading.Event() for phase in _PHASES}
        self.completed: list[str] = []

    def wait(self, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        for phase in _PHASES:
            self.entered[phase].set()
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            if not self.release[phase].wait(remaining):
                return False
            self.completed.append(phase)
        return True

    def set(self) -> None:
        for release in self.release.values():
            release.set()


if __name__ == "__main__":
    unittest.main()
