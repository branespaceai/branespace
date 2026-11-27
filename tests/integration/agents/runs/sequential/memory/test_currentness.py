from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.memory.execution.callback_contracts import (
    SequentialMemoryRecallUnavailable,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
    _require_exact_execution_pair,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _AgentRunSequentialMemoryOuterPrebindingUnavailable,
)
from branespace.app.services.memory.operation_authority.caller_execution_identity import (
    _MemoryProfileCallerExecutionIdentity,
    _MemoryProfileCallerExecutionIdentityUnavailable,
)
from branespace.data_layer.common.memory_corpus import coordination as active_generation_fences
from tests.support.agents.sequential.runtime import sequential_runtime_fixture


class SequentialAgentMemoryCurrentnessTests(unittest.TestCase):
    def test_recall_and_observe_each_check_the_live_outer_once(self):
        from . import test_outer_prebinding as fixture

        case = fixture.SequentialMemoryOuterPrebindingTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.addCleanup(case.tearDown)
        outer = case._outer()
        self.addCleanup(outer._revoke)
        recall, observe = case._selections()
        selections = ((recall,), (observe,))
        claims = fixture._begin_sequential_memory_profile_caller_construction_pair(
            outer_prebinding=outer,
            recall_selections=selections[0],
            observe_selections=selections[1],
        )
        with patch.object(
            fixture.outer_module,
            "_resolve_sequential_outer_evidence",
            wraps=fixture.outer_module._resolve_sequential_outer_evidence,
        ) as resolve:
            for claim, selected in zip(claims, selections, strict=True):
                claim._revalidate_construction_evidence(outer_prebinding=outer, selections=selected)
        self.assertEqual(resolve.call_count, 2)
        requirement = case.facet.runtime_requirement
        original = requirement.digest
        try:
            object.__setattr__(requirement, "_digest", fixture._CHANGED_DIGEST)
            with self.assertRaises(fixture._MemoryProfileScopedCallerUnavailable):
                claims[0]._revalidate_construction_evidence(
                    outer_prebinding=outer, selections=selections[0]
                )
        finally:
            object.__setattr__(requirement, "_digest", original)

    def test_unbound_recall_cannot_open_an_authority_observation(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                memory_mode="bound",
                handler_source="def handle(request, context):\n    return {'schema_version': 1, 'output': []}\n",
            ) as arranged,
            patch(
                "branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121.observe_runtime_publications",
                side_effect=AssertionError("unbound owner opened authority"),
            ) as observe,
        ):
            with self.assertRaises(SequentialMemoryRecallUnavailable):
                arranged.memory_owners.recall_owner.prepare_intent(
                    parent_operation_id=str(uuid4()),
                    storage_phase=None,
                )
            observe.assert_not_called()

    def test_recall_binds_execution_storage_once_before_intent_without_opening_it(self):
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                memory_mode="bound",
                handler_source=(
                    "def handle(request, context):\n"
                    "    return {'schema_version': 1, 'output': []}\n"
                ),
            ) as arranged,
        ):
            owner = arranged.memory_owners.recall_owner
            metadata = arranged.mounted_runtime.loading_result._publication_metadata
            with (
                closing(RunStorage(metadata.storage_provider, metadata.history)) as storage,
                closing(RunStorage(metadata.storage_provider, metadata.history)) as foreign,
                patch.object(
                    type(metadata.storage_provider),
                    "phase_session",
                    side_effect=AssertionError("local binding opened storage"),
                ),
            ):
                owner._bind_run_storage(storage)
                owner._bind_run_storage(storage)
                with self.assertRaises(SequentialMemoryRecallUnavailable):
                    owner._bind_run_storage(foreign)
                self.assertIs(owner._storage, storage)
                owner.retire_unused_for_host_freeze()
                with self.assertRaises(SequentialMemoryRecallUnavailable):
                    owner._bind_run_storage(storage)

    def test_pair_checks_structure_once_and_preserves_exact_identity_fences(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary), handler_source=source, memory_mode="bound"
            ) as arranged,
        ):
            owners = arranged.memory_owners
            assert owners is not None
            proof = owners.currentness
            arguments = {
                "execution_identity": proof._execution_identity,
                "recall_plan": proof._recall_plan,
                "observe_plan": proof._observe_plan,
                "sequential_binding": proof._sequential_binding,
                "sequential_authority_scope": proof._sequential_authority_scope,
                "host_generation_id": proof._host_generation_id,
            }
            validate = _MemoryProfileCallerExecutionIdentity._revalidate_structure
            with patch.object(
                _MemoryProfileCallerExecutionIdentity,
                "_revalidate_structure",
                autospec=True,
                side_effect=validate,
            ) as checked:
                _require_exact_execution_pair(**arguments)
                checked.assert_called_once_with(proof._execution_identity)

            # Equal replacement values do not carry the captured pair's identity.
            for field in (
                "recall_plan",
                "observe_plan",
                "sequential_binding",
                "sequential_authority_scope",
            ):
                with self.subTest(replaced=field), self.assertRaises(ValueError):
                    _require_exact_execution_pair(
                        **(arguments | {field: replace(arguments[field])})
                    )
            with self.assertRaises(ValueError):
                _require_exact_execution_pair(**(arguments | {"host_generation_id": str(uuid4())}))

            participant = proof._recall_plan.participants[0]
            original_selection = participant.selection
            self.assertTrue(original_selection.participant_required)
            try:
                object.__setattr__(
                    participant,
                    "selection",
                    replace(original_selection, participant_required=False),
                )
                _require_exact_execution_pair(**arguments)
                # The coordinator consumes sealed metadata, never the caller's
                # mutable DTO. Changing that DTO cannot make a lane optional.
                coordinator = owners.recall_owner._prepared_owner
                snapshot = coordinator._plan_snapshot()
                detached = snapshot._materialize()
                self.assertEqual(detached.participants[0].selection, original_selection)
                object.__setattr__(detached.participants[0], "selection", participant.selection)
                self.assertEqual(
                    coordinator._participant_snapshot(participant)._materialize().selection,
                    original_selection,
                )
                with self.assertRaises(ValueError):
                    coordinator._participant_snapshot(
                        replace(participant, selection=original_selection)
                    )
                self.assertIsNone(owners.recall_revalidate())
            finally:
                object.__setattr__(participant, "selection", original_selection)
            original_participants = proof._recall_plan.participants
            try:
                object.__setattr__(proof._recall_plan, "participants", (replace(participant),))
                with self.assertRaises(_AgentRunSequentialMemoryOuterPrebindingUnavailable):
                    _require_exact_execution_pair(**arguments)
            finally:
                object.__setattr__(proof._recall_plan, "participants", original_participants)
            _require_exact_execution_pair(**arguments)
            proof._execution_identity._revoke()
            with self.assertRaises(_MemoryProfileCallerExecutionIdentityUnavailable):
                _require_exact_execution_pair(**arguments)
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))

    def test_fixture_releases_initial_generation_fence_before_execution(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(active_generation_fences, "_LOCK_TIMEOUT_MS", 100),
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                memory_mode="bound",
            ) as arranged,
        ):
            fence = active_generation_fences.acquire_memory_active_generation_exclusive_scope_fence(
                app_home=arranged.app_home,
                provider_plugin_id=arranged.binding.payload["memory_plugin_id"],
                memory_scope_id=arranged.binding.payload["memory_scope_id"],
            )
            fence.release()

    def test_exact_sequential_pair_survives_unused_recall_retirement(self) -> None:
        source = (
            "def handle(request, context):\n"
            "    return {'schema_version': 1, 'output': "
            "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
        )
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=source,
                memory_mode="bound",
            ) as arranged,
        ):
            owners = arranged.memory_owners
            self.assertIsNotNone(owners)
            assert owners is not None
            proof = owners.currentness

            self.assertIs(type(proof), SequentialADR121MemoryPairCurrentness)
            self.assertNotIn(str(arranged.app_home), repr(proof))
            with self.assertRaisesRegex(TypeError, "noncopyable"):
                copy.copy(proof)
            with self.assertRaisesRegex(TypeError, "nonserializable"):
                pickle.dumps(proof)
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))
            self.assertIsNone(owners.recall_revalidate())

            owners.recall_owner.retire_unused_for_host_freeze()

            self.assertIsNone(owners.recall_revalidate())
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))

            owners.observe_owner.revoke()

            self.assertEqual(owners.recall_revalidate(), "unavailable")
            self.assertTrue(all(not path.exists() for path in arranged.memory_call_logs))


if __name__ == "__main__":
    unittest.main()
