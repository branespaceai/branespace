"""Real-store settlement drift, ordinary fallback and acknowledgement controls."""

import unittest
from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle_types import (
    SequentialMoveOutcomeUnknown,
)
from branespace.data_layer.common.agent_custody.graph_sets import read as graph_reads
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.kernel.domain.extensions.runtime import JobState, MoveState, RunState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionScopeError,
)
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_model import SelectedModelFixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class ModelSettlementContract(SelectedModelFixture):
    def test_fixed_model_settlement_retains_canonical_receipt(self):
        self.arrange()
        original, applied = RunStorage.write, []
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement

                def observed(command, *, scope):
                    with meter.enabled(), meter.measure("model_return"):
                        value = apply(command, scope=scope)
                    self.assertIsNotNone(value)
                    self.assertIs(
                        type(phase.session.transactions._storage_phase), StorageObservationPhase
                    )
                    self.assertIsNone(
                        getattr(phase.session.transactions, "_closed_writer_lifetime", None)
                    )
                    applied.append(value)
                    return value

                with patch.object(phase.session, "apply_function_tool_model_settlement", observed):
                    yield phase

        with patch.object(RunStorage, "write", writer):
            result = self.invoke()
        self.assertEqual(len(applied), 1)
        entries = [
            row["sites"]
            for row in meter.calls
            if row["method"] == "execute" and not row["driver_internal"]
        ]
        mutations = [
            sites
            for sites in entries
            if any(
                site.endswith((":write_document", ":_postgres_graph", ":_server_graph"))
                for site in sites
            )
        ]
        self.assertEqual(len(mutations), 1)
        self.assertFalse(
            any(
                site.endswith((":_relation_windows", ":update_move_state"))
                for sites in entries
                for site in sites
            )
        )
        self.assertEqual(result.move, applied[0].move)
        self.assertEqual(self.durable_moves(), (result.move,))
        self.assertEqual(len(self.requests()), 1)

    def test_model_settlement_rejects_mismatched_completed_prefix(self):
        self.arrange()
        prior = self.invoke().move
        changed = replace(prior, updated_at="2099-01-01T00:00:00.000Z")
        self.assertNotEqual(prior.updated_at, changed.updated_at)
        settle, write, reached, rejected = self.moves._settle, RunStorage.write, [], []

        def mismatch(move, prefix, *args):
            self.assertEqual(prefix, (prior,))
            reached.append(move)
            return settle(move, (changed,), *args)

        @contextmanager
        def writer(owner, operation):
            with write(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement

                def observed(command, *, scope):
                    self.assertEqual(command.prefix, (changed, reached[0]))
                    try:
                        value = apply(command, scope=scope)
                    except TransactionScopeError as error:
                        self.assertEqual(
                            str(error), "Model settlement parents or complete prefix changed."
                        )
                        rejected.append(command)
                        raise
                    self.fail(
                        f"Mismatched prefix was not refused by the fixed writer: {type(value).__name__}"
                    )

                with patch.object(phase.session, "apply_function_tool_model_settlement", observed):
                    yield phase

        with (
            patch.object(self.moves, "_settle", mismatch),
            patch.object(RunStorage, "write", writer),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(reached), 1)
        self.assertEqual(len(rejected), 1)
        moves = self.durable_moves()
        self.assertEqual(len(moves), 2)
        self.assertEqual(moves[0], prior)
        self.assertIs(moves[-1].state, MoveState.RUNNING)
        self.assert_closed(2)

    def test_model_settlement_rejects_changed_job(self):
        self._drift("job")

    def test_model_settlement_rejects_changed_run(self):
        self._drift("run")

    def test_model_settlement_rejects_changed_move(self):
        self._drift("move")

    def test_model_settlement_rejects_changed_completed_prefix(self):
        self._drift("prefix")

    def _drift(self, kind):
        self.arrange()
        if kind == "prefix":
            self.invoke()
        original, changes = self.moves._settle, []

        def changed(move, *args):
            with self.reopen().session() as session, session.transactions.transaction() as scope:
                commands = session.runtime_commands
                if kind == "job":
                    commands.transition_job_in_current_transaction(
                        scope=scope,
                        job_id=self.claim.job.id,
                        state=JobState.FAILED,
                        actor_id="fixture.operator",
                    )
                elif kind == "run":
                    commands.transition_run_in_current_transaction(
                        scope=scope,
                        run_id=self.claim.run.id,
                        state=RunState.FAILED,
                        actor_id="fixture.operator",
                    )
                elif kind == "move":
                    commands.transition_move_in_current_transaction(
                        scope=scope,
                        move_id=move.id,
                        state=MoveState.FAILED,
                        actor_id="fixture.operator",
                    )
                else:
                    # State and identity are natively immutable off the live
                    # tail. Change the earlier row's timestamp, which remains a
                    # captured receipt fact, and prove the write really landed.
                    prior, changed_at = args[0][0], "2099-01-01T00:00:00.000Z"
                    self.assertNotEqual(prior.updated_at, changed_at)
                    dialect, connection = (
                        type(session).__module__.split(".")[2],
                        session._connection,
                    )
                    if dialect in {"sqlite", "postgresql"}:
                        marker = "?" if dialect == "sqlite" else "%s"
                        connection.execute(
                            "UPDATE moves SET updated_at=" + marker + " WHERE id=" + marker,
                            (changed_at, prior.id),
                        ).close()
                    else:
                        bind = (
                            (lambda name: ":" + name)
                            if dialect == "oracle"
                            else (lambda name: "%(" + name + ")s")
                        )
                        import_module(
                            f"branespace.data_layer.{dialect}.database.statements"
                        ).execute(
                            connection,
                            "UPDATE moves SET updated_at="
                            + bind("changed")
                            + " WHERE id="
                            + bind("id"),
                            {"changed": changed_at, "id": prior.id},
                        )
                    self.assertEqual(session.runtime.get_move(prior.id).updated_at, changed_at)
                changes.append(kind)
            return original(move, *args)

        with (
            patch.object(self.moves, "_settle", changed),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(changes, [kind])
        moves = self.durable_moves()
        self.assertEqual(len(moves), 2 if kind == "prefix" else 1)
        self.assertIs(
            moves[0].state,
            MoveState.FAILED
            if kind == "move"
            else MoveState.COMPLETED
            if kind == "prefix"
            else MoveState.RUNNING,
        )
        self.assertIs(moves[-1].state, MoveState.FAILED if kind == "move" else MoveState.RUNNING)
        if kind == "prefix":
            self.assertEqual(moves[0].updated_at, "2099-01-01T00:00:00.000Z")
        self.assert_closed(2 if kind == "prefix" else 1)

    def test_inherited_event_method_substitution_keeps_scalar_path(self):
        self._fallback("event")

    def test_runtime_command_substitution_keeps_scalar_path(self):
        self._fallback("runtime")

    def test_native_helper_substitution_keeps_scalar_path(self):
        self._fallback("helper")

    def test_runtime_reader_substitution_keeps_scalar_path(self):
        self._fallback("reader")

    def test_inner_runtime_receiver_substitution_keeps_scalar_guard(self):
        self._inner_receiver("runtime", "_runtime", "get_move")

    def test_inner_runtime_events_substitution_keeps_scalar_guard(self):
        self._inner_receiver("runtime", "_events", "append")

    def test_inner_runtime_transactions_substitution_keeps_scalar_guard(self):
        self._inner_receiver("runtime", "_transactions", "require_active")

    def test_inner_graph_branes_substitution_keeps_scalar_path(self):
        # The fixed model relation contains Move and event endpoints, so this
        # receiver remains idle. Exact composition still requires its identity.
        self._inner_receiver("graph", "_branes", "get_brane", guard_reached=False)

    def test_inner_graph_relations_substitution_keeps_scalar_guard(self):
        self._inner_receiver("graph", "_relations", "create_relation")

    def test_inner_graph_events_substitution_keeps_scalar_guard(self):
        self._inner_receiver("graph", "_events", "append")

    def test_inner_graph_transactions_substitution_keeps_scalar_guard(self):
        self._inner_receiver("graph", "_transactions", "require_active")

    def _inner_receiver(self, kind, member, method, *, guard_reached=True):
        self.arrange()
        original, declines, guards = RunStorage.write, [], []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                facade = (
                    phase.session.runtime_commands
                    if kind == "runtime"
                    else phase.session.brane_commands
                )
                service, apply = facade._service, phase.session.apply_function_tool_model_settlement
                native = getattr(service, member)

                class GuardedReceiver:
                    def __getattr__(receiver, name):
                        if name == method:

                            def refuse(*args, **kwargs):
                                self.assertIs(
                                    type(phase.session.transactions._storage_phase),
                                    StorageObservationPhase,
                                )
                                self.assertIsNone(
                                    getattr(
                                        phase.session.transactions, "_closed_writer_lifetime", None
                                    )
                                )
                                guards.append(member)
                                raise RuntimeError("fixture_inner_receiver_guard")

                            return refuse
                        return getattr(native, name)

                guarded = GuardedReceiver()

                def observed(command, *, scope):
                    value = apply(command, scope=scope)
                    self.assertIsNone(value)
                    self.assertIs(
                        type(phase.session.transactions._storage_phase), StorageObservationPhase
                    )
                    self.assertIsNone(
                        getattr(phase.session.transactions, "_closed_writer_lifetime", None)
                    )
                    declines.append(member)
                    return value

                with (
                    patch.object(service, member, guarded),
                    patch.object(phase.session, "apply_function_tool_model_settlement", observed),
                ):
                    self.assertIs(getattr(service, member), guarded)
                    yield phase

        with patch.object(RunStorage, "write", writer):
            if guard_reached:
                with self.assertRaises(SequentialMoveOutcomeUnknown):
                    self.invoke()
            else:
                result = self.invoke()
                self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(declines, [member])
        self.assertEqual(guards, [member] if guard_reached else [])
        self.assertEqual(
            [move.state for move in self.durable_moves()],
            [MoveState.RUNNING if guard_reached else MoveState.COMPLETED],
        )
        self.assertEqual(len(self.requests()), 1)
        if guard_reached:
            self.assert_closed(1)

    def _fallback(self, kind):
        self.arrange()
        original, declines, callbacks = RunStorage.write, [], []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement
                target, name = (
                    (phase.session.events, "append_in_current_transaction")
                    if kind == "event"
                    else (phase.session.runtime_commands, "transition_move_in_current_transaction")
                    if kind == "runtime"
                    else (phase.session.runtime, "get_move")
                    if kind == "reader"
                    else (graph_reads, "_query")
                )
                call = getattr(target, name)

                def callback(*args, **kwargs):
                    self.assertIs(
                        type(phase.session.transactions._storage_phase), StorageObservationPhase
                    )
                    self.assertIsNone(
                        getattr(phase.session.transactions, "_closed_writer_lifetime", None)
                    )
                    callbacks.append(kind)
                    return call(*args, **kwargs)

                def observed(command, *, scope):
                    value = apply(command, scope=scope)
                    self.assertIsNone(value)
                    declines.append(kind)
                    return value

                with (
                    patch.object(target, name, callback),
                    patch.object(phase.session, "apply_function_tool_model_settlement", observed),
                ):
                    yield phase

        with patch.object(RunStorage, "write", writer):
            result = self.invoke()
        self.assertEqual(declines, [kind])
        self.assertEqual(bool(callbacks), kind != "helper")
        self.assertIs(result.move.state, MoveState.COMPLETED)
        self.assertEqual(len(self.requests()), 1)

    def test_settlement_cleanup_uncertainty_withholds_without_replay(self):
        self.arrange()
        original, failures = RunStorage.write, []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == "model_move_settle":
                failures.append(True)
                raise TransactionCommittedCleanupError("synthetic unconfirmed cleanup")

        with (
            patch.object(RunStorage, "write", writer),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(failures, [True])
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.COMPLETED])
        self.assert_closed(1)

    def test_fixed_settlement_rejects_prior_unowned_write(self):
        self._unowned_write(rollback=False)

    def test_fixed_settlement_rejects_rolled_back_unowned_write(self):
        self._unowned_write(rollback=True)

    def _unowned_write(self, *, rollback):
        self.arrange()
        original, mutations = RunStorage.write, []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement

                def changed(command, *, scope):
                    def mutate():
                        event = phase.session.events.append(
                            event_type="fixture.settlement_mutated",
                            source="fixture.settlement",
                            actor_id=None,
                            payload={},
                        )
                        self.assertEqual(phase.session.events.get_event(event.id), event)
                        mutations.append(event)

                    if rollback:
                        dialect = type(phase.session).__module__.split(".")[2]
                        connection = phase.session._connection

                        def sql(statement):
                            if dialect in {"sqlite", "postgresql"}:
                                connection.execute(statement).close()
                            else:
                                import_module(
                                    f"branespace.data_layer.{dialect}.database.statements"
                                ).execute(
                                    connection,
                                    statement,
                                )

                        sql(
                            "SAVE TRANSACTION settlement_callback"
                            if dialect == "sqlserver"
                            else "SAVEPOINT settlement_callback"
                        )
                        mutate()
                        sql(
                            "ROLLBACK TRANSACTION settlement_callback"
                            if dialect == "sqlserver"
                            else "ROLLBACK TO settlement_callback"
                            if dialect == "oracle"
                            else "ROLLBACK TO SAVEPOINT settlement_callback"
                        )
                        if dialect not in {"oracle", "sqlserver"}:
                            sql("RELEASE SAVEPOINT settlement_callback")
                        self.assertIsNone(phase.session.events.get_event(mutations[-1].id))
                    else:
                        mutate()
                    return apply(command, scope=scope)

                with patch.object(phase.session, "apply_function_tool_model_settlement", changed):
                    yield phase

        with (
            patch.object(RunStorage, "write", writer),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(len(mutations), 1)
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.RUNNING])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertIsNone(reader.events.get_event(mutations[0].id))
        self.assert_closed(1)

    def test_caught_repeat_of_fixed_command_poisoned_the_whole_writer(self):
        self.arrange()
        original, rejected = RunStorage.write, []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement

                def repeated(command, *, scope):
                    value = apply(command, scope=scope)
                    self.assertIsNotNone(value)
                    with self.assertRaises(TransactionScopeError):
                        apply(command, scope=scope)
                    rejected.append(True)
                    return value

                with patch.object(phase.session, "apply_function_tool_model_settlement", repeated):
                    yield phase

        with (
            patch.object(RunStorage, "write", writer),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(rejected, [True])
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.RUNNING])
        self.assert_closed(1)


class SQLiteModelSettlementTests(ModelSettlementContract, unittest.TestCase):
    def setUp(self):
        self.setup_model(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen

    def test_post_write_move_drift_rolls_back_the_full_model_return(self):
        import sqlite3
        from contextlib import closing

        from branespace.data_layer.sqlite.database.manager import database_path

        self.arrange()
        with closing(sqlite3.connect(database_path(self.home))) as fixture:
            fixture.execute(
                """CREATE TRIGGER fixture_model_drift AFTER UPDATE OF state ON moves
                   WHEN NEW.state='completed' BEGIN
                     UPDATE moves SET created_at='2000-01-01T00:00:00.000Z' WHERE id=NEW.id;
                   END"""
            ).close()
        original, rejections = RunStorage.write, []

        @contextmanager
        def writer(owner, operation):
            with original(owner, operation) as phase:
                if operation != "model_move_settle":
                    yield phase
                    return
                apply = phase.session.apply_function_tool_model_settlement

                def observed(command, *, scope):
                    try:
                        return apply(command, scope=scope)
                    except TransactionScopeError as error:
                        rejections.append(str(error))
                        raise

                with patch.object(phase.session, "apply_function_tool_model_settlement", observed):
                    yield phase

        with (
            patch.object(RunStorage, "write", writer),
            self.assertRaises(SequentialMoveOutcomeUnknown),
        ):
            self.invoke()
        self.assertEqual(rejections, ["Model Move differs from its completed transition."])
        self.assertEqual([move.state for move in self.durable_moves()], [MoveState.RUNNING])
        self.assertEqual(len(self.requests()), 1)
        self.assert_closed(1)

    def _prompt_domains(self):
        with (
            self.provider.phase_session(readonly=True, expected_history=self.history) as owner,
            owner.admitted_read() as (session, _),
        ):
            values = {
                name: session.observe_prompt_reads(dependency=name)
                for name in ("catalog", "authorization", "history")
            }
        self.assertTrue(all(value is not None for value in values.values()))
        return values

    def _observe_model_writers(self, *, substituted_start=False):
        from branespace.data_layer.common.agent_custody.model_start import command as start

        self.arrange()
        for name in ("catalog", "authorization", "history"):
            self.addCleanup(self.provider.local_changes.track_prompt_dependency(name))
        original, records = RunStorage.write, {}

        @contextmanager
        def writer(owner, operation):
            before = self._prompt_domains()
            with original(owner, operation) as phase:
                yield phase
            after = self._prompt_domains()
            records[operation] = before, after

        def forwarded(phase, command):
            return ordinary(phase, command)

        ordinary = start._write
        with patch.object(RunStorage, "write", writer):
            if substituted_start:
                with patch.object(start, "_write", forwarded):
                    result = self.invoke()
            else:
                result = self.invoke()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.durable_moves(), (result.move,))
        return records

    def test_fixed_model_writers_preserve_only_connection_domains(self):
        records = self._observe_model_writers()
        for operation in ("model_move_start_command", "model_move_settle"):
            with self.subTest(operation=operation):
                before, after = records[operation]
                self.assertEqual(after["catalog"], before["catalog"])
                if operation == "model_move_settle":
                    self.assertNotEqual(after["authorization"], before["authorization"])
                else:
                    self.assertEqual(after["authorization"], before["authorization"])
                self.assertNotEqual(after["history"], before["history"])

    def test_substituted_start_program_cannot_preserve_connection_domains(self):
        before, after = self._observe_model_writers(substituted_start=True)[
            "model_move_start_command"
        ]
        for name in before:
            self.assertNotEqual(after[name], before[name])

    def _standalone_model_record(
        self, *, extra_fields=False, substituted=False, foreign=False, trace=False
    ):
        from branespace.data_layer.sqlite.substrate.events import store as events
        from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
        )
        from branespace.kernel.domain.models.model_invocations import (
            MODEL_INVOCATION_STARTED_EVENT_TYPE,
        )

        self.arrange()
        self.invoke()
        kind = (
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            if trace
            else MODEL_INVOCATION_STARTED_EVENT_TYPE
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            event = session.events.list_events_by_type(event_types=(kind,))[-1]
        for name in ("catalog", "authorization", "history"):
            self.addCleanup(self.provider.local_changes.track_prompt_dependency(name))
        before = self._prompt_domains()
        if foreign:
            import subprocess
            import sys

            from branespace.data_layer.sqlite.database.manager import database_path

            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
                    "r=c.execute(\"UPDATE jobs SET updated_at=updated_at||' changed' WHERE id=?\",(sys.argv[2],)); "
                    "assert r.rowcount==1; c.commit()",
                    str(database_path(self.home)),
                    self.claim.job.id,
                ],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        payload = dict(event.payload)
        if extra_fields:
            payload["operation_id"] = "foreign-operation"
        original = events.SQLiteEventStore._append_record

        def forwarded(owner, fields):
            return original(owner, fields)

        from contextlib import nullcontext

        with (
            (
                patch.object(events.SQLiteEventStore, "_append_record", forwarded)
                if substituted
                else nullcontext()
            ),
            self.provider.phase_session(expected_history=self.history) as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=kind,
                source=event.source,
                actor_id=event.actor_id,
                payload=payload,
            )
        return before, self._prompt_domains()

    def test_exact_model_record_preserves_only_connection_domains(self):
        before, after = self._standalone_model_record()
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])

    def test_model_record_with_foreign_operation_fields_invalidates_every_domain(self):
        before, after = self._standalone_model_record(extra_fields=True)
        self.assertTrue(all(after[name] != before[name] for name in before))

    def test_substituted_native_event_program_invalidates_every_domain(self):
        before, after = self._standalone_model_record(substituted=True)
        self.assertTrue(all(after[name] != before[name] for name in before))

    def test_foreign_counter_change_is_not_hidden_by_known_model_record(self):
        before, after = self._standalone_model_record(foreign=True)
        self.assertTrue(all(after[name] != before[name] for name in before))

    def test_duplicate_trace_invalidates_authorization_even_with_model_invocation_id(self):
        before, after = self._standalone_model_record(trace=True)
        self.assertEqual(after["catalog"], before["catalog"])
        self.assertNotEqual(after["authorization"], before["authorization"])
        self.assertNotEqual(after["history"], before["history"])


class ModelSettlementAdapterTests(unittest.TestCase):
    """Exact real compositions and fallback admission, without native I/O."""

    adapters = (
        ("sqlite", "SQLite"),
        ("postgresql", "PostgreSQL"),
        ("mysql", "MySQL"),
        ("oracle", "Oracle"),
        ("sqlserver", "SQLServer"),
    )

    def session(self, dialect, prefix):
        if dialect == "sqlite":
            import sqlite3

            connection = sqlite3.connect(":memory:")
            self.addCleanup(connection.close)
            path = "conversation_turns.composition"
        else:
            # Any accidental native execution fails: this exposes no I/O API.
            connection = SimpleNamespace(autocommit=True)
            path = "composition.session"
        module = import_module(f"branespace.data_layer.{dialect}.agents.{path}")
        session = getattr(module, prefix + "ConversationSession")(connection)
        return session, module._MODEL_SETTLEMENT

    def test_all_five_compositions_construct_an_eligible_settlement_adapter(self):
        for dialect, prefix in self.adapters:
            with self.subTest(dialect=dialect):
                session, adapter = self.session(dialect, prefix)
                self.assertEqual(adapter.dialect, dialect)
                self.assertTrue(adapter.matches(session))
                rebuilt = type(adapter)(
                    dialect,
                    *(
                        type(owner)
                        for owner in (
                            session.runtime,
                            session.events,
                            session.relations,
                            session.branes,
                            session.transactions,
                        )
                    ),
                )
                self.assertTrue(rebuilt.matches(session))

    def assert_declined_before_write(self, session, adapter):
        scope = object()
        phase = StorageObservationPhase(
            session=session,
            scope=scope,
            observation=None,
            observe=lambda: 0,
            active=lambda: True,
        )
        try:
            with (
                patch.object(session.transactions, "_scope", scope),
                patch.object(session.transactions, "_storage_phase", phase),
            ):
                self.assertFalse(adapter.matches(session))
                # Decline precedes command decoding, facts and any closed write.
                self.assertIsNone(adapter.apply(session, object(), scope=scope))
                self.assertIs(session.transactions._storage_phase, phase)
                self.assertFalse(phase._closed)
        finally:
            phase.close()

    def test_supplied_runtime_reader_declines_on_all_five_adapters(self):
        for dialect, prefix in self.adapters:
            with self.subTest(dialect=dialect):
                session, adapter = self.session(dialect, prefix)
                self.assertTrue(adapter.matches(session))
                with patch.object(
                    session.runtime, "get_move", side_effect=RuntimeError("reader guard")
                ) as reader:
                    self.assert_declined_before_write(session, adapter)
                    reader.assert_not_called()
                self.assertTrue(adapter.matches(session))

    def test_shared_cursor_and_native_statement_readers_remain_guarded(self):
        from branespace.data_layer.common.agent_custody.currentness import parents
        from branespace.data_layer.common.transactions import query_parts

        for dialect, prefix in self.adapters:
            with self.subTest(dialect=dialect):
                session, adapter = self.session(dialect, prefix)
                targets = [
                    (parents, "_read"),
                    (parents, "cursor_records"),
                    (query_parts, "cursor_records"),
                    (graph_reads, "_rows"),
                ]
                if dialect in ("mysql", "oracle", "sqlserver"):
                    native = import_module(f"branespace.data_layer.{dialect}.database.statements")
                    targets.extend(((native, "iter_rows"), (native, "rows")))
                for module, name in targets:
                    with (
                        self.subTest(reader=module.__name__ + "." + name),
                        patch.object(
                            module,
                            name,
                            side_effect=RuntimeError("reader guard"),
                        ) as reader,
                    ):
                        self.assert_declined_before_write(session, adapter)
                        reader.assert_not_called()
                    self.assertTrue(adapter.matches(session))

    def test_foreign_reader_receiver_and_missing_writer_remain_rejected(self):
        for dialect, prefix in self.adapters:
            with self.subTest(dialect=dialect):
                session, adapter = self.session(dialect, prefix)
                foreign, _ = self.session(dialect, prefix)
                with patch.object(session.runtime, "get_move", foreign.runtime.get_move):
                    self.assert_declined_before_write(session, adapter)
                with self.assertRaises(TransactionScopeError):
                    adapter.apply(session, object(), scope=object())
