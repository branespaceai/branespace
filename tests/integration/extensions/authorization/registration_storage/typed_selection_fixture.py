"""Install a typed contract steward and a real OAuth-capable runtime contribution."""

import asyncio
import json

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
    OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
    OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
    OAuthClientRegistrationDeclaration,
    OAuthProtectedResourceCompatibility,
)
from branespace.plugin_api.runtime.agent_tool_contributions_v1 import AgentToolContractFamily
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.runtime_agents.test_function_tool_contributions import (
    STEWARD,
    declaration,
    manifest_data,
    provider_declarations,
)


class TypedSelectionFixture(SelectionFixture):
    def arrange(self):
        super().arrange()
        self.arrange_typed_provider()

    def arrange_typed_provider(self, *, handler_source=None, risk_class="low"):
        asyncio.run(self.mounted.stop())
        steward = self.root / "typed-oauth-steward"
        steward.mkdir()
        typed_declaration = declaration()
        typed_declaration["policy"]["data_egress_floor"] = "external_provider"
        (steward / "plugin.json").write_text(json.dumps(manifest_data(STEWARD, steward=True)))
        (steward / "runtime.py").write_text(
            "from branespace.plugin_api.runtime.agent_tool_contributions_v1 "
            "import AgentToolContractFamily\n"
            "def register(context):\n"
            "    context.declare_agent_tool_contract(family="
            f"AgentToolContractFamily.from_declaration({typed_declaration!r}, "
            f"steward_plugin_id={STEWARD!r}))\n"
        )
        self.data["version"] = "0.1.2"
        _, policy, projection = provider_declarations()
        family = AgentToolContractFamily.from_declaration(
            typed_declaration, steward_plugin_id=STEWARD
        )
        policy.update(
            data_egress_floor="external_provider",
            contract_policy_digest=family.policy.digest,
            risk_floor=risk_class,
        )
        projection["agent_tool_contract_policy_digest"] = family.policy.digest
        provides = manifest_data(self.data["id"])["capabilities"]["provides"]
        for capability in provides:
            capability["risk_class"] = risk_class
        self.data["capabilities"]["provides"].extend(provides)
        self.data["capabilities"]["requires"].append("document.read")
        fields = self.data["connection_authorization_declarations"][0]
        fields["release_coordinate"] = self.data["version"]
        registration = OAuthClientRegistrationDeclaration(fields)
        self.source_id = self.data["id"] + ".typed_read"
        descriptor = OAuthProtectedResourceCompatibility(
            {
                "schema_id": OAUTH_PROTECTED_RESOURCE_COMPATIBILITY_SCHEMA_ID,
                "schema_version": 1,
                "compatibility_id": self.data["id"] + ".typed_resource",
                "provider_id": self.source_id,
                "capability_name": "document.read",
                "contract_steward_plugin_id": STEWARD,
                "contract_id": "document.read.v1",
                "contract_digest": family.policy.payload["contract_digest"],
                **{
                    name: fields[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                        "endpoint_setting_field",
                    )
                },
                "client_registration_declaration_id": fields["declaration_id"],
                "client_registration_declaration_digest": registration.digest,
                "context_protocol_digest": OAUTH_PROTECTED_RESOURCE_CONTEXT_PROTOCOL_DIGEST,
                "network_policy_digest": OAUTH_PROTECTED_RESOURCE_NETWORK_POLICY_DIGEST,
            }
        )
        policy.update(provider_id=self.source_id, provider_plugin_id=self.data["id"])
        projection.update(provider_id=self.source_id, projection_id=self.source_id + ".read")
        runtime = self.source / "branespace_mcp_sources.py"
        original = runtime.read_text().split("\n_base_register = register\n")[0]
        runtime.write_text(
            original + "\nfrom branespace.plugin_api.contracts.connection_authorization_oauth_v1 "
            "import OAuthProtectedResourceCompatibility\n"
            + (
                handler_source
                or "def typed_read(request, context):\n"
                "    raise AssertionError('client selection must not invoke a resource')\n"
            )
            + "_register_metadata = register\n"
            "def register(context):\n"
            "    _register_metadata(context)\n"
            f"    context.provide_capability(provider_id={self.source_id!r}, "
            f"capability_name='document.read', risk_class={risk_class!r}, handler=typed_read)\n"
            f"    context.declare_provider_contract(provider_id={self.source_id!r}, "
            f"steward_plugin_id={STEWARD!r}, contract_id='document.read.v1', "
            f"contract_digest={family.policy.payload['contract_digest']!r})\n"
            f"    context.declare_agent_tool_policy(declaration={policy!r})\n"
            f"    context.declare_agent_tool_projection(declaration={projection!r})\n"
            "    context.declare_oauth_protected_resource_compatibility(descriptor="
            f"OAuthProtectedResourceCompatibility({dict(descriptor.payload)!r}))\n"
        )
        self.write()
        for plugin_id in (STEWARD, self.data["id"]):
            arguments = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                plugin_id=plugin_id,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(**arguments)
            enable_plugin(**arguments)
            self.assertTrue(activate_plugin(**arguments).activated)
        self.runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        self.assertEqual(len(self.runtime.authorization_resources), 1)
        self.mounted = mount_plugin_runtime(
            home=self.home, source_roots=self.roots, loading_result=self.runtime
        )
        asyncio.run(self.mounted.start())
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.query = dict(
            source_id=self.source_id,
            expected_source_revision=None,
            connection_id=self.connection.connection_id,
            consumer_class="typed_capability",
        )
