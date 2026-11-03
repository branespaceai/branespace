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
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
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
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)
from tests.integration.agents.function_tools.storage.test_launch import (
    PostgreSQLLaunchTests,
    SelectedLaunchContract,
)
from tests.integration.agents.function_tools.storage.test_model import existing
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

WORKER = """
def handle(request, context):
    result = context.search_bound_web(query='Synthetic selected-storage search')
    if result['answer'] != 'Synthetic native answer':
        raise RuntimeError('unexpected native search response')
    return {'schema_version': 1, 'output': [{'type': 'text', 'text': 'Search checked.'}]}
"""


@contextmanager
def closed_native_currentness():
    with patch.object(
        FunctionToolRunCurrentness, "native_tool_effect_currentness",
        FunctionToolRunCurrentness._native_tool_effect_currentness_closed,
    ):
        yield


@contextmanager
def closed_native_intent():
    from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
        SequentialAgentMoveLifecycleOwner,
    )

    with patch.object(
        SequentialAgentMoveLifecycleOwner, "_native_intent_command",
        SequentialAgentMoveLifecycleOwner._prepare_native_intent_command,
    ):
        yield


class SelectedWebSearchContract(SelectedWorkerFixture):
    consume = SelectedLaunchContract.consume

    def test_closed_native_intent_preserves_actual_worker_and_independent_readback(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        apply = RunStorage.start_native_move
        seen = []

        def observe(owner, command, *, phase):
            result = apply(owner, command, phase=phase)
            self.assertIs(result.command, command)
            self.assertEqual(result.move.sequence, len(command.prefix) + 1)
            self.assertIs(result.move.state, MoveState.RUNNING)
            seen.append(result)
            return result

        custody = self.consume()
        with closed_native_intent(), patch.object(RunStorage, "start_native_move", observe):
            result = execute_function_tool_cli_launch(custody)
        self.assert_search_completed(result)
        self.assertEqual(len(seen), 1)

    def test_closed_native_intent_outer_catch_cannot_commit_a_failed_fragment(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        with self.reopen().session(readonly=True) as reader:
            runtime_type = type(reader.runtime)
        create, writer = runtime_type.create_move, RunStorage.native_intent_writer
        inserted, caught = [], []

        def fail(store, **values):
            inserted.append(create(store, **values))
            raise OSError("synthetic owned Move insertion failure")

        @contextmanager
        def catch(owner):
            with writer(owner) as phase:
                try:
                    yield phase
                except OSError:
                    caught.append(True)

        with (closed_native_intent(), patch.object(runtime_type, "create_move", fail),
              patch.object(RunStorage, "native_intent_writer", catch)):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(caught, [True])
        self.assertEqual(len(inserted), 1)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(inserted[0].run_id), ())

    def test_closed_native_intent_refuses_changed_original_native_witness(self):
        from branespace.data_layer.agent_custody.model_start import native

        custody = self.consume()
        read = native._require_parents
        mutations, commands = [], []

        def changed(session, command, *, dialect):
            read(session, command, dialect=dialect)
            commands.append(command)
            mutations.append(session.events.append(
                event_type="fixture.native_intent.unowned_mutation", actor_id="fixture",
                source="fixture", payload={"attempt": "must_roll_back"},
            ))

        with closed_native_intent(), patch.object(native, "_require_parents", changed):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(len(mutations), 1)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(commands[0].run_id), ())
            self.assertIsNone(reader.events.get_event(mutations[0].id))

    def test_closed_native_intent_false_cleanup_withholds_provider_after_commit(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        writer = RunStorage.native_intent_writer
        sessions = []

        @contextmanager
        def unconfirmed(owner):
            provider_type = type(owner.provider)
            phase_session = provider_type.phase_session

            @contextmanager
            def changed(provider, **options):
                with phase_session(provider, **options) as native:
                    yield native
                if sessions and native._session is sessions[-1]:
                    native._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with patch.object(provider_type, "phase_session", changed), writer(owner) as phase:
                sessions.append(phase.session)
                yield phase

        with closed_native_intent(), patch.object(RunStorage, "native_intent_writer", unconfirmed):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertEqual(len(sessions), 1)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_moves_for_run(result.run_id)), 1)

    def test_closed_native_intent_preserves_substituted_ledger_callback(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        initialize = SequentialNativeToolMoveFacts.__init__
        calls = []

        def substituted(owner, **values):
            initialize(owner, **values)
            original = owner._ledger_for_phase

            def ledger(phase):
                calls.append(phase.operation)
                return original(phase)

            owner._ledger_for_phase = ledger

        with (closed_native_intent(),
              patch.object(SequentialNativeToolMoveFacts, "__init__", substituted),
              patch.object(RunStorage, "start_native_move",
                           side_effect=AssertionError("custom ledger must stay generic"))):
            result = execute_function_tool_cli_launch(custody)
        self.assert_search_completed(result)
        self.assertIn("move.intent", calls)
        self.assertIn("move.intent.readback", calls)

    def test_closed_native_intent_unconfirmed_readback_withholds_provider_after_commit(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        read = RunStorage.read
        sessions = []

        @contextmanager
        def unconfirmed(owner, operation):
            if operation != "move.intent.readback":
                with read(owner, operation) as phase:
                    yield phase
                return
            provider_type = type(owner.provider)
            phase_session = provider_type.phase_session

            @contextmanager
            def changed(provider, **options):
                with phase_session(provider, **options) as native:
                    yield native
                if sessions and native._session is sessions[-1]:
                    native._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            with patch.object(provider_type, "phase_session", changed), read(owner, operation) as phase:
                sessions.append(phase.session)
                yield phase

        with closed_native_intent(), patch.object(RunStorage, "read", unconfirmed):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertEqual(len(sessions), 1)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(len(reader.runtime.list_moves_for_run(result.run_id)), 1)

    def test_closed_native_intent_checks_revocation_after_writer_wait(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        writer = RunStorage.native_intent_writer
        revoked = []

        @contextmanager
        def waited(owner):
            self.revoke_search()
            revoked.append(True)
            with writer(owner) as phase:
                yield phase

        with closed_native_intent(), patch.object(RunStorage, "native_intent_writer", waited):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(revoked, [True])
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(result.run_id), ())

    def test_closed_native_intent_rejects_wrapper_backing_before_callback_execution(self):
        from collections.abc import Mapping
        from dataclasses import fields
        from types import MappingProxyType

        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        custody = self.consume()
        apply = RunStorage.start_native_move
        calls, attempted = [], []

        class Trap(Mapping):
            def __getitem__(self, key):
                calls.append("getitem")
                raise AssertionError("caller mapping entered native custody")

            def __iter__(self):
                calls.append("iter")
                return iter(())

            def __len__(self):
                calls.append("len")
                return 0

        def substituted(owner, command, *, phase):
            value = object.__new__(type(command))
            for field in fields(command):
                object.__setattr__(value, field.name, getattr(command, field.name))
            altered = dict(command.move_metadata)
            altered["delegation_revision_at_admission"] = True
            object.__setattr__(value, "move_metadata", altered)
            with self.assertRaises(ValueError):
                value.detached_for_apply()
            object.__setattr__(value, "move_metadata", command.move_metadata)
            object.__setattr__(value, "intent_fields", MappingProxyType(Trap()))
            attempted.append(command.run_id)
            return apply(owner, value, phase=phase)

        with closed_native_intent(), patch.object(RunStorage, "start_native_move", substituted):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(calls, [])
        self.assertEqual(len(attempted), 1)
        self.assertFalse(self.source.native_calls.exists())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(attempted[0]), ())

    def test_closed_native_currentness_preserves_actual_worker_result(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
        from branespace.kernel.ports.tools.currentness import FunctionToolMoveCurrentnessRequest

        observe = SelectedFunctionToolCurrentness.observe_move_currentness
        observed = []

        def inspect(owner, live, **values):
            facts = observe(owner, live, **values)
            self.assertIs(type(facts.request), FunctionToolMoveCurrentnessRequest)
            self.assertEqual(facts.request.prefix_read_limit, values["callback_ordinal"] + 1)
            self.assertEqual(facts.moves[-1].id, values["move_id"])
            self.assertIsNone(live._storage._phase)
            if not values.get("delivery", False):
                observed.append(facts)
            return facts

        custody = self.consume()
        with (
            closed_native_currentness(),
            patch.object(SelectedFunctionToolCurrentness, "observe_move_currentness", inspect),
            patch.object(FunctionToolRunCurrentness, "_native_tool_effect_currentness_generic",
                         side_effect=AssertionError("unexpected generic fallback")),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assert_search_completed(result)
        self.assertEqual(len(observed), 2)

    def test_closed_native_currentness_observes_callback_native_grant_revocation(self):
        self._closed_native_callback_change("native_grant")

    def test_closed_native_currentness_observes_callback_model_grant_revocation(self):
        self._closed_native_callback_change("model_grant")

    def test_closed_native_currentness_observes_callback_turn_cancellation(self):
        self._closed_native_callback_change("cancellation")

    def test_closed_native_currentness_exposes_extra_move_beyond_original_tail(self):
        self._closed_native_callback_change("extra_move")

    def _closed_native_callback_change(self, change):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )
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
                        self, live._turn,
                    )
                else:
                    with self.reopen().session() as writer, writer.transaction() as scope:
                        if change == "extra_move":
                            previous = writer.runtime.list_moves_for_run(live._run.id)
                            self.assertEqual(len(previous), 1)
                            writer.runtime.update_move_state(
                                move_id=previous[0].id, state=MoveState.COMPLETED,
                            )
                            writer.runtime.create_move(
                                run_id=live._run.id, move_type="fixture.contradictory", payload={},
                            )
                        else:
                            authority = live._execution_facts.model_scope
                            ScopedPermissionGrantService(
                                grants=writer.scoped_permissions, events=writer.events,
                                transactions=writer,
                            ).revoke_in_current_transaction(
                                scope=scope,
                                caller_plugin_id=live._execution_facts.caller_plugin_id,
                                capability_name="model.infer", risk_class=RiskClass.HIGH,
                                authority_scope_schema_id=authority.schema_id,
                                authority_scope_digest=authority.digest, actor_id="fixture.operator",
                            )
            except Exception as error:
                mutation_errors.append(type(error).__name__)
                raise
            changed.append(change)
            return result

        custody = self.consume()
        with (
            closed_native_currentness(),
            patch.object(SelectedFunctionToolCurrentness, "observe_move_currentness", inspect),
            patch.object(RunStorage, "currentness_facts", acquired),
            patch.object(SequentialComputerCurrentnessProof,
                         "inspect_fixture_computer_currentness", mutate),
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

    def test_actual_worker_owns_revision_and_admission_phases_before_provider(self):
        revision = FunctionToolRunCurrentness.require_callback_delegation_revision
        admission = FunctionToolRunCurrentness.require_callback_admission_in_current_transaction
        membrane = bound_invocations._invoke_provider_handler_membrane
        owners, stages = [], []

        def read_revision(owner, *, storage_phase, **values):
            owner._storage.require_phase(storage_phase, scope=None)
            owners.append(owner)
            stages.append("revision")
            return revision(owner, storage_phase=storage_phase, **values)

        def admit(owner, *, storage_phase, scope, **values):
            self.assertIsNotNone(scope)
            owner._storage.require_phase(storage_phase, scope=scope)
            stages.append("admission")
            return admission(owner, storage_phase=storage_phase, scope=scope, **values)

        def effect(**values):
            self.assertEqual(len(owners), 1)
            self.assertIsNone(owners[0]._storage._phase)
            stages.append("provider")
            return membrane(**values)

        with (
            patch.object(FunctionToolRunCurrentness, "require_callback_delegation_revision", read_revision),
            patch.object(FunctionToolRunCurrentness, "require_callback_admission_in_current_transaction", admit),
            patch.object(bound_invocations, "_invoke_provider_handler_membrane", effect),
        ):
            self.assert_search_completed(execute_function_tool_cli_launch(self.consume()))
        self.assertEqual(stages, ["revision", "admission", "provider"])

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
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        delivery = FunctionToolRunCurrentness._delivery_facts
        reached = []

        def revoke(owner, **values):
            # Commit through the ordinary grant owner after settlement, before
            # the fresh delivery observation acquires its database snapshot.
            if values["role"] is SequentialMoveRole.WEB_SEARCH:
                self.revoke_search()
                reached.append(True)
            return delivery(owner, **values)

        with patch.object(FunctionToolRunCurrentness, "_delivery_facts", revoke):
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
        self._selected_launch_provider = None
        self.setup_search(test_profile.PostgreSQLProfileTests.setUp)

    reopen = PostgreSQLLaunchTests.reopen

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


class OracleWebSearchTests(_NativeWebSearchFixture, SelectedWebSearchContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerWebSearchTests(_NativeWebSearchFixture, SelectedWebSearchContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()
