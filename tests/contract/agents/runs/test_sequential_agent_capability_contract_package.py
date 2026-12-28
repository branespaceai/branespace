from __future__ import annotations

import json
import unittest
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.contract.agents.runs.contract_digest_fixture import (
    _independent_digest_vector,
)
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN_ROOT = REPOSITORY_ROOT / "plugins"
MANIFEST_PATH = PLUGIN_ROOT / "core.agent_runtime" / "plugin.json"
STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"
ARTIFACT_CONTRACT_ID = "agent.run.conversation_artifacts.v1"
CONTRACT_ID = "agent.run.sequential.trusted_host.v1"
CONTEXTUAL_CONTRACT_ID = "agent.run.sequential.contextual_trusted_host.v1"
TRANSFORM_CONTRACT_ID = "agent.run.sequential.response.transform.public_text.v1"
CONVERSATION_TOOLS_V2_CONTRACT_ID = "agent.run.sequential.conversation_tools_trusted_host.v2"
CONVERSATION_CONTEXTUAL_TOOLS_V2_CONTRACT_ID = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v2"
)
CONVERSATION_TOOLS_V3_CONTRACT_ID = "agent.run.sequential.conversation_tools_trusted_host.v3"
CONVERSATION_CONTEXTUAL_TOOLS_V3_CONTRACT_ID = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v3"
)
CONVERSATION_TOOLS_CONTRACT_ID = "agent.run.sequential.conversation_tools_trusted_host.v4"
CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID = (
    "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
)
UNIFIED_FUNCTION_TOOLS_CONTRACT_ID = (
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v4"
)
CONVERSATION_TOOL_CONTRACT_IDS = (
    CONVERSATION_TOOLS_CONTRACT_ID,
    CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID,
    "agent.run.sequential.conversation_function_tools_trusted_host.v1",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2",
    "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v3",
    UNIFIED_FUNCTION_TOOLS_CONTRACT_ID,
)

ARTIFACT_SEMANTIC_PROFILE_DIGEST = (
    "sha256:5269e41c565e2f579ce12addafd9f6cd12d1b66a37fdf69a579f5358f3eb67ef"
)
ARTIFACT_REQUEST_SCHEMA_DIGEST = (
    "sha256:e6f4ec5bb80177b8c9e07114f6f7f7f6a537577b60ac9f3bd7291fb86e3c90f7"
)
ARTIFACT_RESPONSE_SCHEMA_DIGEST = (
    "sha256:8c48203d81a85bcc31349b22a383b5f4e0e41b0a39da0c69835069cee6756430"
)
ARTIFACT_CONTRACT_DIGEST = "sha256:b231304790e7fe1d2945ac8047d86e82e33db6ab79ec218ee2ca51b6e311ce18"

SEMANTIC_PROFILE_DIGEST = "sha256:fd5db7a7677f9583533356b0f91fb7523ab7894408b7a91b1859aa3bc8664a30"
REQUEST_SCHEMA_DIGEST = "sha256:b02da89f694c594b3849398eb1e2f42baa95e9e7f3b629cb3bb7cf419bb7672e"
RESPONSE_SCHEMA_DIGEST = "sha256:90b957e4e57683ab7a47983d34e295988913642f4e01d333a5acc19c6ad28d70"
CONTRACT_DIGEST = "sha256:883ffc246d1113340401a1b9c247f646a09d92690706aeab518eb538b6d02bf6"
CONTEXTUAL_SEMANTIC_PROFILE_DIGEST = (
    "sha256:fa2c37c6ada63f83f9a9a50fde04fc29842e681c537837cd3518d58148013aca"
)
CONTEXTUAL_REQUEST_SCHEMA_DIGEST = (
    "sha256:f032c908ea7d1787023b3ee4e6bb3cc465e336ba5cb51b5c1f95d30f603e3c9d"
)
CONTEXTUAL_CONTRACT_DIGEST = (
    "sha256:b8880b2dc5ca8fd8638157dc7bab088c15cd0f673428f470394b7efb0e92a279"
)
TRANSFORM_SEMANTIC_PROFILE_DIGEST = (
    "sha256:422c56f5c3ca02a73402e67435112f0375b45a6747bec52e51b2c3abfd1ffcde"
)
TRANSFORM_REQUEST_SCHEMA_DIGEST = (
    "sha256:750f2b313471a0c8eb28576af2e55e73e49230c7d863e3aaaef5ca1dbb95e854"
)
TRANSFORM_RESPONSE_SCHEMA_DIGEST = (
    "sha256:175d73f65fef7828582f320264a276a0c0a43dfa01f8438dcefb0f828d73fcbe"
)
TRANSFORM_CONTRACT_DIGEST = (
    "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
)
TOOLS_PROFILE_DIGEST = "sha256:dd9adf6c034bf10e5358693740760bdb8e2fa9e434d7226cc976014bc732b873"
CONTEXTUAL_TOOLS_PROFILE_DIGEST = (
    "sha256:10d8e54cb39407796d54ec361d7d9184582cb6c56cd3c2d1bfcdcb491d43a945"
)
TOOLS_REQUEST_SCHEMA_DIGEST = (
    "sha256:f1b5e05b7ba09fa2b20433857a8e249a4cd65dc4a49615473019beb00b956911"
)
CONTEXTUAL_TOOLS_REQUEST_SCHEMA_DIGEST = (
    "sha256:0acedef25074e00286fb00317e8332f5bcbddda74c86a008535b83ab9f0731f4"
)
TOOLS_CONTRACT_DIGEST = "sha256:d96b15136d82933a62cfe00199e876d365210e0ddbef7ceb85844f5a5b483454"
CONTEXTUAL_TOOLS_CONTRACT_DIGEST = (
    "sha256:129bdadad499982b74261eb470129c54bba1efc1dc6b3951ea5f8aab32492443"
)

TRANSFORM_DECLARED_SCHEMA = {
    "type": "object",
    "properties": {
        "schema_version": {"type": "integer", "const": 1},
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "type": {"type": "string", "const": "text"},
                    "text": {"type": "string", "minLength": 1},
                },
                "required": ["type", "text"],
                "additionalProperties": False,
            },
            "maxItems": 4_096,
        },
    },
    "required": ["schema_version", "blocks"],
    "additionalProperties": False,
}


class SequentialAgentCapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw_manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        discovery = discover_source_plugins((PLUGIN_ROOT,))
        cls.discovery = discovery
        cls.manifest = next(
            record.manifest
            for record in discovery.records
            if record.manifest.id == STEWARD_PLUGIN_ID
        )
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)

        def declared_package(contract_id: str):
            return next(
                package
                for package in catalog.packages()
                if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
                and package.contract_id == contract_id
            )

        cls.artifact_package = declared_package(ARTIFACT_CONTRACT_ID)
        cls.package = declared_package(CONTRACT_ID)
        cls.contextual_package = declared_package(CONTEXTUAL_CONTRACT_ID)
        cls.transform_package = declared_package(TRANSFORM_CONTRACT_ID)
        cls.tool_packages = {
            package.contract_id: package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id in CONVERSATION_TOOL_CONTRACT_IDS
        }

    def _raw_package(self, contract_id: str) -> dict[str, Any]:
        return next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == contract_id
        )

    def _reproduce_digests(self, contract_id: str) -> dict[str, str]:
        return _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=self._raw_package(contract_id),
        )

    def test_steward_manifest_publishes_exact_inert_packages(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.manifest.version, "0.1.15")
        self.assertEqual(self.manifest.entrypoints, {})
        self.assertEqual(self.manifest.capabilities.provides, ())
        self.assertEqual(self.manifest.capabilities.requires, ())
        self.assertEqual(
            tuple(package.contract_id for package in self.manifest.capabilities.contracts),
            (
                ARTIFACT_CONTRACT_ID,
                CONTRACT_ID,
                CONTEXTUAL_CONTRACT_ID,
                TRANSFORM_CONTRACT_ID,
                *CONVERSATION_TOOL_CONTRACT_IDS,
            ),
        )
        unified = self._raw_package(UNIFIED_FUNCTION_TOOLS_CONTRACT_ID)
        self.assertEqual(
            _independent_digest_vector(steward_plugin_id=STEWARD_PLUGIN_ID, package=unified),
            {
                "semantic_profile": "sha256:602d6e03a80dfae4379c4b927cead6bd460dd9759b6fbdd610cc9627b6c9c86e",
                "request_schema": "sha256:4dbf67eef293c2a8f15786c7aa67b82412feef343fdf4477519662c4beac7333",
                "response_schema": RESPONSE_SCHEMA_DIGEST,
                "package": "sha256:fd56dd67b141da6ef5db2d3e92a3de10f1e157f7b029d7cdaca355fc46b100d7",
            },
        )
        self.assertEqual(self.artifact_package.capability_name, "agent.run")
        self.assertEqual(
            self.artifact_package.profile_id,
            "agent.run.semantics.conversation_artifacts.v1",
        )
        self.assertEqual(
            self.artifact_package.request_schema_id,
            "agent.run.request.conversation_artifacts.v1",
        )
        self.assertEqual(
            self.artifact_package.response_schema_id,
            "agent.run.artifact_provider_result.v1",
        )
        self.assertEqual(self.package.capability_name, "agent.run")
        self.assertEqual(
            self.package.profile_id,
            "agent.run.semantics.sequential.trusted_host.v1",
        )
        self.assertEqual(self.package.request_schema_id, "agent.run.request.v1")
        self.assertEqual(self.package.response_schema_id, "agent.run.provider_result.v1")
        self.assertEqual(self.contextual_package.capability_name, "agent.run")
        self.assertEqual(
            self.contextual_package.profile_id,
            "agent.run.semantics.sequential.contextual_trusted_host.v1",
        )
        self.assertEqual(
            self.contextual_package.request_schema_id,
            "agent.run.request.sequential_contextual.v1",
        )
        self.assertEqual(
            self.contextual_package.response_schema_id,
            "agent.run.provider_result.v1",
        )
        self.assertEqual(
            self.transform_package.declared_steward_plugin_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
        )
        self.assertEqual(
            self.transform_package.capability_name,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        )
        self.assertEqual(
            self.transform_package.contract_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        )
        self.assertEqual(
            self.transform_package.profile_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID,
        )
        self.assertEqual(
            self.transform_package.request_schema_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
        )
        self.assertEqual(
            self.transform_package.response_schema_id,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
        )

    def test_instruction_aware_profile_adds_only_exact_semantics(self) -> None:
        raw = {item["contract_id"]: item for item in self.raw_manifest["capabilities"]["contracts"]}
        prefix = "agent.run.sequential.conversation_contextual_function_tools_trusted_host."
        new, old = raw[prefix + "v3"], raw[prefix + "v2"]
        self.assertEqual(new["request_schema"], old["request_schema"])
        self.assertEqual(new["response_schema"], old["response_schema"])
        self.assertEqual(
            new["semantic_profile"]["profile_id"],
            "agent.run.semantics.sequential.conversation_contextual_function_tools_trusted_host.v3",
        )
        self.assertIn("model.infer.contextual_tools.v3", new["semantic_profile"]["document"])
        self.assertIn("planning and finalization", new["semantic_profile"]["document"])
        self.assertEqual(
            _independent_digest_vector(steward_plugin_id=STEWARD_PLUGIN_ID, package=new),
            {
                "semantic_profile": "sha256:d642348675717c88d67b75c747256a06abe373e724c42762c599a86dc94feed4",
                "request_schema": "sha256:4dbf67eef293c2a8f15786c7aa67b82412feef343fdf4477519662c4beac7333",
                "response_schema": RESPONSE_SCHEMA_DIGEST,
                "package": "sha256:7eac9a53e3374088857ca1dd4617cc1828268f74a060af6020e529ce4fc47961",
            },
        )
        # The other package families have literal digest tests below. Freeze every
        # legacy function-tool package too: new instructions cannot rewrite one.
        text_profile = "agent.run.sequential.conversation_function_tools_trusted_host.v1"
        legacy = {
            text_profile: "sha256:81b0c6e90edbe69a63e44b3d820a97cf18eae6e99182112fdba76c4d940e0808",
            prefix
            + "v1": "sha256:487aa5124ea0788e7cdfddb28004660504105dd9e279ec2a08ccc3e4c1726ee5",
            prefix
            + "v2": "sha256:395fd434d5c424215d0e9daaae357e3b0ac41998ae9e9d3f6d34084b93c9ad73",
        }
        for identity, digest in legacy.items():
            self.assertEqual(
                _independent_digest_vector(
                    steward_plugin_id=STEWARD_PLUGIN_ID, package=raw[identity]
                )["package"],
                digest,
            )

    def test_current_tool_profiles_use_bounded_requests_and_image_v2(self) -> None:
        cases = (
            (
                CONVERSATION_TOOLS_CONTRACT_ID,
                TOOLS_PROFILE_DIGEST,
                TOOLS_REQUEST_SCHEMA_DIGEST,
                TOOLS_CONTRACT_DIGEST,
                "agent.run.request.sequential_conversation.v2",
            ),
            (
                CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID,
                CONTEXTUAL_TOOLS_PROFILE_DIGEST,
                CONTEXTUAL_TOOLS_REQUEST_SCHEMA_DIGEST,
                CONTEXTUAL_TOOLS_CONTRACT_DIGEST,
                "agent.run.request.sequential_conversation_contextual.v3",
            ),
        )
        raw_packages = {
            package["contract_id"]: package
            for package in self.raw_manifest["capabilities"]["contracts"]
        }
        for (
            contract_id,
            semantic_digest,
            request_digest,
            contract_digest,
            request_schema_id,
        ) in cases:
            with self.subTest(contract_id=contract_id):
                package = self.tool_packages[contract_id]
                self.assertEqual(
                    _independent_digest_vector(
                        steward_plugin_id=STEWARD_PLUGIN_ID,
                        package=raw_packages[contract_id],
                    ),
                    {
                        "semantic_profile": semantic_digest,
                        "request_schema": request_digest,
                        "response_schema": RESPONSE_SCHEMA_DIGEST,
                        "package": contract_digest,
                    },
                )
                self.assertEqual(package.contract_digest, contract_digest)
                self.assertEqual(package.request_schema_id, request_schema_id)
                self.assertIn("image.generate.v2", package.semantic_profile_document)
                self.assertNotIn("image.generate.v1", package.semantic_profile_document)

    def test_retained_v2_and_v3_tool_packages_are_not_currently_published(self) -> None:
        published = {
            package["contract_id"] for package in self.raw_manifest["capabilities"]["contracts"]
        }
        self.assertTrue(
            {
                CONVERSATION_TOOLS_V2_CONTRACT_ID,
                CONVERSATION_CONTEXTUAL_TOOLS_V2_CONTRACT_ID,
                CONVERSATION_TOOLS_V3_CONTRACT_ID,
                CONVERSATION_CONTEXTUAL_TOOLS_V3_CONTRACT_ID,
            }.isdisjoint(published)
        )

    def test_literal_digests_match_independent_standard_library_reproduction(self) -> None:
        for contract_id, package, expected in (
            (
                CONTRACT_ID,
                self.package,
                {
                    "semantic_profile": SEMANTIC_PROFILE_DIGEST,
                    "request_schema": REQUEST_SCHEMA_DIGEST,
                    "response_schema": RESPONSE_SCHEMA_DIGEST,
                    "package": CONTRACT_DIGEST,
                },
            ),
            (
                ARTIFACT_CONTRACT_ID,
                self.artifact_package,
                {
                    "semantic_profile": ARTIFACT_SEMANTIC_PROFILE_DIGEST,
                    "request_schema": ARTIFACT_REQUEST_SCHEMA_DIGEST,
                    "response_schema": ARTIFACT_RESPONSE_SCHEMA_DIGEST,
                    "package": ARTIFACT_CONTRACT_DIGEST,
                },
            ),
            (
                CONTEXTUAL_CONTRACT_ID,
                self.contextual_package,
                {
                    "semantic_profile": CONTEXTUAL_SEMANTIC_PROFILE_DIGEST,
                    "request_schema": CONTEXTUAL_REQUEST_SCHEMA_DIGEST,
                    "response_schema": RESPONSE_SCHEMA_DIGEST,
                    "package": CONTEXTUAL_CONTRACT_DIGEST,
                },
            ),
            (
                TRANSFORM_CONTRACT_ID,
                self.transform_package,
                {
                    "semantic_profile": TRANSFORM_SEMANTIC_PROFILE_DIGEST,
                    "request_schema": TRANSFORM_REQUEST_SCHEMA_DIGEST,
                    "response_schema": TRANSFORM_RESPONSE_SCHEMA_DIGEST,
                    "package": TRANSFORM_CONTRACT_DIGEST,
                },
            ),
        ):
            with self.subTest(contract_id=contract_id):
                self.assertEqual(self._reproduce_digests(contract_id), expected)
                self.assertEqual(package.semantic_profile_digest, expected["semantic_profile"])
                self.assertEqual(package.request_schema_digest, expected["request_schema"])
                self.assertEqual(package.response_schema_digest, expected["response_schema"])
                self.assertEqual(package.contract_digest, expected["package"])

        self.assertEqual(
            self.transform_package.contract_digest,
            AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )

    def test_transform_semantics_use_exact_media_type_and_lf_text(self) -> None:
        document = self.transform_package.semantic_profile_document

        self.assertEqual(
            self.transform_package.media_type,
            "text/markdown;charset=utf-8",
        )
        self.assertTrue(
            document.startswith(
                "# agent.run.sequential.response.transform.semantics.public_text.v1\n\n"
            )
        )
        self.assertNotIn("\r", document)
        self.assertFalse(document.endswith("\n"))

    def test_transform_declared_request_and_response_schema_objects_are_exact(
        self,
    ) -> None:
        raw_package = self._raw_package(TRANSFORM_CONTRACT_ID)

        self.assertEqual(
            raw_package["request_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )
        self.assertEqual(
            raw_package["response_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )


if __name__ == "__main__":
    unittest.main()
