"""Real function-tool conversation publication through the construction flow."""

import json
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.response_construction import (
    CONSTRUCTION_EVENT,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as coordinator,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as initial,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as profiles
from tests.support.agents.sequential.runtime import RESPONSE_CONSTRUCTION_PROVIDER_ID
from tests.support.substrate.home import sqlite_storage_provider


class ConstructedFunctionToolTurnTests(unittest.TestCase):
    def execute_with_snapshot(self, scenario):
        hub = AgentSessionActivityHub()
        turn = scenario.initialized.custody._turn
        publisher = hub.answer_snapshot_publisher_for(
            session_id=turn.conversation_id, turn_id=turn.turn_id
        )
        result = scenario.execute(
            decision=True,
            runner=lambda custody: execute_function_tool_cli_turn(
                custody, answer_snapshot_publisher=publisher
            ),
        )
        self.assertEqual(hub.snapshot(session_id=turn.conversation_id, after_by_turn={}), ())
        self.assertFalse(publisher._active)
        return result

    def test_memory_and_mcp_keep_their_lineage_before_constructed_publication(self):
        from tests.integration.agents.function_tool_preparation.coordinators import (
            test_memory as memory,
        )

        scenario = memory.FunctionToolMemoryTests()
        self.addCleanup(scenario.doCleanups)
        prepare = memory.prepare_function_tool_cli_turn
        with patch.object(
            memory,
            "prepare_function_tool_cli_turn",
            lambda **values: prepare(
                **values,
                response_construction={
                    "schema_id": "agent.run.sequential.response_construction_selection.v1",
                    "schema_version": 1,
                    "operator_provider_ids": [],
                },
            ),
        ):
            scenario._exercise(with_remote=True)

    def test_http_submission_and_signed_initial_consent_complete_constructed_output(self):
        from tests.integration.agents.function_tool_preparation.submissions import (
            test_web_controls as web,
        )

        scenario = web.FunctionToolWebHttpWorkerTests()
        scenario.expect_answer_snapshot = False
        self.addCleanup(scenario.doCleanups)
        scenario.setUp()
        submit = web._HttpControls.submit
        read_initial = scenario.initial

        def approve_constructed_initial(turn, revision=0):
            snapshot = read_initial(turn, revision)
            if snapshot["state"] != "prepared":
                return snapshot
            fixture = web.endpoint_fixture
            packet = snapshot["prepare_result"]["challenge_packet"]
            challenge = fixture.read_durable_sequential_run_challenge(
                app_home=scenario.h.home, challenge_id=packet["challenge_id"]
            )
            decision = fixture.SequentialRunApprovalDecisionValue.APPROVE
            proof = fixture.web_fixture._proof(
                challenge=challenge, session=scenario.f.session, decision=decision
            )
            scenario.endpoint.decide_initial(
                **scenario.surface,
                session_id=turn.session_id,
                turn_id=turn.turn_id,
                challenge_id=packet["challenge_id"],
                challenge_packet=packet,
                presenter_proof=proof.to_payload(),
                decision=decision.value,
                idempotency_key=str(fixture.uuid4()),
            )
            return read_initial(turn, snapshot["revision"])

        with (
            patch.object(scenario, "initial", approve_constructed_initial),
            patch.object(
                web._HttpControls,
                "submit",
                lambda owner, **command: submit(
                    owner,
                    **command,
                    response_construction={
                        "schema_id": "agent.run.sequential.response_construction_selection.v1",
                        "schema_version": 1,
                        "operator_provider_ids": [],
                    },
                ),
            ),
        ):
            scenario.test_hosted_endpoint_completes_the_real_model_tool_model_worker_flow()

    def scenario(self, *, operator=False, fails=False):
        scenario = coordinator.FunctionToolCoordinatorTests()
        self.addCleanup(scenario.doCleanups)
        prepare = initial.prepare_function_tool_cli_turn

        def selected(**values):
            return prepare(
                **values,
                response_construction={
                    "schema_id": "agent.run.sequential.response_construction_selection.v1",
                    "schema_version": 1,
                    "operator_provider_ids": [RESPONSE_CONSTRUCTION_PROVIDER_ID]
                    if operator
                    else [],
                },
            )

        harness = profiles.FunctionToolProfilePreparationTests.harness
        with (
            patch.object(initial, "prepare_function_tool_cli_turn", selected),
            patch.object(
                profiles.FunctionToolProfilePreparationTests,
                "harness",
                lambda owner, **values: harness(
                    owner, **values, construction=operator, construction_fails=fails
                ),
            ),
        ):
            scenario.setUp()
        return scenario

    def test_explicit_zero_stage_tool_run_publishes_one_canonical_turn(self):
        scenario = self.scenario()
        self.assertIn("response_construction", scenario.f.prepared.prepare_result.plan.payload)
        terminal, seen = self.execute_with_snapshot(scenario)
        self.assertEqual(terminal.state.value, "completed", terminal.reason_code)
        self.assertIsNotNone(terminal.output_message_id)
        self.assertEqual(len(seen), 1)

    def test_selected_operator_filters_the_actual_tool_answer_before_durable_publication(self):
        scenario = self.scenario(operator=True)
        original = "Before https://private.example/original after"
        scenario.responses[-1] = {**scenario.responses[-1], "assistant_text": original}
        terminal, seen = self.execute_with_snapshot(scenario)
        self.assertEqual(terminal.state.value, "completed", terminal.reason_code)
        self.assertEqual(len(seen), 1)
        home = scenario.f.prepared.profile.home
        with sqlite_storage_provider(home).session(readonly=True) as reader, reader.read_snapshot():
            stored = MessageContentReader(
                reader.structured_content, terminal.output_message_id
            ).get(ObjectId(terminal.output_content_object_id))
        self.assertIn(b"Before [link removed] after", stored)
        self.assertNotIn(original.encode(), stored)
        with closing(connect_readonly_database(database_path(home))) as connection:
            events = tuple(SQLiteEventStore(connection).list_events())
        provenance = [event for event in events if event.event_type == CONSTRUCTION_EVENT]
        self.assertEqual(len(provenance), 1)
        self.assertEqual(provenance[0].payload["output_message_id"], terminal.output_message_id)
        self.assertNotIn(original, json.dumps(dict(provenance[0].payload), default=str))

    def test_required_filter_failure_withholds_output_and_preserves_successful_run(self):
        scenario = self.scenario(operator=True, fails=True)
        terminal, seen = self.execute_with_snapshot(scenario)
        self.assertEqual(terminal.state.value, "failed", terminal.reason_code)
        self.assertEqual(terminal.reason_code, "function_tool_response_withheld")
        self.assertIsNone(terminal.output_message_id)
        self.assertEqual(len(seen), 1)
        inspected = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(scenario.f.prepared.profile.home),
            home=scenario.f.prepared.profile.home,
            job_id=terminal.job_id,
        )
        self.assertEqual(inspected["classification"], "completed")
