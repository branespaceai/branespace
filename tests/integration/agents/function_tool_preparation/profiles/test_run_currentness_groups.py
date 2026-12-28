"""Exact remote witnesses are shared only inside one Run-currentness checkpoint."""

from __future__ import annotations

import unittest
from threading import Event, Thread, current_thread
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution import (
    currentness as currentness_module,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.authority.execution_facts import (
    require_function_tool_execution_facts,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding


class FunctionToolCurrentBindingFactsTests(unittest.TestCase):
    def setUp(self):
        self.binding = SequentialAgentRunBinding(function_session_binding())
        self.facts = require_function_tool_execution_facts(self.binding)
        live = object.__new__(FunctionToolRunCurrentness)
        live._selected = None
        live._binding, live._execution_facts = self.binding, self.facts
        live._thread, live._closed = current_thread(), Event()
        live._scope = Mock()
        live._storage = Mock(spec=RunStorage)
        live._run = SimpleNamespace(id=str(uuid4()))
        live._worker_generation = str(uuid4())
        self.live = live

    def current(self):
        return self.live._current_binding_digest("function_tool_session_binding_changed")

    def test_invalid_or_unreadable_payload_keeps_original_effect_uncertainty(self):
        original = self.binding.payload
        changed = to_json_compatible(original)
        changed["function_tool_bindings"][0]["ordinal"] = True
        for name, payload in (
            ("schema_invalid", freeze_json_like(changed)),
            ("not_json", object()),
        ):
            with self.subTest(kind=name):
                try:
                    object.__setattr__(self.binding, "payload", payload)
                    with self.assertRaises(ValueError):
                        _ = self.binding.digest
                    for effect in (
                        lambda **kwargs: self.live.model_effect_currentness(phase=None, **kwargs),
                        lambda **kwargs: self.live.native_tool_effect_currentness(
                            storage=self.live._storage,
                            role=currentness_module.SequentialMoveRole.WEB_SEARCH,
                            **kwargs,
                        ),
                    ):
                        self.assertEqual(
                            effect(
                                run_id=self.live._run.id,
                                move_id="move",
                                callback_ordinal=1,
                                binding_digest=self.facts.binding_digest,
                                worker_generation_id=self.live._worker_generation,
                            ),
                            "outcome_unknown",
                        )
                finally:
                    object.__setattr__(self.binding, "payload", original)
        # A failed fast inspection uses the original validator; it does not
        # convert an unavailable observation into a known authority change.
        with patch.object(
            currentness_module, "canonical_json_bytes", side_effect=RuntimeError("unavailable")
        ):
            self.assertEqual(self.current(), self.facts.binding_digest)

    def test_callback_affinity_keeps_thread_and_close_guards_metadata_join_stays_pure(self):
        errors = []

        def require_affinity():
            self.live._affinity(
                self.live._run.id, self.facts.binding_digest, self.live._worker_generation
            )

        def foreign():
            try:
                require_affinity()
            except FunctionToolSessionUnavailable:
                errors.append("denied")

        thread = Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["denied"])
        self.live.close()
        self.live._scope.revoke.assert_called_once()
        with self.assertRaisesRegex(
            FunctionToolSessionUnavailable, "^function_tool_session_unavailable$"
        ):
            require_affinity()
        # An already reserved cancellation publisher is allowed to use the
        # metadata-only reads on its own thread after callback closure. Its
        # private view, not the byte join, authenticates that custody.
        self.live._thread = object()
        self.assertEqual(self.current(), self.facts.binding_digest)
        self.live._profile = object()
        self.live._require_profile_configuration = Mock(
            side_effect=FunctionToolSessionUnavailable("function_tool_session_profile_changed")
        )
        with self.assertRaisesRegex(FunctionToolSessionUnavailable, "profile_changed"):
            self.live._read_composition(
                None, (), phase=None, connection=object(), cancellation=True
            )
