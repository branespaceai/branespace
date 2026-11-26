"""Disposable SQLServer Core through actual session, history and maintenance interfaces."""

import unittest
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreStorageRevision,
)
from tests.support.substrate.sqlserver import (
    SQLSERVER_AVAILABLE,
    SQLSERVER_REQUIRED,
    initialize_fixture,
)


def native_fixture_execute(session, statement, values=()):
    """Execute fixed fixture SQL without importing unrelated application suites."""
    from branespace.data_layer.sqlserver.database.statements import execute

    parts = statement.replace("%s", "?").split("?")
    assert len(parts) == len(values) + 1
    sql = "".join(
        part + ("%(" + str(index + 1) + ")s" if index < len(values) else "")
        for index, part in enumerate(parts)
    )
    return execute(session._connection, sql, values)


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerRestoreFixture(unittest.TestCase):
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
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationProofProvider,
        )

        return SQLServerConversationProofProvider(
            self.operator if operator else self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            connections=(self.native.operator_connections if operator else self.native.connections),
        )

    def configuration_provider(self, history=None):
        from branespace.data_layer.sqlserver.extensions.composition import (
            SQLServerPluginConfigurationProofProvider,
        )

        return SQLServerPluginConfigurationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            connections=self.native.connections,
        )

    def statistics_repository(self, history=None):
        from branespace.data_layer.sqlserver.substrate.statistics import (
            SQLServerNativeStatsRepository,
        )

        return SQLServerNativeStatsRepository(
            self.runtime,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
            connections=self.native.connections,
        )

    def bound_namespace(self, history=None):
        from branespace.data_layer.sqlserver.runtime.namespace import SQLServerManagedNamespace

        return SQLServerManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
        )

    def enroll(self):
        from branespace.data_layer.sqlserver.runtime.history import SQLServerHistoryStore

        with (
            self.provider(operator=True).session() as session,
            session.transactions.transaction() as scope,
        ):
            return SQLServerHistoryStore(session._connection, session.transactions).enroll_anchor(
                self.enrollment, scope=scope
            )

    def transition(self, history, departed):
        from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore

        # Draining closes ordinary runtime admission. Read the transition head
        # through the existing operator capture lease, which owns that namespace.
        with (
            self.bound_namespace(history).capture(
                expected_history=history, departed=departed
            ) as lease,
            lease.snapshot() as snapshot,
        ):
            events = SQLServerEventStore(snapshot._connection, snapshot._transactions)
            head = events.get_event_at_sequence(events.head_sequence())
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
            current = lease.publish_history(transition, scope=scope)
        # History contracts exercise the replacement as a usable runtime. A
        # published restore is still closed until normal maintenance settles it.
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        with (
            self.assertRaises(TransactionScopeError),
            self.provider(current).session(readonly=True),
        ):
            self.fail("A recovery namespace admitted an ordinary runtime reader.")
        with self.bound_namespace(current).maintenance(repair=True):
            pass
        return current
