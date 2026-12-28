from __future__ import annotations

import inspect
import unittest
from uuid import uuid4

from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)

_PROMPT_SENTINEL = "sealed observation prompt sentinel 2c8e"


class MemoryObservationEnvelopeTests(unittest.TestCase):
    def test_direct_construction_and_caller_supplied_observation_id_are_disabled(self) -> None:
        parameters = tuple(inspect.signature(_seal_memory_observe_envelope).parameters.values())
        self.assertEqual(
            tuple(parameter.name for parameter in parameters),
            ("text_inputs", "causal_exclusion_id"),
        )
        self.assertTrue(
            all(parameter.kind is inspect.Parameter.KEYWORD_ONLY for parameter in parameters)
        )

        with self.assertRaisesRegex(TypeError, "must be sealed by the host"):
            _SealedMemoryObserveEnvelope()
        with self.assertRaises(TypeError):
            _seal_memory_observe_envelope(
                text_inputs=(_PROMPT_SENTINEL,),
                causal_exclusion_id=str(uuid4()),
                observation_id=str(uuid4()),
            )


if __name__ == "__main__":
    unittest.main()
