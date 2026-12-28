from __future__ import annotations

import unittest
import uuid
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    WEB_PRESENTER_SESSION_ID,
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


def _create_session_for_turn(
    service, preset_id, preset_revision, sequential, *, key, text_blocks, model_id
):
    command = dict(command_origin=LOCAL_HTTP_COMMAND_ORIGIN, authority_scope=AUTHORITY_SCOPE)
    created = service.create_session(idempotency_key=f"{key}-create", **command)
    return dict(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        sequential_preset_id=sequential.preset_id,
        sequential_preset_revision=sequential.revision,
        web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
        model_id=model_id,
        text_blocks=text_blocks,
        idempotency_key=f"{key}-submit",
        **command,
    )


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

    def test_sequential_completion_maps_commit_and_rollback_uncertainty_exactly(self) -> None:
        for error_type in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                managed_session_service() as (service, preset_id, preset_revision),
            ):
                sequential = _bound_preset(service, display_name="Sequential uncertainty test")
                arguments = _create_session_for_turn(
                    service,
                    preset_id,
                    preset_revision,
                    sequential,
                    key=f"sequential-unknown-{error_type.__name__}",
                    text_blocks=("Publish this result.",),
                    model_id=None,
                )
                submitted = service.submit_turn(
                    **arguments, web_presenter_preacceptance=lambda _limits: None
                ).turn
                generation_id = new_worker_generation_id()
                claimed = service.claim_next_turn(generation_id=generation_id)
                self.assertIsNotNone(claimed)
                assert claimed is not None

                with service._execution.provider.phase_session() as owner:
                    owner_type = type(owner)
                with (
                    patch(
                        "branespace.app.services.agents.sessions.lifecycle.completion."
                        "_require_proven_sequential_completion"
                    ),
                    patch.object(
                        owner_type,
                        "admitted_transaction",
                        side_effect=error_type("injected transaction uncertainty"),
                    ),
                    self.assertRaises(AgentSessionOutcomeUnknown),
                ):
                    service.complete_sequential_turn(
                        claimed=claimed,
                        generation_id=generation_id,
                        response_payload={
                            "schema_id": "agent.run.sequential.response.v1",
                            "schema_version": 1,
                            "job_id": str(uuid.uuid4()),
                            "run_id": str(uuid.uuid4()),
                            "move_count": 1,
                            "final_move_id": str(uuid.uuid4()),
                            "output": [{"type": "text", "text": "Published."}],
                        },
                        agent_run_invocation_id=str(uuid.uuid4()),
                    )

                reopened = service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
                self.assertEqual(reopened.state, AgentSessionTurnState.RUNNING.value)

    def test_sequential_turn_seals_and_deduplicates_explicit_model_override(self) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
            sequential = _create_qwen_sequential_preset(service)
            arguments = _create_session_for_turn(
                service,
                preset_id,
                preset_revision,
                sequential,
                key="sequential-model-override",
                text_blocks=("Use the temporary local model.",),
                model_id="qwen3.8:14b",
            )

            submission = service.submit_turn(
                **arguments, web_presenter_preacceptance=lambda _limits: None
            )
            duplicate = service.submit_turn(**arguments)
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "idempotency key was already used",
            ):
                service.submit_turn(**dict(arguments, model_id="qwen3.8:8b"))
            claimed = service.claim_next_turn(generation_id=new_worker_generation_id())

        self.assertFalse(submission.duplicate)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, submission.turn.turn_id)
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed.selection.preset_id, sequential.preset_id)
        self.assertEqual(claimed.selection.preset_revision, sequential.revision)
        self.assertEqual(claimed.selection.model_provider_id, "ai.example.ollama.local")
        self.assertEqual(claimed.selection.model_provider_plugin_id, "ai.example.ollama")
        self.assertEqual(claimed.selection.model_id, "qwen3.8:14b")
        self.assertEqual(
            claimed.conversation_authority_agent_provider_id,
            "ai.example.agent.default",
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_plugin_id,
            "ai.example.agent",
        )

    def test_web_presenter_binding_is_required_only_for_local_http_sequential_turns(
        self,
    ) -> None:
        with managed_session_service() as (service, preset_id, preset_revision):
            sequential = _bound_preset(service, display_name="Standard agent")
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="presenter-cross-product-create",
            )
            common = {
                "session_id": created.session.session_id,
                "preset_id": preset_id,
                "preset_revision": preset_revision,
                "model_id": None,
                "text_blocks": ("Inspect the input.",),
                "authority_scope": AUTHORITY_SCOPE,
            }

            with self.assertRaisesRegex(
                AgentSessionConflict,
                "presenter session selection is required",
            ):
                service.submit_turn(
                    **common,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    idempotency_key="presenter-missing",
                )
            with self.assertRaisesRegex(AgentSessionConflict, "canonical UUID"):
                service.submit_turn(
                    **common,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id="AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    idempotency_key="presenter-noncanonical",
                )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "only for local HTTP sequential turns",
            ):
                service.submit_turn(
                    **common,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    idempotency_key="presenter-nonsequential",
                )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "only for local HTTP sequential turns",
            ):
                service.submit_turn(
                    **common,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    command_origin="local.cli",
                    idempotency_key="presenter-non-http",
                )
            with self.assertRaisesRegex(
                AgentSessionUnavailable,
                "presenter preacceptance is unavailable",
            ):
                service.submit_turn(
                    **common,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    idempotency_key="presenter-no-preacceptance",
                )
            accepted_after_preacceptance_failure = service.submit_turn(
                **common,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda _limits: None,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                idempotency_key="presenter-no-preacceptance",
            )

            reopened = service.get_session(session_id=created.session.session_id)

        self.assertFalse(accepted_after_preacceptance_failure.duplicate)
        self.assertEqual(reopened.summary.turn_count, 1)
        self.assertEqual(
            reopened.turns[0].turn_id,
            accepted_after_preacceptance_failure.turn.turn_id,
        )


if __name__ == "__main__":
    unittest.main()
