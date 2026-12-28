"""MySQL runtime ownership with local driver stubs, not native-engine qualification."""

import unittest
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from uuid import uuid4

import pymysql

from branespace.data_layer.common.transactions.connections import (
    ConnectionOpenCleanupError,
)
from branespace.data_layer.mysql.agents.composition.provider import MySQLConversationProofProvider
from branespace.data_layer.mysql.database import connection as native
from branespace.data_layer.mysql.extensions.composition import MySQLPluginConfigurationProofProvider
from branespace.data_layer.mysql.transactions import connections
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .fixture import MySQLTestConnection


class FakeCursor:
    def __init__(self):
        self.close_calls = Mock()
        self.execute_calls = Mock(return_value=self)
        self._rows = iter(((1,), (2,)))

    def close(self):
        return self.close_calls()

    def execute(self, *args, **kwargs):
        return self.execute_calls(*args, **kwargs)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._rows)

    def fetchone(self):
        return next(self._rows)


class MySQLWriterAdmissionTests(unittest.TestCase):
    def test_only_native_writer_lock_refusal_with_acknowledged_rollback_gets_a_receipt(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionRollbackOutcomeUnknownError,
        )

        for failure, expected in (
            ("setup", pymysql.DatabaseError),
            ("lock", TransactionAdmissionBusy),
            ("receive", pymysql.DatabaseError),
            ("fetch", pymysql.DatabaseError),
            ("close", pymysql.DatabaseError),
            ("maintenance", pymysql.DatabaseError),
            ("rollback", TransactionRollbackOutcomeUnknownError),
        ):
            with self.subTest(failure=failure):
                self.check_writer_refusal(failure, expected)

    def check_writer_refusal(self, failure, expected):
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

        connection = MySQLTestConnection()

        def rollback():
            if failure == "rollback":
                raise OSError("Rollback acknowledgement lost")
            connection.server_status = 2

        @contextmanager
        def cursor(*_):
            result = Mock(description=None)
            writer_row = False

            def execute(statement, *args):
                nonlocal writer_row
                writer_row = statement.startswith("CALL core_acquire_writer")
                if statement == "START TRANSACTION":
                    connection.server_status = 3
                if (
                    failure == "setup"
                    and statement.startswith("SET TRANSACTION")
                    or failure == "maintenance"
                    and "IS_USED_LOCK" in statement
                    or writer_row
                    and failure in ("lock", "rollback")
                ):
                    raise pymysql.OperationalError(1205, "Lock wait ended")
                if writer_row and failure == "receive":
                    raise pymysql.OperationalError(2013, "Connection lost")

            def fetchone():
                if writer_row and failure == "fetch":
                    raise pymysql.OperationalError(1205, "Read failed")
                return {"singleton": 1}

            result.execute.side_effect = execute
            result.fetchone.side_effect = fetchone
            try:
                yield result
            finally:
                if writer_row and failure == "close":
                    raise pymysql.OperationalError(1205, "Cursor cleanup failed")

        connection.cursor_calls.side_effect = cursor
        connection.rollback = Mock(side_effect=rollback)
        manager = MySQLUnitOfWork(connection)
        with (
            self.assertRaises(expected) as caught,
            manager.transaction(defer_unstarted=True),
        ):
            self.fail("A failed entry reached the writer body")
        connection.rollback.assert_called_once()
        if failure == "lock":
            self.assertIs(manager._unstarted_refusal, caught.exception)
            with (
                patch.object(manager, "_begin_serialized_writer", side_effect=ValueError),
                self.assertRaises(ValueError),
                manager.transaction(),
            ):
                self.fail("An unrelated setup failure entered the body")
        self.assertIsNone(manager._unstarted_refusal)
        self.assertEqual(manager._uncertain, failure == "rollback")

    def test_row_wait_read_timeout_changes_only_for_the_adapter_default_and_is_restored(self):
        connection = pymysql.Connection(defer_connect=True)
        for initial, wait, during in (
            (5, True, 7),
            (5, False, 5),
            (2, True, 2),
            (None, True, None),
        ):
            with self.subTest(initial=initial, wait=wait):
                connection._read_timeout = initial
                with (
                    self.assertRaises(OSError),
                    native.writer_row_timeout(connection, wait_for_locks=wait),
                ):
                    self.assertEqual(connection._read_timeout, during)
                    raise OSError("Lost reply")
                self.assertEqual(connection._read_timeout, initial)


class MySQLResourceTests(unittest.TestCase):
    def setUp(self):
        from branespace.data_layer.common.transactions.schema_current import (
            maintenance as schema_maintenance,
        )
        from branespace.data_layer.mysql.database import locks
        from branespace.data_layer.mysql.database.change_tracking import MutationProfile

        self.enterContext(
            patch.object(locks, "session_lock", side_effect=lambda *a, **k: nullcontext())
        )
        self.enterContext(
            patch.object(schema_maintenance, "_head", return_value={"complete": 1, "revision": 1})
        )
        self.enterContext(
            patch.object(
                connections,
                "capture_mutation_profile",
                return_value=MutationProfile(
                    ("test_owned", "test_runtime", "NONE"), 1, "a" * 64, "b" * 64, "c" * 64
                ),
            )
        )
        self.password = "disposable-first"
        self.password_reads = 0

        def password():
            self.password_reads += 1
            return self.password

        self.destination = native.MySQLDestination(
            "127.0.0.1", 3306, "test_owned", "test_runtime", password, local_tcp=True
        )
        self.opened = []
        self.bindings = []

        @contextmanager
        def open_connection(destination, **options):
            self.assertIs(destination, self.destination)
            connection = MySQLTestConnection()
            self.opened.append(connection)
            self.bindings.append(options.get("runtime_binding"))
            try:
                yield connection
            finally:
                connection.close()
                receipt = options.get("cleanup_receipt")
                if receipt is not None:
                    receipt.confirmed = True

        self.enterContext(patch.object(connections, "open_connection", open_connection))
        self.reset = self.enterContext(patch.object(connections, "reset_runtime_connection"))
        self.resources = connections.MySQLRuntimeConnections(self.destination)
        self.addCleanup(self.close_resources)

    def close_resources(self):
        # Failure cases below assert the fenced, unacknowledged close explicitly.
        with suppress(CoreStorageUnavailable):
            self.resources.close()

    def test_provider_factories_withhold_failed_native_cleanup_and_preserve_body(self):
        from branespace.data_layer.mysql.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )

        from .fixture import assert_provider_cleanup_boundary

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)

        @contextmanager
        def open_session(entry, readonly):
            resources = connections.MySQLRuntimeConnections(self.destination)
            provider = MySQLConversationProofProvider(
                self.destination, identity.store_id, expected_history=history, resources=resources
            )
            try:
                with (
                    patch.object(
                        composition, "require_current_session_admission", return_value=history
                    ),
                    getattr(provider, entry)(readonly=readonly) as yielded,
                ):
                    session = getattr(yielded, "_session", yielded)
                    native = self.opened[-1]

                    def fail_close():
                        native.close_calls.side_effect = OSError("native close failed")
                        session._connection.close()

                    yield session, fail_close
            finally:
                with suppress(CoreStorageUnavailable):
                    resources.close()

        assert_provider_cleanup_boundary(self, open_session)

    def test_escaped_writer_refusal_requires_complete_physical_cleanup(self):
        from branespace.kernel.ports.substrate.transactions import (
            TransactionAdmissionBusy,
            TransactionError,
            TransactionOutcomeUnknownError,
        )

        for phase in (False, True):
            for pooled in (False, True):
                cases = (
                    ("clean", TransactionAdmissionBusy),
                    ("retire", TransactionOutcomeUnknownError),
                    ("close", TransactionOutcomeUnknownError),
                    ("later_read", TransactionError),
                    ("later_write", TransactionError),
                )
                if pooled:
                    cases += (
                        ("close_clean", TransactionAdmissionBusy),
                        ("reset", TransactionOutcomeUnknownError),
                    )
                for fault, expected in cases:
                    with self.subTest(phase=phase, pooled=pooled, fault=fault):
                        self.check_escaped_refusal(phase, pooled, fault, expected)

    def check_escaped_refusal(self, phase, pooled, fault, expected):
        from branespace.data_layer.mysql.agents.composition import provider as composition
        from branespace.kernel.domain.substrate.storage import (
            CoreHistoryAdmission,
            CoreStoreIdentity,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        history = CoreHistoryAdmission(identity, identity.history_id)
        resources = connections.MySQLRuntimeConnections(self.destination) if pooled else None
        provider = MySQLConversationProofProvider(
            self.destination, identity.store_id, expected_history=history, resources=resources
        )
        entry = provider.phase_session if phase else provider.session
        try:
            with (
                patch.object(
                    composition, "require_current_session_admission", return_value=history
                ),
                ExitStack() as stack,
                self.assertRaises(expected) as outer,
                entry() as owner,
            ):
                session = owner._session if phase else owner
                manager = session.transactions
                raw = self.opened[-1]
                cursor = MagicMock(description=None)
                cursor.__enter__.return_value = cursor

                def execute(statement, *parameters):
                    if statement.startswith("START TRANSACTION"):
                        raw.server_status = 3
                    if statement.startswith("CALL core_acquire_writer"):
                        raise pymysql.OperationalError(3572, "NOWAIT")

                cursor.execute.side_effect = execute
                raw.cursor_calls.side_effect = None
                raw.cursor_calls.return_value = cursor
                raw.rollback = lambda: setattr(raw, "server_status", 2)
                boundary = (
                    owner.admitted_transaction(defer_unstarted=True)
                    if phase
                    else owner.admission_transaction()
                )
                with (
                    self.assertRaises(TransactionAdmissionBusy) as inner,
                    boundary,
                ):
                    self.fail("The held native writer entered the body")
                self.assertIs(manager._unstarted_refusal, inner.exception)
                if fault == "reset":
                    stack.enter_context(
                        patch.object(connections, "reset_runtime_connection", side_effect=OSError)
                    )
                elif fault in ("close", "close_clean"):
                    if pooled:
                        resources.changes.invalidate_structure()
                    if fault == "close":
                        raw.close_calls.side_effect = OSError("Unconfirmed physical close")
                elif fault == "retire":
                    stack.enter_context(
                        patch.object(manager, "_retire_observation", side_effect=OSError)
                    )
                elif fault == "later_read":
                    read = SimpleNamespace(readonly=True, isolation="REPEATABLE-READ")
                    with (
                        patch.object(manager._native_observations, "begin", return_value=read),
                        patch.object(manager._native_observations, "observe", return_value=read),
                        manager.read_snapshot(),
                    ):
                        pass
                elif fault == "later_write":
                    with self.assertRaises(TransactionAdmissionBusy), manager.transaction():
                        self.fail("The second blocked writer entered the body")
                raise inner.exception
            self.assertIs(type(outer.exception), expected)
            if fault in ("clean", "close_clean"):
                self.assertIs(outer.exception, inner.exception)
                self.assertTrue(session._fact_cleanup_receipt.confirmed)
            if fault == "close_clean":
                raw.close_calls.assert_called_once()
            if fault in ("reset", "close", "retire"):
                self.assertFalse(session._fact_cleanup_receipt.confirmed)
        finally:
            if resources is not None:
                with suppress(CoreStorageUnavailable):
                    resources.close()

    def test_credential_change_retires_previous_binding_without_caching_vault_read(self):
        with self.resources.session(readonly=True) as (facade, _):
            first = facade.native_for_validation()
        self.password = "disposable-second"
        with self.resources.session(readonly=True) as (second, _):
            self.assertIsNot(first, second.native_for_validation())
            first.close_calls.assert_called_once()
        self.assertEqual(self.password_reads, 2)
        self.assertNotIn(self.password, repr(self.bindings[-1]))

    def test_trust_change_retires_previous_binding_even_when_password_is_unchanged(self):
        context = SimpleNamespace(
            verify_mode=2,
            verify_flags=0,
            check_hostname=True,
            minimum_version=771,
            maximum_version=-1,
            get_ca_certs=Mock(return_value=[b"first trust"]),
        )
        with patch.object(native, "_tls_context", return_value=context):
            with self.resources.session(readonly=True) as (facade, _):
                first = facade.native_for_validation()
            context.get_ca_certs.return_value = [b"replacement trust"]
            with self.resources.session(readonly=True) as (replacement, _):
                self.assertIsNot(first, replacement.native_for_validation())
                first.close_calls.assert_called_once()

    def test_selected_factory_injects_one_lazy_owner_into_every_ordinary_facet(self):
        from branespace.data_layer.mysql.database.destination import MySQLCoreDestination
        from branespace.data_layer.mysql.runtime.provider import compose_core_storage
        from branespace.kernel.domain.substrate.storage import (
            CoreStorageRevision,
            CoreStoreIdentity,
        )

        identity = CoreStoreIdentity(*(str(uuid4()) for _ in range(3)), "a" * 64)
        context = SimpleNamespace(
            destination=b"inert fixture",
            credentials=object(),
            history=None,
            revision=CoreStorageRevision(identity, 1, "b" * 64, identity.bootstrap_digest),
        )
        target = SimpleNamespace(
            host="127.0.0.1",
            port=3306,
            database="test_owned",
            runtime=lambda _vault: self.destination,
            operator=lambda _vault: replace(self.destination, user="test_operator"),
        )
        with patch.object(MySQLCoreDestination, "from_bytes", return_value=target):
            services = compose_core_storage(context)
        resources = services.conversations.resources
        self.assertIs(services.configuration.resources, resources)
        self.assertIs(services.statistics._resources, resources)
        self.assertIs(services.browser_bindings._resources, resources)
        self.assertIs(services.bootstrap._resources, resources)
        self.assertIs(services.conversations.preparation_reader()._resources, resources)
        self.assertIs(services.configuration.preparation_reader()._resources, resources)
        self.assertEqual(self.password_reads, 0)
        self.assertEqual(resources._revision, context.revision)
        self.assertIs(resources._history, context.history)
        services.close()
        self.assertEqual(self.password_reads, 0)

    def test_unknown_caught_outcome_discards_without_reset_or_replay(self):
        with self.resources.session() as (facade, guard):
            connection = facade.native_for_validation()
            guard._uncertain = True
        self.reset.assert_not_called()
        connection.close_calls.assert_called_once()
        with self.resources.session() as (next_connection, _):
            self.assertIsNot(connection, next_connection.native_for_validation())

    def test_driver_failure_keeps_the_existing_storage_error_boundary(self):
        with self.assertRaises(ConversationStorageError), self.resources.session():
            raise pymysql.OperationalError(2006, "private driver detail")
        self.reset.assert_not_called()

    def test_old_repository_cannot_read_the_next_borrowers_native_handle(self):
        store_id = str(uuid4())
        provider = MySQLConversationProofProvider(
            self.destination, store_id, resources=self.resources
        )
        with patch(
            "branespace.data_layer.mysql.agents.composition.provider.require_current_session_admission"
        ):
            with provider.session(readonly=True) as first_session:
                old_repository = first_session.conversations
                native_handle = first_session._connection.native_for_validation()
            with provider.session(readonly=True) as next_session:
                self.assertIs(next_session._connection.native_for_validation(), native_handle)
                with self.assertRaises(TransactionScopeError):
                    old_repository.corpus_revision_watermarks(
                        event_types=("example.changed",),
                        feedback_event_type="example.feedback",
                        projection_job_type="example.projection",
                    )
                native_handle.cursor_calls.assert_not_called()
        self.assertEqual(len(self.opened), 1)

    def test_explicit_borrower_close_discards_once_without_closing_shared_owner(self):
        with self.resources.session(readonly=True) as (connection, _):
            native = connection.native_for_validation()
            connection.close()
        native.close_calls.assert_called_once()
        self.assertFalse(self.resources._owner.state().closing)
        self.reset.assert_not_called()

    def test_configuration_and_confirmation_share_runtime_without_retaining_leases(self):
        store_id = str(uuid4())
        provider = MySQLPluginConfigurationProofProvider(
            self.destination, store_id, resources=self.resources
        )
        with (
            patch(
                "branespace.data_layer.mysql.extensions.composition.require_current_session_admission"
            ),
            provider.session(readonly=True),
        ):
            pass
        reader = provider.preparation_reader()
        self.assertIs(reader._resources, self.resources)
        with reader._open() as first_guard:
            first = reader._connection.native_for_validation()
        self.assertIsNone(reader._connection)
        self.assertEqual(self.resources._owner.state().active, 0)
        with reader._open() as next_guard:
            self.assertIs(reader._connection.native_for_validation(), first)
            self.assertIsNot(next_guard, first_guard)
        reader.close()
        with self.assertRaises(ValueError), reader._open():
            pass
        self.assertEqual(len(self.opened), 2)
        self.assertFalse(self.resources._owner.state().closing)

    def test_writer_profile_publication_follows_reset_and_reusable_acknowledgement(self):
        from branespace.data_layer.common.transactions.connections import ConnectionLease
        from branespace.data_layer.mysql.database.change_tracking import MutationProfile

        key = ("revision", "history", ("core", "runtime", "NONE"), (("revision", 1),))
        profile = MutationProfile(key[2], 1, "grants", "layouts", "triggers")
        stages = []
        original = ConnectionLease.mark_reusable

        def reset(*args):
            self.assertIsNone(self.resources._structural_profile)
            stages.append("reset")

        def acknowledge(lease):
            self.assertIsNone(self.resources._structural_profile)
            stages.append("acknowledged")
            original(lease)

        self.reset.side_effect = reset
        with (
            patch.object(ConnectionLease, "mark_reusable", acknowledge),
            self.resources.session() as (_, unit),
        ):
            unit._structural_profile_candidate = key, profile
            self.assertIsNone(self.resources._structural_profile)
        self.assertEqual(stages, ["reset", "acknowledged"])
        self.assertEqual(self.resources._structural_profile, key)
        self.assertIs(self.resources._structural_profile_entry[1], profile)
        self.resources.close()
        self.assertIsNone(self.resources._structural_profile_entry)


class MySQLNativeResetTests(unittest.TestCase):
    def test_standalone_recovery_cleanup_uses_only_its_operation_exception(self):
        from .fixture import assert_standalone_recovery_cleanup

        destination = native.MySQLDestination(
            "127.0.0.1", 3306, "test_owned", "test_runtime", lambda: "disposable", local_tcp=True
        )

        @contextmanager
        def open_session(close_error):
            connection = MySQLTestConnection()
            connection.close_calls.side_effect = close_error
            receipt = native.MySQLCleanupReceipt()
            with (
                patch.object(native.pymysql, "connect", return_value=connection),
                patch.object(native, "execute"),
                patch.object(
                    native,
                    "row",
                    return_value=dict(
                        version="8.4.0",
                        db=destination.database,
                        engine="InnoDB",
                        principal=destination.user + "@" + destination.account_host,
                    ),
                ),
                native.open_connection(
                    destination, namespace_required=False, cleanup_receipt=receipt
                ),
            ):
                yield receipt, connection.close_calls

        assert_standalone_recovery_cleanup(self, open_session, native.__name__)

    def test_reset_protocol_is_acknowledged_before_baseline_restoration(self):
        calls = []
        connection = SimpleNamespace(
            **{
                name: Mock(side_effect=lambda *args, name=name: calls.append((name, args)))
                for name in (
                    "_execute_command",
                    "_read_ok_packet",
                    "select_db",
                    "set_character_set",
                    "autocommit",
                )
            }
        )
        destination = SimpleNamespace(database="test_owned")
        with patch.object(
            connections,
            "execute",
            side_effect=lambda _connection, sql, *args: calls.append(("sql", sql, args)),
        ):
            connections.reset_runtime_connection(connection, destination)
        self.assertEqual(
            calls[:5],
            [
                ("_execute_command", (0x1F, b"")),
                ("_read_ok_packet", ()),
                ("select_db", ("test_owned",)),
                ("set_character_set", ("utf8mb4", "utf8mb4_0900_bin")),
                ("autocommit", (True,)),
            ],
        )
        self.assertEqual(len(calls), 6)
        self.assertEqual(
            calls[-1],
            (
                "sql",
                "SET SESSION sql_mode = %s, time_zone = '+00:00', "
                "transaction_isolation = 'REPEATABLE-READ', innodb_lock_wait_timeout = 5, "
                "lock_wait_timeout = 5, max_execution_time = 5000, @branespace_mutation_count = 0",
                ((native.SESSION_SQL_MODE,),),
            ),
        )

    def test_failed_open_with_unconfirmed_close_uses_owner_failure_signal(self):
        destination = native.MySQLDestination(
            "127.0.0.1", 3306, "test_owned", "test_runtime", lambda: "disposable", local_tcp=True
        )
        connection = MySQLTestConnection()
        connection.close_calls.side_effect = RuntimeError("private close detail")
        with (
            patch.object(native.pymysql, "connect", return_value=connection),
            patch.object(native, "execute", side_effect=RuntimeError("private setup detail")),
            self.assertRaises(ConnectionOpenCleanupError) as caught,
            native.open_connection(destination, strict_cleanup=True),
        ):
            self.fail("Failed setup entered the body")
        self.assertNotIn("private", str(caught.exception))
        connection.close_calls.assert_called_once()
