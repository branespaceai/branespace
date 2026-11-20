"""Disposable MySQL Core through actual session, history and maintenance interfaces."""

import unittest
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreStorageRevision,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED, initialize_fixture


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLRestoreFixture(unittest.TestCase):
    def assert_invoker_commands(self, catalog):
        from branespace.data_layer.mysql.database.migrations import COMMAND_PROCEDURES

        routines = {item["name"]: item for item in catalog["routines"]}
        for name in COMMAND_PROCEDURES.values():
            with self.subTest(procedure=name):
                self.assertEqual(routines[name]["kind"], "PROCEDURE")
                self.assertIn("SQL SECURITY INVOKER", routines[name]["definition"].upper())

    def setUp(self):
        self.native = initialize_fixture(self)
        self.operator, self.runtime = self.native.owner, self.native.runtime
        self.identity = self.native.identity
        self.revision = CoreStorageRevision(
            self.identity, 1, "1" * 64, self.identity.bootstrap_digest
        )
        self.enrollment = CoreAnchorEnrollment(self.identity, str(uuid4()), "2" * 64)
        self.namespace = self.bound_namespace()
        self.namespace.provision()

    def provider(self, history=None, *, operator=False):
        from branespace.data_layer.mysql.agents.composition.provider import (
            MySQLConversationProofProvider,
        )

        return MySQLConversationProofProvider(
            self.operator if operator else self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
        )

    def configuration_provider(self, history=None):
        from branespace.data_layer.mysql.extensions.composition import (
            MySQLPluginConfigurationProofProvider,
        )

        return MySQLPluginConfigurationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
        )

    def statistics_repository(self, history=None):
        from branespace.data_layer.mysql.substrate.statistics import MySQLNativeStatsRepository

        return MySQLNativeStatsRepository(
            self.runtime,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
        )

    def bound_namespace(self, history=None):
        from branespace.data_layer.mysql.runtime.namespace import MySQLManagedNamespace

        return MySQLManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
        )

    def enroll(self):
        from branespace.data_layer.mysql.runtime.history import MySQLHistoryStore

        with (
            self.provider(operator=True).session() as session,
            session.transactions.transaction() as scope,
        ):
            return MySQLHistoryStore(session._connection, session.transactions).enroll_anchor(
                self.enrollment, scope=scope
            )

    def transition(self, history, departed):
        with self.provider(history).session() as session, session.read_snapshot():
            head = session.events.get_event_at_sequence(session.events.head_sequence())
        return CoreHistoryTransition(
            self.identity,
            str(uuid4()),
            "3" * 64,
            departed.history_id,
            departed.generation,
            history.history_id,
            head.id,
            head.sequence,
            str(uuid4()),
            2_000_000_001,
            "4" * 64,
            "5" * 64,
            "6" * 64,
            "7" * 64,
            permanent_exclusions_digest(()),
            history.anchor_id,
            history.anchor_digest,
        )

    def publish_next(self, history):
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        transition = self.transition(history, departed)
        with (
            namespace.restoration(expected_history=history, departed=departed) as lease,
            lease.transaction() as (_session, scope),
        ):
            return lease.publish_history(transition, scope=scope)
