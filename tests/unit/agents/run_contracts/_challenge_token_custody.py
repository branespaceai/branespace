"""Thread ownership checks common to both sequential challenge families."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import TestCase

from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeValidationError,
)


def assert_foreign_access_rejected(case: TestCase, custody, consumed, token_text: str) -> None:
    def attempt_foreign_access() -> tuple[type[Exception], ...]:
        failures: list[type[Exception]] = []
        for operation in (
            lambda: custody.challenge_id,
            lambda: custody.prepare_result,
            lambda: custody.claimed,
            lambda: custody.validate_snapshot(consumed),
            lambda: custody.claim_consumed(consumed),
        ):
            try:
                operation()
            except Exception as error:
                failures.append(type(error))
        return tuple(failures)

    with ThreadPoolExecutor(max_workers=1) as executor:
        failures = executor.submit(attempt_foreign_access).result()

    case.assertEqual(failures, (RuntimeError,) * 5)
    case.assertFalse(custody.claimed)
    case.assertEqual(custody.claim_consumed(consumed).challenge_token_transport_value, token_text)


def assert_single_winner(case: TestCase, custody, consumed) -> None:
    barrier = Barrier(2)

    def claim(_: int) -> object:
        barrier.wait()
        try:
            return custody.claim_consumed(consumed)
        except Exception as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = tuple(executor.map(claim, range(2)))

    claims = tuple(result for result in results if not isinstance(result, Exception))
    failures = tuple(result for result in results if isinstance(result, Exception))
    case.assertEqual(len(claims), 1)
    case.assertEqual(len(failures), 1)
    case.assertIsInstance(failures[0], SequentialRunChallengeValidationError)
    case.assertTrue(custody.claimed)
