"""Bounded native read reuse preserves admission, lease and failure boundaries."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture


def session_identity(connection):
    from branespace.data_layer.oracle.database.statements import row

    value = row(
        connection,
        "SELECT SYS_CONTEXT('USERENV','SID') AS sid, "
        "SYS_CONTEXT('USERENV','SESSIONID') AS audit_id FROM dual",
    )
    return value["sid"], value["audit_id"]


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleTransactionObservationTests(OracleFixture, unittest.TestCase):
    """Minimal native transactions, independent of the full storage schema."""

    initialize_storage = False

    @classmethod
    def setUpClass(cls):
        import time

        import oracledb

        super().setUpClass()
        with oracledb.connect(
            user=cls.owner.user, password=cls.owner.password(), **cls.native
        ) as connection:
            with connection.cursor() as cursor:
                cursor.execute("CREATE TABLE evidence(id NUMBER PRIMARY KEY,value NUMBER)")
                cursor.execute("INSERT INTO evidence VALUES(1,1)")
                cursor.execute("CREATE TABLE core_write_serialization(singleton NUMBER)")
                cursor.execute("INSERT INTO core_write_serialization VALUES(1)")
                cursor.execute(
                    "CREATE TABLE conversation_pending_inputs(input_id VARCHAR2(36) PRIMARY KEY, "
                    "session_id VARCHAR2(36), turn_id VARCHAR2(36), revision NUMBER, state VARCHAR2(16))"
                )
                cursor.execute(
                    "INSERT INTO conversation_pending_inputs VALUES('input','session','turn',2,'running')"
                )
            connection.commit()
        # Oracle can reject READ ONLY immediately after a new table's DDL with
        # ORA-01466. This fixture starts beyond that native DDL timestamp window.
        time.sleep(1.1)

    def setUp(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        self.connection = self.enterContext(
            oracledb.connect(user=self.owner.user, password=self.owner.password(), **self.native)
        )
        self.connection.call_timeout = 5000
        execute(self.connection, "UPDATE evidence SET value=1")
        self.connection.commit()
        self.manager_type, self.execute, self.row = OracleUnitOfWork, execute, row

    def test_answer_row_lock_acknowledges_only_its_own_native_step(self):
        from branespace.data_layer.agent_custody.inputs.turn_publication import InputHandoff
        from branespace.data_layer.transactions.phase import StorageObservationPhase
        from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnState

        work = self.manager_type(self.connection)
        personal = SimpleNamespace(_transactions=work)
        # The canonical graph reader can legitimately decline the handoff after locking its row.
        adapter = SimpleNamespace(
            dialect="oracle",
            group_creation_links=lambda store: True,
            read=lambda *args, **kwargs: ((None, False),),
        )
        store = SimpleNamespace(
            _connection=self.connection,
            _transactions=work,
            _personal_turns=personal,
            _input_reads=adapter,
        )
        inputs = SimpleNamespace(bound=lambda principal, scope: store)
        session = SimpleNamespace(transactions=work, personal_inputs=inputs)
        turn = SimpleNamespace(
            state=AgentSessionTurnState.RUNNING,
            command_origin="local.http",
            conversation_id="session",
            turn_id="turn",
        )
        with work.transaction() as scope:
            phase = StorageObservationPhase(
                session=session,
                scope=scope,
                observation=None,
                observe=work._callback_witness,
                active=lambda: True,
            )
            try:
                with patch.object(work, "_storage_phase", phase):
                    before = phase.finish()
                    self.assertIsNone(
                        InputHandoff.for_answer(("input", 2), personal, phase, None, turn)
                    )
                    self.assertNotEqual(phase.finish(), before)
                    self.execute(self.connection, "UPDATE evidence SET value=2")
                    with self.assertRaises(TransactionScopeError):
                        InputHandoff.for_answer(("input", 2), personal, phase, None, turn)
                    with self.assertRaises(TransactionScopeError):
                        phase.finish()
            finally:
                phase.close()

    def test_stable_read_identity_is_not_changed_by_queries_and_dml_remains_denied(self):
        import oracledb

        manager = self.manager_type(self.connection, readonly=True)
        with manager.read_snapshot():
            witness = manager._observation_witness()
            for _ in range(2):
                self.assertEqual(
                    self.row(self.connection, "SELECT value FROM evidence")["value"], 1
                )
                self.assertIs(manager._observation_witness(), witness)
            with self.assertRaises(oracledb.DatabaseError) as denied:
                self.execute(self.connection, "UPDATE evidence SET value=2")
            self.assertEqual(denied.exception.args[0].code, 1456)

    def test_fixed_refresh_read_is_coherent_and_native_read_only_without_witness_rpcs(self):
        import oracledb

        from branespace.data_layer.oracle.transactions.fixed_reads import _snapshot

        manager = self.manager_type(self.connection, readonly=True)
        with (
            patch.object(manager, "_native_witness", side_effect=AssertionError("witness RPC")),
            _snapshot(manager),
        ):
            self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 1)
            with self.assertRaises(oracledb.DatabaseError) as denied:
                self.execute(self.connection, "UPDATE evidence SET value=2")
            self.assertEqual(denied.exception.args[0].code, 1456)
            with oracledb.connect(
                user=self.owner.user, password=self.owner.password(), **self.native
            ) as writer:
                self.execute(writer, "UPDATE evidence SET value=3")
                writer.commit()
            self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 1)
        self.assertFalse(self.connection.transaction_in_progress)
        self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 3)

    def test_replacement_read_transaction_is_permanently_retired(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        manager = self.manager_type(self.connection, readonly=True)
        with self.assertRaises(TransactionScopeError), manager.read_snapshot():
            manager._observation_witness()
            self.connection.commit()
            self.execute(self.connection, "SET TRANSACTION READ WRITE")
            self.execute(self.connection, "SAVEPOINT hidden_write")
            self.execute(self.connection, "UPDATE evidence SET value=2")
            self.execute(self.connection, "ROLLBACK TO hidden_write")
            with self.assertRaises(TransactionScopeError):
                manager._observation_witness()
        with self.assertRaises(TransactionScopeError), manager.read_snapshot():
            self.fail("A replaced read transaction was reused.")
        self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 1)

    def test_ddl_implicit_commit_and_new_read_transaction_cannot_keep_old_proof(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        manager = self.manager_type(self.connection, readonly=True)
        with self.assertRaises(TransactionScopeError), manager.read_snapshot():
            manager._observation_witness()
            self.execute(self.connection, "CREATE TABLE ddl_transaction_replacement(id NUMBER)")
            self.execute(self.connection, "SET TRANSACTION READ ONLY")
            manager._observation_witness()

    def test_pristine_writer_replacement_marks_original_outcome_unknown(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        manager = self.manager_type(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            manager.transaction() as scope,
        ):
            self.assertIs(manager._observation_witness(), scope)
            self.connection.commit()
            self.execute(self.connection, "SET TRANSACTION READ WRITE")
            manager._observation_witness()
        self.assertEqual(scope.outcome, "unknown")
        with self.assertRaises(TransactionScopeError), manager.transaction():
            self.fail("A replaced writer was reused.")

    def test_callback_replacement_cannot_claim_previously_committed_owner_writes_rolled_back(self):
        manager = self.manager_type(self.connection)
        with (
            self.assertRaises(TransactionRollbackOutcomeUnknownError),
            manager.transaction() as scope,
        ):
            self.execute(self.connection, "UPDATE evidence SET value=2")
            checkpoint = manager.phase_checkpoint(scope)
            self.connection.commit()
            self.execute(self.connection, "SET TRANSACTION READ WRITE")
            manager.require_phase_unchanged(scope, checkpoint)
        self.assertEqual(scope.outcome, "unknown")
        self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 2)

    def test_same_transaction_callback_savepoint_write_still_rolls_back_normally(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        manager = self.manager_type(self.connection)
        with self.assertRaises(TransactionScopeError), manager.transaction() as scope:
            self.execute(self.connection, "UPDATE evidence SET value=2")
            checkpoint = manager.phase_checkpoint(scope)
            self.execute(self.connection, "SAVEPOINT hidden_write")
            self.execute(self.connection, "UPDATE evidence SET value=3")
            self.execute(self.connection, "ROLLBACK TO hidden_write")
            manager.require_phase_unchanged(scope, checkpoint)
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 1)

    def test_replacement_is_detected_on_both_exits_without_a_later_callback(self):
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        for body_error in (False, True):
            with self.subTest(body_error=body_error):
                self.execute(self.connection, "UPDATE evidence SET value=1")
                self.connection.commit()
                manager = self.manager_type(self.connection)
                with (
                    self.assertRaises(TransactionRollbackOutcomeUnknownError),
                    manager.transaction() as scope,
                ):
                    self.execute(self.connection, "UPDATE evidence SET value=2")
                    self.connection.commit()
                    self.execute(self.connection, "SET TRANSACTION READ WRITE")
                    if body_error:
                        raise RuntimeError("Synthetic body failure after native replacement.")
                self.assertEqual(scope.outcome, "unknown")
                self.assertEqual(
                    self.row(self.connection, "SELECT value FROM evidence")["value"], 2
                )
                with self.assertRaises(TransactionScopeError), manager.transaction():
                    self.fail("The replaced writer owner was reused.")

    def test_original_statement_error_remains_a_confirmed_rollback(self):
        import oracledb

        manager = self.manager_type(self.connection)
        with self.assertRaises(oracledb.DatabaseError), manager.transaction() as scope:
            self.execute(self.connection, "UPDATE evidence SET value=2")
            self.row(self.connection, "SELECT 1/0 AS value FROM dual")
        self.assertEqual(scope.outcome, "rolled_back")
        self.assertEqual(self.row(self.connection, "SELECT value FROM evidence")["value"], 1)


class OracleReadReuseTests(OracleRestoreFixture):
    def setUp(self):
        super().setUp()
        self.reader = self.provider()

    def read_identity(self, provider=None):
        with (provider or self.reader).session(readonly=True) as session, session.read_snapshot():
            return session_identity(session._connection)

    def test_native_reads_and_writes_reuse_idle_transport_but_revoke_logical_handles(self):
        with self.reader.session(readonly=True) as session, session.read_snapshot():
            retained = session
            before = session_identity(session._connection)
        with self.assertRaises(TransactionScopeError), retained.read_snapshot():
            self.fail("released logical session reopened a transaction")
        self.assertEqual(self.read_identity(), before)
        with self.reader.session() as writer:
            self.assertEqual(session_identity(writer._connection), before)
        self.assertEqual(self.read_identity(), before)

    def test_active_read_leases_are_separate_and_close_cannot_interrupt_them(self):
        with (
            self.reader.session(readonly=True) as first,
            self.reader.session(readonly=True) as second,
        ):
            self.assertNotEqual(
                session_identity(first._connection), session_identity(second._connection)
            )
            with self.assertRaises(CoreStorageUnavailable):
                self.reader.close()
            with first.read_snapshot():
                first.history.current()
        self.reader.close()
        with self.assertRaises(CoreStorageUnavailable):
            self.read_identity()

    def test_caught_rollback_acknowledgement_loss_discards_the_native_session(self):
        with (
            self.assertRaises(TransactionScopeError),
            self.reader.session(readonly=True) as session,
        ):
            before = session_identity(session._connection)
            rollback = session.transactions._rollback

            def lose_acknowledgement(**values):
                rollback(**values)
                raise OSError("synthetic lost rollback acknowledgement")

            with (
                patch.object(session.transactions, "_rollback", lose_acknowledgement),
                self.assertRaises(TransactionRollbackOutcomeUnknownError),
                session.read_snapshot(),
            ):
                session.history.current()
            self.assertFalse(session._connection.transaction_in_progress)
        self.assertNotEqual(self.read_identity(), before)

    def test_failed_session_lock_release_discards_instead_of_pooling_the_lock(self):
        from branespace.data_layer.oracle.database import locks

        purpose = "synthetic.read-pool-cleanup"
        with (
            self.assertRaises(TransactionScopeError),
            self.reader.session(readonly=True) as session,
        ):
            before = session_identity(session._connection)
            call = locks._call

            def fail_release(connection, operation, key, mode):
                if operation == "release":
                    raise OSError("synthetic lock release failure")
                return call(connection, operation, key, mode)

            with (
                self.assertRaises(OSError),
                patch.object(locks, "_call", fail_release),
                locks.session_lock(session._connection, self.runtime.namespace, purpose),
            ):
                pass
        with self.reader.session(readonly=True) as session:
            self.assertNotEqual(session_identity(session._connection), before)
            with locks.session_lock(session._connection, self.runtime.namespace, purpose):
                pass

    def test_reused_session_still_requires_current_database_privileges(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute

        self.read_identity()
        with open_connection(self.operator) as connection:
            execute(
                connection, f'REVOKE SELECT ON core_storage_identity FROM "{self.runtime.user}"'
            )
            try:
                with self.assertRaises((CoreStorageUnavailable, ConversationStorageError)):
                    self.read_identity()
            finally:
                execute(
                    connection, f'GRANT SELECT ON core_storage_identity TO "{self.runtime.user}"'
                )
        self.read_identity()

    def test_changed_credential_does_not_reuse_the_previously_authenticated_session(self):
        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )

        password = [self.runtime.password()]
        original = password[0]
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        destination = replace(self.runtime, password=lambda: password[0])
        connections = OracleConnectionOwner(destination)
        provider = OracleConversationProofProvider(
            destination,
            self.identity.store_id,
            expected_revision=self.revision,
            connection_owner=connections,
        )
        self.addCleanup(provider.close)
        before = self.read_identity(provider)
        password[0] = "synthetic-invalid-disposable-credential"
        with self.assertRaises(ConversationStorageError):
            self.read_identity(provider)
        password[0] = original
        self.assertNotEqual(self.read_identity(provider), before)

    def test_nested_read_capacity_is_bounded_without_opening_a_third_transport(self):
        with (
            self.reader.session(readonly=True) as first,
            self.reader.session(readonly=True) as second,
        ):
            identities = {session_identity(item._connection) for item in (first, second)}
            self.assertEqual(len(identities), 2)
            with self.assertRaises(TransactionScopeError):
                self.read_identity()
            self.assertEqual(self.connection_owner.state().owned, 2)
        self.assertIn(self.read_identity(), identities)

    def test_write_confirmation_and_retained_views_share_bounded_native_resources(self):
        import oracledb

        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
        from branespace.kernel.services.branes.service import BraneRegistryService

        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            with self.reader.session() as session:
                registry = BraneRegistryService(
                    branes=session.branes,
                    relations=session.relations,
                    events=session.events,
                    transactions=session.transactions,
                )
                identity = LocalIdentityBootstrap(
                    identities=session.local_identity,
                    registry=registry,
                    events=session.events,
                    transactions=session.transactions,
                ).ensure()
                before = session_identity(session._connection)
                with session.transaction():
                    event = session.events.append(
                        event_type="test.oracle.owner.committed",
                        actor_id=None,
                        source="test.oracle.owner",
                        payload={"synthetic": True},
                    )
                direct = session.relevance_messages
                with session.read_snapshot():
                    derived = session.domain_records.for_private_scope(
                        PrincipalScope(identity.principal_id, identity.private_space_id)
                    )
                cursor = session._connection.cursor()
                cursor.execute("SELECT 1 FROM dual")
                retained_execute = cursor.execute
            self.assertEqual(opened.call_count, 1)
            with (
                self.reader.phase_session(readonly=True) as owner,
                owner.admitted_read() as (session, _),
            ):
                self.assertEqual(session_identity(session._connection), before)
                self.assertEqual(session.events.get_event(event.id), event)
                for read in (direct.count, derived.corpus_revision):
                    with self.assertRaises(TransactionScopeError):
                        read()
                with self.assertRaises(TransactionScopeError):
                    retained_execute("SELECT 1 FROM dual")
            self.assertEqual(opened.call_count, 1, "ordinary reads reuse the root")
            for _ in range(2):
                with (
                    self.reader.phase_session(readonly=True) as owner,
                    owner.admitted_read_with_completion() as (session, _, completion),
                ):
                    self.assertEqual(session.events.get_event(event.id), event)
                    self.assertFalse(completion.unchanged())
                self.assertTrue(completion.unchanged())
                self.assertEqual(
                    opened.call_count, 2, "explicit completion reuses its independent transport"
                )
        self.assertEqual(self.connection_owner.state().active, 0)
        self.assertEqual(self.connection_owner.state().idle, 2)

    def test_native_session_settings_are_restored_before_reuse(self):
        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.database.statements import execute, row, rows

        prepared = []
        original = native.execute

        def observe(connection, statement, *args, **kwargs):
            if statement.startswith("ALTER SESSION SET"):
                prepared.append(statement)
            return original(connection, statement, *args, **kwargs)

        def settings(connection):
            result = {
                record["parameter"]: record["value"]
                for record in rows(
                    connection,
                    "SELECT parameter,value FROM nls_session_parameters WHERE parameter "
                    "IN ('NLS_COMP','NLS_SORT','NLS_NUMERIC_CHARACTERS')",
                )
            }
            result["CURRENT_SCHEMA"] = row(
                connection, "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual"
            )["name"]
            return result

        with patch.object(native, "execute", observe):
            with self.reader.session() as session:
                before = session_identity(session._connection)
                execute(
                    session._connection,
                    "ALTER SESSION SET NLS_COMP=LINGUISTIC NLS_SORT=BINARY_CI "
                    "NLS_NUMERIC_CHARACTERS=',.' "
                    f'CURRENT_SCHEMA="{self.runtime.user}"',
                )
                self.assertEqual(
                    settings(session._connection),
                    dict(
                        NLS_COMP="LINGUISTIC",
                        NLS_SORT="BINARY_CI",
                        NLS_NUMERIC_CHARACTERS=",.",
                        CURRENT_SCHEMA=self.runtime.user,
                    ),
                )
            self.assertEqual(len(prepared), 1)
            with self.reader.session(readonly=True) as session:
                self.assertEqual(session_identity(session._connection), before)
                self.assertEqual(
                    settings(session._connection),
                    dict(
                        NLS_COMP="BINARY",
                        NLS_SORT="BINARY",
                        NLS_NUMERIC_CHARACTERS=".,",
                        CURRENT_SCHEMA=self.runtime.namespace,
                    ),
                )
                self.assertFalse(session._connection.autocommit)
                self.assertEqual(session._connection.call_timeout, 5000)
            self.assertEqual(len(prepared), 2, "one setting statement per physical borrow")

    def test_native_session_setting_rejection_discards_before_borrower_entry(self):
        import oracledb

        from branespace.data_layer.oracle.database import connection as native

        before = self.read_identity()
        rejected = []
        original = native.execute

        def reject_setting(connection, statement, *args, **kwargs):
            if statement.startswith("ALTER SESSION SET"):
                rejected.append(connection)
                statement = statement.replace("NLS_SORT=BINARY", "NLS_SORT=BRANE_INVALID_SORT")
            return original(connection, statement, *args, **kwargs)

        with (
            patch.object(native, "execute", reject_setting),
            self.assertRaises((ConversationStorageError, CoreStorageUnavailable)),
            self.reader.session(readonly=True),
        ):
            self.fail("Native setting rejection exposed a logical borrower.")
        self.assertEqual(len(rejected), 1)
        with self.assertRaises(oracledb.Error):
            rejected[0].cursor()
        self.assertEqual(self.connection_owner.state().owned, 0)
        self.assertIsNone(self.connection_owner._structural_profile)
        self.assertNotEqual(self.read_identity(), before)

    def test_short_text_parameters_preserve_values_and_warm_transport(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import row

        before = self.read_identity()
        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            for value in ("synthetic   ", "x" * 4000, "🪐" * 1000, None):
                with self.subTest(value_length=None if value is None else len(value)):
                    with self.reader.session(readonly=True) as session, session.read_snapshot():
                        result = row(
                            session._connection,
                            "SELECT :value AS text_value, "
                            "CASE WHEN :value IS NULL THEN 1 ELSE 0 END AS is_null FROM dual",
                            {"value": value},
                            clob_parameters=("value",),
                        )
                        self.assertEqual(
                            result, {"text_value": value, "is_null": int(value is None)}
                        )
                    self.assertEqual(self.read_identity(), before)
            opened.assert_not_called()

    def test_empty_and_long_text_preserve_values_and_discard_locator_transport(self):
        import oracledb

        from branespace.data_layer.oracle.database.statements import row

        statement = (
            "SELECT :value AS text_value, "
            "CASE WHEN :value IS NULL THEN 1 ELSE 0 END AS is_null, "
            "DBMS_LOB.GETLENGTH(:value) AS clob_length FROM dual"
        )
        for value in ("", "x" * 4001, "🪐" * 1001, "x" * 32000):
            with self.subTest(value_length=len(value)):
                before = self.read_identity()
                with patch("oracledb.connect", wraps=oracledb.connect) as opened:
                    with self.reader.session(readonly=True) as session, session.read_snapshot():
                        reference = row(
                            session._connection,
                            statement,
                            {"value": session._connection.createlob(oracledb.DB_TYPE_CLOB, value)},
                        )
                        result = row(
                            session._connection,
                            statement,
                            {"value": value},
                            clob_parameters=("value",),
                        )
                        self.assertEqual(result, reference)
                        self.assertEqual(result["is_null"], 0)
                        if value:
                            self.assertEqual(result["text_value"], value)
                        else:
                            # The driver's scalar fetch may map an empty LOB
                            # to None; its native value must remain non-NULL.
                            self.assertEqual(result["clob_length"], 0)
                    self.assertEqual(self.connection_owner.state().owned, 0)
                    self.assertNotEqual(self.read_identity(), before)
                    self.assertEqual(opened.call_count, 1)
        self.assertEqual(self.connection_owner.state().cleanup_failures, 0)

    def test_lob_escape_has_one_explicit_discard_and_one_replacement(self):
        import oracledb

        with patch("oracledb.connect", wraps=oracledb.connect) as opened:
            with self.reader.session() as session:
                before = session_identity(session._connection)
                lob = session._connection.createlob(oracledb.DB_TYPE_CLOB, "synthetic owned text")
                self.assertEqual(lob.read(), "synthetic owned text")
            self.assertEqual(opened.call_count, 1)
            self.assertEqual(self.connection_owner.state().owned, 0)
            self.assertNotEqual(self.read_identity(), before)
            self.assertEqual(opened.call_count, 2)
            self.read_identity()
            self.assertEqual(opened.call_count, 2)
        self.assertEqual(self.connection_owner.state().cleanup_failures, 0)

    def test_lost_commit_acknowledgement_preserves_event_and_discards_transport(self):
        from branespace.data_layer.transactions.leased_handles import LeaseConnection
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionOutcomeUnknownError,
        )

        with self.assertRaises(TransactionOutcomeUnknownError), self.reader.session() as session:
            before = session_identity(session._connection)
            original = LeaseConnection.__getattr__

            def lose_acknowledgement(view, name):
                value = original(view, name)
                if view is not session._connection or name != "commit":
                    return value

                def commit():
                    value()
                    raise OSError("synthetic lost commit acknowledgement")

                return commit

            with (
                patch.object(LeaseConnection, "__getattr__", lose_acknowledgement),
                self.assertRaises(TransactionCommitOutcomeUnknownError),
                session.transaction(),
            ):
                event = session.events.append(
                    event_type="test.oracle.owner.unknown",
                    actor_id=None,
                    source="test.oracle.owner",
                    payload={"synthetic": True},
                )
            self.assertTrue(session.transactions._uncertain)
        with self.reader.session(readonly=True) as selected, selected.read_snapshot():
            self.assertNotEqual(session_identity(selected._connection), before)
            self.assertEqual(selected.events.get_event(event.id), event)


class OracleMessageCardinalityTests(OracleRestoreFixture):
    def test_native_projection_covers_runtime_writers_and_atomic_rollback(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        result = verify_native_projection(
            self,
            dialect="oracle",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        self.assertEqual(result["projection"], "verified")

    def test_old_snapshot_and_independent_writers_preserve_exact_cardinality(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute, row, rows
        from tests.integration.relevance.performance.message_cardinality import (
            verify_native_projection,
        )

        verify_native_projection(
            self,
            dialect="oracle",
            runtime=lambda: open_connection(self.runtime),
            operator=lambda: open_connection(self.operator),
        )
        statement = "SELECT eligible_count,projection_revision FROM conversation_relevance_state"
        with open_connection(self.runtime) as old_snapshot:
            execute(old_snapshot, "SET TRANSACTION READ ONLY")
            before = row(old_snapshot, statement)
            messages = rows(
                old_snapshot,
                "SELECT message_id FROM conversation_relevance_messages ORDER BY message_id",
            )
            self.assertEqual(len(messages), 3)
            with open_connection(self.runtime) as writer:
                execute(
                    writer,
                    "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id=:1",
                    (messages[0]["message_id"],),
                )
                writer.commit()
            self.assertEqual(row(old_snapshot, statement), before)
            old_snapshot.rollback()
        with open_connection(self.runtime) as fresh:
            current = row(fresh, statement)
            self.assertEqual(current["eligible_count"], before["eligible_count"] - 1)
            self.assertEqual(current["projection_revision"], before["projection_revision"] + 1)
        start = Barrier(2)

        def mutate(message):
            with open_connection(self.runtime) as connection:
                start.wait(timeout=10)
                with connection.cursor() as cursor:
                    cursor.execute(
                        "UPDATE conversation_relevance_messages SET eligible=0 WHERE message_id=:1",
                        (message["message_id"],),
                    )
                    affected = cursor.rowcount
                connection.commit()
                return affected

        with ThreadPoolExecutor(max_workers=2) as writers:
            self.assertEqual(list(writers.map(mutate, messages[1:])), [1, 1])
        with open_connection(self.runtime) as final:
            observed = row(final, statement)
            self.assertEqual(observed["eligible_count"], 0)
            self.assertEqual(observed["projection_revision"], current["projection_revision"] + 2)
            self.assertEqual(
                row(
                    final,
                    "SELECT COUNT(*) AS n FROM conversation_relevance_messages WHERE eligible=1",
                ),
                {"n": 0},
            )

    def test_forward_migration_backfills_existing_eligible_messages(self):
        from uuid import uuid4

        from branespace.data_layer.oracle.database import connection as connections
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.locks import session_lock
        from branespace.data_layer.oracle.database.migrations import (
            load_migrations,
            run_forward_migrations,
        )
        from branespace.data_layer.oracle.database.schema import _claim
        from branespace.data_layer.oracle.database.statements import execute, row
        from branespace.data_layer.oracle.runtime.privileges import grant_runtime_access
        from tests.support.substrate.oracle_identity import initialize_fixture

        native = initialize_fixture(self, initialize=False)
        migrations = load_migrations()
        previous = tuple(item for item in migrations if item.version < "0023.")
        with (
            open_connection(native.owner, namespace_required=False) as connection,
            session_lock(connection, native.owner.namespace, "initialization") as custody,
        ):
            _claim(connection, native.identity, previous)
            # Reconstruct the actual previous target: its readiness roster cannot
            # include the table that the candidate migration has yet to create.
            with patch.object(
                connections,
                "_SUBSTRATE_TABLES",
                connections._SUBSTRATE_TABLES
                - {
                    "CONVERSATION_RELEVANCE_STATE",
                    "LOCAL_IDENTITY_FACT_STATE",
                    "SCOPED_GRANT_FACT_STATE",
                    "SCOPED_GRANT_INVALID_STATE",
                    "SETTINGS_FACT_STATE",
                },
            ):
                run_forward_migrations(
                    connection, require_custody=custody.require_held, migrations=previous
                )
            execute(
                connection,
                "INSERT INTO events(id,event_type,source,payload_json) "
                "VALUES(:1,'test.counter.backfill','test','{}')",
                (str(uuid4()),),
            )
            event = row(connection, "SELECT MAX(sequence) AS n FROM events")["n"]
            for eligible in (1, 0, 1):
                execute(
                    connection,
                    "INSERT INTO conversation_relevance_messages VALUES(:1,:2,:3,:4,'user',:5,:6,:7)",
                    (str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64, eligible, event, event),
                )
            connection.commit()
            self.assertEqual(
                row(
                    connection,
                    "SELECT COUNT(*) AS n FROM conversation_relevance_messages WHERE eligible=1",
                ),
                {"n": 2},
            )
            run_forward_migrations(connection, require_custody=custody.require_held)
            self.assertEqual(
                row(
                    connection,
                    "SELECT eligible_count,projection_revision FROM conversation_relevance_state",
                ),
                {"eligible_count": 2, "projection_revision": 0},
            )
            grant_runtime_access(connection, native.runtime)
        with open_connection(native.runtime) as connection:
            execute(connection, "UPDATE conversation_relevance_messages SET eligible=0")
            self.assertEqual(
                row(
                    connection,
                    "SELECT eligible_count,projection_revision FROM conversation_relevance_state",
                ),
                {"eligible_count": 0, "projection_revision": 3},
            )
            connection.rollback()


class OracleOwnedPreparationTests(OracleRestoreFixture):
    def selected(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        return select_initialized_native_provider(
            self, self.provider(), engine="oracle", identity=self.identity
        )

    def test_initial_history_uses_owned_preparation_but_enrollment_invalidates_it(self):
        from branespace.data_layer.oracle.database import connection as native

        provider = self.fresh_provider(self.selected(), initial_history=True)
        owner = provider.connection_owner
        with (
            patch.object(owner, "_audit_transport", wraps=owner._audit_transport) as audit,
            patch.object(
                native,
                "_prepare_connection",
                side_effect=AssertionError("Selected initial history used unowned preparation"),
            ),
        ):
            identities = []
            for _ in range(3):
                with provider.session(readonly=True) as session:
                    identities.append(session_identity(session._connection))
                    self.assertIsNone(session.admitted_history.anchor_id)
            self.assertEqual(len(set(identities)), 1)
            audit.assert_called_once()
        self.enroll()
        with self.assertRaises(CoreStorageUnavailable), provider.session(readonly=True):
            self.fail("Initial-history cache admitted newly enrolled storage")
        self.assertEqual(owner.state().owned, 0)

    def test_owned_preparation_reuses_only_validated_tables_and_preserves_read_result(self):
        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.database.statements import row

        selected = self.selected()

        def read(provider):
            with provider.session(readonly=True) as session, session.read_snapshot():
                schema = row(
                    session._connection,
                    "SELECT SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS name FROM dual",
                )
                self.assertEqual(schema["name"], self.runtime.namespace)
                result = session.events.head_sequence()
            self.assertTrue(session._fact_cleanup_receipt.confirmed)
            return result

        expected = read(replace(selected, connection_owner=None))
        provider = self.fresh_provider(selected)
        owner = provider.connection_owner
        with patch.object(owner, "_audit_transport", wraps=owner._audit_transport) as audit:
            for _ in range(3):
                self.assertEqual(read(provider), expected)
                self.assertEqual(owner.state().idle, 1)
                self.assertEqual(owner._preparation, {})
            audit.assert_called_once()

        fresh_owner = native.OracleConnectionOwner(self.runtime)
        self.addCleanup(fresh_owner.close)
        unselected = replace(selected, connection_owner=fresh_owner, expected_history=None)
        with patch.object(
            native, "_prepare_connection", wraps=native._prepare_connection
        ) as prepare:
            self.assertEqual(read(unselected), expected)
            prepare.assert_called_once()

    def test_changed_and_malformed_heads_are_revalidated_before_entry(self):
        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.database import locks
        from branespace.data_layer.oracle.database.statements import execute, row

        provider = self.selected()
        owner = provider.connection_owner
        with provider.session(readonly=True) as session:
            previous = session_identity(session._connection)
        with provider.session() as session, session.transaction():
            unrelated = session.events.append(
                event_type="test.schema_head_marker", actor_id=None, source="test", payload={}
            )
        with native.open_connection(self.operator) as operator:
            original = row(operator, "SELECT * FROM core_schema_current")

            def change(field, value):
                with (
                    locks.session_lock(operator, self.runtime.namespace, "initialization"),
                    locks.session_lock(operator, self.runtime.namespace, "managed:barrier"),
                ):
                    execute(
                        operator,
                        "UPDATE core_schema_current SET " + field + "=:value,revision=revision+1",
                        {"value": value},
                    )
                    operator.commit()

            change("complete", 1)
            with self.assertRaises(TransactionScopeError), provider.session(readonly=True):
                self.fail("A changed schema revision reached a consumer on the old transport")
            self.assertEqual(owner.state().owned, 0)
            with patch.object(owner, "_audit_transport", wraps=owner._audit_transport) as audit:
                with provider.session(readonly=True) as session:
                    self.assertNotEqual(session_identity(session._connection), previous)
                audit.assert_called_once()
            for field, value in (
                ("migration_digest", "f" * 64),
                ("source_event_id", unrelated.id),
                ("terminal_version", "absent"),
                ("migration_count", 1),
                ("complete", 0),
            ):
                with self.subTest(field=field):
                    change(field, value)
                    try:
                        with (
                            self.assertRaises(CoreStorageUnavailable),
                            provider.session(readonly=True),
                        ):
                            self.fail("Malformed canonical schema head reached its consumer")
                        self.assertEqual(owner.state().owned, 0)
                    finally:
                        change(field, original[field])
                    with provider.session(readonly=True) as session:
                        self.assertEqual(session.admitted_history, provider.expected_history)
                    self.assertEqual(owner.state().idle, 1)

    def test_writer_commit_retains_original_exclusion_and_exact_join_lifetime(self):
        from concurrent.futures import ThreadPoolExecutor

        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.database import locks

        provider = self.selected()
        with provider.session() as session:
            with session.transaction():
                session.events.append(
                    event_type="test.owned_prepare", actor_id=None, source="test", payload={}
                )
            with native.open_connection(self.operator) as operator:
                for purpose in ("initialization", "managed:barrier"):
                    with (
                        self.assertRaises(CoreStorageUnavailable),
                        locks.session_lock(operator, self.runtime.namespace, purpose),
                    ):
                        self.fail("Commit released the original lease's maintenance exclusion")
            with locks.session_lock(
                session._connection, self.runtime.namespace, "initialization", shared=True
            ) as joined:
                joined.require_held()
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    locks.session_lock(
                        session._connection, self.runtime.namespace, "initialization", shared=True
                    ),
                ):
                    self.fail("Nested custody was admitted")
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    locks.session_lock(
                        session._connection,
                        self.runtime.namespace + "_FOREIGN",
                        "initialization",
                        shared=True,
                    ),
                ):
                    self.fail("Foreign namespace joined the selected preparation")

                def wrong_thread():
                    with (
                        self.assertRaises(TransactionScopeError),
                        locks.session_lock(
                            session._connection,
                            self.runtime.namespace,
                            "managed:barrier",
                            shared=True,
                        ),
                    ):
                        self.fail("Foreign thread joined the selected preparation")

                with ThreadPoolExecutor(max_workers=1) as worker:
                    worker.submit(wrong_thread).result(timeout=5)
            with self.assertRaises(CoreStorageUnavailable):
                joined._check()
        with (
            native.open_connection(self.operator) as operator,
            locks.session_lock(operator, self.runtime.namespace, "initialization"),
            locks.session_lock(operator, self.runtime.namespace, "managed:barrier"),
        ):
            pass

    def _expect_latched_close(self, owner):
        def expected():
            self.assertEqual(owner.state().owned, 0)
            with self.assertRaises(CoreStorageUnavailable):
                owner.close()

        matches = 0
        for index, (callback, _args, _kwargs) in enumerate(self._cleanups):
            if (
                getattr(callback, "__self__", None) is owner
                and getattr(callback, "__name__", None) == "close"
            ):
                self._cleanups[index] = (expected, (), {})
                matches += 1
        self.assertEqual(matches, 1)

    def test_missing_table_and_false_release_cannot_publish_cached_evidence(self):
        from branespace.data_layer.oracle.database import connection as native
        from branespace.data_layer.oracle.database import locks
        from branespace.data_layer.oracle.database.statements import execute

        selected = self.selected()
        selected.close()
        provider = self.fresh_provider(selected)
        owner = provider.connection_owner
        with native.open_connection(self.operator) as operator:
            with locks.session_lock(operator, self.runtime.namespace, "initialization"):
                execute(
                    operator,
                    "ALTER TABLE notification_projection_state RENAME TO rd_missing_notification_state",
                )
            try:
                with self.assertRaises(CoreStorageUnavailable), provider.session(readonly=True):
                    self.fail("Missing table reached a consumer")
                self.assertEqual(owner.state().owned, 0)
            finally:
                with locks.session_lock(operator, self.runtime.namespace, "initialization"):
                    execute(
                        operator,
                        "ALTER TABLE rd_missing_notification_state RENAME TO notification_projection_state",
                    )
        with provider.session(readonly=True):
            pass
        self.assertEqual(owner.state().idle, 1)
        release = native._release_preparation

        def unconfirmed(connection, keys):
            release(connection, keys)
            raise CoreStorageUnavailable("Injected release acknowledgement loss")

        with (
            patch.object(native, "_release_preparation", unconfirmed),
            self.assertRaises(TransactionScopeError),
            provider.session(readonly=True),
        ):
            pass
        self.assertFalse(owner._physical_profiles)
        self.assertEqual(owner._preparation, {})
        self.assertEqual(owner.state().cleanup_failures, 1)
        self.assertEqual(owner.state().owned, 0)
        self._expect_latched_close(owner)

    def test_lost_native_lock_is_not_silently_reacquired(self):
        from branespace.data_layer.oracle.database import locks
        from branespace.data_layer.oracle.transactions.fixed_reads import read_boundary

        namespace = self.runtime.namespace
        selected = self.selected()
        for purpose in ("initialization", "managed:barrier"):
            with self.subTest(purpose=purpose):
                provider = self.fresh_provider(selected)
                owner = provider.connection_owner
                with (
                    self.assertRaises(TransactionScopeError),
                    provider.session(readonly=True) as session,
                ):
                    key = locks._lock_id(namespace, purpose)
                    self.assertEqual(locks._call(session._connection, "release", key, 4), 0)
                    if purpose == "initialization":
                        error = CoreStorageUnavailable
                        read = locks.session_lock(
                            session._connection, namespace, purpose, shared=True
                        )
                    else:
                        error = TransactionScopeError
                        read = read_boundary(session, namespace=namespace)
                    with self.assertRaises(error), read:
                        self.fail("Lost maintenance custody was reacquired")
                self.assertFalse(owner._physical_profiles)
                self.assertEqual(owner._preparation, {})
                self.assertEqual(owner.state().cleanup_failures, 1)
                self._expect_latched_close(owner)
