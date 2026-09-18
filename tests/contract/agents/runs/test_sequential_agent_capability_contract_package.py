from __future__ import annotations

import hashlib
import json
import unittest
from copy import deepcopy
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
TOOLS_PROFILE_DIGEST = "sha256:88ff85560fe4c95f986d9a39e87c7698119434f444ac9bafaa6cec32a5321a1d"
CONTEXTUAL_TOOLS_PROFILE_DIGEST = (
    "sha256:11d08d4b541d96cc5dc32781ce00919b40cb541864d6bcc9c7f86988b542c53d"
)
TOOLS_REQUEST_SCHEMA_DIGEST = (
    "sha256:e0d50d71fd4e5573bc597105585cd6cb0cacc1812f29604486373a4a5487a84a"
)
CONTEXTUAL_TOOLS_REQUEST_SCHEMA_DIGEST = (
    "sha256:0da774a0fd7a1fc5f3e3fd1bd833c4384f881d63ffb37e33370be161c0651121"
)
TOOLS_CONTRACT_DIGEST = "sha256:6678deddf8650658e2be8030a6a8eaae9812f374874b96f5930a3d6e084d02eb"
CONTEXTUAL_TOOLS_CONTRACT_DIGEST = (
    "sha256:f2fbd06e444113f12bc998137a10a1236f95dcd9112c4ab84bf3826f32afc0d0"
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
            and package.contract_id
            in {
                CONVERSATION_TOOLS_CONTRACT_ID,
                CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID,
            }
        }

    def test_steward_manifest_publishes_nine_inert_exact_packages(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.manifest.version, "0.1.12")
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
                CONVERSATION_TOOLS_CONTRACT_ID,
                CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID,
                "agent.run.sequential.conversation_function_tools_trusted_host.v1",
                "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v1",
                "agent.run.sequential.conversation_contextual_function_tools_trusted_host.v2",
            ),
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

    def test_conversation_history_free_form_text_matches_schema_and_runtime(self) -> None:
        contract_packages = (
            self.tool_packages[CONVERSATION_TOOLS_CONTRACT_ID],
            self.tool_packages[CONVERSATION_CONTEXTUAL_TOOLS_CONTRACT_ID],
        )

        for package in contract_packages:
            for history_text in (
                "Earlier response ",
                " Earlier response",
                " \n\t ",
            ):
                with self.subTest(
                    contract_id=package.contract_id,
                    history_text=repr(history_text),
                ):
                    metadata = _conversation_metadata()
                    metadata["branespace.conversation_context.v1"]["messages"][0]["content"][0][
                        "text"
                    ] = history_text
                    request = {
                        "schema_version": 1,
                        "goal": [{"type": "text", "text": "reply to this turn"}],
                        "metadata": metadata,
                    }
                    self.assertTrue(_schema_accepts(package.request_schema, request))
                    normalized = validate_sequential_agent_run_request_payload(request)
                    normalized_history_text = normalized["metadata"][
                        "branespace.conversation_context.v1"
                    ]["messages"][0]["content"][0]["text"]
                    self.assertEqual(normalized_history_text, history_text)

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
        "branespace.conversation_context.v1": {
            "schema_version": 1,
            "truncated": False,
            "messages": [
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Earlier response"}],
                }
            ],
        },
        "branespace.operation_workspace.v1": {
            "schema_version": 1,
            "working_directory": "/tmp/conversation/work",
            "input_directory": "/tmp/conversation/inputs",
            "output_directory": "/tmp/conversation/outputs",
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


def _independent_digest_vector(
    *,
    steward_plugin_id: str,
    package: dict[str, Any],
) -> dict[str, str]:
    capability_name = package["capability_name"]
    profile = package["semantic_profile"]
    request_schema = package["request_schema"]
    response_schema = package["response_schema"]
    semantic_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_semantic_profile_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "profile_id": profile["profile_id"],
            "media_type": profile["media_type"],
            "document": profile["document"],
        }
    )
    request_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="request",
        schema=request_schema,
    )
    response_digest = _independent_schema_digest(
        steward_plugin_id=steward_plugin_id,
        capability_name=capability_name,
        schema_role="response",
        schema=response_schema,
    )
    package_digest = _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "contract_id": package["contract_id"],
            "capability_name": capability_name,
            "semantic_profile": {
                "profile_id": profile["profile_id"],
                "media_type": profile["media_type"],
                "semantic_profile_digest": semantic_digest,
            },
            "request_schema": {
                "schema_id": request_schema["schema_id"],
                "schema_language": request_schema["schema_language"],
                "schema_digest": request_digest,
            },
            "response_schema": {
                "schema_id": response_schema["schema_id"],
                "schema_language": response_schema["schema_language"],
                "schema_digest": response_digest,
            },
        }
    )
    return {
        "semantic_profile": semantic_digest,
        "request_schema": request_digest,
        "response_schema": response_digest,
        "package": package_digest,
    }


def _independent_schema_digest(
    *,
    steward_plugin_id: str,
    capability_name: str,
    schema_role: str,
    schema: dict[str, Any],
) -> str:
    return _independent_digest(
        {
            "canonical_json_protocol": "branespace.canonical_json.v1",
            "digest_protocol": "branespace.capability_contract_schema_digest.v1",
            "steward_plugin_id": steward_plugin_id,
            "capability_name": capability_name,
            "schema_role": schema_role,
            "schema_id": schema["schema_id"],
            "schema_language": schema["schema_language"],
            "schema": _independent_normalize_schema(schema["schema"]),
        }
    )


def _independent_normalize_schema(value: Any, *, parent_key: str | None = None) -> Any:
    if isinstance(value, dict):
        return {
            key: _independent_normalize_schema(nested, parent_key=key)
            for key, nested in value.items()
        }
    if isinstance(value, list):
        normalized = [_independent_normalize_schema(nested, parent_key=None) for nested in value]
        return sorted(normalized) if parent_key in {"required", "enum"} else normalized
    return value


def _independent_digest(value: Any) -> str:
    canonical = _independent_canonical_text(value).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def _independent_canonical_text(value: Any) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if type(value) is int:
        return str(value)
    if isinstance(value, str):
        escaped: list[str] = ['"']
        for character in value:
            code_point = ord(character)
            if character == '"':
                escaped.append('\\"')
            elif character == "\\":
                escaped.append("\\\\")
            elif code_point <= 0x1F:
                escaped.append(f"\\u00{code_point:02x}")
            else:
                escaped.append(character)
        escaped.append('"')
        return "".join(escaped)
    if isinstance(value, list):
        return "[" + ",".join(_independent_canonical_text(item) for item in value) + "]"
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                _independent_canonical_text(key) + ":" + _independent_canonical_text(value[key])
                for key in sorted(value)
            )
            + "}"
        )
    raise TypeError(f"unsupported independent canonical value: {type(value).__name__}")


if __name__ == "__main__":
    unittest.main()
