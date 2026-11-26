"""Exact contextual input and bounded lifetime through the mounted model fixture."""

from __future__ import annotations

import base64
import hashlib
import unittest
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,
    SequentialAgentModelCallbackUnavailable,
    SequentialAgentModelLayoutReference,
    SequentialAgentResolvedModelLayout,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
    _FACT_EVENT_TYPES,
    SequentialTerminalIntegrityError,
    require_sequential_inspection_move_facts,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
    _evidence_from_record,
)
from branespace.app.services.agents.tools.execution.custody import ToolCustodyError
from branespace.app.services.agents.tools.execution.model import (
    _BoundFunctionToolModel,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    validate_agent_run_sequential_model_input_selection_payload,
)
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID,
)
from tests.integration.agents.function_tools.execution import test_model_moves as fixture
from tests.integration.agents.function_tools.execution import (
    test_session_authority as session_fixture,
)


class FunctionToolModelMoveLimitTests(unittest.TestCase):
    def harness(self, **values):
        harness = fixture.FunctionToolModelMoveTests()
        self.addCleanup(harness.doCleanups)
        harness.setUp(**values)
        return harness

    def test_explicit_composition_preserves_large_layout_and_its_durable_lineage(self):
        harness = self.harness()
        texts = tuple(f"private ordered input {index} — 日本語\n" for index in range(65))
        references = tuple(
            SequentialAgentModelLayoutReference("base" if i < 32 else "transient", i)
            for i in range(len(texts))
        )
        layout = SequentialAgentResolvedModelLayout(
            references=references, text_inputs=texts, text_composition="ordered_text.v1"
        )
        self.assertIs(harness.invoke(layout=layout).move.state, MoveState.COMPLETED)
        self.assertEqual(
            harness.requests()[0]["input"], [{"type": "text", "text": "\n\n".join(texts)}]
        )
        selected = harness.events.list_events_by_type(
            event_types=(SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,)
        )
        self.assertEqual(len(selected), 1)
        payload = to_json_compatible(selected[0].payload)
        self.assertEqual(payload["schema_id"], "agent.run.sequential.model_input_selection.v2")
        self.assertEqual(payload["text_composition"], "ordered_text.v1")
        self.assertEqual(
            payload["layout_entries"],
            [
                {"position": i, "kind": ref.kind, "handle_ordinal": ref.handle_ordinal}
                for i, ref in enumerate(references, start=1)
            ],
        )
        self.assertNotIn(texts[0], repr(harness.events.list_events()))
        # A later legacy call must validate the composed Move's durable prefix.
        self.assertIs(harness.invoke().move.state, MoveState.COMPLETED)
        selections = harness.events.list_events_by_type(
            event_types=(SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,)
        )
        legacy = to_json_compatible(selections[1].payload)
        self.assertEqual(legacy["schema_id"], "agent.run.sequential.model_input_selection.v1")
        self.assertNotIn("text_composition", legacy)
        for changes in (
            {"text_composition": "unknown"},
            {"text_composition": None},
            {"schema_version": 1},
            {"execution_profile": "agent.run.sequential.trusted_host.v1"},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                validate_agent_run_sequential_model_input_selection_payload(payload | changes)
        missing = dict(payload)
        del missing["text_composition"]
        with self.assertRaises(ValueError):
            validate_agent_run_sequential_model_input_selection_payload(missing)
        with self.assertRaises(ValueError):
            validate_agent_run_sequential_model_input_selection_payload(
                legacy | {"text_composition": "ordered_text.v1"}
            )

    def test_flat_input_preserves_order_without_the_retired_block_limit(self):
        harness = self.harness()
        layout = SequentialAgentResolvedModelLayout(
            references=tuple(SequentialAgentModelLayoutReference("base", i) for i in range(17)),
            text_inputs=tuple(f"private input {i}" for i in range(17)),
        )
        self.assertIs(harness.invoke(layout=layout).move.state, MoveState.COMPLETED)
        self.assertEqual(
            harness.requests()[0]["input"],
            [{"type": "text", "text": text} for text in layout.text_inputs],
        )
        (selection,) = harness.events.list_events_by_type(
            event_types=(SEQUENTIAL_MODEL_INPUT_SELECTION_EVENT_TYPE,)
        )
        self.assertEqual(
            selection.payload["schema_id"], "agent.run.sequential.model_input_selection.v1"
        )
        self.assertNotIn("text_composition", selection.payload)
        self.assertEqual(len(selection.payload["layout_entries"]), len(layout.references))
        self.assertNotIn(layout.text_inputs[0], repr(harness.events.list_events()))

    def test_composed_selection_cannot_claim_another_execution_profile(self):
        harness = self.harness(session_initializer=session_fixture.initialize_session)
        layout = SequentialAgentResolvedModelLayout(
            references=(SequentialAgentModelLayoutReference("base", 0),),
            text_inputs=("private input",),
            text_composition="ordered_text.v1",
        )
        self.assertIs(harness.invoke(layout=layout).move.state, MoveState.COMPLETED)
        events = harness.events.list_events_by_type(event_types=_FACT_EVENT_TYPES)
        evidence = _evidence_from_record(harness.moves._records[0], events=events)

        def read_facts(observed):
            with harness.run_storage.read("test.model_selection_lineage") as phase:
                require_sequential_inspection_move_facts(
                    evidence=evidence,
                    events=observed,
                    relations=phase.session.relations,
                    metadata=harness.claim.job.payload,
                    delegation=harness.claim.delegation,
                    prior_recall_move=None,
                )

        read_facts(events)
        selection = next(event for event in events if event.id == evidence.selection_event_id)
        payload = to_json_compatible(selection.payload)
        payload["execution_profile"] = CONTEXTUAL_FUNCTION_TOOLS_PROFILE
        validate_agent_run_sequential_model_input_selection_payload(payload)
        corrupted = replace(selection, payload=payload)
        observed = tuple(corrupted if event.id == selection.id else event for event in events)
        with self.assertRaisesRegex(SequentialTerminalIntegrityError, "model T1 lineage"):
            read_facts(observed)
        self.assertEqual(harness.events.get_event(selection.id), selection)
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(len(harness.store.list_moves_for_run(harness.run.id)), 1)

    def test_composed_context_keeps_all_eight_artifacts_separate_and_unchanged(self):
        artifacts = tuple(
            dict(
                type="artifact",
                artifact_id=str(uuid4()),
                artifact_version_id=str(uuid4()),
                content_object_id=hashlib.sha256(
                    content := f"private artifact {i}".encode()
                ).hexdigest(),
                display_name=f"fixture-{i}.txt",
                media_type="text/plain",
                size_bytes=len(content),
                encoding="base64",
                data=base64.b64encode(content).decode(),
            )
            for i in range(8)
        )
        harness = self.harness(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE, artifacts=artifacts)
        texts = tuple(f"private input {i}" for i in range(32))
        layout = SequentialAgentResolvedModelLayout(
            references=tuple(SequentialAgentModelLayoutReference("base", i) for i in range(32)),
            text_inputs=texts,
            text_composition="ordered_text.v1",
        )
        self.assertIs(harness.invoke(layout=layout).move.state, MoveState.COMPLETED)
        blocks = harness.requests()[0]["input"]
        self.assertEqual(len(blocks), 9)
        self.assertEqual(blocks[0], {"type": "text", "text": "\n\n".join(texts)})
        self.assertEqual(blocks[1:], list(artifacts))

    def test_composition_does_not_bypass_current_authority(self):
        harness = self.harness()
        layout = SequentialAgentResolvedModelLayout(
            references=(SequentialAgentModelLayoutReference("base", 0),),
            text_inputs=("private input",),
            text_composition="ordered_text.v1",
        )
        harness.outer.current = False
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke(layout=layout)
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_contextual_model_requires_private_exact_artifacts_and_its_own_contract(self):
        content = b"private artifact content"
        artifact = dict(
            type="artifact",
            artifact_id=str(uuid4()),
            artifact_version_id=str(uuid4()),
            content_object_id=hashlib.sha256(content).hexdigest(),
            display_name="fixture.txt",
            media_type="text/plain",
            size_bytes=len(content),
            encoding="base64",
            data=base64.b64encode(content).decode(),
        )
        harness = self.harness(profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE, artifacts=(artifact,))
        with self.assertRaises(ValueError):
            _BoundFunctionToolModel(**(harness.bound_arguments() | {"artifact_inputs": ()}))
        result = harness.invoke()
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(harness.requests()[0]["input"][1], artifact)
        intent = harness.events.list_events_by_type(
            event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,)
        )
        self.assertEqual(len(intent), 1)
        self.assertEqual(
            intent[0].payload["request_schema_id"], "model.infer.request.contextual_tools.v1"
        )
        self.assertNotIn(artifact["data"], repr(harness.events.list_events()))

    def test_elapsed_deadline_prevents_a_model_move_and_erases_custody(self):
        harness = self.harness()
        harness.now += timedelta(minutes=3)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())
        with self.assertRaises(ToolCustodyError):
            harness.custody.transcript_handle()

    def test_replacing_only_the_prepared_handler_cannot_bypass_mounted_evidence(self):
        harness = self.harness()

        def substituted(request, context):
            self.fail("A substituted model handler must never execute.")

        harness.bound.prepared = replace(
            harness.prepared_model,
            handler=replace(harness.prepared_model.handler, handler=substituted),
        )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(harness.requests(), [])
        self.assertEqual(harness.store.list_moves_for_run(harness.run.id), ())

    def test_uncertain_membrane_return_cannot_be_recorded_as_known_failure(self):
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
            SequentialMoveOutcomeUnknown,
        )
        from branespace.app.services.agents.tools.execution import (
            model as function_tool_model_execution,
        )

        harness = self.harness()
        invoke = function_tool_model_execution._invoke_provider_handler_membrane

        def lost_return(**values):
            invoke(**values)
            raise RuntimeError("lost private response")

        with (
            patch.object(
                function_tool_model_execution,
                "_invoke_provider_handler_membrane",
                side_effect=lost_return,
            ),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertIs(harness.store.list_moves_for_run(harness.run.id)[0].state, MoveState.RUNNING)

    def test_a_copied_tool_move_cannot_borrow_another_moves_settlement(self):
        harness = self.harness()
        harness.execute_proposed_tool()
        settled = harness.store.list_moves_for_run(harness.run.id)[-1]
        duplicate = harness.runtime.create_move(
            run_id=harness.run.id,
            move_type=settled.move_type,
            payload=settled.payload,
            actor_id="local.node.operator",
        )
        for state in (MoveState.RUNNING, MoveState.COMPLETED):
            harness.runtime.transition_move(
                move_id=duplicate.id, state=state, actor_id="local.node.operator"
            )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            harness.invoke()
        self.assertEqual(len(harness.requests()), 1)
        self.assertEqual(len(harness.store.list_moves_for_run(harness.run.id)), 3)


class OptionalAttachmentModelMoveTests(unittest.TestCase):
    def test_same_optional_profile_keeps_exact_model_contract_with_zero_or_one_artifact(self):
        artifact = {
            "type": "artifact",
            "artifact_id": str(uuid4()),
            "artifact_version_id": str(uuid4()),
            "content_object_id": hashlib.sha256(b"x").hexdigest(),
            "display_name": "context.txt",
            "media_type": "text/plain",
            "size_bytes": 1,
            "encoding": "base64",
            "data": "eA==",
        }
        for artifacts in ((), (artifact,)):
            with self.subTest(attachments=len(artifacts)):
                harness = fixture.FunctionToolModelMoveTests()
                try:
                    harness.setUp(
                        profile=OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE, artifacts=artifacts
                    )
                    harness.invoke()
                    requests = harness.requests()
                    self.assertEqual(len(requests), 1)
                    self.assertEqual(requests[0]["schema_version"], 2)
                    self.assertEqual(
                        requests[0]["input"][0], {"type": "text", "text": fixture.PRIVATE_INPUT}
                    )
                    self.assertEqual(requests[0]["input"][1:], list(artifacts))
                    self.assertEqual(harness.scope.schema_id, OPTIONAL_CONTEXT_MODEL_TOOLS_SCOPE_ID)
                    self.assertIs(
                        harness.store.list_moves_for_run(harness.run.id)[0].state,
                        MoveState.COMPLETED,
                    )
                finally:
                    harness.doCleanups()
