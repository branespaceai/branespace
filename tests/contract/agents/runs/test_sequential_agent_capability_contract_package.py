from __future__ import annotations

import json
import unittest
from copy import deepcopy
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.sessions.context.turn_context import conversation_context
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunContractValidationError,
    validate_agent_run_contextual_request_payload,
    validate_agent_run_provider_result_payload,
    validate_agent_run_request_payload,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunChallengeValidationError,
    validate_sequential_agent_run_request_payload,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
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
TOOLS_PROFILE_DIGEST_V2 = "sha256:06c45e94ea6184ffc5fe8a48133146ce8a3e9de226927d9879bc390caab67930"
CONTEXTUAL_TOOLS_PROFILE_DIGEST_V2 = (
    "sha256:e0b5a8b65f430b197b6339aa15d677bee3fc652c6ff6cc4d9f239878bc71b325"
)
TOOLS_CONTRACT_DIGEST_V2 = "sha256:76715e6209aca4b6c4132f6b656fed4abe070503d18232db658e39e6bc6f5a95"
CONTEXTUAL_TOOLS_CONTRACT_DIGEST_V2 = (
    "sha256:9f7a07d03e644194ac774cbefeeed2cd8243bdc89c659b344af050c2e3881c9d"
)
TOOLS_PROFILE_DIGEST_V3 = "sha256:b9f67a21fd4dae695c1416aecab918ac528cb55bf45ac5cf8ca27da221068674"
CONTEXTUAL_TOOLS_PROFILE_DIGEST_V3 = (
    "sha256:61687a247881f59763a81516659c5f6718245f7c0261bc07f5b4a6c7a416ad02"
)
TOOLS_CONTRACT_DIGEST_V3 = "sha256:bf11d6b8a127ea292282b397fa13f9d5aaf1cd723a03860db92ec199c25798b8"
CONTEXTUAL_TOOLS_CONTRACT_DIGEST_V3 = (
    "sha256:0c26e10f178613d8fa2fb0f187b3d33ae3246ea614e0ec6887cced530f3d2782"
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

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=20_000,
    max_depth=32,
    max_string_utf8_bytes=2_097_152,
    max_array_items=10_000,
    max_integer_bits=1_024,
)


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
        cls.artifact_package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == ARTIFACT_CONTRACT_ID
        )
        cls.package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == CONTRACT_ID
        )
        cls.contextual_package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == CONTEXTUAL_CONTRACT_ID
        )
        cls.transform_package = next(
            package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id == TRANSFORM_CONTRACT_ID
        )
        cls.tool_packages = {
            package.contract_id: package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == STEWARD_PLUGIN_ID
            and package.contract_id in CONVERSATION_TOOL_CONTRACT_IDS
        }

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
        unified = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == UNIFIED_FUNCTION_TOOLS_CONTRACT_ID
        )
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
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == CONTRACT_ID
        )
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )

        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": SEMANTIC_PROFILE_DIGEST,
                "request_schema": REQUEST_SCHEMA_DIGEST,
                "response_schema": RESPONSE_SCHEMA_DIGEST,
                "package": CONTRACT_DIGEST,
            },
        )
        self.assertEqual(self.package.semantic_profile_digest, SEMANTIC_PROFILE_DIGEST)
        self.assertEqual(self.package.request_schema_digest, REQUEST_SCHEMA_DIGEST)
        self.assertEqual(self.package.response_schema_digest, RESPONSE_SCHEMA_DIGEST)
        self.assertEqual(self.package.contract_digest, CONTRACT_DIGEST)

    def test_artifact_literal_digests_match_independent_reproduction(self) -> None:
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == ARTIFACT_CONTRACT_ID
        )
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )

        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": ARTIFACT_SEMANTIC_PROFILE_DIGEST,
                "request_schema": ARTIFACT_REQUEST_SCHEMA_DIGEST,
                "response_schema": ARTIFACT_RESPONSE_SCHEMA_DIGEST,
                "package": ARTIFACT_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            self.artifact_package.semantic_profile_digest,
            ARTIFACT_SEMANTIC_PROFILE_DIGEST,
        )
        self.assertEqual(
            self.artifact_package.request_schema_digest,
            ARTIFACT_REQUEST_SCHEMA_DIGEST,
        )
        self.assertEqual(
            self.artifact_package.response_schema_digest,
            ARTIFACT_RESPONSE_SCHEMA_DIGEST,
        )
        self.assertEqual(
            self.artifact_package.contract_digest,
            ARTIFACT_CONTRACT_DIGEST,
        )

    def test_contextual_literal_digests_match_independent_reproduction(self) -> None:
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == CONTEXTUAL_CONTRACT_ID
        )
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )
        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": CONTEXTUAL_SEMANTIC_PROFILE_DIGEST,
                "request_schema": CONTEXTUAL_REQUEST_SCHEMA_DIGEST,
                "response_schema": RESPONSE_SCHEMA_DIGEST,
                "package": CONTEXTUAL_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            self.contextual_package.contract_digest,
            CONTEXTUAL_CONTRACT_DIGEST,
        )

    def test_transform_literal_digests_match_independent_reproduction(self) -> None:
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == TRANSFORM_CONTRACT_ID
        )
        independently_reproduced = _independent_digest_vector(
            steward_plugin_id=STEWARD_PLUGIN_ID,
            package=raw_package,
        )

        self.assertEqual(
            independently_reproduced,
            {
                "semantic_profile": TRANSFORM_SEMANTIC_PROFILE_DIGEST,
                "request_schema": TRANSFORM_REQUEST_SCHEMA_DIGEST,
                "response_schema": TRANSFORM_RESPONSE_SCHEMA_DIGEST,
                "package": TRANSFORM_CONTRACT_DIGEST,
            },
        )
        self.assertEqual(
            self.transform_package.semantic_profile_digest,
            TRANSFORM_SEMANTIC_PROFILE_DIGEST,
        )
        self.assertEqual(
            self.transform_package.request_schema_digest,
            TRANSFORM_REQUEST_SCHEMA_DIGEST,
        )
        self.assertEqual(
            self.transform_package.response_schema_digest,
            TRANSFORM_RESPONSE_SCHEMA_DIGEST,
        )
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
        raw_package = next(
            package
            for package in self.raw_manifest["capabilities"]["contracts"]
            if package["contract_id"] == TRANSFORM_CONTRACT_ID
        )

        self.assertEqual(
            raw_package["request_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )
        self.assertEqual(
            raw_package["response_schema"]["schema"],
            TRANSFORM_DECLARED_SCHEMA,
        )

    def test_transform_request_and_response_schemas_accept_only_the_closed_shape(
        self,
    ) -> None:
        minimal = {"schema_version": 1, "blocks": []}
        maximum = {
            "schema_version": 1,
            "blocks": [{"type": "text", "text": "x"} for _ in range(4_096)],
        }
        cases = (
            (minimal, True),
            (
                {
                    "schema_version": 1,
                    "blocks": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            (maximum, True),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1}, False),
            ({"blocks": []}, False),
            ({**minimal, "configuration": {}}, False),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "image", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "ok", "extra": None}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "\ud800"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "blocks": [{"type": "text", "text": "x"} for _ in range(4_097)],
                },
                False,
            ),
            ([], False),
            (None, False),
        )

        self.assertEqual(
            self.transform_package.request_schema,
            self.transform_package.response_schema,
        )
        for schema_id, schema in (
            (
                self.transform_package.request_schema_id,
                self.transform_package.request_schema,
            ),
            (
                self.transform_package.response_schema_id,
                self.transform_package.response_schema,
            ),
        ):
            for payload, expected in cases:
                with self.subTest(schema=schema_id, payload_type=type(payload).__name__):
                    self.assertEqual(_schema_accepts(schema, payload), expected)

    def test_request_schema_matches_runtime_validator(self) -> None:
        minimal = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "complete the task"}],
        }
        cases = (
            (minimal, True),
            ({**minimal, "metadata": {}}, True),
            (
                {
                    "schema_version": 1,
                    "goal": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1, "goal": []}, False),
            ({"schema_version": 1}, False),
            ({**minimal, "metadata": {"route": "forbidden"}}, False),
            ({**minimal, "provider_id": "forbidden"}, False),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "image", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": "ok", "extra": None}],
                },
                False,
            ),
            ([], False),
            (None, False),
        )
        self._assert_schema_matches_runtime_validator(
            schema=self.package.request_schema,
            validator=validate_agent_run_request_payload,
            cases=cases,
        )

    def test_provider_result_schema_matches_runtime_validator(self) -> None:
        minimal = {
            "schema_version": 1,
            "output": [{"type": "text", "text": "finished"}],
        }
        cases = (
            (minimal, True),
            (
                {
                    "schema_version": 1,
                    "output": [
                        {"type": "text", "text": "first"},
                        {"type": "text", "text": "second"},
                    ],
                },
                True,
            ),
            ({**minimal, "schema_version": 2}, False),
            ({"schema_version": 1, "output": []}, False),
            ({"schema_version": 1}, False),
            ({**minimal, "job_id": "forbidden"}, False),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "tool", "text": "wrong"}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": ""}],
                },
                False,
            ),
            (
                {
                    "schema_version": 1,
                    "output": [{"type": "text", "text": "ok", "move_id": "forbidden"}],
                },
                False,
            ),
            ("not-an-object", False),
        )
        self._assert_schema_matches_runtime_validator(
            schema=self.package.response_schema,
            validator=validate_agent_run_provider_result_payload,
            cases=cases,
        )

    def test_contextual_request_schema_matches_runtime_validator(self) -> None:
        artifact = {
            "type": "artifact",
            "artifact_id": "00000000-0000-4000-8000-000000000001",
            "artifact_version_id": "00000000-0000-4000-8000-000000000002",
            "content_object_id": (
                "6105d6cc76af400325e94d588ce511be5bfdbb73b437dc51eca43917d7a43e3d"
            ),
            "display_name": "input.png",
            "media_type": "image/png",
            "size_bytes": 5,
            "encoding": "base64",
            "data": "aW1hZ2U=",
        }
        minimal = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "inspect it"}],
            "attachments": [artifact],
            "metadata": {},
        }
        self._assert_schema_matches_runtime_validator(
            schema=self.contextual_package.request_schema,
            validator=validate_agent_run_contextual_request_payload,
            cases=(
                (minimal, True),
                ({**minimal, "attachments": []}, False),
                ({**minimal, "metadata": {"route": "forbidden"}}, False),
                ({**minimal, "attachments": [{**artifact, "extra": True}]}, False),
            ),
        )

    def test_current_conversation_schemas_are_closed_and_generic_validators_do_not_route_them(
        self,
    ) -> None:
        conversation_package = self.tool_packages[CONVERSATION_TOOLS_CONTRACT_ID]
        conversation_contextual_package = self.tool_packages[
            CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID
        ]
        request = {
            "schema_version": 1,
            "goal": [{"type": "text", "text": "reply to this turn"}],
            "metadata": _conversation_metadata(),
        }
        attachment = {
            "type": "artifact",
            "artifact_id": "00000000-0000-4000-8000-000000000001",
            "artifact_version_id": "00000000-0000-4000-8000-000000000002",
            "content_object_id": (
                "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824"
            ),
            "display_name": "input.txt",
            "media_type": "text/plain",
            "size_bytes": 5,
            "encoding": "base64",
            "data": "aGVsbG8=",
        }
        self.assertTrue(_schema_accepts(conversation_package.request_schema, request))
        self.assertTrue(
            _schema_accepts(
                conversation_contextual_package.request_schema,
                request,
            )
        )
        validate_sequential_agent_run_request_payload(request)
        self.assertFalse(_runtime_accepts(validate_agent_run_request_payload, request))
        self.assertFalse(
            _schema_accepts(
                conversation_contextual_package.request_schema,
                {**request, "attachments": [attachment]},
            )
        )

        widened = deepcopy(request)
        widened["metadata"]["route"] = "forbidden"
        self.assertFalse(_schema_accepts(conversation_package.request_schema, widened))
        self.assertFalse(_runtime_accepts(validate_sequential_agent_run_request_payload, widened))
        self.assertFalse(
            _schema_accepts(
                conversation_package.request_schema,
                {"schema_version": 1, "goal": request["goal"]},
            )
        )

    def test_published_conversation_contracts_admit_descriptors_and_reject_inline_history(
        self,
    ) -> None:
        context_key = "branespace.conversation_context.v2"
        metadata = _conversation_metadata()
        descriptor = metadata.pop(context_key)
        self.assertEqual(
            descriptor,
            {
                "schema_version": 2,
                "message_count": 1,
                "coverage_digest": (
                    "sha256:a5d35cec61d210c5b0d01e6e1a8392aeeeb1c4be9a02ddd9f24bd23efeab24dd"
                ),
            },
        )
        messages = [
            {"role": "assistant", "content": [{"type": "text", "text": "Earlier response "}]}
        ]
        cases = (
            (context_key, descriptor, True),
            (context_key, {**descriptor, "message_count": 0}, True),
            (context_key, {**descriptor, "message_count": 2**63 - 1}, True),
            (
                "branespace.conversation_context.v1",
                {"schema_version": 1, "truncated": False, "messages": messages},
                False,
            ),
            (context_key, {**descriptor, "messages": messages}, False),
            (context_key, {**descriptor, "source_handle": "unissued"}, False),
            (context_key, {"schema_version": 2, "message_count": 1}, False),
            (context_key, {**descriptor, "schema_version": 1}, False),
            (context_key, {**descriptor, "message_count": True}, False),
            (context_key, {**descriptor, "message_count": -1}, False),
            (context_key, {**descriptor, "message_count": 2**63}, False),
            (context_key, {**descriptor, "coverage_digest": "short"}, False),
        )
        request = {"schema_version": 1, "goal": [{"type": "text", "text": "reply to this turn"}]}
        for contract_id in CONVERSATION_TOOL_CONTRACT_IDS:
            package = self.tool_packages[contract_id]
            with self.subTest(contract_id=contract_id):
                self.assertEqual(
                    agent_run_sequential_contract_digest(contract_id), package.contract_digest
                )
                self._assert_schema_matches_runtime_validator(
                    schema=package.request_schema,
                    validator=validate_sequential_agent_run_request_payload,
                    cases=tuple(
                        ({**request, "metadata": {**metadata, key: context}}, expected)
                        for key, context, expected in cases
                    ),
                )
                # The public schema bounds string length. The runtime checks the digest encoding.
                for digest in ("sha256:" + "A" * 64, "sha512:" + "a" * 64):
                    packet = {
                        **request,
                        "metadata": {
                            **metadata,
                            context_key: {**descriptor, "coverage_digest": digest},
                        },
                    }
                    self.assertTrue(_schema_accepts(package.request_schema, packet))
                    self.assertFalse(
                        _runtime_accepts(validate_sequential_agent_run_request_payload, packet)
                    )

    def _assert_schema_matches_runtime_validator(
        self,
        *,
        schema: Any,
        validator: Any,
        cases: tuple[tuple[Any, bool], ...],
    ) -> None:
        for payload, expected in cases:
            with self.subTest(payload=payload):
                runtime_accepted = _runtime_accepts(validator, payload)
                schema_accepted = _schema_accepts(schema, payload)
                self.assertEqual(runtime_accepted, expected)
                self.assertEqual(schema_accepted, expected)
                self.assertEqual(schema_accepted, runtime_accepted)


def _runtime_accepts(validator: Any, payload: Any) -> bool:
    try:
        validator(deepcopy(payload))
    except AgentRunContractValidationError, SequentialRunChallengeValidationError:
        return False
    return True


def _conversation_metadata() -> dict[str, Any]:
    history = AgentRunConversationHistorySource(
        messages=(
            AgentRunConversationHistorySourceMessage(
                message_id="00000000-0000-4000-8000-000000000015",
                role="assistant",
                text_blocks=("Earlier response ",),
                content_object_id="cdbdf9cc28366d20c1d233d013006687a962d9bb31fefd44de65f1365c79d605",
            ),
        ),
        truncated=False,
    )
    workspace = REPOSITORY_ROOT / "conversation"
    return {
        "branespace.conversation_turn.v1": {
            "schema_version": 1,
            "turn_id": "00000000-0000-4000-8000-000000000011",
            "conversation_id": "00000000-0000-4000-8000-000000000012",
            "preset_id": "preset_" + ("1" * 32),
            "preset_revision": "rev_" + ("2" * 32),
            "conversation_authority_agent_provider_id": "agent.example",
            "conversation_authority_agent_provider_plugin_id": "plugin.agent.example",
            "accepted_event_id": "00000000-0000-4000-8000-000000000013",
            "claimed_generation_id": "00000000-0000-4000-8000-000000000014",
        },
        "branespace.conversation_context.v2": conversation_context(history),
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": str(workspace / "work"),
            "input_directory": str(workspace / "inputs"),
            "output_directory": str(workspace / "outputs"),
            "input_files": ["01-input.txt"],
            "output_limits": {
                "max_files": 4,
                "max_file_bytes": 786_432,
                "max_aggregate_bytes": 2_097_152,
            },
        },
    }


def _schema_accepts(schema: Any, payload: Any) -> bool:
    try:
        validate_capability_contract_instance(
            schema,
            deepcopy(payload),
            budget=VALIDATION_BUDGET,
        )
    except CapabilityContractInstanceValidationError:
        return False
    return True


if __name__ == "__main__":
    unittest.main()
