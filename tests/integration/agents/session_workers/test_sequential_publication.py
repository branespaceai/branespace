from __future__ import annotations

import asyncio
import tempfile
import unittest
from contextlib import ExitStack, closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions import (
    AgentSessionWorker,
)
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.artifacts import import_artifact
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
    CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
    AgentSessionTurnAttachment,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.support.agents.runs.session_facts import (
    begin_canonical_agent_run,
    finish_canonical_agent_run,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    CORE_PLUGIN_SOURCE_ROOT,
    TEST_COMPUTER_SELECTION_ID,
    WEB_PRESENTER_SESSION_ID,
    _ConflictingArtifactSuccessfulSequentialRunner,
    _ExpiredComputerApprovalSequentialRunner,
    _PreparationUnavailableSequentialRunner,
    _PublishableSuccessfulSequentialRunner,
    _RecordingSequentialRunner,
    _SuccessfulAgentRunCommand,
    _UnpublishableSuccessfulSequentialRunner,
    configured_service,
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
                "Memory's vector generation no longer matches its embedding provider. "
                "No model or tool ran; stored memories are unchanged. "
                "Rebuild this profile's collection in System → Settings → Profiles → "
                "Memory collections, then retry."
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                web_presenter_preacceptance=lambda _limits: None,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                web_presenter_preacceptance=lambda _limits: None,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                web_presenter_preacceptance=lambda _limits: None,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                web_presenter_preacceptance=lambda _limits: None,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                web_presenter_preacceptance=lambda _limits: None,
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
            with (
                self.subTest(conflict_kind=conflict_kind),
                tempfile.TemporaryDirectory() as tmpdir,
                ExitStack() as resources,
            ):
                service, preset_id, preset_revision = configured_service(Path(tmpdir))
                resources.callback(service.close)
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
                    web_presenter_preacceptance=lambda _limits: None,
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
        with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
            service, preset_id, preset_revision = configured_service(Path(tmpdir))
            resources.callback(service.close)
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
                authority_revalidator=lambda _grants, _scope: None,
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
                web_presenter_preacceptance=lambda _limits: None,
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


if __name__ == "__main__":
    unittest.main()
