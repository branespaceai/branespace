from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.session_mutations import create_session
from branespace.app.services.agents.sessions.projections.queries import read_session_catalog
from branespace.app.services.governance.identity.local import read_local_identity
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.substrate.cli import LocalCliTestCase
from tools.repository.repository_paths import REPOSITORY_ROOT

_TOKEN = "disposable-personal-owner-authority"
_HEADERS = {"Authorization": f"Bearer {_TOKEN}"}


def _clock():
    return datetime(2026, 10, 5, 12, tzinfo=UTC)


class PersonalConversationOwnershipTests(LocalCliTestCase, LocalHttpTestCase):
    def setUp(self):
        self.home = self.new_root() / "personal"
        self.init_cli_home(self.home)
        self.provider = SQLiteConversationStorageProvider(database_path(self.home))

    def _new_client(self):
        return self.client(
            create_server_app(
                app_home=self.home, plugin_source_roots=(REPOSITORY_ROOT / "plugins",)
            )
        )

    def test_real_cli_init_http_creation_and_reload_preserve_private_owner_and_local_actor(self):
        identity = read_local_identity(self.home)
        with (
            patch("socket.socket.connect", side_effect=AssertionError("unexpected network")),
            patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value=_TOKEN,
            ),
        ):
            client = self._new_client()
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
            client = self._new_client()
            listed = client.get("/api/v1/agent-sessions", headers=_HEADERS)
            self.assertEqual(listed.status_code, 200, listed.text)
            self.assertIn(conversation_id, listed.text)
            reopened = client.get(f"/api/v1/agent-sessions/{conversation_id}", headers=_HEADERS)
            self.assertEqual(reopened.status_code, 200, reopened.text)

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
