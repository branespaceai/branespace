"""Real native owner retention and maintenance interleaving, without fixtures in counts."""

import importlib
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.data_layer.transactions.phase import fixed_read_boundary
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class FixedProbeContract:
    def probe_request(self, provider):
        with provider.session(readonly=True) as session, session.read_snapshot():
            return SimpleNamespace(history=session.history.current())

    def test_fixed_probe_avoids_generic_snapshot_witnesses(self):
        from branespace.data_layer.transactions.fact_readers import probe_currentness
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider = self.head_provider()
        if provider.expected_revision is None:
            from branespace.kernel.domain.substrate.storage import CoreStorageRevision

            provider = replace(
                provider,
                expected_revision=CoreStorageRevision(
                    self.identity,
                    1,
                    "c" * 64,
                    self.identity.bootstrap_digest,
                ),
            )
        request = self.probe_request(provider)
        expected = probe_currentness(provider, request, dialect=self.dialect)
        with provider.phase_session(readonly=True, expected_history=request.history) as owner:
            manager = type(owner._session.transactions)
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            patch.object(
                manager, "_observation_witness", side_effect=AssertionError("generic witness")
            ),
            meter.enabled(),
            meter.measure("fixed_probe"),
        ):
            actual = probe_currentness(provider, request, dialect=self.dialect)
        self.assertEqual(actual, expected)
        self.assertTrue(meter.report()["valid"])
        self.assertIsNotNone(actual[2])
        if self.dialect == "sqlserver":
            self.assertEqual(meter.report()["windows"]["fixed_probe"]["product"]["execute"], 4)


class PreparationHeadContract:
    def head_provider(self):
        if hasattr(self, "selected"):
            return self.selected()[0]
        return self.provider() if callable(self.provider) else self.provider

    def head_reader(self):
        provider = self.head_provider()
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        return provider, reader

    def test_empty_preparation_interval_uses_fresh_head_and_preserves_changed_runtime(self):
        provider, reader = self.head_reader()
        cursor = reader.read().cursor
        with patch.object(reader, "_read_changes", wraps=reader._read_changes) as full:
            empty = reader._read_with_current_head(cursor=cursor)
            self.assertEqual(empty.cursor, cursor)
            self.assertFalse(empty.invalidate_all)
            self.assertEqual(empty.changed_keys, frozenset())
            self.assertEqual(full.call_count, 0)
            with provider.session() as session, session.transaction():
                session.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    actor_id="fixture",
                    source=PLUGIN_EVENT_SOURCE,
                    payload={"plugin_id": "ai.fixture.other_runtime"},
                )
            changed = reader._read_with_current_head(cursor=cursor, runtime_only=True)
            self.assertFalse(changed.invalidate_all)
            self.assertEqual(
                changed.changed_keys,
                frozenset(
                    {
                        ("plugin", "ai.fixture.other_runtime"),
                        ("plugin_runtime", "ai.fixture.other_runtime"),
                    }
                ),
            )
            self.assertEqual(full.call_count, 1)
            self.assertGreater(changed.cursor.sequence, cursor.sequence)
            self.assertEqual(
                reader._read_with_current_head(cursor=changed.cursor).cursor, changed.cursor
            )
            self.assertEqual(full.call_count, 1)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            provider.session() as session,
            session.transaction(),
        ):
            session.events.append(
                event_type="fixture.rollback", actor_id=None, source="fixture", payload={}
            )
            raise RuntimeError("rollback fixture")
        self.assertEqual(
            reader._read_with_current_head(cursor=changed.cursor).cursor, changed.cursor
        )

    def test_changed_preparation_probe_keeps_full_fallback_snapshot_coherent(self):
        provider, reader = self.head_reader()
        cursor = reader.read().cursor

        def append(plugin):
            with provider.session() as session, session.transaction():
                session.events.append(
                    event_type=PLUGIN_DISABLED_EVENT_TYPE,
                    actor_id="fixture",
                    source=PLUGIN_EVENT_SOURCE,
                    payload={"plugin_id": plugin},
                )

        append("ai.fixture.first")
        original = reader.observe_current
        observed = []

        def between_snapshots(**kwargs):
            pulse = original(**kwargs)
            observed.append(pulse.cursor)
            append("ai.fixture.second")
            return pulse

        with patch.object(reader, "observe_current", between_snapshots):
            changed = reader._read_with_current_head(cursor=cursor)
        self.assertEqual(len(observed), 1)
        self.assertGreater(changed.cursor.sequence, observed[0].sequence)
        self.assertEqual(
            changed.changed_keys,
            frozenset(
                (kind, plugin)
                for kind in ("plugin", "plugin_runtime")
                for plugin in ("ai.fixture.first", "ai.fixture.second")
            ),
        )
        self.assertFalse(changed.invalidate_all)
        self.assertEqual(
            reader._read_with_current_head(cursor=changed.cursor).cursor, changed.cursor
        )

    def test_empty_preparation_interval_never_aliases_foreign_or_malformed_cursor(self):
        _, reader = self.head_reader()
        cursor = reader.read().cursor
        for field in ("store_id", "history_id", "event_id", "event_type", "event_source"):
            malformed = replace(cursor, **{field: str(uuid4())})
            with self.subTest(field=field):
                expected = reader.read(cursor=malformed)
                observed = reader._read_with_current_head(cursor=malformed)
                self.assertEqual(observed, expected)
                self.assertTrue(observed.invalidate_all)
        for changes in ({"sequence": True}, {"sequence": -1}, {"sequence": 2**63}):
            with (
                self.subTest(changes=changes),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader._read_with_current_head(cursor=replace(cursor, **changes))
        for options in ({"cursor": object()}, {"max_events": True}, {"runtime_only": 1}):
            with (
                self.subTest(options=options),
                self.assertRaises(ProfilePreparationChangesUnavailable),
            ):
                reader._read_with_current_head(**({"cursor": cursor} | options))
        reader.close()
        with self.assertRaises(ProfilePreparationChangesUnavailable):
            reader._read_with_current_head(cursor=cursor)

    def test_empty_preparation_interval_withholds_unconfirmed_cleanup_without_fallback(self):
        _, reader = self.head_reader()
        cursor = reader.read().cursor
        cleanup_completed = []
        if self.dialect == "sqlite":
            owner = reader._connection_owner
            original = owner._closed_read_connection

            @contextmanager
            def failed_cleanup(*args, **kwargs):
                with original(*args, **kwargs) as connection:
                    yield connection
                cleanup_completed.append(True)
                raise TransactionScopeError("synthetic preparation cleanup refusal")

            refusal = patch.object(owner, "_closed_read_connection", failed_cleanup)
        else:
            module = importlib.import_module(
                "branespace.data_layer.postgresql.transactions.fixed_reads"
                if self.dialect == "postgresql"
                else f"branespace.data_layer.{self.dialect}.extensions.preparation_changes"
            )
            name = {
                "postgresql": "PostgreSQL",
                "mysql": "MySQL",
                "oracle": "Oracle",
                "sqlserver": "SQLServer",
            }[self.dialect] + "CleanupReceipt"

            class RefusedReceipt(getattr(module, name)):
                @property
                def confirmed(self):
                    return False

                @confirmed.setter
                def confirmed(self, value):
                    if value is True:
                        cleanup_completed.append(True)

            refusal = patch.object(module, name, RefusedReceipt)
        with refusal, patch.object(reader, "_read_changes", wraps=reader._read_changes) as full:
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader._read_with_current_head(cursor=cursor)
            self.assertEqual(full.call_count, 0)
        self.assertTrue(cleanup_completed)


class RetainedProfileContract:
    def test_fixed_probe_reaudits_a_changed_structural_generation(self):
        from branespace.data_layer.transactions.fact_readers import (
            FactComponents,
            probe_currentness,
        )

        provider, owner = self.selected()
        request = self.probe_request(provider)
        owner._structural_profile = None
        components = owner.fact_retention.components(
            self.dialect, lambda: FactComponents(self.dialect)
        )
        audit = Mock(wraps=components.clock.eligible)
        with patch.object(components, "clock", replace(components.clock, eligible=audit)):
            first = probe_currentness(provider, request, dialect=self.dialect)
            self.assertIsNotNone(first[2])
            self.assertEqual(audit.call_count, 1)
            profile = owner._structural_profile
            self.assertIsNotNone(profile)
            self.assertEqual(probe_currentness(provider, request, dialect=self.dialect), first)
            self.assertEqual(audit.call_count, 1)
            self.namespace.provision_runtime_access()
            changed = probe_currentness(provider, request, dialect=self.dialect)
            self.assertIsNotNone(changed[2])
            self.assertEqual(audit.call_count, 2)
            self.assertNotEqual(owner._structural_profile, profile)

    def test_fixed_probe_withholds_result_after_lost_rollback_acknowledgement(self):
        from branespace.data_layer.transactions.fact_readers import probe_currentness
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        provider, owner = self.selected()
        request = self.probe_request(provider)
        probe_currentness(provider, request, dialect=self.dialect)
        native = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.transactions.fixed_reads"
        )
        if self.dialect == "sqlserver":
            original = native._control

            def lost_ack(connection, statement):
                original(connection, statement)
                if native._END in statement:
                    raise OSError("synthetic lost fixed rollback acknowledgement")

            refusal = patch.object(native, "_control", lost_ack)
        else:
            manager = getattr(
                native, ("MySQL" if self.dialect == "mysql" else "Oracle") + "UnitOfWork"
            )
            original = manager._rollback

            def lost_ack(transactions, **kwargs):
                original(transactions, **kwargs)
                raise OSError("synthetic lost fixed rollback acknowledgement")

            refusal = patch.object(manager, "_rollback", lost_ack)
        with refusal, self.assertRaises(TransactionRollbackOutcomeUnknownError):
            probe_currentness(provider, request, dialect=self.dialect)
        self.assertIsNone(owner._structural_profile)

    def selected(self):
        provider = self.provider()
        if self.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections

            owner = MySQLRuntimeConnections(self.runtime, expected_revision=self.revision)
            self.addCleanup(owner.close)
            provider = replace(provider, resources=owner)
        elif self.dialect == "oracle":
            owner = provider.connection_owner
        else:
            owner = provider.connections
        return provider, owner

    def observe_revision(self, provider):
        module = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.change_tracking"
        )
        audit = module.change_tracking_eligible
        with provider.session(readonly=True) as session, fixed_read_boundary(session, self.dialect):
            # SQL Server imports this exact function at module scope.
            target = (
                importlib.import_module("branespace.data_layer.sqlserver.transactions.unit_of_work")
                if self.dialect == "sqlserver"
                else module
            )
            with patch.object(target, "change_tracking_eligible", wraps=audit) as observed:
                result = module.readonly_revision(session._connection, session.transactions)
                self.assertIsNotNone(result)
                calls = observed.call_count
        return result, calls

    def test_profile_reuses_after_clean_exit_and_reaudits_after_grant_generation(self):
        provider, owner = self.selected()
        self.assertIsNone(owner._structural_profile)
        _, cold = self.observe_revision(provider)
        self.assertEqual(cold, 1)
        first = owner._structural_profile
        self.assertIsNotNone(first)
        _, warm = self.observe_revision(provider)
        self.assertEqual(warm, 0)
        self.assertEqual(owner._structural_profile, first)
        self.namespace.provision_runtime_access()
        _, changed = self.observe_revision(provider)
        self.assertEqual(changed, 1)
        self.assertNotEqual(owner._structural_profile, first)

    def test_failed_borrower_cannot_publish_or_keep_a_retained_profile(self):
        provider, owner = self.selected()
        self.observe_revision(provider)
        module = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.change_tracking"
        )
        with (
            self.assertRaisesRegex(RuntimeError, "synthetic closed read"),
            provider.session(readonly=True) as session,
            fixed_read_boundary(session, self.dialect),
        ):
            self.assertIsNotNone(
                module.readonly_revision(session._connection, session.transactions)
            )
            raise RuntimeError("synthetic closed read")
        self.assertIsNone(owner._structural_profile)

    def test_caught_fixed_read_failure_does_not_publish_a_candidate(self):
        provider, owner = self.selected()
        module = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.change_tracking"
        )
        with (
            provider.session(readonly=True) as session,
            self.assertRaisesRegex(RuntimeError, "caught fixed read"),
            fixed_read_boundary(session, self.dialect),
        ):
            self.assertIsNotNone(
                module.readonly_revision(session._connection, session.transactions)
            )
            raise RuntimeError("caught fixed read")
        self.assertIsNone(owner._structural_profile)

    def test_composed_clock_matches_native_revision_under_original_read_witness(self):
        from branespace.data_layer.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )
        from branespace.data_layer.authorization_journal.phase import queries

        provider, _ = self.selected()
        module = importlib.import_module(
            f"branespace.data_layer.{self.dialect}.database.change_tracking"
        )
        with provider.session(readonly=True) as session, fixed_read_boundary(session, self.dialect):
            connection, transactions = session._connection, session.transactions
            expected = module.readonly_revision(connection, transactions)
            witness = module.revision_witness(connection, transactions)
            self.assertIsNotNone(witness)
            access = ProjectionAccess(connection, self.dialect, None)
            records = queries.acquire(
                (module.revision_query_parts(),), read=access.read, dialect=self.dialect
            )
            grouped = queries.split_records(records)
            observed = module.decode_revision(grouped["committed"])
            module.require_revision_witness(connection, transactions, witness)
            self.assertEqual(observed, expected)


class MySQLWriterProfileOrderingTests(MySQLRestoreFixture):
    def test_waiting_writer_reads_dependencies_only_after_committed_namespace_drain(self):
        import sys
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        from branespace.data_layer.mysql.database import change_tracking
        from branespace.data_layer.mysql.transactions import unit_of_work
        from branespace.data_layer.mysql.transactions.connections import MySQLRuntimeConnections
        from branespace.data_layer.transactions.leased_handles import LeaseConnection

        with self.provider().session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        owner = MySQLRuntimeConnections(
            self.runtime, expected_revision=self.revision, expected_history=history
        )
        self.addCleanup(owner.close)
        with owner.session() as (_, manager), manager.transaction() as scope:
            manager.phase_checkpoint(scope)
        retained = owner._structural_profile_entry
        self.assertIsNotNone(retained[1])
        appended, dispatched, release = Event(), Event(), Event()
        dependencies = []
        append, read = self.namespace._append, unit_of_work.row

        def pause_drain(*args):
            append(*args)
            if args[-1] == "draining":
                appended.set()
                self.assertTrue(release.wait(5), "Drain release was not signalled")

        def dispatch(connection, statement, *args, **kwargs):
            if (
                type(connection) is LeaseConnection
                and connection._lease._owner is owner._owner
                and statement == "CALL core_acquire_writer(%s)"
            ):
                dispatched.set()
            return read(connection, statement, *args, **kwargs)

        def waiting_writer():
            # Profile function entry without replacing any pinned reader/native
            # method. The trace runs only in this disposable worker thread.
            previous = sys.getprofile()
            self.assertIsNone(previous)

            def observe(frame, event, _argument):
                if (
                    event == "call"
                    and frame.f_code is change_tracking.writer_profile_dependencies.__code__
                ):
                    dependencies.append(True)

            sys.setprofile(observe)
            try:
                with (
                    self.assertRaises(TransactionScopeError),
                    owner.session() as (connection, unit),
                ):
                    self.assertIs(owner._structural_profile_entry, retained)
                    self.assertIsNotNone(unit._native_observations._key(connection))
                    self.assertEqual(
                        unit_of_work._WRITER_PROFILE_READERS,
                        (
                            unit_of_work.capture_mutation_profile,
                            unit_of_work.writer_profile_dependencies,
                        ),
                    )
                    with unit.transaction() as scope:
                        unit.phase_checkpoint(scope)
                self.assertEqual(scope.outcome, "rolled_back")
            finally:
                sys.setprofile(previous)

        with (
            patch.object(self.namespace, "_append", pause_drain),
            patch.object(unit_of_work, "row", dispatch),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            drain = executor.submit(self.namespace.drain)
            try:
                self.assertTrue(appended.wait(5), "Drain did not hold the writer gate")
                waiter = executor.submit(waiting_writer)
                self.assertTrue(dispatched.wait(5), "Waiting writer did not dispatch its gate")
                self.assertFalse(waiter.done())
                self.assertEqual(dependencies, [])
            finally:
                release.set()
            drain.result(timeout=5)
            waiter.result(timeout=5)
        self.assertEqual(dependencies, [True])
        self.assertIsNone(owner._structural_profile_entry)


class MySQLProfileRetentionTests(
    FixedProbeContract, PreparationHeadContract, RetainedProfileContract, MySQLRestoreFixture
):
    dialect = "mysql"

    def test_fixed_probe_rejects_maintenance_hidden_by_its_snapshot(self):
        from branespace.data_layer.transactions import fact_readers

        provider, owner = self.selected()
        request = self.probe_request(provider)
        fact_readers.probe_currentness(provider, request, dialect=self.dialect)
        acquire = fact_readers._current_clock

        def change_after_read(*args, **kwargs):
            result = acquire(*args, **kwargs)
            self.namespace.provision_runtime_access()
            return result

        with (
            patch.object(fact_readers, "_current_clock", change_after_read),
            self.assertRaisesRegex(TransactionScopeError, "structural profile changed"),
        ):
            fact_readers.probe_currentness(provider, request, dialect=self.dialect)
        self.assertIsNone(owner._structural_profile)

    def test_maintenance_interval_cannot_hide_behind_equal_old_snapshot(self):
        from branespace.data_layer.mysql.database.change_tracking import readonly_revision

        provider, owner = self.selected()
        self.observe_revision(provider)
        with (
            self.assertRaisesRegex(TransactionScopeError, "structural profile changed"),
            provider.session(readonly=True) as session,
            fixed_read_boundary(session, self.dialect),
        ):
            self.assertIsNotNone(readonly_revision(session._connection, session.transactions))
            # Same grants before and after; only the monotonic structural
            # generation records the completed maintenance interval.
            self.namespace.provision_runtime_access()
        self.assertIsNone(owner._structural_profile)

    def test_confirmation_failure_withholds_result_and_retires_profile(self):
        from branespace.data_layer.mysql.database.change_tracking import readonly_revision
        from branespace.data_layer.mysql.transactions import unit_of_work

        provider, owner = self.selected()
        self.observe_revision(provider)
        native_row = unit_of_work.row

        def read(connection, statement, *args, **kwargs):
            if statement.startswith("SELECT core_schema_current.*"):
                raise RuntimeError("synthetic post-cleanup confirmation")
            return native_row(connection, statement, *args, **kwargs)

        with (
            self.assertRaisesRegex(RuntimeError, "post-cleanup confirmation"),
            provider.session(readonly=True) as session,
            patch.object(unit_of_work, "row", side_effect=read),
            fixed_read_boundary(session, self.dialect),
        ):
            self.assertIsNotNone(readonly_revision(session._connection, session.transactions))
        self.assertIsNone(owner._structural_profile)

    def test_lost_snapshot_rollback_acknowledgement_withholds_profile(self):
        from branespace.data_layer.mysql.database.change_tracking import readonly_revision
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        provider, owner = self.selected()
        self.observe_revision(provider)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            provider.session(readonly=True) as session,
        ):
            rollback = session.transactions._rollback

            def lost_acknowledgement(*args, **kwargs):
                rollback(*args, **kwargs)
                raise OSError("synthetic lost rollback acknowledgement")

            with (
                patch.object(session.transactions, "_rollback", side_effect=lost_acknowledgement),
                fixed_read_boundary(session, self.dialect),
            ):
                self.assertIsNotNone(readonly_revision(session._connection, session.transactions))
        self.assertIsNone(owner._structural_profile)


class OracleProfileRetentionTests(
    FixedProbeContract, PreparationHeadContract, RetainedProfileContract, OracleRestoreFixture
):
    dialect = "oracle"

    def test_permitted_enabled_roles_remain_admitted_and_bind_the_retained_profile(self):
        from uuid import uuid4

        from branespace.data_layer.transactions.fact_readers import probe_currentness

        role = "BRANE_P_" + uuid4().hex[:16].upper()

        def drop_role():
            with self.native.admin() as connection, connection.cursor() as cursor:
                cursor.execute(f"DROP ROLE {role}")

        with self.native.admin() as connection, connection.cursor() as cursor:
            cursor.execute(f"CREATE ROLE {role}")
            self.addCleanup(drop_role)
            cursor.execute(f"GRANT {role} TO {self.runtime.user}")
        provider, owner = self.selected()
        _, cold = self.observe_revision(provider)
        self.assertEqual(cold, 1)
        self.assertEqual(owner._structural_profile[2][3], (role,))
        _, warm = self.observe_revision(provider)
        self.assertEqual(warm, 0)
        request = self.probe_request(provider)
        self.assertIsNotNone(probe_currentness(provider, request, dialect=self.dialect)[2])
        self.assertEqual(owner._structural_profile[2][3], (role,))


class SQLServerProfileRetentionTests(
    FixedProbeContract, PreparationHeadContract, RetainedProfileContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"

    def test_fixed_read_return_preserves_native_profile_without_repeated_reset(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerCleanupReceipt
        from branespace.data_layer.sqlserver.database.statements import row, rows
        from branespace.data_layer.sqlserver.transactions.fixed_reads import _snapshot
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        provider = self.head_provider()
        resources = provider.connections
        options = dict(
            readonly=True,
            expected_revision=provider.expected_revision,
            expected_history=provider.expected_history,
        )
        transports = []
        with patch.object(
            resources, "_reset", side_effect=AssertionError("redundant native reset")
        ):
            for _ in range(2):
                receipt = SQLServerCleanupReceipt()
                with resources.borrow(
                    provider.destination, cleanup_receipt=receipt, **options
                ) as connection:
                    transports.append(connection.native_for_validation())
                    manager = SQLServerUnitOfWork(connection, readonly=True)
                    with _snapshot(manager):
                        self.assertEqual(row(connection, "SELECT 1 AS value"), {"value": 1})
                self.assertTrue(receipt.confirmed)
                self.assertTrue(manager._retired)
        self.assertIs(transports[0], transports[1])
        with resources.borrow(provider.destination, **options) as connection:
            observed = row(
                connection,
                "SELECT @@TRANCOUNT AS nesting,@@LOCK_TIMEOUT AS timeout,"
                "transaction_isolation_level AS isolation FROM sys.dm_exec_sessions WHERE session_id=@@SPID",
            )
            self.assertEqual(observed, {"nesting": 0, "timeout": 5000, "isolation": 2})
            self.assertEqual(len(rows(connection, "SELECT 1 AS value UNION ALL SELECT 2")), 2)

    def test_fixed_probe_refuses_unowned_begin_without_speculative_rollback(self):
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions import fixed_reads
        from branespace.data_layer.transactions.fact_readers import probe_currentness

        provider, owner = self.selected()
        request = self.probe_request(provider)
        original = fixed_reads._control
        for fault in ("foreign_transaction", "implicit_mode", "lost_begin_reply"):
            with self.subTest(fault=fault):
                commands, states = [], []

                def refuse_begin(
                    connection, statement, *, fault=fault, commands=commands, states=states
                ):
                    commands.append(statement)
                    if fault == "foreign_transaction":
                        original(connection, "BEGIN TRANSACTION;")
                    elif fault == "implicit_mode":
                        original(connection, "SET IMPLICIT_TRANSACTIONS ON;")
                    try:
                        original(connection, statement)
                        raise OSError("synthetic lost begin reply")
                    finally:
                        states.append(
                            row(
                                connection,
                                "SELECT @@TRANCOUNT AS depth,(@@OPTIONS & 2) AS implicit_mode",
                            )
                        )

                with (
                    patch.object(fixed_reads, "_control", refuse_begin),
                    self.assertRaises(TransactionScopeError),
                ):
                    probe_currentness(provider, request, dialect=self.dialect)
                # Admission failure never runs either rollback command. The
                # private transport is discarded, including any acquired locks.
                self.assertEqual(len(commands), 1)
                self.assertEqual(
                    states,
                    [
                        {
                            "depth": 0 if fault == "implicit_mode" else 1,
                            "implicit_mode": 2 if fault == "implicit_mode" else 0,
                        }
                    ],
                )
                self.assertIsNone(owner._structural_profile)
                self.assertEqual(owner.state().owned, 0)
        self.namespace.provision_runtime_access()
        self.assertIsNotNone(probe_currentness(provider, request, dialect=self.dialect)[2])

    def test_fixed_probe_refuses_maintenance_and_releases_partial_lock_acquisition(self):
        from branespace.data_layer.sqlserver.database.connection import open_connection
        from branespace.data_layer.sqlserver.database.locks import session_lock
        from branespace.data_layer.transactions.fact_readers import probe_currentness

        provider, owner = self.selected()
        request = self.probe_request(provider)
        probe_currentness(provider, request, dialect=self.dialect)
        with open_connection(self.operator) as connection:
            for purpose in ("initialization", "managed:barrier"):
                with (
                    self.subTest(purpose=purpose),
                    session_lock(
                        connection,
                        self.operator.namespace,
                        purpose,
                    ),
                ):
                    with self.assertRaises(TransactionScopeError):
                        probe_currentness(provider, request, dialect=self.dialect)
                    self.assertIsNone(owner._structural_profile)
                    self.assertEqual(owner.state().owned, 0)
            # In the second refusal, the first shared lock was already acquired.
            # An exclusive acquisition proves that transport disposal released it.
            with session_lock(connection, self.operator.namespace, "initialization"):
                pass
        self.assertIsNotNone(probe_currentness(provider, request, dialect=self.dialect)[2])

    def test_fixed_probe_rejects_lost_maintenance_custody(self):
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions.fixed_reads import (
            _maintenance_controls,
        )
        from branespace.data_layer.transactions import fact_readers
        from branespace.kernel.ports.substrate.transactions import (
            TransactionRollbackOutcomeUnknownError,
        )

        provider, owner = self.selected()
        request = self.probe_request(provider)
        fact_readers.probe_currentness(provider, request, dialect=self.dialect)
        original = fact_readers._current_clock

        def release_lock(session, components, **kwargs):
            result = original(session, components, **kwargs)
            key = _maintenance_controls(session._connection)[3][0]
            self.assertEqual(
                row(
                    session._connection,
                    "DECLARE @result int; EXEC @result=sys.sp_releaseapplock "
                    "@Resource=%(key)s,@LockOwner='Session',@DbPrincipal='public'; SELECT @result AS result",
                    {"key": key},
                ),
                {"result": 0},
            )
            return result

        with (
            patch.object(fact_readers, "_current_clock", release_lock),
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
        ):
            fact_readers.probe_currentness(provider, request, dialect=self.dialect)
        self.assertIsNone(owner._structural_profile)
        self.assertEqual(owner.state().owned, 0)
        self.namespace.provision_runtime_access()

    def test_nonretaining_cleanup_requires_exact_acknowledged_native_close(self):
        from branespace.data_layer.sqlserver.database.connection import SQLServerCleanupReceipt
        from branespace.data_layer.sqlserver.database.statements import row
        from branespace.data_layer.sqlserver.transactions import ownership
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        for lose_ack in (False, True):
            with self.subTest(lost_close_acknowledgement=lose_ack):
                owner = ownership.SQLServerRuntimeConnections(self.runtime, retain=False)
                receipt = SQLServerCleanupReceipt()
                original = ownership.open_connection

                @contextmanager
                def close_boundary(*args, _original=original, _lose_ack=lose_ack, **kwargs):
                    with _original(*args, **kwargs) as connection:
                        yield connection
                    if _lose_ack:
                        raise OSError("synthetic lost native close acknowledgement")

                with (
                    patch.object(ownership, "open_connection", close_boundary),
                    owner.borrow(
                        self.runtime, readonly=True, cleanup_receipt=receipt
                    ) as connection,
                ):
                    SQLServerUnitOfWork(connection)
                    self.assertEqual(row(connection, "SELECT 1 AS value"), {"value": 1})
                    self.assertFalse(receipt.confirmed)
                self.assertEqual(receipt.confirmed, not lose_ack)
                self.assertIsNone(owner._structural_profile)
                self.assertEqual(owner.state().idle, 0)
                if lose_ack:
                    self.assertEqual(owner.state().failed_closures, 1)
                    with self.assertRaises(CoreStorageUnavailable):
                        owner.close()
                else:
                    self.assertEqual(owner.state().owned, 0)
                    owner.close()


class SQLitePreparationHeadTests(PreparationHeadContract, TestCase):
    dialect = "sqlite"

    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )

        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.plugin_configuration_storage()

    def test_missing_selected_file_cannot_release_empty_preparation(self):
        _, reader = self.head_reader()
        cursor = reader.read().cursor
        path = reader._path
        moved = path.with_suffix(".absent")
        path.rename(moved)
        try:
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                reader._read_with_current_head(cursor=cursor)
            self.assertFalse(path.exists())
        finally:
            moved.rename(path)

    def test_selected_preparation_head_rejects_a_restored_history(self):
        from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
        from tests.integration.substrate.restore.native.test_history import (
            SQLiteStorageHistoryTests,
        )

        fixture = SQLiteStorageHistoryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        history = fixture.enroll()
        provider = fixture.provider(history)
        owner = SQLiteConnectionOwner(
            provider.path,
            expected_identity=provider.expected_identity,
            expected_revision=provider.expected_revision,
            expected_history=history,
        )
        self.addCleanup(owner.close)
        provider = replace(provider, connection_owner=owner)
        reader = provider.preparation_reader()
        self.addCleanup(reader.close)
        cursor = reader.read().cursor
        self.assertEqual(reader._read_with_current_head(cursor=cursor).cursor, cursor)
        restored = fixture.publish_next(history)
        self.assertNotEqual(restored.history_id, history.history_id)
        for read in (reader.read, reader._read_with_current_head):
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                read(cursor=cursor)


class SQLiteCurrentnessProbeTests(FixedProbeContract, TestCase):
    from tests.integration.substrate.restore.native.test_history import SQLiteStorageHistoryTests

    dialect = "sqlite"
    setUp = SQLiteStorageHistoryTests.setUp
    provider = SQLiteStorageHistoryTests.provider
    head_provider = PreparationHeadContract.head_provider


class PostgreSQLPreparationHeadTests(
    FixedProbeContract, PreparationHeadContract, PostgreSQLRestoreFixture
):
    dialect = "postgresql"


class ProfileSetContract:
    """Public profile reads keep canonical validation and bounded native calls."""

    def create_profiles(self):
        from branespace.kernel.services.composition_presets.sequential_agent_run import (
            SequentialAgentRunCompositionPresetService,
        )
        from tests.integration.agents.function_tools.profiles.test_saved_presets import document

        provider = self.provider()
        with provider.session() as session:
            service = SequentialAgentRunCompositionPresetService(
                presets=session.agent_profile_presets,
                events=session.events,
                transactions=session,
            )
            records = tuple(
                service.create(
                    preset_id="preset_" + str(index) * 32,
                    document=replace(document(), display_name=f"Profile {index} — Žluťoučký"),
                    timestamp="2026-11-02T12:00:00.000Z",
                    command_origin="local.cli",
                    actor_id="local.node.operator",
                ).record
                for index in range(1, 4)
            )
            with session.read_snapshot():
                history = session.history.current()
        return provider, records, history

    def test_profile_sets_bound_reads_and_keep_binding_order(self):
        from pathlib import Path

        from branespace.data_layer.agent_custody.currentness import profiles
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        provider, expected, history = self.create_profiles()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.agent_profile_presets
            with meter.enabled(), meter.measure("single"):
                self.assertEqual(store.get(expected[0].preset_id), expected[0])
            with meter.enabled(), meter.measure("page"):
                actual = store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            self.assertEqual(actual, expected)
            with (
                patch.object(profiles, "_BATCH", 2),
                meter.enabled(),
                meter.measure("bounded_page"),
            ):
                actual = store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            self.assertEqual(actual, expected)
        report = meter.report()
        self.assertTrue(report["valid"])
        # Listing adds one identity-page query. Everything else is one native
        # query per bounded set, including canonical events and binding rows.
        for window, count in (("single", 1), ("page", 2), ("bounded_page", 3)):
            with self.subTest(window=window):
                self.assertEqual(report["windows"][window]["product"].get("execute", 0), count)

    def test_profile_page_validates_only_consumed_records_and_rejects_bad_canonical_tail(self):
        from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
            SequentialAgentRunCompositionPresetValidationError,
        )

        provider, expected, history = self.create_profiles()
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_REPLACED_EVENT_TYPE,
                actor_id="local.node.operator",
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                payload={"preset_id": expected[2].preset_id},
            )
        with (
            provider.phase_session(readonly=True, expected_history=history) as owner,
            owner.admitted_read() as (session, _),
        ):
            store = session.agent_profile_presets
            self.assertEqual(
                store.list_records(limit=2, after_preset_id=None, include_deleted=False),
                expected[:2],
            )
            with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                store.list_records(limit=3, after_preset_id=None, include_deleted=False)
            with self.assertRaises(SequentialAgentRunCompositionPresetValidationError):
                store.get(expected[2].preset_id)


class SQLiteProfileSetTests(ProfileSetContract, TestCase):
    from tests.integration.substrate.restore.native.test_history import SQLiteStorageHistoryTests

    setUp = SQLiteStorageHistoryTests.setUp
    provider = SQLiteStorageHistoryTests.provider

    def test_profile_event_read_does_not_replay_version_history(self):
        import json
        import sqlite3
        from contextlib import closing

        from branespace.data_layer.agent_custody.currentness.profiles import _COLUMNS, _query

        identity = "preset_" + "1" * 32
        with closing(sqlite3.connect(":memory:")) as connection:
            for role, table in (
                ("profile", "agent_run_sequential_composition_presets"),
                ("binding", "agent_run_function_tool_preset_bindings"),
                ("event", "events"),
            ):
                fields = ",".join(
                    name + (" INTEGER" if name in {"sequence", "ordinal"} else " TEXT")
                    for name in _COLUMNS[role]
                )
                connection.execute(f"CREATE TABLE {table} ({fields})")
            connection.execute(
                "CREATE INDEX profile_history ON events(json_extract(payload_json,'$.preset_id'),sequence DESC)"
            )
            connection.execute(
                "INSERT INTO agent_run_sequential_composition_presets(preset_id,family) VALUES(?,?)",
                (identity, "ordinary"),
            )
            sql, parameters = _query(
                (identity,),
                "sqlite",
                "json_extract(payload_json,'$.preset_id') = w.preset_id",
            )
            work = []
            for start, end in ((0, 20), (20, 5000)):
                connection.executemany(
                    "INSERT INTO events(sequence,id,event_type,payload_json) VALUES(?,?,?,?)",
                    (
                        (
                            index,
                            str(index),
                            "kernel.agent_run.sequential_composition_preset.replaced",
                            json.dumps({"preset_id": identity}),
                        )
                        for index in range(start, end)
                    ),
                )
                steps = [0]

                def progress(counter=steps):
                    counter[0] += 1

                connection.set_progress_handler(progress, 1)
                try:
                    self.assertEqual(len(connection.execute(sql, parameters).fetchall()), 3)
                finally:
                    connection.set_progress_handler(None, 0)
                work.append(steps[0])
            self.assertLessEqual(work[1], work[0] * 3)


class PostgreSQLProfileSetTests(ProfileSetContract, PostgreSQLRestoreFixture):
    pass


class MySQLProfileSetTests(ProfileSetContract, MySQLRestoreFixture):
    pass


class OracleProfileSetTests(ProfileSetContract, OracleRestoreFixture):
    pass


class SQLServerProfileSetTests(ProfileSetContract, SQLServerRestoreFixture):
    pass
