"""Selected worker host joined to the actual aggregate terminalization owners."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    _execute,
    _semantic,
    _terminalizer,
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.kernel.domain.extensions.runtime import JobState, RunState
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.function_tool_approval.worker.test_remote_worker import FINAL
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_host import SelectedHostFixture


class SelectedTerminalOwnerContract:
    """Actual public launch contracts for one terminal command and its receipt."""

    def test_terminal_inspection_shares_parents_and_private_turn_in_its_writer(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )

        inspect = SelectedFunctionToolCurrentness.lifecycle
        observations = []

        def observed(owner, live, **values):
            session = values["storage_phase"].session
            acquire = session.read_function_tool_invocation_currentness
            facts = []

            def read(*args, **kwargs):
                result = acquire(*args, **kwargs)
                facts.append(result)
                return result

            with patch.object(session, "read_function_tool_invocation_currentness", read):
                status, rows = inspect(owner, live, **values)
            self.assertEqual(len(facts), 1)
            self.assertEqual(
                (facts[0].job, facts[0].run, facts[0].delegation),
                (values["job"], values["run"], values["delegation"]),
            )
            self.assertEqual(rows, facts[0].turn)
            self.assertEqual(rows.turn, facts[0].private_turn)
            observations.append((values["storage_phase"].operation, facts[0]))
            return status, rows

        with patch.object(SelectedFunctionToolCurrentness, "lifecycle", observed):
            result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(tuple(name for name, _ in observations), ("run_terminal_commit",))
        self.assertIs(observations[0][1].run.state, RunState.RUNNING)
        self.assertEqual(len(self.source.requests()), 1)

    def test_terminal_inspection_rejects_foreign_private_scope_before_commit(self):
        from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
            SelectedFunctionToolCurrentness,
        )

        inspect = SelectedFunctionToolCurrentness.lifecycle
        observed = []

        def changed(owner, live, **values):
            session = values["storage_phase"].session
            acquire = session.read_function_tool_invocation_currentness

            def read(*args, **kwargs):
                facts = acquire(*args, **kwargs)
                observed.append(facts)
                return replace(
                    facts,
                    conversation_ownership=replace(
                        facts.conversation_ownership,
                        principal_id=str(uuid4()),
                    ),
                )

            with patch.object(session, "read_function_tool_invocation_currentness", read):
                return inspect(owner, live, **values)

        with patch.object(SelectedFunctionToolCurrentness, "lifecycle", changed):
            result = self.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertIsNone(result.response)
        self.assertEqual(len(observed), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(observed[0].run.id).state, RunState.RUNNING)
        self.assertEqual(len(self.source.requests()), 1)

    def test_fixed_terminal_command_preserves_public_launch(self):
        from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        )
        from branespace.kernel.domain.extensions.runtime import (
            JOB_STATE_CHANGED_EVENT_TYPE,
            RUN_STATE_CHANGED_EVENT_TYPE,
        )

        result = self.launch()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual((result.response["move_count"], len(self.source.requests())), (1, 1))
        self.assertTrue(self.custody._closed)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            run = reader.runtime.get_run(result.run_id)
            job = reader.runtime.get_job(run.job_id)
            delegation = reader.sequential_delegations.get(job.payload["delegation_id"])
            self.assertEqual(
                (run.state.value, job.state.value, delegation.state.value),
                ("completed", "completed", "closed"),
            )
            events = reader.events.list_events_by_type(
                event_types=(
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    RUN_STATE_CHANGED_EVENT_TYPE,
                    JOB_STATE_CHANGED_EVENT_TYPE,
                )
            )
            terminal = [
                event
                for event in events
                if event.payload.get("invocation_id") == job.payload["invocation_id"]
                or event.payload.get("to_state") == "completed"
                and (event.payload.get("run_id") == run.id or event.payload.get("job_id") == job.id)
            ]
            self.assertEqual(
                tuple(event.event_type for event in terminal),
                (
                    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    RUN_STATE_CHANGED_EVENT_TYPE,
                    JOB_STATE_CHANGED_EVENT_TYPE,
                ),
            )

    def test_fixed_terminal_command_caught_partial_fragment_aborts_whole_owner(self):
        from branespace.data_layer.common.agent_custody.terminal.command import _TerminalWrites

        custody = self.consume()
        with self.reopen().session(readonly=True) as reader:
            runtime_type = type(reader.runtime)
        update, apply = runtime_type.update_run_state, _TerminalWrites.apply
        inserted, caught = [], []

        def fail_after_write(store, **values):
            result = update(store, **values)
            if values["state"] is RunState.COMPLETED:
                inserted.append(result)
                raise OSError("Synthetic terminal projection failure after update.")
            return result

        def catch_fragment(writer, command):
            try:
                return apply(writer, command)
            except OSError:
                caught.append(command)
                return None

        with (
            patch.object(runtime_type, "update_run_state", fail_after_write),
            patch.object(_TerminalWrites, "apply", catch_fragment),
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual((len(inserted), len(caught), len(self.source.requests())), (1, 1, 1))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(caught[0].run.id), caught[0].run)
            self.assertEqual(reader.runtime.get_job(caught[0].job.id), caught[0].job)
            self.assertEqual(
                reader.sequential_delegations.get(caught[0].delegation.delegation_id),
                caught[0].delegation,
            )

    def test_fixed_terminal_command_refuses_acknowledged_callback_mutation(self):
        from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
            SequentialAgentRunTerminalIntegrityFence,
        )

        custody = self.consume()
        original = (
            SequentialAgentRunTerminalIntegrityFence.require_terminalizable_in_current_transaction
        )
        inserted, parents = [], []

        def callback(fence, **values):
            original(fence, **values)
            parents.append(values["run"])
            inserted.append(
                fence._events.append_in_current_transaction(
                    scope=values["scope"],
                    event_type="fixture.terminal_callback_write",
                    actor_id=None,
                    source="fixture",
                    payload={},
                )
            )

        with patch.object(
            SequentialAgentRunTerminalIntegrityFence,
            "require_terminalizable_in_current_transaction",
            callback,
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual((len(inserted), len(parents), len(self.source.requests())), (1, 1, 1))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(parents[0].id), parents[0])
            self.assertIsNone(reader.events.get_event(inserted[0].id))

    def test_admitted_terminal_readback_keeps_writer_exclusion_and_independent_readers(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
            SequentialAgentRunTerminalIntegrityFence,
        )

        custody = self.consume()
        started, admitted = Event(), Event()
        exact = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback
        futures = []

        def waiting_writer():
            with self.reopen().session() as session:
                started.set()
                with session.transaction():
                    admitted.set()
                    session.events.append(
                        event_type="fixture.concurrent_terminal_readback",
                        source="fixture",
                        actor_id=None,
                        payload={},
                    )

        with ThreadPoolExecutor(max_workers=1) as executor:

            def read(fence, **values):
                fence._transactions.require_active(values["scope"])
                futures.append(executor.submit(waiting_writer))
                self.assertTrue(started.wait(2))
                self.assertFalse(admitted.wait(0.05))
                with self.reopen().session(readonly=True) as session, session.read_snapshot():
                    self.assertIs(session.runtime.get_run(values["run"].id).state, RunState.RUNNING)
                return exact(fence, **values)

            with patch.object(
                SequentialAgentRunTerminalIntegrityFence,
                "require_terminal_readback",
                read,
            ):
                result = execute_function_tool_cli_launch(custody)
            for future in futures:
                future.result(timeout=5)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(futures), 1)
        self.assertTrue(admitted.is_set())
        self.assertEqual(len(self.source.requests()), 1)
        self.assertTrue(self.custody._closed)

    def test_admitted_terminal_readback_rejects_caught_callback_write_before_commit(self):
        self._require_terminal_readback_fault("raw")

    def test_admitted_terminal_readback_rejects_acknowledged_owned_callback_write(self):
        self._require_terminal_readback_fault("owned")

    def test_admitted_terminal_readback_rejects_rolled_back_callback_savepoint(self):
        self._require_terminal_readback_fault("savepoint")

    def test_admitted_terminal_readback_withholds_response_after_callback_exception(self):
        self._require_terminal_readback_fault("throw")

    def _require_terminal_readback_fault(self, fault):
        from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
            SequentialAgentRunTerminalIntegrityFence,
        )

        custody = self.consume()
        exact = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback
        inserted, reached = [], []

        def mutate(fence, **values):
            exact(fence, **values)
            reached.append(fault)
            if fault == "throw":
                raise RuntimeError("Synthetic readback callback failure.")
            if fault == "savepoint":
                from importlib import import_module

                session = fence._transactions
                adapter = type(session).__module__.split(".")[2]

                def execute(statement):
                    if adapter in {"sqlite", "postgresql"}:
                        session._connection.execute(statement).close()
                    else:
                        import_module(
                            f"branespace.data_layer.{adapter}.database.statements"
                        ).execute(
                            session._connection,
                            statement,
                        )

                execute(
                    "SAVE TRANSACTION readback_guard"
                    if adapter == "sqlserver"
                    else "SAVEPOINT readback_guard"
                )
                execute("UPDATE branes SET brane_type=brane_type")
                execute(
                    "ROLLBACK TRANSACTION readback_guard"
                    if adapter == "sqlserver"
                    else "ROLLBACK TO readback_guard"
                )
                if adapter not in {"oracle", "sqlserver"}:
                    execute("RELEASE SAVEPOINT readback_guard")
                return
            try:
                fields = dict(
                    event_type="fixture.unowned_terminal_readback",
                    source="fixture",
                    actor_id=None,
                    payload={},
                )
                event = (
                    fence._events.append_in_current_transaction(scope=values["scope"], **fields)
                    if fault == "owned"
                    else fence._events.append(**fields)
                )
                inserted.append(event.id)
                raise RuntimeError("Synthetic caught callback write.")
            except RuntimeError:
                pass

        with patch.object(
            SequentialAgentRunTerminalIntegrityFence,
            "require_terminal_readback",
            mutate,
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(reached, [fault])
        self.assertEqual(len(inserted), int(fault in {"raw", "owned"}))
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.RUNNING)
            for event_id in inserted:
                self.assertIsNone(reader.events.get_event(event_id))

    def test_admitted_terminal_readback_withholds_response_after_unconfirmed_cleanup(self):
        from types import SimpleNamespace

        custody = self.consume()
        writer = RunStorage.terminal_commit_writer
        sessions = []

        @contextmanager
        def failed_cleanup(owner):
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

        with patch.object(RunStorage, "terminal_commit_writer", failed_cleanup):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(len(sessions), 1)
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(result.run_id).state, RunState.COMPLETED)


class SelectedTerminalContract(SelectedHostFixture):
    def test_unacknowledged_memory_fact_blocks_terminal_publication(self):
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
        )
        from branespace.kernel.domain.memory.memory_operations import MEMORY_RECALL_CAPABILITY_NAME

        self.arrange_host()
        with self.reopen().session() as writer, writer.transaction():
            writer.events.append(
                event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                source="fixture.unacknowledged",
                actor_id=None,
                payload={
                    "parent_operation_id": self.claim.delegation.scope.invocation_id,
                    "capability_name": MEMORY_RECALL_CAPABILITY_NAME,
                },
            )
        result = self.run_terminal()
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)

    def test_terminal_validation_never_decodes_other_runs_facts(self):
        from branespace.app.services.agents.runs.sequential.execution.terminal.fact_integrity import (
            _FACT_EVENT_TYPES,
        )

        self.arrange_host()
        with self.reopen().session() as writer, writer.transaction():
            module = import_module(type(writer.events).__module__)
            foreign_ids = {
                writer.events.append(
                    event_type=kind,
                    source="fixture.foreign",
                    actor_id=None,
                    payload={"invocation_id": "foreign", "parent_operation_id": "foreign"},
                ).id
                for kind in _FACT_EVENT_TYPES
            }
            # Storage admission reads the ledger head independently of terminal facts.
            writer.events.append(
                event_type="fixture.head", source="fixture", actor_id=None, payload={}
            )
        decode = module.read_stored_event
        observed = []

        def selected_only(row):
            observed.append(row["id"])
            if row["id"] in foreign_ids:
                raise RuntimeError("unrelated Run fact decoded")
            return decode(row)

        with patch.object(module, "read_stored_event", selected_only):
            result = self.run_terminal()
        self.assertTrue(observed)
        self.assertFalse(foreign_ids.intersection(observed))
        self.assertEqual(result.state, "succeeded", result.reason_code)

    def run_terminal(self, terminalizer=None):
        terminalizer = terminalizer or _terminalizer(self.outer)
        return _execute(
            self.worker,
            self.host,
            _semantic(
                self.prepared,
                self.claim,
                self.computer_plan,
                self.request,
                self.custody,
                self.session_id,
            ),
            self.callbacks,
            terminalizer,
            self.claim,
            self.outer,
            before_disclosure=self.admit_disclosure,
            live_control_ready=None,
        )

    def test_real_worker_run_closes_in_the_selected_store(self):
        self.arrange_host()
        result = self.run_terminal()
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(self.claim.run.id).state, RunState.COMPLETED)
            self.assertIs(reader.runtime.get_job(self.claim.job.id).state, JobState.COMPLETED)
            self.assertEqual(
                reader.sequential_delegations.get(self.claim.delegation.delegation_id).state.value,
                "closed",
            )
        self.assertEqual(len(self.requests()), 1)

    def test_real_review_and_tool_receipt_join_terminal_publication(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL])
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 3)
        self.assertEqual(len(self.displays), 1)
        self.assertEqual(len(self.requests()), 2)

    def test_denied_proposal_receipt_allows_only_model_moves_to_close(self):
        self.arrange_host()
        with patch.object(self, "execute_host", self.run_terminal):
            result = self.execute_responses([self.tool_proposal(), FINAL], decision=False)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(result.response["move_count"], 2)
        self.assertEqual(self.receipts()[0].payload["diagnostic_code"], "approval_denied")

    def test_unreadable_pending_approval_blocks_terminal_write(self):
        self.arrange_host()
        writer = self.storage.terminal_commit_writer
        reached = []

        def unavailable(store, run_id):
            reached.append(run_id)
            raise RuntimeError("synthetic approval read unavailable")

        @contextmanager
        def guarded(owner):
            self.assertIs(owner, self.storage)
            with (
                writer() as phase,
                patch.object(
                    type(phase.session.sequential_computer_approvals),
                    "get_nonterminal_for_run",
                    unavailable,
                ),
            ):
                yield phase

        with patch.object(RunStorage, "terminal_commit_writer", guarded):
            result = self.run_terminal()
        self.assertEqual(reached, [self.claim.run.id])
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)

    def test_lost_terminal_commit_acknowledgement_stays_unknown(self):
        self.arrange_host()
        writer = self.storage.terminal_commit_writer
        reached = []

        @contextmanager
        def lose_acknowledgement(owner):
            self.assertIs(owner, self.storage)
            with writer() as phase:
                yield phase
                reached.append(phase.session.runtime.get_run(self.claim.run.id).state)
            raise TransactionOutcomeUnknownError("synthetic terminal commit loss")

        with patch.object(RunStorage, "terminal_commit_writer", lose_acknowledgement):
            result = self.run_terminal()
        self.assertEqual(reached, [RunState.COMPLETED])
        self.assert_unknown_after_committed_terminal(result)

    def test_lost_terminal_readback_does_not_release_a_response(self):
        self.arrange_host()
        from branespace.app.services.agents.runs.sequential.execution.terminal.integrity import (
            SequentialAgentRunTerminalIntegrityFence,
        )

        readback = SequentialAgentRunTerminalIntegrityFence.require_terminal_readback
        reached = []

        def unavailable(fence, **values):
            readback(fence, **values)
            reached.append(values["run"].id)
            raise RuntimeError("synthetic provisional terminal readback loss")

        with patch.object(
            SequentialAgentRunTerminalIntegrityFence, "require_terminal_readback", unavailable
        ):
            result = self.run_terminal()
        self.assertEqual(reached, [self.claim.run.id])
        self.assert_rejected_before_terminal_commit(result)

    def test_changed_history_at_terminal_writer_prevents_commit(self):
        self.arrange_host()
        writer = self.storage.terminal_commit_writer
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        reached = []

        @contextmanager
        def changed(owner):
            self.assertIs(owner, self.storage)
            reached.append(True)
            with patch.object(self.storage, "_history", foreign), writer() as phase:
                yield phase

        with patch.object(RunStorage, "terminal_commit_writer", changed):
            result = self.run_terminal()
        self.assertEqual(reached, [True])
        self.assert_rejected_before_terminal_commit(result)

    def assert_rejected_before_terminal_commit(self, result):
        # Receipt validation now precedes commit. Its loss must roll back the
        # terminal rows, while the already completed model effect is not retried.
        # This is the lower terminalizer result; the public coordinator separately
        # classifies a Run that could not close (covered by native Memory tests).
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assert_no_terminal_publication()
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(self.claim.run.id).state, RunState.RUNNING)
            self.assertIs(reader.runtime.get_job(self.claim.job.id).state, JobState.RUNNING)
        self.assertEqual(len(self.requests()), 1)

    def assert_unknown_after_committed_terminal(self, result):
        self.assertEqual(result.state, "outcome_unknown", result.reason_code)
        self.assertIsNone(result.response)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(self.claim.run.id).state, RunState.COMPLETED)
            self.assertIs(reader.runtime.get_job(self.claim.job.id).state, JobState.COMPLETED)
        self.assertEqual(len(self.requests()), 1)


class SQLiteTerminalTests(SelectedTerminalContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLTerminalTests(SelectedTerminalContract, unittest.TestCase):
    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_pending_approval_blocks_terminal_publication(self):
        from branespace.kernel.domain.agents.sequential.computer.sequential_computer_operation_approvals import (
            SequentialComputerOperationApproval,
        )
        from tests.integration.agents.runs.sequential.computer import (
            test_operation_approval_sqlite_projection as approval_fixture,
        )

        self.arrange_host()
        _, prepared = approval_fixture._prepared(approval_fixture._delegation(), ordinal=1)
        payload = dict(prepared.payload)
        payload.update(
            job_id=self.claim.job.id,
            run_id=self.claim.run.id,
            invocation_id=self.claim.delegation.scope.invocation_id,
            delegation_id=self.claim.delegation.delegation_id,
        )
        expected = SequentialComputerOperationApproval.from_payload(payload)
        # Inject a valid metadata record as a contradictory durable tail. This
        # does not expose native approval creation or computer dispatch.
        with self.storage.transaction():
            self.storage._connection.execute(
                "INSERT INTO agent_run_sequential_computer_operation_approvals ("
                + ", ".join(payload)
                + ") VALUES ("
                + ", ".join("%s" for _ in payload)
                + ")",
                tuple(payload.values()),
            )
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(
                reader.sequential_computer_approvals.get_by_id(expected.approval_id), expected
            )
            self.assertEqual(
                reader.sequential_computer_approvals.get_nonterminal_for_run(self.claim.run.id),
                expected,
            )
        result = self.run_terminal()
        self.assertEqual(result.state, "unavailable", result.reason_code)
        self.assertIsNone(result.response)
        self.assert_no_terminal_publication()
        self.assertEqual(len(self.requests()), 1)
