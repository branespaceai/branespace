from __future__ import annotations

import threading
import time
import unittest

from branespace.app.services.governance.local_access.shell_authority_handoff import (
    InMemoryShellAuthorityHandoffCommand,
    generate_shell_authority_handoff_code,
)


class FakeClock:
    def __init__(self, value: float) -> None:
        self.value = value

    def __call__(self) -> float:
        return self.value


class SlowClock(FakeClock):
    def __call__(self) -> float:
        time.sleep(0.01)
        return self.value


class ShellAuthorityHandoffTests(unittest.TestCase):
    def test_generated_handoff_code_is_non_empty_unpadded_and_url_safe(self) -> None:
        code = generate_shell_authority_handoff_code()

        self.assertIsInstance(code, str)
        self.assertEqual(code, code.strip())
        self.assertGreaterEqual(len(code), 32)
        self.assertNotRegex(code, r"\s")
        self.assertRegex(code, r"^[A-Za-z0-9_-]+$")

    def test_padded_or_non_url_safe_redeem_codes_are_invalid_without_consuming_valid_code(
        self,
    ) -> None:
        for reason, candidates in (
            ("whitespace", ("", " handoff-secret", "handoff-secret ", "two words")),
            ("encoding", ("abc=", "abc/def", "abc+def")),
        ):
            with self.subTest(reason=reason):
                command = InMemoryShellAuthorityHandoffCommand(
                    authority_token="local-secret",
                    handoff_code="handoff-secret",
                    ttl_seconds=300,
                    now=FakeClock(100.0),
                )
                for candidate in candidates:
                    with self.subTest(candidate=candidate):
                        result = command.redeem(handoff_code=candidate)
                        self.assertEqual(result.result_state, "invalid")
                        self.assertIsNone(result.authority_token)

                valid = command.redeem(handoff_code="handoff-secret")
                self.assertEqual(valid.result_state, "redeemed")
                self.assertEqual(valid.authority_token, "local-secret")

    def test_concurrent_valid_redeems_return_exactly_one_redeemed_result(self) -> None:
        worker_count = 12
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=SlowClock(100.0),
        )
        ready = threading.Barrier(worker_count)
        results = []
        errors = []
        results_lock = threading.Lock()

        def redeem() -> None:
            try:
                ready.wait(timeout=1)
                result = command.redeem(handoff_code="handoff-secret")
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                with results_lock:
                    errors.append(exc)
                return
            with results_lock:
                results.append(result)

        threads = [threading.Thread(target=redeem) for _ in range(worker_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)

        self.assertFalse([thread for thread in threads if thread.is_alive()])
        self.assertEqual(errors, [])
        self.assertEqual(len(results), worker_count)
        states = [result.result_state for result in results]
        self.assertEqual(states.count("redeemed"), 1)
        self.assertEqual(states.count("consumed"), worker_count - 1)
        redeemed = [result for result in results if result.result_state == "redeemed"][0]
        consumed = [result for result in results if result.result_state == "consumed"]
        self.assertEqual(redeemed.authority_token, "local-secret")
        self.assertTrue(all(result.authority_token is None for result in consumed))


if __name__ == "__main__":
    unittest.main()
