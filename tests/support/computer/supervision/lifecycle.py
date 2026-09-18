from __future__ import annotations

import threading
import time
import unittest
from collections.abc import Callable

import branespace.app.runtime.computer_supervisor_proxy as _proxy

ComputerProviderSupervisorOutcomeUnknownError = _proxy.ComputerProviderSupervisorOutcomeUnknownError
ComputerProviderSupervisorUnavailableError = _proxy.ComputerProviderSupervisorUnavailableError
_THREAD_TIMEOUT_SECONDS = 5.0
_REAL_THREAD_EVENT = threading.Event


def _capture_call(
    call: Callable[[], object],
    outcomes: list[tuple[str, object]],
    complete: threading.Event,
) -> None:
    try:
        outcomes.append(("returned", call()))
    except BaseException as exception:
        outcomes.append(("raised", exception))
    finally:
        complete.set()


def _require_unavailable_outcome(
    test_case: unittest.TestCase,
    outcomes: list[tuple[str, object]],
) -> None:
    test_case.assertEqual(len(outcomes), 1)
    disposition, value = outcomes[0]
    test_case.assertEqual(disposition, "raised")
    test_case.assertIsInstance(value, ComputerProviderSupervisorUnavailableError)


def _require_clean_thread_outcome(
    test_case: unittest.TestCase,
    outcomes: list[tuple[str, object]],
) -> None:
    test_case.assertEqual(outcomes, [("returned", None)])


def _exact_custody(proxy: object):
    return object.__getattribute__(proxy, "_custody")


def _wait_for_exact_custody_terminal(proxy: object, *, timeout_seconds: float = 2.0):
    custody = _exact_custody(proxy)
    deadline = time.monotonic() + timeout_seconds
    while True:
        observation = custody.observe_nohang()
        if observation.is_terminal:
            return observation
        if time.monotonic() >= deadline:
            raise AssertionError("supervised child did not reach exact terminal custody")
        time.sleep(0.005)
