"""Selected Core storage through live response filtering and canonical publication."""

import base64
import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.construction import (
    execution as construction,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.projections.activity import AgentSessionActivityHub
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
    execute_function_tool_web_turn,
)
from branespace.app.services.construction_flows import coordinator as flow
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.domain.substrate.objects import ObjectId
from branespace.kernel.domain.tools.agent.authority.response_construction import CONSTRUCTION_EVENT
from branespace.kernel.domain.tools.agent.authority.scopes import (
    FUNCTION_TOOLS_PROFILE,
    INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE,
    UNIFIED_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_live_owner as initial
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage.test_contextual import (
    SelectedContextualContract,
)
from tests.integration.agents.function_tools.native_storage.test_instruction_profiles import (
    SelectedInstructionContract,
)
from tests.integration.agents.function_tools.native_storage.test_memory import (
    SelectedMemoryContract,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.agents.sessions.http_session_fixtures import AUTHORIZATION, PATH, route_app
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.agents.sequential.runtime import (
    RESPONSE_CONSTRUCTION_PLUGIN_ID,
    RESPONSE_CONSTRUCTION_PROVIDER_ID,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as values

ANSWER = "Before https://synthetic.example/filtered after"


class SelectedConstructionFixture(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume
    setup_worker = SelectedLaunchContract.setup_worker
    arrange_intake = SelectedContextualContract.arrange_intake
    execution_profile = FUNCTION_TOOLS_PROFILE
    model_contract_id = SelectedContextualContract.model_contract_id
    read = initial.LiveOwnerContract.read
    web_roles = initial.LiveOwnerContract.web_roles
    submit_web = initial.LiveOwnerContract.submit_web
    prepare_web_owner = initial.LiveOwnerContract.prepare_web_owner
    web_input = initial.LiveOwnerContract.web_input

    def authority(self):
        if "bound_memory" in self._testMethodName:
            return SelectedMemoryContract.authority(self)
        return super().authority()

    def setup_construction(self, setup):
        harness = test_preparation.FunctionToolProfilePreparationTests.harness

        def setup_conversation_context(case):
            profile = test_preparation.FunctionToolProfilePreparationTests
            options = test_preparation.options_fixture
            with (
                patch.object(
                    existing,
                    "WORKER_SOURCE",
                    existing.WORKER_SOURCE.replace(
                        "layout=base",
                        "layout=(*context.conversation_history_handles, *base)",
                    ),
                ),
                patch.object(options, "_install", with_context_install(options._install)),
                patch.object(profile, "harness", with_context_profile(profile.harness)),
            ):
                setup(case)

        def source(owner, **options):
            return harness(
                owner,
                **(
                    options
                    | {
                        "profile": self.execution_profile,
                        "construction": True,
                        "construction_fails": "filter_failure" in self._testMethodName,
                    }
                ),
            )

        with patch.object(test_preparation.FunctionToolProfilePreparationTests, "harness", source):
            if "bound_memory" in self._testMethodName:
                SelectedMemoryContract.setup_memory(self, setup)
            elif self.execution_profile == OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE:
                # The contextual fixture already stages its measurement, compaction
                # and conversation source; layering the wrapper would install twice.
                SelectedContextualContract.setup_contextual(self, setup)
            elif self.execution_profile in {
                INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE,
                UNIFIED_FUNCTION_TOOLS_PROFILE,
            }:
                SelectedInstructionContract.setup_instructions(self, setup_conversation_context)
            else:
                self.setup_worker(setup)
        self.source.set_response(
            {
                "schema_version": 2
                if self.execution_profile == UNIFIED_FUNCTION_TOOLS_PROFILE
                else 1,
                "response_kind": "assistant",
                "assistant_text": ANSWER,
                "stop_reason": "complete",
            }
        )
        self.selection = {
            "schema_id": "agent.run.sequential.response_construction_selection.v1",
            "schema_version": 1,
            "operator_provider_ids": [RESPONSE_CONSTRUCTION_PROVIDER_ID],
        }

    def prepare_context(self):
        prepared = context.prepare_function_tool_cli_turn(
            profile=self.profile,
            computer=self.computer,
            memory=self.roles.memory if "bound_memory" in self._testMethodName else None,
            claimed=self.turn,
            computer_predicates=values.payloads(self.document.execution_profile)[1][
                "computer_predicates"
            ],
            response_construction=self.selection,
        )
        if prepared.memory_owner is not None:
            self.addCleanup(prepared.memory_owner.revoke)
        return prepared

    def prepare_web_context(self, roles, claimed, *, per_operation=False):
        return context.prepare_function_tool_web_turn(
            roles=roles,
            claimed=claimed,
            computer_predicates=values.payloads(self.document.execution_profile)[1][
                "computer_predicates"
            ],
            response_construction=self.selection,
        )

    def execute(self, custody=None):
        custody = self.consume() if custody is None else custody
        hub = AgentSessionActivityHub()
        publisher = hub.answer_snapshot_publisher_for(
            session_id=self.turn.conversation_id, turn_id=self.turn.turn_id
        )
        result = execute_function_tool_cli_turn(custody, answer_snapshot_publisher=publisher)
        self.assertEqual(hub.snapshot(session_id=self.turn.conversation_id, after_by_turn={}), ())
        self.assertFalse(publisher._active)
        self.assertEqual(len(self.source.requests()), 1)
        return result

    def assert_completed(self, turn, output):
        self.assertEqual(turn.state.value, "completed", turn.reason_code)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertEqual(reader.runtime.get_run(turn.run_id).state.value, "completed")
            provenance = reader.events.list_events_by_type(
                event_types=(CONSTRUCTION_EVENT,), run_id=turn.run_id
            )
            content = MessageContentReader(reader.structured_content, turn.output_message_id).get(
                ObjectId(turn.output_content_object_id)
            )
        self.assertEqual(len(provenance), 1)
        self.assertEqual(provenance[0].payload["output_message_id"], turn.output_message_id)
        self.assertNotIn(ANSWER, json.dumps(dict(provenance[0].payload), default=str))
        self.assertIn(output.encode(), content)
        if output != ANSWER:
            self.assertNotIn(ANSWER.encode(), content)
        return provenance[0]


class SelectedConstructionContract(SelectedConstructionFixture):
    def test_lifecycle_query_joins_only_its_exact_writer_scope(self):
        cursor = self.generation._publication_metadata.cursor
        with self.reopen().session() as writer:
            with writer.transaction() as scope:
                query = writer.preparation_changes
                result = query.read(cursor=cursor, runtime_only=True, scope=scope)
                self.assertFalse(result.invalidate_all)
                self.assertFalse(result.changed_keys)
                for wrong in (None, object()):
                    with self.assertRaises(ProfilePreparationChangesUnavailable):
                        query.read(cursor=cursor, runtime_only=True, scope=wrong)
                with self.reopen().session(readonly=True) as foreign:
                    with self.assertRaises(ProfilePreparationChangesUnavailable):
                        foreign.preparation_changes.read(cursor=cursor, scope=scope)
                    with (
                        foreign.read_snapshot(),
                        self.assertRaises(ProfilePreparationChangesUnavailable),
                    ):
                        foreign.preparation_changes.read(cursor=cursor, scope=scope)
                self.assertEqual(query.read(cursor=cursor, runtime_only=True, scope=scope), result)
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                query.read(cursor=cursor, runtime_only=True, scope=scope)

    def test_explicit_zero_stage_publishes_once_without_a_raw_preview(self):
        self.selection["operator_provider_ids"] = []
        self.assert_completed(self.execute(), ANSWER)

    def test_selected_filter_changes_the_published_answer(self):
        self.assert_completed(self.execute(), "Before [link removed] after")

    def test_bound_memory_observation_precedes_filtered_publication(self):
        self.assert_completed(self.execute(), "Before [link removed] after")
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )

    def test_signed_web_consent_publishes_filtered_text_through_private_http(self):
        owner = self.prepare_web_owner()
        started = owner.decide_web_and_consume(**self.web_input())
        self.assertEqual(started.state.value, "initialized")
        self.addCleanup(started.custody.close)
        turn = execute_function_tool_web_turn(started.custody, presenter_ready=lambda **_: None)
        self.assert_completed(turn, "Before [link removed] after")
        endpoint = AppAgentSessionEndpoint(service=self.sessions, worker=None)
        with TestClient(route_app(endpoint)) as client:
            path = f"{PATH}/{turn.conversation_id}/turns/{turn.turn_id}"
            response = client.get(path, headers=AUTHORIZATION)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn("Before [link removed] after", response.text)
            self.assertNotIn(ANSWER, response.text)
            self.assertEqual(client.get(path).status_code, 401)
        self.assertEqual(len(self.source.requests()), 1)

    def test_filter_failure_withholds_output_but_retains_completed_run(self):
        publish = construction.FunctionToolTurnConstruction.publish

        def closed(owner, **options):
            result = publish(owner, **options)
            self.assertIs(
                owner.current(owner.plan), construction.ConstructionAdmissionReason.UNAVAILABLE
            )
            return result

        with patch.object(construction.FunctionToolTurnConstruction, "publish", closed):
            turn = self.execute()
        self.assertEqual(turn.state.value, "failed")
        self.assertEqual(turn.reason_code, "function_tool_response_withheld")
        self.assertIsNone(turn.output_message_id)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(turn.turn_id), turn)
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=(CONSTRUCTION_EVENT,), run_id=turn.run_id
                ),
                (),
            )
        self.assertEqual(
            inspect_function_tool_run(
                home=self.home, job_id=turn.job_id, storage_provider=self.reopen()
            )["classification"],
            "completed",
        )

    def assert_withheld(self, change):
        publish = construction.FunctionToolTurnConstruction.publish

        def changed(owner, **options):
            change(owner)
            return publish(owner, **options)

        with (
            patch.object(construction.FunctionToolTurnConstruction, "publish", changed),
            patch.object(
                flow,
                "_invoke_bound_construction_operator",
                wraps=flow._invoke_bound_construction_operator,
            ) as operator,
        ):
            turn = self.execute()
        self.assertEqual(turn.reason_code, "function_tool_response_withheld")
        self.assertIsNone(turn.output_message_id)
        operator.assert_not_called()
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(self.custody)
        self.assertEqual(len(self.source.requests()), 1)

    def test_foreign_history_cannot_reveal_a_completed_answer_to_an_operator(self):
        def change(owner):
            owner.history = replace(
                owner.history, identity=replace(owner.history.identity, store_id=str(uuid4()))
            )

        self.assert_withheld(change)

    def test_unexpected_observation_fact_blocks_reveal_despite_a_completed_run(self):
        def change(owner):
            with self.reopen().session() as writer, writer.transaction():
                writer.events.append(
                    event_type=construction.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    source="fixture.invalid_observation",
                    actor_id=None,
                    payload={"invocation_id": owner.turn.agent_run_invocation_id},
                )

        self.assert_withheld(change)

    def test_disabled_filter_after_run_completion_cannot_receive_the_answer(self):
        def change(owner):
            disable_plugin(
                home=self.home,
                plugin_id=RESPONSE_CONSTRUCTION_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )

        self.assert_withheld(change)

    def test_unselected_filter_change_does_not_block_explicit_empty_stack(self):
        self.selection["operator_provider_ids"] = []
        publish = construction.FunctionToolTurnConstruction.publish

        def changed(owner, **options):
            disable_plugin(
                home=self.home,
                plugin_id=RESPONSE_CONSTRUCTION_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
            return publish(owner, **options)

        with patch.object(construction.FunctionToolTurnConstruction, "publish", changed):
            self.assert_completed(self.execute(), ANSWER)

    def test_missing_private_ownership_blocks_reveal_even_with_consumed_consent(self):
        publish = construction.FunctionToolTurnConstruction.publish

        def missing(owner, **options):
            with self.reopen().session() as writer, writer.transaction():
                principal = construction.require_personal_scope(writer)
                ownership = writer.ownership.get_owned(owner.turn.conversation_id, principal)
                self.assertIsNotNone(ownership)
                marker = "%s" if hasattr(self, "destination") else "?"
                # Fault injection into this disposable projection; its canonical
                # provenance is retained for exact restoration after the refusal.
                writer._connection.execute(
                    "DELETE FROM resource_ownerships WHERE resource_id = " + marker,
                    (owner.turn.conversation_id,),
                )
            try:
                return publish(owner, **options)
            finally:
                with self.reopen().session() as writer, writer.transaction() as scope:
                    writer.ownership.create(ownership, scope=scope)

        with (
            patch.object(construction.FunctionToolTurnConstruction, "publish", missing),
            patch.object(
                flow,
                "_invoke_bound_construction_operator",
                wraps=flow._invoke_bound_construction_operator,
            ) as operator,
        ):
            turn = self.execute()
        self.assertEqual(turn.reason_code, "function_tool_response_withheld")
        self.assertIsNone(turn.output_message_id)
        operator.assert_not_called()

    def test_changed_observation_after_gate_is_rejected_inside_publication_transaction(self):
        def change(turn):
            with self.reopen().session() as writer, writer.transaction():
                writer.events.append(
                    event_type=construction.SEQUENTIAL_OBSERVATION_CLAIM_EVENT_TYPE,
                    source="fixture.invalid_observation",
                    actor_id=None,
                    payload={"invocation_id": turn.agent_run_invocation_id},
                )

        self.assert_changed_before_commit(change)

    def test_filter_disabled_after_gate_cannot_publish_through_the_writer(self):
        def change(turn):
            disable_plugin(
                home=self.home,
                plugin_id=RESPONSE_CONSTRUCTION_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )

        self.assert_changed_before_commit(change)

    def test_bound_memory_filter_revocation_before_publication_blocks_output(self):
        self.assert_changed_before_commit(
            lambda turn: disable_plugin(
                home=self.home,
                plugin_id=RESPONSE_CONSTRUCTION_PLUGIN_ID,
                command_origin="local.cli",
                storage_provider=self.reopen(),
            )
        )

    def assert_changed_before_commit(self, change):
        custody = self.consume()
        original = completion.sequential_turn_session

        @contextmanager
        def changed(provider, **options):
            if not options.get("readonly"):
                change(custody._turn)
            with original(provider, **options) as current:
                yield current

        with (
            patch.object(completion, "sequential_turn_session", changed),
            patch(
                "branespace.app.services.agents.sessions.personal.sequential_completion."
                "prepare_text_blocks_content"
            ) as store,
            patch.object(
                flow,
                "_invoke_bound_construction_operator",
                wraps=flow._invoke_bound_construction_operator,
            ) as operator,
        ):
            turn = self.execute(custody)
        self.assertEqual(turn.state.value, "outcome_unknown")
        self.assertEqual(turn.reason_code, "function_tool_turn_publication_unknown")
        self.assertIsNone(turn.output_message_id)
        self.assertEqual(operator.call_count, 1)
        store.assert_not_called()

    def test_lost_commit_acknowledgement_reads_one_output_without_filter_or_worker_replay(self):
        original = completion.sequential_turn_session
        lost = []

        @contextmanager
        def lose(provider, **options):
            with original(provider, **options) as current:
                yield current
                turn = current.turns.get(options["claimed"].turn_id)
            if not options.get("readonly") and turn.state.value == "completed":
                lost.append(turn)
                raise TransactionCommitOutcomeUnknownError(
                    "synthetic publication acknowledgement loss"
                )

        with (
            patch.object(completion, "sequential_turn_session", lose),
            patch.object(
                flow,
                "_invoke_bound_construction_operator",
                wraps=flow._invoke_bound_construction_operator,
            ) as operator,
        ):
            turn = self.execute()
        self.assert_completed(turn, "Before [link removed] after")
        self.assertEqual(lost, [turn])
        self.assertEqual(operator.call_count, 1)
        with self.assertRaises(RuntimeError):
            execute_function_tool_cli_turn(self.custody)
        self.assertEqual(len(self.source.requests()), 1)


class SQLiteConstructionTests(SelectedConstructionContract, unittest.TestCase):
    def setUp(self):
        self.setup_construction(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConstructionTests(SelectedConstructionContract, unittest.TestCase):
    def setUp(self):
        self.setup_construction(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class ConstructionProfileContract(SelectedConstructionFixture):
    test_explicit_zero_stage_publishes_once_without_a_raw_preview = (
        SelectedConstructionContract.test_explicit_zero_stage_publishes_once_without_a_raw_preview
    )
    test_selected_filter_changes_the_published_answer = (
        SelectedConstructionContract.test_selected_filter_changes_the_published_answer
    )

    def test_signed_web_consent_publishes_filtered_text_through_private_http(self):
        SelectedConstructionContract.test_signed_web_consent_publishes_filtered_text_through_private_http(
            self
        )

    def test_input_artifact_keeps_its_bytes_while_the_answer_is_filtered(self):
        self.with_attachment = True
        self.assert_completed(self.execute(), "Before [link removed] after")
        artifacts = [
            block for block in self.source.requests()[0]["input"] if block["type"] == "artifact"
        ]
        self.assertEqual(len(artifacts), 1)
        self.assertEqual(artifacts[0]["content_object_id"], self.attachment.content_object_id)
        self.assertEqual(base64.b64decode(artifacts[0]["data"]), self.attachment_content)


class SQLiteContextualConstructionTests(ConstructionProfileContract, unittest.TestCase):
    execution_profile = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE

    def setUp(self):
        self.setup_construction(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextualConstructionTests(ConstructionProfileContract, unittest.TestCase):
    execution_profile = OPTIONAL_CONTEXT_FUNCTION_TOOLS_PROFILE

    def setUp(self):
        self.setup_construction(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class SQLiteInstructionConstructionTests(SQLiteContextualConstructionTests):
    execution_profile = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE


class PostgreSQLInstructionConstructionTests(PostgreSQLContextualConstructionTests):
    execution_profile = INSTRUCTION_CONTEXT_FUNCTION_TOOLS_PROFILE


class SQLiteUnifiedConstructionTests(SQLiteContextualConstructionTests):
    execution_profile = UNIFIED_FUNCTION_TOOLS_PROFILE


class PostgreSQLUnifiedConstructionTests(PostgreSQLContextualConstructionTests):
    execution_profile = UNIFIED_FUNCTION_TOOLS_PROFILE
