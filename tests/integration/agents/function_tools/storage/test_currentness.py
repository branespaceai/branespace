"""Selected persistence joined to actual worker, Profile and initial Run custody."""

import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.function_tools.execution.coordinator import _semantic
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
    SequentialExecutionLifecycleCurrentnessPhase,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.transactions import (
    runtime_currentness_transaction,
)
from branespace.app.services.agents.runs.sequential.execution.host.session_values import (
    _resolved_model_layout,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveRole,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage import test_model as model_fixture
from tests.integration.extensions.runtime_agents.worker_protocol_fixtures import (
    RecordingHostCallbacks,
)


class ModelEnvelope(RecordingHostCallbacks):
    """Fixture text sealing/framing only; real worker affinity, effect and delivery checks."""

    def __init__(self, test):
        super().__init__()
        self.test, self.frames = test, []

    def invoke_bound_tool_model_inference(self, *, operation_ordinal, payload):
        test = self.test
        layout = _resolved_model_layout(
            to_json_compatible(payload["layout"]),
            base_text=test.request.text_goals,
            memory_text=(),
            transient_text=(),
            memory_move=None,
        )
        result = test.moves.invoke(
            layout=layout,
            generation=dict(payload["generation"]),
            transcript=test.custody.transcript_handle(),
        )
        if not test.outer.callback_delivery_is_current(
            role=SequentialMoveRole.MODEL_INFERENCE,
            callback_ordinal=result.move.sequence,
            move_id=result.move.id,
        ):
            raise RuntimeError("fixture frame delivery denied")
        frame = {
            "schema_id": "agent.run.sequential.model_callback_result.v2",
            "schema_version": 2,
            "transcript_ordinal": 1,
            "response_kind": "assistant",
            "assistant_text": result.response.result.text,
            "stop_reason": result.response.result.stop_reason,
        }
        self.frames.append(frame)
        return frame


class SelectedWorkerFixture(model_fixture.SelectedModelFixture):
    def setup_worker(self, setup):
        with patch.object(model_fixture.existing, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
            setup(self)

    def worker_session(self):
        self.worker = launch_agent_run_sequential_worker(
            app_home=self.home, recipe=self.profile.agent.worker_recipe
        )
        self.addCleanup(self.worker.terminate)
        self.session_id = str(uuid4())
        computer = self.prepared.computer
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=self.home,
            plugin_source_roots=self.profile.source_roots,
            mounted_runtime=self.profile.mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=self.claim.binding,
            authority_scope=self.claim.authority_scope,
        )
        self.live_arguments = dict(
            profile=self.profile,
            claim=self.claim,
            computer_proof=proof,
            worker=self.worker,
            session_id=self.session_id,
            storage=self.storage,
            expected_history=self.history,
            execution_facts=self.prepared.execution_facts,
        )
        live = FunctionToolRunCurrentness(**self.live_arguments)
        self.addCleanup(live.close)
        return self.worker, live

    def current_boundary(self, scope, selected):
        return self.outer.read_current_boundary(scope, selected)

    def execute(self, *, session_id=None):
        self.request = AgentRunRequest.from_sequential_payload(
            self.prepared.prepare_result.plan.payload["request"]
        )
        self.envelope = ModelEnvelope(self)
        semantic = _semantic(
            self.prepared,
            self.claim,
            self.computer_plan,
            self.request,
            self.custody,
            self.session_id if session_id is None else session_id,
        )
        return self.worker.execute(semantic_input=semantic, host_callbacks=self.envelope)


class SelectedWorkerContract(SelectedWorkerFixture):
    def test_actual_worker_ready_checks_selected_turn_and_profile_without_effect(self):
        self.arrange()
        with runtime_currentness_transaction(self.storage) as scope:
            evidence = self.outer.read_current_boundary(scope, ())
        self.assertIs(evidence.runtime, self.profile.agent.generation)
        self.assertEqual(self.outer._turn, self.claim_turn())
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move(self):
        self.arrange()
        self.execute()
        self.assertEqual(len(self.requests()), 1)
        (move,) = self.durable_moves()
        self.assertEqual(move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.envelope.frames), 1)
        self.assertEqual(
            self.envelope.frames[0]["assistant_text"], model_fixture.existing.PRIVATE_OUTPUT
        )
        # This callback proof does not claim aggregate terminalization/publication.
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(self.claim.run.id).state.value, "running")

    def test_ready_worker_cannot_authorize_an_out_of_session_model_effect(self):
        self.arrange()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_terminated_worker_revokes_the_ready_boundary(self):
        self.arrange()
        self.worker.terminate()
        with (
            runtime_currentness_transaction(self.storage) as scope,
            self.assertRaises(FunctionToolSessionUnavailable),
        ):
            self.outer.read_current_boundary(scope, ())
        self.assertEqual(self.requests(), [])

    def test_wrong_semantic_session_never_admits_a_move(self):
        self.arrange()
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute(session_id=str(uuid4()))
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.envelope.frames, [])

    def test_fresh_revocation_prevents_worker_model_effect(self):
        self.arrange()
        self.revoke_model()
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.requests(), [])

    def test_revocation_after_settlement_withholds_worker_frame(self):
        self.arrange()
        deliver = self.outer.callback_delivery_is_current

        def revoke(**values):
            self.revoke_model()
            return deliver(**values)

        with (
            patch.object(self.outer, "callback_delivery_is_current", revoke),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.durable_moves()[0].state, MoveState.COMPLETED)
        self.assertEqual(self.envelope.frames, [])

    def test_cancelled_turn_prevents_new_worker_effect(self):
        self.arrange()
        self.sessions.cancel_turn(
            session_id=self.turn.conversation_id,
            turn_id=self.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_changed_history_never_inherits_worker_custody(self):
        self.arrange()
        self.outer._selected.history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_replaced_participant_cannot_join_retained_currentness(self):
        self.arrange()
        with (
            self.reopen().session() as foreign,
            patch.object(self.storage, "scoped_permissions", foreign.scoped_permissions),
            self.assertRaises(AgentRunSequentialWorkerUnavailableError),
        ):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_canonical_second_turn_identity_is_not_hidden_by_projection(self):
        self.arrange()
        with self.storage.transaction():
            rows = self.storage.function_tool_turns.for_run(
                job_id=self.claim.job.id, run_id=self.claim.run.id
            )
            bound = next(
                e for e in rows.lifecycle if e.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
            )
            self.storage.events.append(
                event_type=bound.event_type,
                source=bound.source,
                actor_id=bound.actor_id,
                payload=dict(bound.payload) | {"turn_id": str(uuid4())},
            )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_missing_projection_cannot_erase_canonical_turn_custody(self):
        self.arrange()
        with self.storage.transaction():
            # Corrupt only this disposable projection; canonical facts remain.
            placeholder = (
                "?" if self.storage._connection.__class__.__module__ == "sqlite3" else "%s"
            )
            self.storage._connection.execute(
                "DELETE FROM conversation_agent_turns WHERE turn_id = " + placeholder,
                (self.turn.turn_id,),
            )
        with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
            self.execute()
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())

    def test_retained_scope_is_unusable_after_the_admission_writer_ends(self):
        self.arrange()
        with runtime_currentness_transaction(self.storage) as scope:
            self.outer.read_current_boundary(scope, ())
        with self.assertRaises(TransactionScopeError):
            self.outer._selected.require()
        self.assertEqual(self.requests(), [])

    def test_selected_constructor_requires_exact_history_and_one_composition(self):
        self.arrange()
        for changes in (
            {"expected_history": None},
            {"connection": object()},
            {"transactions": self.storage.transactions},
            {"storage": None},
        ):
            with (
                self.subTest(changes=tuple(changes)),
                self.assertRaises((TypeError, ValueError, FunctionToolSessionUnavailable)),
            ):
                FunctionToolRunCurrentness(**(self.live_arguments | changes))

    def test_computer_preparation_preserves_other_native_and_cancellation_gates(self):
        self.arrange()
        operation_id = str(uuid4())
        prepared = self.outer.prepare_computer_operation(
            delegation=self.claim.delegation,
            run_id=self.claim.run.id,
            operation_id=operation_id,
        )
        self.addCleanup(
            self.mounted.computer_resources.revoke_prepared_resource,
            prepared._prepared_resource_for_currentness(),
        )
        self.assertEqual(prepared.operation_id, operation_id)
        self.assertEqual(prepared.binding, self.claim.binding.computer_binding)
        for role in (
            SequentialMoveRole.MEMORY_RECALL,
            SequentialMoveRole.IMAGE_GENERATION,
            SequentialMoveRole.WEB_SEARCH,
            SequentialMoveRole.COMPUTER_ARTIFACT_ACQUISITION,
        ):
            with self.subTest(role=role), self.assertRaises(FunctionToolSessionUnavailable):
                self.outer._require_retained_role(role)
        with self.assertRaises(FunctionToolSessionUnavailable):
            self.outer._for_live_cancellation(host=None, reservation=None, storage=self.storage)
        self.outer.close()
        with patch("sqlite3.connect", side_effect=AssertionError("unselected lifecycle")):
            self.assertIs(
                self.outer.inspect_lifecycle_currentness(
                    phase=SequentialExecutionLifecycleCurrentnessPhase.TERMINAL_TRANSACTION,
                    job=self.claim.job,
                    run=self.claim.run,
                    delegation=self.claim.delegation,
                ),
                SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            )
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.durable_moves(), ())
        self.assertFalse(self.source.computer_calls.exists())

    def test_run_join_rejects_invalid_ids_and_returns_no_unbound_turn(self):
        self.arrange()
        with self.storage.read_snapshot():
            for bad in (None, False, "", "foreign"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.storage.function_tool_turns.for_run(job_id=bad, run_id=self.claim.run.id)
            self.assertIsNone(
                self.storage.function_tool_turns.for_run(
                    job_id=str(uuid4()),
                    run_id=str(uuid4()),
                )
            )

    def claim_turn(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.turns.get(self.turn.turn_id)


class SQLiteWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLWorkerCurrentnessTests(SelectedWorkerContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_selected_worker_proof_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")):
            self.test_real_worker_model_callback_checks_currentness_and_delivers_one_settled_move()

    def test_native_run_join_uses_job_and_run_correlation_indexes(self):
        self.arrange()
        connection = self.storage._connection
        original, statements = connection.execute, []

        def record(query, params=None):
            if query.startswith("SELECT DISTINCT (payload_json"):
                statements.append((query, params))
            return original(query, params)

        with self.storage.read_snapshot():
            with patch.object(connection, "execute", side_effect=record):
                self.storage.function_tool_turns.for_run(
                    job_id=self.claim.job.id, run_id=self.claim.run.id
                )
            # Index eligibility only; no production-scale plan claim.
            connection.execute("SET LOCAL enable_seqscan=off")
            self.assertEqual(len(statements), 2)
            for (query, params), indexes in zip(
                statements,
                (
                    ("computer_quarantine_job_event",),
                    ("events_run_type_sequence", "events_runtime_run_lineage"),
                ),
                strict=True,
            ):
                plan = json.dumps(
                    connection.execute("EXPLAIN (FORMAT JSON) " + query, params).fetchall()
                )
                # Migration 0030 adds an explicit-C Run correlation index;
                # either applicable Run index is a valid access path here.
                self.assertTrue(any(f'"Index Name": "{index}"' in plan for index in indexes), plan)
