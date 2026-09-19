from __future__ import annotations

import asyncio
import base64
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
    AppAgentSessionEndpoint,
)
from branespace.app.services.agent_run_composition_presets import (
    create_agent_run_composition_preset,
    replace_agent_run_composition_preset,
)
from branespace.app.services.agent_sessions import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.agent_sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agent_sessions.runtime.sequential_runtime import (
    AgentSessionSequentialRunResult,
)
from branespace.app.services.artifacts import import_artifact
from branespace.app.services.artifacts.publication import (
    CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
)
from branespace.app.services.conversations.contracts.identities import (
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.app.services.sequential_agent_run_composition_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    inspect_database,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV4,
)
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunArtifactPublication,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContextualRequest,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
    AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.surfaces.http.features.agents.agent_runs.model_profiles import contracts
from tests.support.agents.runs.session_facts import (
    CanonicalAgentRunResult,
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.connections.sqlite_contention import held_read_snapshot

REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"
AUTHORITY_SCOPE = "test:agent-sessions"
PRESET_ID = "preset_11111111111111111111111111111111"
WEB_PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000148"
TEST_COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + ("c" * 64))


class DurableAgentSessionServiceTests(unittest.TestCase):
    def test_idle_claim_does_not_acquire_a_writer_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            with (
                held_read_snapshot(service.app_home),
                patch("branespace.data_layer.sqlite.database.manager.DATABASE_BUSY_TIMEOUT_MS", 50),
            ):
                self.assertIsNone(service.claim_next_turn(generation_id=new_worker_generation_id()))

    def test_concurrent_queue_prechecks_still_claim_a_turn_only_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service, preset_id=preset_id, preset_revision=preset_revision, suffix="claim-race"
            )
            barrier = threading.Barrier(2)
            original = SQLiteAgentSessionTurnStore.next_queued

            def next_queued(store):
                result = original(store)
                if not store._connection.in_transaction:
                    barrier.wait(timeout=2)
                return result

            with (
                patch.object(SQLiteAgentSessionTurnStore, "next_queued", next_queued),
                ThreadPoolExecutor(max_workers=2) as workers,
            ):
                results = list(
                    workers.map(
                        lambda _: service.claim_next_turn(generation_id=new_worker_generation_id()),
                        range(2),
                    )
                )
            claimed = [result for result in results if result is not None]
            self.assertEqual(len(claimed), 1)
            self.assertEqual(claimed[0].turn_id, submitted.turn_id)
            self.assertEqual(claimed[0].state, AgentSessionTurnState.RUNNING)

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
                    web_presenter_preacceptance=lambda: None,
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
                    "branespace.app.services.agent_sessions.lifecycle.completion."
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
                    web_presenter_preacceptance=lambda: None,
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

                with (
                    patch(
                        "branespace.app.services.agent_sessions.lifecycle.completion."
                        "_require_proven_sequential_completion"
                    ),
                    patch(
                        "branespace.app.services.agent_sessions.lifecycle.completion."
                        "SQLiteUnitOfWork.transaction",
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
                    web_presenter_preacceptance=lambda: None,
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
                web_presenter_preacceptance=lambda: None,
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
                web_presenter_preacceptance=lambda: None,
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
                    web_presenter_preacceptance=lambda: None,
                    model_id=None,
                    text_blocks=("Use the selected local model.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="sequential-cross-plugin-submit",
                )

            reopened = service.get_session(session_id=created.session.session_id)

        self.assertEqual(reopened.summary.turn_count, 0)

    def test_sequential_turn_seals_and_deduplicates_explicit_model_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
                web_presenter_preacceptance=lambda: None,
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
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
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
                    web_presenter_preacceptance=lambda: None,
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
                web_presenter_preacceptance=lambda: None,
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

    def test_ready_schema_is_verified_once_per_service_generation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            configured, _, _ = configured_service(Path(tmpdir))
            service = AgentSessionService(
                app_home=configured.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            with patch(
                "branespace.app.services.agent_sessions.lifecycle.commands.inspect_database",
                wraps=inspect_database,
            ) as inspect:
                service.list_sessions()
                service.list_sessions()

        self.assertEqual(inspect.call_count, 1)

    def test_historical_artifact_turn_publishes_reopens_and_reads_exact_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-create",
            )
            with patch(
                "branespace.app.services.agent_sessions.lifecycle.submission."
                "AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE",
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            ):
                submitted = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Create a one-page PDF about John von Neumann.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="artifact-submit",
                ).turn
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            self.assertEqual(
                claimed.execution_profile,
                AGENT_RUN_SINGLE_MOVE_CONVERSATION_ARTIFACTS_MODEL_ONLY_EXECUTION_PROFILE,
            )
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _permissions: None,
            )
            with patch(
                "branespace.app.services.agent_runs.core.bindings."
                "AGENT_RUN_LIVE_SINGLE_MOVE_EXECUTION_PROFILES",
                AGENT_RUN_SUPPORTED_SINGLE_MOVE_EXECUTION_PROFILES,
            ):
                fixture = begin_canonical_agent_run(
                    app_home=service.app_home,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                    agent_provider_id=claimed.selection.agent_provider_id,
                    model_provider_id=claimed.selection.model_provider_id,
                    model_id=claimed.selection.model_id,
                    execution_profile=claimed.execution_profile,
                    request_payload={
                        "schema_version": 1,
                        "goal": [
                            {
                                "type": "text",
                                "text": "Create a one-page PDF about John von Neumann.",
                            }
                        ],
                    },
                )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            lifecycle = result.lifecycle
            pdf = b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n%%EOF\n"
            service.complete_turn(
                claimed=claimed,
                generation_id=generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": lifecycle.job_id,
                    "run_id": lifecycle.run_id,
                    "move_id": lifecycle.move_id,
                    "output": [
                        {
                            "type": "text",
                            "text": "Created and attached john-von-neumann.pdf.",
                        }
                    ],
                    "artifacts": [
                        {
                            "display_name": "john-von-neumann.pdf",
                            "media_type": "application/pdf",
                            "content_base64": base64.b64encode(pdf).decode("ascii"),
                        }
                    ],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                model_input_message_ids=tuple(message.message_id for message in history.messages),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )

            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            reopened = reopened_service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            self.assertIsNone(reopened.output_artifacts_error)
            self.assertEqual(len(reopened.output_artifacts), 1)
            artifact = reopened.output_artifacts[0]
            content = reopened_service.read_artifact_content(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                artifact_version_id=artifact.artifact_version_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                grouping_relations_before_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,),
                ).fetchone()[0]
            reopened_service.archive_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-archive",
            )
            deletion = reopened_service.delete_archived_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="artifact-delete",
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
            retained_content = LocalObjectStore(root=service.app_home / "objects").get(
                ObjectId(artifact.content_object_id)
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                grouping_relations_after_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type = ?",
                    (CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,),
                ).fetchone()[0]
                artifact_relations_after_delete = connection.execute(
                    "SELECT COUNT(*) FROM relations WHERE relation_type IN (?, ?)",
                    (
                        CORE_ARTIFACT_HAS_VERSION_RELATION_TYPE,
                        CORE_ARTIFACT_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    ),
                ).fetchone()[0]

        self.assertEqual(artifact.display_name, "john-von-neumann.pdf")
        self.assertEqual(artifact.media_type, "application/pdf")
        self.assertEqual(artifact.size_bytes, len(pdf))
        self.assertEqual(content.content, pdf)
        self.assertEqual(grouping_relations_before_delete, 1)
        self.assertFalse(deletion.content_cleanup_pending)
        self.assertEqual(grouping_relations_after_delete, 0)
        self.assertEqual(artifact_relations_after_delete, 2)
        self.assertEqual(retained_content, pdf)

    def test_contextual_turn_requires_confirmation_and_materializes_exact_local_artifact(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            content = b"exact private attachment bytes"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="evidence.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            foreign = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=b"foreign private attachment bytes",
                display_name="foreign.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            attachment = AgentSessionTurnAttachment(
                position=1,
                artifact_id=imported.artifact_id,
                artifact_version_id=imported.version_id,
                content_object_id=imported.content_object_id,
                display_name=imported.display_name,
                media_type=imported.media_type,
                size_bytes=imported.content_size_bytes,
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-create",
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "confirmation must match the accepted attachments",
            ):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Inspect this evidence.",),
                    attachments=(attachment,),
                    attachment_egress_confirmed=False,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="contextual-unconfirmed",
                )

            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Inspect this evidence.",),
                attachments=(attachment,),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-confirmed",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            request_blocks = service.read_submitted_request_blocks(
                claimed=claimed,
                generation_id=generation_id,
            )
            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            reopened = reopened_service.get_turn(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
            )
            attachment_content = reopened_service.read_artifact_content(
                session_id=created.session.session_id,
                turn_id=submitted.turn.turn_id,
                artifact_version_id=attachment.artifact_version_id,
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=foreign.version_id,
                )
            other = reopened_service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-foreign-session",
            )
            foreign_turn = reopened_service.submit_turn(
                session_id=other.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("A different session turn.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-foreign-turn",
            ).turn
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=foreign_turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )
            with closing(connect_database(database_path(service.app_home))) as connection:
                relations = SQLiteRelationStore(connection)
                input_relations = relations.list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=submitted.turn.turn_id,
                    relation_types=(CORE_CONVERSATION_TURN_INPUT_ARTIFACT_VERSION_RELATION_TYPE,),
                    limit=2,
                )
                self.assertEqual(len(input_relations), 1)
                with connection:
                    connection.execute(
                        """
                        UPDATE relation_participants
                        SET target_id = ?
                        WHERE relation_id = ? AND role = 'artifact_version'
                        """,
                        (
                            foreign.version_id,
                            input_relations[0].id,
                        ),
                    )
            with self.assertRaises(AgentSessionUnavailable) as drifted:
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )
            reopened_service.archive_session(
                session_id=created.session.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-content-archive",
            )
            with self.assertRaises(AgentSessionNotFound):
                reopened_service.read_artifact_content(
                    session_id=created.session.session_id,
                    turn_id=submitted.turn.turn_id,
                    artifact_version_id=attachment.artifact_version_id,
                )

        self.assertEqual(
            claimed.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )
        self.assertTrue(submitted.turn.attachment_egress_confirmed)
        for projected in (submitted.turn.attachments[0], reopened.attachments[0]):
            self.assertEqual(projected.position, attachment.position)
            self.assertEqual(projected.artifact_id, attachment.artifact_id)
            self.assertEqual(projected.artifact_version_id, attachment.artifact_version_id)
            self.assertEqual(projected.content_object_id, attachment.content_object_id)
            self.assertEqual(projected.display_name, attachment.display_name)
            self.assertEqual(projected.media_type, attachment.media_type)
            self.assertEqual(projected.size_bytes, attachment.size_bytes)
        self.assertEqual(request_blocks[0], {"type": "text", "text": "Inspect this evidence."})
        self.assertEqual(request_blocks[1]["type"], "artifact")
        self.assertEqual(request_blocks[1]["artifact_version_id"], imported.version_id)
        self.assertEqual(base64.b64decode(request_blocks[1]["data"]), content)
        self.assertEqual(attachment_content.content, content)
        self.assertEqual(attachment_content.display_name, "evidence.png")
        self.assertEqual(attachment_content.media_type, "image/png")
        self.assertNotIn(content.decode("ascii"), str(drifted.exception))

    def test_session_rename_archive_and_restore_survive_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, _, _ = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-create",
            )
            session_id = created.session.session_id
            renamed = service.rename_session(
                session_id=session_id,
                title="Production investigation",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-rename",
            )
            archived = service.archive_session(
                session_id=session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-archive",
            )

            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            visible = reopened.list_sessions()
            including_archived = reopened.list_sessions(include_archived=True)
            restored = reopened.restore_session(
                session_id=session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="metadata-restore",
            )

        self.assertEqual(renamed.session.title, "Production investigation")
        self.assertEqual(renamed.session.revision, 2)
        self.assertTrue(archived.session.archived)
        self.assertNotIn(session_id, {session.session_id for session in visible})
        self.assertEqual(including_archived[0].title, "Production investigation")
        self.assertTrue(including_archived[0].archived)
        self.assertFalse(restored.session.archived)
        self.assertEqual(restored.session.revision, 4)

    def test_permanent_deletion_requires_archive_and_removes_unshared_message_graph(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            shared_text = "The same local message content"
            session_ids: list[str] = []
            turn_ids: list[str] = []
            content_ids: list[str] = []
            for index in range(2):
                created = service.create_session(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"delete-create-{index}",
                )
                session_id = created.session.session_id
                submitted = service.submit_turn(
                    session_id=session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=(shared_text,),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"delete-submit-{index}",
                ).turn
                if index == 0:
                    with self.assertRaisesRegex(
                        AgentSessionConflict,
                        "must be archived",
                    ):
                        service.delete_archived_session(
                            session_id=session_id,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key="delete-active-rejected",
                        )
                    service.archive_session(
                        session_id=session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-archive-{index}",
                    )
                    with self.assertRaisesRegex(
                        AgentSessionBusy,
                        "active turn",
                    ):
                        service.delete_archived_session(
                            session_id=session_id,
                            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            authority_scope=AUTHORITY_SCOPE,
                            idempotency_key="delete-busy-rejected",
                        )
                    service.cancel_turn(
                        session_id=session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-cancel-{index}",
                    )
                else:
                    service.cancel_turn(
                        session_id=session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-cancel-{index}",
                    )
                    service.archive_session(
                        session_id=session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key=f"delete-archive-{index}",
                    )
                session_ids.append(session_id)
                turn_ids.append(submitted.turn_id)

            with closing(connect_database(database_path(service.app_home))) as connection:
                content_ids = [
                    row["submitted_content_object_id"]
                    for row in connection.execute(
                        "SELECT submitted_content_object_id "
                        "FROM conversation_agent_turns WHERE turn_id IN (?, ?) "
                        "ORDER BY accepted_event_sequence",
                        tuple(turn_ids),
                    ).fetchall()
                ]

            self.assertEqual(content_ids[0], content_ids[1])
            objects = LocalObjectStore(root=service.app_home / "objects")
            content_id = ObjectId(content_ids[0])
            self.assertTrue(objects.exists(content_id))

            first = service.delete_archived_session(
                session_id=session_ids[0],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-first",
            )
            duplicate = service.delete_archived_session(
                session_id=session_ids[0],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-first",
            )
            self.assertTrue(objects.exists(content_id))
            with self.assertRaises(AgentSessionNotFound):
                service.get_session(session_id=session_ids[0])

            second = service.delete_archived_session(
                session_id=session_ids[1],
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-second",
            )

            with closing(connect_database(database_path(service.app_home))) as connection:
                deleted_events = connection.execute(
                    "SELECT COUNT(*) FROM events WHERE event_type = ?",
                    (AGENT_SESSION_DELETED_EVENT_TYPE,),
                ).fetchone()[0]
                remaining_owned_branes = connection.execute(
                    "SELECT COUNT(*) FROM branes WHERE id IN (?, ?, ?, ?)",
                    (*session_ids, *turn_ids),
                ).fetchone()[0]
                pending_cleanup = connection.execute(
                    "SELECT COUNT(*) FROM conversation_agent_session_content_deletions"
                ).fetchone()[0]

            self.assertFalse(first.duplicate)
            self.assertFalse(first.content_cleanup_pending)
            self.assertTrue(duplicate.duplicate)
            self.assertFalse(second.content_cleanup_pending)
            self.assertFalse(objects.exists(content_id))
            self.assertEqual(service.list_sessions(include_archived=True), ())
            self.assertEqual(deleted_events, 2)
            self.assertEqual(remaining_owned_branes, 0)
            self.assertEqual(pending_cleanup, 0)

    def test_permanent_deletion_commits_and_retries_interrupted_content_cleanup(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="delete-cleanup-retry",
            )
            service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-cleanup-cancel",
            )
            service.archive_session(
                session_id=submitted.session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="delete-cleanup-archive",
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                content_id = ObjectId(
                    connection.execute(
                        "SELECT submitted_content_object_id "
                        "FROM conversation_agent_turns WHERE turn_id = ?",
                        (submitted.turn_id,),
                    ).fetchone()[0]
                )
            objects = LocalObjectStore(root=service.app_home / "objects")

            with patch.object(LocalObjectStore, "delete", side_effect=OSError("busy")):
                deleted = service.delete_archived_session(
                    session_id=submitted.session_id,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="delete-cleanup-confirmed",
                )

            self.assertTrue(deleted.content_cleanup_pending)
            self.assertTrue(objects.exists(content_id))
            with self.assertRaises(AgentSessionNotFound):
                service.get_session(session_id=submitted.session_id)

            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            self.assertEqual(reopened.reconcile_pending_content_deletions(), 0)
            self.assertFalse(objects.exists(content_id))

    def test_queued_cancellation_is_terminal_idempotent_and_never_dispatched(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="queued-cancel",
            )
            cancelled = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="queued-cancel-command",
            )
            duplicate = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="queued-cancel-command",
            )
            claimed = service.claim_next_turn(generation_id=new_worker_generation_id())

        self.assertEqual(cancelled.turn.state, AgentSessionTurnState.CANCELLED.value)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, submitted.turn_id)
        self.assertIsNone(claimed)

    def test_restart_marks_cancellation_requested_turn_outcome_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="cancel-restart",
            )
            generation_id = new_worker_generation_id()
            self.assertIsNotNone(service.claim_next_turn(generation_id=generation_id))
            requested = service.cancel_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel-restart-command",
            )
            recovered = service.reconcile_interrupted_turns()
            current = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(
            requested.turn.state,
            AgentSessionTurnState.CANCELLATION_REQUESTED.value,
        )
        self.assertEqual(recovered.outcome_unknown_turn_ids, (submitted.turn_id,))
        self.assertEqual(current.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)

    def test_acceptance_is_idempotent_busy_safe_and_restart_readable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="create-session-1",
            )
            duplicate_session = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="create-session-1",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Keep working after I close the browser.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="submit-turn-1",
            )
            duplicate_turn = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Keep working after I close the browser.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="submit-turn-1",
            )
            with self.assertRaises(AgentSessionBusy):
                service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("A concurrent turn must not overtake it.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="submit-turn-2",
                )

            reopened_service = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            reopened = reopened_service.get_session(session_id=created.session.session_id)
            reopened_claim = reopened_service.claim_next_turn(
                generation_id=new_worker_generation_id()
            )

        self.assertFalse(created.duplicate)
        self.assertTrue(duplicate_session.duplicate)
        self.assertEqual(duplicate_session.session.session_id, created.session.session_id)
        self.assertFalse(submitted.duplicate)
        self.assertTrue(duplicate_turn.duplicate)
        self.assertEqual(duplicate_turn.turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(reopened.summary.turn_count, 1)
        self.assertEqual(reopened.turns[0].state, AgentSessionTurnState.QUEUED.value)
        self.assertIsNotNone(reopened_claim)
        assert reopened_claim is not None
        self.assertEqual(
            reopened_claim.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            reopened.turns[0].submitted_text_blocks,
            ("Keep working after I close the browser.",),
        )

    def test_restart_marks_dispatched_unknown_but_preserves_queued_work(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            first = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="first",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)

            restarted = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            recovered = restarted.reconcile_interrupted_turns()
            view = restarted.get_turn(
                session_id=first.session_id,
                turn_id=first.turn_id,
            )
            second = create_and_submit(
                restarted,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="second",
            )
            queued = restarted.get_turn(
                session_id=second.session_id,
                turn_id=second.turn_id,
            )

        self.assertEqual(recovered.outcome_unknown_turn_ids, (first.turn_id,))
        self.assertEqual(view.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(view.reason_code, "process_generation_lost")
        self.assertEqual(queued.state, AgentSessionTurnState.QUEUED.value)

    def test_completed_legacy_turn_is_eligible_for_new_history_profile(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="legacy-history-create",
            )
            with patch(
                "branespace.app.services.agent_sessions.lifecycle.submission."
                "AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE",
                AGENT_SESSION_EXECUTION_PROFILE,
            ):
                legacy = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=("Legacy question",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key="legacy-history-first",
                )

            self.assertEqual(legacy.turn.state, AgentSessionTurnState.QUEUED.value)
            with closing(connect_database(database_path(service.app_home))) as connection:
                queued_profile = connection.execute(
                    "SELECT execution_profile FROM conversation_agent_turns "
                    "WHERE turn_id = ? AND state = 'queued'",
                    (legacy.turn.turn_id,),
                ).fetchone()["execution_profile"]
            self.assertEqual(queued_profile, AGENT_SESSION_EXECUTION_PROFILE)
            legacy_generation_id = new_worker_generation_id()
            legacy_claimed = service.claim_next_turn(
                generation_id=legacy_generation_id,
            )
            self.assertIsNotNone(legacy_claimed)
            assert legacy_claimed is not None
            self.assertEqual(
                legacy_claimed.execution_profile,
                AGENT_SESSION_EXECUTION_PROFILE,
            )
            with self.assertRaisesRegex(
                AgentSessionConflict,
                "conversation history is unavailable for this execution profile",
            ):
                service.read_bounded_conversation_history(
                    claimed=legacy_claimed,
                    generation_id=legacy_generation_id,
                    authority_revalidator=lambda _connection: None,
                )

            fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{legacy_claimed.turn_id}",
                agent_provider_id=legacy_claimed.selection.agent_provider_id,
                model_provider_id=legacy_claimed.selection.model_provider_id,
                model_id=legacy_claimed.selection.model_id,
                execution_profile=legacy_claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "Legacy question"}],
                },
            )
            result = finish_canonical_agent_run(fixture, outcome="completed")
            lifecycle = result.lifecycle
            completed = service.complete_turn(
                claimed=legacy_claimed,
                generation_id=legacy_generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": lifecycle.job_id,
                    "run_id": lifecycle.run_id,
                    "move_id": lifecycle.move_id,
                    "output": [{"type": "text", "text": "Legacy answer"}],
                },
                agent_run_invocation_id=result.invocation_id,
                model_invocation_terminal_event_id=result.model_terminal_event_id,
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            restarted = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            )
            restarted.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Current question",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="legacy-history-successor",
            )
            successor_generation_id = new_worker_generation_id()
            successor_claimed = restarted.claim_next_turn(
                generation_id=successor_generation_id,
            )
            self.assertIsNotNone(successor_claimed)
            assert successor_claimed is not None
            history = restarted.read_bounded_conversation_history(
                claimed=successor_claimed,
                generation_id=successor_generation_id,
                authority_revalidator=lambda _connection: None,
            )

        self.assertEqual(completed.execution_profile, AGENT_SESSION_EXECUTION_PROFILE)
        self.assertEqual(
            successor_claimed.execution_profile,
            AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
        )
        self.assertEqual(
            tuple((message.role, message.text_blocks) for message in history.messages),
            (
                ("user", ("Legacy question",)),
                ("assistant", ("Legacy answer",)),
            ),
        )


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def test_sequential_worker_records_preparation_failure_as_known(self) -> None:
        self._assert_sequential_preparation_failure(
            reason_code="sequential_run_preparation_unavailable",
            expected_reason="The sequential Agent Run could not be prepared before dispatch.",
            idempotency_suffix="generic",
        )

    def test_sequential_worker_records_memory_vector_space_mismatch_safely(self) -> None:
        self._assert_sequential_preparation_failure(
            reason_code="memory_active_generation_vector_space_mismatch",
            expected_reason=(
                "Memory's active vector generation no longer matches its embedding provider. "
                "Core stopped before dispatch; no model or tool ran, and stored memories "
                "remain unchanged. Select Memory Off or create a profile with a new Memory "
                "scope, then retry."
            ),
            idempotency_suffix="memory-vector-space",
        )

    def _assert_sequential_preparation_failure(
        self,
        *,
        reason_code: str,
        expected_reason: str,
        idempotency_suffix: str,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
                idempotency_key=f"sequential-preparation-failure-create-{idempotency_suffix}",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Prompt with trailing space ",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"sequential-preparation-failure-submit-{idempotency_suffix}",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            sequential_runner = _PreparationUnavailableSequentialRunner(
                reason_code=reason_code,
            )
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("preparation failure remained nonterminal")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 1)
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, reason_code)
        self.assertEqual(reopened.reason, expected_reason)
        self.assertIsNone(reopened.agent_run_invocation_id)
        self.assertIsNone(reopened.job_id)
        self.assertIsNone(reopened.run_id)
        self.assertIsNone(reopened.move_id)

    def test_sequential_worker_reports_a_safe_computer_approval_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
                idempotency_key="sequential-approval-expiry-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Use the computer.",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-approval-expiry-submit",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            sequential_runner = _ExpiredComputerApprovalSequentialRunner()
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail(
                        "approval-expired sequential turn remained nonterminal: "
                        f"state={current.state}, reason={current.reason_code}"
                    )
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 1)
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, "computer_operation_approval_expired")
        self.assertEqual(
            reopened.reason,
            "The approval request expired before this computer operation started, so "
            "that operation did not run. Review the turn activity before deciding "
            "whether to submit a new request.",
        )
        self.assertIsNone(reopened.move_id)

    def test_sequential_worker_does_not_strand_an_unpublishable_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
                idempotency_key="sequential-unpublishable-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Hi",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-unpublishable-submit",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            sequential_runner = _UnpublishableSuccessfulSequentialRunner()
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("unpublishable sequential success remained nonterminal")
                finally:
                    await worker.stop()

            with patch(
                "branespace.app.server.features.agents.agent_sessions.composition._LOGGER.exception"
            ) as logged:
                asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 1)
        logged.assert_called_once()
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, "sequential_turn_publication_failed")
        self.assertIsNone(reopened.agent_run_invocation_id)
        self.assertIsNone(reopened.job_id)
        self.assertIsNone(reopened.run_id)
        self.assertIsNone(reopened.move_id)

    def test_sequential_worker_preserves_transaction_completion_uncertainty(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
                idempotency_key="sequential-uncertain-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Hi",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-uncertain-submit",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            with closing(connect_database(database_path(service.app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                job = runtime.create_job(
                    job_type="test.sequential.uncertain-publication",
                    payload={},
                )
                run = runtime.create_run(job_id=job.id)
                move = runtime.create_move(
                    run_id=run.id,
                    move_type="agent.test.output",
                    payload={},
                )
                connection.commit()
            sequential_runner = _PublishableSuccessfulSequentialRunner(
                job_id=job.id,
                run_id=run.id,
                move_id=move.id,
            )
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.OUTCOME_UNKNOWN.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("uncertain sequential completion remained nonterminal")
                finally:
                    await worker.stop()

            with (
                patch.object(
                    service,
                    "complete_sequential_turn",
                    side_effect=AgentSessionOutcomeUnknown("injected transaction uncertainty"),
                ),
                patch(
                    "branespace.app.server.features.agents.agent_sessions.composition._LOGGER.exception"
                ) as logged,
            ):
                asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 1)
        logged.assert_called_once()
        self.assertEqual(reopened.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(reopened.reason_code, "sequential_turn_completion_uncertain")
        self.assertEqual(
            reopened.agent_run_invocation_id,
            sequential_runner.invocation_id,
        )
        self.assertEqual(reopened.job_id, sequential_runner.job_id)
        self.assertEqual(reopened.run_id, sequential_runner.run_id)
        self.assertEqual(reopened.move_id, sequential_runner.move_id)

    def test_sequential_worker_fails_known_publication_unavailability_without_output(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
                idempotency_key="sequential-publication-unavailable-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Hi",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-publication-unavailable-submit",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            with closing(connect_database(database_path(service.app_home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                job = runtime.create_job(
                    job_type="test.sequential.known-publication-failure",
                    payload={},
                )
                run = runtime.create_run(job_id=job.id)
                move = runtime.create_move(
                    run_id=run.id,
                    move_type="agent.test.output",
                    payload={},
                )
                connection.commit()
            sequential_runner = _PublishableSuccessfulSequentialRunner(
                job_id=job.id,
                run_id=run.id,
                move_id=move.id,
            )
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("known sequential publication failure remained nonterminal")
                finally:
                    await worker.stop()

            with (
                patch.object(
                    service,
                    "complete_sequential_turn",
                    side_effect=AgentSessionUnavailable("injected known publication failure"),
                ),
                patch(
                    "branespace.app.server.features.agents.agent_sessions.composition._LOGGER.exception"
                ) as logged,
            ):
                asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                output_relations = SQLiteRelationStore(
                    connection
                ).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=submitted.turn_id,
                    relation_types=(
                        CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
                        CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
                    ),
                    limit=10,
                )

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(sequential_runner.invocation_count, 1)
        logged.assert_called_once()
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, "sequential_turn_publication_failed")
        self.assertIsNone(reopened.agent_run_invocation_id)
        self.assertIsNone(reopened.job_id)
        self.assertIsNone(reopened.run_id)
        self.assertIsNone(reopened.move_id)
        self.assertIsNone(reopened.output_message_id)
        self.assertEqual(reopened.output_artifacts, ())
        self.assertEqual(output_relations, ())

    def test_sequential_worker_rejects_shared_artifact_collisions_and_count_as_known(self) -> None:
        for conflict_kind in ("duplicate_name", "combined_count"):
            with self.subTest(conflict_kind=conflict_kind), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                sequential = create_sequential_agent_run_composition_preset_v5(
                    home=service.app_home,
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
                    computer_selection_id=TEST_COMPUTER_SELECTION_ID,
                    image_generation_provider_id="ai.example.model.image",
                    image_generation_provider_plugin_id="ai.example.model",
                    image_generation_model_id="example-model",
                    web_search_provider_id=None,
                    web_search_provider_plugin_id=None,
                    web_search_model_id=None,
                    command_origin="local.cli",
                ).preset
                created = service.create_session(
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-artifact-{conflict_kind}-create",
                )
                submitted = service.submit_turn(
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    sequential_preset_id=sequential.preset_id,
                    sequential_preset_revision=sequential.revision,
                    web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                    web_presenter_preacceptance=lambda: None,
                    model_id=None,
                    text_blocks=("Create bounded artifacts.",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"sequential-artifact-{conflict_kind}-submit",
                ).turn
                one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
                with closing(connect_database(database_path(service.app_home))) as connection:
                    runtime = SQLiteRuntimeStore(connection)
                    artifact_job = runtime.create_job(
                        job_type="test.sequential.artifact_output",
                        payload={},
                    )
                    artifact_run = runtime.create_run(job_id=artifact_job.id)
                    artifact_move = runtime.create_move(
                        run_id=artifact_run.id,
                        move_type="agent.test.output",
                        payload={},
                    )
                    connection.commit()
                sequential_runner = _ConflictingArtifactSuccessfulSequentialRunner(
                    conflict_kind=conflict_kind,
                    job_id=artifact_job.id,
                    run_id=artifact_run.id,
                    move_id=artifact_move.id,
                )
                worker = AgentSessionWorker(
                    service=service,
                    command=one_move,
                    sequential_runner=sequential_runner,
                    authority_scope=AUTHORITY_SCOPE,
                    generation_id=new_worker_generation_id(),
                    poll_seconds=0.01,
                )

                async def exercise(
                    current_worker: AgentSessionWorker,
                    current_service: AgentSessionService,
                    current_submitted: AgentSessionTurnRecord,
                ) -> None:
                    await current_worker.start()
                    try:
                        for _ in range(200):
                            current = current_service.get_turn(
                                session_id=current_submitted.session_id,
                                turn_id=current_submitted.turn_id,
                            )
                            if current.state == AgentSessionTurnState.FAILED.value:
                                return
                            await asyncio.sleep(0.01)
                        self.fail("invalid shared artifact output remained nonterminal")
                    finally:
                        await current_worker.stop()

                with patch(
                    "branespace.app.server.features.agents.agent_sessions.composition._LOGGER.exception"
                ) as logged:
                    asyncio.run(exercise(worker, service, submitted))
                reopened = service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
                with closing(connect_database(database_path(service.app_home))) as connection:
                    artifact_relations = SQLiteRelationStore(
                        connection
                    ).list_relations_for_target_by_types(
                        target_type="brane",
                        target_id=submitted.turn_id,
                        relation_types=(
                            CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
                        ),
                        limit=10,
                    )

            self.assertEqual(one_move.invocation_count, 0)
            self.assertEqual(sequential_runner.invocation_count, 1)
            logged.assert_called_once()
            self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
            self.assertEqual(reopened.reason_code, "sequential_artifact_output_invalid")
            self.assertEqual(
                reopened.reason,
                "The sequential Agent Run completed, but its artifact output "
                "could not be safely published.",
            )
            self.assertEqual(
                reopened.agent_run_invocation_id,
                sequential_runner.invocation_id,
            )
            self.assertEqual(reopened.job_id, sequential_runner.job_id)
            self.assertEqual(reopened.run_id, sequential_runner.run_id)
            self.assertEqual(reopened.move_id, sequential_runner.move_id)
            self.assertIsNone(reopened.output_message_id)
            self.assertEqual(reopened.output_artifacts, ())
            self.assertEqual(artifact_relations, ())

    def test_sequential_worker_materializes_attachments_without_using_one_move_dispatch(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            sequential = create_sequential_agent_run_composition_preset_v5(
                home=service.app_home,
                display_name="Standard agent",
                agent_provider_id="ai.example.agent.default",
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
            content = b"exact accepted image bytes"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="photograph.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-worker-create",
            )
            prior = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Prior request",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-worker-prior",
            ).turn
            prior_generation_id = new_worker_generation_id()
            prior_claimed = service.claim_next_turn(
                generation_id=prior_generation_id,
            )
            self.assertIsNotNone(prior_claimed)
            assert prior_claimed is not None
            prior_history = service.read_bounded_conversation_history(
                claimed=prior_claimed,
                generation_id=prior_generation_id,
                authority_revalidator=lambda _grants: None,
            )
            prior_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{prior.turn_id}",
                agent_provider_id=prior_claimed.selection.agent_provider_id,
                model_provider_id=prior_claimed.selection.model_provider_id,
                model_id=prior_claimed.selection.model_id,
                execution_profile=prior_claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "Prior request"}],
                },
            )
            prior_result = finish_canonical_agent_run(
                prior_fixture,
                outcome="completed",
            )
            service.complete_turn(
                claimed=prior_claimed,
                generation_id=prior_generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": prior_result.lifecycle.job_id,
                    "run_id": prior_result.lifecycle.run_id,
                    "move_id": prior_result.lifecycle.move_id,
                    "output": [{"type": "text", "text": "Prior answer"}],
                },
                agent_run_invocation_id=prior_result.invocation_id,
                model_invocation_terminal_event_id=prior_result.model_terminal_event_id,
                model_input_message_ids=tuple(
                    message.message_id for message in prior_history.messages
                ),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                sequential_preset_id=sequential.preset_id,
                sequential_preset_revision=sequential.revision,
                web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
                web_presenter_preacceptance=lambda: None,
                model_id=None,
                text_blocks=("Thanks.",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=imported.artifact_id,
                        artifact_version_id=imported.version_id,
                        content_object_id=imported.content_object_id,
                        display_name=imported.display_name,
                        media_type=imported.media_type,
                        size_bytes=imported.content_size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="sequential-worker-submit",
            ).turn
            one_move = _SuccessfulAgentRunCommand(app_home=service.app_home)
            sequential_runner = _RecordingSequentialRunner()
            worker = AgentSessionWorker(
                service=service,
                command=one_move,
                sequential_runner=sequential_runner,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("sequential turn did not reach its known terminal state")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            self.assertEqual(len(sequential_runner.calls), 1, reopened)
            call = sequential_runner.calls[0]
            goal = call["goal_text_blocks"]
            history = call["conversation_history"]
            workspace = call["workspace"]
            materialized_content = (workspace.inputs / "01-photograph.png").read_bytes()

        self.assertEqual(one_move.invocation_count, 0)
        self.assertEqual(reopened.reason_code, "test_sequential_stop")
        self.assertEqual(
            tuple((message.role, message.text_blocks) for message in history.messages),
            (("user", ("Prior request",)), ("assistant", ("Prior answer",))),
        )
        self.assertEqual(
            goal,
            ("Thanks.",),
        )
        self.assertNotIn(repr(content), repr(goal))
        self.assertEqual(materialized_content, content)

    def test_worker_selects_prior_completed_pairs_and_records_exact_input_lineage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-create",
            )
            prior_attachment_content = b"historical attachment must stay excluded"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=prior_attachment_content,
                display_name="prior.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            first = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("First question",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=imported.artifact_id,
                        artifact_version_id=imported.version_id,
                        content_object_id=imported.content_object_id,
                        display_name=imported.display_name,
                        media_type=imported.media_type,
                        size_bytes=imported.content_size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-first",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def wait_for_state(turn_id: str, expected: str) -> None:
                current = None
                for _ in range(200):
                    current = service.get_turn(
                        session_id=created.session.session_id,
                        turn_id=turn_id,
                    )
                    if current.state == expected:
                        return
                    await asyncio.sleep(0.01)
                self.fail(
                    f"turn {turn_id} did not reach {expected}; "
                    f"state={getattr(current, 'state', None)}, "
                    f"reason={getattr(current, 'reason_code', None)}"
                )

            async def exercise() -> str:
                await worker.start()
                try:
                    await wait_for_state(
                        first.turn.turn_id,
                        AgentSessionTurnState.COMPLETED.value,
                    )
                    second = await asyncio.to_thread(
                        service.submit_turn,
                        session_id=created.session.session_id,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        model_id=None,
                        text_blocks=("Second question",),
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="history-second",
                    )
                    worker.wake()
                    await wait_for_state(
                        second.turn.turn_id,
                        AgentSessionTurnState.COMPLETED.value,
                    )
                    return second.turn.turn_id
                finally:
                    await worker.stop()

            second_turn_id = asyncio.run(exercise())
            with closing(connect_database(database_path(service.app_home))) as connection:
                context_events = SQLiteEventStore(connection).list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                )
                provenance_relation_count = connection.execute(
                    "SELECT COUNT(*) AS count FROM relations WHERE relation_type = ?",
                    (CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                ).fetchone()["count"]

        self.assertEqual(command.invocation_count, 2)
        first_request = AgentRunContextualRequest.from_payload(command.calls[0]["request_payload"])
        self.assertEqual(first_request.text_goals, ("First question",))
        self.assertEqual(len(first_request.payload["attachments"]), 1)
        second_request = AgentRunRequest.from_payload(command.calls[1]["request_payload"])
        self.assertEqual(second_request.text_goals, ("Second question",))
        self.assertNotIn("attachments", second_request.payload)
        self.assertNotIn(imported.version_id, repr(second_request.payload))
        self.assertNotIn(
            base64.b64encode(prior_attachment_content).decode("ascii"),
            repr(second_request.payload),
        )
        self.assertEqual(command.history_sources[0].messages, ())
        second_history = command.history_sources[1]
        self.assertEqual(
            tuple((message.role, message.text_blocks) for message in second_history.messages),
            (
                ("user", ("First question",)),
                ("assistant", ("durable model output",)),
            ),
        )
        self.assertEqual(len(context_events), 2)
        self.assertEqual(context_events[0].payload["selected_pairs"], [])
        self.assertEqual(
            context_events[1].payload["selected_pairs"][0]["turn_id"],
            first.turn.turn_id,
        )
        self.assertEqual(context_events[1].payload["turn_id"], second_turn_id)
        self.assertEqual(provenance_relation_count, 4)

    def test_history_materialization_rejects_competing_pair_and_content_relations(
        self,
    ) -> None:
        corruptions = (
            "submitted_message",
            "generated_message",
            "submitted_content",
            "generated_content",
            "duplicate_submitted_message",
            "duplicate_generated_message",
            "duplicate_submitted_content",
            "duplicate_generated_content",
        )
        for corruption in corruptions:
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                completed, claimed, generation_id = _completed_turn_and_claimed_successor(
                    service,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    suffix=corruption,
                )
                _append_competing_history_relation(
                    service.app_home,
                    completed=completed,
                    corruption=corruption,
                )

                with self.assertRaisesRegex(
                    AgentSessionUnavailable,
                    "conversation history graph has competing relations",
                ):
                    service.read_bounded_conversation_history(
                        claimed=claimed,
                        generation_id=generation_id,
                        authority_revalidator=lambda _connection: None,
                    )

                with closing(connect_database(database_path(service.app_home))) as connection:
                    context_events = SQLiteEventStore(connection).list_events_by_type(
                        event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                    )

                self.assertEqual(
                    tuple(event.payload["turn_id"] for event in context_events),
                    (completed.turn_id,),
                )

    def test_worker_history_excludes_failed_prior_turns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-failed-create",
            )

            async def run_one(command, *, suffix: str, expected_state: str) -> None:
                submitted = await asyncio.to_thread(
                    service.submit_turn,
                    session_id=created.session.session_id,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    model_id=None,
                    text_blocks=(f"{suffix} question",),
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"history-failed-{suffix}",
                )
                worker = AgentSessionWorker(
                    service=service,
                    command=command,
                    authority_scope=AUTHORITY_SCOPE,
                    generation_id=new_worker_generation_id(),
                    poll_seconds=0.01,
                )
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == expected_state:
                            return
                        await asyncio.sleep(0.01)
                    self.fail(f"turn {suffix} did not reach {expected_state}")
                finally:
                    await worker.stop()

            first_command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            failed_command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="provider failed",
            )
            current_command = _SuccessfulAgentRunCommand(app_home=service.app_home)

            async def exercise() -> None:
                await run_one(
                    first_command,
                    suffix="completed",
                    expected_state=AgentSessionTurnState.COMPLETED.value,
                )
                await run_one(
                    failed_command,
                    suffix="failed",
                    expected_state=AgentSessionTurnState.FAILED.value,
                )
                await run_one(
                    current_command,
                    suffix="current",
                    expected_state=AgentSessionTurnState.COMPLETED.value,
                )

            asyncio.run(exercise())

        self.assertEqual(
            tuple(
                (message.role, message.text_blocks)
                for message in current_command.history_sources[0].messages
            ),
            (
                ("user", ("completed question",)),
                ("assistant", ("durable model output",)),
            ),
        )

    def test_oversized_newest_history_pair_fails_before_selection_or_model_custody(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-create",
            )
            first = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("u" * 6_000,),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-first",
            )
            first_generation_id = new_worker_generation_id()
            first_claimed = service.claim_next_turn(generation_id=first_generation_id)
            self.assertIsNotNone(first_claimed)
            assert first_claimed is not None
            first_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{first_claimed.turn_id}",
                agent_provider_id=first_claimed.selection.agent_provider_id,
                model_provider_id=first_claimed.selection.model_provider_id,
                model_id=first_claimed.selection.model_id,
                execution_profile=first_claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "u" * 6_000}],
                },
            )
            first_history = service.read_bounded_conversation_history(
                claimed=first_claimed,
                generation_id=first_generation_id,
                authority_revalidator=lambda _connection: None,
            )
            first_result = finish_canonical_agent_run(
                first_fixture,
                outcome="completed",
            )
            first_lifecycle = first_result.lifecycle
            service.complete_turn(
                claimed=first_claimed,
                generation_id=first_generation_id,
                response_payload={
                    "schema_version": 1,
                    "job_id": first_lifecycle.job_id,
                    "run_id": first_lifecycle.run_id,
                    "move_id": first_lifecycle.move_id,
                    "output": [{"type": "text", "text": "a" * 6_001}],
                },
                agent_run_invocation_id=first_result.invocation_id,
                model_invocation_terminal_event_id=(first_result.model_terminal_event_id),
                model_input_message_ids=tuple(
                    message.message_id for message in first_history.messages
                ),
                agent_run_authority_scope=AUTHORITY_SCOPE,
            )
            current = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("current question",),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="history-hard-limit-current",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        reopened = service.get_turn(
                            session_id=current.turn.session_id,
                            turn_id=current.turn.turn_id,
                        )
                        if reopened.state == AgentSessionTurnState.OUTCOME_UNKNOWN.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("oversized history turn did not fail closed")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=current.turn.session_id,
                turn_id=current.turn.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                events = SQLiteEventStore(connection)
                context_events = events.list_events_by_type(
                    event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
                )
                model_intents = events.list_events_by_type(
                    event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,)
                )
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=current.turn.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(command.history_sources, [])
        self.assertEqual(command.run_results, [])
        self.assertEqual(
            tuple(event.payload["turn_id"] for event in context_events),
            (first.turn.turn_id,),
        )
        self.assertEqual(len(model_intents), 1)
        self.assertEqual(lineage, ())

    def test_worker_dispatches_contextual_profile_with_exact_transient_artifact_bytes(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            content = b"worker contextual attachment"
            imported = import_artifact(
                home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
                content=content,
                display_name="worker.png",
                media_type="image/png",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-worker-create",
            )
            submitted = service.submit_turn(
                session_id=created.session.session_id,
                preset_id=preset_id,
                preset_revision=preset_revision,
                model_id=None,
                text_blocks=("Inspect the exact image.",),
                attachments=(
                    AgentSessionTurnAttachment(
                        position=1,
                        artifact_id=imported.artifact_id,
                        artifact_version_id=imported.version_id,
                        content_object_id=imported.content_object_id,
                        display_name=imported.display_name,
                        media_type=imported.media_type,
                        size_bytes=imported.content_size_bytes,
                    ),
                ),
                attachment_egress_confirmed=True,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="contextual-worker-submit",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.turn.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("contextual durable session worker did not complete")
                finally:
                    await worker.stop()

            asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 1)
        call = command.calls[0]
        self.assertEqual(
            call["execution_profile"],
            AGENT_SESSION_CONVERSATION_HISTORY_CONTEXTUAL_EXECUTION_PROFILE,
        )
        request_payload = call["request_payload"]
        assert isinstance(request_payload, dict)
        validated = AgentRunContextualRequest.from_payload(request_payload)
        self.assertEqual(
            validated.payload["goal"],
            ({"type": "text", "text": "Inspect the exact image."},),
        )
        self.assertEqual(len(validated.payload["attachments"]), 1)
        artifact_block = validated.payload["attachments"][0]
        self.assertEqual(artifact_block["artifact_version_id"], imported.version_id)
        self.assertEqual(base64.b64decode(artifact_block["data"]), content)

    def test_http_thread_wakes_the_process_owned_worker_without_waiting_for_its_poll_interval(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            created = service.create_session(
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="thread-wake-create",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=30.0,
            )
            endpoint = AppAgentSessionEndpoint(service=service, worker=worker)

            async def exercise() -> str:
                await worker.start()
                try:
                    await asyncio.sleep(0.05)
                    submitted = await asyncio.to_thread(
                        endpoint.submit_turn,
                        session_id=created.session.session_id,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        model_id=None,
                        text_blocks=("Wake Core from the HTTP worker thread.",),
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="thread-wake-submit",
                    )
                    for _ in range(100):
                        current = service.get_turn(
                            session_id=created.session.session_id,
                            turn_id=submitted.turn.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return submitted.turn.turn_id
                        await asyncio.sleep(0.01)
                    self.fail("cross-thread wake did not dispatch before the 30s poll")
                finally:
                    await worker.stop()

            turn_id = asyncio.run(exercise())
            completed = service.get_turn(
                session_id=created.session.session_id,
                turn_id=turn_id,
            )

        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(completed.state, AgentSessionTurnState.COMPLETED.value)

    def test_running_cancellation_fences_output_and_settles_after_provider_returns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="running-cancel",
            )
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    started = await asyncio.to_thread(command.started.wait, 1.0)
                    self.assertTrue(started, "provider call did not start")
                    requested = await asyncio.to_thread(
                        service.cancel_turn,
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        authority_scope=AUTHORITY_SCOPE,
                        idempotency_key="running-cancel-command",
                    )
                    self.assertEqual(
                        requested.turn.state,
                        AgentSessionTurnState.CANCELLATION_REQUESTED.value,
                    )
                    command.release.set()
                    for _ in range(100):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.CANCELLED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("running cancellation did not settle")
                finally:
                    command.release.set()
                    await worker.stop()

            asyncio.run(exercise())
            current = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(current.state, AgentSessionTurnState.CANCELLED.value)
        self.assertEqual(current.output_text_blocks, ())
        self.assertIsNone(current.output_message_id)
        self.assertEqual(current.job_id, command.job_id)

    def test_worker_completes_in_background_and_reload_reads_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.COMPLETED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not complete the queued turn.")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_session(session_id=submitted.session_id)

        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(reopened.turns[0].state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(reopened.turns[0].output_text_blocks, ("durable model output",))
        self.assertEqual(reopened.turns[0].job_id, command.job_id)

    def test_activity_sink_failure_does_not_strand_turns_or_stop_the_worker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            first = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="activity-failure-first",
            )
            second = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="activity-failure-second",
            )
            command = _SuccessfulAgentRunCommand(app_home=service.app_home)
            activity_hub = _ThrowingActivityHub()
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                activity_hub=activity_hub,
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(300):
                        states = tuple(
                            service.get_turn(
                                session_id=turn.session_id,
                                turn_id=turn.turn_id,
                            ).state
                            for turn in (first, second)
                        )
                        if states == (
                            AgentSessionTurnState.COMPLETED.value,
                            AgentSessionTurnState.COMPLETED.value,
                        ):
                            return
                        await asyncio.sleep(0.01)
                    self.fail("activity sink failure stranded a durable conversation turn")
                finally:
                    await worker.stop()

            asyncio.run(exercise())

        self.assertEqual(command.invocation_count, 2)
        self.assertGreaterEqual(activity_hub.sink_calls, 4)
        self.assertGreaterEqual(activity_hub.delivery_attempts, 4)

    def test_worker_persists_safe_specific_agent_run_failure_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-known-failure",
            )
            command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="bound_model_failed",
            )
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not persist the known failure")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.reason_code, "bound_model_failed")
        self.assertEqual(
            reopened.reason,
            "The selected model provider failed while processing this request.",
        )
        self.assertEqual(reopened.agent_run_invocation_id, command.invocation_id)
        self.assertEqual(reopened.job_id, command.job_id)
        self.assertEqual(reopened.run_id, command.run_id)
        self.assertEqual(reopened.move_id, command.move_id)
        self.assertEqual(len(lineage), 1)
        self.assertEqual(
            tuple(
                participant.target_id
                for participant in lineage[0].participants
                if participant.role == "model_invocation_event"
            ),
            (command.latest_result.model_terminal_event_id,),
        )

    def test_worker_records_exact_lineage_when_finalization_is_outcome_unknown(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-outcome-unknown-lineage",
            )
            command = _OutcomeUnknownAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.OUTCOME_UNKNOWN.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not preserve the uncertain outcome")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(command.latest_result.idempotency_record.state.value, "in_progress")
        self.assertEqual(reopened.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertIsNone(reopened.output_message_id)
        self.assertEqual(reopened.agent_run_invocation_id, command.invocation_id)
        self.assertEqual(len(lineage), 1)
        self.assertEqual(
            tuple(
                participant.target_id
                for participant in lineage[0].participants
                if participant.role == "model_invocation_event"
            ),
            (command.latest_result.model_terminal_event_id,),
        )

    def test_lineage_rejects_unrelated_valid_agent_run_with_same_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="unrelated-agent-run",
            )
            generation_id = new_worker_generation_id()
            claimed = service.claim_next_turn(generation_id=generation_id)
            self.assertIsNotNone(claimed)
            assert claimed is not None
            exact_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "goal-unrelated-agent-run"}],
                },
            )
            history = service.read_bounded_conversation_history(
                claimed=claimed,
                generation_id=generation_id,
                authority_revalidator=lambda _connection: None,
            )
            unrelated_fixture = begin_canonical_agent_run(
                app_home=service.app_home,
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key=f"agent-session-turn-{uuid.uuid4()}",
                agent_provider_id=claimed.selection.agent_provider_id,
                model_provider_id=claimed.selection.model_provider_id,
                model_id=claimed.selection.model_id,
                execution_profile=claimed.execution_profile,
                request_payload={
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "unrelated run"}],
                },
            )
            unrelated = finish_canonical_agent_run(
                unrelated_fixture,
                outcome="completed",
            )
            finish_canonical_agent_run(exact_fixture, outcome="completed")
            unrelated_lifecycle = unrelated.lifecycle

            with self.assertRaisesRegex(
                AgentSessionConflict,
                "Agent Run dispatch identity is invalid",
            ):
                service.complete_turn(
                    claimed=claimed,
                    generation_id=generation_id,
                    response_payload={
                        "schema_version": 1,
                        "job_id": unrelated_lifecycle.job_id,
                        "run_id": unrelated_lifecycle.run_id,
                        "move_id": unrelated_lifecycle.move_id,
                        "output": [{"type": "text", "text": "unrelated output"}],
                    },
                    agent_run_invocation_id=unrelated.invocation_id,
                    model_invocation_terminal_event_id=(unrelated.model_terminal_event_id),
                    model_input_message_ids=tuple(
                        message.message_id for message in history.messages
                    ),
                    agent_run_authority_scope=AUTHORITY_SCOPE,
                )

            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )
            with closing(connect_database(database_path(service.app_home))) as connection:
                lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                    target_type="brane",
                    target_id=reopened.submitted_message_id,
                    relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                    limit=2,
                )

        self.assertEqual(reopened.state, AgentSessionTurnState.RUNNING.value)
        self.assertIsNone(reopened.output_message_id)
        self.assertEqual(lineage, ())

    def test_lineage_rejects_cross_conversation_message_and_invalid_terminal(
        self,
    ) -> None:
        for corruption in (
            "cross_conversation_message",
            "missing_terminal",
            "malformed_terminal",
        ):
            with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as tmpdir:
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                submitted = create_and_submit(
                    service,
                    preset_id=preset_id,
                    preset_revision=preset_revision,
                    suffix=f"lineage-{corruption}",
                )
                generation_id = new_worker_generation_id()
                claimed = service.claim_next_turn(generation_id=generation_id)
                self.assertIsNotNone(claimed)
                assert claimed is not None
                fixture = begin_canonical_agent_run(
                    app_home=service.app_home,
                    authority_scope=AUTHORITY_SCOPE,
                    idempotency_key=f"agent-session-turn-{claimed.turn_id}",
                    agent_provider_id=claimed.selection.agent_provider_id,
                    model_provider_id=claimed.selection.model_provider_id,
                    model_id=claimed.selection.model_id,
                    execution_profile=claimed.execution_profile,
                    request_payload={
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": f"goal-{corruption}"}],
                    },
                )
                history = service.read_bounded_conversation_history(
                    claimed=claimed,
                    generation_id=generation_id,
                    authority_revalidator=lambda _connection: None,
                )
                result = finish_canonical_agent_run(fixture, outcome="completed")
                terminal_event_id = result.model_terminal_event_id
                model_input_message_ids = tuple(message.message_id for message in history.messages)
                if corruption == "cross_conversation_message":
                    foreign = create_and_submit(
                        service,
                        preset_id=preset_id,
                        preset_revision=preset_revision,
                        suffix="foreign-conversation",
                    )
                    model_input_message_ids = (foreign.submitted_message_id,)
                    expected_error = "does not match durable selection"
                elif corruption == "malformed_terminal":
                    with closing(connect_database(database_path(service.app_home))) as connection:
                        malformed = SQLiteEventStore(connection).append(
                            event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                            actor_id=claimed.selection.agent_provider_plugin_id,
                            source=MODEL_INVOCATION_EVENT_SOURCE,
                            payload={"schema_version": 1},
                        )
                    terminal_event_id = malformed.id
                    expected_error = "terminal fact is malformed"
                else:
                    terminal_event_id = str(uuid.uuid4())
                    expected_error = "terminal fact does not exist"
                lifecycle = result.lifecycle

                with self.assertRaisesRegex(AgentSessionConflict, expected_error):
                    service.complete_turn(
                        claimed=claimed,
                        generation_id=generation_id,
                        response_payload={
                            "schema_version": 1,
                            "job_id": lifecycle.job_id,
                            "run_id": lifecycle.run_id,
                            "move_id": lifecycle.move_id,
                            "output": [{"type": "text", "text": "must not commit"}],
                        },
                        agent_run_invocation_id=result.invocation_id,
                        model_invocation_terminal_event_id=terminal_event_id,
                        model_input_message_ids=model_input_message_ids,
                        agent_run_authority_scope=AUTHORITY_SCOPE,
                    )

                reopened = service.get_turn(
                    session_id=submitted.session_id,
                    turn_id=submitted.turn_id,
                )
                with closing(connect_database(database_path(service.app_home))) as connection:
                    lineage = SQLiteRelationStore(connection).list_relations_for_target_by_types(
                        target_type="brane",
                        target_id=reopened.submitted_message_id,
                        relation_types=(CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,),
                        limit=2,
                    )

                self.assertEqual(reopened.state, AgentSessionTurnState.RUNNING.value)
                self.assertIsNone(reopened.output_message_id)
                self.assertEqual(lineage, ())

    def test_worker_does_not_persist_untrusted_provider_failure_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="worker-untrusted-failure",
            )
            command = _FailedAgentRunCommand(
                app_home=service.app_home,
                reason="provider body contained sensitive upstream content",
            )
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                try:
                    for _ in range(200):
                        current = service.get_turn(
                            session_id=submitted.session_id,
                            turn_id=submitted.turn_id,
                        )
                        if current.state == AgentSessionTurnState.FAILED.value:
                            return
                        await asyncio.sleep(0.01)
                    self.fail("durable session worker did not persist the fallback failure")
                finally:
                    await worker.stop()

            asyncio.run(exercise())
            reopened = service.get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(reopened.reason_code, "agent_run_failed")
        self.assertEqual(reopened.reason, "The Agent Run did not complete successfully.")
        self.assertNotIn("sensitive upstream content", reopened.reason)

    def test_worker_shutdown_waits_for_an_in_flight_provider_call_to_settle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            submitted = create_and_submit(
                service,
                preset_id=preset_id,
                preset_revision=preset_revision,
                suffix="shutdown",
            )
            command = _BlockingSuccessfulAgentRunCommand(app_home=service.app_home)
            worker = AgentSessionWorker(
                service=service,
                command=command,
                authority_scope=AUTHORITY_SCOPE,
                generation_id=new_worker_generation_id(),
                poll_seconds=0.01,
            )

            async def exercise() -> None:
                await worker.start()
                started = await asyncio.to_thread(command.started.wait, 1.0)
                self.assertTrue(started, "provider call did not start")
                stopping = asyncio.create_task(worker.stop())
                await asyncio.sleep(0.02)
                self.assertFalse(stopping.done(), "shutdown abandoned active provider custody")
                command.release.set()
                await asyncio.wait_for(stopping, timeout=1.0)

            asyncio.run(exercise())
            reopened = AgentSessionService(
                app_home=service.app_home,
                plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
            ).get_turn(
                session_id=submitted.session_id,
                turn_id=submitted.turn_id,
            )

        self.assertEqual(reopened.state, AgentSessionTurnState.COMPLETED.value)
        self.assertEqual(reopened.output_text_blocks, ("durable model output",))


def configured_service(root: Path) -> tuple[AgentSessionService, str, str]:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    created = create_agent_run_composition_preset(
        home=app_home,
        display_name="Durable test profile",
        agent_provider_id="ai.example.agent.default",
        agent_provider_plugin_id="ai.example.agent",
        model_provider_id="ai.example.model.default",
        model_provider_plugin_id="ai.example.model",
        model_id="example-model",
        command_origin="local.cli",
        actor_id="local.node.operator",
        preset_id_factory=lambda: PRESET_ID,
    )
    return (
        AgentSessionService(
            app_home=app_home,
            plugin_source_roots=(CORE_PLUGIN_SOURCE_ROOT,),
        ),
        created.preset.preset_id,
        created.preset.revision,
    )


def _create_qwen_sequential_preset(
    service: AgentSessionService,
    *,
    agent_provider_plugin_id: str = "ai.example.agent",
):
    return create_sequential_agent_run_composition_preset_v5(
        home=service.app_home,
        display_name="Local Qwen",
        agent_provider_id="ai.example.agent.sequential_trusted_host",
        agent_provider_plugin_id=agent_provider_plugin_id,
        model_provider_id="ai.example.ollama.local",
        model_provider_plugin_id="ai.example.ollama",
        model_id="qwen3.8:27b-mxfp8",
        memory_mode="disabled",
        memory_plugin_id=None,
        memory_recall_provider_id=None,
        memory_observe_provider_id=None,
        memory_scope_id=None,
        computer_selection_id=TEST_COMPUTER_SELECTION_ID,
        image_generation_provider_id=None,
        image_generation_provider_plugin_id=None,
        image_generation_model_id=None,
        web_search_provider_id=None,
        web_search_provider_plugin_id=None,
        web_search_model_id=None,
        command_origin="local.cli",
    ).preset


def _completed_turn_and_claimed_successor(
    service: AgentSessionService,
    *,
    preset_id: str,
    preset_revision: str,
    suffix: str,
) -> tuple[AgentSessionTurnRecord, AgentSessionTurnRecord, str]:
    created = service.create_session(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-create-{suffix}",
    )
    first = service.submit_turn(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=("Completed question",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-first-{suffix}",
    )
    first_generation_id = new_worker_generation_id()
    first_claimed = service.claim_next_turn(generation_id=first_generation_id)
    if first_claimed is None:
        raise AssertionError("first history-cardinality turn was not claimed")
    fixture = begin_canonical_agent_run(
        app_home=service.app_home,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"agent-session-turn-{first_claimed.turn_id}",
        agent_provider_id=first_claimed.selection.agent_provider_id,
        model_provider_id=first_claimed.selection.model_provider_id,
        model_id=first_claimed.selection.model_id,
        execution_profile=first_claimed.execution_profile,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "Completed question"}],
        },
    )
    history = service.read_bounded_conversation_history(
        claimed=first_claimed,
        generation_id=first_generation_id,
        authority_revalidator=lambda _connection: None,
    )
    result = finish_canonical_agent_run(fixture, outcome="completed")
    lifecycle = result.lifecycle
    completed = service.complete_turn(
        claimed=first_claimed,
        generation_id=first_generation_id,
        response_payload={
            "schema_version": 1,
            "job_id": lifecycle.job_id,
            "run_id": lifecycle.run_id,
            "move_id": lifecycle.move_id,
            "output": [{"type": "text", "text": "Completed answer"}],
        },
        agent_run_invocation_id=result.invocation_id,
        model_invocation_terminal_event_id=result.model_terminal_event_id,
        model_input_message_ids=tuple(message.message_id for message in history.messages),
        agent_run_authority_scope=AUTHORITY_SCOPE,
    )
    service.submit_turn(
        session_id=first.turn.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=("Current question",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"history-cardinality-current-{suffix}",
    )
    current_generation_id = new_worker_generation_id()
    current_claimed = service.claim_next_turn(generation_id=current_generation_id)
    if current_claimed is None:
        raise AssertionError("current history-cardinality turn was not claimed")
    return completed, current_claimed, current_generation_id


def _append_competing_history_relation(
    app_home: Path,
    *,
    completed: AgentSessionTurnRecord,
    corruption: str,
) -> None:
    duplicate = corruption.startswith("duplicate_")
    if duplicate:
        corruption = corruption.removeprefix("duplicate_")
    if completed.output_message_id is None or completed.output_content_object_id is None:
        raise AssertionError("completed history turn has no output graph")
    if corruption == "submitted_message":
        relation_type = CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE
        anchor_id = completed.turn_id
        replacement_role = "message"
        replacement_target_id = completed.output_message_id
    elif corruption == "generated_message":
        relation_type = CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE
        anchor_id = completed.turn_id
        replacement_role = "message"
        replacement_target_id = completed.submitted_message_id
    elif corruption == "submitted_content":
        relation_type = CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
        anchor_id = completed.submitted_message_id
        replacement_role = "content"
        replacement_target_id = completed.output_content_object_id
    elif corruption == "generated_content":
        relation_type = CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
        anchor_id = completed.output_message_id
        replacement_role = "content"
        replacement_target_id = completed.submitted_content_object_id
    else:
        raise AssertionError(f"unknown history corruption: {corruption}")

    with closing(connect_database(database_path(app_home))) as connection:
        relations = SQLiteRelationStore(connection)
        canonical = relations.list_relations_for_target_by_types(
            target_type="brane",
            target_id=anchor_id,
            relation_types=(relation_type,),
            limit=2,
        )
        if len(canonical) != 1:
            raise AssertionError("canonical history relation is not unique")
        relation = canonical[0]
        participants = (
            relation.participants
            if duplicate
            else tuple(
                replace(participant, target_id=replacement_target_id)
                if participant.role == replacement_role
                else participant
                for participant in relation.participants
            )
        )
        if not duplicate and participants == relation.participants:
            raise AssertionError("history corruption did not change the relation")
        relations.create_relation(
            relation_id=str(uuid.uuid4()),
            relation_type=relation.relation_type,
            participants=participants,
            source_event_id=relation.source_event_id,
            weight=relation.weight,
            schema_version=relation.schema_version,
        )


def create_and_submit(
    service: AgentSessionService,
    *,
    preset_id: str,
    preset_revision: str,
    suffix: str,
):
    created = service.create_session(
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"create-{suffix}",
    )
    submitted = service.submit_turn(
        session_id=created.session.session_id,
        preset_id=preset_id,
        preset_revision=preset_revision,
        model_id=None,
        text_blocks=(f"goal-{suffix}",),
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=AUTHORITY_SCOPE,
        idempotency_key=f"submit-{suffix}",
    )
    return submitted.turn


class _SuccessfulAgentRunCommand:
    outcome = "completed"
    result_state = "completed"
    result_reason = "completed"
    invocation_state = "succeeded"
    invocation_reason = "completed"
    finalize_idempotency = True

    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home
        self.invocation_count = 0
        self.calls: list[dict[str, object]] = []
        self.history_sources: list[object] = []
        self.run_results: list[CanonicalAgentRunResult] = []

    @property
    def latest_result(self) -> CanonicalAgentRunResult:
        if not self.run_results:
            raise AssertionError("canonical Agent Run has not completed")
        return self.run_results[-1]

    @property
    def invocation_id(self) -> str:
        return self.latest_result.invocation_id

    @property
    def job_id(self) -> str:
        return self.latest_result.lifecycle.job_id

    @property
    def run_id(self) -> str:
        return self.latest_result.lifecycle.run_id

    @property
    def move_id(self) -> str:
        return self.latest_result.lifecycle.move_id

    def invoke(self, **kwargs) -> contracts.AgentRunCommandProjection:
        request_type = (
            AgentRunContextualRequest
            if agent_run_execution_profile_is_contextual(kwargs["execution_profile"])
            else AgentRunRequest
        )
        request_type.from_payload(kwargs["request_payload"])
        self.invocation_count += 1
        self.calls.append(dict(kwargs))
        fixture = begin_canonical_agent_run(
            app_home=self._app_home,
            authority_scope=kwargs["authority_scope"],
            idempotency_key=kwargs["idempotency_key"],
            agent_provider_id=kwargs["agent_provider_id"],
            model_provider_id=kwargs["model_provider_id"],
            model_id=kwargs["model_id"],
            execution_profile=kwargs["execution_profile"],
            request_payload=kwargs["request_payload"],
        )
        history = kwargs["conversation_history_source"](lambda _connection: None)
        self.history_sources.append(history)
        self._after_history_selected()
        result = finish_canonical_agent_run(
            fixture,
            outcome=self.outcome,
            finalize_idempotency=self.finalize_idempotency,
        )
        self.run_results.append(result)
        return self._projection(kwargs, history=history, result=result)

    def _after_history_selected(self) -> None:
        return None

    def _projection(
        self,
        kwargs,
        *,
        history,
        result: CanonicalAgentRunResult,
    ) -> contracts.AgentRunCommandProjection:
        lifecycle = result.lifecycle
        response_payload = (
            {
                "schema_version": 1,
                "job_id": lifecycle.job_id,
                "run_id": lifecycle.run_id,
                "move_id": lifecycle.move_id,
                "output": [{"type": "text", "text": "durable model output"}],
            }
            if self.result_state == "completed"
            else None
        )
        return contracts.AgentRunCommandProjection(
            command_name="kernel.agent_runs.invoke",
            command_origin="local.http",
            initiator_kind="local_operator",
            initiator_id="local.node.operator",
            capability_name="agent.run",
            requested_agent_provider_id=kwargs["agent_provider_id"],
            requested_model_provider_id=kwargs["model_provider_id"],
            selected_model_id=kwargs["model_id"],
            result_state=self.result_state,
            result_reason=self.result_reason,
            idempotency_state="reserved",
            idempotency_reason="reserved",
            idempotency_record_state=result.idempotency_record.state.value,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state=self.invocation_state,
            invocation_reason=self.invocation_reason,
            agent_run_invocation_id=result.invocation_id,
            job_id=lifecycle.job_id,
            run_id=lifecycle.run_id,
            move_id=lifecycle.move_id,
            child_model_invocation_id=result.child_model_invocation_id,
            response_payload=response_payload,
            trace_event_id=result.outer_trace_event_id,
            trace_event_sequence=result.outer_trace_event_sequence,
            model_invocation_terminal_event_id=result.model_terminal_event_id,
            model_input_message_ids=tuple(message.message_id for message in history.messages),
        )


class _ThrowingActivityHub:
    def __init__(self) -> None:
        self.sink_calls = 0
        self.delivery_attempts = 0

    def sink_for(self, **_kwargs):
        self.sink_calls += 1

        def fail(_kind, _payload) -> None:
            self.delivery_attempts += 1
            raise MemoryError("transient activity sink unavailable")

        return fail


class _RecordingSequentialRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **kwargs) -> AgentSessionSequentialRunResult:
        self.calls.append(dict(kwargs))
        return AgentSessionSequentialRunResult(
            state="failed",
            reason_code="test_sequential_stop",
        )


class _ExpiredComputerApprovalSequentialRunner:
    def __init__(self) -> None:
        self.invocation_count = 0

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="failed",
            reason_code="computer_operation_approval_expired",
        )


class _PreparationUnavailableSequentialRunner:
    def __init__(self, *, reason_code: str = "sequential_run_preparation_unavailable") -> None:
        self.invocation_count = 0
        self.reason_code = reason_code

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="unavailable",
            reason_code=self.reason_code,
        )


class _UnpublishableSuccessfulSequentialRunner:
    def __init__(self) -> None:
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = str(uuid.uuid4())
        self.run_id = str(uuid.uuid4())

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 0,
                "final_move_id": None,
                "output": [{"type": "text", "text": "Hello."}],
            },
        )


class _PublishableSuccessfulSequentialRunner:
    def __init__(self, *, job_id: str, run_id: str, move_id: str) -> None:
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = job_id
        self.run_id = run_id
        self.move_id = move_id

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **_kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 1,
                "final_move_id": self.move_id,
                "output": [{"type": "text", "text": "Hello."}],
            },
        )


class _ConflictingArtifactSuccessfulSequentialRunner:
    def __init__(
        self,
        *,
        conflict_kind: str,
        job_id: str,
        run_id: str,
        move_id: str,
    ) -> None:
        if conflict_kind not in {"duplicate_name", "combined_count"}:
            raise ValueError("invalid artifact conflict fixture")
        self.conflict_kind = conflict_kind
        self.invocation_count = 0
        self.invocation_id = str(uuid.uuid4())
        self.job_id = job_id
        self.run_id = run_id
        self.move_id = move_id

    def revalidate_conversation_history_authority(self, **_kwargs) -> None:
        return None

    def invoke(self, **kwargs) -> AgentSessionSequentialRunResult:
        self.invocation_count += 1
        workspace = kwargs["workspace"]
        if type(workspace) is not AgentSessionOperationWorkspace:
            raise AssertionError("exact operation workspace was not provided")
        if self.conflict_kind == "duplicate_name":
            (workspace.outputs / "generated.png").write_bytes(b"workspace")
            generated = AgentRunNativeImageArtifactDrafts(
                (
                    AgentRunArtifactDraft(
                        1,
                        "generated.png",
                        "image/png",
                        b"\x89PNG\r\n\x1a\nnative",
                    ),
                )
            )
        else:
            for ordinal in range(1, 4):
                (workspace.outputs / f"workspace-{ordinal}.txt").write_bytes(b"workspace")
            generated = AgentRunNativeImageArtifactDrafts(
                tuple(
                    AgentRunArtifactDraft(
                        ordinal,
                        f"generated-{ordinal}.png",
                        "image/png",
                        b"\x89PNG\r\n\x1a\nnative",
                    )
                    for ordinal in range(1, 3)
                )
            )
        return AgentSessionSequentialRunResult(
            state="succeeded",
            reason_code="succeeded",
            agent_run_invocation_id=self.invocation_id,
            job_id=self.job_id,
            run_id=self.run_id,
            response_payload={
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": self.job_id,
                "run_id": self.run_id,
                "move_count": 1,
                "final_move_id": self.move_id,
                "output": [{"type": "text", "text": "Done."}],
            },
            generated_artifacts=generated,
        )


class _BlockingSuccessfulAgentRunCommand(_SuccessfulAgentRunCommand):
    def __init__(self, *, app_home: Path) -> None:
        super().__init__(app_home=app_home)
        self.started = threading.Event()
        self.release = threading.Event()

    def _after_history_selected(self) -> None:
        self.started.set()
        if not self.release.wait(timeout=1.0):
            raise TimeoutError("test provider release was not signalled")


class _FailedAgentRunCommand(_SuccessfulAgentRunCommand):
    outcome = "failed"
    result_state = "failed"
    invocation_state = "provider_failed"

    def __init__(self, *, app_home: Path, reason: str) -> None:
        super().__init__(app_home=app_home)
        self.result_reason = reason
        self.invocation_reason = reason


class _OutcomeUnknownAgentRunCommand(_SuccessfulAgentRunCommand):
    result_state = "outcome_unknown"
    result_reason = "agent run idempotency outcome is unknown."
    finalize_idempotency = False


if __name__ == "__main__":
    unittest.main()
