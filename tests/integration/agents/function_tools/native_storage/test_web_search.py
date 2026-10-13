"""Selected consent, real worker and bound Web Search with a synthetic provider."""

import json
import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
)
from branespace.app.services.agents.runs.function_tools.execution.native_roles import (
    FunctionToolNativeRoles,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialNativeToolMoveFacts,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as TERMINAL,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage import (
    test_cancellation as cancellation_fixture,
)
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing

WORKER = """
def handle(request, context):
    result = context.search_bound_web(query='Synthetic selected-storage search')
    if result['answer'] != 'Synthetic native answer':
        raise RuntimeError('unexpected native search response')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'Search checked.'}]}
"""


class SelectedWebSearchContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    def setup_search(self, setup):
        harness = test_preparation.FunctionToolProfilePreparationTests.harness
        install = test_preparation.FunctionToolProfilePreparationTests.install_native

        def source(owner, **values):
            result = harness(owner, **(values | {"native": True}))
            result.document = replace(
                result.document,
                image_generation_provider_id=None,
                image_generation_provider_plugin_id=None,
                image_generation_model_id=None,
            )
            return result

        def provider(owner, fixture):
            fixture.native_calls = fixture.home / "synthetic-native-calls"
            handler = f"""
def handler(request, context):
    with open({str(fixture.native_calls)!r}, 'a') as log:
        log.write('web.search called\\n')
    return {{'schema_version': 1, 'answer': 'Synthetic native answer',
        'sources': [{{'url': 'https://example.com/', 'title': 'Synthetic source'}}],
        'provider_trace': {{'provider_id': request.selected_provider_id,
            'provider_plugin_id': 'ai.fixture.native',
            'request_schema': 'web.search.request.v1',
            'response_schema': 'web.search.response.v1'}}}}
"""
            if "unknown_provider" in self._testMethodName:
                handler = handler[: handler.index("    return")] + (
                    "    raise RuntimeError('synthetic uncertain effect')\n"
                )
            elif "invalid_response" in self._testMethodName:
                handler = handler[: handler.index("    return")] + "    return {'invalid': True}\n"
            install(owner, fixture, handler_source=handler)

        with (
            patch.object(existing, "WORKER_SOURCE", WORKER),
            patch.object(test_preparation.FunctionToolProfilePreparationTests, "harness", source),
            patch.object(
                test_preparation.FunctionToolProfilePreparationTests, "install_native", provider
            ),
        ):
            setup(self)

    def assert_search_completed(self, result):
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED)
            self.assertEqual(moves[0].move_type, "agent.run.web_search.v1")
            intents = reader.events.list_events_by_type(event_types=(INTENT,))
            traces = self.native_traces(reader)
            self.assertEqual((len(intents), len(traces)), (1, 1))
            evidence = json.dumps([dict(event.payload) for event in (*intents, *traces)])
            for private in (
                "Synthetic selected-storage search",
                "Synthetic native answer",
                "https://example.com/",
            ):
                self.assertNotIn(private, evidence)

    def native_traces(self, reader):
        return tuple(
            event
            for event in reader.events.list_events_by_type(event_types=(TERMINAL,))
            if event.payload.get("capability_name") == "web.search"
        )

    def revoke_search(self):
        authority = self.profile.web_search.authority_scope
        with self.reopen().session() as writer:
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=self.document.agent_provider_plugin_id,
                capability_name="web.search",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="fixture.operator",
            )

    def test_actual_worker_delivers_one_selected_search_result(self):
        self.assert_search_completed(execute_function_tool_cli_launch(self.consume()))

    def test_actual_worker_search_is_published_in_its_conversation(self):
        turn = execute_function_tool_cli_turn(self.consume())
        self.assertIs(turn.state, AgentSessionTurnState.COMPLETED)
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)

    def test_revoked_search_before_worker_has_no_move_or_effect(self):
        custody = self.consume()
        self.revoke_search()
        result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT,)), ())

    def test_revocation_immediately_before_handler_prevents_effect(self):
        membrane = bound_invocations._invoke_provider_handler_membrane
        reached = []

        def revoke(**values):
            self.revoke_search()
            reached.append(True)
            return membrane(**values)

        with patch.object(bound_invocations, "_invoke_provider_handler_membrane", revoke):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(reached, [True])
        self.assertNotEqual(result.state, "succeeded")
        self.assertFalse(self.source.native_calls.exists())

    def test_revocation_after_settlement_withholds_search_result(self):
        deliver = FunctionToolRunCurrentness.callback_delivery_is_current
        reached = []

        def revoke(owner, **values):
            self.revoke_search()
            reached.append(True)
            return deliver(owner, **values)

        with patch.object(FunctionToolRunCurrentness, "callback_delivery_is_current", revoke):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(reached, [True])
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.list_moves_for_run(result.run_id)[0].state, MoveState.COMPLETED
            )
            self.assertEqual(len(self.native_traces(reader)), 1)

    def assert_unsettled(self, result, *, terminal=False):
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.RUNNING)
            moves = reader.runtime.list_moves_for_run(result.run_id)
            self.assertEqual(len(moves), 1)
            self.assertIs(moves[0].state, MoveState.COMPLETED if terminal else MoveState.RUNNING)
            self.assertEqual(len(reader.events.list_events_by_type(event_types=(INTENT,))), 1)
            self.assertEqual(len(self.native_traces(reader)), int(terminal))

    def test_unknown_provider_effect_is_not_retried_or_settled(self):
        result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        self.assert_unsettled(result)

    def test_invalid_response_has_one_failed_move_and_no_retry(self):
        result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.list_moves_for_run(result.run_id)[0].state, MoveState.FAILED
            )
            self.assertEqual(len(self.native_traces(reader)), 1)

    def lost_acknowledgement(self, event_type):
        initialize = FunctionToolNativeRoles.__init__
        lost = []

        def alter(owner, **values):
            initialize(owner, **values)
            model = values["callbacks"]._model
            manager, events = model._transactions, model._events
            transaction = manager.transaction

            @contextmanager
            def uncertain(**options):
                with transaction(**options) as scope:
                    yield scope
                    observed = tuple(
                        event
                        for event in events.list_events_by_type(event_types=(event_type,))
                        if event_type == INTENT
                        or event.payload.get("capability_name") == "web.search"
                    )
                if observed and not lost:
                    lost.append(True)
                    raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

            self.enterContext(patch.object(manager, "transaction", uncertain))

        with patch.object(FunctionToolNativeRoles, "__init__", alter):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(lost, [True])
        return result

    def test_lost_intent_acknowledgement_never_calls_provider(self):
        result = self.lost_acknowledgement(INTENT)
        self.assertFalse(self.source.native_calls.exists())
        self.assert_unsettled(result)

    def test_lost_terminal_acknowledgement_never_repeats_effect(self):
        result = self.lost_acknowledgement(TERMINAL)
        self.assertEqual(self.source.native_calls.read_text(), "web.search called\n")
        self.assert_unsettled(result, terminal=True)

    def test_intent_rollback_leaves_no_move_fact_or_effect(self):
        append = SequentialNativeToolMoveFacts._append_intent

        def fail(owner, **values):
            append(owner, **values)
            raise RuntimeError("synthetic native intent rollback")

        with patch.object(SequentialNativeToolMoveFacts, "_append_intent", fail):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(result.state, "failed", result.reason_code)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())
            self.assertEqual(reader.events.list_events_by_type(event_types=(INTENT,)), ())
            self.assertEqual(self.native_traces(reader), ())


class SQLiteWebSearchTests(SelectedWebSearchContract, unittest.TestCase):
    def setUp(self):
        self.setup_search(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWebSearchTests(SelectedWebSearchContract, unittest.TestCase):
    def setUp(self):
        self.setup_search(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_changed_history_between_intent_and_effect_prevents_dispatch(self):
        currentness = FunctionToolRunCurrentness.native_tool_effect_currentness
        reached = []

        def altered(owner, **values):
            selected = owner._selected
            identity = replace(selected.history.identity, history_id=str(uuid4()))
            with patch.object(
                selected,
                "history",
                replace(selected.history, identity=identity, history_id=identity.history_id),
            ):
                state = currentness(owner, **values)
            reached.append(state)
            return state

        with patch.object(FunctionToolRunCurrentness, "native_tool_effect_currentness", altered):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(reached, ["outcome_unknown"])
        self.assertFalse(self.source.native_calls.exists())
        self.assert_unsettled(result)

    def test_foreign_grant_participant_between_intent_and_effect_prevents_dispatch(self):
        currentness = FunctionToolRunCurrentness.native_tool_effect_currentness
        reached = []
        with self.reopen().session() as foreign:

            def altered(owner, **values):
                with patch.object(
                    owner._selected.storage, "scoped_permissions", foreign.scoped_permissions
                ):
                    state = currentness(owner, **values)
                reached.append(state)
                return state

            with patch.object(
                FunctionToolRunCurrentness, "native_tool_effect_currentness", altered
            ):
                result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(reached, ["outcome_unknown"])
        self.assertFalse(self.source.native_calls.exists())
        self.assert_unsettled(result)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSearchCancellationTests(unittest.TestCase):
    def test_bound_search_grant_is_read_from_cancellation_session(self):
        scenario = cancellation_fixture.PostgreSQLCancellationTests(
            "test_cancellation_grants_are_read_from_its_own_session"
        )
        self.addCleanup(scenario.doCleanups)
        SelectedWebSearchContract.setup_search(
            scenario, cancellation_fixture.PostgreSQLCancellationTests.setUp
        )
        self.assertIsNotNone(scenario.document.web_search_provider_id)
        scenario.test_cancellation_grants_are_read_from_its_own_session()


if __name__ == "__main__":
    unittest.main()
