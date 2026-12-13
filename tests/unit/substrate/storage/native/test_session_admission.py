"""Ordinary native admission ownership using real SQLite evidence, not native SQL."""

import importlib
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.transactions.phase.refusal import confirmed_writer_refusal
from branespace.data_layer.sqlite.database.manager import connect_database
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore, read_current_admission
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

_ADAPTERS = (
    ("oracle", "Oracle"),
    ("mysql", "MySQL"),
    ("sqlserver", "SQLServer"),
    ("postgresql", "PostgreSQL"),
)


class WriterRefusalTests(unittest.TestCase):
    def setUp(self):
        self.busy = TransactionAdmissionBusy()
        self.manager = SimpleNamespace(
            _connection=object(),
            _unstarted_refusal=self.busy,
            _scope=None,
            _uncertain=False,
            _write_generation=0,
        )
        self.session = SimpleNamespace(
            transactions=self.manager, _connection=self.manager._connection
        )
        self.cleanup = SimpleNamespace(confirmed=False)

    def test_same_unused_manager_refusal_waits_for_positive_close(self):
        with (
            self.assertRaises(TransactionAdmissionBusy) as caught,
            confirmed_writer_refusal(self.cleanup, SimpleNamespace) as borrower,
        ):
            with borrower.guard(self.session):
                raise self.busy
            self.assertIsNone(self.manager._unstarted_refusal)
            self.cleanup.confirmed = True
        self.assertIs(caught.exception, self.busy)
        with (
            self.assertRaises(TransactionError) as reused,
            confirmed_writer_refusal(self.cleanup, SimpleNamespace) as borrower,
            borrower.guard(self.session),
        ):
            raise self.busy
        self.assertIs(type(reused.exception), TransactionError)

    def test_unproven_borrower_refusals_are_ordinary_errors(self):
        class DerivedBusy(TransactionAdmissionBusy):
            pass

        derived = DerivedBusy()
        for reason, target, field, value, error in (
            (
                "foreign error",
                self.manager,
                "_unstarted_refusal",
                TransactionAdmissionBusy(),
                self.busy,
            ),
            ("subclass", self.manager, "_unstarted_refusal", derived, derived),
            ("changed manager", self.session, "transactions", SimpleNamespace(), self.busy),
            ("changed connection", self.session, "_connection", object(), self.busy),
            ("retargeted manager", self.manager, "_connection", object(), self.busy),
            ("active scope", self.manager, "_scope", object(), self.busy),
            ("uncertain", self.manager, "_uncertain", True, self.busy),
            ("previous writer", self.manager, "_write_generation", 1, self.busy),
        ):
            with self.subTest(reason=reason):
                with (
                    self.assertRaises(TransactionError) as caught,
                    confirmed_writer_refusal(self.cleanup, SimpleNamespace) as borrower,
                    ExitStack() as changes,
                    borrower.guard(self.session),
                ):
                    # Keep the substitution in place until the guard checks its borrower.
                    changes.enter_context(patch.object(target, field, value))
                    raise error
                self.assertIs(type(caught.exception), TransactionError)

    def test_unconfirmed_close_preserves_uncertainty_and_control_exceptions(self):
        for error in (
            None,
            OSError(),
            TransactionOutcomeUnknownError(),
            TransactionCommittedCleanupError(),
            KeyboardInterrupt(),
        ):
            with self.subTest(error=type(error)):
                self.manager._unstarted_refusal = self.busy
                self.cleanup.confirmed = False
                expected = (
                    TransactionOutcomeUnknownError
                    if error is None or type(error) is OSError
                    else type(error)
                )
                with (
                    self.assertRaises(expected) as caught,
                    confirmed_writer_refusal(self.cleanup, SimpleNamespace) as borrower,
                ):
                    with borrower.guard(self.session):
                        raise self.busy
                    if error is not None:
                        self.cleanup.confirmed = True
                        raise error
                self.assertFalse(self.cleanup.confirmed)
                if expected is type(error):
                    self.assertIs(caught.exception, error)
                else:
                    self.assertIs(caught.exception.__cause__, error or self.busy)

    def test_unentered_guard_preserves_checkout_refusal(self):
        with (
            self.assertRaises(TransactionAdmissionBusy) as caught,
            confirmed_writer_refusal(self.cleanup, SimpleNamespace),
        ):
            raise self.busy
        self.assertIs(caught.exception, self.busy)


class SessionParticipantBoundaryTests(unittest.TestCase):
    """All repositories share one owner; local identity checks need no SQL."""

    def authority_session(self, dialect, prefix):
        if dialect == "sqlite":
            import sqlite3

            connection = sqlite3.connect(":memory:")
            self.addCleanup(connection.close)
            path = "authority.composition"
        else:
            connection = SimpleNamespace(autocommit=True)
            path = "composition.session"
        module = importlib.import_module(f"branespace.data_layer.{dialect}.governance.{path}")
        return getattr(module, prefix + "AuthorityStorageSession")(connection)

    def test_authority_owner_is_checked_once_on_every_invocation(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            session = self.authority_session(dialect, prefix)
            scope = object()
            with (
                self.subTest(adapter=dialect),
                patch.object(
                    session.transactions,
                    "require_active_for_connection",
                    side_effect=(None, TransactionScopeError("Owner expired")),
                ) as native,
            ):
                session.require_participants(scope)
                native.assert_called_once_with(scope, connection=session._connection)
                with self.assertRaises(TransactionScopeError):
                    session.require_participants(scope)
                self.assertEqual(native.call_count, 2)

    def test_authority_rejects_each_foreign_connection_and_transaction_owner(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            session = self.authority_session(dialect, prefix)
            with patch.object(session.transactions, "require_active_for_connection") as native:
                for participant in session._participants():
                    attributes = (
                        ("_connection",)
                        if dialect == "sqlite"
                        else ("_connection", "_transactions")
                    )
                    for attribute in attributes:
                        with (
                            self.subTest(
                                adapter=dialect,
                                participant=type(participant).__name__,
                                attribute=attribute,
                            ),
                            patch.object(participant, attribute, object()),
                            self.assertRaises(TransactionScopeError),
                        ):
                            session.require_participants(object())
                native.assert_not_called()

    @contextmanager
    def session(self, dialect, prefix, *, configuration=False):
        if dialect == "sqlite":
            import sqlite3

            connection = sqlite3.connect(":memory:")
            self.addCleanup(connection.close)
            path = "conversation_turns.composition"
        else:
            connection = SimpleNamespace(autocommit=True)
            path = "composition.session"
        if configuration:
            path = (
                "extensions.configuration.composition"
                if dialect == "sqlite"
                else "extensions.composition"
            )
            module = importlib.import_module(f"branespace.data_layer.{dialect}.{path}")
            session = getattr(module, prefix + "PluginConfigurationSession")(connection, None)
        else:
            module = importlib.import_module(f"branespace.data_layer.{dialect}.agents.{path}")
            session = getattr(module, prefix + "ConversationSession")(connection)
        admission = (
            "_require_selection"
            if dialect == "sqlite" or configuration
            else "_require_current_admission"
        )
        scope = object()

        def require(observed_scope, *, connection):
            if observed_scope is not scope or connection is not session._connection:
                raise TransactionScopeError("Foreign owner")

        with (
            patch.object(
                session.transactions, "require_active_for_connection", side_effect=require
            ) as native,
            patch.object(session, admission) as admitted,
        ):
            yield session, scope, native, admitted

    def test_input_snapshot_and_routing_guards_reject_replaced_shared_operations(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with self.subTest(adapter=dialect), self.session(dialect, prefix) as (session, *_):
                inputs = session.personal_inputs
                for reader in (inputs._input_reads, inputs._input_reads.routing):
                    self.assertTrue(reader.eligible(inputs))
                    for name in (
                        "_turn_args",
                        "get_turn",
                        "latest_turn",
                        "active_route",
                        "routing_since_control",
                        "advance",
                    ):
                        for target in (inputs, type(inputs)):
                            with self.subTest(method=name), patch.object(target, name, object()):
                                self.assertFalse(reader.eligible(inputs))

    def test_native_lifetime_checks_do_not_scale_with_repository_count(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with (
                self.subTest(adapter=dialect),
                self.session(dialect, prefix) as (session, scope, native, admitted),
            ):
                session.require_participants(scope)
                self.assertGreaterEqual(native.call_count, 1)
                self.assertLessEqual(native.call_count, 2)
                self.assertEqual(admitted.call_count, 1)

    def test_phase_participants_share_one_current_owner_check_on_every_call(self):
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with (
                self.subTest(adapter=dialect),
                self.session(dialect, prefix) as (session, scope, native, admitted),
            ):

                def active():
                    session.transactions.require_active_for_connection(
                        scope, connection=session._connection
                    )
                    return True

                phase = StorageObservationPhase(
                    session=session,
                    scope=scope,
                    observation=None,
                    observe=lambda: 0,
                    active=active,
                )
                session.transactions._storage_phase = phase
                native.reset_mock()
                try:
                    session.require_participants(scope)
                    self.assertEqual(native.call_count, 1)
                    native.side_effect = TransactionScopeError("Transaction replaced")
                    with self.assertRaises(TransactionScopeError):
                        session.require_participants(scope)
                    self.assertEqual(native.call_count, 2)
                    admitted.assert_not_called()
                finally:
                    phase.close()

    def test_phase_rejects_foreign_scope_connection_session_and_expired_lifetime(self):
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase

        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with self.session(dialect, prefix) as (session, scope, native, admitted):
                phase = StorageObservationPhase(
                    session=session,
                    scope=scope,
                    observation=None,
                    observe=lambda: 0,
                    active=lambda: True,
                )
                session.transactions._storage_phase = phase
                for target, attribute in (
                    (phase, "session"),
                    (session.transactions, "_connection"),
                    (phase, "scope"),
                ):
                    with (
                        self.subTest(adapter=dialect, attribute=attribute),
                        patch.object(target, attribute, object()),
                        self.assertRaises(TransactionScopeError),
                    ):
                        session.require_participants(scope)
                phase.close()
                with self.assertRaises(TransactionScopeError):
                    session.require_participants(scope)
                native.assert_not_called()
                admitted.assert_not_called()

    def test_every_composed_repository_and_nested_store_rejects_foreign_connections(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with self.session(dialect, prefix) as (session, scope, native, admitted):
                targets = [
                    (name, value, "_connection")
                    for name, value in vars(session).items()
                    if name not in {"transactions", "native_tool_checks"}
                    and not name.startswith("_")
                    and hasattr(value, "_connection")
                ]
                targets.extend(
                    (name, value, "_db")
                    for name, value in (
                        ("remembered", session.tool_approvals.remembered),
                        ("delegations", session.tool_approvals.delegations),
                        ("checks", session.native_tool_checks),
                        ("clients", session.client_setups),
                        ("diagnostics", session.sequential_diagnostics),
                    )
                )
                self.assertGreaterEqual(len(targets), 83)
                for name, participant, attribute in targets:
                    with (
                        self.subTest(adapter=dialect, participant=name),
                        patch.object(participant, attribute, object()),
                        self.assertRaises(TransactionScopeError),
                    ):
                        session.require_participants(scope)
                self.assertEqual(native.call_count, 0)
                self.assertEqual(admitted.call_count, 0)

    def test_inactive_owner_is_rejected_before_storage_admission(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with (
                self.subTest(adapter=dialect),
                self.session(dialect, prefix) as (session, _, _, admitted),
            ):
                with self.assertRaises(TransactionScopeError):
                    session.require_participants(object())
                self.assertEqual(admitted.call_count, 0)

    def test_native_owner_is_rechecked_after_current_admission(self):
        for dialect, prefix in _ADAPTERS:
            with (
                self.subTest(adapter=dialect),
                self.session(dialect, prefix) as (session, scope, native, admitted),
            ):
                native.side_effect = (None, TransactionScopeError("Transaction replaced"))
                with self.assertRaises(TransactionScopeError):
                    session.require_participants(scope)
                self.assertEqual(admitted.call_count, 1)

    def test_configuration_inventory_uses_one_shared_owner_check(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with (
                self.subTest(adapter=dialect),
                self.session(dialect, prefix, configuration=True) as (
                    session,
                    scope,
                    native,
                    admitted,
                ),
            ):
                session.require_participants(scope)
                self.assertEqual(native.call_count, 1)
                self.assertEqual(admitted.call_count, 1)
                with self.assertRaises(TransactionScopeError):
                    session.require_participants(object())
                self.assertEqual(admitted.call_count, 1)

    def test_configuration_inventory_rejects_each_foreign_store(self):
        for dialect, prefix in (*_ADAPTERS, ("sqlite", "SQLite")):
            with self.session(dialect, prefix, configuration=True) as (
                session,
                scope,
                native,
                admitted,
            ):
                targets = [
                    (name, value)
                    for name, value in vars(session).items()
                    if name != "transactions"
                    and not callable(value)
                    and hasattr(value, "_connection")
                ]
                self.assertEqual(len(targets), 7)
                for name, participant in targets:
                    with (
                        self.subTest(adapter=dialect, participant=name),
                        patch.object(participant, "_connection", object()),
                        self.assertRaises(TransactionScopeError),
                    ):
                        session.require_participants(scope)
                self.assertEqual(native.call_count, 0)
                self.assertEqual(admitted.call_count, 0)


class _SnapshotOwner:
    def __init__(self, connection):
        self._connection = connection
        self.opened = self.settled = 0

    @contextmanager
    def coherent_read(self):
        if self._connection.in_transaction:
            yield
            return
        self.opened += 1
        with sqlite_read_snapshot(self._connection):
            yield
        self.settled += 1

    def require_readable(self, connection):
        if connection is not self._connection or not connection.in_transaction:
            raise AssertionError("Current admission escaped its exact snapshot owner.")


class NativeOrdinaryAdmissionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="brane-native-admission-")
        self.addCleanup(directory.cleanup)
        self.identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.bootstrap = SQLiteCoreStorageBootstrap(Path(directory.name) / "core.sqlite3")
        self.bootstrap.initialize(self.identity)
        self.connection = connect_database(self.bootstrap.path)
        self.addCleanup(self.connection.close)
        self.history = CoreHistoryAdmission(self.identity, self.identity.history_id)
        self.revision = CoreStorageRevision(
            self.identity, 1, "b" * 64, self.identity.bootstrap_digest
        )

    @contextmanager
    def native(self, dialect, prefix):
        module = importlib.import_module(
            f"branespace.data_layer.{dialect}.runtime.provider_selection"
        )
        owner = _SnapshotOwner(self.connection)
        acquisitions = []

        def acquire(connection, *owners, **pins):
            self.assertIs(connection, self.connection)
            if dialect != "postgresql":
                self.assertEqual(owners, (owner,))
            owner.require_readable(connection)
            acquisitions.append(dict(pins))
            # Native adapters pin a store identifier separately; SQLite's wire
            # decoder pins the complete identity. Translate only that spelling.
            expected_store_id = pins.pop("expected_store_id")
            return read_current_admission(
                connection,
                expected_identity=replace(self.identity, store_id=expected_store_id),
                **pins,
            )

        with ExitStack() as stack:
            # The native wire query already has separate adapter coverage. This
            # test exercises the real ordinary boundary and decoder with genuine
            # canonical events, schema evidence and pinned identities.
            stack.enter_context(patch.object(module, "read_current_admission", acquire))
            for name in (
                "inspect_current_history",
                "require_migration_history",
                "_require_admission_chain",
            ):
                stack.enter_context(
                    patch.object(
                        module,
                        name,
                        side_effect=AssertionError("Ordinary boundary replayed a full audit"),
                    )
                )
            if dialect == "postgresql":
                stack.enter_context(
                    patch.object(
                        module, "history_snapshot", lambda connection: owner.coherent_read()
                    )
                )
            else:
                stack.enter_context(patch.object(module, prefix + "UnitOfWork", return_value=owner))
            yield module.require_current_session_admission, owner, acquisitions

    def pins(self, **changes):
        return (
            dict(
                expected_store_id=self.identity.store_id,
                expected_revision=self.revision,
                expected_history=self.history,
            )
            | changes
        )

    def test_each_boundary_reads_current_evidence_in_its_own_settled_snapshot(self):
        for dialect, prefix in _ADAPTERS:
            with (
                self.subTest(adapter=dialect),
                self.native(dialect, prefix) as (require, owner, acquired),
            ):
                before = self.connection.total_changes
                self.assertEqual(require(self.connection, **self.pins()), self.history)
                self.assertEqual(require(self.connection, **self.pins()), self.history)
                self.assertEqual((owner.opened, owner.settled), (2, 2))
                self.assertEqual(acquired, [self.pins(), self.pins()])
                self.assertEqual(self.connection.total_changes, before)
                self.assertFalse(self.connection.in_transaction)

    def test_wrong_store_history_and_revision_pins_are_rejected(self):
        other = replace(self.identity, initialization_id=str(uuid4()))
        variants = (
            dict(expected_store_id=str(uuid4())),
            dict(expected_history=CoreHistoryAdmission(other, other.history_id)),
            dict(expected_revision=CoreStorageRevision(other, 1, "b" * 64, other.bootstrap_digest)),
            dict(expected_revision=CoreStorageRevision(self.identity, 2, "b" * 64, "c" * 64)),
        )
        for dialect, prefix in _ADAPTERS:
            with self.native(dialect, prefix) as (require, _, _):
                for changes in variants:
                    with (
                        self.subTest(adapter=dialect, pins=tuple(changes)),
                        self.assertRaises(CoreStorageUnavailable),
                    ):
                        require(self.connection, **self.pins(**changes))
                    self.assertFalse(self.connection.in_transaction)

    def test_schema_current_changes_are_rechecked_and_never_repaired(self):
        for dialect, prefix in _ADAPTERS:
            with (
                self.subTest(adapter=dialect),
                self.native(dialect, prefix) as (require, _, acquired),
            ):
                self.assertEqual(require(self.connection, **self.pins()), self.history)
                self.connection.execute("UPDATE core_schema_current SET complete=0")
                self.connection.commit()
                before = self.connection.total_changes
                with self.assertRaises(CoreStorageUnavailable):
                    require(self.connection, **self.pins())
                self.assertEqual(len(acquired), 2)
                self.assertEqual(self.connection.total_changes, before)
                self.assertEqual(
                    self.connection.execute("SELECT complete FROM core_schema_current").fetchone()[
                        0
                    ],
                    0,
                )
                self.connection.execute("UPDATE core_schema_current SET complete=1")
                self.connection.commit()

    def test_caller_owned_snapshot_is_joined_without_ending_it(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (require, owner, _):
                with sqlite_read_snapshot(self.connection):
                    arguments = {} if dialect == "postgresql" else {"transactions": owner}
                    self.assertEqual(
                        require(self.connection, **self.pins(), **arguments), self.history
                    )
                    self.assertTrue(self.connection.in_transaction)
                    self.assertEqual((owner.opened, owner.settled), (0, 0))
                self.assertFalse(self.connection.in_transaction)

    def test_legacy_unbound_unanchored_read_still_checks_current_schema(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (require, _, _):
                self.assertEqual(
                    require(self.connection, expected_store_id=self.identity.store_id), self.history
                )

    def test_anchored_history_still_requires_its_exact_existing_pin(self):
        transactions = SQLiteUnitOfWork(self.connection)
        store = SQLiteHistoryStore(self.connection, transactions)
        with transactions.transaction() as scope:
            current = store.enroll_anchor(
                CoreAnchorEnrollment(self.identity, str(uuid4()), "d" * 64), scope=scope
            )
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (require, _, _):
                with self.assertRaises(CoreStorageUnavailable):
                    require(self.connection, expected_store_id=self.identity.store_id)
                with self.assertRaises(CoreStorageUnavailable):
                    require(self.connection, **self.pins())
                self.assertEqual(
                    require(self.connection, **self.pins(expected_history=current)), current
                )

    @contextmanager
    def oracle_statistics(self, *, owned=True):
        from branespace.data_layer.oracle.database.connection import (
            OracleConnectionOwner,
            OracleDestination,
        )
        from branespace.data_layer.oracle.substrate import statistics

        destination = OracleDestination(
            "127.0.0.1",
            1521,
            "fixture",
            "FIXTURE",
            "FIXTURE",
            lambda: "unused",
            local_tcp=True,
        )
        resource_owner = (
            OracleConnectionOwner(
                destination,
                expected_revision=self.revision,
                expected_history=self.history,
            )
            if owned
            else None
        )
        if resource_owner is not None:
            self.addCleanup(resource_owner.close)
        repository = statistics.OracleNativeStatsRepository(
            destination,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=self.history,
            connection_owner=resource_owner,
        )
        owner, acquired = _SnapshotOwner(self.connection), []

        def acquire(connection, transactions, **pins):
            self.assertIs(transactions, owner)
            owner.require_readable(connection)
            acquired.append(dict(pins))
            return read_current_admission(connection, **pins)

        with patch.object(statistics, "read_current_admission", acquire, create=True):
            yield repository, owner, acquired, statistics

    def test_owned_statistics_acquires_fresh_pins_and_refuses_later_schema_change(self):
        with (
            self.oracle_statistics() as (repository, owner, acquired, statistics),
            patch.object(
                statistics,
                "require_selected_revision",
                side_effect=AssertionError("Ordinary statistics replayed the full provider audit"),
            ),
        ):
            for _ in range(2):
                repository._require_identity(self.connection, transactions=owner)
            self.assertEqual((owner.opened, owner.settled), (2, 2))
            self.assertEqual(
                acquired,
                [
                    dict(
                        expected_identity=self.identity,
                        expected_revision=self.revision,
                        expected_history=self.history,
                    )
                ]
                * 2,
            )
            self.connection.execute("UPDATE core_schema_current SET complete=0")
            self.connection.commit()
            before = self.connection.total_changes
            with self.assertRaises(CoreStorageUnavailable):
                repository._require_identity(self.connection, transactions=owner)
            self.assertEqual(len(acquired), 3)
            self.assertEqual(self.connection.total_changes, before)
            self.assertFalse(self.connection.in_transaction)

    def test_owned_statistics_rejects_changed_identity_revision_and_history(self):
        other = replace(self.identity, initialization_id=str(uuid4()))
        variants = (
            ("_identity", other),
            ("_revision", replace(self.revision, revision=2)),
            ("_history", CoreHistoryAdmission(other, other.history_id)),
        )
        with (
            self.oracle_statistics() as (repository, owner, acquired, _),
            sqlite_read_snapshot(self.connection),
        ):
            repository._require_identity(self.connection, transactions=owner)
            for attribute, value in variants:
                with (
                    self.subTest(pin=attribute),
                    patch.object(repository, attribute, value),
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    repository._require_identity(self.connection, transactions=owner)
            self.assertEqual((owner.opened, owner.settled), (0, 0))
            self.assertEqual(len(acquired), 4)
            self.assertTrue(self.connection.in_transaction)

    def test_unowned_statistics_retains_independent_full_audit(self):
        with (
            self.oracle_statistics(owned=False) as (repository, owner, acquired, statistics),
            patch.object(
                statistics,
                "require_selected_revision",
                side_effect=CoreStorageUnavailable("Full audit unavailable"),
            ) as audit,
        ):
            with self.assertRaises(CoreStorageUnavailable):
                repository._require_identity(self.connection, transactions=owner)
            audit.assert_called_once_with(self.connection, self.revision, transactions=owner)
            self.assertEqual(acquired, [])

    def test_model_claim_requires_original_session_methods_and_current_history(self):
        from branespace.data_layer.common.agent_custody.currentness.session_participants import (
            ConversationSessionParticipants,
        )

        for dialect, _ in (*_ADAPTERS, ("sqlite", "SQLite")):
            with self.subTest(dialect=dialect):
                layer = (
                    "conversation_turns.composition"
                    if dialect == "sqlite"
                    else "composition.session"
                )
                adapter = importlib.import_module(
                    f"branespace.data_layer.{dialect}.agents.{layer}"
                )._MODEL_CLAIM_INPUTS
                connection = self.connection if dialect == "sqlite" else object()
                session = adapter.session_type(connection, expected_history=self.history)
                self.assertTrue(adapter.eligible(session))
                self.assertFalse(adapter.eligible(adapter.session_type(connection)))
                for name in (
                    "_require_read_participants",
                    "require_participants",
                    "require_participant_lifetime",
                ):
                    for owner in (ConversationSessionParticipants, type(session), session):
                        with self.subTest(method=name, owner=owner), patch.object(owner, name):
                            self.assertFalse(adapter.eligible(session))
                self.assertTrue(adapter.eligible(session))
