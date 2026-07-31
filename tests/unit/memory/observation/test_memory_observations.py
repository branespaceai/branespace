from __future__ import annotations

import inspect
import unittest
from dataclasses import FrozenInstanceError
from uuid import UUID, uuid4

from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
    _SealedMemoryObserveEnvelope,
)
from branespace.kernel.domain.memory.memory_operations import MemoryObserveRequest

_PROMPT_SENTINEL = "sealed observation prompt sentinel 2c8e"


class MemoryObservationEnvelopeTests(unittest.TestCase):
    def test_host_factory_seals_one_frozen_request_and_internal_observation_id(self) -> None:
        causal_exclusion_id = str(uuid4())

        envelope = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=causal_exclusion_id,
        )
        another = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=causal_exclusion_id,
        )

        self.assertIs(type(envelope), _SealedMemoryObserveEnvelope)
        self.assertIs(type(envelope.request), MemoryObserveRequest)
        self.assertEqual(envelope.request.text_inputs, (_PROMPT_SENTINEL,))
        self.assertEqual(envelope.causal_exclusion_id, causal_exclusion_id)
        self.assertEqual(str(UUID(envelope.observation_id)), envelope.observation_id)
        self.assertNotEqual(envelope.observation_id, another.observation_id)
        self.assertFalse(hasattr(envelope, "__dict__"))

        with self.assertRaises(FrozenInstanceError):
            envelope.observation_id = str(uuid4())
        with self.assertRaises(TypeError):
            envelope.request.payload["input"] = ()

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

    def test_repr_reveals_neither_content_nor_identity(self) -> None:
        causal_exclusion_id = str(uuid4())
        envelope = _seal_memory_observe_envelope(
            text_inputs=(_PROMPT_SENTINEL,),
            causal_exclusion_id=causal_exclusion_id,
        )

        rendered = repr(envelope)
        self.assertEqual(rendered, "<sealed Memory Observe envelope>")
        self.assertNotIn(_PROMPT_SENTINEL, rendered)
        self.assertNotIn(causal_exclusion_id, rendered)
        self.assertNotIn(envelope.observation_id, rendered)


if __name__ == "__main__":
    unittest.main()
