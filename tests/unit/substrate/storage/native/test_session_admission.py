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

from branespace.data_layer.sqlite.database.manager import connect_database
from branespace.data_layer.sqlite.runtime.history import read_current_admission
from branespace.data_layer.sqlite.runtime.initialization import SQLiteCoreStorageBootstrap
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionScopeError,
)

_ADAPTERS = (
    ("oracle", "Oracle"),
    ("mysql", "MySQL"),
    ("sqlserver", "SQLServer"),
    ("postgresql", "PostgreSQL"),
)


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

    def test_legacy_unbound_unanchored_read_still_checks_current_schema(self):
        for dialect, prefix in _ADAPTERS:
            with self.subTest(adapter=dialect), self.native(dialect, prefix) as (require, _, _):
                self.assertEqual(
                    require(self.connection, expected_store_id=self.identity.store_id), self.history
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
