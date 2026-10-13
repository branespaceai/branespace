"""Real mounted sources and client selection on an explicitly supplied Core store."""

import asyncio
import json
import shutil
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.authorizations.registration.clients import (
    OAuthClientRegistrationCommands,
)
from branespace.app.services.governance.authorizations.registration.selections import (
    OAuthClientRegistrationSelectionCommands,
)
from branespace.app.services.governance.connections import create_connection
from branespace.app.services.governance.connections.catalog.sources import (
    CustomRemoteSourceCommands,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.declarations.facets import REMOTE_PACKAGE_COORDINATES
from branespace.kernel.services.extensions.plugins.connection_type_catalog import (
    connection_type_digest,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthClientRegistrationDeclaration,
)
from tests.contract.authorization.registrations.test_client_registrations import declaration_payload
from tests.integration.extensions.authorization.registration_storage.fixture import (
    RegistrationFixture,
)
from tests.support.plugins.catalog import conformance_plugin_directory

CHOOSE = "branespace.app.services.governance.authorizations.registration.selections.select_oauth_client_registration"
REVIEW = "branespace.app.services.governance.authorizations.registration.clients.review_oauth_client_registration"


class SelectionFixture(RegistrationFixture):
    def arrange(self):
        self.root = self.home / "sources"
        for name in ("core.connections", "integration.mcp"):
            shutil.copytree(conformance_plugin_directory(name), self.root / name)
        self.source = self.root / "integration.mcp"
        self.roots = (self.root,)
        self.data = json.loads((self.source / "plugin.json").read_text())
        self.data["version"] = "0.1.1"
        manifest = PluginManifest.from_mapping(self.data)
        declaration = OAuthClientRegistrationDeclaration(
            declaration_payload()
            | {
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
        fields = to_json_compatible(declaration.payload)
        self.data["connection_authorization_declarations"] = [fields]
        self.write()
        facet = {
            "schema_id": "agent.tool.remote_source.v1",
            "schema_version": 1,
            "source_id": manifest.id + ".fixture.oauth_source",
            "public_name": "Selected fixture OAuth",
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
        runtime = self.source / "branespace_mcp_sources.py"
        runtime.write_text(
            runtime.read_text()
            + "\n_base_register = register\ndef register(context):\n    _base_register(context)\n"
            + f"    context.declare_agent_tool_remote_source(facet=AgentToolRemoteSource({facet!r}))\n"
        )
        for name in ("core.connections", "integration.mcp"):
            args = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                plugin_id=json.loads((self.root / name / "plugin.json").read_text())["id"],
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(**args)
            enable_plugin(**args)
            self.assertTrue(activate_plugin(**args).activated)
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=self.roots, loading_result=self.runtime
        )
        asyncio.run(self.mounted.start())
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.connection = create_connection(
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=manifest.id + ".oauth",
            display_name="Selected client fixture",
            settings={"endpoint": "https://mcp.example/mcp"},
            secret_refs={},
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        self.source_id = facet["source_id"]
        self.query = dict(
            source_id=self.source_id,
            expected_source_revision=None,
            connection_id=self.connection.connection_id,
        )

    def selection_commands(self, **extra):
        return OAuthClientRegistrationSelectionCommands(
            **(
                dict(
                    home=self.home,
                    plugin_source_roots=self.roots,
                    mounted_runtime=self.mounted,
                    core_port=8765,
                    storage_provider=self.provider,
                )
                | extra
            )
        )

    def custom(self):
        self.custom_commands = CustomRemoteSourceCommands(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            storage_provider=self.provider,
        )
        source = self.custom_commands.create(
            connection_id=self.connection.connection_id,
            public_name="Selected custom source",
            endpoint_setting_field="endpoint",
            authentication_class="oauth_bearer",
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        ).source
        commands = OAuthClientRegistrationCommands(
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            core_port=8765,
            storage_provider=self.provider,
        )
        query = dict(source_id=source.source_brane_id, expected_source_revision=source.revision)
        registration = dict(
            **query,
            fields={
                name: self.data["connection_authorization_declarations"][0][name]
                for name in (
                    "issuer",
                    "protected_resource",
                    "client_id",
                    "client_class",
                    "token_endpoint_auth_method",
                    "default_scopes",
                    "allowed_scopes",
                    "client_secret_requirement",
                )
            },
        )
        return commands, query, registration

    def select(self, *, choose=None, commands=None, query=None):
        commands = self.selection_commands() if commands is None else commands
        with patch(
            CHOOSE,
            side_effect=(lambda *, snapshot: snapshot["options"][0]["option_id"])
            if choose is None
            else choose,
        ):
            return commands.select_from_controlling_terminal(
                **(self.query if query is None else query)
            )
