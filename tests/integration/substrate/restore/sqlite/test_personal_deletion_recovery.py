"""Restored cleanup receipts do not authorize fresh deletion of physical bytes."""

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.lifecycle.session_mutations import (
    reconcile_pending_content_deletions,
)
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.deletion import ConversationDeletionError
from branespace.kernel.domain.governance.identity import PrincipalScope
from tests.integration.substrate.restore.sqlite import test_personal_restore as restore
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.structured_content import create_managed_command


@unittest.skipUnless(os.name == "posix", "personal recovery currently requires POSIX custody")
class PersonalDeletionRecoveryTests(unittest.TestCase):
    capture = restore.SQLitePersonalRestoreTests.create
    prepare = restore.SQLitePersonalRestoreTests.prepare
    apply = restore.SQLitePersonalRestoreTests.apply

    def setUp(self):
        restore.SQLitePersonalRestoreTests.setUp(self)
        self.reopen()
        with self.storage.session() as session, session.transaction() as scope:
            self.profile = create_managed_command(session, scope)
            identity = session.local_identity.read()
            self.owner = PrincipalScope(identity.principal_id, identity.private_space_id)

    def reopen(self):
        self.storage = select_core_storage(self.home).conversation_storage()
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT,),
            storage_provider=self.storage,
        )
        self.queue = PendingInputs(self.home, execution=PersonalExecutionStorage(self.storage))

    def deferred_deletion(self):
        arguments = dict(command_origin="local.cli", authority_scope="test:deletion-restore")
        conversation = self.sessions.create_session(
            **arguments, idempotency_key=str(uuid4())
        ).session.session_id
        queued = self.queue.enqueue(
            session_id=conversation,
            input_id=str(uuid4()),
            mode="queue",
            command={
                "family": "ordinary",
                "submission": {
                    "preset_id": self.profile.preset_id,
                    "preset_revision": self.profile.preset_revision,
                    "goal": [{"type": "text", "text": "Synthetic discarded request"}],
                },
            },
        )
        self.queue.edit(
            session_id=conversation,
            input_id=queued.input_id,
            revision=queued.revision,
            action="remove",
        )
        self.sessions.archive_session(
            **arguments, session_id=conversation, idempotency_key=str(uuid4())
        )
        # Simulate interruption after the real deletion transaction committed,
        # before its independently retryable content cleanup runs.
        with patch(
            "branespace.app.services.agents.sessions.lifecycle.session_mutations."
            "reconcile_pending_content_deletions",
            return_value=1,
        ):
            result = self.sessions.delete_archived_session(
                **arguments, session_id=conversation, idempotency_key=str(uuid4())
            )
        self.assertTrue(result.content_cleanup_pending)
        with self.storage.session() as session, session.read_snapshot():
            (candidate,) = session.deletions.list_pending_content_deletions(
                session_id=conversation, principal_scope=self.owner
            )
        return candidate

    def restore(self):
        self.capture()
        self.apply(self.prepare())
        self.reopen()

    def retained(self):
        with self.storage.session() as session, session.read_snapshot():
            return tuple(
                tuple(row)
                for row in session._connection.execute(
                    "SELECT session_id, content_object_id, deletion_event_id, created_at "
                    "FROM conversation_agent_session_content_deletions ORDER BY session_id"
                )
            )

    def test_native_restore_does_not_resume_old_cleanup(self):
        old = self.deferred_deletion()
        retained = self.retained()
        self.restore()
        with patch.object(LocalObjectStore, "delete") as remove:
            self.assertEqual(
                reconcile_pending_content_deletions(
                    app_home=self.home, storage_provider=self.storage
                ),
                0,
            )
            remove.assert_not_called()
        self.assertEqual(self.retained(), retained)
        with self.storage.session() as session, session.transaction() as scope:
            self.assertIsNone(session.deletions.get_owned(old.session_id, self.owner))
            self.assertEqual(session.deletions.pending_cleanup_authorities(scope=scope), ())
            self.assertEqual(session.deletions.pending_cleanup_count(scope=scope), 0)

    def test_old_native_cleanup_guards_reject_replayed_candidates(self):
        old = self.deferred_deletion()
        self.restore()
        retained = self.retained()
        with self.storage.session() as session, session.transaction() as scope:
            with self.assertRaises(ConversationDeletionError):
                session.deletions.require_cleanup_candidate(
                    old.session_id, old.content_object_id, scope=scope
                )
            with self.assertRaises(ConversationDeletionError):
                session.deletions.finish_content_deletion(
                    session_id=old.session_id, content_object_id=old.content_object_id, scope=scope
                )
        self.assertEqual(self.retained(), retained)

    def test_fresh_cleanup_remains_available_beside_retained_old_rows(self):
        self.deferred_deletion()
        retained = self.retained()
        self.restore()
        fresh = self.deferred_deletion()
        with self.storage.session() as session, session.transaction() as scope:
            (authority,) = session.deletions.pending_cleanup_authorities(scope=scope, limit=1)
            self.assertEqual(authority.conversation_id, fresh.session_id)
            self.assertEqual(session.deletions.pending_cleanup_count(scope=scope), 1)
        self.assertEqual(
            reconcile_pending_content_deletions(app_home=self.home, storage_provider=self.storage),
            0,
        )
        self.assertEqual(self.retained(), retained)
