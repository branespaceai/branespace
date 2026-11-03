"""The real two-review/callback coordinator also accepts an explicitly bound plugin source."""

from __future__ import annotations

import json
import shutil
import unittest
from contextlib import closing
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.authorizations.ceremony import discovery
from branespace.app.services.governance.authorizations.ceremony.sources import (
    OAuthDiscoverySourceUnavailable,
    resolve_oauth_discovery_source,
)
from branespace.app.services.governance.authorizations.registration.selections import (
    OAuthClientRegistrationSelectionCommands,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.tools.agent.declarations.facets import REMOTE_PACKAGE_COORDINATES
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistrationDeclaration,
)
from tests.contract.authorization.registrations.test_client_registrations import declaration_payload
from tests.support.substrate.home import sqlite_session

from .test_discovery_attempt import OAuthDiscoveryScenario


class PluginMcpOAuthTests(OAuthDiscoveryScenario, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OAuthDiscoveryScenario.setUpClass.__func__(cls)
        cls.runtime.close()
        source = cls.roots[0] / "integration.mcp"
        path = source / "plugin.json"
        data = json.loads(path.read_text())
        data["version"] = "0.1.1"
        manifest = PluginManifest.from_mapping(data)
        declaration = OAuthClientRegistrationDeclaration(
            {
                **declaration_payload(),
                "declaration_id": manifest.id + ".fixture.client",
                "declaring_plugin_id": manifest.id,
                "release_coordinate": manifest.version,
                "connection_type_id": manifest.id + ".oauth",
                "connection_type_declaration_digest": connection_type_digest(
                    manifest.connection_types[0]
                ),
                "authorization_profile_digest": STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
                "callback_uri": "http://127.0.0.1:8765/api/v1/oauth/callback",
                "endpoint_setting_field": "endpoint",
                "issuer": "https://issuer.example",
                "protected_resource": "https://mcp.example/mcp",
                "allowed_scopes": ["read"],
            }
        )
        fields = json.loads(json.dumps(dict(declaration.payload), default=list))
        data["connection_authorization_declarations"] = [fields]
        path.write_text(json.dumps(data))
        facet = {
            "schema_id": "agent.tool.remote_source.v1",
            "schema_version": 1,
            "source_id": manifest.id + ".fixture.oauth_source",
            "public_name": "Fixture plugin OAuth",
            "transport_class": "streamable_http",
            "authentication_class": "oauth_bearer",
            **dict(REMOTE_PACKAGE_COORDINATES),
            **{
                name: fields[name]
                for name in (
                    "connection_type_id",
                    "connection_type_declaration_digest",
                    "endpoint_setting_field",
                    "authorization_profile_id",
                    "authorization_profile_digest",
                )
            },
            "registration_requirement_class": "plugin_declaration",
            "client_registration_declaration_id": fields["declaration_id"],
            "client_registration_declaration_digest": declaration.digest,
        }
        runtime_path = source / "branespace_mcp_sources.py"
        runtime_path.write_text(
            runtime_path.read_text()
            + (
                "\n_base_register = register\n"
                "def register(context):\n"
                "    _base_register(context)\n"
                f"    context.declare_agent_tool_remote_source(facet=AgentToolRemoteSource({facet!r}))\n"
            )
        )
        args = {
            "home": cls.home,
            "plugin_source_roots": cls.roots,
            "plugin_id": manifest.id,
            "command_origin": "local.cli",
        }
        install_plugin(**args)
        enable_plugin(**args)
        if not activate_plugin(**args).activated:
            raise AssertionError("plugin source activation failed")
        cls.runtime = load_plugin_runtime_providers(home=cls.home, plugin_source_roots=cls.roots)
        cls.addClassCleanup(cls.runtime.close)
        cls.source_id = facet["source_id"]
        shutil.copyfile(database_path(cls.home), cls.template)

    def selected(self):
        commands = OAuthClientRegistrationSelectionCommands(
            storage_provider=self.commands._mounted.loading_result._publication_metadata.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
        )
        with self.selection_patch(
            side_effect=lambda *, snapshot: snapshot["options"][0]["option_id"]
        ):
            selection = commands.select_from_controlling_terminal(
                source_id=self.source_id,
                expected_source_revision=None,
                connection_id=self.connection.connection_id,
                consumer_class=getattr(self, "consumer_class", "remote_mcp"),
            )
        return self.source_id, selection

    def open_attempt(self, source, *, replace_existing=False):
        publication = self.commands._mounted.loading_result_for_host(
            app_home=self.home,
            source_roots=self.roots,
        )._publication_metadata
        return discovery.open_oauth_metadata_discovery(
            storage_provider=publication.storage_provider,
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.commands._mounted,
            core_port=8765,
            source_id=source,
            expected_source_revision=None,
            connection_id=self.connection.connection_id,
            consumer_class=getattr(self, "consumer_class", "remote_mcp"),
            replace_existing=replace_existing,
        )

    def resolve(self, source, *, connection_id=None):
        with self.commands._mounted.open_operation_scope() as runtime_scope:

            def read():
                with closing(connect_existing_database(database_path(self.home))) as database:
                    transactions = SQLiteUnitOfWork(database)
                    with transactions.transaction() as scope:
                        return resolve_oauth_discovery_source(
                            scope=scope,
                            home=self.home,
                            plugin_source_roots=self.roots,
                            runtime=self.runtime,
                            source_id=source,
                            revision=None,
                            connection_id=connection_id or self.connection.connection_id,
                            consumer_class=getattr(self, "consumer_class", "remote_mcp"),
                            callback_uri="http://127.0.0.1:8765/api/v1/oauth/callback",
                            storage_session=sqlite_session(database, transactions),
                        )

            return runtime_scope._run_while_active(read)

    def test_plugin_registration_still_requires_explicit_choice_for_each_connection(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError("selection did DNS")):
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(self.source_id)
            _, selection = self.selected()
            inputs = self.resolve(self.source_id)
            self.assertEqual(inputs.selection, selection)
            self.assertEqual(inputs.origin.source.binding.payload["origin_class"], "plugin_facet")
            self.assertEqual(
                inputs.registration.payload["origin"]["origin_class"], "plugin_declaration"
            )
            other = self.new_connection()
            with self.assertRaises(OAuthDiscoverySourceUnavailable):
                self.resolve(self.source_id, connection_id=other.connection_id)

    def test_plugin_source_completes_same_two_reviews_browser_callback_and_token_publication(self):
        result, _ = self._exchange_case(
            {
                "access_token": "plugin.source.synthetic.access",
                "token_type": "Bearer",
                "expires_in": 3600,
            }
        )
        self.assertEqual(result.lifecycle.state, "ready")
        self.assertEqual(
            result.approvals[-1].payload["parents"]["registration_selection_digest"],
            self.resolve(self.source_id).selection.digest,
        )
        self.assertEqual(len(self.sockets), 3)
        self.assertEqual(
            [item.payload["phase"] for item in result.approvals],
            ["metadata_discovery", "browser_ceremony"],
        )
