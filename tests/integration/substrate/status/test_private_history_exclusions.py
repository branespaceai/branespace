"""Private conversation reads refuse deletion evidence without admitted history."""

import unittest
from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
)
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.kernel.domain.agents.sessions.deletion import RESTORED_DELETION_EVENT
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from tests.integration.relevance.storage.fixture import (
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
)


class PrivateExclusionAdmissionContract:
    def setUp(self):
        super().setUp()
        with self.storage.session() as session, session.transaction() as scope:
            local = initialize_local_identity_in_session(session, scope=scope)
            self.principal = PrincipalScope(local.principal_id, local.private_space_id)
            self.record = create_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.principal,
                clock=lambda: datetime(2026, 11, 6, tzinfo=UTC),
                authority_scope="private-exclusion-admission",
                idempotency_key="create",
            )[0]
            self.history = session.history.current()
            self.assertIsNone(self.history.transition_event_id)

    def read(self, session):
        return session.conversations.get_private_session(
            self.record.conversation_id, self.principal
        )

    @staticmethod
    def orphan_event(session, scope):
        # Deliberately invalid canonical evidence; no real restore or disclosure.
        session.events.append_in_current_transaction(
            scope=scope,
            event_type=RESTORED_DELETION_EVENT,
            source="kernel.storage",
            actor_id="local.node.operator",
            payload={},
        )

    def test_clean_initial_history_keeps_private_access(self):
        with self.storage.session() as session, session.transaction():
            self.assertEqual(self.read(session), self.record)

    def test_orphan_projection_from_operator_is_not_ignored(self):
        with self.storage.session() as session, session.transaction():
            self.assertEqual(self.read(session), self.record)
        # Native runtimes correctly lack INSERT on this protected table. Inject
        # the fault through the disposable fixture owner, without broadening grants.
        provider = (
            self.storage if self.engine == "sqlite" else self.provider(self.history, operator=True)
        )
        with provider.session() as session, session.transaction():
            prefix = "[__core__]." if self.engine == "sqlserver" else ""
            names = ("history", "conversation", "event", "digest")
            values = dict(
                zip(
                    names,
                    (
                        self.history.identity.store_id,
                        self.record.conversation_id,
                        self.record.source_event_id,
                        "a" * 64,
                    ),
                    strict=True,
                )
            )
            placeholders = [
                ":" + name if self.engine in ("sqlite", "oracle") else "%(" + name + ")s"
                for name in names
            ]
            sql = (
                f"INSERT INTO {prefix}core_history_deletion_exclusions "
                "(history_id,conversation_id,source_event_id,payload_digest) VALUES ("
                + ",".join(placeholders)
                + ")"
            )
            if self.engine in ("sqlite", "postgresql"):
                session._connection.execute(sql, values).close()
            else:
                import_module(f"branespace.data_layer.{self.engine}.database.statements").execute(
                    session._connection,
                    sql,
                    values,
                )
        with (
            self.storage.session() as session,
            session.transaction(),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.read(session)

    def test_orphan_canonical_event_cannot_hide_behind_warm_identity(self):
        with self.storage.session() as session, session.transaction() as scope:
            self.assertEqual(self.read(session), self.record)
            self.orphan_event(session, scope)
            with self.assertRaises(CoreStorageUnavailable):
                self.read(session)

    def test_rolled_back_orphan_does_not_poison_later_access(self):
        with (
            self.assertRaisesRegex(RuntimeError, "rollback exclusion fixture"),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            self.orphan_event(session, scope)
            with self.assertRaises(CoreStorageUnavailable):
                self.read(session)
            raise RuntimeError("rollback exclusion fixture")
        with self.storage.session() as session, session.transaction():
            self.assertEqual(self.read(session), self.record)


class _SQLiteSelectedFixture:
    engine = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = self.enterContext(select_core_storage(self.home)).conversation_storage()


class SQLitePrivateExclusionAdmissionTests(
    PrivateExclusionAdmissionContract,
    _SQLiteSelectedFixture,
    unittest.TestCase,
):
    pass


class PostgreSQLPrivateExclusionAdmissionTests(
    PrivateExclusionAdmissionContract,
    SelectedPostgreSQLRecordFixture,
):
    engine = "postgresql"


class MySQLPrivateExclusionAdmissionTests(
    PrivateExclusionAdmissionContract, SelectedMySQLRecordFixture
):
    engine = "mysql"


class OraclePrivateExclusionAdmissionTests(
    PrivateExclusionAdmissionContract, SelectedOracleRecordFixture
):
    engine = "oracle"


class SQLServerPrivateExclusionAdmissionTests(
    PrivateExclusionAdmissionContract, SelectedSQLServerRecordFixture
):
    engine = "sqlserver"
