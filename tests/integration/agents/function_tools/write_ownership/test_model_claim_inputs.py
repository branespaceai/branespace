"""A complete original model claim owns inputs until its first durable write."""

import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.execution import model_claim_inputs
from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionScopeError,
)
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.models.context import test_agent_runtime


class ModelClaimInputTests(test_agent_runtime.SelectedWorkerFixture, unittest.TestCase):
    setUp = test_agent_runtime.AgentContextRuntimeTests.setUp
    prepare_owner = test_agent_runtime.AgentContextRuntimeTests.prepare_owner
    set_tool_sequence = test_agent_runtime.AgentContextRuntimeTests.set_tool_sequence
    reopen = test_agent_runtime.AgentContextRuntimeTests.reopen
    consume = test_agent_runtime.AgentContextRuntimeTests.consume
    launch = test_agent_runtime.AgentContextRuntimeTests.launch

    @contextmanager
    def claim_calls(self):
        observed = []
        previous = sys.getprofile()

        def observe(frame, event, result):
            if previous is not None:
                previous(frame, event, result)
            if (
                event == "call"
                and frame.f_code.co_filename.endswith("/model_claim_inputs.py")
                and frame.f_code.co_name in {"__init__", "retire"}
            ):
                observed.append(frame.f_code.co_name)

        sys.setprofile(observe)
        try:
            yield observed
        finally:
            sys.setprofile(previous)

    def test_real_context_turns_adopt_complete_claim_inputs(self):
        with self.claim_calls() as calls:
            test_agent_runtime.AgentContextRuntimeTests.test_two_agent_turns_compact_history_and_keep_canonical_messages(
                self
            )
        self.owner_probe = {"claim_calls": calls}
        self.assertEqual(calls, ["__init__", "retire", "__init__", "retire"])

    def test_real_claim_reads_prefix_and_both_policies_in_one_data_statement(self):
        custody = self.consume()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with meter.enabled(), meter.measure("model_claim"):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(len(self.source.requests()), 1)
        report = meter.report()
        self.assertTrue(report["valid"])
        statements = [
            call
            for call in report["calls"]
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any("/model_start/facts.py:" in site for site in call["sites"])
        ]
        data = [
            call
            for call in statements
            if any("/model_start/rowsets.py:" in site for site in call["sites"])
        ]
        self.assertEqual(len(data), 1)
        # Admission/exit witnesses stay separate. No old prefix, parent or
        # policy acquisition remains inside the fixed claim's data read.
        for call in statements:
            self.assertFalse(
                any(
                    "/graph_sets/run_policy.py:" in site or "acquire_model_prefix" in site
                    for site in call["sites"]
                )
            )

    def test_original_claim_getters_borrow_checkpoint_and_retirement_checks_native(self):
        custody = self.consume()
        calls = {"getters": 0, "getter_native": 0, "retirement_native": 0}
        previous = sys.getprofile()
        require = model_claim_inputs._ClaimInputs.require.__code__
        retire = model_claim_inputs._ClaimInputs.retire.__code__

        def observe(frame, event, result):
            if previous is not None:
                previous(frame, event, result)
            if event != "call":
                return
            if frame.f_code is require:
                calls["getters"] += 1
            elif frame.f_code.co_name == "require_phase_unchanged":
                if frame.f_back.f_code is require:
                    calls["getter_native"] += 1
                elif frame.f_back.f_code is retire:
                    calls["retirement_native"] += 1

        sys.setprofile(observe)
        try:
            result = execute_function_tool_cli_turn(custody)
        finally:
            sys.setprofile(previous)
        self.assertEqual(result.state.value, "completed")
        self.assertGreater(calls["getters"], 2)
        self.assertEqual(calls["getter_native"], 0)
        self.assertEqual(calls["retirement_native"], 1)
        self.assertEqual(len(self.source.requests()), 1)

    def test_substituted_current_policy_reader_keeps_ordinary_claim_dispatch(self):
        custody = self.consume()
        writer, called = RunStorage.model_start_writer, []

        @contextmanager
        def substituted(storage):
            with writer(storage) as phase:
                policy = phase.session.agent_run_policy
                with patch.object(policy, "inspect", wraps=policy.inspect) as reader:
                    yield phase
                called.append(reader.call_count)

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            patch.object(RunStorage, "model_start_writer", substituted),
            meter.enabled(),
            meter.measure("ordinary_claim"),
        ):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(len(called), 1)
        self.assertGreater(called[0], 0)
        report = meter.report()
        self.assertTrue(report["valid"])
        self.assertFalse(
            any(
                call["method"] == "execute"
                and any("/model_start/rowsets.py:" in site for site in call["sites"])
                for call in report["calls"]
            )
        )

    def test_two_model_rounds_keep_complete_tool_prefix_and_steering(self):
        with self.claim_calls() as calls:
            test_agent_runtime.AgentContextRuntimeTests.test_settled_tool_exchange_is_compacted_without_replaying_the_tool(
                self
            )
        self.owner_probe = {"claim_calls": calls}
        self.assertEqual(calls, ["__init__", "retire", "__init__", "retire"])

    def assert_no_moves(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            turn = reader.turns.get(self.turn.turn_id)
            self.assertIsNotNone(turn.run_id)
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())
        self.assertEqual(self.source.requests(), [])

    def test_cancellation_committed_before_writer_refuses_fresh_claim(self):
        capture, changed = model_claim_inputs.capture_claim_inputs, []

        def before_acquisition(bound):
            result = capture(bound)
            if result is not None and not changed:
                self.assertIsNone(bound._storage._phase)
                changed.append(
                    self.sessions.cancel_turn(
                        session_id=self.turn.conversation_id,
                        turn_id=self.turn.turn_id,
                        command_origin="local.cli",
                        authority_scope=f"app_home:{self.home}",
                        idempotency_key=str(uuid4()),
                    )
                )
            return result

        custody = self.consume()
        with (
            patch.object(model_claim_inputs, "capture_claim_inputs", before_acquisition),
            self.claim_calls() as calls,
        ):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(len(changed), 1)
        self.assertNotEqual(result.state.value, "completed")
        self.assertEqual(calls, ["__init__"])
        self.assert_no_moves()

    def test_self_restoring_custom_lookup_keeps_whole_ordinary_claim(self):
        capture, reached = model_claim_inputs.capture_claim_inputs, []
        lookup = _BoundFunctionToolModel.__getattribute__

        def custom(bound, name):
            if name == "require_current":
                reached.append(object.__getattribute__(bound, "_storage")._phase is not None)
                _BoundFunctionToolModel.__getattribute__ = lookup
            return lookup(bound, name)

        def before_acquisition(bound):
            self.enterContext(patch.object(_BoundFunctionToolModel, "__getattribute__", custom))
            return capture(bound)

        custody = self.consume()
        with (
            patch.object(model_claim_inputs, "capture_claim_inputs", before_acquisition),
            self.claim_calls() as calls,
        ):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(reached, [True])
        self.assertEqual(calls, [])
        self.assertEqual(len(self.source.requests()), 1)

    def test_rolled_back_mutation_invalidates_complete_claim_inputs(self):
        parents, mutations, refused = model_claim_inputs._ClaimInputs.parents, [], []

        def changed(owner, admission):
            result = parents(owner, admission)
            session = owner.phase.session
            connection = session._connection
            connection.execute("SAVEPOINT model_claim_probe").close()
            event = session.events.append(
                event_type="fixture.model_claim_mutated",
                source="fixture.model_claim",
                actor_id=None,
                payload={},
            )
            self.assertEqual(session.events.get_event(event.id), event)
            mutations.append(event.id)
            connection.execute("ROLLBACK TO SAVEPOINT model_claim_probe").close()
            connection.execute("RELEASE SAVEPOINT model_claim_probe").close()
            self.assertIsNone(session.events.get_event(event.id))
            try:
                owner.require()
            except TransactionScopeError:
                refused.append(True)
                raise
            return result

        custody = self.consume()
        with (
            patch.object(model_claim_inputs._ClaimInputs, "parents", changed),
            self.claim_calls() as calls,
        ):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(len(mutations), 1)
        self.assertEqual(refused, [True])
        self.assertNotEqual(result.state.value, "completed")
        self.assertEqual(calls, ["__init__"])
        self.assert_no_moves()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(mutations[0]))

    def _storage_callback_mutation_refuses_claim(self, kind, name):
        original, changed = getattr(kind, name), []

        def callback(owner, *args, **kwargs):
            phase = owner if kind is RunStoragePhase else args[0]
            session = phase.session
            native = session.transactions._storage_phase
            if not changed and getattr(native, "_model_claim_host_inputs", None) is not None:
                changed.append(True)
                connection = session._connection
                connection.execute("SAVEPOINT claim_callback").close()
                connection.execute(
                    "UPDATE native_stat_metrics SET label=label WHERE metric_id='ai.tokens.input'"
                ).close()
                connection.execute("ROLLBACK TO SAVEPOINT claim_callback").close()
                connection.execute("RELEASE SAVEPOINT claim_callback").close()
            return original(owner, *args, **kwargs)

        custody = self.consume()
        with patch.object(kind, name, callback), self.claim_calls() as calls:
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(changed, [True])
        self.assertEqual(calls, ["__init__"])  # Refused by the getter, before retirement.
        self.assertNotEqual(result.state.value, "completed")
        self.assert_no_moves()

    def test_substituted_storage_phase_callback_keeps_fresh_mutation_check(self):
        self._storage_callback_mutation_refuses_claim(RunStorage, "require_phase")

    def test_substituted_phase_require_callback_keeps_fresh_mutation_check(self):
        self._storage_callback_mutation_refuses_claim(RunStoragePhase, "require")

    def _committed_claim_failure(self, error):
        writer, failed = RunStorage.model_start_writer, []

        @contextmanager
        def unacknowledged(storage):
            with writer(storage) as phase:
                yield phase
            failed.append(True)
            raise error("synthetic model claim acknowledgement failure")

        custody = self.consume()
        with (
            patch.object(RunStorage, "model_start_writer", unacknowledged),
            self.claim_calls() as calls,
        ):
            result = execute_function_tool_cli_turn(custody)
        self.assertEqual(failed, [True])
        self.assertEqual(calls, ["__init__", "retire"])
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            turn = reader.turns.get(self.turn.turn_id)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual([item.state.value for item in moves], ["running"])
        self.assertTrue(custody._closed)

    def test_lost_claim_acknowledgement_preserves_one_running_move(self):
        self._committed_claim_failure(TransactionCommitOutcomeUnknownError)

    def test_claim_cleanup_failure_preserves_one_running_move(self):
        self._committed_claim_failure(TransactionCommittedCleanupError)
