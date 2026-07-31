from __future__ import annotations

import logging
import pickle
import unittest

from branespace.kernel.domain.computer.executions.supervision_plans import (
    ComputerExecutionChallengeToken,
)
from branespace.kernel.domain.computer.executions.supervision_primitives import (
    ComputerExecutionSupervisionValidationError,
)

TERMINAL_EVENT_ID = "00000000-0000-4000-8000-000000000007"
OTHER_ID = "00000000-0000-4000-8000-000000000008"


class ChallengeTokenTests(unittest.TestCase):
    def test_strict_round_trip_redaction_immutability_and_non_pickling(self) -> None:
        token = ComputerExecutionChallengeToken(bytes(range(32)))
        encoded = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        self.assertEqual(token.to_transport_value(), encoded)
        self.assertEqual(ComputerExecutionChallengeToken.from_transport_value(encoded), token)
        self.assertEqual(str(token), "<redacted>")
        self.assertNotIn(encoded, repr(token))
        self.assertFalse(hasattr(token, "payload"))
        self.assertFalse(hasattr(token, "value"))
        with self.assertRaises(TypeError):
            hash(token)
        with self.assertRaises(TypeError):
            pickle.dumps(token)
        with self.assertRaises(AttributeError):
            token.anything = "no"  # type: ignore[attr-defined]
        with self.assertLogs("branespace.tests.challenge_token", level="INFO") as captured:
            logging.getLogger("branespace.tests.challenge_token").info(
                "token repr=%r str=%s",
                token,
                token,
            )
        rendered_log = "\n".join(captured.output)
        self.assertNotIn(encoded, rendered_log)
        self.assertIn("redacted", rendered_log)

    def test_strict_token_input_rejects_noncanonical_or_coerced_values(self) -> None:
        encoded = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

        class StringSubclass(str):
            pass

        for value in (encoded + "=", encoded[:-1], encoded[:-1] + "+", StringSubclass(encoded)):
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                ComputerExecutionChallengeToken.from_transport_value(value)
        for value in (bytes(31), bytes(33), bytearray(32)):
            with (
                self.subTest(value_type=type(value), value_length=len(value)),
                self.assertRaises(ComputerExecutionSupervisionValidationError),
            ):
                ComputerExecutionChallengeToken(value)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
