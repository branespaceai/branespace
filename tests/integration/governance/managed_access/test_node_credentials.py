"""Vault-port roundtrip and real SQLite operator admission for node credentials.

The namespace registry and SecretValue membrane are real; the writable vault is
the existing test backend. No Keychain prompt, external request or real Engine
is needed for this slice's storage and authority scenarios.
"""

import asyncio
import json
import socket
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.managed import issuer_transport
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.enrolled_nodes import (
    enroll_node_in_transaction,
    registry_for_session,
    revoke_node_in_transaction,
    rotate_node_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session as memberships
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialError,
    NodeCredentialTarget,
    admit_local_node_operator,
    node_bearer_for_target,
    parse_node_bearer,
    prepare_node_credential,
)
from branespace.app.services.governance.managed_access.node_enrollment import (
    verify_node_enrollment,
)
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    EnrolledNodeDenied,
    ExternalIdentityKey,
    NodeAuthorityScope,
    PriorAttemptBinding,
)
from branespace.kernel.ports.governance.managed_access import MANAGED_EXECUTION_CONTRACT
from tests.support.secrets.recording_vault import RecordingReadWriteVault

from .issuer_fixture import ProtocolIssuer


class NodeCredentialCustodyTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        home = Path(directory) / "service"
        initialize_selected_core(home)
        selected = select_core_storage(home)
        path = selected.home / selected.binding.destination
        namespace = SQLiteManagedNamespace(path, expected_store_id=selected.binding.store_id)
        namespace.provision()
        self.namespace = namespace.start_service()
        self.addCleanup(self.namespace.close)
        self.provider = SQLiteConversationStorageProvider(path)
        self.key = ExternalIdentityKey("enterprise", "https://id.example.test", "alice")
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})
        with self.transaction() as (session, scope):
            member = memberships(session).provision(
                self.key, actor_id="local.node.operator", scope=scope
            )
        self.target = NodeCredentialTarget(
            "https://core.example.test:8443",
            NodeAuthorityScope(
                self.namespace.stamp.store_id,
                self.namespace.stamp.history_id,
                self.key.context_id,
                member.principal_scope,
            ),
            "new_work",
        )

    def operator(self, action):
        return admit_local_node_operator(
            actor_id="local.node.operator", action=action, command_origin="local.cli"
        )

    @contextmanager
    def transaction(self):
        with (
            self.provider.session() as session,
            self.namespace.admission(session),
            session.transactions.transaction() as scope,
        ):
            self.namespace.validate_transaction(session, scope)
            yield session, scope

    def prepare(self, target=None, vault=None):
        return prepare_node_credential(
            vault=vault or self.vault,
            target=target or self.target,
            operator=self.operator("prepare"),
        )

    def enroll(self, prepared):
        with self.transaction() as (session, scope):
            return enroll_node_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=self.namespace,
                operator=self.operator("enroll"),
                registration=prepared.registration,
                service_origin=self.target.service_origin,
            )

    def proof(self, prepared, target=None):
        header = node_bearer_for_target(
            vault=self.vault, prepared=prepared, target=target or prepared.registration.target
        )
        self.assertEqual(str(header), "SecretValue(<redacted>)")
        proof = parse_node_bearer((header.reveal(),))
        self.assertNotIn(header.reveal(), repr(prepared))
        self.assertNotIn(proof.presented_digest, repr(proof))
        return proof

    def authenticate(self, node, proof):
        with self.transaction() as (session, scope):
            return registry_for_session(session).authenticate_new_work(
                node.node_id,
                authority_scope=self.target.authority_scope,
                credential_id=proof.credential_id,
                presented_digest=proof.presented_digest,
                expected_revision=node.revision,
                scope=scope,
            )

    def test_credential_rotation_and_revocation_use_live_registry(self):
        prepared = self.prepare()
        initial = self.enroll(prepared)
        old_proof = self.proof(prepared)
        replacement = self.prepare()
        with self.transaction() as (session, scope):
            rotated = rotate_node_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=self.namespace,
                operator=self.operator("rotate"),
                node_id=initial.node_id,
                expected_revision=1,
                registration=replacement.registration,
                service_origin=self.target.service_origin,
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate(rotated, old_proof)
        self.assertEqual(self.authenticate(rotated, self.proof(replacement)), rotated)
        with self.transaction() as (session, scope):
            revoked = revoke_node_in_transaction(
                session=session,
                transaction_scope=scope,
                namespace=self.namespace,
                operator=self.operator("revoke"),
                authority_scope=self.target.authority_scope,
                node_id=initial.node_id,
                expected_revision=2,
            )
        with self.assertRaises(EnrolledNodeDenied):
            self.authenticate(revoked, self.proof(replacement))
        self.assertEqual(self.backend.delete_calls, [])

    def test_vault_substitution_and_corruption_fail_without_secret_diagnostics(self):
        prepared = self.prepare()
        replacement = self.prepare()
        self.backend._values[str(prepared.secret_ref)] = self.backend._values[
            str(replacement.secret_ref)
        ]
        with self.assertRaises(NodeCredentialError):
            self.proof(prepared)
        self.backend._values[str(prepared.secret_ref)] = "malformed-secret-value"
        with self.assertRaises(NodeCredentialError) as raised:
            self.proof(prepared)
        self.assertNotIn("malformed-secret-value", str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)

    def test_evidence_vault_release_is_attempt_bound_and_independent_of_membership(self):
        node = self.enroll(self.prepare())
        binding = PriorAttemptBinding(
            self.target.authority_scope,
            node.node_id,
            str(uuid4()),
            str(uuid4()),
            str(uuid4()),
            "test.evidence.v1",
        )
        target = replace(self.target, purpose="prior_attempt_evidence", attempt=binding)
        prepared = self.prepare(target)
        with self.transaction() as (session, scope):
            memberships(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.assertEqual(self.proof(prepared).credential_id, prepared.registration.credential_id)
        with self.assertRaises(NodeCredentialError):
            self.proof(prepared, replace(target, attempt=replace(binding, attempt_id=str(uuid4()))))
        with self.assertRaises(NodeCredentialError):
            self.enroll(prepared)
        # Vault possession alone never created service-side retained attempt authority.
        with self.transaction() as (session, scope):
            self.assertIsNone(session.enrolled_nodes.get_attempt(str(uuid4()), scope=scope))


class NodeEnrollmentTransportTests(unittest.IsolatedAsyncioTestCase):
    """Real TLS and vault membrane; the peer supplies synthetic protocol facts."""

    def setUp(self):
        self.peer = ProtocolIssuer(tls=True)
        self.addCleanup(self.peer.close)
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})
        self.scope = NodeAuthorityScope(
            str(uuid4()),
            str(uuid4()),
            "transport-proof",
            PrincipalScope(str(uuid4()), str(uuid4())),
        )
        self.prepared = self.prepare(self.peer.url)
        self.node_id = str(uuid4())
        self.requests = []
        self.deployment_changes, self.proof_changes = {}, {}
        self.proof_entered, self.proof_release = threading.Event(), threading.Event()
        self.addCleanup(self.proof_release.set)
        self.hold_proof = False
        owner = self
        handler = self.peer.server.RequestHandlerClass

        def deployment(request):
            owner.requests.append((request.path, request.headers.get("Authorization")))
            request.send_json(
                {
                    "store_id": owner.scope.store_id,
                    "history_id": owner.scope.history_id,
                    "supported_contracts": [MANAGED_EXECUTION_CONTRACT],
                    **owner.deployment_changes,
                }
            )

        def proof(request):
            owner.requests.append((request.path, request.headers.get("Authorization")))
            value = json.loads(request.rfile.read(int(request.headers["Content-Length"])))
            owner.proof_entered.set()
            if owner.hold_proof:
                owner.proof_release.wait(3)
            with suppress(OSError):
                request.send_json(
                    {
                        "schema_version": 1,
                        "service_origin": owner.peer.url,
                        **owner.scope.payload(),
                        "node_id": value["node_id"],
                        "node_revision": value["node_revision"],
                        "credential_id": owner.prepared.registration.credential_id,
                        "purpose": "new_work",
                        "challenge": value["challenge"],
                        "service_generation": 1,
                        **owner.proof_changes,
                    }
                )

        handler.do_GET, handler.do_POST = deployment, proof
        self.backend.read_refs.clear()

    def prepare(self, origin):
        return prepare_node_credential(
            vault=self.vault,
            target=NodeCredentialTarget(origin, self.scope, "new_work"),
            operator=admit_local_node_operator(
                actor_id="local.node.operator", action="prepare", command_origin="local.cli"
            ),
        )

    def verify(self, prepared=None):
        return verify_node_enrollment(
            vault=self.vault,
            prepared=self.prepared if prepared is None else prepared,
            node_id=self.node_id,
            node_revision=1,
            ca_file=self.peer.ca_file,
        )

    @contextmanager
    def children(self):
        original = issuer_transport.subprocess.Popen
        children = []

        def spawn(*args, **kwargs):
            child = original(*args, **kwargs)
            children.append(child)
            return child

        try:
            with patch.object(issuer_transport.subprocess, "Popen", side_effect=spawn):
                yield children
        finally:
            live = [child for child in children if child.poll() is None]
            for child in live:
                child.kill()
                child.wait(2)
            self.assertFalse(live, "Node proof returned before its request worker settled.")
            self.assertTrue(all(child.stdin.closed and child.stdout.closed for child in children))

    async def test_cancel_during_tls_handshake_reaps_worker_before_return(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(3)
        self.addCleanup(listener.close)
        entered, closed = threading.Event(), threading.Event()

        def hold_handshake():
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(3)
                try:
                    while connection.recv(8192):
                        entered.set()
                except OSError:
                    pass
                finally:
                    closed.set()

        thread = threading.Thread(target=hold_handshake, daemon=True)
        thread.start()
        prepared = self.prepare(f"https://127.0.0.1:{listener.getsockname()[1]}")
        self.backend.read_refs.clear()
        with self.children() as children:
            task = asyncio.create_task(self.verify(prepared))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 2)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(len(children), 1)
        self.assertTrue(await asyncio.to_thread(closed.wait, 1))
        await asyncio.to_thread(thread.join, 1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.backend.read_refs, [])

    async def test_cancelled_queued_request_never_starts_a_worker(self):
        entered, release = threading.Event(), threading.Event()
        created = asyncio.Event()
        original = issuer_transport.BoundedHttpsTransport

        def occupied_executor():
            entered.set()
            if not release.wait(3):
                raise AssertionError("Executor fixture was not released.")

        def transport(**values):
            result = original(**values)
            created.set()
            return result

        loop = asyncio.get_running_loop()
        with ThreadPoolExecutor(max_workers=1) as executor:
            loop.set_default_executor(executor)
            occupied = loop.run_in_executor(None, occupied_executor)
            while not entered.is_set():
                await asyncio.sleep(0)
            with (
                self.children() as children,
                patch(
                    "branespace.app.services.governance.managed_access.node_enrollment.BoundedHttpsTransport",
                    side_effect=transport,
                ),
            ):
                task = asyncio.create_task(self.verify())
                try:
                    await asyncio.wait_for(created.wait(), 1)
                    task.cancel()
                    await asyncio.sleep(0.02)
                finally:
                    release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(task, 2)
                await occupied
            self.assertEqual(children, [])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.backend.read_refs, [])
