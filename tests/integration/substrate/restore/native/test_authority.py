"""Native history transition plus real HTTP/JWT and explicit captain reconfirmation.

The fixture's native repair admission reopens its isolated namespace. This is
authority conformance, not the external-anchor/archive restoration rehearsal.
"""

import hashlib
import json
import secrets
import tempfile
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.services.agents.runs.managed.application import ManagedExecutionApplication
from branespace.app.services.agents.runs.managed.turns import (
    ManagedTurnUnavailable,
    node_registry,
    require_model_authority,
)
from branespace.app.services.governance.identity.managed import (
    run_managed_identity_in_transaction,
)
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    ExternalIdentityKey,
    ManagedIdentityDenied,
    NodeAuthorityScope,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.storage import (
    CORE_HISTORY_TRANSITION_EVENT,
    CoreStorageUnavailable,
)
from branespace.kernel.ports.governance.managed_access import MANAGED_EXECUTION_CONTRACT
from branespace.kernel.ports.governance.permissions import ScopedPermissionGrantReadError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.managed import create_managed_asgi_app
from branespace.surfaces.http.features.governance.managed_access.contracts import (
    MANAGED_CONVERSATION_CONTRACT,
)
from tests.integration.governance.managed_access.issuer_fixture import ProtocolIssuer
from tests.integration.substrate.restore.native import fixture
from tests.support.agents.runs.bindings import prepared_binding


class RestoredAuthorityTests(fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.issuer = ProtocolIssuer()
        self.addCleanup(self.issuer.close)
        self.key = ExternalIdentityKey("work", self.issuer.url, "alice")
        self.facts = prepared_binding().facts
        self.history = self.enroll()
        self.current_namespace = self.bound_namespace(self.history)
        self.captain = self.current_namespace.operator_admission()
        self.addCleanup(self.captain.close)
        with self.writer() as (session, scope):
            self.member = self.identity_command(session, scope, "provision")
            self.grant(session, scope)
            self.raw = secrets.token_urlsafe(32)
            self.credential_id = str(uuid4())
            self.old_node = node_registry(session).enroll(
                self.node_scope(),
                credential_id=self.credential_id,
                verifier_digest=hashlib.sha256(self.raw.encode()).hexdigest(),
                actor_id="local.node.operator",
                scope=scope,
            )
        self.cutoff = int(time.time()) - 2

    @contextmanager
    def writer(self):
        with (
            self.provider(self.history, operator=True).session() as session,
            self.captain.admission(session),
            session.transactions.transaction() as scope,
        ):
            self.captain.validate_transaction(session, scope)
            yield session, scope

    def identity_command(self, session, scope, action, revision=None):
        return run_managed_identity_in_transaction(
            session=session,
            transaction_scope=scope,
            key=self.key,
            action=action,
            actor_id="local.node.operator",
            command_origin="local.cli",
            expected_revision=revision,
        )

    def model_key(self):
        return dict(
            caller_plugin_id=self.facts.agent_provider_plugin_id,
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=self.facts.model_authority_scope.schema_id,
            authority_scope_digest=self.facts.model_authority_scope.digest,
        )

    def grant(self, session, scope, *, revoke=False):
        service = ScopedPermissionGrantService(
            grants=session.scoped_permissions,
            events=session.events,
            transactions=session.transactions,
        )
        if revoke:
            return service.revoke_in_current_transaction(
                scope=scope, **self.model_key(), actor_id="local.node.operator"
            )
        return service.grant_in_current_transaction(
            scope=scope,
            **self.model_key(),
            authority_scope=self.facts.model_authority_scope.payload,
            actor_id="local.node.operator",
        )

    def node_scope(self):
        return NodeAuthorityScope(
            self.identity.store_id, self.history.history_id, "work", self.member.principal_scope
        )

    def restore(self):
        self.captain.close()
        departed = self.current_namespace.drain()
        transition = replace(self.transition(self.history, departed), cutover_iat=self.cutoff)
        with (
            self.current_namespace.restoration(
                expected_history=self.history, departed=departed
            ) as lease,
            lease.transaction() as (_session, scope),
        ):
            self.history = lease.publish_history(transition, scope=scope)
        self.current_namespace = self.bound_namespace(self.history)
        with self.current_namespace.maintenance(repair=True):
            pass
        self.captain = self.current_namespace.operator_admission()
        self.addCleanup(self.captain.close)

    def reconfirm_member(self):
        with self.writer() as (session, scope):
            current = session.managed_identities.get_binding(self.key)
            revoked = self.identity_command(session, scope, "revoke", current.revision)
        with self.writer() as (session, scope):
            self.member = self.identity_command(session, scope, "activate", revoked.revision)

    def mount(self):
        handle = self.current_namespace.start_service()
        self.addCleanup(handle.close)
        self.captain.close()
        self.captain = self.current_namespace.operator_admission()
        self.addCleanup(self.captain.close)
        config = OidcClientConfiguration(
            context_id="work",
            issuer=self.issuer.url,
            discovery_url=self.issuer.url + "/.well-known/openid-configuration",
            client_id=self.issuer.client_id,
            redirect_uri="http://127.0.0.1:31337/callback",
            signing_algorithm="ES256",
            resource=self.issuer.resource,
            allow_insecure_loopback=True,
        )
        app = create_managed_asgi_app(
            endpoint=ManagedConversationApplication(
                storage=self.provider(self.history),
                namespace=handle,
                authentication=ManagedAccessTokenVerifier(config),
            ),
            execution_endpoint=ManagedExecutionApplication(
                home=Path("/unused"),
                storage=self.provider(self.history),
                namespace=handle,
                service_origin="http://127.0.0.1",
                contracts=None,
            ),
            public_origin="http://127.0.0.1",
            allow_insecure_loopback=True,
        )
        self.client = TestClient(app, base_url="http://127.0.0.1")
        self.addCleanup(self.client.close)

    def profile(self, issued_at):
        return self.client.get(
            "/api/managed/v1/profile",
            headers={
                "Authorization": "Bearer "
                + self.issuer.access_token(
                    changes={"sub": "alice", "iat": issued_at, "exp": issued_at + 300}
                ),
                "Branespace-Contract": MANAGED_CONVERSATION_CONTRACT,
                "Branespace-Store": self.identity.store_id,
                "Branespace-History": self.history.history_id,
            },
        )

    def test_http_cutoff_and_canonical_reconfirmation_are_independent(self):
        original = self.member
        self.restore()
        self.mount()
        self.assertEqual(self.profile(self.cutoff + 1).json(), {"detail": "membership_required"})
        with self.writer() as (session, scope):
            before = len(session.events.list_events())
            self.identity_command(session, scope, "provision")
            self.identity_command(session, scope, "activate", original.revision)
            self.assertEqual(len(session.events.list_events()), before)
        self.assertEqual(self.profile(self.cutoff + 1).json(), {"detail": "membership_required"})
        self.reconfirm_member()
        self.assertEqual(self.member.principal_scope, original.principal_scope)
        self.assertEqual(self.member.binding_event_id, original.binding_event_id)
        for issued_at in (self.cutoff - 1, self.cutoff):
            self.assertEqual(self.profile(issued_at).json(), {"detail": "authentication_required"})
        response = self.profile(self.cutoff + 1)
        self.assertEqual(response.status_code, 200, response.text)
        with self.writer() as (session, scope):
            self.identity_command(session, scope, "revoke", self.member.revision)
        self.assertEqual(self.profile(self.cutoff + 1).json(), {"detail": "membership_required"})

    def test_active_model_grant_noop_is_not_reconfirmation_and_rollback_cannot_renew(self):
        self.restore()
        with self.writer() as (session, scope):
            before = len(session.events.list_events())
            self.grant(session, scope)
            self.assertEqual(len(session.events.list_events()), before)
            with self.assertRaises(ManagedTurnUnavailable):
                require_model_authority(session, self.facts, scope=scope)
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.writer() as (session, scope):
            self.grant(session, scope, revoke=True)
            self.grant(session, scope)
            require_model_authority(session, self.facts, scope=scope)
            raise RuntimeError("rollback")
        with self.writer() as (session, scope):
            with self.assertRaises(ManagedTurnUnavailable):
                require_model_authority(session, self.facts, scope=scope)
            self.grant(session, scope, revoke=True)
        with self.writer() as (session, scope):
            self.grant(session, scope)
            require_model_authority(session, self.facts, scope=scope)
        with self.writer() as (session, scope):
            self.grant(session, scope, revoke=True)
            with self.assertRaises(ManagedTurnUnavailable):
                require_model_authority(session, self.facts, scope=scope)

    def test_nodes_require_reconfirmed_member_and_new_history_enrollment(self):
        self.restore()
        with (
            self.writer() as (session, scope),
            self.assertRaises((ManagedIdentityDenied, EnrolledNodeDenied)),
        ):
            session.enrolled_nodes.require_membership(self.node_scope(), scope=scope)
        self.reconfirm_member()
        with self.writer() as (session, scope):
            session.enrolled_nodes.require_membership(self.node_scope(), scope=scope)
            with self.assertRaises(EnrolledNodeDenied):
                node_registry(session).authenticate_new_work(
                    self.old_node.node_id,
                    authority_scope=self.old_node.authority_scope,
                    credential_id=self.credential_id,
                    presented_digest=hashlib.sha256(self.raw.encode()).hexdigest(),
                    expected_revision=self.old_node.revision,
                    scope=scope,
                )
            with self.assertRaises(EnrolledNodeDenied):
                node_registry(session).rotate(
                    self.old_node.node_id,
                    credential_id=str(uuid4()),
                    verifier_digest="f" * 64,
                    expected_revision=self.old_node.revision,
                    actor_id="local.node.operator",
                    scope=scope,
                )
            fresh = node_registry(session).enroll(
                self.node_scope(),
                credential_id=str(uuid4()),
                verifier_digest="d" * 64,
                actor_id="local.node.operator",
                scope=scope,
            )
            self.assertNotEqual(fresh.node_id, self.old_node.node_id)
        self.mount()
        response = self.client.post(
            "/api/managed/v1/execution/node/proof",
            headers={
                "Authorization": f"Bearer bn1.{self.credential_id}.{self.raw}",
                "Branespace-Contract": MANAGED_EXECUTION_CONTRACT,
                "Branespace-Store": self.identity.store_id,
                "Branespace-History": self.history.history_id,
            },
            json={
                "node_id": self.old_node.node_id,
                "node_revision": self.old_node.revision,
                "challenge": str(uuid4()),
            },
        )
        self.assertEqual(response.json(), {"detail": "authentication_required"})

    def test_second_restore_does_not_reuse_first_reconfirmation(self):
        self.restore()
        self.reconfirm_member()
        with self.writer() as (session, scope):
            self.grant(session, scope, revoke=True)
            self.grant(session, scope)
            require_model_authority(session, self.facts, scope=scope)
            session.enrolled_nodes.require_membership(self.node_scope(), scope=scope)
        reconfirmed = self.member
        self.restore()
        with self.writer() as (session, scope):
            current = session.managed_identities.get_binding(self.key)
            self.assertEqual(current, reconfirmed)
            with self.assertRaises(EnrolledNodeDenied):
                session.enrolled_nodes.require_membership(self.node_scope(), scope=scope)
            with self.assertRaises(ManagedTurnUnavailable):
                require_model_authority(session, self.facts, scope=scope)

    def test_unsupported_authority_payload_version_cannot_reconfirm(self):
        self.restore()
        self.reconfirm_member()
        with self.writer() as (session, scope):
            self.grant(session, scope, revoke=True)
            self.grant(session, scope)
            event_store_type = type(session.events)
        self.mount()
        original = event_store_type.get_event

        def malformed_membership(store, event_id):
            event = original(store, event_id)
            if event_id == self.member.source_event_id:
                return replace(event, payload={**event.payload, "schema_version": 2})
            return event

        with patch.object(event_store_type, "get_event", malformed_membership):
            self.assertEqual(
                self.profile(self.cutoff + 1).json(), {"detail": "membership_required"}
            )
        self.assertEqual(self.profile(self.cutoff + 1).status_code, 200)
        # Events have a versioned type, not an envelope schema_version column.
        # Substitute only the canonical grant query's read result; immutable
        # stored bytes remain unchanged throughout this negative proof.
        with self.writer() as (session, scope):
            connection_type = type(session._connection)
            execute = connection_type.execute
            substituted = []

            def malformed_grant(connection, query, *args, **kwargs):
                cursor = execute(connection, query, *args, **kwargs)
                if isinstance(query, str) and query.lstrip().startswith(
                    "SELECT sequence, event_type, source, payload_json FROM events"
                ):
                    row = cursor.fetchone()
                    payload = {**json.loads(row["payload_json"]), "schema_version": 2}
                    substituted.append(True)
                    return SimpleNamespace(
                        fetchone=lambda: {**row, "payload_json": json.dumps(payload)}
                    )
                return cursor

            with (
                patch.object(connection_type, "execute", malformed_grant),
                self.assertRaises(ScopedPermissionGrantReadError),
            ):
                require_model_authority(session, self.facts, scope=scope)
            self.assertEqual(substituted, [True])
            require_model_authority(session, self.facts, scope=scope)


class SQLiteInitialAuthorityHistoryTests(unittest.TestCase):
    def setUp(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name) / "home"
        initialize_selected_core(home)
        selected = select_core_storage(home)
        self.addCleanup(selected.close)
        self.provider = selected.conversation_storage()
        self.identity = selected.binding.identity

    def test_initial_reader_uses_owned_snapshot_and_does_not_end_caller_writer(self):
        with self.provider.session() as session, session.transactions.transaction() as scope:
            current = session.history.current(scope=scope)
            self.assertEqual(current.identity, self.identity)
            self.assertEqual(current.history_id, self.identity.history_id)
            self.assertIsNone(current.cutover_iat)
            session.require_participants(scope)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.history.current(), current)
            events = session.events.list_events()
            first, last = events[0].sequence, events[-1].sequence
            session.history.require_fact_history(current.history_id, first, last_sequence=last)
            for history_id, start, end in (
                (str(uuid4()), first, last),
                (current.history_id, first, last + 1),
                (current.history_id, last, first),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    session.history.require_fact_history(history_id, start, last_sequence=end)
        with self.provider.session(readonly=True) as session:
            self.assertEqual(session.history.require_current(current), current)

    def test_sqlite_cannot_treat_recognized_restore_fact_as_initial_history(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        with self.provider.session() as session:
            with session.transactions.transaction():
                session.events.append(
                    event_type=CORE_HISTORY_TRANSITION_EVENT,
                    source="kernel.core_storage",
                    actor_id="local.node.operator",
                    payload={},
                )
            with self.assertRaises(CoreStorageUnavailable):
                session.history.current()
        with self.assertRaises(ConversationStorageError), self.provider.session(readonly=True):
            self.fail("A fresh session admitted an unanchored transition")
