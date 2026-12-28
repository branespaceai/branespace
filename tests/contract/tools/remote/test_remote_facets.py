from __future__ import annotations

import unittest

from branespace.kernel.domain.tools.agent.declarations.facets import (
    REMOTE_PACKAGE_COORDINATES,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolRemoteClient,
    AgentToolRemoteSource,
)

DIGEST = "sha256:" + "1" * 64


def source_payload():
    return {
        "schema_id": "agent.tool.remote_source.v1",
        "schema_version": 1,
        "source_id": "fixture.source",
        "public_name": "Example source",
        "connection_type_id": "fixture.connection",
        "connection_type_declaration_digest": DIGEST,
        "endpoint_setting_field": "endpoint",
        "transport_class": "streamable_http",
        "authentication_class": "none",
        **REMOTE_PACKAGE_COORDINATES,
        "authorization_profile_id": None,
        "authorization_profile_digest": None,
        "registration_requirement_class": None,
        "client_registration_declaration_id": None,
        "client_registration_declaration_digest": None,
    }


def client_payload():
    return {
        "schema_id": "agent.tool.remote_client.v1",
        "schema_version": 1,
        "client_id": "fixture.client",
        "catalog_provider_id": "fixture.catalog",
        "invoke_provider_id": "fixture.invoke",
        "connection_type_ids": ["fixture.connection"],
        "transport_class": "streamable_http",
        **REMOTE_PACKAGE_COORDINATES,
        "catalog_agent_tool_policy_digest": DIGEST,
        "invoke_agent_tool_policy_digest": "sha256:" + "2" * 64,
    }


class RemoteFacetContractTests(unittest.TestCase):
    def source_binding(self):
        return AgentToolRemoteSourceBinding.from_plugin(
            AgentToolRemoteSource(source_payload()),
            owner_plugin_id="fixture.owner",
            activated_manifest_digest=DIGEST,
            runtime_artifact_revision=DIGEST,
        )

    def test_client_requires_distinct_providers_policies_and_literal_bounded_types(self):
        base = client_payload()
        for change in (
            {"catalog_provider_id": "fixture.invoke"},
            {"catalog_agent_tool_policy_digest": base["invoke_agent_tool_policy_digest"]},
            {"connection_type_ids": []},
            {"connection_type_ids": "fixture.connection"},
            {"connection_type_ids": ["*"]},
            {"connection_type_ids": ["fixture.z", "fixture.a"]},
            {"connection_type_ids": ["fixture.a", "fixture.a"]},
            {"connection_type_ids": [f"fixture.type.n{i:03d}" for i in range(257)]},
            {"schema_version": True},
            {"invoke_contract_id": "mcp.tool.invoke.v2"},
            {"default_selected": True},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteClient(base | change)
        types = [f"fixture.type.n{i:03d}" for i in range(256)]
        self.assertEqual(
            list(
                AgentToolRemoteClient(base | {"connection_type_ids": types}).payload[
                    "connection_type_ids"
                ]
            ),
            types,
        )


if __name__ == "__main__":
    unittest.main()
