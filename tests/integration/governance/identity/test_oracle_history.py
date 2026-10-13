"""Native canonical history and retained exclusions; no physical restore claim."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.agents.sessions.deletion import (
    ConversationDeletion,
    PermanentDeletionExclusion,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityDenied,
)
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CoreAnchorEnrollment,
    CoreHistoryAdmission,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.managed_identity import require_membership_history
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED, oracledb
from tests.support.substrate.oracle_identity import (
    anchor,
    initialize_fixture,
    own_resource,
    transition,
)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleHistoryTests(unittest.TestCase):
    def setUp(self):
        self.native = initialize_fixture(self)

    def test_initial_identity_is_exact_idempotent_and_read_only(self):
        from branespace.data_layer.oracle.runtime.identity import publish_initial_identity

        expected = CoreHistoryAdmission(self.native.identity, self.native.identity.history_id)
        with self.native.session() as session:
            head = session.events.head_sequence()
            self.assertEqual(session.history.require_current(None), expected)
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            self.assertEqual(
                publish_initial_identity(
                    session.connection, session.transactions, self.native.identity, scope=scope
                ),
                self.native.identity,
            )
            for field in ("store_id", "history_id", "initialization_id"):
                with self.subTest(field=field), self.assertRaises(CoreStorageUnavailable):
                    publish_initial_identity(
                        session.connection,
                        session.transactions,
                        replace(self.native.identity, **{field: str(uuid4())}),
                        scope=scope,
                    )
            self.assertEqual(session.events.head_sequence(), head)

    def test_canonical_store_graph_cannot_be_replaced_by_a_projection(self):
        with self.native.session(owner=True) as session, session.transactions.transaction():
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE branes SET brane_type='incorrect' WHERE id=:store_id",
                    {"store_id": self.native.identity.store_id},
                )
            with self.assertRaises(CoreStorageUnavailable):
                session.history.current()

    def test_anchor_enrollment_requires_exact_history_pin_and_cannot_change(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            initial = session.history.current(scope=scope)
            enrolled = anchor(session, scope)
            head = session.events.head_sequence()
            enrollment = CoreAnchorEnrollment(
                enrolled.identity, enrolled.anchor_id, enrolled.anchor_digest
            )
            self.assertEqual(
                session.history_operator.enroll_anchor(enrollment, scope=scope), enrolled
            )
            with self.assertRaises(CoreStorageUnavailable):
                session.history_operator.enroll_anchor(
                    replace(enrollment, anchor_digest="f" * 64), scope=scope
                )
            self.assertEqual(session.events.head_sequence(), head)
        with self.native.session() as session:
            for wrong in (None, initial):
                with self.assertRaises(CoreStorageUnavailable):
                    session.history.require_current(wrong)
            self.assertEqual(session.history.require_current(enrolled), enrolled)

    def test_history_transition_reopens_and_exact_republication_adds_nothing(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
            head = session.events.head_sequence()
            self.assertEqual(session.history_operator.publish(value, scope=scope), restored)
            with self.assertRaises(CoreStorageUnavailable):
                session.history_operator.publish(
                    replace(value, intent_digest="f" * 64), scope=scope
                )
            self.assertEqual(session.events.head_sequence(), head)
        with self.native.session() as session:
            self.assertEqual(session.history.require_current(restored), restored)

    def test_historical_intervals_cannot_cross_a_history_transition(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
            later = session.events.append(
                event_type="test.after.restore", source="test", actor_id=None, payload={}
            )
            session.history.require_fact_history(
                value.backup_history_id, value.backup_event_sequence, scope=scope
            )
            session.history.require_fact_history(
                restored.history_id,
                restored.transition_sequence,
                scope=scope,
                last_sequence=later.sequence,
            )
            for history_id, start, end in (
                (value.backup_history_id, value.backup_event_sequence, later.sequence),
                (value.backup_history_id, later.sequence, later.sequence),
                (restored.history_id, value.backup_event_sequence, value.backup_event_sequence),
                (restored.history_id, True, later.sequence),
                (restored.history_id, later.sequence + 1, later.sequence + 1),
            ):
                with self.subTest(start=start, end=end), self.assertRaises(CoreStorageUnavailable):
                    session.history.require_fact_history(
                        history_id, start, scope=scope, last_sequence=end
                    )

    def test_history_event_without_its_receipt_graph_fails_closed(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            session.events.append(
                event_type=CORE_HISTORY_TRANSITION_EVENT,
                source="kernel.storage",
                actor_id="local.node.operator",
                payload=value.to_payload(),
            )
            with self.assertRaises(CoreStorageUnavailable):
                session.history.current(scope=scope)

    def test_outer_savepoint_removes_graph_after_nested_relation_write(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            before = session.history.current(scope=scope)
            head = session.events.head_sequence()
            with (
                patch.object(
                    session.history_operator,
                    "_inspect",
                    side_effect=[before, RuntimeError("post-write fault")],
                ),
                self.assertRaisesRegex(RuntimeError, "post-write fault"),
            ):
                session.history_operator.publish(value, scope=scope)
            self.assertEqual(session.events.head_sequence(), head)
            self.assertIsNone(session.branes.get_brane(value.history_id))
            self.assertEqual(session.history.current(scope=scope), before)
            restored = session.history_operator.publish(value, scope=scope)
        with self.native.session() as session:
            self.assertEqual(session.history.current(), restored)

    def test_lost_commit_ack_preserves_history_without_automatic_replay(self):
        with (
            self.native.session(owner=True, lost="commit") as session,
            self.assertRaises(TransactionCommitOutcomeUnknownError),
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
        with self.native.session() as session:
            self.assertEqual(session.history.current(), restored)

    def test_history_reader_rejects_foreign_and_stale_scopes(self):
        with self.native.session() as first, self.native.session() as second:
            with (
                first.transactions.transaction() as scope,
                self.assertRaises(TransactionScopeError),
            ):
                second.history.current(scope=scope)
            with self.assertRaises(TransactionScopeError):
                first.history.current(scope=scope)

    def test_identity_and_history_receipts_are_database_immutable(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            enrolled = anchor(session, scope)
            for table in ("core_storage_identity", "core_storage_history_receipts"):
                for statement in (
                    f"DELETE FROM {table}",
                    f"UPDATE {table} SET source_event_id=source_event_id",
                ):
                    with (
                        self.subTest(table=table),
                        session.connection.cursor() as cursor,
                        self.assertRaises(oracledb.DatabaseError),
                    ):
                        cursor.execute(statement)
            self.assertEqual(session.history.current(scope=scope), enrolled)

    def test_old_membership_and_noop_activation_do_not_renew_restored_authority(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            key = ExternalIdentityKey("team", "https://id.example.test", "person")
            membership = session.membership_service.provision(key, actor_id="operator", scope=scope)
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
            unchanged = session.membership_service.set_state(
                key, state="active", expected_revision=1, actor_id="operator", scope=scope
            )
            self.assertEqual(unchanged, membership)
            with self.assertRaises(ManagedIdentityDenied):
                require_membership_history(
                    unchanged, session.events.get_event(unchanged.source_event_id), restored
                )
            revoked = session.membership_service.set_state(
                key, state="revoked", expected_revision=1, actor_id="operator", scope=scope
            )
            fresh = session.membership_service.set_state(
                key,
                state="active",
                expected_revision=revoked.revision,
                actor_id="operator",
                scope=scope,
            )
            require_membership_history(
                fresh, session.events.get_event(fresh.source_event_id), restored
            )

    def test_restored_exclusion_blocks_a_still_present_private_projection(self):
        from branespace.data_layer.oracle.runtime.exclusions import (
            current_exclusions,
            publish_exclusions,
        )

        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            key = ExternalIdentityKey("team", "https://id.example.test", "owner")
            member = session.membership_service.provision(key, actor_id="operator", scope=scope)
            owned = own_resource(session, scope, member.principal_scope)
            resource = session.branes.get_brane(owned.resource_id)
            old = anchor(session, scope)
            # Simulate an already verified retained deletion from a departed tail.
            # The current backup still contains the resource and its ownership.
            excluded = PermanentDeletionExclusion(
                old.history_id,
                ConversationDeletion(
                    owned.resource_id,
                    owned.principal_id,
                    owned.private_space_id,
                    resource.source_event_id,
                    owned.ownership_relation_id,
                    owned.source_event_id,
                    str(uuid4()),
                    1,
                    "managed.http",
                ),
                session.events.head_sequence() + 1,
                "8" * 64,
            )
            value, retention = transition(session, scope, exclusions=(excluded,))
            session.history_operator.publish(value, scope=scope)
            with self.assertRaises(CoreStorageUnavailable):
                session.ownership.get_owned(owned.resource_id, member.principal_scope)
            publish_exclusions(session, scope, transition=value, retention=retention)
            head = session.events.head_sequence()
            publish_exclusions(session, scope, transition=value, retention=retention)
            self.assertEqual(session.events.head_sequence(), head)
            self.assertEqual(
                current_exclusions(session.connection, session.transactions), (excluded,)
            )
        with self.native.session() as session:
            self.assertIsNotNone(session.branes.get_brane(owned.resource_id))
            self.assertIsNone(
                session.ownership.get_owned(owned.resource_id, member.principal_scope)
            )

    def test_unaccounted_exclusion_projection_denies_resource_reads(self):
        with (
            self.native.session(owner=True) as session,
            session.transactions.transaction() as scope,
        ):
            value, _ = transition(session, scope)
            restored = session.history_operator.publish(value, scope=scope)
            with session.connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO core_history_deletion_exclusions "
                    "(history_id, conversation_id, source_event_id, payload_digest) "
                    "VALUES (:history_id, :conversation_id, :source_event_id, :digest)",
                    {
                        "history_id": restored.history_id,
                        "conversation_id": str(uuid4()),
                        "source_event_id": restored.transition_event_id,
                        "digest": "0" * 64,
                    },
                )
            with self.assertRaises(CoreStorageUnavailable):
                session.ownership.get_owned(
                    str(uuid4()), PrincipalScope(str(uuid4()), str(uuid4()))
                )
