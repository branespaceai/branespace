"""Actual selected initial consent and mounted model; outer worker remains a fixture."""

import os
import sqlite3
import unittest
from contextlib import closing, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.callbacks import (
    model_callback_identity,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialAgentModelCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolLeafScope,
    FunctionToolRunAdmission,
    FunctionToolRuntimeEvidence,
)
from branespace.app.services.agents.tools.authority.leaf import prepared_function_tool_leaves
from branespace.app.services.agents.tools.execution.custody import RunToolCustody, ToolCustodyError
from branespace.app.services.agents.tools.execution.model import _BoundFunctionToolModel
from branespace.app.services.agents.tools.execution.model_moves import FunctionToolModelMoves
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.agent_run_policy import AgentRunPolicy
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_profile,
)
from tests.integration.agents.function_tool_preparation.storage import (
    test_live_owner as initial,
)
from tests.integration.agents.function_tools.execution import test_model_moves as existing


class SelectedModelFixture(fixture.ProfileFixture):
    authority = initial.LiveOwnerContract.authority
    command = initial.LiveOwnerContract.command
    arrange_intake = initial.LiveOwnerContract.arrange_intake
    prepare_context = initial.LiveOwnerContract.prepare_context
    prepare_owner = initial.LiveOwnerContract.prepare_owner
    requests = existing.FunctionToolModelMoveTests.requests
    invoke = existing.FunctionToolModelMoveTests.invoke

    def setup_model(self, setup):
        if self._testMethodName != "test_model_connection_is_resolved_from_selected_provider":
            return setup(self)
        self.connection_model = True
        original = fixture.declare_model_connection

        def declare(root):
            original(root)
            runtime = root / fixture.MODEL_PLUGIN / "runtime.py"
            text = runtime.read_text()
            marker = "def handle(request, context):\n"
            self.assertEqual(text.count(marker), 1)
            runtime.write_text(
                text.replace(
                    marker,
                    marker
                    + f"    context.require_default_connection({fixture.CONNECTION_TYPE!r})\n",
                )
            )

        with patch.object(fixture, "declare_model_connection", declare):
            setup(self)

    def arrange(self, *, maximum=None):
        if maximum is not None:
            self.policy(maximum)
        owner = self.prepare_owner()
        with patch(initial._PRESENTER, return_value=True):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.prepared, _, self.claim, self.computer_plan = result.custody._claim_for_worker_launch()
        self.profile = self.prepared.profile
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = RunStorage(self.provider, self.history)
        self.addCleanup(self.storage.close)
        self.worker, self.outer = self.worker_session()
        self.admission = FunctionToolRunAdmission(
            storage=self.storage,
            expected_history=self.history,
            binding=self.claim.binding,
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            worker_generation=self.worker.worker_generation_id,
            leaf_scopes=tuple(
                FunctionToolLeafScope(authority.schema_id, authority.payload)
                for _, authority, _, _ in prepared_function_tool_leaves(self.profile)
            ),
            read_initial_boundary=self.current_boundary,
            read_current_boundary=self.current_boundary,
        )
        self.addCleanup(self.admission.close)
        with self.storage.write("fixture_requirements") as phase:
            self.requirements = self.admission.derive_requirements(phase=phase, scope=phase.scope)
        self.deadline = self.claim.delegation.scope.expires_at
        self.custody = RunToolCustody(
            bindings=self.profile.record.document.function_tool_bindings,
            run_id=self.claim.run.id,
            worker_generation=self.worker.worker_generation_id,
            model_scope=self.admission.model_scope,
            tool_scopes=self.admission.agent_use_scopes,
            expires_at=self.deadline,
            maximum_model_rounds=self.prepared.model_policy.policy.maximum_model_rounds,
        )
        self.addCleanup(self.custody.close)
        self.identity = model_callback_identity(self.claim, self.profile, self.worker)
        self.bound = _BoundFunctionToolModel(
            storage=self.storage,
            expected_history=self.history,
            home=self.home,
            plugin_source_roots=(self.root,),
            document=self.profile.record.document,
            prepared=self.profile.agent.model,
            admission=self.admission,
            custody=self.custody,
            identity=self.identity,
            session=self.outer,
            configured_profile=self.profile,
        )
        with self.bound._storage.read("test.run.initialize") as phase:
            self.moves = FunctionToolModelMoves(
                phase=phase,
                bound=self.bound,
                deadline=self.deadline,
                model_policy=self.prepared.model_policy,
            )
        self.addCleanup(self.moves.close)
        self.control = self.source.control

    def worker_session(self):
        return SimpleNamespace(worker_generation_id=str(uuid4())), existing._OuterSession()

    def policy(self, maximum):
        with self.reopen().session() as writer, writer.transaction() as scope:
            current = writer.agent_run_policy.inspect()
            return writer.agent_run_policy.replace_policy(
                expected_revision=current.revision, policy=AgentRunPolicy(maximum), scope=scope
            )

    def revoke_model(self):
        with self.reopen().session() as writer:
            scope = self.admission.model_scope
            ScopedPermissionGrantService(
                grants=writer.scoped_permissions, events=writer.events, transactions=writer
            ).revoke(
                caller_plugin_id=self.identity.agent_provider_plugin_id,
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=scope.schema_id,
                authority_scope_digest=scope.digest,
                actor_id="fixture.operator",
            )

    def durable_moves(self):
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            return reader.runtime.list_moves_for_run(self.claim.run.id)

    def assert_closed(self, calls):
        with self.assertRaises((ToolCustodyError, SequentialAgentModelCallbackUnavailable)):
            self.invoke()
        self.assertEqual(len(self.requests()), calls)

    @contextmanager
    def lost_commit_ack(self):
        original, claim = RunStorage.write, RunStorage.model_start_writer

        @contextmanager
        def lost_claim(owner):
            with claim(owner) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        @contextmanager
        def lost_ack(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with (
            patch.object(RunStorage, "write", lost_ack),
            patch.object(RunStorage, "model_start_writer", lost_claim),
        ):
            yield

    def inputs(self):
        return PendingInputs(self.home, execution=PersonalExecutionStorage(self.provider))

    def steer(self, text):
        return self.inputs().enqueue(
            session_id=self.turn.conversation_id,
            input_id=str(uuid4()),
            mode="steer",
            target_turn_id=self.turn.turn_id,
            command={"family": "steer", "submission": {"text": text}},
        )

    def current_boundary(self, scope, selected, *, phase):
        self.storage.require_phase(phase, scope=scope)
        if not self.outer.current:
            raise ValueError("fixture outer worker unavailable")
        self.profile.require_current()
        self.assertTrue(
            set(selected)
            <= {
                item.digest for item in self.profile.record.document.function_tool_bindings.bindings
            }
        )
        return FunctionToolRuntimeEvidence(self.profile.agent.generation, self.profile._manifests)


class SelectedModelContract(SelectedModelFixture):
    def test_model_capture_refuses_expired_or_foreign_initialization_phase(self):
        self.arrange()
        with self.storage.read("expired.initialize") as expired:
            pass
        other = RunStorage(self.provider, self.history)
        self.addCleanup(other.close)
        with other.read("foreign.initialize") as foreign:
            for phase in (expired, foreign):
                with self.subTest(phase=phase.operation), self.assertRaises(TransactionScopeError):
                    FunctionToolModelMoves(
                        phase=phase,
                        bound=self.bound,
                        deadline=self.deadline,
                        model_policy=self.prepared.model_policy,
                    )

    def test_actual_initial_consent_and_mounted_model_complete_one_selected_move(self):
        self.arrange()
        self.assertEqual(self.requests(), [])
        result = self.invoke()
        self.assertEqual(result.move.state, MoveState.COMPLETED)
        self.assertEqual(result.response.payload["assistant_text"], existing.PRIVATE_OUTPUT)
        self.assertEqual(len(self.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.list_moves_for_run(self.claim.run.id), (result.move,))
            facts = repr([event.payload for event in reader.events.list_events()])
            self.assertNotIn(existing.PRIVATE_INPUT, facts)
            self.assertNotIn(existing.PRIVATE_OUTPUT, facts)

    def test_two_serial_moves_retain_canonical_prefix(self):
        self.arrange()
        results = tuple(self.invoke() for _ in range(2))
        self.assertEqual([r.move.sequence for r in results], [1, 2])
        self.assertEqual(self.durable_moves(), tuple(r.move for r in results))
        self.assertEqual(len(self.requests()), 2)

    def test_fresh_model_revocation_prevents_move_and_disclosure(self):
        self.arrange()
        self.revoke_model()
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.durable_moves(), ())
        self.assert_closed(0)

    def test_revocation_after_transcript_release_prevents_handler(self):
        self.arrange()
        original = self.custody.release_for_model

        def release(*args, **kwargs):
            value = original(*args, **kwargs)
            self.revoke_model()
            return value

        with (
            patch.object(self.custody, "release_for_model", release),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.FAILED])
        self.assert_closed(0)

    def test_lost_intent_result_retains_running_move_without_dispatch(self):
        self.arrange()
        self.assert_invalid_start_result("intent", missing=True)

    def test_lost_started_result_retains_running_move_without_dispatch(self):
        self.arrange()
        self.assert_invalid_start_result("started", missing=True)

    def test_duplicate_started_result_identity_prevents_dispatch(self):
        self.arrange()
        self.assert_invalid_start_result("started", missing=False)

    def test_duplicate_intent_result_identity_prevents_dispatch(self):
        self.arrange()
        self.assert_invalid_start_result("intent", missing=False)

    def assert_invalid_start_result(self, field, *, missing):
        original = self.moves._acknowledge_start

        def changed(result, prefix, parents):
            replacement = (
                None
                if missing
                else replace(
                    getattr(result, field),
                    id=result.selection.id,
                )
            )
            return original(replace(result, **{field: replacement}), prefix, parents)

        with (
            patch.object(self.moves, "_acknowledge_start", changed),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.RUNNING])
        self.assert_closed(0)

    def test_unknown_intent_commit_does_not_retry_or_dispatch(self):
        self.arrange()
        with self.lost_commit_ack(), self.assertRaises(SequentialMoveOutcomeUnknown):
            self.invoke()
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.RUNNING])
        self.assert_closed(0)

    def test_started_append_failure_rolls_back_the_entire_start(self):
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        self.arrange()
        original = RunStorage.model_start_writer
        inserted = []

        @contextmanager
        def fail_started(owner):
            with original(owner) as phase:
                append = phase.session.events.append

                def fail(**values):
                    event = append(**values)
                    if values["event_type"] == MODEL_INVOCATION_STARTED_EVENT_TYPE:
                        inserted.append(event)
                        raise OSError("synthetic started append failure")
                    return event

                with patch.object(phase.session.events, "append", fail):
                    yield phase

        with (
            patch.object(RunStorage, "model_start_writer", fail_started),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        self.assertEqual(len(inserted), 1)
        self.assertEqual(self.durable_moves(), ())
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(inserted[0].id))
        self.assert_closed(0)

    def test_unknown_settlement_commit_withholds_response_and_prohibits_retry(self):
        self.arrange()
        original = self.moves._settle

        def settle(*args):
            with self.lost_commit_ack():
                return original(*args)

        with (
            patch.object(self.moves, "_settle", settle),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.COMPLETED])
        self.assert_closed(1)

    def test_invalid_terminal_receipt_rolls_back_settlement_without_replay(self):
        self.arrange()
        original = self.moves._read_receipt
        provisional = []

        def missing(*args, **kwargs):
            facts = original(*args, **kwargs)
            self.assertTrue(kwargs["settled"])
            self.assertTrue(facts.terminal and facts.trace and kwargs["relation"])
            provisional.append((facts, kwargs["relation"]))
            return replace(
                facts, relations=tuple((kind, target, ()) for kind, target, _ in facts.relations)
            )

        with (
            patch.object(self.moves, "_read_receipt", missing),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        # Receipt validation belongs to the settlement writer. Its rollback
        # cannot undo the model call, authorize replay or invent a terminal Move.
        self.assertEqual(len(provisional), 1)
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.RUNNING])
        facts, relation = provisional[0]
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            for event in (*facts.terminal, *facts.trace):
                self.assertIsNone(reader.events.get_event(event.id))
            self.assertIsNone(reader.relations.get_relation(relation.id))
        self.assert_closed(1)

    def test_delivery_loss_withholds_settled_private_response(self):
        self.arrange()
        self.outer.delivery = False
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.COMPLETED])
        self.assert_closed(1)

    def test_replaced_participant_cannot_create_move(self):
        self.arrange()
        original = RunStorage.model_start_writer

        @contextmanager
        def changed(owner):
            with (
                original(owner) as phase,
                self.provider.session(readonly=True) as other,
                patch.object(phase.session, "tool_invocations", other.tool_invocations),
            ):
                yield phase

        with (
            patch.object(RunStorage, "model_start_writer", changed),
            self.assertRaises(SequentialAgentModelCallbackUnavailable),
        ):
            self.invoke()
        self.assertEqual(self.durable_moves(), ())
        self.assert_closed(0)

    def test_changed_history_before_effect_creates_no_move(self):
        self.arrange()
        self.bound._history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(self.durable_moves(), ())
        self.assert_closed(0)

    def test_changed_history_after_effect_keeps_settlement_uncertain(self):
        self.arrange()
        original = self.bound.invoke_in_move

        def invoke(**arguments):
            result = original(**arguments)
            self.bound._history = replace(
                self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
            )
            return result

        with (
            patch.object(self.bound, "invoke_in_move", invoke),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual([m.state for m in self.durable_moves()], [MoveState.RUNNING])
        self.assert_closed(1)

    def test_lower_current_policy_stops_next_round_without_rewriting_capture(self):
        self.arrange(maximum=2)
        self.invoke()
        self.policy(1)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(len(self.durable_moves()), 1)
        self.assert_closed(1)

    def test_raised_policy_cannot_expand_captured_run_budget(self):
        self.arrange(maximum=1)
        self.invoke()
        self.policy(3)
        with self.assertRaises(SequentialAgentModelCallbackUnavailable):
            self.invoke()
        self.assertEqual(len(self.durable_moves()), 1)
        self.assert_closed(1)

    def test_selected_steering_remains_private_exact_turn_context(self):
        self.arrange()
        text = "private selected steering text"
        item = self.steer(text)
        self.assertEqual(
            self.inputs().snapshot(self.turn.conversation_id)["steering_turn_id"], self.turn.turn_id
        )
        self.invoke()
        request = self.requests()[0]
        self.assertIn(text, repr(request["input"]))
        self.assertEqual(request["tool_exchange"], [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            events = reader.events.list_events_by_type(
                event_types=("kernel.conversation_inputs.model_context.selected",)
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(tuple(events[0].payload["input_ids"]), (item.input_id,))
            self.assertEqual(events[0].payload["run_id"], self.claim.run.id)
            self.assertNotIn(text, repr([e.payload for e in reader.events.list_events()]))
        self.assertIsNone(self.inputs().claim(self.turn.conversation_id))

    def test_steering_content_and_projection_share_the_admitted_writer(self):
        from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

        self.arrange()
        service = PendingInputs(
            self.home,
            execution=PersonalExecutionStorage(self.provider, expected_history=self.history),
        )
        text = "synthetic update created inside its owning writer"
        input_id = str(uuid4())
        with (
            patch.object(
                service, "content_transaction", wraps=service.content_transaction
            ) as transaction,
            patch.object(
                type(self.provider),
                "phase_session",
                autospec=True,
                side_effect=type(self.provider).phase_session,
            ) as phase,
        ):
            item = service.enqueue(
                session_id=self.turn.conversation_id,
                input_id=input_id,
                mode="steer",
                target_turn_id=self.turn.turn_id,
                command={"family": "steer", "submission": {"text": text}},
            )
        transaction.assert_called_once_with(
            atomic=True,
            private_read=PersonalConversationRead(
                self.turn.conversation_id, queue="inventory", input_id=input_id
            ),
        )
        phase.assert_called_once_with(
            self.provider, readonly=False, expected_history=self.history, wait_for_locks=True
        )
        self.assertEqual(
            service.snapshot(self.turn.conversation_id)["items"][0]["input_id"], item.input_id
        )
        self.invoke()
        self.assertIn(text, repr(self.requests()[0]["input"]))
        retained = service.snapshot(self.turn.conversation_id)["items"]
        self.assertEqual(
            [(row["input_id"], row["state"]) for row in retained], [(item.input_id, "applied")]
        )

    def test_unrecognized_steering_cannot_capture_other_execution_arguments(self):
        self.arrange()
        with self.assertRaises(AgentSessionUnavailable):
            self.inputs().enqueue(
                session_id=self.turn.conversation_id,
                input_id=str(uuid4()),
                mode="steer",
                target_turn_id=self.turn.turn_id,
                command={"family": "steer", "submission": {"text": "private", "run_defaults": {}}},
            )
        self.assertEqual(self.inputs().snapshot(self.turn.conversation_id)["items"], [])
        self.assertEqual(self.requests(), [])

    def test_selected_model_session_rejects_foreign_session_and_legacy_transaction(self):
        self.arrange()
        arguments = dict(
            storage=self.storage,
            expected_history=self.history,
            binding_digest=self.identity.binding_digest,
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            worker_generation=self.worker.worker_generation_id,
        )
        with self.reopen().session() as other:
            for changes in (
                {"storage": other},
                {"transactions": other.transactions},
                {
                    "expected_history": replace(
                        self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
                    )
                },
            ):
                with (
                    self.subTest(changes=tuple(changes)),
                    self.assertRaises(FunctionToolAdmissionError),
                ):
                    self.admission.require_model_session(**(arguments | changes))
        self.assertEqual(self.durable_moves(), ())


class SQLiteModelTests(SelectedModelContract, unittest.TestCase):
    def setUp(self):
        self.setup_model(test_profile.SQLiteProfileTests.setUp)

    @contextmanager
    def intercept_model_commit(self, commit):
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )

        selected = None
        start = RunStorage.model_start_writer

        @contextmanager
        def claim(storage):
            nonlocal selected
            with start(storage) as phase:
                selected = phase.session._connection
                yield phase

        def execute(connection, statement, *args):
            native = LeaseConnection.__getattr__(connection, "execute")
            if connection is selected and statement == "COMMIT":
                return commit(lambda: native(statement, *args))
            return native(statement, *args)

        with (
            patch.object(RunStorage, "model_start_writer", claim),
            patch.object(LeaseConnection, "execute", execute, create=True),
        ):
            yield

    def test_model_claim_finishes_after_native_busy_without_replaying_the_move(self):
        from branespace.data_layer.sqlite.database.manager import database_path

        self.arrange()
        attempts = []
        with closing(sqlite3.connect(database_path(self.home), isolation_level=None)) as reader:

            def commit(dispatch):
                if not attempts:
                    reader.execute("BEGIN")
                    reader.execute("SELECT rootpage FROM sqlite_schema").fetchall()
                try:
                    result = dispatch()
                except sqlite3.OperationalError as error:
                    attempts.append(error.sqlite_errorcode)
                    reader.rollback()
                    raise
                attempts.append("committed")
                return result

            with self.intercept_model_commit(commit):
                result = self.invoke()

        self.assertEqual(attempts, [sqlite3.SQLITE_BUSY, "committed"])
        self.assertEqual(result.move.state, MoveState.COMPLETED)
        self.assertEqual(self.durable_moves(), (result.move,))
        self.assertEqual(len(self.requests()), 1)

    def test_persistent_model_commit_contention_rolls_back_without_dispatch(self):
        from branespace.data_layer.sqlite.database.manager import database_path

        self.arrange()
        calls = []
        with closing(sqlite3.connect(database_path(self.home), isolation_level=None)) as reader:

            def commit(dispatch):
                if not calls:
                    reader.execute("BEGIN")
                    reader.execute("SELECT rootpage FROM sqlite_schema").fetchall()
                calls.append("COMMIT")
                return dispatch()

            with (
                self.intercept_model_commit(commit),
                self.assertRaises(SequentialAgentModelCallbackUnavailable),
            ):
                self.invoke()
        self.assertEqual(calls, ["COMMIT", "COMMIT"])
        self.assertEqual(self.durable_moves(), ())
        self.assertEqual(self.requests(), [])

    def test_model_claim_lost_commit_reply_never_retries_or_dispatches(self):
        self.arrange()
        calls = []

        def commit(dispatch):
            calls.append("COMMIT")
            dispatch()
            fault = sqlite3.OperationalError("lost acknowledgement")
            fault.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise fault

        with self.intercept_model_commit(commit), self.assertRaises(SequentialMoveOutcomeUnknown):
            self.invoke()
        self.assertEqual(calls, ["COMMIT"])
        self.assertEqual(len(self.durable_moves()), 1)
        self.assertEqual(self.requests(), [])

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLModelTests(SelectedModelContract, unittest.TestCase):
    def setUp(self):
        self.setup_model(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_selected_initial_consent_and_model_never_open_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.arrange()
            self.invoke()
            opened.assert_not_called()
        self.assertEqual(len(self.requests()), 1)

    def test_model_connection_is_resolved_from_selected_provider(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.arrange()
            result = self.invoke()
            opened.assert_not_called()
        self.assertEqual(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.requests()), 1)
