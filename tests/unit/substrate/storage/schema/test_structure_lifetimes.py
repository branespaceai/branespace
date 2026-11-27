"""Physical structure pins expire at maintenance, not on each fact getter."""

import importlib.util
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.data_layer.common.transactions.connections import LocalStorageChanges
from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.unit.substrate.storage.resources.fixture import Transports


class FixedReadEntryTests(unittest.TestCase):
    def fixture(self):
        from threading import get_ident

        from branespace.data_layer.common.transactions.fact_readers import _FixedReadEntry

        connection = object()
        transactions = SimpleNamespace(
            _connection=connection,
            _read_token=None,
            _storage_phase=None,
            _scope=None,
            _uncertain=False,
        )
        session = SimpleNamespace(
            transactions=transactions,
            _connection=connection,
            _expected_history=None,
            _expected_revision=None,
            _require_read_participants=lambda: None,
        )
        owner = SimpleNamespace(
            _session=session, _closed=False, _entered=True, _used=True, _thread=get_ident()
        )
        components, initial = object(), ("native", 1)
        witness = Mock(return_value=initial)
        return owner, _FixedReadEntry(transactions, components, witness, initial)

    def test_adjacent_entry_is_lent_once_but_callback_path_acquires_fresh(self):
        from branespace.data_layer.common.transactions.observations import _currentness_fact_phase

        for callback in (None, object()):
            with self.subTest(callback=callback is not None):
                owner, entry = self.fixture()
                witness, initial = entry.for_phase(
                    owner._session.transactions, entry.components, callback=callback
                )
                with _currentness_fact_phase(owner, None, witness=witness, initial=initial):
                    self.assertEqual(witness.call_count, 0 if callback is None else 1)
                self.assertEqual(witness.call_count, 1 if callback is None else 2)
                self.assertIsNone(owner._session.transactions._storage_phase)
                self.assertIsNone(owner._session.transactions._read_token)

    def test_handoff_keeps_exit_refusal_and_cannot_change_its_owner(self):
        from branespace.data_layer.common.transactions.observations import _currentness_fact_phase

        for changed in ("native", "rollback", "connection", "manager"):
            with self.subTest(changed=changed):
                owner, entry = self.fixture()
                transactions = owner._session.transactions
                for manager, components in ((object(), entry.components), (transactions, object())):
                    with self.assertRaises(TransactionScopeError):
                        entry.for_phase(manager, components, callback=None)
                with (
                    self.assertRaises(TransactionScopeError),
                    _currentness_fact_phase(
                        owner,
                        None,
                        witness=entry.witness,
                        initial=entry.initial,
                    ),
                ):
                    if changed == "native":
                        entry.witness.return_value = ("another transaction", 1)
                    elif changed == "rollback":
                        transactions._uncertain = True
                    elif changed == "connection":
                        transactions._connection = object()
                    else:
                        owner._session.transactions = object()
                self.assertIsNone(transactions._storage_phase)
                self.assertIsNone(transactions._read_token)


class PhysicalStructureLifetimeTests(unittest.TestCase):
    def test_interval_consumes_adjacent_fresh_entry_and_returns_fresh_leave_witness(self):
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval

        interval = object.__new__(_PromptWriteInterval)
        interval.depth, interval.safe, interval.entry_pending, interval.last = (
            0,
            True,
            False,
            ("transaction", 7),
        )
        interval.preserved, interval.fragments = frozenset({"history"}), []
        interval._witness = Mock(return_value=("transaction", 8))
        interval.enter({"history"}, _checked=("transaction", 7))
        interval._witness.assert_not_called()
        self.assertEqual(interval.leave(), ("transaction", 8))
        interval._witness.assert_called_once()
        self.assertTrue(interval.safe)
        interval.enter({"history"}, _checked=("transaction", 9))
        self.assertFalse(interval.safe)
        self.assertFalse(interval.preserved)

    def test_interval_without_adjacent_witness_keeps_native_mutation_detection(self):
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval

        interval = object.__new__(_PromptWriteInterval)
        interval.depth, interval.safe, interval.entry_pending, interval.last = (
            0,
            True,
            False,
            ("transaction", 7),
        )
        interval.preserved, interval.fragments = frozenset({"history"}), []
        interval._witness = Mock(return_value=("transaction", 8))
        interval.enter({"history"})
        interval._witness.assert_called_once()
        self.assertFalse(interval.safe)

    def test_local_maintenance_retires_idle_transport_before_next_borrow(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        with source.owner.lease("runtime", readonly=True) as lease:
            first = lease.connection
            lease.mark_reusable()
        source.owner.changes.invalidate_structure()
        with source.owner.lease("runtime", readonly=True) as lease:
            self.assertIsNot(lease.connection, first)
            self.assertTrue(first.closed)
            lease.mark_reusable()

    def test_active_transport_is_not_repooled_after_local_maintenance(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        with source.owner.lease("runtime", readonly=True) as lease:
            first = lease.connection
            source.owner.changes.invalidate_structure()
            lease.mark_reusable()
        self.assertTrue(first.closed)

    def test_open_racing_local_maintenance_closes_unpublished_transport(self):
        source = Transports()
        self.addCleanup(source.owner.close)
        source.on_open = source.owner.changes.invalidate_structure
        with (
            self.assertRaises(CoreStorageUnavailable),
            source.owner.lease("runtime", readonly=True),
        ):
            self.fail("Stale opening must not publish a lease")
        self.assertEqual(len(source.handles), 1)
        self.assertTrue(source.handles[0].closed)

    def test_sqlite_foreign_maintenance_revision_retires_exact_transport(self):
        owner = object.__new__(SQLiteConnectionOwner)
        owner._pins, owner.changes = (None, object(), None), LocalStorageChanges()
        native = object()
        connection = SimpleNamespace(
            _require_live=lambda: None, _lease=SimpleNamespace(connection=native, discard=Mock())
        )
        owner._physical_revisions = {id(native): (native, 0, 7)}
        owner.require_structure_revision(connection, 7)
        connection._lease.discard.assert_not_called()
        with self.assertRaises(TransactionScopeError):
            owner.require_structure_revision(connection, 8)
        connection._lease.discard.assert_called_once()
        self.assertEqual(owner.changes.structure_generation, 1)

    def test_sqlite_same_revision_cannot_reuse_wrong_or_locally_retired_physical(self):
        for wrong_physical in (False, True):
            with self.subTest(wrong_physical=wrong_physical):
                owner = object.__new__(SQLiteConnectionOwner)
                owner._pins, owner.changes = (None, object(), None), LocalStorageChanges()
                native = object()
                owner._physical_revisions = {
                    id(native): (object() if wrong_physical else native, 0, 7)
                }
                if not wrong_physical:
                    owner.changes.invalidate_structure()
                connection = SimpleNamespace(
                    _require_live=lambda: None,
                    _lease=SimpleNamespace(connection=native, discard=Mock()),
                )
                with self.assertRaises(TransactionScopeError):
                    owner.require_structure_revision(connection, 7)
                connection._lease.discard.assert_called_once()

    @unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires optional Oracle driver")
    def test_oracle_foreign_maintenance_revision_refuses_before_reuse(self):
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        owner = object.__new__(OracleConnectionOwner)
        owner.changes = LocalStorageChanges()
        native = object()
        owner._physical_profiles = {id(native): (native, 0, True, 7)}
        self.assertTrue(owner._physical_profile(native))
        owner._require_structure_revision(native, 7)
        with self.assertRaises(TransactionScopeError):
            owner._require_structure_revision(native, 8)
        self.assertIsNone(owner._physical_profile(native))
        self.assertEqual(owner.changes.structure_generation, 1)

    @unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires optional Oracle driver")
    def test_oracle_ordinary_schema_check_keeps_clock_eligibility_independent(self):
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        owner = object.__new__(OracleConnectionOwner)
        owner.changes = LocalStorageChanges()
        native = object()
        owner._physical_profiles = {id(native): (native, 0, False, 7)}
        owner.require_structure_revision(native, 7)
        self.assertIs(owner._physical_profile(native), False)
        with self.assertRaises(TransactionScopeError):
            owner.require_structure_revision(native, 8)
        self.assertIsNone(owner._physical_profile(native))


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class SealedPromptWriterExitTests(unittest.TestCase):
    """Actual Oracle owner and compiled readers over an inert cursor, never a DB."""

    def fixture(self, *, cached=False, sealed=True):
        from branespace.data_layer.common.transactions.fact_readers import FactComponents
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval
        from branespace.data_layer.common.transactions.phase import _ClosedWriterExit
        from branespace.data_layer.oracle.transactions.unit_of_work import (
            OracleUnitOfWork,
            _OracleScope,
        )

        class Cursor:
            description = tuple(
                SimpleNamespace(name=name)
                for name in (
                    "record_role",
                    "record_key",
                    "record_position",
                    "committed_change_namespace",
                    "committed_change_revision",
                    "committed_change_commit_scn",
                )
            )

            def __enter__(self):
                return self

            def __exit__(self, *error):
                pass

            def execute(self, *args, **kwargs):
                pass

            def fetchall(self):
                return [("committed_change", "1", None, "OWNER", 8, 100)]

        connection = SimpleNamespace(
            autocommit=False, transaction_in_progress=True, cursor=Mock(side_effect=Cursor)
        )
        manager = OracleUnitOfWork(connection)
        scope = manager._scope = _OracleScope(manager)
        scope.native_transaction_id, manager._admission_step = "transaction", 7
        native = ["transaction", 7]
        manager._native_witness = Mock(side_effect=lambda: tuple(native))
        session = SimpleNamespace(transactions=manager, _connection=connection)
        interval = object.__new__(_PromptWriteInterval)
        interval.session, interval.transactions, interval.scope = session, manager, scope
        interval.dialect, interval.depth, interval.safe = "oracle", 0, True
        interval.preserved, interval.fragments = frozenset({"catalog", "authorization"}), []
        interval.components, interval.last, interval.before = (
            FactComponents("oracle"),
            tuple(native),
            ("OWNER", 7),
        )
        interval._counter_value, interval._counter_segment = (
            ("OWNER", 8, 100) if cached else None,
            None,
        )
        manager._prompt_write_interval = interval
        if sealed:
            issuer = _ClosedWriterExit(manager, scope)
            issuer.seal(tuple(native))
            issuer.close()
        return interval, native

    def test_exact_adjacent_exit_reuses_witness_without_consuming_uow_receipt(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )
        from branespace.data_layer.common.transactions.phase import consume_closed_writer_exit

        for cached in (False, True):
            with self.subTest(cached=cached):
                interval, _ = self.fixture(cached=cached)
                result = settle_prompt_write_interval(interval)
                self.assertEqual(result, (("OWNER", 7), ("OWNER", 8), interval.preserved))
                interval.transactions._native_witness.assert_not_called()
                self.assertEqual(interval.session._connection.cursor.call_count, 0 if cached else 1)
                self.assertTrue(consume_closed_writer_exit(interval.transactions, interval.scope))
                self.assertFalse(consume_closed_writer_exit(interval.transactions, interval.scope))

    def test_direct_finish_without_wrapper_handoff_keeps_fresh_checks(self):
        for sealed in (False, True):
            with self.subTest(sealed=sealed):
                interval, _ = self.fixture(sealed=sealed)
                interval.finish()
                self.assertEqual(interval.transactions._native_witness.call_count, 3)

    def test_changed_owner_rollback_and_forged_receipt_cannot_borrow(self):
        from dataclasses import replace

        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )

        for changed in (
            "connection",
            "manager",
            "thread",
            "rollback",
            "uncertain",
            "copied",
            "used",
        ):
            with self.subTest(changed=changed):
                interval, _ = self.fixture()
                if changed == "connection":
                    interval.transactions._connection = object()
                elif changed == "manager":
                    interval.session.transactions = object()
                elif changed == "thread":
                    interval.scope.thread_id = -1
                elif changed == "rollback":
                    interval.scope.outcome = "rolled_back"
                elif changed == "uncertain":
                    interval.transactions._uncertain = True
                elif changed == "copied":
                    interval.scope._closed_writer_exit = replace(interval.scope._closed_writer_exit)
                else:
                    interval.scope._closed_writer_exit.issuer._receipt = None
                with self.assertRaises(TransactionScopeError):
                    settle_prompt_write_interval(interval)
                interval.transactions._native_witness.assert_not_called()

    def test_direct_post_seal_write_or_foreign_commit_refuses(self):
        for changed in ("write", "commit", "savepoint_rollback"):
            with self.subTest(changed=changed):
                interval, native = self.fixture()
                native[0 if changed == "commit" else 1] = (
                    "replacement" if changed == "commit" else 8
                )
                with self.assertRaises(TransactionScopeError):
                    interval.finish()
                self.assertEqual(interval.session._connection.cursor.call_count, 0)

    def test_substituted_finish_keeps_fresh_brackets_before_and_after_callback(self):
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )

        for mutation in ("none", "before", "after"):
            with self.subTest(mutation=mutation):
                interval, native = self.fixture()
                original = interval.finish

                def callback(*, original=original, native=native, mutation=mutation):
                    if mutation == "before":
                        native[1] += 1
                    result = original()
                    if mutation == "after":
                        native[1] += 1
                    return result

                with patch.object(interval, "finish", callback):
                    if mutation == "none":
                        settle_prompt_write_interval(interval)
                        self.assertEqual(interval.transactions._native_witness.call_count, 4)
                    else:
                        with self.assertRaises(TransactionScopeError):
                            settle_prompt_write_interval(interval)

    def test_substituted_clock_reader_cannot_write_or_commit_after_the_seal(self):
        from unittest.mock import patch

        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )

        for mutation in ("none", "write", "commit", "savepoint_rollback"):
            with self.subTest(mutation=mutation):
                interval, native = self.fixture()
                original = interval.components.read

                def read(*args, original=original, native=native, mutation=mutation):
                    result = original(*args)
                    if mutation != "none":
                        native[0 if mutation == "commit" else 1] = (
                            "replacement" if mutation == "commit" else 8
                        )
                    return result

                with patch.object(interval.components, "read", read):
                    if mutation == "none":
                        settle_prompt_write_interval(interval)
                        self.assertEqual(interval.transactions._native_witness.call_count, 4)
                    else:
                        with self.assertRaises(TransactionScopeError):
                            settle_prompt_write_interval(interval)

    def test_finalizer_does_not_call_replaceable_helpers_after_borrowing_seal(self):
        from unittest.mock import patch

        from branespace.data_layer.common.transactions import observations
        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )

        for cached in (False, True):
            with self.subTest(cached=cached):
                interval, native = self.fixture(cached=cached)

                def mutate(*args, native=native):
                    native[1] += 1
                    return args[0]

                with (
                    patch.object(observations, "_prompt_clock", side_effect=mutate) as clock_helper,
                    patch.object(
                        interval.transactions, "require_active", side_effect=mutate
                    ) as owner_helper,
                ):
                    result = settle_prompt_write_interval(interval)
                self.assertEqual(result, (("OWNER", 7), ("OWNER", 8), interval.preserved))
                self.assertEqual(native, ["transaction", 7])
                clock_helper.assert_not_called()
                owner_helper.assert_not_called()
                interval.transactions._native_witness.assert_not_called()


class OtherPromptWriterExitTests(unittest.TestCase):
    def test_other_engines_keep_their_fresh_path_without_oracle_connection_properties(self):
        from branespace.data_layer.common.transactions.canonical_commands import (
            settle_prompt_write_interval,
        )
        from branespace.data_layer.common.transactions.observations import _PromptWriteInterval

        for dialect in ("sqlite", "postgresql", "mysql", "sqlserver"):
            with self.subTest(dialect=dialect):
                interval = object.__new__(_PromptWriteInterval)
                interval.dialect, interval.depth, interval.safe = dialect, 0, True
                interval.scope = SimpleNamespace(_closed_writer_exit=object())
                interval.transactions = SimpleNamespace(
                    _connection=SimpleNamespace(autocommit=False)
                )
                interval.before, interval._counter_value = ("fixture", 1), ("fixture", 2)
                interval.preserved, interval.last = frozenset({"history"}), ("native", 1)
                interval._witness = Mock(return_value=interval.last)
                self.assertEqual(
                    settle_prompt_write_interval(interval),
                    (("fixture", 1), ("fixture", 2), frozenset({"history"})),
                )
                interval._witness.assert_called_once_with()
