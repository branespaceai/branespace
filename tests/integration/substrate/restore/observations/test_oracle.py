"""Observe Oracle transaction identity and current admission."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, OracleFixture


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
        from branespace.data_layer.common.agent_custody.inputs.turn_publication import InputHandoff
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase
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


class OracleCurrentAdmissionQueryTests(OracleRestoreFixture):
    def _read(self, session):
        from branespace.data_layer.oracle.runtime import history

        return history.read_current_admission(
            session.connection,
            session.transactions,
            expected_identity=self.identity,
            expected_revision=self.revision,
        )

    def test_each_current_admission_uses_one_fresh_submission(self):
        from branespace.data_layer.oracle.runtime import history

        with (
            self.native.session() as session,
            session.transactions.read_snapshot(),
            patch.object(history, "rows", wraps=history.rows) as read,
        ):
            for count in (1, 2):
                observed = self._read(session)
                self.assertEqual(observed.history.identity, self.identity)
                self.assertEqual(observed.revision, self.revision)
                self.assertEqual(read.call_count, count)

    def test_pending_malformed_storage_event_refuses_immediately_and_rolls_back(self):
        from branespace.kernel.domain.extensions.preparation_changes import (
            ProfilePreparationChangesUnavailable,
        )
        from branespace.kernel.domain.substrate.storage import (
            CORE_PROVIDER_ADMITTED_EVENT,
            CORE_STORE_EVENT_SOURCE,
        )

        provider = self.provider()
        with (
            self.assertRaisesRegex(RuntimeError, "rollback admission probe"),
            provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            before = session.preparation_changes.read(scope=scope).cursor
            event = session.events.append_in_current_transaction(
                scope=scope,
                event_type=CORE_PROVIDER_ADMITTED_EVENT,
                source=CORE_STORE_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={},
            )
            self.assertIsNotNone(session.events.get_event(event.id))
            with self.assertRaises(ProfilePreparationChangesUnavailable):
                session.preparation_changes.read(cursor=before, scope=scope)
            raise RuntimeError("rollback admission probe")
        with provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            self.assertIsNone(session.events.get_event(event.id))
            self.assertEqual(session.preparation_changes.read(cursor=before).cursor, before)

    def test_original_decoder_rejects_raw_json_provenance_and_duplicate_evidence(self):
        from branespace.data_layer.oracle.runtime import history

        original = history.rows
        cases = (
            ("storage_initialization", "storage_e_payload_json", '{"x":1,"x":2}'),
            ("storage_store_creation", "storage_e_actor_id", "foreign"),
            ("storage_store_brane", "storage_b_brane_type", "foreign"),
            ("storage_initialization", None, None),
        )
        with self.native.session() as session, session.transactions.read_snapshot():
            for role, field, value in cases:

                def changed(
                    connection, statement, parameters, *, role=role, field=field, value=value
                ):
                    records = original(connection, statement, parameters)
                    if field is None:
                        duplicate = next(row for row in records if row["record_role"] == role)
                        return (
                            *(
                                {**row, "record_position": row["record_position"] + 1}
                                if row["record_role"] == "storage_locator_audit"
                                else row
                                for row in records
                            ),
                            dict(duplicate),
                        )
                    return tuple(
                        {**row, field: value} if row["record_role"] == role else row
                        for row in records
                    )

                with (
                    self.subTest(role=role, field=field),
                    patch.object(history, "rows", changed),
                    patch.object(
                        history,
                        "decode_current_admission_records",
                        wraps=history.decode_current_admission_records,
                    ) as decode,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    self._read(session)
                self.assertEqual(decode.call_count, 1)
