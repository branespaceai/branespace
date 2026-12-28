"""Private deletion through real selected stores, lifecycle owners and object custody."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_deletions import (
    delete_owned_conversation_in_transaction,
    reconcile_owned_content_deletions_in_transaction,
    reconcile_service_content_deletions,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import (
    mutate_owned_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
)
from tests.integration.agents.runs.lifecycle import test_managed_completion as completion
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as admission
from tests.integration.substrate.persistence.test_direct_turn_storage import DirectTurnContract


class PrivateDeletionContract:
    accept = completion.ManagedCompletionContract.accept
    known_result = completion.ManagedCompletionContract.known_result
    finish = completion.ManagedCompletionContract.finish
    finish_in = completion.ManagedCompletionContract.finish_in

    def setUp(self):
        admission.ManagedTurnAdmissionContract.setUp(self)
        self.owner = self.authority.principal_scope
        self.accepted = self.accept()
        self.turn = self.finish(self.accepted, self.known_result(self.accepted))
        self.objects = LocalObjectStore(root=self.home / "objects")
        with self.provider.session() as session, session.transaction() as scope:
            self.other = (
                registry_for_session(session)
                .provision(
                    ExternalIdentityKey(self.key.context_id, self.key.issuer, "bob"),
                    actor_id="local.node.operator",
                    scope=scope,
                )
                .principal_scope
            )
        self.archive()

    def archive(self, archived=True, key="archive"):
        with self.provider.session() as session, session.transaction() as scope:
            mutate_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner,
                clock=lambda: admission.NOW,
                conversation_id=self.conversation,
                title=None,
                archived=archived,
                command_name=AGENT_SESSION_ARCHIVE_COMMAND
                if archived
                else AGENT_SESSION_RESTORE_COMMAND,
                event_type=AGENT_SESSION_ARCHIVED_EVENT_TYPE
                if archived
                else AGENT_SESSION_RESTORED_EVENT_TYPE,
                authority_scope="delete-proof",
                idempotency_key=key,
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )

    def delete(self, owner=None, key="delete"):
        with self.provider.session() as session, session.transaction() as scope:
            return delete_owned_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner if owner is None else owner,
                clock=lambda: admission.NOW,
                conversation_id=self.conversation,
                authority_scope="delete-proof",
                idempotency_key=key,
                actor_id=self.owner.principal_id,
                origin="managed.http",
            )

    def cleanup(self, owner=None):
        with self.provider.session() as session, session.transaction() as scope:
            return reconcile_owned_content_deletions_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.owner if owner is None else owner,
                conversation_id=self.conversation,
                objects=self.objects,
            )

    def execute(self, sql, values=()):
        if hasattr(self.provider, "destination"):
            sql = sql.replace("?", "%s")
        with self.provider.session() as session, session.transaction():
            session._connection.execute(sql, values)

    def test_cleanup_interruption_is_durable_and_duplicate_resumes(self):
        self.delete()
        with patch.object(self.objects, "delete", side_effect=OSError("synthetic busy")):
            self.assertEqual(self.cleanup(), 2)
        self.assertTrue(self.delete().content_cleanup_pending)
        self.assertEqual(self.cleanup(), 0)
        self.assertEqual(self.cleanup(), 0)

    def test_lost_commit_acknowledgement_never_reclassifies_delete(self):
        provider = self.provider

        class LostAcknowledgement:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as session:
                    yield session
                raise TransactionCommitOutcomeUnknownError("synthetic acknowledgement loss")

        self.provider = LostAcknowledgement()
        with self.assertRaises(TransactionCommitOutcomeUnknownError):
            self.delete()
        self.provider = provider
        self.assertTrue(self.delete().duplicate)

    graph = DirectTurnContract.graph
    seed_intake = DirectTurnContract.seed_intake

    def test_active_or_missing_routing_projection_cannot_hide_work(self):
        from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict

        with self.provider.session() as session, session.transaction() as scope:
            digest = self.seed_intake(
                session, scope, self.conversation, "routing", projection=False
            )
            with self.assertRaises(RoutingAttemptConflict):
                session.routing_attempts.by_request(digest)
        with self.assertRaises(AgentSessionBusy):
            self.delete()

    def test_pending_input_owner_projection_substitution_cannot_remove_foreign_graph(self):
        with self.provider.session() as session, session.transaction() as scope:
            self.seed_intake(session, scope, self.conversation, "pending")
        self.execute(
            "UPDATE conversation_pending_inputs SET session_id = ?", (self.other.private_space_id,)
        )
        with self.assertRaises(AgentSessionBusy):
            self.delete()

    def test_service_restart_cleanup_has_budget_and_survives_membership_revocation(self):
        self.delete()
        with self.provider.session() as session, session.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        result = reconcile_service_content_deletions(
            provider=self.provider, namespace=self.handle, objects=self.objects, limit=1
        )
        self.assertEqual((result.completed, result.pending), (1, 1))
        result = reconcile_service_content_deletions(
            provider=self.provider, namespace=self.handle, objects=self.objects, limit=1
        )
        self.assertEqual((result.completed, result.pending), (1, 0))


class SQLitePrivateDeletionTests(PrivateDeletionContract, unittest.TestCase):
    prepare_storage = admission.SQLiteManagedTurnAdmissionTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLPrivateDeletionTests(PrivateDeletionContract, unittest.TestCase):
    prepare_storage = admission.PostgreSQLManagedTurnAdmissionTests.prepare_storage


class LocalDeletionOutcomeTests(unittest.TestCase):
    def test_confirmed_deletion_survives_unknown_cleanup_acknowledgement(self):
        import tempfile
        from pathlib import Path

        from branespace.app.services.agents.sessions.contracts.errors import (
            AgentSessionOutcomeUnknown,
        )
        from tests.support.agents.runs.session_service import configured_service

        directory = self.enterContext(tempfile.TemporaryDirectory())
        service, _, _ = configured_service(Path(directory))
        self.addCleanup(service.close)
        arguments = dict(command_origin="local.http", authority_scope="local-delete")
        conversation = service.create_session(
            **arguments, idempotency_key="create"
        ).session.session_id
        service.archive_session(session_id=conversation, **arguments, idempotency_key="archive")
        with patch(
            "branespace.app.services.agents.sessions.lifecycle.session_mutations.reconcile_pending_content_deletions",
            side_effect=AgentSessionOutcomeUnknown,
        ):
            result = service.delete_archived_session(
                session_id=conversation, **arguments, idempotency_key="delete"
            )
        self.assertFalse(result.duplicate)
        self.assertTrue(result.content_cleanup_pending)
        self.assertTrue(
            service.delete_archived_session(
                session_id=conversation, **arguments, idempotency_key="delete"
            ).duplicate
        )
