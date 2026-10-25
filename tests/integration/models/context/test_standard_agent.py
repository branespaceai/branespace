"""Onboarding's standard Agent uses the first-party compactor and Ollama wire path."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.context.history import materialize_turn_history
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import (
    SelectedStandardAgentFixture,
    _ExecutionModel,
)


class StandardAgentContextTests(SelectedStandardAgentFixture, unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.sqlite.substrate.statistics.repository import (
            SQLiteNativeStatsRepository,
        )

        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        self.statistics = SQLiteNativeStatsRepository(self.path)

    reopen = native.SQLiteConversationStorageTests.reopen

    def test_completed_computer_result_has_canonical_context_lineage(self):
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecisionValue,
        )
        from branespace.kernel.domain.model_context.persistence import CONTEXT_TOOL_SOURCE_RECORDED

        result, _, _ = self.execute_standard(
            computer_decision=SequentialRunApprovalDecisionValue.APPROVE
        )
        self.assertEqual(result.state, "succeeded", result)
        self.assertEqual((self.workspace.work / "approval-effect.txt").read_text(), "executed")
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            retained = storage.events.list_events_by_type(
                event_types=(CONTEXT_TOOL_SOURCE_RECORDED,)
            )
            self.assertEqual(len(retained), 1)
            move = storage.runtime.get_move(retained[0].payload["model_call_id"])
            self.assertEqual(move.run_id, result.run_id)
            self.assertEqual(move.state.value, "completed")
            self.assertEqual(move.move_type, "agent.run.computer_execution.v1")

    def test_large_settled_computer_result_is_compacted_without_repeating_effect(self):
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
            SequentialRunApprovalDecisionValue,
        )

        self.computer_command = (
            "printf executed >> approval-effect.txt; "
            "i=0; while [ $i -lt 750 ]; do printf 'Earlier observation. '; i=$((i+1)); done"
        )
        result, _, _ = self.execute_standard(
            computer_decision=SequentialRunApprovalDecisionValue.APPROVE
        )
        self.assertEqual(result.state, "succeeded", result)
        self.assertEqual((self.workspace.work / "approval-effect.txt").read_text(), "executed")
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            summaries = storage.events.list_events_by_type(
                event_types=("kernel.context.summary.requested",)
            )
            self.assertTrue(summaries)
            generations = storage.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            self.assertTrue(any(event.payload["summary_count"] > 0 for event in generations))

    def test_uncertain_context_publication_remains_unknown_at_runner(self):
        self.assert_uncertain_commit("publish")

    def test_uncertain_model_lineage_remains_unknown_at_runner(self):
        self.assert_uncertain_commit("record_model_use")

    def assert_uncertain_commit(self, method):
        from branespace.app.services.models.context.journal import ContextJournal
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        self.prepare_case(model=_ExecutionModel())
        self.compose_commands()
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            source, _ = materialize_turn_history(
                storage, self.claimed, require_personal_scope(storage)
            )
        with patch.object(
            ContextJournal, method, side_effect=TransactionCommitOutcomeUnknownError("fixture")
        ):
            result = self.runner.invoke(
                claimed=self.claimed,
                goal_text_blocks=("Hello.",),
                artifact_blocks=(),
                conversation_history=source,
                workspace=self.workspace,
                activity_sink=lambda *args: None,
            )
        self.assertTrue(result.outcome_unknown, result)

    def invoke_turn(self, progress):
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            source, _ = materialize_turn_history(
                storage, self.claimed, require_personal_scope(storage)
            )
        result = self.runner.invoke(
            claimed=self.claimed,
            goal_text_blocks=("Hello.",),
            artifact_blocks=(),
            conversation_history=source,
            workspace=self.workspace,
            activity_sink=lambda kind, value: progress.append((kind, value)),
        )
        self.assertEqual(result.state, "succeeded", result)
        return self.service.complete_sequential_turn(
            claimed=self.claimed,
            generation_id=self.generation,
            response_payload=result.response_payload,
            agent_run_invocation_id=result.agent_run_invocation_id,
        )

    def test_onboarded_agent_compacts_next_turn_and_restores_progress(self):
        model = _ExecutionModel()
        self.prepare_case(model=model)
        self.compose_commands()
        model.server.response_text = "Long prior answer. " * 1200
        progress = []
        first = self.invoke_turn(progress)
        self.service.submit_turn(
            session_id=first.conversation_id,
            preset_id=self.basic.preset_id,
            preset_revision=self.basic.revision,
            sequential_preset_id=self.standard.preset_id,
            sequential_preset_revision=self.standard.revision,
            model_id=None,
            text_blocks=("Hello.",),
            command_origin="local.http",
            authority_scope=self.authority,
            idempotency_key=str(uuid4()),
            web_presenter_session_id=self.presenter.presenter_session_id,
            web_presenter_preacceptance=self.require_presenter,
            run_defaults={
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "response_operators": None,
            },
        )
        self.claimed = self.service.claim_next_turn(generation_id=self.generation)
        self.workspace = AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=self.claimed.turn_id, attachments=()
        )
        model.server.response_text = "Continuation."
        second = self.invoke_turn(progress)
        self.assertGreaterEqual(model.server.summary_calls, 1)
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            published = storage.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            used = storage.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
            self.assertEqual([event.payload["summary_count"] for event in published], [0, 1])
            self.assertEqual(len(used), 2)
        self.assertIn(
            "compacting",
            [value["phase"] for kind, value in progress if kind == "context_compaction"],
        )
        first_read = self.service.get_turn(session_id=first.conversation_id, turn_id=first.turn_id)
        self.assertEqual(first_read.output_text_blocks, ("Long prior answer. " * 1200,))
        second_read = self.service.get_turn(
            session_id=second.conversation_id, turn_id=second.turn_id
        )
        self.assertEqual(second_read.context_compaction["progress"]["phase"], "completed")
        self.assertIsNotNone(second_read.token_usage)
        self.assertEqual(second_read.token_usage.model_calls, 1 + model.server.summary_calls)
        self.assertNotIn("Remembered conversation facts", str(second_read.context_compaction))
