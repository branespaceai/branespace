from __future__ import annotations

import threading
import time
import unittest

from branespace.app.services.governance.local_access.shell_authority_handoff import (
    HANDOFF_AUTHORIZATION_SCHEME,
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

    def test_valid_handoff_code_redeems_once_without_exposing_code_in_result_repr(self) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        first = command.redeem(handoff_code="handoff-secret")
        second = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(first.result_state, "redeemed")
        self.assertEqual(first.result_reason, "shell authority handoff redeemed.")
        self.assertEqual(first.authorization_scheme, HANDOFF_AUTHORIZATION_SCHEME)
        self.assertEqual(first.authority_token, "local-secret")
        self.assertNotIn("local-secret", repr(first))
        self.assertNotIn("handoff-secret", repr(first))
        self.assertEqual(second.result_state, "consumed")
        self.assertEqual(second.result_reason, "shell authority handoff was already consumed.")
        self.assertIsNone(second.authority_token)

    def test_invalid_handoff_code_returns_bounded_failure_without_consuming_valid_code(
        self,
    ) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        invalid = command.redeem(handoff_code="wrong-secret")
        valid = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(invalid.result_state, "invalid")
        self.assertEqual(invalid.result_reason, "shell authority handoff rejected.")
        self.assertIsNone(invalid.authority_token)
        self.assertNotIn("wrong-secret", repr(invalid))
        self.assertEqual(valid.result_state, "redeemed")
        self.assertEqual(valid.authority_token, "local-secret")

    def test_expired_handoff_code_cannot_be_redeemed(self) -> None:
        clock = FakeClock(100.0)
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=10,
            now=clock,
        )
        clock.value = 111.0

        result = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(result.result_state, "expired")
        self.assertEqual(result.result_reason, "shell authority handoff expired.")
        self.assertIsNone(result.authority_token)

    def test_handoff_code_expires_at_exact_boundary(self) -> None:
        clock = FakeClock(100.0)
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=10,
            now=clock,
        )
        clock.value = 110.0

        result = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(result.result_state, "expired")
        self.assertEqual(result.result_reason, "shell authority handoff expired.")
        self.assertIsNone(result.authority_token)

    def test_empty_padded_or_whitespace_codes_are_invalid_without_leaking_token(self) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        for candidate in ("", " handoff-secret", "handoff-secret ", "two words"):
            with self.subTest(candidate=candidate):
                result = command.redeem(handoff_code=candidate)

                self.assertEqual(result.result_state, "invalid")
                self.assertIsNone(result.authority_token)

    def test_padded_or_non_url_safe_redeem_codes_are_invalid_without_consuming_valid_code(
        self,
    ) -> None:
        command = InMemoryShellAuthorityHandoffCommand(
            authority_token="local-secret",
            handoff_code="handoff-secret",
            ttl_seconds=300,
            now=FakeClock(100.0),
        )

        for candidate in ("abc=", "abc/def", "abc+def"):
            with self.subTest(candidate=candidate):
                result = command.redeem(handoff_code=candidate)

                self.assertEqual(result.result_state, "invalid")
                self.assertIsNone(result.authority_token)

        valid = command.redeem(handoff_code="handoff-secret")

        self.assertEqual(valid.result_state, "redeemed")
        self.assertEqual(valid.authority_token, "local-secret")

    def test_constructor_rejects_invalid_authority_token_code_and_ttl(self) -> None:
        cases = (
            {"authority_token": "", "handoff_code": "handoff-secret", "ttl_seconds": 300},
            {"authority_token": "local-secret", "handoff_code": "", "ttl_seconds": 300},
            {"authority_token": "local-secret", "handoff_code": "handoff-secret", "ttl_seconds": 0},
        )

        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                InMemoryShellAuthorityHandoffCommand(
                    authority_token=kwargs["authority_token"],
                    handoff_code=kwargs["handoff_code"],
                    ttl_seconds=kwargs["ttl_seconds"],
                    now=FakeClock(100.0),
                )

    def test_constructor_rejects_padded_or_non_url_safe_handoff_codes(self) -> None:
        for handoff_code in ("abc=", "abc/def", "abc+def"):
            with self.subTest(handoff_code=handoff_code), self.assertRaises(ValueError):
                InMemoryShellAuthorityHandoffCommand(
                    authority_token="local-secret",
                    handoff_code=handoff_code,
                    ttl_seconds=300,
                    now=FakeClock(100.0),
                )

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
