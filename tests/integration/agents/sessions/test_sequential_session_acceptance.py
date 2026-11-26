from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import ExitStack, closing
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.composition_presets import (
    replace_agent_run_composition_preset,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionConflict,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
    SequentialAgentRunCompositionPresetDocumentV4,
    sequential_preset_snapshot_payload,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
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
    CORE_PLUGIN_SOURCE_ROOT,
    TEST_COMPUTER_SELECTION_ID,
    WEB_PRESENTER_SESSION_ID,
    _create_qwen_sequential_preset,
    configured_service,
)


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_model_only_archive_blocks_new_turns_but_preserves_receipts(self) -> None:
        self._assert_archive_admission_and_receipt(sequential=False)

    def test_sequential_archive_blocks_new_turns_but_preserves_receipts(self) -> None:
        self._assert_archive_admission_and_receipt(sequential=True)

    def _assert_archive_admission_and_receipt(self, *, sequential):
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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

    def test_sequential_completion_publishes_with_optional_v5_tool_bindings(self) -> None:
        for tools_profile in (False, True):
            with self.subTest(tools_profile=tools_profile), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                preset_kwargs = {
                    "home": service.app_home,
                    "display_name": "Sequential publication test",
                    "agent_provider_id": "ai.example.agent.sequential_trusted_host",
                    "agent_provider_plugin_id": "ai.example.agent",
                    "model_provider_id": "ai.example.model.default",
                    "model_provider_plugin_id": "ai.example.model",
                    "model_id": "example-model",
                    "memory_mode": "bound",
                    "memory_plugin_id": "ai.example.memory",
                    "memory_recall_provider_id": "ai.example.memory.recall",
                    "memory_observe_provider_id": "ai.example.memory.observe",
                    "memory_scope_id": "default",
                    "computer_selection_id": TEST_COMPUTER_SELECTION_ID,
                    "command_origin": "local.cli",
                }
                sequential = create_sequential_agent_run_composition_preset_v5(
                    **preset_kwargs,
                    image_generation_provider_id=(
                        "ai.example.model.image" if tools_profile else None
                    ),
                    image_generation_provider_plugin_id=(
                        "ai.example.model" if tools_profile else None
                    ),
                    image_generation_model_id=("example-model" if tools_profile else None),
                    web_search_provider_id=None,
                    web_search_provider_plugin_id=None,
                    web_search_model_id=None,
                ).preset
                created = service.create_session(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-publication-{tools_profile}-create",
                )
                submitted = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda _limits: None,
                    model_id=None,
                    text_blocks=("Publish the proven result.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-publication-{tools_profile}-submit",
                ).turn
                generation_id = new_worker_generation_id()
                claimed = service.claim_next_turn(generation_id=generation_id)
                self.assertIsNotNone(claimed)
                assert claimed is not None
                with closing(connect_database(database_path(service.app_home))) as connection:
                    runtime = SQLiteRuntimeStore(connection)
                    job = runtime.create_job(
                        job_type="test.sequential.publication",
                        payload={},
                    )
                    run = runtime.create_run(job_id=job.id)
                    move = runtime.create_move(
                        run_id=run.id,
                        move_type="agent.test.output",
                        payload={},
                    )
                    connection.commit()
                artifacts = (
                    AgentRunArtifactPublication(
                        generic_artifacts=(),
                        native_image_artifacts=AgentRunNativeImageArtifactDrafts(
                            (
                                AgentRunArtifactDraft(
                                    position=1,
                                    display_name="generated.png",
                                    media_type="image/png",
                                    content=(
                                        b"\x89PNG\r\n\x1a\n" + b"x" * ((2 * 1024 * 1024 + 1) - 8)
                                    ),
                                ),
                            )
                        ),
                    )
                    if tools_profile
                    else None
                )

                with patch(
                    "branespace.app.services.agents.sessions.lifecycle.completion."
                    "_require_proven_sequential_completion"
                ) as proof:
                    completed = service.complete_sequential_turn(
                        claimed=claimed,
                        generation_id=generation_id,
                        response_payload={
                            "schema_id": "agent.run.sequential.response.v1",
                            "schema_version": 1,
                            "job_id": job.id,
                            "run_id": run.id,
                            "move_count": 1,
                            "final_move_id": move.id,
                            "output": [{"type": "text", "text": "Published."}],
                        },
                        agent_run_invocation_id=str(uuid.uuid4()),
                        artifacts=artifacts,
                    )
                reopened = service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
                reopened_content_size = None
                if tools_profile:
                    artifact = reopened.output_artifacts[0]
                    content = service.read_artifact_content(
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                        artifact_version_id=artifact.artifact_version_id,
                    )
                    reopened_content_size = len(content.content)

            proof.assert_called_once()
            self.assertEqual(completed.state, AgentSessionTurnState.COMPLETED)
            self.assertEqual(reopened.state, AgentSessionTurnState.COMPLETED.value)
            self.assertEqual(reopened.output_text_blocks, ("Published.",))
            self.assertEqual(
                claimed.execution_profile,
                AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            )
            self.assertEqual(
                tuple(item.display_name for item in reopened.output_artifacts),
                (("generated.png",) if tools_profile else ()),
            )
            self.assertIsNone(reopened.output_artifacts_error)
            if tools_profile:
                artifact = reopened.output_artifacts[0]
                self.assertEqual(artifact.size_bytes, 2 * 1024 * 1024 + 1)
                self.assertEqual(reopened_content_size, 2 * 1024 * 1024 + 1)

    def test_sequential_completion_maps_commit_and_rollback_uncertainty_exactly(self) -> None:
        for error_type in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                sequential = create_sequential_agent_run_composition_preset_v5(
                    home=service.app_home,
                    display_name="Sequential uncertainty test",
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
                    image_generation_provider_id=None,
                    image_generation_provider_plugin_id=None,
                    image_generation_model_id=None,
                    web_search_provider_id=None,
                    web_search_provider_plugin_id=None,
                    web_search_model_id=None,
                    command_origin="local.cli",
                ).preset
                created = service.create_session(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-unknown-{error_type.__name__}-create",
                )
                submitted = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda _limits: None,
                    model_id=None,
                    text_blocks=("Publish this result.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-unknown-{error_type.__name__}-submit",
                ).turn
                generation_id = new_worker_generation_id()
                claimed = service.claim_next_turn(generation_id=generation_id)
                self.assertIsNotNone(claimed)
                assert claimed is not None

                with service._execution.provider.session(readonly=True) as session:
                    session_type = type(session)
                with (
                    patch(
                        "branespace.app.services.agents.sessions.lifecycle.completion."
                        "_require_proven_sequential_completion"
                    ),
                    patch.object(
                        session_type,
                        "transaction",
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

    def test_retained_v4_sequential_preset_is_rejected_for_a_new_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            document = SequentialAgentRunCompositionPresetDocumentV4(
                display_name="Standard agent with native tools",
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
                computer_resource_reference="00000000-0000-4000-8000-000000000147",
                image_generation_provider_id="ai.example.model.image",
                image_generation_provider_plugin_id="ai.example.model",
                image_generation_model_id="example-model",
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                sequential = SQLiteSequentialAgentRunCompositionPresetStore(connection).create(
                    preset_id="preset_22222222222222222222222222222222",
                    document=document,
                    revision="rev_33333333333333333333333333333333",
                    timestamp="2026-09-05T10:00:00.000Z",
                )
                SQLiteEventStore(connection).append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    actor_id=None,
                    payload=sequential_preset_snapshot_payload(
                        sequential, command_origin="local.cli"
                    ),
                )
                connection.commit()
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="retained-sequential-v4-create",
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "computer selection needs updating",
            ):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda _limits: None,
                    model_id=None,
                    text_blocks=("Use the selected native tools when needed.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="retained-sequential-v4-submit",
                )

    def test_explicit_standard_v5_sequential_preset_is_sealed_for_the_turn(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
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
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                command_origin="local.cli",
            ).preset
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-create",
            )
            submission = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda _limits: None,
                model_id=None,
                text_blocks=("Inspect the input and produce the requested output.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-submit",
            )
            duplicate = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                model_id=None,
                text_blocks=("Inspect the input and produce the requested output.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-submit",
            )
            with self.assertRaises(AgentSessionConflict):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id="00000000-0000-4000-8000-000000000149",
                    model_id=None,
                    text_blocks=("Inspect the input and produce the requested output.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="sequential-submit",
                )

            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            generation_id = new_worker_generation_id()
            claimed = reopened_service.claim_next_turn(generation_id=generation_id)
            assert claimed is not None
            with closing(connect_database(database_path(service.app_home))) as connection:
                accepted_event = SQLiteEventStore(connection).get_event(claimed.accepted_event_id)

        self.assertFalse(submission.duplicate)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, submission.turn.turn_id)
        self.assertEqual(submission.turn.selection.preset_id, sequential.preset_id)
        self.assertIsNotNone(accepted_event)
        assert accepted_event is not None
        self.assertEqual(
            accepted_event.payload["web_presenter_session_id"],
            WEB_PRESENTER_SESSION_ID,
        )
        self.assertEqual(
            claimed.execution_profile,
            AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        )
        self.assertEqual(
            claimed.selection.agent_provider_id,
            "ai.example.agent.sequential_trusted_host",
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_id,
            "ai.example.agent.default",
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_plugin_id,
            "ai.example.agent",
        )
        self.assertEqual(claimed.web_presenter_session_id, WEB_PRESENTER_SESSION_ID)
        self.assertEqual(claimed.selection.preset_revision, sequential.revision)

    def test_sequential_turn_rebinds_companion_agent_to_exact_sequential_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = _create_qwen_sequential_preset(service)
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-companion-rebind-create",
            )

            submission = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda _limits: None,
                model_id="qwen3.8:27b-mxfp8",
                text_blocks=("Use the selected local model.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-companion-rebind-submit",
            )
            duplicate = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                model_id="qwen3.8:27b-mxfp8",
                text_blocks=("Use the selected local model.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-companion-rebind-submit",
            )
            claimed = service.claim_next_turn(generation_id=new_worker_generation_id())

        self.assertFalse(submission.duplicate)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, submission.turn.turn_id)
        self.assertIsNotNone(claimed)
        assert claimed is not None
        self.assertEqual(claimed.selection.preset_id, sequential.preset_id)
        self.assertEqual(claimed.selection.model_provider_id, "ai.example.ollama.local")
        self.assertEqual(claimed.selection.model_provider_plugin_id, "ai.example.ollama")
        self.assertEqual(claimed.selection.model_id, "qwen3.8:27b-mxfp8")
        self.assertEqual(
            claimed.conversation_authority_agent_provider_id,
            "ai.example.agent.default",
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_plugin_id,
            "ai.example.agent",
        )

    def test_sequential_turn_rejects_cross_plugin_companion_agent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = _create_qwen_sequential_preset(
                service,
                agent_provider_plugin_id="ai.example.other-agent",
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-cross-plugin-create",
            )

            with self.assertRaisesRegex(
                AgentSessionConflict,
                "must share one Agent plugin",
            ):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda _limits: None,
                    model_id=None,
                    text_blocks=("Use the selected local model.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="sequential-cross-plugin-submit",
                )

            reopened = service.get_session(session_id=created.session.session_id)

        self.assertEqual(reopened.summary.turn_count, 0)

    def test_sequential_turn_seals_and_deduplicates_explicit_model_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
            sequential = _create_qwen_sequential_preset(service)
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-model-override-create",
            )

            submission = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda _limits: None,
                model_id="qwen3.8:14b",
                text_blocks=("Use the temporary local model.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-model-override-submit",
            )
            duplicate = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                model_id="qwen3.8:14b",
                text_blocks=("Use the temporary local model.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-model-override-submit",
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "idempotency key was already used",
            ):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    model_id="qwen3.8:8b",
                    text_blocks=("Use the temporary local model.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="sequential-model-override-submit",
                )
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

    def test_sequential_turn_rejects_companion_replaced_before_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
            sequential = _create_qwen_sequential_preset(service)
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-companion-race-create",
            )

            def replace_companion_before_acceptance() -> datetime:
                replace_agent_run_composition_preset(
                    home=service.app_home,
                    preset_id=preset_id,
                    expected_revision=preset_revision,
                    display_name="Replaced companion",
                    agent_provider_id="ai.example.agent.replaced",
                    agent_provider_plugin_id="ai.example.agent",
                    model_provider_id="ai.example.model.default",
                    model_provider_plugin_id="ai.example.model",
                    model_id="example-model",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                )
                return datetime(2026, 9, 2, tzinfo=UTC)

            racing_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                clock=replace_companion_before_acceptance,
            )
            resources.callback(racing_service.close)
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "companion run profile changed before turn acceptance",
            ):
                racing_service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda _limits: None,
                    model_id=None,
                    text_blocks=("Use the selected local model.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="sequential-companion-race-submit",
                )

            reopened = service.get_session(session_id=created.session.session_id)

        self.assertEqual(reopened.summary.turn_count, 0)

    def test_web_presenter_binding_is_required_only_for_local_http_sequential_turns(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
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
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
                web_search_provider_id=None,
                web_search_provider_plugin_id=None,
                web_search_model_id=None,
                command_origin="local.cli",
            ).preset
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
