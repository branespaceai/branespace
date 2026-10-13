"""Native capture/publication and adversarial projection resurrection; no utility restore claim."""

import os
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionNotFound
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_private_conversation_in_transaction,
    get_private_conversation_in_transaction,
    list_private_conversations_in_transaction,
)
from branespace.app.services.agents.sessions.projections.private_history import (
    read_private_history_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.data_layer.postgresql.runtime.exclusions import (
    current_exclusions,
    publish_exclusions,
)
from branespace.data_layer.postgresql.runtime.retained import (
    capture_retained_tail,
)
from branespace.kernel.domain.agents.sessions.deletion import ConversationDeletionError
from branespace.kernel.domain.agents.sessions.session_turns import AGENT_SESSION_ARCHIVED_EVENT_TYPE
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.kernel.domain.substrate.storage import CoreRestoreRetention, CoreStorageUnavailable
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.integration.substrate.restore.native import fixture

NOW = datetime(2026, 10, 5, tzinfo=UTC)
_PRIVATE = "private-prompt-never-retained"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires explicitly supplied disposable PostgreSQL",
)
class RetainedExclusionTests(unittest.TestCase):
    def setUp(self):
        self.native = fixture.PostgreSQLRestoreFixture()
        self.native.addCleanup = self.addCleanup
        self.native.setUp()
        self.history = self.native.enroll()
        self.provider = self.native.provider(self.history, operator=True)
        self.namespace = self.native.bound_namespace(self.history)
        with self.provider.session() as session, session.transaction() as scope:
            self.owner = (
                registry_for_session(session)
                .provision(
                    ExternalIdentityKey("restore-test", "https://id.example", "owner"),
                    actor_id="local.node.operator",
                    scope=scope,
                )
                .principal_scope
            )
            self.deleted = self.create(session, scope, "deleted")
            self.kept = self.create(session, scope, "kept")
            self.old_unresolved = self.job(session, scope)
            self.old_completed = self.job(session, scope, completed=True)
            mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner,
                clock=lambda: NOW,
                conversation_id=self.deleted,
                title=None,
                archived=True,
                command_name=AGENT_SESSION_ARCHIVE_COMMAND,
                event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE,
                authority_scope="restore-test",
                idempotency_key="archive",
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )
        with self.provider.session() as session, session.read_snapshot():
            self.backup = session._connection.execute(
                "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
            # Test-only corruption material: preserve real original rows so an
            # adversarial resurrection can exercise the fence without claiming
            # this fixture performed a native pg_restore.
            self.saved = {
                name: session._connection.execute("SELECT * FROM " + name).fetchall()
                for name in (
                    "branes",
                    "relations",
                    "relation_participants",
                    "resource_ownerships",
                    "conversation_agent_sessions",
                )
            }
        with self.provider.session() as session, session.transaction() as scope:
            self.new_completed = self.job(session, scope, completed=True)
            session.events.append(
                event_type="test.unrelated.private",
                source="test",
                actor_id="local.node.operator",
                payload={"body": _PRIVATE},
            )
            delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner,
                clock=lambda: NOW,
                conversation_id=self.deleted,
                authority_scope="restore-test",
                idempotency_key="delete",
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )

    def create(self, session, scope, key):
        record, _ = create_private_conversation_in_transaction(
            session=session,
            transaction_scope=scope,
            principal_scope=self.owner,
            clock=lambda: NOW,
            authority_scope="restore-test",
            idempotency_key=key,
        )
        return record.conversation_id

    def job(self, session, scope, *, completed=False):
        runtime = RuntimeService(
            runtime=session.runtime,
            events=session.events,
            transactions=session.transactions,
        )
        job = runtime.create_job_in_current_transaction(
            scope=scope,
            job_type="test.restore",
            payload={"goal": _PRIVATE},
            actor_id="local.node.operator",
        )
        if completed:
            for state in ("running", "completed"):
                runtime.transition_job_in_current_transaction(
                    scope=scope, job_id=job.id, state=state, actor_id="local.node.operator"
                )
        return job.id

    def capture(self, *, backup_id=None):
        self.departed = self.namespace.drain()
        with (
            self.namespace.capture(expected_history=self.history, departed=self.departed) as lease,
            lease.snapshot() as snapshot,
        ):
            result = capture_retained_tail(
                snapshot,
                backup_history_id=self.history.history_id,
                backup_event_id=backup_id or self.backup["id"],
                backup_event_sequence=self.backup["sequence"],
            )
            count = snapshot._connection.execute("SELECT COUNT(*) AS total FROM events").fetchone()[
                "total"
            ]
            self.assertEqual(result.event_count, count)
            return result

    def transition(self, retention):
        return replace(
            self.native.transition(self.history, self.departed),
            backup_event_id=self.backup["id"],
            backup_event_sequence=self.backup["sequence"],
            tail_digest=retention.tail_digest,
            review_digest=retention.review_digest,
            exclusions_digest=retention.exclusions_digest,
        )

    def publish(self, retention):
        transition = self.transition(retention)
        with (
            self.namespace.restoration(
                expected_history=self.history, departed=self.departed
            ) as lease,
            lease.transaction() as (session, scope),
        ):
            current = lease.publish_history(transition, scope=scope)
            publish_exclusions(session, scope, transition=transition, retention=retention)
        self.provider = self.native.provider(current, operator=True)
        self.published_transition = transition
        return current

    def test_complete_prefix_digest_retains_only_newer_or_unresolved_work_without_bodies(self):
        retention = self.capture()
        identities = {item.record_id for item in retention.review}
        self.assertIn(self.old_unresolved, identities)
        self.assertIn(self.new_completed, identities)
        self.assertNotIn(self.old_completed, identities)
        self.assertNotIn(_PRIVATE.encode(), retention.to_bytes())
        self.assertEqual(CoreRestoreRetention.from_payload(retention.payload()), retention)
        self.assertEqual(len(retention.exclusions), 1)
        self.assertEqual(retention.exclusions[0].deletion.conversation_id, self.deleted)
        self.assertEqual(retention.exclusions[0].deletion.principal_id, self.owner.principal_id)
        self.assertEqual(retention.history, self.history)

    def test_absent_backup_branch_conservatively_retains_all_work(self):
        retention = self.capture(backup_id=str(uuid4()))
        self.assertIn(self.old_completed, {item.record_id for item in retention.review})

    def test_missing_canonical_deletion_projection_cannot_omit_an_exclusion(self):
        with self.provider.session() as session, session.transaction():
            session._connection.execute(
                "DELETE FROM private_conversation_deletions WHERE conversation_id=%s",
                (self.deleted,),
            )
        with self.assertRaises(CoreStorageUnavailable):
            self.capture()

    def test_record_bound_fails_closed_instead_of_truncating(self):
        with (
            patch("branespace.data_layer.postgresql.runtime.retained.MAX_RETAINED_RECORDS", 1),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.capture()

    def test_byte_bound_fails_closed_instead_of_truncating(self):
        with (
            patch("branespace.kernel.domain.substrate.storage.MAX_RETAINED_BYTES", 1),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.capture()

    def test_expired_snapshot_cannot_supply_a_retained_capture(self):
        self.departed = self.namespace.drain()
        with self.namespace.capture(expected_history=self.history, departed=self.departed) as lease:
            with lease.snapshot() as snapshot:
                pass
            with self.assertRaises(CoreStorageUnavailable):
                capture_retained_tail(
                    snapshot,
                    backup_history_id=self.history.history_id,
                    backup_event_id=self.backup["id"],
                    backup_event_sequence=self.backup["sequence"],
                )

    def test_another_history_carries_original_permanent_exclusion_provenance(self):
        first = self.capture()
        current = self.publish(first)
        self.namespace = self.native.bound_namespace(current)
        # Explicit native-owner settlement only; this fixture does not claim
        # external-anchor or utility restore qualification.
        self.namespace.finish_restoration(self.published_transition, current)
        self.history = current
        with self.provider.session() as session, session.read_snapshot():
            self.backup = session._connection.execute(
                "SELECT id,sequence FROM events ORDER BY sequence DESC LIMIT 1"
            ).fetchone()
        second = self.capture()
        self.assertEqual(second.exclusions, first.exclusions)
        self.assertNotEqual(second.history.history_id, first.history.history_id)
        newer = self.publish(second)
        with (
            self.native.provider(newer, operator=True).session() as session,
            session.read_snapshot(),
        ):
            self.assertEqual(
                current_exclusions(session._connection, session.transactions), first.exclusions
            )

    def test_history_and_exclusions_roll_back_together_then_exact_publication_succeeds(self):
        retention = self.capture()
        transition = self.transition(retention)
        with self.namespace.restoration(
            expected_history=self.history, departed=self.departed
        ) as lease:
            with (
                self.assertRaisesRegex(RuntimeError, "abort"),
                lease.transaction() as (session, scope),
            ):
                lease.publish_history(transition, scope=scope)
                publish_exclusions(session, scope, transition=transition, retention=retention)
                raise RuntimeError("abort")
            self.assertEqual(lease.inspect_history(), self.history)
            with lease.transaction() as (session, scope):
                current = lease.publish_history(transition, scope=scope)
                publish_exclusions(session, scope, transition=transition, retention=retention)
                publish_exclusions(session, scope, transition=transition, retention=retention)
        with (
            self.native.provider(current, operator=True).session() as session,
            session.read_snapshot(),
        ):
            self.assertEqual(
                current_exclusions(session._connection, session.transactions), retention.exclusions
            )

    def test_resurrected_original_projection_stays_hidden_before_receipts_and_objects(self):
        from psycopg import sql

        retention = self.capture()
        current = self.publish(retention)
        with self.provider.session() as session, session.transaction():
            for name, rows in self.saved.items():
                for row in rows:
                    session._connection.execute(
                        sql.SQL("INSERT INTO {} ({}) VALUES ({}) ON CONFLICT DO NOTHING").format(
                            sql.Identifier(name),
                            sql.SQL(",").join(map(sql.Identifier, row)),
                            sql.SQL(",").join(sql.Placeholder() for _ in row),
                        ),
                        tuple(row.values()),
                    )
        with self.provider.session() as session, session.transaction() as scope:
            self.assertIsNotNone(session.branes.get_brane(self.deleted))
            self.assertIsNone(session.ownership.get_owned(self.deleted, self.owner))
            self.assertIsNone(session.conversations.get_private_session(self.deleted, self.owner))
            self.assertIsNone(
                get_private_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=self.owner,
                    conversation_id=self.deleted,
                )
            )
            rows = list_private_conversations_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner,
                limit=1,
                include_archived=True,
            )
            self.assertEqual(tuple(row.conversation_id for row in rows), (self.kept,))
            self.assertIsNone(session.deletions.get_owned(self.deleted, self.owner))
            with self.assertRaises(AgentSessionNotFound):
                read_private_history_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=self.owner,
                    conversation_id=self.deleted,
                    store_id=current.identity.store_id,
                    history_id=current.history_id,
                    objects=object(),
                )
            with (
                patch.object(
                    type(session.idempotency),
                    "reserve",
                    side_effect=AssertionError("receipt was read"),
                ),
                self.assertRaises(AgentSessionNotFound),
            ):
                delete_owned_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=self.owner,
                    clock=lambda: NOW,
                    conversation_id=self.deleted,
                    authority_scope="restore-test",
                    idempotency_key="delete",
                    actor_id=self.owner.principal_id,
                    origin="managed.http",
                )

    def test_old_cleanup_is_not_reauthorized_and_missing_exclusion_index_denies(self):
        retention = self.capture()
        self.publish(retention)
        with self.provider.session() as session, session.transaction() as scope:
            self.assertEqual(session.deletions.pending_cleanup_authorities(scope=scope), ())
            with self.assertRaises(ConversationDeletionError):
                session.deletions.require_cleanup_candidate(self.deleted, "a" * 64, scope=scope)
            with self.assertRaises(ConversationDeletionError):
                session.deletions.finish_content_deletion(
                    session_id=self.deleted, content_object_id="a" * 64, scope=scope
                )
            session._connection.execute(
                "ALTER TABLE core_history_deletion_exclusions DISABLE TRIGGER "
                "core_history_deletion_exclusions_append_only"
            )
            session._connection.execute("DELETE FROM core_history_deletion_exclusions")
        with (
            self.provider.session() as session,
            session.transaction(),
            self.assertRaises(CoreStorageUnavailable),
        ):
            session.ownership.get_owned(self.kept, self.owner)
