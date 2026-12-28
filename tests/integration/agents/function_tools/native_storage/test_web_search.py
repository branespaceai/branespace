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
from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    SelectedFunctionToolCurrentness,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialNativeToolMoveFacts,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE as TERMINAL,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE as INTENT,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.native_storage import (
    test_cancellation as cancellation_fixture,
)
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import SelectedLaunchContract
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

WORKER = """
def handle(request, context):
    result = context.search_bound_web(query='Synthetic selected-storage search')
    if result['answer'] != 'Synthetic native answer':
        raise RuntimeError('unexpected native search response')
    context.settled_result_context(role='web_search', operation_ordinal=1)
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'Search checked.'}]}
"""


def _before_phase_ledger(callback):
    initialize = SequentialNativeToolMoveFacts.__init__

    def substituted(owner, **values):
        initialize(owner, **values)
        original = owner._ledger_for_phase

        def ledger(phase):
            callback(phase)
            return original(phase)

        owner._ledger_for_phase = ledger

    return patch.object(SequentialNativeToolMoveFacts, "__init__", substituted)


class SelectedWebSearchContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    @contextmanager
    def _snapshot_without_provider_call(self):
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            yield reader

    def test_native_intent_refuses_changed_original_native_witness(self):
        from branespace.data_layer.common.agent_custody.model_start import native

        custody = self.consume()
        read = native._require_parents
        mutations, commands = [], []

        def changed(session, command, *, dialect):
            read(session, command, dialect=dialect)
            commands.append(command)
            mutations.append(
                session.events.append(
                    event_type="fixture.native_intent.unowned_mutation",
                    actor_id="fixture",
                    source="fixture",
                    payload={"attempt": "must_roll_back"},
                )
            )

        with patch.object(native, "_require_parents", changed):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(mutations), 1)
        with self._snapshot_without_provider_call() as reader:
            self.assertEqual(reader.runtime.list_moves_for_run(commands[0].run_id), ())
            self.assertIsNone(reader.events.get_event(mutations[0].id))

    def test_native_intent_preserves_substituted_ledger_callback(self):
        custody = self.consume()
        calls = []

        def observe(phase):
            calls.append(phase.operation)

        start, claims = RunStorage.start_native_move, []

        def claim(owner, command, *, phase):
            claims.append(command)
            return start(owner, command, phase=phase)

        with (
            _before_phase_ledger(observe),
            patch.object(RunStorage, "start_native_move", claim),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assert_search_completed(result)
        self.assertIn("move.intent", calls)
        self.assertIn("move.terminal", calls)
        self.assertEqual(len(claims), 1)

    def test_native_currentness_observes_callback_native_grant_revocation(self):
        self._native_callback_change("native_grant")

    def test_native_currentness_observes_callback_turn_cancellation(self):
        self._native_callback_change("cancellation")

    def test_native_currentness_exposes_extra_move_beyond_original_tail(self):
        self._native_callback_change("extra_move")

    def _native_callback_change(self, change):
        from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
            SequentialComputerCurrentnessProof,
        )

        observe = SelectedFunctionToolCurrentness.observe_move_currentness
        computer = SequentialComputerCurrentnessProof.inspect_fixture_computer_currentness
        acquire = RunStorage.currentness_facts
        current, changed, mutation_errors, prefixes = [], [], [], []

        def acquired(owner, request):
            facts = acquire(owner, request)
            prefixes.append((request.callback_ordinal, len(facts.moves)))
            return facts

        def inspect(owner, live, **values):
            current.append(live)
            try:
                return observe(owner, live, **values)
            finally:
                current.pop()

        def mutate(owner, **values):
            result = computer(owner, **values)
            if not current or changed:
                return result
            live = current[-1]
            self.assertIsNone(live._storage._phase)
            try:
                if change == "native_grant":
                    self.revoke_search()
                elif change == "cancellation":
                    cancellation_fixture.SelectedCancellationContract.request_turn_cancellation(
                        self,
                        live._turn,
                    )
                else:
                    with self.reopen().session() as writer, writer.transaction() as scope:
                        if change == "extra_move":
                            previous = writer.runtime.list_moves_for_run(live._run.id)
                            self.assertEqual(len(previous), 1)
                            writer.runtime.update_move_state(
                                move_id=previous[0].id,
                                state=MoveState.COMPLETED,
                            )
                            writer.runtime.create_move(
                                run_id=live._run.id,
                                move_type="fixture.contradictory",
                                payload={},
                            )
                        else:
                            authority = live._execution_facts.model_scope
                            ScopedPermissionGrantService(
                                grants=writer.scoped_permissions,
                                events=writer.events,
                                transactions=writer,
                            ).revoke_in_current_transaction(
                                scope=scope,
                                caller_plugin_id=live._execution_facts.caller_plugin_id,
                                capability_name="model.infer",
                                risk_class=RiskClass.HIGH,
                                authority_scope_schema_id=authority.schema_id,
                                authority_scope_digest=authority.digest,
                                actor_id="fixture.operator",
                            )
            except Exception as error:
                mutation_errors.append(type(error).__name__)
                raise
            changed.append(change)
            return result

        custody = self.consume()
        with (
            patch.object(SelectedFunctionToolCurrentness, "observe_move_currentness", inspect),
            patch.object(RunStorage, "currentness_facts", acquired),
            patch.object(
                SequentialComputerCurrentnessProof, "inspect_fixture_computer_currentness", mutate
            ),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(mutation_errors, [])
        self.assertEqual(changed, [change])
        self.assertNotEqual(result.state, "succeeded")
        self.assertFalse(self.source.native_calls.exists())
        if change == "extra_move":
            self.assertEqual(prefixes, [(1, 1), (1, 2)])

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
            return ScopedPermissionGrantService(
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
        write, lost = RunStorage.write, []
        target = "move.intent" if event_type == INTENT else "move.terminal"

        @contextmanager
        def uncertain(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if operation == target and not lost:
                lost.append(operation)
                raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with patch.object(RunStorage, "write", uncertain):
            result = execute_function_tool_cli_launch(self.consume())
        self.assertEqual(lost, [target])
        return result


class SQLiteWebSearchTests(SelectedWebSearchContract, unittest.TestCase):
    def setUp(self):
        self.setup_search(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWebSearchTests(SelectedWebSearchContract, unittest.TestCase):
    def setUp(self):
        self._selected_launch_provider = None
        self.setup_search(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_launch.PostgreSQLLaunchTests.reopen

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


class _NativeWebSearchFixture(_NativeFactsFixture):
    def setUp(self):
        self.setup_search(type(self).setup_selected_fixture)


class MySQLWebSearchTests(_NativeWebSearchFixture, SelectedWebSearchContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleWebSearchTests(
    _NativeWebSearchFixture, SelectedWebSearchContract, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerWebSearchTests(
    _NativeWebSearchFixture, SelectedWebSearchContract, SQLServerRestoreFixture
):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()
