"""Native identity/history fixtures using real kernel services and synthetic custody."""

from contextlib import contextmanager
from uuid import uuid4

from branespace.kernel.domain.substrate.storage import (
    CoreAnchorEnrollment,
    CoreHistoryTransition,
    CoreRestoreRetention,
)
from branespace.kernel.services.branes.local_identity import LocalIdentityBootstrap
from branespace.kernel.services.branes.managed_identity import ManagedIdentityRegistry
from branespace.kernel.services.branes.resource_ownership import record_resource_ownership
from tests.support.substrate.oracle import OracleFixture


class OracleIdentityFixture(OracleFixture):
    @contextmanager
    def session(self, **kwargs):
        from branespace.data_layer.oracle.governance.identity.local_identity import (
            OracleLocalIdentityStore,
        )
        from branespace.data_layer.oracle.governance.identity.managed_identity import (
            OracleManagedIdentityStore,
        )
        from branespace.data_layer.oracle.governance.identity.ownership import (
            OracleResourceOwnershipStore,
        )
        from branespace.data_layer.oracle.runtime.history import (
            OracleHistoryReader,
            OracleHistoryStore,
        )

        with super().session(**kwargs) as session:
            connection, transactions = session.connection, session.transactions
            session._connection = connection
            session.require_participants = transactions.require_active
            session.identities = OracleLocalIdentityStore(connection, transactions=transactions)
            session.memberships = OracleManagedIdentityStore(connection, transactions=transactions)
            session.ownership = OracleResourceOwnershipStore(connection, transactions)
            session.history = OracleHistoryReader(
                connection, transactions, expected_store_id=self.identity.store_id
            )
            session.history_operator = OracleHistoryStore(connection, transactions)
            session.local_bootstrap = LocalIdentityBootstrap(
                identities=session.identities,
                registry=session.service,
                events=session.events,
                transactions=transactions,
            )
            session.membership_service = ManagedIdentityRegistry(
                identities=session.memberships,
                registry=session.service,
                events=session.events,
                transactions=transactions,
            )
            yield session


def initialize_fixture(test, *, initialize=True):
    from branespace.data_layer.oracle.runtime.identity import publish_initial_identity

    class Fixture(OracleIdentityFixture):
        initialize_storage = initialize

        @classmethod
        def addClassCleanup(cls, cleanup):
            test.addCleanup(cleanup)

    Fixture.setUpClass()
    fixture = Fixture()
    fixture.identity = fixture.initialization_identity
    if initialize:
        with fixture.session(owner=True) as session, session.transactions.transaction() as scope:
            publish_initial_identity(
                session.connection, session.transactions, fixture.identity, scope=scope
            )
    return fixture


def own_resource(session, scope, principal_scope):
    resource = session.service.create_brane_in_current_transaction(
        scope=scope, brane_type="core.test.private", actor_id=principal_scope.principal_id
    )
    return record_resource_ownership(
        registry=session.service,
        ownership=session.ownership,
        transaction_scope=scope,
        principal_scope=principal_scope,
        resource_id=resource.id,
        actor_id=principal_scope.principal_id,
    )


def anchor(session, scope):
    current = session.history.current(scope=scope)
    if current.anchor_id is not None:
        return current
    return session.history_operator.enroll_anchor(
        CoreAnchorEnrollment(current.identity, str(uuid4()), "2" * 64), scope=scope
    )


def transition(session, scope, *, exclusions=()):
    """Synthetic retained operator input; no native backup/restore qualification."""
    current = anchor(session, scope)
    head = session.events.get_event_at_sequence(session.events.head_sequence())
    retention = CoreRestoreRetention(
        history=current,
        backup_history_id=current.history_id,
        backup_event_id=head.id,
        backup_event_sequence=head.sequence,
        head_event_id=head.id,
        head_sequence=head.sequence,
        event_count=head.sequence,
        stream_digest="3" * 64,
        review=(),
        exclusions=exclusions,
    )
    value = CoreHistoryTransition(
        identity=current.identity,
        restore_id=str(uuid4()),
        intent_digest="4" * 64,
        departed_history_id=current.history_id,
        departed_generation=1,
        backup_history_id=current.history_id,
        backup_event_id=head.id,
        backup_event_sequence=head.sequence,
        history_id=str(uuid4()),
        cutover_iat=2_000_000_001,
        backup_digest="5" * 64,
        fingerprint_digest="6" * 64,
        tail_digest=retention.tail_digest,
        review_digest=retention.review_digest,
        exclusions_digest=retention.exclusions_digest,
        anchor_id=current.anchor_id,
        anchor_digest=current.anchor_digest,
    )
    return value, retention
