"""Portable authority and receipt checks for Context, Run and turn writers."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.execution.terminal import (
    integrity,
    terminalization,
)
from branespace.data_layer.common.agent_custody.terminal import command as terminal_command
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
)
from branespace.kernel.domain.extensions.runtime import RunState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService


class TerminalReceiptOwnershipContract:
    def test_cancellation_revocation_survives_model_reapproval(self):
        self._require_cancellation_handoff_change(revoke_before=True, change="reapprove")

    def test_cancellation_revocation_survives_later_model_revocation(self):
        self._require_cancellation_handoff_change(revoke_before=False, change="revoke")

    def test_cancellation_closure_withholds_on_unavailable_currentness(self):
        self._require_cancellation_handoff_change(revoke_before=True, change="unavailable")

    def test_cancellation_closure_rejects_changed_turn_custody(self):
        self._require_cancellation_handoff_change(revoke_before=True, change="turn")

    def _require_cancellation_handoff_change(self, *, revoke_before, change):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        )
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation import (
            SequentialAgentRunCancellationCoordinator,
        )
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
            SequentialRunDelegationState,
        )

        finish = SequentialAgentRunCancellationCoordinator.finish_cancellation
        results, reasons = [], []

        def changed(owner, custody):
            parts = custody._peek()
            reasons.append(parts[7])
            live = parts[4]._currentness
            with ExitStack() as changes:
                if change in {"reapprove", "revoke"}:
                    self._change_terminal_model_grant(active=change == "reapprove")
                elif change == "unavailable":
                    changes.enter_context(
                        patch.object(
                            FunctionToolRunCurrentness,
                            "inspect_lifecycle_currentness",
                            return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                        )
                    )
                else:
                    changes.enter_context(
                        patch.object(
                            live,
                            "_turn",
                            replace(live._turn, revision=live._turn.revision + 2),
                        )
                    )
                result = finish(owner, custody)
                results.append(result)
                return result

        known = change in {"reapprove", "revoke"}
        with patch.object(
            SequentialAgentRunCancellationCoordinator, "finish_cancellation", changed
        ):
            turn = self._require_terminal_cancellation_wins(
                revoke_model=revoke_before,
                expected_state=(
                    AgentSessionTurnState.CANCELLED
                    if known
                    else AgentSessionTurnState.OUTCOME_UNKNOWN
                ),
            )
        reason = "outer_authority_revoked" if revoke_before else "operator_cancelled"
        self.assertEqual(reasons, [reason])
        self.assertEqual(len(results), 1)
        if known:
            self.assertEqual((results[0].state, results[0].reason_code), ("cancelled", reason))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            job = reader.runtime.get_job(turn.job_id)
            delegation = reader.sequential_delegations.get(job.payload["delegation_id"])
            self.assertIs(
                delegation.state,
                SequentialRunDelegationState.CLOSED
                if known
                else SequentialRunDelegationState.REVOKED,
            )
            closed = reader.events.list_events_by_type(
                event_types=("kernel.agent.run.sequential.cancellation_closed",),
            )
            self.assertEqual(len(closed), int(known))
            if known:
                self.assertEqual(closed[0].payload["reason_code"], reason)
            else:
                self.assertIsNone(turn.output_message_id)

    def _change_terminal_model_grant(self, *, active):
        binding = self.prepared.binding.payload
        selector = dict(
            caller_plugin_id=binding["agent_provider_plugin_id"],
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=binding["model_authority_scope_schema_id"],
            authority_scope_digest=binding["model_authority_scope_digest"],
        )
        with self.reopen().session() as session:
            with session.read_snapshot():
                record, _ = session.scoped_permissions.get_current_with_event_revision(**selector)
            self.assertIsNotNone(record)
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            )
            if active:
                service.grant(
                    **selector, authority_scope=record.authority_scope, actor_id="fixture.admin"
                )
            else:
                result = service.revoke(**selector, actor_id="fixture.admin")
                self.assertTrue(result.grant_found)
                self.assertFalse(result.already_revoked)

    def test_cancellation_writer_withholds_on_unavailable_currentness(self):
        self._require_cancellation_writer_rejection(change="unavailable")

    def test_cancellation_writer_rejects_changed_turn_request(self):
        self._require_cancellation_writer_rejection(change="turn")

    def _require_cancellation_writer_rejection(self, *, change):
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )
        from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
            SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
        )
        from branespace.app.services.agents.runs.sequential.execution.lifecycle.cancellation_integrity import (
            SequentialAgentRunCancellationIntegrityFence,
        )
        from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
            SequentialRunDelegationState,
        )

        fence = SequentialAgentRunCancellationIntegrityFence
        admit = fence.require_requested_cancellation_current_in_transaction
        inspected = []

        def changed(owner, **values):
            inspected.append(True)
            live = owner._currentness
            with ExitStack() as changes:
                if change == "unavailable":
                    changes.enter_context(
                        patch.object(
                            FunctionToolRunCurrentness,
                            "inspect_lifecycle_currentness",
                            return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
                        )
                    )
                else:
                    changes.enter_context(
                        patch.object(
                            live,
                            "_turn",
                            replace(live._turn, revision=live._turn.revision + 2),
                        )
                    )
                return admit(owner, **values)

        with patch.object(fence, "require_requested_cancellation_current_in_transaction", changed):
            turn = self._require_terminal_cancellation_wins(
                revoke_model=True,
                expected_state=AgentSessionTurnState.OUTCOME_UNKNOWN,
            )
        # An uncertain admission is never retried. A known no-effect rejection
        # permits the original owner's remaining completion attempt after return.
        self.assertEqual(inspected, [True] if change == "unavailable" else [True, True])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            job = reader.runtime.get_job(turn.job_id)
            delegation = reader.sequential_delegations.get(job.payload["delegation_id"])
            self.assertNotIn(
                delegation.state,
                (SequentialRunDelegationState.REVOKED, SequentialRunDelegationState.CLOSED),
            )
            self.assertEqual(
                reader.events.list_events_by_type(
                    event_types=("kernel.agent.run.sequential.cancellation_closed",),
                ),
                (),
            )

    def test_terminal_cancellation_and_currentness_share_one_private_observation(self):
        from branespace.app.services.agents.runs.function_tools.execution import terminal_facts
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        observe = terminal_facts.FunctionToolTerminalFacts.observe_currentness
        acquired, owners = [], []

        @contextmanager
        def observed(owner):
            session = owner._phase.session
            read = session.read_function_tool_invocation_currentness

            def counted(*args, **kwargs):
                facts = read(*args, **kwargs)
                acquired.append(facts)
                return facts

            with patch.object(session, "read_function_tool_invocation_currentness", counted):
                with observe(owner) as rows:
                    self.assertIsNotNone(rows)
                    owners.append(rows)
                    yield rows
                with self.assertRaises(TransactionScopeError):
                    terminal_facts.read_terminal_parent_rows(
                        rows,
                        live=owner._currentness,
                        phase=owner._phase,
                    )

        with patch.object(
            terminal_facts.FunctionToolTerminalFacts, "observe_currentness", observed
        ):
            self.assert_published(self.execute())
        self.assertEqual((len(acquired), len(owners)), (1, 1))
        self.assertIs(acquired[0].run.state, RunState.RUNNING)
        self.assertTrue(owners[0].closed)

    def test_custom_terminal_cancellation_keeps_its_independent_read(self):
        from branespace.app.services.agents.runs.function_tools.execution import terminal_facts
        from branespace.app.services.agents.runs.function_tools.execution.currentness import (
            FunctionToolRunCurrentness,
        )

        observe = terminal_facts.FunctionToolTerminalFacts.observe_currentness
        cancellation = FunctionToolRunCurrentness._turn_cancellation_requested
        owners, calls = [], []

        @contextmanager
        def observed(owner):
            with observe(owner) as rows:
                owners.append(rows)
                yield rows

        def custom(live, **values):
            self.assertNotIn("row_read", values)
            calls.append(True)
            return cancellation(live, **values)

        with (
            patch.object(terminal_facts.FunctionToolTerminalFacts, "observe_currentness", observed),
            patch.object(FunctionToolRunCurrentness, "_turn_cancellation_requested", custom),
        ):
            self.assert_published(self.execute())
        self.assertEqual(owners, [None])
        self.assertEqual(calls, [True])

    def test_terminal_shared_observation_rejects_foreign_private_scope(self):
        from branespace.app.services.agents.runs.function_tools.execution import terminal_facts

        observe = terminal_facts.FunctionToolTerminalFacts.observe_currentness
        acquired = []

        @contextmanager
        def changed(owner):
            session = owner._phase.session
            read = session.read_function_tool_invocation_currentness

            def foreign(*args, **kwargs):
                facts = read(*args, **kwargs)
                acquired.append(facts)
                return replace(
                    facts,
                    conversation_ownership=replace(
                        facts.conversation_ownership,
                        principal_id=str(uuid4()),
                    ),
                )

            with (
                patch.object(session, "read_function_tool_invocation_currentness", foreign),
                observe(owner) as rows,
            ):
                self.assertIsNotNone(rows)
                yield rows

        with patch.object(terminal_facts.FunctionToolTerminalFacts, "observe_currentness", changed):
            turn = self.execute()
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(acquired), 1)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)

    def test_terminal_shared_observation_rejects_writes_between_consumers(self):
        self._require_terminal_observation_mutation_rejected(rollback=False)

    def test_terminal_shared_observation_rejects_rolled_back_writes(self):
        self._require_terminal_observation_mutation_rejected(rollback=True)

    def _require_terminal_observation_mutation_rejected(self, *, rollback):
        from functools import partial
        from importlib import import_module

        from branespace.app.services.agents.runs.function_tools.execution import terminal_facts
        from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
        from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
        from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

        read = terminal_facts._TerminalParentRows.read
        inserted = []

        def changed(owner):
            facts = read(owner)
            if not inserted:
                connection = owner.session._connection
                execute = connection.execute if hasattr(connection, "execute") else None
                for fixture, engine in (
                    (MySQLRestoreFixture, "mysql"),
                    (OracleRestoreFixture, "oracle"),
                    (SQLServerRestoreFixture, "sqlserver"),
                ):
                    if isinstance(self, fixture):
                        statements = import_module(
                            f"branespace.data_layer.{engine}.database.statements"
                        )
                        execute = partial(statements.execute, connection)
                        break
                if rollback:
                    execute(
                        "SAVE TRANSACTION terminal_observation"
                        if isinstance(self, SQLServerRestoreFixture)
                        else "SAVEPOINT terminal_observation"
                    )
                event = owner.session.events.append_in_current_transaction(
                    scope=owner.scope,
                    event_type="fixture.terminal_observation_mutation",
                    actor_id=None,
                    source="fixture",
                    payload={},
                )
                inserted.append(event.id)
                if rollback:
                    if isinstance(self, SQLServerRestoreFixture):
                        execute("ROLLBACK TRANSACTION terminal_observation")
                    elif isinstance(self, OracleRestoreFixture):
                        execute("ROLLBACK TO terminal_observation")
                    else:
                        execute("ROLLBACK TO SAVEPOINT terminal_observation")
                        execute("RELEASE SAVEPOINT terminal_observation")
            return facts

        with (
            patch.object(terminal_facts._TerminalParentRows, "read", changed),
            self._terminal_decisions() as decisions,
        ):
            turn = self.execute()
        self.assertEqual(len(inserted), 1)
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        # A failed currentness observation is uncertainty, never authority loss.
        self.assertEqual([result.state for result in decisions], ["outcome_unknown"])
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.RUNNING)
            self.assertIsNone(reader.events.get_event(inserted[0]))

    @contextmanager
    def _terminal_decisions(self):
        terminalizer = terminalization.SequentialAgentRunTerminalizer
        original, decisions = terminalizer._commit_terminal, []

        def observed(owner, **values):
            result = original(owner, **values)
            decisions.append(result)
            return result

        with patch.object(terminalizer, "_commit_terminal", observed):
            yield decisions

    def test_recall_result_handoff_does_not_reauthorize_internal_value(self):
        from branespace.app.services.memory.operation_invocations import recall_execution

        custody = self.consume()
        with patch.object(
            recall_execution,
            "_profile_reveal_result_state",
            side_effect=AssertionError("internal Recall handoff opened authority"),
        ) as reveal:
            self.assert_published(self.execute(custody))
        self.assertEqual(reveal.call_count, 0)

    def test_recall_revoked_after_provider_return_settles_but_never_reaches_worker(self):
        self._recall_return_change("grant")

    def test_recall_settings_changed_after_provider_return_withholds_worker_delivery(self):
        self._recall_return_change("settings")

    def _recall_return_change(self, change):
        from branespace.app.runtime.agent_worker import session as worker_session
        from branespace.app.services.extensions.management.settings import replace_plugin_settings
        from branespace.app.services.memory.operation_invocations.recall_context import (
            _MemoryRecallContextController,
        )
        from branespace.kernel.domain.memory.memory_operation_invocations import (
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        )
        from tests.integration.agents.function_tool_preparation.coordinators import (
            test_memory as memory_fixture,
        )

        custody, changes, deliveries, enqueued = self.consume(), [], [], []
        freeze = _MemoryRecallContextController.freeze
        send = worker_session._send_host_callback_result
        binding = self.prepared.binding.payload

        def returned(controller):
            result = freeze(controller)
            if not changes and change == "grant":
                with self.reopen().session() as writer:
                    changed = ScopedPermissionGrantService(
                        grants=writer.scoped_permissions,
                        events=writer.events,
                        transactions=writer,
                    ).revoke(
                        actor_id="fixture.admin",
                        caller_plugin_id=binding["agent_provider_plugin_id"],
                        capability_name="memory.recall",
                        risk_class=RiskClass.HIGH,
                        authority_scope_schema_id="memory.recall.authority_scope.v1",
                        authority_scope_digest=binding["memory_recall_authority_scope_digest"],
                    )
                self.assertTrue(changed.grant_found)
                self.assertFalse(changed.already_revoked)
                changes.append(change)
            elif not changes and change == "settings":
                plugin_id = memory_fixture.memory.PROVIDER_ONE_PLUGIN_ID
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    settings = reader.settings.get(plugin_id=plugin_id)
                document = dict(settings.settings)
                document["retention_target"] = {
                    "provider_id": self.document.model_provider_id,
                    "model_id": self.document.model_id,
                }
                self.assertNotEqual(document, settings.settings)
                replace_plugin_settings(
                    home=self.home,
                    plugin_source_roots=(self.root,),
                    plugin_id=plugin_id,
                    expected_revision=settings.revision,
                    command_origin="local.cli",
                    runtime_snapshot=self.generation,
                    storage_provider=self.provider,
                    settings=document,
                )
                changes.append(change)
            return result

        def delivery(**values):
            if values["request"].operation == "memory_recall":
                deliveries.append(True)
                enqueue = values["send_operation_result"]

                def observed(*args, **kwargs):
                    enqueued.append(True)
                    return enqueue(*args, **kwargs)

                values["send_operation_result"] = observed
            return send(**values)

        with (
            patch.object(_MemoryRecallContextController, "freeze", returned),
            patch.object(worker_session, "_send_host_callback_result", delivery),
        ):
            turn = self.execute(custody)
        self.assertEqual(changes, [change])
        self.assertEqual(deliveries, [True])
        self.assertEqual(enqueued, [])
        self.assertEqual(self.source.requests(), [])
        self.assertNotEqual(turn.state, AgentSessionTurnState.COMPLETED)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (outcome,) = reader.events.list_events_by_type(
                event_types=(MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,),
                capability_name="memory.recall",
            )
            self.assertEqual(outcome.payload["outcome_state"], "success")
            (move,) = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(move.state.value, "completed")

    def test_terminal_writer_reads_prefix_once_and_uses_native_write_results(self):
        fence = integrity.SequentialAgentRunTerminalIntegrityFence
        before, receipt = (
            fence.require_terminalizable_in_current_transaction,
            fence.require_terminal_readback,
        )
        apply = terminal_command.apply_sequential_terminal
        inventories, commands = [], []

        def inspect(owner, **values):
            with patch.object(
                integrity, "_require_lifecycle_facts", wraps=integrity._require_lifecycle_facts
            ) as reads:
                result = before(owner, **values)
            inventories.append(reads.call_count)
            return result

        def applied(session, command, **values):
            result = apply(session, command, **values)
            commands.append(command)
            # These exact native results already belong to this writer. Its
            # remaining receipt validation must not fetch them or the Move list.
            for repository, name in (
                (session.runtime, "get_job"),
                (session.runtime, "get_run"),
                (session.runtime, "list_moves_for_run"),
                (session.sequential_delegations, "get"),
                (session.events, "get_event"),
            ):
                patches.enter_context(
                    patch.object(
                        repository,
                        name,
                        side_effect=AssertionError("terminal receipt reread an owned result"),
                    )
                )
            return result

        def validate(owner, **values):
            with patch.object(
                integrity,
                "_require_lifecycle_facts",
                side_effect=AssertionError("terminal receipt repeated prefix scan"),
            ):
                return receipt(owner, **values)

        with ExitStack() as patches:
            patches.enter_context(
                patch.object(fence, "require_terminalizable_in_current_transaction", inspect)
            )
            patches.enter_context(patch.object(fence, "require_terminal_readback", validate))
            patches.enter_context(
                patch.object(terminal_command, "apply_sequential_terminal", applied)
            )
            turn = self.execute()
        self.assert_published(turn)
        self.assertEqual(inventories, [1])
        self.assertEqual(len(commands), 1)

    def test_terminal_native_event_mismatch_rolls_back_without_replay(self):
        self._require_terminal_result_mismatch("event")

    def test_terminal_native_parent_mismatch_rolls_back_without_replay(self):
        self._require_terminal_result_mismatch("parent")

    def _require_terminal_result_mismatch(self, kind):
        apply, commands = terminal_command._TerminalWrites.apply, []

        def changed(writer, command):
            result = apply(writer, command)
            commands.append(command)
            if kind == "event":
                return replace(result, event=replace(result.event, source="fixture.wrong_source"))
            return replace(result, run=replace(result.run, job_id="fixture.wrong_job"))

        with (
            patch.object(terminal_command._TerminalWrites, "apply", changed),
            self._terminal_decisions() as decisions,
        ):
            turn = self.execute()
        # The writer reports its proven rollback as unavailable. The unclosed
        # aggregate turn has no durable terminal outcome that could be published.
        self.assertEqual([result.state for result in decisions], ["unavailable"])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(commands), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_run(commands[0].run.id), commands[0].run)
            self.assertEqual(reader.runtime.get_job(commands[0].job.id), commands[0].job)
            self.assertEqual(
                reader.sequential_delegations.get(commands[0].delegation.delegation_id),
                commands[0].delegation,
            )

    def test_terminal_prefix_cannot_be_borrowed_by_another_scope(self):
        self._require_terminal_prefix_mismatch("scope")

    def test_corrupt_terminal_prefix_count_is_structural_invalid_without_replay(self):
        from branespace.app.services.agents.sessions.contracts.errors import (
            AgentSessionOutcomeUnknown,
        )
        from tests.integration.substrate.restore.sqlserver.fixture import (
            SQLServerRestoreFixture,
            native_fixture_execute,
        )

        custody = self.consume()
        terminalize = terminalization.SequentialAgentRunTerminalizer.terminalize_success
        corrupted, injection_errors = [], []

        def corrupt(owner, **values):
            # Controlled corruption of this disposable Run's derived prefix.
            try:
                with self.reopen().session() as writer, writer.transaction():
                    before = writer.sequential_delegations.get_move_prefix(values["run_id"])
                    if isinstance(self, SQLServerRestoreFixture):
                        native_fixture_execute(
                            writer,
                            "UPDATE [__core__].[agent_run_sequential_move_prefixes] "
                            "SET move_count = move_count + 1",
                        )
                    else:
                        cursor = writer._connection.cursor()
                        try:
                            cursor.execute(
                                "UPDATE agent_run_sequential_move_prefixes "
                                "SET move_count = move_count + 1"
                            )
                        finally:
                            cursor.close()
                    after = writer.sequential_delegations.get_move_prefix(values["run_id"])
                    self.assertEqual(after.move_count, before.move_count + 1)
            except Exception as error:
                injection_errors.append(error)
                raise
            corrupted.append(values["run_id"])
            return terminalize(owner, **values)

        with (
            patch.object(
                terminalization.SequentialAgentRunTerminalizer, "terminalize_success", corrupt
            ),
            self._terminal_decisions() as decisions,
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.execute(custody)
        if injection_errors:
            raise injection_errors[0]
        self.assertEqual(
            [(result.state, result.reason_code) for result in decisions],
            [("unavailable", "structural_invalid")],
        )
        self.assertEqual(len(corrupted), 1)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(self.observations, [])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(corrupted[0]).state, RunState.RUNNING)

    def test_terminal_prefix_rejects_changed_local_acknowledgements(self):
        self._require_terminal_prefix_mismatch("lifecycle")

    def test_terminal_prefix_cannot_be_consumed_twice(self):
        self._require_terminal_prefix_mismatch("repeat")

    def _require_terminal_prefix_mismatch(self, kind):
        fence = integrity.SequentialAgentRunTerminalIntegrityFence
        receipt, reached = fence.require_terminal_readback, []

        def changed(owner, **values):
            reached.append(values["run"].id)
            if kind == "scope":
                owner._validated_prefix = object(), owner._validated_prefix[1]
            elif kind == "repeat":
                receipt(owner, **values)
            else:
                values["lifecycle"] = replace(
                    values["lifecycle"],
                    callback_return_count=values["lifecycle"].callback_return_count + 1,
                )
            return receipt(owner, **values)

        with (
            patch.object(fence, "require_terminal_readback", changed),
            self._terminal_decisions() as decisions,
        ):
            turn = self.execute()
        self.assertEqual([result.state for result in decisions], ["unavailable"])
        self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
        self.assertEqual(len(self.source.requests()), 1)
        self.assertEqual(len(reached), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(reached[0]).state, RunState.RUNNING)

    def test_rejected_late_cancellation_preserves_the_completed_answer(self):
        self._assert_late_cancellation("missing")

    def test_stale_late_cancellation_still_settles_the_durable_request(self):
        self._assert_late_cancellation("stale")

    def test_late_revocation_after_model_completion_withholds_the_answer(self):
        self._assert_late_cancellation("revoked")

    def test_cancellation_reaps_returned_worker_before_normal_close(self):
        self._assert_late_cancellation("reaped")

    def _assert_late_cancellation(self, mode):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from branespace.app.runtime.agent_worker.session import (
            AgentRunSequentialWorkerBootstrapSession,
        )
        from branespace.app.services.agents.runs.function_tools.execution.host_session import (
            FunctionToolWorkerHostSession,
        )

        custody = self.consume()
        original_turn = custody._turn
        controls, futures, publications = [], [], []
        reserved, entered, release = Event(), Event(), Event()
        execute = AgentRunSequentialWorkerBootstrapSession.execute
        reserve = FunctionToolWorkerHostSession.reserve_cancellation_attempt
        publish = FunctionToolWorkerHostSession.publish_cancellation_result
        claim = FunctionToolWorkerHostSession.claim_cancellation_continuation

        def reserved_attempt(host):
            value = reserve(host)
            if value is not None:
                reserved.set()
            return value

        def cancel():
            if mode != "missing":
                self.sessions.cancel_turn(
                    session_id=original_turn.conversation_id,
                    turn_id=original_turn.turn_id,
                    command_origin="local.cli",
                    authority_scope=f"app_home:{self.home}",
                    idempotency_key=str(uuid4()),
                )
            revision = None
            if mode == "stale":
                with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                    revision = (
                        reader.sequential_delegations.get(
                            controls[0]._delegation.delegation_id
                        ).revision
                        + 1
                    )
            return controls[0].cancel(
                reason_code="operator_cancelled", expected_delegation_revision=revision
            )

        def after_execute(worker, **values):
            result = execute(worker, **values)
            futures.append(pool.submit(cancel))
            self.assertTrue(reserved.wait(20))
            if mode == "reaped":
                self.assertTrue(entered.wait(20))
            return result

        def delayed(host, reservation, result):
            publications.append(result.state)
            entered.set()
            self.assertTrue(release.wait(20))
            return publish(host, reservation, result)

        def returned(host, **values):
            self.assertTrue(entered.wait(20))
            release.set()
            return claim(host, **values)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with (
                patch.object(AgentRunSequentialWorkerBootstrapSession, "execute", after_execute),
                patch.object(
                    FunctionToolWorkerHostSession, "reserve_cancellation_attempt", reserved_attempt
                ),
                patch.object(FunctionToolWorkerHostSession, "publish_cancellation_result", delayed),
                patch.object(
                    FunctionToolWorkerHostSession, "claim_cancellation_continuation", returned
                ),
            ):
                try:
                    turn = self.execute(custody, live_control_ready=controls.append)
                finally:
                    release.set()
            self.assertEqual(len(futures), 1)
            attempt = futures[0].result(timeout=20)
        self.assertEqual(
            attempt.state,
            {
                "missing": "unavailable",
                "stale": "revision_conflict",
                "revoked": "revoked",
                "reaped": "revoked",
            }[mode],
        )
        self.assertEqual(publications, [attempt.state] + (["revoked"] if mode == "stale" else []))
        self.assertEqual(len(self.source.requests()), 1)
        if mode == "missing":
            self.assert_published(turn)
        else:
            self.assertIs(turn.state, AgentSessionTurnState.CANCELLED)
            self.assertIsNone(turn.output_message_id)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(
                reader.runtime.get_run(turn.run_id).state,
                RunState.COMPLETED if mode == "missing" else RunState.CANCELLED,
            )
            moves = reader.runtime.list_moves_for_run(turn.run_id)
            self.assertEqual(len(moves), 2)
            self.assertEqual([move.state.value for move in moves], ["completed", "completed"])
        self.assertEqual(
            self.memory_log.read_text().splitlines(),
            ["recall provider call sentinel", "observe provider call sentinel"],
        )

    def test_completion_drains_late_cancellation_loser_without_replaying_effects(self):
        self._assert_completion_drains_cancellation_loser()

    def test_late_cancellation_uncertainty_preserves_acknowledged_completion(self):
        self._assert_completion_drains_cancellation_loser(uncertain_loser=True)

    def test_late_cancellation_uncertainty_does_not_resolve_terminal_commit_loss(self):
        self._assert_completion_drains_cancellation_loser(uncertain_loser=True, lose_ack=True)

    def test_slow_cancellation_loser_preserves_acknowledged_completion(self):
        self._assert_completion_drains_cancellation_loser(slow_loser=True)

    def test_slow_cancellation_loser_does_not_resolve_terminal_commit_loss(self):
        self._assert_completion_drains_cancellation_loser(slow_loser=True, lose_ack=True)

    def _assert_completion_drains_cancellation_loser(
        self,
        *,
        uncertain_loser=False,
        lose_ack=False,
        slow_loser=False,
    ):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from branespace.app.services.agents.runs.function_tools.execution.host_session import (
            FunctionToolWorkerHostSession,
        )
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )
        from branespace.app.services.agents.runs.sequential.execution.lifecycle import (
            live_cancellation,
        )
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
        )

        custody = self.consume()
        controls, requests, results = [], [], []
        reserved, publication, release = Event(), Event(), Event()
        receipt = integrity.SequentialAgentRunTerminalIntegrityFence.require_terminal_readback
        reserve = FunctionToolWorkerHostSession.reserve_cancellation_attempt
        publish = FunctionToolWorkerHostSession.publish_cancellation_result
        claim = FunctionToolWorkerHostSession.claim_cancellation_continuation

        compose = live_cancellation._compose_sequential_agent_run_cancellation
        begin_results = []

        def composed(**values):
            owner = compose(**values)
            begin = owner.begin_cancellation

            def classified(**kwargs):
                result = begin(**kwargs)
                begin_results.append(result.state)
                if uncertain_loser:
                    raise RuntimeError("cancellation loser classification unavailable")
                return result

            owner.begin_cancellation = classified
            return owner

        writer = RunStorage.terminal_commit_writer

        @contextmanager
        def terminal_writer(owner):
            with writer(owner) as phase:
                yield phase
            if lose_ack:
                raise TransactionCommitOutcomeUnknownError("terminal acknowledgement lost")

        def reserve_once(host):
            result = reserve(host)
            if result is not None:
                reserved.set()
            return result

        def complete(fence, **values):
            receipt(fence, **values)
            requests.append(pool.submit(controls[0].cancel, reason_code="operator_cancelled"))
            self.assertTrue(reserved.wait(5))

        def delayed(host, reservation, result):
            results.append(result.state)
            publication.set()
            self.assertTrue(release.wait(5))
            return publish(host, reservation, result)

        def drain(host, **values):
            self.assertTrue(publication.wait(5))
            if not slow_loser:
                release.set()
            try:
                return claim(host, **values)
            finally:
                release.set()

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(
                FunctionToolWorkerHostSession,
                "_cancellation_handoff_max_seconds",
                0.05 if slow_loser else 60.0,
            ),
            patch.object(
                integrity.SequentialAgentRunTerminalIntegrityFence,
                "require_terminal_readback",
                complete,
            ),
            patch.object(
                FunctionToolWorkerHostSession, "reserve_cancellation_attempt", reserve_once
            ),
            patch.object(FunctionToolWorkerHostSession, "publish_cancellation_result", delayed),
            patch.object(FunctionToolWorkerHostSession, "claim_cancellation_continuation", drain),
            patch.object(live_cancellation, "_compose_sequential_agent_run_cancellation", composed),
            patch.object(RunStorage, "terminal_commit_writer", terminal_writer),
        ):
            try:
                turn = self.execute(custody, live_control_ready=controls.append)
            finally:
                release.set()
            self.assertEqual(len(requests), 1)
            expected = "outcome_unknown" if uncertain_loser else "already_terminal"
            if slow_loser:
                with self.assertRaises(
                    live_cancellation.SequentialAgentLiveCancellationUnavailable
                ):
                    requests[0].result(timeout=5)
            else:
                self.assertEqual(requests[0].result(timeout=5).state, expected)
        self.assertEqual(begin_results, ["already_terminal"])
        self.assertEqual(results, [expected])
        if lose_ack:
            self.assertIs(turn.state, AgentSessionTurnState.OUTCOME_UNKNOWN)
            self.assertIsNone(turn.output_message_id)
            self.assertEqual(self.observations, [])
        else:
            self.assert_published(turn)
        self.assertEqual(len(self.source.requests()), 1)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIs(reader.runtime.get_run(turn.run_id).state, RunState.COMPLETED)
