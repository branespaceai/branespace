from __future__ import annotations

import unittest

from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    _create_qwen_sequential_preset,
    managed_session_service,
)


def _bound_preset(service, *, display_name, tools_profile=False):
    return create_sequential_agent_run_composition_preset_v5(
        home=service.app_home,
        display_name=display_name,
        agent_provider_id="ai.example.agent.sequential_trusted_host",
        agent_provider_plugin_id="ai.example.agent",
        model_provider_id="ai.example.model.default",
        model_provider_plugin_id="ai.example.model",
        model_id="example-model",
        memory_mode="bound",
        memory_plugin_id="ai.example.memory",
        memory_recall_provider_id="ai.example.memory.recall",
        memory_observe_provider_id="ai.example.memory.observe",
        memory_scope_id="default",
        computer_selection_id=TEST_COMPUTER_SELECTION_ID,
        image_generation_provider_id="ai.example.model.image" if tools_profile else None,
        image_generation_provider_plugin_id="ai.example.model" if tools_profile else None,
        image_generation_model_id="example-model" if tools_profile else None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
        command_origin="local.cli",
    ).preset


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_model_only_archive_blocks_new_turns_but_preserves_receipts(self) -> None:
        self._assert_archive_admission_and_receipt(sequential=False)

    def test_sequential_archive_blocks_new_turns_but_preserves_receipts(self) -> None:
        self._assert_archive_admission_and_receipt(sequential=True)

    def _assert_archive_admission_and_receipt(self, *, sequential):
        with managed_session_service() as (service, preset_id, preset_revision):
            command = dict(command_origin="local.cli", authority_scope=AUTHORITY_SCOPE)
            created = service.create_session(idempotency_key="archive-create", **command)
            session_id = created.session.session_id
            arguments = dict(
                session_id=session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Accepted before archive",),
                idempotency_key="archive-first",
                **command,
            )
            if sequential:
                preset = _create_qwen_sequential_preset(service)
                arguments.update(
                    sequential_preset_id=preset.preset_id,
                    sequential_preset_revision=preset.revision,
                )
            accepted = service.submit_turn(**arguments)
            self.assertFalse(accepted.duplicate)
            self.assertEqual(accepted.turn.state, "queued")

            def snapshot():
                summaries = service.list_sessions(include_archived=True)
                with (
                    service._execution.provider.session(readonly=True) as storage,
                    storage.read_snapshot(),
                ):
                    events = tuple(storage.events.list_events())
                    turns = storage.turns.list_for_conversation(
                        conversation_id=session_id,
                        limit=100,
                    )
                objects = tuple(
                    sorted(
                        (str(path.relative_to(service.app_home)), path.read_bytes())
                        for path in (service.app_home / "objects").rglob("*")
                        if path.is_file()
                    )
                )
                return summaries, events, turns, objects

            before_archive = snapshot()
            archived = service.archive_session(
                session_id=session_id,
                idempotency_key="archive",
                **command,
            )
            self.assertFalse(archived.duplicate)
            self.assertTrue(archived.session.archived)
            archived_state = snapshot()
            self.assertEqual(archived_state[2:], before_archive[2:])
            self.assertEqual(archived_state[2][0].state, AgentSessionTurnState.QUEUED)
            replay = service.submit_turn(**arguments)
            self.assertTrue(replay.duplicate)
            self.assertEqual(replay.turn.turn_id, accepted.turn.turn_id)
            self.assertEqual(replay.turn.state, "queued")
            self.assertEqual(snapshot(), archived_state)

            cancelled = service.cancel_turn(
                session_id=session_id,
                turn_id=accepted.turn.turn_id,
                idempotency_key="archive-cancel",
                **command,
            )
            self.assertEqual(cancelled.turn.state, "cancelled")
            before_refusals = snapshot()
            replay = service.submit_turn(**arguments)
            self.assertTrue(replay.duplicate)
            self.assertEqual(replay.turn.turn_id, accepted.turn.turn_id)
            self.assertEqual(replay.turn.state, "cancelled")
            self.assertEqual(snapshot(), before_refusals)
            with self.assertRaisesRegex(AgentSessionConflict, "idempotency key"):
                service.submit_turn(**dict(arguments, text_blocks=("Conflicting request",)))
            self.assertEqual(snapshot(), before_refusals)
            fresh = dict(arguments, idempotency_key="archive-fresh", text_blocks=("New content",))
            with self.assertRaisesRegex(AgentSessionConflict, "archived sessions"):
                service.submit_turn(**fresh)
            self.assertEqual(snapshot(), before_refusals)
            self.assertTrue(before_refusals[0][0].archived)

            restored = service.restore_session(
                session_id=session_id,
                idempotency_key="archive-restore",
                **command,
            )
            self.assertFalse(restored.session.archived)
            following = service.submit_turn(**fresh)
            self.assertFalse(following.duplicate)
            self.assertNotEqual(following.turn.turn_id, accepted.turn.turn_id)
            self.assertEqual(following.turn.state, "queued")


if __name__ == "__main__":
    unittest.main()
