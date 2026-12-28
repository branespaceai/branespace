from __future__ import annotations

import asyncio
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.server.features.agents.agent_sessions import AgentSessionWorker
from branespace.app.services.agents.sequential_presets import (
    create_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sessions import (
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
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
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    TEST_COMPUTER_SELECTION_ID,
    WEB_PRESENTER_SESSION_ID,
    _PreparationUnavailableSequentialRunner,
    _PublishableSuccessfulSequentialRunner,
    _SuccessfulAgentRunCommand,
    configured_service,
)

_LOGGER_EXCEPTION = (
    "branespace.app.server.features.agents.agent_sessions.composition._LOGGER.exception"
)


@dataclass
class _SequentialWorkerTurnHarness:
    service: AgentSessionService
    preset_id: str
    preset_revision: str
    sequential: Any
    session_id: str
    one_move: _SuccessfulAgentRunCommand

    def submit_and_run(
        self,
        testcase: unittest.TestCase,
        *,
        sequential_runner: Any,
        idempotency_key: str,
        text_blocks: tuple[str, ...] = ("Hi",),
        attachments: tuple[AgentSessionTurnAttachment, ...] = (),
        attachment_egress_confirmed: bool = False,
        expected_state: AgentSessionTurnState = AgentSessionTurnState.FAILED,
        timeout_message: str = "sequential turn remained nonterminal",
        execution_patches: tuple[AbstractContextManager[Any], ...] = (),
    ) -> AgentSessionTurnRecord:
        submitted = self.service.submit_turn(
            session_id=self.session_id,
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            sequential_preset_id=self.sequential.preset_id,
            sequential_preset_revision=self.sequential.revision,
            web_presenter_session_id=WEB_PRESENTER_SESSION_ID,
            web_presenter_preacceptance=lambda _limits: None,
            model_id=None,
            text_blocks=text_blocks,
            attachments=attachments,
            attachment_egress_confirmed=attachment_egress_confirmed,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=idempotency_key,
        ).turn
        worker = AgentSessionWorker(
            service=self.service,
            command=self.one_move,
            sequential_runner=sequential_runner,
            authority_scope=AUTHORITY_SCOPE,
            generation_id=new_worker_generation_id(),
            poll_seconds=0.01,
        )

        async def exercise() -> None:
            await worker.start()
            try:
                for _ in range(200):
                    current = self.service.get_turn(
                        session_id=submitted.session_id,
                        turn_id=submitted.turn_id,
                    )
                    if current.state == expected_state.value:
                        return
                    await asyncio.sleep(0.01)
                testcase.fail(
                    f"{timeout_message}: state={current.state}, reason={current.reason_code}"
                )
            finally:
                await worker.stop()

        with ExitStack() as patch_stack:
            for cm in execution_patches:
                patch_stack.enter_context(cm)
            asyncio.run(exercise())
        reopened = self.service.get_turn(session_id=submitted.session_id, turn_id=submitted.turn_id)
        testcase.assertEqual(reopened.turn_id, submitted.turn_id)
        return reopened


@contextmanager
def _sequential_worker_harness(
    *,
    create_idempotency_key: str,
    with_image_tool: bool = False,
) -> Iterator[_SequentialWorkerTurnHarness]:
    with tempfile.TemporaryDirectory() as tmpdir, ExitStack() as resources:
        service, preset_id, preset_revision = configured_service(Path(tmpdir))
        resources.callback(service.close)
        sequential = create_sequential_agent_run_composition_preset_v5(
            home=service.app_home,
            display_name=(
                "Standard agent with native tools" if with_image_tool else "Standard agent"
            ),
            agent_provider_id=(
                "ai.example.agent.sequential_trusted_host"
                if with_image_tool
                else "ai.example.agent.default"
            ),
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
            image_generation_provider_id="ai.example.model.image" if with_image_tool else None,
            image_generation_provider_plugin_id="ai.example.model" if with_image_tool else None,
            image_generation_model_id="example-model" if with_image_tool else None,
            web_search_provider_id=None,
            web_search_provider_plugin_id=None,
            web_search_model_id=None,
            command_origin="local.cli",
        ).preset
        created = service.create_session(
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key=create_idempotency_key,
        )
        yield _SequentialWorkerTurnHarness(
            service=service,
            preset_id=preset_id,
            preset_revision=preset_revision,
            sequential=sequential,
            session_id=created.session.session_id,
            one_move=_SuccessfulAgentRunCommand(app_home=service.app_home),
        )


def _seed_runtime_lineage(app_home: Path, job_type: str) -> tuple[str, str, str]:
    with closing(connect_database(database_path(app_home))) as connection:
        runtime = SQLiteRuntimeStore(connection)
        job = runtime.create_job(job_type=job_type, payload={})
        run = runtime.create_run(job_id=job.id)
        move = runtime.create_move(run_id=run.id, move_type="agent.test.output", payload={})
        connection.commit()
    return job.id, run.id, move.id


def _turn_relations(app_home: Path, turn_id: str, *relation_types: str):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteRelationStore(connection).list_relations_for_target_by_types(
            target_type="brane",
            target_id=turn_id,
            relation_types=relation_types,
            limit=10,
        )


class DurableAgentSessionWorkerTests(unittest.TestCase):
    def _assert_sequential_preparation_failure(
        self,
        *,
        reason_code: str,
        expected_reason: str,
        idempotency_suffix: str,
    ) -> None:
        runner = _PreparationUnavailableSequentialRunner(reason_code=reason_code)
        with _sequential_worker_harness(
            create_idempotency_key=f"sequential-preparation-failure-create-{idempotency_suffix}"
        ) as harness:
            reopened = harness.submit_and_run(
                self,
                sequential_runner=runner,
                idempotency_key=f"sequential-preparation-failure-submit-{idempotency_suffix}",
                text_blocks=("Prompt with trailing space ",),
                timeout_message="preparation failure remained nonterminal",
            )
        self.assertEqual(harness.one_move.invocation_count, 0)
        self.assertEqual(runner.invocation_count, 1)
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, reason_code)
        self.assertEqual(reopened.reason, expected_reason)
        for lineage_attr in ("agent_run_invocation_id", "job_id", "run_id", "move_id"):
            self.assertIsNone(getattr(reopened, lineage_attr))

    def test_sequential_worker_preserves_transaction_completion_uncertainty(self) -> None:
        with _sequential_worker_harness(
            create_idempotency_key="sequential-uncertain-create"
        ) as harness:
            job_id, run_id, move_id = _seed_runtime_lineage(
                harness.service.app_home, "test.sequential.uncertain-publication"
            )
            runner = _PublishableSuccessfulSequentialRunner(
                job_id=job_id, run_id=run_id, move_id=move_id
            )
            with patch(_LOGGER_EXCEPTION) as logged:
                reopened = harness.submit_and_run(
                    self,
                    sequential_runner=runner,
                    idempotency_key="sequential-uncertain-submit",
                    expected_state=AgentSessionTurnState.OUTCOME_UNKNOWN,
                    timeout_message="uncertain sequential completion remained nonterminal",
                    execution_patches=(
                        patch.object(
                            harness.service,
                            "complete_sequential_turn",
                            side_effect=AgentSessionOutcomeUnknown(
                                "injected transaction uncertainty"
                            ),
                        ),
                    ),
                )
        self.assertEqual(harness.one_move.invocation_count, 0)
        self.assertEqual(runner.invocation_count, 1)
        logged.assert_called_once()
        self.assertEqual(reopened.state, AgentSessionTurnState.OUTCOME_UNKNOWN.value)
        self.assertEqual(reopened.reason_code, "sequential_turn_completion_uncertain")
        self.assertEqual(reopened.agent_run_invocation_id, runner.invocation_id)
        self.assertEqual(
            (reopened.job_id, reopened.run_id, reopened.move_id), (job_id, run_id, move_id)
        )

    def test_sequential_worker_fails_known_publication_unavailability_without_output(self) -> None:
        with _sequential_worker_harness(
            create_idempotency_key="sequential-publication-unavailable-create"
        ) as harness:
            job_id, run_id, move_id = _seed_runtime_lineage(
                harness.service.app_home, "test.sequential.known-publication-failure"
            )
            runner = _PublishableSuccessfulSequentialRunner(
                job_id=job_id, run_id=run_id, move_id=move_id
            )
            with patch(_LOGGER_EXCEPTION) as logged:
                reopened = harness.submit_and_run(
                    self,
                    sequential_runner=runner,
                    idempotency_key="sequential-publication-unavailable-submit",
                    timeout_message="known sequential publication failure remained nonterminal",
                    execution_patches=(
                        patch.object(
                            harness.service,
                            "complete_sequential_turn",
                            side_effect=AgentSessionUnavailable(
                                "injected known publication failure"
                            ),
                        ),
                    ),
                )
            output_relations = _turn_relations(
                harness.service.app_home,
                reopened.turn_id,
                CORE_CONVERSATION_TURN_GENERATED_MESSAGE_RELATION_TYPE,
                CORE_CONVERSATION_TURN_GENERATED_ARTIFACT_VERSION_RELATION_TYPE,
            )
        self.assertEqual(harness.one_move.invocation_count, 0)
        self.assertEqual(runner.invocation_count, 1)
        logged.assert_called_once()
        self.assertEqual(reopened.state, AgentSessionTurnState.FAILED.value)
        self.assertEqual(reopened.reason_code, "sequential_turn_publication_failed")
        for lineage_attr in (
            "agent_run_invocation_id",
            "job_id",
            "run_id",
            "move_id",
            "output_message_id",
        ):
            self.assertIsNone(getattr(reopened, lineage_attr))
        self.assertEqual(reopened.output_artifacts, ())
        self.assertEqual(output_relations, ())


if __name__ == "__main__":
    unittest.main()
