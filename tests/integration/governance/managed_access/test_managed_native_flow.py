"""Actual ID, native loopback sign-in and private managed metadata over TLS."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx2

from branespace.app.runtime.managed.client import (
    ManagedClientError,
    ManagedMetadataClient,
    ManagedServiceConfiguration,
)
from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.application.managed import ManagedConversationApplication
from branespace.app.server.application.managed_transport import build_managed_https_server
from branespace.app.services.governance.identity.local import initialize_local_identity
from branespace.app.services.governance.identity.managed import run_managed_identity_command
from branespace.app.services.governance.managed_access.access_token import (
    ManagedAccessTokenVerifier,
)
from branespace.app.services.governance.managed_access.config import OidcClientConfiguration
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace
from branespace.kernel.domain.governance.managed_identity import ExternalIdentityKey
from branespace.surfaces.http.application.managed import create_managed_asgi_app

from .test_native_tls import _certificate


@unittest.skipUnless(os.environ.get("BRANESPACE_ID_SOURCE_ROOT"), "explicit ID source not supplied")
class ManagedNativeFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="managed-native-flow-")
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.certificate, key = _certificate(self.directory)
        self.trust = ssl.create_default_context(cafile=str(self.certificate))
        callbacks = []
        # Keep the reservations simultaneously to obtain three distinct ports.
        with_socket = [socket.socket() for _ in range(3)]
        try:
            for reservation in with_socket:
                reservation.bind(("127.0.0.1", 0))
                callbacks.append(f"http://127.0.0.1:{reservation.getsockname()[1]}/oidc/callback")
        finally:
            for reservation in with_socket:
                reservation.close()
        input_path, output_path = self.directory / "input.json", self.directory / "identity.json"
        input_path.write_text(
            json.dumps(
                {
                    "web_root": os.environ["BRANESPACE_ID_SOURCE_ROOT"],
                    "certificate_file": str(self.certificate),
                    "key_file": str(key),
                    "callbacks": callbacks,
                    **self._identity_input(),
                }
            )
        )
        input_path.chmod(0o600)
        diagnostics = (self.directory / "fixture.log").open("wb")
        self.addCleanup(diagnostics.close)
        process = subprocess.Popen(
            [
                "node",
                "--experimental-strip-types",
                str(Path(__file__).with_name("real_identity_fixture.mjs")),
                str(input_path),
                str(output_path),
            ],
            stdout=diagnostics,
            stderr=diagnostics,
        )

        def stop_identity():
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)

        self.addCleanup(stop_identity)
        deadline = time.monotonic() + 20
        while not output_path.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(output_path.exists(), "Disposable identity fixture did not become ready.")
        self.fixture = json.loads(output_path.read_text())
        self.configurations = [
            OidcClientConfiguration(
                context_id="native-three-user-proof",
                issuer=self.fixture["issuer"],
                discovery_url=self.fixture["issuer"] + "/.well-known/openid-configuration",
                client_id=self.fixture["client_id"],
                redirect_uri=callback,
                signing_algorithm="ES256",
                resource=self.fixture["resource"],
                tls_ca_file=str(self.certificate),
            )
            for callback in callbacks
        ]
        self.home = self.directory / "service"
        self.provider, self.namespace, self.handle = self._storage(self.home)
        self.operator = initialize_local_identity(self.home)
        self.memberships = {
            account["subject"]: self._membership("provision", account["subject"])
            for account in self.fixture["accounts"]
        }
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(16)
        self.addCleanup(self.listener.close)
        port = self.listener.getsockname()[1]
        self.origin = f"https://127.0.0.1:{port}"
        self.app = create_managed_asgi_app(endpoint=self._application(), public_origin=self.origin)
        self.server = build_managed_https_server(
            app=self.app,
            host="127.0.0.1",
            port=port,
            certificate_file=self.certificate,
            private_key_file=key,
        )
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.listener]}, daemon=True
        )
        self.thread.start()

        def stop_service():
            self.server.should_exit = True
            self.thread.join(timeout=5)
            self.assertFalse(self.thread.is_alive(), "Managed HTTPS fixture did not stop.")

        self.addCleanup(stop_service)
        deadline = time.monotonic() + 5
        while not self.server.started and self.thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(self.server.started)

    def _identity_input(self):
        return {}

    def _storage(self, home):
        initialize_selected_core(home)
        binding = select_core_storage(home).binding
        provider = SQLiteConversationStorageProvider(database_path(home))
        namespace = SQLiteManagedNamespace(database_path(home), expected_store_id=binding.store_id)
        namespace.provision()
        handle = namespace.start_service()
        self.addCleanup(handle.close)
        return provider, namespace, handle

    def _application(self):
        return ManagedConversationApplication(
            storage=self.provider,
            namespace=self.handle,
            authentication=ManagedAccessTokenVerifier(self.configurations[0]),
        )

    def _membership(self, action, subject, revision=None):
        return run_managed_identity_command(
            provider=self.provider,
            key=ExternalIdentityKey("native-three-user-proof", self.fixture["issuer"], subject),
            action=action,
            actor_id=self.operator.principal_id,
            command_origin="local.cli",
            expected_revision=revision,
        )

    def _browser(self, account):
        def open_browser(authorization_url):
            with httpx2.Client(
                verify=self.trust, trust_env=False, follow_redirects=False, timeout=10
            ) as browser:
                response = browser.get(
                    authorization_url,
                    headers={
                        "Origin": self.fixture["issuer"],
                        "Accept": "application/json",
                    },
                )
                self.assertIn(response.status_code, (200, 302), "ID authorization failed.")
                target = (
                    response.headers["location"]
                    if response.status_code == 302
                    else response.json()["url"]
                )
                target = urljoin(self.fixture["issuer"], target)
                if urlsplit(target).path == "/sign-in":
                    response = browser.post(
                        self.fixture["issuer"] + "/api/auth/sign-in/email",
                        headers={"Origin": self.fixture["issuer"]},
                        json={
                            "email": account["email"],
                            "password": account["password"],
                            "oauth_query": urlsplit(target).query,
                        },
                    )
                    self.assertEqual(response.status_code, 200, "Synthetic ID sign-in failed.")
                    target = urljoin(self.fixture["issuer"], response.json()["url"])
                if urlsplit(target).path == "/consent":
                    response = browser.post(
                        self.fixture["issuer"] + "/api/auth/oauth2/consent",
                        headers={"Origin": self.fixture["issuer"]},
                        json={"accept": True, "oauth_query": urlsplit(target).query},
                    )
                    self.assertEqual(response.status_code, 200, "Synthetic ID consent failed.")
                    target = urljoin(self.fixture["issuer"], response.json()["url"])
                response = browser.get(target)
                self.assertEqual(response.status_code, 200, "Native callback did not complete.")
                self.assertEqual(response.headers["cache-control"], "no-store")
                return True

        return open_browser

    async def test_three_native_logins_private_metadata_revocation_and_service_repoint(self):
        clients = []
        owned = []
        for configuration, account in zip(
            self.configurations, self.fixture["accounts"], strict=True
        ):
            client = ManagedMetadataClient(
                ManagedServiceConfiguration(
                    service_origin=self.origin,
                    store_id=self.handle.stamp.store_id,
                    history_id=self.handle.stamp.history_id,
                    oidc=configuration,
                    tls_ca_file=str(self.certificate),
                )
            )
            self.addCleanup(client.sign_out)
            deployment = await client.deployment()
            self.assertEqual(deployment.history_id, self.handle.stamp.history_id)
            await asyncio.to_thread(client.authenticate, opener=self._browser(account))
            profile = await client.profile()
            self.assertEqual(
                profile.principal_id,
                self.memberships[account["subject"]].principal_scope.principal_id,
            )
            created = await client.create_conversation(idempotency_key="same-native-three-user-key")
            self.assertFalse(created.duplicate)
            owned.append(created.conversation.conversation_id)
            clients.append(client)
        self.assertEqual(len(set(owned)), 3)
        for index, client in enumerate(clients):
            listed = await client.list_conversations()
            self.assertEqual([item.conversation_id for item in listed], [owned[index]])
            for other, conversation in enumerate(owned):
                if other == index:
                    self.assertEqual(
                        (await client.get_conversation(conversation)).conversation_id, conversation
                    )
                else:
                    with self.assertRaises(ManagedClientError) as denied:
                        await client.get_conversation(conversation)
                    self.assertEqual(denied.exception.code, "not_found")
            duplicate = await client.create_conversation(
                idempotency_key="same-native-three-user-key"
            )
            self.assertTrue(duplicate.duplicate)
            self.assertEqual(duplicate.conversation.conversation_id, owned[index])
        self._membership("revoke", self.fixture["accounts"][0]["subject"], 1)
        with self.assertRaises(ManagedClientError) as denied:
            await clients[0].get_conversation(owned[0])
        self.assertEqual(denied.exception.code, "membership_required")
        self.assertEqual((await clients[1].get_conversation(owned[1])).conversation_id, owned[1])
        self.namespace.drain()
        with self.assertRaises(ManagedClientError) as unavailable:
            await clients[1].deployment()
        self.assertEqual(unavailable.exception.code, "unavailable")
        # Substitute a separately initialized service composition at the same
        # trusted listener to model a deliberate deployment replacement.
        old_target = clients[1].configuration
        self.provider, self.namespace, self.handle = await asyncio.to_thread(
            self._storage, self.directory / "replacement"
        )
        self.app.state.managed_endpoint = self._application()
        with self.assertRaises(ManagedClientError) as changed:
            await clients[1].profile()
        self.assertEqual(changed.exception.code, "workspace_changed")
        self.assertEqual(clients[1].configuration, old_target, "No automatic target adoption.")
        self.assertNotEqual(old_target.history_id, self.handle.stamp.history_id)
