"""Disposable Oracle Core through actual session, history and maintenance interfaces."""

import unittest
from dataclasses import replace
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import permanent_exclusions_digest
from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreStorageRevision,
)
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.oracle_identity import initialize_fixture


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleRestoreFixture(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self)
        self.operator, self.runtime = self.native.owner, self.native.runtime
        self.identity = self.native.identity
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        self.connection_owner = OracleConnectionOwner(self.runtime)
        self.addCleanup(self.connection_owner.close)
        self.revision = CoreStorageRevision(
            self.identity, 1, "1" * 64, self.identity.bootstrap_digest
        )
        self.enrollment = CoreAnchorEnrollment(self.identity, str(uuid4()), "2" * 64)
        self.namespace = self.bound_namespace()
        self.namespace.provision()

    def provider(self, history=None, *, operator=False):
        from branespace.data_layer.oracle.agents.composition.provider import (
            OracleConversationProofProvider,
        )

        provider = OracleConversationProofProvider(
            self.operator if operator else self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            connection_owner=None if operator else self.connection_owner,
        )
        self.addCleanup(provider.close)
        return provider

    def fresh_provider(self, selected, *, initial_history=False):
        from branespace.data_layer.oracle.database.connection import OracleConnectionOwner

        history = None if initial_history else selected.expected_history
        owner = OracleConnectionOwner(
            self.runtime, expected_revision=selected.expected_revision, expected_history=history
        )
        self.addCleanup(owner.close)
        return replace(
            selected, destination=self.runtime, expected_history=history, connection_owner=owner
        )

    def configuration_provider(self, history=None):
        from branespace.data_layer.oracle.extensions.composition import (
            OraclePluginConfigurationProofProvider,
        )

        return OraclePluginConfigurationProofProvider(
            self.runtime,
            self.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
            connection_owner=self.connection_owner,
        )

    def statistics_repository(self, history=None):
        from branespace.data_layer.oracle.substrate.statistics import OracleNativeStatsRepository

        return OracleNativeStatsRepository(
            self.runtime,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
            connection_owner=self.connection_owner,
        )

    def bound_namespace(self, history=None):
        from branespace.data_layer.oracle.runtime.namespace import OracleManagedNamespace

        return OracleManagedNamespace(
            self.operator,
            self.runtime,
            expected_store_id=self.identity.store_id,
            expected_identity=self.identity,
            expected_revision=self.revision,
            expected_history=history,
        )

    def enroll(self):
        from branespace.data_layer.oracle.runtime.history import OracleHistoryStore

        with (
            self.provider(operator=True).session() as session,
            session.transactions.transaction() as scope,
        ):
            return OracleHistoryStore(session._connection, session.transactions).enroll_anchor(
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
