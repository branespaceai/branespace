from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.tools.agent.declarations.facets import (
    REMOTE_PACKAGE_COORDINATES,
    AgentToolRemoteClientBinding,
    AgentToolRemoteSourceBinding,
)
from branespace.kernel.domain.tools.agent.values.primitives import AgentToolContractValidationError
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolRemoteClient,
    AgentToolRemoteSource,
    validate_remote_client_declaration,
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

    def test_normalized_source_separates_field_release_and_instance_commitments(self):
        binding = self.source_binding()
        value = dict(binding.payload)
        self.assertNotIn("endpoint", value)
        self.assertNotIn("connection_id", value)
        self.assertNotIn("client_id", value)
        changed = AgentToolRemoteSourceBinding(
            value | {"runtime_artifact_revision": "sha256:" + "2" * 64}
        )
        self.assertNotEqual(binding.digest, changed.digest)
        self.assertEqual(
            value["endpoint_field_projection_digest"],
            changed.payload["endpoint_field_projection_digest"],
        )
        changed_field = AgentToolRemoteSourceBinding.from_plugin(
            AgentToolRemoteSource(source_payload() | {"endpoint_setting_field": "server_url"}),
            owner_plugin_id="fixture.owner",
            activated_manifest_digest=DIGEST,
            runtime_artifact_revision=DIGEST,
        )
        self.assertNotEqual(
            value["endpoint_field_projection_digest"],
            changed_field.payload["endpoint_field_projection_digest"],
        )
        for change in (
            {"connection_id": "not-a-field"},
            {"source_revision": 1},
            {"source_brane_id": str(uuid.uuid4())},
            {"origin_class": []},
            {"authentication_class": []},
            {"schema_version": True},
            {"owner_plugin_id": None},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSourceBinding(value | change)

    def test_custom_source_variant_is_closed_and_registration_selectors_stay_inert(self):
        identity = str(uuid.uuid4())
        custom = dict(self.source_binding().payload) | {
            "origin_class": "custom_brane",
            "source_id": identity,
            "source_brane_id": identity,
            "source_revision": 1,
            "source_content_digest": DIGEST,
            "source_relation_digest": DIGEST,
            "owner_plugin_id": None,
            "activated_manifest_digest": None,
            "runtime_artifact_revision": None,
            "source_facet_digest": None,
        }
        self.assertEqual(AgentToolRemoteSourceBinding(custom).payload, custom)
        for change in (
            {"source_revision": True},
            {"source_revision": 0},
            {"source_revision": 2**63},
            {"source_id": "fixture.plugin_source"},
            {"owner_plugin_id": "fixture.owner"},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSourceBinding(custom | change)
        oauth = custom | {
            "authentication_class": "oauth_bearer",
            "authorization_profile_id": "fixture.oauth",
            "authorization_profile_digest": DIGEST,
            "registration_requirement_class": "local_operator",
        }
        self.assertEqual(AgentToolRemoteSourceBinding(oauth).payload, oauth)
        for change in (
            {"client_registration_declaration_id": "fixture.declaration"},
            {"validated_registration_id": "fixture.registration"},
            {"registration_requirement_class": "plugin_declaration"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSourceBinding(oauth | change)

    def test_normalized_client_requires_exact_literal_compatibility_and_release_coordinates(self):
        client = AgentToolRemoteClient(client_payload())
        kwargs = dict(
            provider_plugin_id="fixture.gateway",
            activated_manifest_digest=DIGEST,
            runtime_artifact_revision=DIGEST,
            connection_type_id="fixture.connection",
        )
        binding = AgentToolRemoteClientBinding.from_client(client, **kwargs)
        self.assertEqual(binding.payload["client_facet_digest"], client.digest)
        changed = AgentToolRemoteClientBinding.from_client(
            client, **(kwargs | {"runtime_artifact_revision": "sha256:" + "3" * 64})
        )
        self.assertNotEqual(binding.digest, changed.digest)
        with self.assertRaises(AgentToolContractValidationError):
            AgentToolRemoteClientBinding.from_client(
                client, **(kwargs | {"connection_type_id": "fixture.other"})
            )
        for change in (
            {"endpoint": "https://example.invalid/"},
            {"provider_plugin_id": None},
            {"client_facet_digest": "not-a-digest"},
            {"invoke_provider_id": "fixture.catalog"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteClientBinding(dict(binding.payload) | change)

    def test_records_snapshot_input_and_registration_rejects_caller_policy_digests(self):
        raw_source, raw_client = source_payload(), client_payload()
        source, client = AgentToolRemoteSource(raw_source), AgentToolRemoteClient(raw_client)
        digests = source.digest, client.digest
        raw_source["public_name"] = "Changed"
        raw_client["connection_type_ids"].append("fixture.another")
        self.assertEqual(digests, (source.digest, client.digest))
        self.assertEqual(list(client.payload["connection_type_ids"]), ["fixture.connection"])
        for value in (source, client):
            with self.assertRaises(TypeError):
                value.payload["schema_version"] = 2
        self.assertNotIn("Example source", repr(source))
        declaration = {
            key: value
            for key, value in client_payload().items()
            if not key.endswith("agent_tool_policy_digest")
        }
        self.assertEqual(dict(validate_remote_client_declaration(declaration)), declaration)
        for name in ("catalog_agent_tool_policy_digest", "invoke_agent_tool_policy_digest"):
            with self.subTest(name=name), self.assertRaises(AgentToolContractValidationError):
                validate_remote_client_declaration(declaration | {name: DIGEST})

    def test_source_rejects_authority_routing_credentials_and_oauth_mixtures(self):
        source = source_payload()
        for name in (
            "endpoint",
            "handler",
            "client_id",
            "provider_id",
            "token",
            "validated_registration_id",
            "grant_id",
        ):
            with self.subTest(name=name), self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSource(source | {name: "untrusted-extra"})
        for change in (
            {"schema_version": True},
            {"transport_class": "stdio"},
            {"authentication_class": "unknown"},
            {"public_name": "x" * 129},
            {"catalog_contract_digest": "sha256:" + "2" * 64},
            {"authorization_profile_id": "fixture.profile"},
            {"authentication_class": "oauth_bearer"},
        ):
            with self.subTest(change=change), self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSource(source | change)
        oauth = source | {
            "authentication_class": "oauth_bearer",
            "authorization_profile_id": "fixture.oauth",
            "authorization_profile_digest": DIGEST,
            "registration_requirement_class": "plugin_declaration",
            "client_registration_declaration_id": "fixture.registration",
            "client_registration_declaration_digest": DIGEST,
        }
        self.assertEqual(AgentToolRemoteSource(oauth).payload, oauth)
        for change in (
            {"registration_requirement_class": "local_operator"},
            {"authentication_class": "static_bearer"},
        ):
            with self.assertRaises(AgentToolContractValidationError):
                AgentToolRemoteSource(oauth | change)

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
