"""Confidential-client refresh through real registration and bounded storage reads."""

import base64
import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.authorizations.custody.credentials import (
    OAuthCredentialVault,
)
from branespace.app.services.governance.authorizations.lifecycle import refresh_credentials
from branespace.app.services.governance.connections import create_connection, update_connection
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.refresh import (
    maintenance_scope,
    refresh_grant_key,
)
from tests.integration.extensions.authorization.discovery import test_discovery_attempt as scenario
from tests.integration.extensions.authorization.lifecycle import test_refresh as fixture
from tests.integration.extensions.authorization.phases import test_refresh_budget as budget
from tests.integration.extensions.authorization.registration import test_source_setup
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.support.substrate.home import sqlite_storage_provider


class OAuthConfidentialRefreshTests(scenario.OAuthDiscoveryScenario, unittest.TestCase):
    initial = fixture.OAuthRefreshTests.initial
    refresh = fixture.OAuthRefreshTests.refresh
    measured = budget.OAuthRefreshBudgetTests.measured
    client_ref = SecretRef("os", "disposable.oauth.client")
    client_value = "disposable-client-secret"
    auth_method = "client_secret_basic"

    @classmethod
    def setUpClass(cls):
        # Stage a real confidential connection declaration and its matching
        # runtime digest before normal install/activation. No admission mock.
        temporary = tempfile.TemporaryDirectory(prefix="branespace-confidential-source-")
        cls.addClassCleanup(temporary.cleanup)
        source = Path(temporary.name) / "integration.mcp"
        shutil.copytree(conformance_plugin_directory("integration.mcp"), source)
        path = source / "plugin.json"
        data = json.loads(path.read_text())
        old = connection_type_digest(PluginManifest.from_mapping(data).connection_types[0])
        data["connection_types"][0]["secret_requirements"] = {
            "client_secret": {"kind": "api_key", "required": True, "display_name": "Client secret"}
        }
        new = connection_type_digest(PluginManifest.from_mapping(data).connection_types[0])
        path.write_text(json.dumps(data))
        runtime = source / "branespace_mcp_sources.py"
        runtime.write_text(runtime.read_text().replace(old, new))
        with patch.object(
            test_source_setup,
            "conformance_plugin_directory",
            side_effect=lambda name: (
                source if name == "integration.mcp" else conformance_plugin_directory(name)
            ),
        ):
            super().setUpClass()

    def new_connection(self, endpoint="https://mcp.example/mcp"):
        return create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id="ai.branespace.integration.mcp.oauth",
            display_name="Disposable confidential OAuth connection",
            settings={"endpoint": endpoint},
            secret_refs={"client_secret": str(self.client_ref)},
            command_origin="local.cli",
        )

    def registration_command(self):
        commands, source, arguments = super().registration_command()
        arguments["fields"].update(
            client_id="disposable-confidential-client",
            client_class="confidential",
            token_endpoint_auth_method=self.auth_method,
            client_secret_requirement="client_secret",
        )
        return commands, source, arguments

    def documents(self):
        resource, issuer = super().documents()
        issuer["token_endpoint_auth_methods_supported"] = [self.auth_method]
        return resource, issuer

    @contextmanager
    def client_vault(self):
        vault = Mock()
        vault.read_secret.return_value = SecretValue(self.client_value)
        with (
            patch.object(exchange, "default_secret_vault_registry", return_value=vault),
            patch.object(refresh_credentials, "default_secret_vault_registry", return_value=vault),
        ):
            yield vault

    def assert_client_authentication(self):
        wire = self.sockets[0][1].sent[0]
        header, body = wire.split(b"\r\n\r\n", 1)
        form = parse_qs(body.decode())
        if self.auth_method == "client_secret_basic":
            expected = base64.b64encode(b"disposable-confidential-client:disposable-client-secret")
            self.assertIn(b"Authorization: Basic " + expected + b"\r\n", wire)
            self.assertNotIn("client_secret", form)
        else:
            self.assertNotIn(b"Authorization:", header)
            self.assertEqual(form["client_secret"], [self.client_value])

    def successful_rotations(self, count):
        with self.client_vault() as vault:
            previous, credentials = self.initial()
            for cycle in range(count):
                vault.read_secret.reset_mock()
                with (
                    self.subTest(cycle=cycle + 1),
                    self.measured() as (counts, _),
                    self.network(
                        (
                            {
                                "access_token": "disposable.confidential.refresh",
                                "token_type": "Bearer",
                                "expires_in": 110,
                            },
                        )
                    ),
                ):
                    current = self.refresh(previous, credentials)
                self.assertEqual(current.lifecycle.state, "ready")
                self.assertEqual(current.binding, previous.binding)
                self.assertEqual(
                    current.pointer["bundle_revision"], previous.pointer["bundle_revision"] + 1
                )
                self.assert_durable_current(current)
                vault.read_secret.assert_called_once_with(self.client_ref)
                self.assert_client_authentication()
                self.assertLessEqual(counts["SELECT"] + counts["WITH"], 25, dict(counts))
                self.assertEqual(counts["COMMIT"], 5, dict(counts))
                previous = current
        with self._refresh_provider.session(readonly=True) as session, session.read_snapshot():
            durable = json.dumps(
                [to_json_compatible(e.payload) for e in session.events.list_events()]
            )
        self.assertNotIn(self.client_value, durable)
        self.assertNotIn("disposable.confidential.refresh", durable)

    def test_basic_client_refresh_has_constant_read_budget_across_rotations(self):
        self.successful_rotations(3)

    def test_post_client_uses_the_same_bounded_workflow(self):
        self.auth_method = "client_secret_post"
        self.successful_rotations(1)

    def replace_reference(self):
        return update_connection(
            storage_provider=self._refresh_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            connection_id=self.connection.connection_id,
            display_name=self.connection.display_name,
            settings=dict(self.connection.settings),
            secret_refs={"client_secret": "os:disposable.oauth.replaced"},
            command_origin="local.cli",
        )

    def assert_not_dispatched(self, previous, credentials):
        with self.network(()):
            current = self.refresh(previous, credentials)
        self.assertEqual(self.sockets, [])
        self.assertEqual(current.pointer, previous.pointer)
        self.assertFalse(current.effects[-1].state.dispatched)
        self.assertEqual(current.operations[-1].state.outcome, "no_effect")
        self.assertIsNone(current.lease.operation_id)
        self.assert_durable_current(current)

    def test_reference_change_before_client_read_does_not_resolve_either_secret(self):
        with self.client_vault() as vault:
            previous, credentials = self.initial()
            vault.read_secret.reset_mock()
            read = OAuthCredentialVault.read_candidate

            def changed(owner, **kwargs):
                result = read(owner, **kwargs)
                self.replace_reference()
                return result

            with patch.object(OAuthCredentialVault, "read_candidate", changed):
                self.assert_not_dispatched(previous, credentials)
            vault.read_secret.assert_not_called()

    def test_reference_change_during_client_read_prevents_release_and_dispatch(self):
        with self.client_vault() as vault:
            previous, credentials = self.initial()
            vault.read_secret.reset_mock()

            def changed(ref):
                self.assertEqual(ref, self.client_ref)
                self.replace_reference()
                return SecretValue(self.client_value)

            vault.read_secret.side_effect = changed
            self.assert_not_dispatched(previous, credentials)
            vault.read_secret.assert_called_once_with(self.client_ref)

    def test_grant_revocation_during_client_read_prevents_dispatch(self):
        with self.client_vault() as vault:
            previous, credentials = self.initial()
            vault.read_secret.reset_mock()
            authority = maintenance_scope(binding=previous.binding, approval=previous.approvals[-1])

            def revoked(ref):
                self.assertEqual(ref, self.client_ref)
                with self._refresh_provider.session() as session:
                    ScopedPermissionGrantService(
                        grants=session.scoped_permissions,
                        events=session.events,
                        transactions=session,
                    ).revoke(**refresh_grant_key(authority), actor_id="local.node.operator")
                return SecretValue(self.client_value)

            vault.read_secret.side_effect = revoked
            self.assert_not_dispatched(previous, credentials)
            vault.read_secret.assert_called_once_with(self.client_ref)
