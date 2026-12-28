"""A complete original model claim owns inputs until its first durable write."""

import sys
import unittest
from contextlib import contextmanager
from unittest.mock import patch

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
    TransactionCommittedCleanupError,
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

    def _execute_claim(self, custody, substitution):
        with substitution, self.claim_calls() as calls:
            result = execute_function_tool_cli_turn(custody)
        return result, calls

    def _assert_two_claims(self, turns):
        with self.claim_calls() as calls:
            turns(self)
        self.owner_probe = {"claim_calls": calls}
        self.assertEqual(calls, ["__init__", "retire", "__init__", "retire"])

    def test_two_model_rounds_keep_complete_tool_prefix_and_steering(self):
        self._assert_two_claims(
            test_agent_runtime.AgentContextRuntimeTests.test_settled_tool_exchange_is_compacted_without_replaying_the_tool
        )

    def assert_no_moves(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            turn = reader.turns.get(self.turn.turn_id)
            self.assertIsNotNone(turn.run_id)
            self.assertEqual(reader.runtime.list_moves_for_run(turn.run_id), ())
        self.assertEqual(self.source.requests(), [])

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

        result, calls = self._execute_claim(
            self.consume(),
            patch.object(model_claim_inputs, "capture_claim_inputs", before_acquisition),
        )
        self.assertEqual(result.state.value, "completed")
        self.assertEqual(reached, [True])
        self.assertEqual(calls, [])
        self.assertEqual(len(self.source.requests()), 1)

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

        result, calls = self._execute_claim(self.consume(), patch.object(kind, name, callback))
        self.assertEqual(changed, [True])
        self.assertEqual(calls, ["__init__"])  # Refused by the getter, before retirement.
        self.assertNotEqual(result.state.value, "completed")
        self.assert_no_moves()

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
        result, calls = self._execute_claim(
            custody, patch.object(RunStorage, "model_start_writer", unacknowledged)
        )
        self.assertEqual(failed, [True])
        self.assertEqual(calls, ["__init__", "retire"])
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertEqual(self.source.requests(), [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            turn = reader.turns.get(self.turn.turn_id)
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual([item.state.value for item in moves], ["running"])
        self.assertTrue(custody._closed)

    def test_claim_cleanup_failure_preserves_one_running_move(self):
        self._committed_claim_failure(TransactionCommittedCleanupError)
