"""The onboarded Basic engine, compactor and Ollama adapter run together."""

import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from branespace.app.server.features.agents.agent_runs.composition import (
    AppAgentRunCommand,
    AppAgentRunModelAuthorityEndpoint,
)
from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.kernel.domain.model_context.persistence import CONTEXT_GENERATION_PUBLISHED
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.agents.sequential.selected_runtime import (
    SelectedStandardAgentFixture,
    _ExecutionModel,
)


class BasicConversationFixture(SelectedStandardAgentFixture):
    def run_conversation(
        self, *, summary_stop_reason="stop", context_window=32768, outputs=None, prompt="Hello."
    ):
        model = _ExecutionModel()
        self.prepare_case(model=model)
        model.server.basic_inference = True
        model.server.summary_stop_reason = summary_stop_reason
        model.server.context_window_tokens = context_window
        document = self.basic.document
        endpoint = AppAgentRunModelAuthorityEndpoint(
            app_home=self.home,
            plugin_source_roots=self.roots,
            runtime_snapshot=self.mounted,
            storage_provider=self.provider,
        )
        selection = dict(
            agent_provider_id=document.agent_provider_id,
            expected_agent_provider_plugin_id=document.agent_provider_plugin_id,
            model_provider_id=document.model_provider_id,
            expected_model_provider_plugin_id=document.model_provider_plugin_id,
            model_id=document.model_id,
            execution_profile="agent.run.single_move.conversation_history.model_only.v1",
            preset_id=self.basic.preset_id,
            expected_preset_revision=self.basic.revision,
        )
        review = endpoint.inspect(**selection)
        digest = next(
            item.authority_scope_digest
            for item in review.required_grants
            if item.kind == "context_compaction"
        )
        self.assertTrue(
            endpoint.grant(**selection, expected_compaction_scope_digest=digest).conjunction_active
        )
        conversation = self.service.create_session(
            command_origin="local.http",
            authority_scope=self.authority,
            idempotency_key=str(uuid4()),
        ).session
        worker = AgentSessionWorker(
            service=self.service,
            command=AppAgentRunCommand(
                storage_provider=self.provider,
                app_home=self.home,
                plugin_source_roots=self.roots,
                runtime_loading_result=self.mounted.loading_result,
            ),
            authority_scope=self.authority,
            generation_id=self.generation,
            poll_seconds=0.01,
        )
        if outputs is None:
            outputs = ("Long prior answer. " * 2000, "Continuation.")

        async def exercise():
            await worker.start()
            turns = []
            try:
                for index, output in enumerate(outputs):
                    model.server.response_text = output
                    accepted = await asyncio.to_thread(
                        self.service.submit_turn,
                        session_id=conversation.session_id,
                        preset_id=self.basic.preset_id,
                        preset_revision=self.basic.revision,
                        model_id=None,
                        text_blocks=(prompt,),
                        command_origin="local.http",
                        authority_scope=self.authority,
                        idempotency_key=str(uuid4()),
                    )
                    worker.wake()
                    async with asyncio.timeout(40):
                        while True:
                            turn = await asyncio.to_thread(
                                self.service.get_turn,
                                session_id=conversation.session_id,
                                turn_id=accepted.turn.turn_id,
                            )
                            if turn.state in {"completed", "failed", "cancelled"}:
                                break
                            await asyncio.sleep(0.05)
                    if index == 0 or summary_stop_reason == "stop":
                        self.assertEqual(
                            turn.state,
                            "completed",
                            (turn.reason_code, model.server.summary_calls, model.server.calls),
                        )
                        self.assertEqual(turn.output_text_blocks, (output,))
                    turns.append(turn)
            finally:
                await worker.stop()
            return turns

        turns = asyncio.run(exercise())
        original = self.service.get_turn(
            session_id=conversation.session_id, turn_id=turns[0].turn_id
        )
        self.assertEqual(original.output_text_blocks, (outputs[0],))
        return model, turns


class FirstPartyBasicContextTests(BasicConversationFixture, unittest.TestCase):
    reopen = native.SQLiteConversationStorageTests.reopen

    def setUp(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()

    def test_onboarded_basic_compacts_without_changing_original_messages(self):
        model, turns = self.run_conversation()
        self.assertGreater(model.server.summary_calls, 0)
        self.assertEqual(turns[-1].context_compaction["progress"]["phase"], "completed")

    def test_onboarded_small_model_leaves_input_room_before_first_turn(self):
        model, turns = self.run_conversation(context_window=2048, outputs=("Hello.",))
        self.assertEqual(model.server.summary_calls, 0)
        self.assertEqual(turns[0].state, "completed")

    def test_incomplete_summary_is_not_published_or_retried(self):
        model, turns = self.run_conversation(summary_stop_reason="length")
        self.assertEqual(model.server.summary_calls, 1)
        self.assertEqual(turns[-1].state, "failed")
        self.assertEqual(turns[-1].context_compaction["progress"]["phase"], "failed")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            published = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
        self.assertEqual(len(published), 1, "only the first turn may publish a generation")


class OracleBasicReplyTests(BasicConversationFixture, OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.provider = OracleRestoreFixture.provider(self)

    def test_direct_greeting_publishes_one_reply_without_a_queued_input(self):
        model, turns = self.run_conversation(prompt="hi", outputs=("Hello!",))
        self.assertIsNotNone(turns[0].output_message_id)
        self.assertEqual(model.server.calls, ["/api/generate"])
