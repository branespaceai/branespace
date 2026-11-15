from __future__ import annotations

import tempfile
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionNotFound,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.lifecycle.storage import create_conversation
from branespace.app.services.agents.sessions.projections.queries import read_session_catalog
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable, PrincipalScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from tests.support.substrate.cli import LocalCliTestCase
from tools.repository.repository_paths import REPOSITORY_ROOT

_TOKEN = "disposable-personal-owner-authority"
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


def _clock():
    return datetime(2026, 10, 5, 12, tzinfo=UTC)


class PersonalConversationOwnershipTests(LocalCliTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "personal"
        self.assertEqual(self.run_cli(["init", "--home", str(self.home)])[0], 0)
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))

    def test_real_cli_init_http_creation_and_reload_preserve_private_owner_and_local_actor(self):
        identity = read_local_identity(self.home)
        with (
            patch("socket.socket.connect", side_effect=AssertionError("unexpected network")),
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value=_TOKEN,
            ),
        ):
            client = TestClient(
                create_server_app(
                    app_home=self.home,
                    plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                )
            )
            response = client.post(
                "/api/v1/agent-sessions",
                headers={**_HEADERS, "Idempotency-Key": "personal-create"},
                json={},
            )
            self.assertEqual(response.status_code, 201, response.text)
            conversation_id = response.json()["session"]["session_id"]
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                owner = session.ownership.get_owned(
                    conversation_id,
                    PrincipalScope(identity.principal_id, identity.private_space_id),
                )
                self.assertIsNotNone(owner)
                brane = session.branes.get_brane(conversation_id)
                self.assertEqual(
                    session.events.get_event(brane.source_event_id).actor_id, "local.node.operator"
                )
            client = TestClient(
                create_server_app(
                    app_home=self.home,
                    plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
                )
            )
            listed = client.get("/api/v1/agent-sessions", headers=_HEADERS)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertIn(conversation_id, listed.text)
            reopened = client.get(f"/api/v1/agent-sessions/{conversation_id}", headers=_HEADERS)
            self.assertEqual(reopened.status_code, 200, reopened.text)

    def test_personal_list_and_parent_read_have_no_unowned_fallback(self):
        legacy, _ = create_conversation(
            provider=self.provider,
            clock=_clock,
            authority_scope="old-unowned-proof",
            idempotency_key="unowned",
            actor_id="local.node.operator",
            origin="local.http",
        )
        service = AgentSessionService(
            app_home=self.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        self.assertEqual(service.list_sessions(), ())
        with self.assertRaises(AgentSessionNotFound):
            service.get_session(session_id=legacy.conversation_id)

    def test_read_of_schema_only_home_does_not_create_an_identity(self):
        other = ensure_home(self.home.parent / "schema-only")
        initialize_database(other)
        service = AgentSessionService(
            app_home=other, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
        )
        with self.assertRaises(AgentSessionUnavailable):
            service.list_sessions()
        with self.assertRaises(LocalIdentityUnavailable):
            read_local_identity(other)
        with closing(connect_database(database_path(other))) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM events").fetchone()[0], 0)

    def test_explicit_falsy_provider_is_used_and_never_falls_back_to_home(self):
        class FalsyProvider:
            calls = 0

            def __bool__(self):
                return False

            def session(self, *, readonly=False):
                self.calls += 1
                raise ConversationStorageError("selected provider is unavailable")

        provider = FalsyProvider()
        with self.assertRaises(AgentSessionUnavailable):
            self._create(provider)
        with self.assertRaises(AgentSessionUnavailable):
            read_session_catalog(
                app_home=self.home,
                normalized_limit=10,
                include_archived=False,
                storage_provider=provider,
            )
        self.assertEqual(provider.calls, 2)
        with self.provider.session(readonly=True) as session:
            self.assertEqual(session.conversations.list_sessions(limit=10), ())

    def test_unknown_rollback_remains_unknown_at_personal_command_boundary(self):
        selected = self.provider

        class UncertainProvider:
            @contextmanager
            def session(self, *, readonly=False):
                # Inject the adapter's explicit uncertainty at its transaction boundary.
                with (
                    selected.session(readonly=readonly) as session,
                    patch.object(
                        session.transactions,
                        "transaction",
                        side_effect=TransactionRollbackOutcomeUnknownError,
                    ),
                ):
                    yield session

        with self.assertRaises(AgentSessionOutcomeUnknown):
            self._create(UncertainProvider())

    def _create(self, provider):
        return create_session(
            app_home=self.home,
            clock=_clock,
            authority_scope="personal-proof",
            idempotency_key="create",
            actor_id="local.node.operator",
            origin="local.http",
            storage_provider=provider,
        )
