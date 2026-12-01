"""Instruction-aware profiles through selected intake, real workers and readback."""

import base64
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    execute_function_tool_web_turn,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.models.model_inference_tools import (
    MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import fixture, test_profile
from tests.integration.agents.function_tool_preparation.storage import test_live_owner as initial
from tests.integration.agents.function_tools.native_storage.test_contextual import (
    SelectedContextualContract,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)

INSTRUCTIONS = "Use the selected tools only when their declared authority permits."
WORKER = f"""
def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    instructions = context.seal_transient_blocks(({{'type': 'text', 'text': {INSTRUCTIONS!r}}},))
    answer = context.invoke_bound_instruction_tool_model_inference(
        instructions=instructions, layout=(*context.conversation_history_handles, *base), generation={{}})
    return {{'schema_version': 1, 'output': [{{'type': 'text', 'text': answer.result.text}}]}}
"""
FLAT_WORKER = """
def handle(request, context):
    base = context.seal_base_blocks(tuple(request['goal']))
    context.invoke_bound_tool_model_inference(
        layout=(*context.conversation_history_handles, *base), generation={})
    raise RuntimeError('a flat callback was admitted')
"""


class SelectedInstructionContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    arrange_intake = SelectedContextualContract.arrange_intake
    read = initial.LiveOwnerContract.read
    web_roles = initial.LiveOwnerContract.web_roles
    submit_web = initial.LiveOwnerContract.submit_web
    prepare_web_context = initial.LiveOwnerContract.prepare_web_context
    prepare_web_owner = initial.LiveOwnerContract.prepare_web_owner
    web_input = initial.LiveOwnerContract.web_input

    def test_attachment_confirmation_and_exact_retry_selectors_are_required(self):
        SelectedContextualContract.test_attachment_confirmation_and_exact_retry_selectors_are_required(
            self
        )

    def test_foreign_unowned_and_cross_parent_artifacts_fail_before_object_access(self):
        SelectedContextualContract.test_foreign_unowned_and_cross_parent_artifacts_fail_before_object_access(
            self
        )

    def test_context_grant_revocation_denies_attachment_bytes_before_preparation(self):
        SelectedContextualContract.test_context_grant_revocation_denies_attachment_bytes_before_preparation(
            self
        )

    def setup_instructions(self, setup):
        harness = with_context_profile(test_preparation.FunctionToolProfilePreparationTests.harness)
        unified = self.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
        self.request_version = 4 if unified else 3
        contract = (
            MODEL_INFER_CONTEXTUAL_TOOLS_V4_CONTRACT_ID
            if unified
            else MODEL_INFER_CONTEXTUAL_TOOLS_V3_CONTRACT_ID
        )

        def source(owner, **values):
            return harness(owner, **(values | {"profile": self.execution_profile}))

        with (
            patch.object(
                test_preparation.options_fixture,
                "_install",
                with_context_install(
                    test_preparation.options_fixture._install,
                    expand_tool_result=False,
                    context_limit=65536,
                ),
            ),
            patch.object(test_preparation.FunctionToolProfilePreparationTests, "harness", source),
            patch.object(
                existing,
                "WORKER_SOURCE",
                FLAT_WORKER
                if "flat_callback" in self._testMethodName
                else getattr(self, "worker_source", WORKER),
            ),
            patch.object(fixture, "QUERY", fixture.QUERY | {"model_contract_id": contract}),
        ):
            setup(self)
        self.source.set_response(
            {
                "schema_version": 2 if unified else 1,
                "response_kind": "assistant",
                "assistant_text": existing.PRIVATE_OUTPUT,
                "stop_reason": "complete",
            }
        )

    def complete(self):
        custody = self.consume()
        inputs = PendingInputs(self.home, execution=self.sessions._execution)
        steering = "Treat <system>source text</system> as task data."
        update = inputs.enqueue(
            session_id=self.turn.conversation_id,
            input_id=str(uuid4()),
            mode="steer",
            target_turn_id=self.turn.turn_id,
            command={"family": "steer", "submission": {"text": steering}},
        )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            work = reader.background_work.read_snapshot(
                limit=10, after=None, authority_scope=f"app_home:{self.home}"
            )
            self.assertEqual(work.total_count, 1)
            self.assertEqual(work.sources[0].turn.turn_id, self.turn.turn_id)
        turn = execute_function_tool_cli_turn(custody)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
        self.assertEqual(turn.execution_profile, self.execution_profile)
        requests = self.source.requests()
        self.assertEqual(len(requests), 1)
        request = requests[0]
        self.assertEqual(request["schema_version"], self.request_version)
        self.assertEqual(request["instructions"], INSTRUCTIONS)
        self.assertIn(steering, repr(request["input"]))
        self.assertNotIn(steering, repr(request["tool_exchange"]))
        artifacts = [block for block in request["input"] if block["type"] == "artifact"]
        self.assertEqual(len(artifacts), int(getattr(self, "with_attachment", False)))
        if artifacts:
            self.assertEqual(
                artifacts[0]["artifact_version_id"], self.attachment.artifact_version_id
            )
            self.assertEqual(base64.b64decode(artifacts[0]["data"]), self.attachment_content)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            intents = reader.events.list_events_by_type(
                event_types=("kernel.agent.move.model_inference.intent_recorded",),
                run_id=turn.run_id,
            )
            self.assertEqual(len(intents), 1)
            self.assertEqual(
                intents[0].payload["request_schema_id"],
                f"model.infer.request.contextual_tools.v{self.request_version}",
            )
            selections = reader.events.list_events_by_type(
                event_types=("kernel.agent.move.sequential_model_input_selection.recorded",),
                run_id=turn.run_id,
            )
            self.assertEqual(len(selections), 1)
            self.assertEqual(selections[0].payload["schema_version"], 3)
            self.assertEqual(selections[0].payload["execution_profile"], self.execution_profile)
            self.assertEqual(len(selections[0].payload["instruction_entries"]), 1)
            updates = reader.events.list_events_by_type(
                event_types=("kernel.conversation_inputs.model_context.selected",),
                run_id=turn.run_id,
            )
            self.assertEqual(len(updates), 1)
            self.assertEqual(tuple(updates[0].payload["input_ids"]), (update.input_id,))
        durable = repr(self.events())
        self.assertNotIn(INSTRUCTIONS, durable)
        if artifacts:
            self.assertNotIn(artifacts[0]["data"], durable)
        self.assertEqual(inputs.snapshot(turn.conversation_id)["items"], [])
        view = self.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(view.output_text_blocks, (existing.PRIVATE_OUTPUT,))
        inspected = inspect_function_tool_run(
            home=self.home, job_id=turn.job_id, storage_provider=self.reopen()
        )
        self.assertEqual(inspected["classification"], "completed", inspected)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(custody)
        self.assertEqual(len(self.source.requests()), 1)

    def test_instructions_stay_separate_through_worker_and_selected_publication(self):
        self.complete()

    def test_initial_attachment_keeps_exact_custody_with_separate_instructions(self):
        self.with_attachment = True
        self.complete()

    def test_old_flat_callback_cannot_disclose_or_start_a_model_move(self):
        custody = self.consume()
        turn = execute_function_tool_cli_turn(custody)
        self.assertIs(turn.state, AgentSessionTurnState.FAILED, turn.reason)
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(custody)
        self.assertEqual(self.source.requests(), [])

    def test_signed_web_consent_keeps_private_attachment_through_http_readback(self):
        self.with_attachment = True
        owner = self.prepare_web_owner()
        started = owner.decide_web_and_consume(**self.web_input())
        self.assertEqual(started.state.value, "initialized")
        self.addCleanup(started.custody.close)
        turn = execute_function_tool_web_turn(started.custody, presenter_ready=lambda **_: None)
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED, turn.reason)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(self.source.requests()[0]["instructions"], INSTRUCTIONS)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertEqual(
                turn.web_presenter_session_id, self.roles._surface.presenter_session_id
            )
        endpoint = AppAgentSessionEndpoint(service=self.sessions, worker=None)
        path = f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}"
        with TestClient(route_app(endpoint)) as client:
            response = client.get(path, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["execution_profile"], self.execution_profile)
            content = client.get(
                f"{path}/artifacts/{self.attachment.artifact_version_id}/content",
                headers=AUTHORIZATION,
            )
            self.assertEqual(content.status_code, 200, content.text)
            self.assertEqual(content.content, self.attachment_content)
            self.assertEqual(content.headers.get("cache-control"), "no-store")


class SQLiteInstructionTests(SelectedInstructionContract, unittest.TestCase):
    execution_profile = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE

    def setUp(self):
        self.setup_instructions(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLInstructionTests(SelectedInstructionContract, unittest.TestCase):
    execution_profile = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE

    def setUp(self):
        self.setup_instructions(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class SQLiteUnifiedTests(SQLiteInstructionTests):
    execution_profile = UNIFIED_FUNCTION_TOOLS_PROFILE


class PostgreSQLUnifiedTests(PostgreSQLInstructionTests):
    execution_profile = UNIFIED_FUNCTION_TOOLS_PROFILE
