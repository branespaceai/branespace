"""Real selected-session identity without an ID service or a second home lookup."""

import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import (
    initialize_selected_core,
    select_core_storage,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.projections.queries import list_sessions
from branespace.app.services.governance.identity.local import (
    initialize_local_identity_in_session,
    read_local_identity,
)
from branespace.bootstrap.storage.files import read_bindings
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.restore.native import fixture


def _clock():
    return datetime(2026, 10, 6, 12, tzinfo=UTC)


class _SelectedIdentityCases:
    def initialize(self):
        with self.storage.session() as session, session.transaction() as scope:
            return initialize_local_identity_in_session(session, scope=scope)

    def read(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.local_identity.read()

    def test_restart_reuses_exact_graph_without_managed_membership(self):
        identity = self.initialize()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            facts = session.events.list_events()
            self.assertEqual(require_personal_scope(session).principal_id, identity.principal_id)
            self.assertEqual(
                session._connection.execute(
                    "SELECT count(*) AS n FROM managed_memberships"
                ).fetchone()["n"],
                0,
            )
        self.assertEqual(self.initialize(), identity)
        self.assertEqual(self.read(), identity)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.events.list_events(), facts)

    def test_selected_conversation_uses_its_own_local_principal_not_home(self):
        identity = self.initialize()
        # This explicit app composition seam exercises a different selected
        # native store. The dummy home cannot supply a competing local identity.
        nonexistent_home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "unselected"
        with patch(
            "branespace.app.services.governance.identity.local.read_local_identity",
            side_effect=AssertionError("separate home lookup"),
        ):
            result = create_session(
                app_home=nonexistent_home,
                clock=_clock,
                authority_scope="selected-local-proof",
                idempotency_key="create",
                actor_id="local.node.operator",
                origin="local.http",
                storage_provider=self.storage,
            )
            listed = list_sessions(
                app_home=nonexistent_home,
                include_archived=False,
                normalized_limit=10,
                storage_provider=self.storage,
            )
        self.assertEqual(tuple(row.session_id for row in listed), (result.session.session_id,))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            principal = require_personal_scope(session)
            self.assertEqual(principal.principal_id, identity.principal_id)
            self.assertIsNotNone(session.ownership.get_owned(result.session.session_id, principal))
        self.assertFalse(nonexistent_home.exists())

    def test_metadata_mutations_and_deletion_reuse_selected_identity(self):
        from branespace.app.services.agents.sessions.lifecycle.command_support import (
            AGENT_SESSION_ARCHIVE_COMMAND,
            AGENT_SESSION_RENAME_COMMAND,
            AGENT_SESSION_RESTORE_COMMAND,
        )
        from branespace.app.services.agents.sessions.lifecycle.session_mutations import (
            _mutate_session_metadata,
            delete_archived_session,
        )
        from branespace.kernel.domain.agents.sessions.session_turns import (
            AGENT_SESSION_ARCHIVED_EVENT_TYPE,
            AGENT_SESSION_RENAMED_EVENT_TYPE,
            AGENT_SESSION_RESTORED_EVENT_TYPE,
        )

        self.initialize()
        common = dict(
            app_home=Path("/unused"),
            clock=_clock,
            authority_scope="selected-local-proof",
            actor_id="local.node.operator",
            origin="local.http",
            storage_provider=self.storage,
        )
        created = create_session(**common, idempotency_key="create-metadata")
        conversation = created.session.session_id
        actions = (
            (
                AGENT_SESSION_RENAME_COMMAND,
                AGENT_SESSION_RENAMED_EVENT_TYPE,
                "Personal title",
                None,
            ),
            (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_ARCHIVED_EVENT_TYPE, None, True),
            (AGENT_SESSION_RESTORE_COMMAND, AGENT_SESSION_RESTORED_EVENT_TYPE, None, False),
            (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_ARCHIVED_EVENT_TYPE, None, True),
        )
        with patch(
            "branespace.app.services.governance.identity.local.read_local_identity",
            side_effect=AssertionError("separate home lookup"),
        ):
            for index, (command, event, title, archived) in enumerate(actions):
                changed = _mutate_session_metadata(
                    **common,
                    session_id=conversation,
                    title=title,
                    archived=archived,
                    command_name=command,
                    event_type=event,
                    idempotency_key="metadata-" + str(index),
                )
                self.assertEqual(changed.session.title, "Personal title")
                self.assertEqual(changed.session.archived, bool(archived))
            self.assertFalse(
                delete_archived_session(**common, session_id=conversation, idempotency_key="delete")
            )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.conversations.get_private_session(
                    conversation, require_personal_scope(session)
                )
            )

    def test_missing_binding_cannot_regenerate_canonical_identity(self):
        self.initialize()
        with self.storage.session() as session, session.transaction():
            session._connection.execute("DELETE FROM local_identity_bindings")
        with self.assertRaises(LocalIdentityUnavailable):
            self.read()
        with self.assertRaises(LocalIdentityUnavailable):
            self.initialize()

    def test_invalid_graph_provenance_cannot_supply_personal_scope(self):
        identity = self.initialize()
        with self.storage.session() as session, session.transaction():
            session._connection.execute(
                "UPDATE branes SET source_event_id = "
                + self.placeholder
                + " WHERE id = "
                + self.placeholder,
                (identity.source_event_id, identity.principal_id),
            )
        with self.assertRaises(LocalIdentityUnavailable):
            self.read()
        with self.assertRaises(AgentSessionUnavailable):
            list_sessions(
                app_home=Path("/unused"),
                include_archived=False,
                normalized_limit=10,
                storage_provider=self.storage,
            )

    def test_foreign_identity_participant_is_refused_before_read_or_write(self):
        self.initialize()
        with self.storage.session() as one, self.storage.session() as other:
            one.local_identity = other.local_identity
            with self.assertRaises(TransactionScopeError), one.read_snapshot():
                self.fail("foreign participant was read")
            with self.assertRaises(TransactionScopeError), one.transaction():
                self.fail("foreign participant was written")


class SQLiteSelectedIdentityTests(_SelectedIdentityCases, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        initialize_selected_core(self.home)
        self.selected = select_core_storage(self.home)
        self.storage = self.selected.conversation_storage()

    def test_pinned_provider_refuses_another_initialized_store(self):
        other = self.home.parent / "other"
        initialize_selected_core(other)
        wrong = replace(self.storage, path=select_core_storage(other).conversation_storage().path)
        with self.assertRaises(ConversationStorageError), wrong.session(readonly=True):
            self.fail("foreign store was opened")


class PostgreSQLSelectedIdentityTests(_SelectedIdentityCases, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.storage = self.provider(operator=True)

    def test_managed_namespace_does_not_infer_a_personal_principal(self):
        self.assertIsNone(self.read())
        with self.assertRaises(AgentSessionUnavailable):
            create_session(
                app_home=Path("/unused"),
                clock=_clock,
                authority_scope="selected-local-proof",
                idempotency_key="create",
                actor_id="local.node.operator",
                origin="local.http",
                storage_provider=self.storage,
            )
        self.assertIsNone(self.read())
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.conversations.list_sessions(limit=10), ())

    def test_pinned_provider_refuses_foreign_store_identity(self):
        wrong = replace(self.storage, expected_store_id=str(uuid4()))
        with self.assertRaises(ConversationStorageError), wrong.session(readonly=True):
            self.fail("foreign store identity was opened")

    def test_populated_identity_survives_native_backup_replacement(self):
        from branespace.data_layer.postgresql.database.native_tools import (
            export_core,
            prepare_replacement,
        )
        from tests.integration.substrate.restore.native.native_tools_fixture import (
            DockerPostgreSQLTools,
        )

        identity = self.initialize()
        history = self.enroll()
        namespace = self.bound_namespace(history)
        departed = namespace.drain()
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "identity.dump"
        tools = DockerPostgreSQLTools(self.operator)
        with (
            namespace.capture(expected_history=history, departed=departed) as lease,
            lease.snapshot() as snapshot,
        ):
            archive = export_core(snapshot, tools, self.operator, path)
            self.assertIn(("local_identity_bindings", 1), archive.fingerprint.table_counts)
        transition = replace(
            self.transition(history, departed),
            backup_digest=archive.archive_digest,
            fingerprint_digest=archive.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, archive.archive_digest, archive.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), archive.fingerprint)
            with lease.transaction() as (_session, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        with self.provider(current).session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.local_identity.read(), identity)
            self.assertEqual(session.history.current(), current)


class StagedIdentityBootstrapTests(unittest.TestCase):
    def test_initialization_failure_before_binding_publication_rolls_back_and_resumes(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "personal"

        def fail_after_identity(session, *, scope):
            initialize_local_identity_in_session(session, scope=scope)
            raise LocalIdentityUnavailable("disposable prepublication failure")

        with (
            patch(
                "branespace.app.services.governance.identity.local.initialize_local_identity_in_session",
                side_effect=fail_after_identity,
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            initialize_selected_core(home)
        staged, current = read_bindings(home)
        self.assertIsNotNone(staged)
        self.assertIsNone(current)
        with self.assertRaises(CoreStorageUnavailable):
            select_core_storage(home)
        with (
            SQLiteConversationStorageProvider(home / staged.destination).session(
                readonly=True
            ) as session,
            session.read_snapshot(),
        ):
            self.assertIsNone(session.local_identity.read())
        initialize_selected_core(home)
        first = read_local_identity(home)
        self.assertIsNotNone(first)
        initialize_selected_core(home)
        self.assertEqual(read_local_identity(home), first)
