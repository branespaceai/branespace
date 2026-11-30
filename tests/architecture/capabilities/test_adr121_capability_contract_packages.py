from __future__ import annotations

import base64
import hashlib
import unittest
from copy import deepcopy
from typing import Any

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS,
    MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS,
    MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_REQUIRED_RISK_CLASS,
    MEMORY_RECALL_REQUIRED_RISK_CLASS,
    MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS,
)
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_REQUIRED_RISK_CLASS,
)
from branespace.kernel.services.capabilities.catalog import CapabilityCatalog
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

PLUGIN_ROOT = PROJECT_ROOT / "plugins"

CORE_MEMORY_PLUGIN_ID = "ai.branespace.core.memory"
CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"
STEWARD_PLUGIN_IDS = (CORE_MEMORY_PLUGIN_ID, CORE_MODELS_PLUGIN_ID)

MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)

EXPECTED_PACKAGE_IDENTITIES = {
    (CORE_MEMORY_PLUGIN_ID, "memory.item.forget.v1"): (
        "memory.item.forget",
        "memory.item.forget.semantics.v1",
        "memory.item.forget.request.v1",
        "memory.item.forget.response.v1",
    ),
    (CORE_MEMORY_PLUGIN_ID, "memory.items.query.v1"): (
        "memory.items.query",
        "memory.items.query.semantics.v1",
        "memory.items.query.request.v1",
        "memory.items.query.response.v1",
    ),
    (CORE_MEMORY_PLUGIN_ID, "memory.observe.v1"): (
        "memory.observe",
        "memory.observe.semantics.v1",
        "memory.observe.request.v1",
        "memory.observe.response.v1",
    ),
    (CORE_MEMORY_PLUGIN_ID, "memory.recall.v1"): (
        "memory.recall",
        "memory.recall.semantics.v1",
        "memory.recall.request.v1",
        "memory.recall.response.v1",
    ),
    (CORE_MEMORY_PLUGIN_ID, "memory.revectorize.v1"): (
        "memory.revectorize",
        "memory.revectorize.semantics.v1",
        "memory.revectorize.request.v1",
        "memory.revectorize.response.v1",
    ),
    (CORE_MODELS_PLUGIN_ID, "model.embed.multimodal.v1"): (
        "model.embed",
        "model.embed.semantics.multimodal.v1",
        "model.embed.request.multimodal.v1",
        "model.embed.response.multimodal.v1",
    ),
    (CORE_MODELS_PLUGIN_ID, "model.embed.v1"): (
        "model.embed",
        "model.embed.semantics.v1",
        "model.embed.request.v1",
        "model.embed.response.v1",
    ),
    (CORE_MODELS_PLUGIN_ID, "model.infer.contextual.v1"): (
        "model.infer",
        "model.infer.semantics.contextual.v1",
        "model.infer.request.contextual.v1",
        "model.infer.response.v1",
    ),
    (CORE_MODELS_PLUGIN_ID, "model.infer.v1"): (
        "model.infer",
        "model.infer.semantics.v1",
        "model.infer.request.v1",
        "model.infer.response.v1",
    ),
}

EXPECTED_CATALOG_ORDER = tuple(EXPECTED_PACKAGE_IDENTITIES)

# Literal ADR-117 digests, intentionally not derived from the packages under test.
EXPECTED_NEW_PACKAGE_DIGESTS = {
    "memory.item.forget.v1": {
        "semantic_profile": "sha256:cb4c2e5788cf8472c7ff31f5cbf1764209b4f05edbcf82ea4a48dbd12ce92240",
        "request_schema": "sha256:412f4869448758af04fd99e487fdd14532978b32c1ed48ec83d470ac13964712",
        "response_schema": "sha256:a887e4ce97e8f30afcb15b13c8844f0782dc469916915f96be6d235de2d1e32e",
        "package": "sha256:bc10f9fbff875ecbf0bd5f0a0c6e20139a9a8120d1e7cf713ada172fae7d2f41",
    },
    "memory.items.query.v1": {
        "semantic_profile": "sha256:e01dfbb409127136d463fd2879d57ee54d658ad6bc71efbe6d7167fee6ed192a",
        "request_schema": "sha256:d47b14011735e8e78c6b9e579a958634e4f2602c2768c2552c01234456c8d0f9",
        "response_schema": "sha256:c329ee881285925b18670bf69fc4c625c30105d250ffbd073c0e01fab2fc6895",
        "package": "sha256:9500ce73effefa0c0189a49e807a33385eb7590ec630b0432184398eedb6d09e",
    },
    "model.embed.v1": {
        "semantic_profile": "sha256:21c9dee6d4bc6331298de6c1956a18b6ea738705f5dbecfedc4ea79ce59f83d8",
        "request_schema": "sha256:91ba9aa6cfd50ad48b65cf76bc383d19c7344261c4d5b98b70a04740091de509",
        "response_schema": "sha256:d7f1841c59078345279b53c0e09fba1379973d5e1fd29f98c442f599a0bf9236",
        "package": "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33",
    },
    "model.embed.multimodal.v1": {
        "semantic_profile": "sha256:6e9485d285995114857c7ba33dc4d12739bb1b2d0d30e33ea6d6e7c4a40283a9",
        "request_schema": "sha256:fe6edd5d51e3b82b837a1aa2fe68e82f17e4fc52873d5bdec6385a09dfed7503",
        "response_schema": "sha256:8c8788f8b0170956c4d420fcece25129b459ebd0b64c039f1b8e5e9d3df93854",
        "package": "sha256:0d0e524be9811adab9319ec9f0f7623afc15563aca24199e486edfb12aabe0cb",
    },
    "memory.observe.v1": {
        "semantic_profile": "sha256:dc04b0100406b8bfeb0699c540dc10fb36b550a9296b3717626067323c4c9f36",
        "request_schema": "sha256:3bee2e97f0b03f0403f4ba469f3a5797b69937a3768980a5f79ec8755ad28fed",
        "response_schema": "sha256:7ae52e472d5e34904aacb82bcb0053c5c474abe9b5488a0a09e969a2002c0797",
        "package": "sha256:2f1a14b811a5c8f20643c658260d7e383e6a9bd21eeb0541a28bb0aa0fd741b5",
    },
    "memory.recall.v1": {
        "semantic_profile": "sha256:cabd71f805e712ac7a36385eb90afa950c2677acd5501e3582bd778ff24cea39",
        "request_schema": "sha256:07bd49660fe822ccbbabda321e6b8356316866f5935d5e2867a77e9e5842140b",
        "response_schema": "sha256:56c45527c20977d157e73c0f0a2e99e717d303dab94543959eeac6efa0dd00d5",
        "package": "sha256:0d88def57056d52f3c71d3534054882422849303cd2be73d9bfab4299a163ba9",
    },
    "memory.revectorize.v1": {
        "semantic_profile": "sha256:2ba854f231f13d7c6a97d807974802e248fea455821c95806b4d124c88cf35be",
        "request_schema": "sha256:d06829b2b2b16e05b4e35a1aee0d69e073da2b33d740beb95d6d868b3e82d3e8",
        "response_schema": "sha256:3158ac403cf6009ce1664716e933fbfdc6d745ff55dad04f471062eae1cdcc5e",
        "package": "sha256:10a230850fc18d55f2ffb085134d9ab51ffb21d8e0de3ed01b110a7fa92dbbb9",
    },
}

VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=2_048,
    max_depth=32,
    max_string_utf8_bytes=262_144,
    max_array_items=512,
    max_integer_bits=64,
)


def _text_block(text: str = "remember that the preferred color is blue") -> dict[str, Any]:
    return {"type": "text", "text": text}


def _model_embed_request() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "input": [_text_block("find the preferred color")],
        "purpose": "retrieval_query",
        "model": {"requested_model_id": "embedding-model.one"},
        "metadata": {},
    }


def _model_embed_response() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "vectors": [{"data": "AACAPwAAgD8="}],
        "vector_space": {
            "schema_id": "model.embed.vector_space.v1",
            "provider_id": "provider.embedding.one",
            "provider_plugin_id": "ai.branespace.provider.embedding_one",
            "provider_artifact_digest": "sha256:" + "a" * 64,
            "model_id": "embedding-model.one",
            "revision_kind": "immutable",
            "revision_id": "sha256:" + "b" * 64,
            "dimensions": 2,
            "query_preprocessing_id": "identity.query.v1",
            "document_preprocessing_id": "identity.document.v1",
            "encoding": "base64-f32le",
            "normalization": "none",
            "distance_metric": "cosine",
        },
    }


def _model_embed_multimodal_request() -> dict[str, Any]:
    content = b"image"
    return {
        "schema_version": 1,
        "input": [
            _text_block("find the matching image"),
            {
                "type": "raster_image",
                "media_type": "image/png",
                "encoding": "base64_chunks",
                "data_base64_chunks": [base64.b64encode(content).decode("ascii")],
                "size_bytes": len(content),
                "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
                "width_pixels": 1,
                "height_pixels": 1,
            },
        ],
        "purpose": "retrieval_document",
        "model": {"requested_model_id": "joint-embedding-model.one"},
        "metadata": {},
    }


def _model_embed_multimodal_response() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "vectors": [{"data": "AACAPwAAgD8="}, {"data": "AACAPwAAgD8="}],
        "vector_space": {
            "schema_id": "model.embed.multimodal.vector_space.v1",
            "provider_id": "provider.embedding.one",
            "provider_plugin_id": "ai.branespace.provider.embedding_one",
            "provider_artifact_digest": "sha256:" + "a" * 64,
            "model_id": "joint-embedding-model.one",
            "revision_kind": "immutable",
            "revision_id": "sha256:" + "b" * 64,
            "dimensions": 2,
            "aligned_modalities": ["text", "raster_image"],
            "retrieval_pairings": ["text:raster_image"],
            "text_query_preprocessing_id": "identity.text.query.v1",
            "text_document_preprocessing_id": "identity.text.document.v1",
            "raster_query_preprocessing_id": "identity.raster.query.v1",
            "raster_document_preprocessing_id": "identity.raster.document.v1",
            "encoding": "base64-f32le",
            "normalization": "none",
            "distance_metric": "cosine",
        },
    }


def _memory_observe_request() -> dict[str, Any]:
    return {"schema_version": 1, "input": [_text_block()]}


def _memory_observe_response() -> dict[str, Any]:
    return {"schema_version": 1, "disposition": "retained"}


def _memory_recall_request() -> dict[str, Any]:
    return {"schema_version": 1, "input": [_text_block("what color is preferred?")]}


def _memory_recall_response() -> dict[str, Any]:
    return {"schema_version": 1, "items": [{"text": "The preferred color is blue."}]}


def _memory_revectorize_request() -> dict[str, Any]:
    return {"schema_version": 1}


def _memory_revectorize_response() -> dict[str, Any]:
    return {"schema_version": 1, "outcome": "activated"}


def _memory_items_query_request() -> dict[str, Any]:
    return {"schema_version": 1, "limit": 25, "search": "preferred color"}


def _memory_items_query_response() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "items": [
            {
                "memory_id": "memory.one",
                "memory_scope_id": "scope.one",
                "revision": 1,
                "retained_sequence": 1,
                "text": "The preferred color is blue.",
            }
        ],
    }


def _memory_item_forget_request() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "action_id": "00000000-0000-0000-0000-000000000001",
        "memory_id": "memory.one",
        "memory_scope_id": "scope.one",
        "expected_revision": 1,
    }


def _memory_item_forget_response() -> dict[str, Any]:
    return {"schema_version": 1, "outcome": "forgotten"}


VALID_EXCHANGE_FACTORIES = {
    "model.embed.v1": (_model_embed_request, _model_embed_response),
    "model.embed.multimodal.v1": (
        _model_embed_multimodal_request,
        _model_embed_multimodal_response,
    ),
    "memory.observe.v1": (_memory_observe_request, _memory_observe_response),
    "memory.recall.v1": (_memory_recall_request, _memory_recall_response),
    "memory.revectorize.v1": (
        _memory_revectorize_request,
        _memory_revectorize_response,
    ),
    "memory.items.query.v1": (
        _memory_items_query_request,
        _memory_items_query_response,
    ),
    "memory.item.forget.v1": (
        _memory_item_forget_request,
        _memory_item_forget_response,
    ),
}


EXPECTED_TOP_LEVEL_FIELDS = {
    "model.embed.v1": {
        "request": (
            {"schema_version", "input", "purpose", "model", "metadata"},
            {"schema_version", "input", "purpose", "model"},
        ),
        "response": (
            {"schema_version", "vectors", "vector_space"},
            {"schema_version", "vectors", "vector_space"},
        ),
    },
    "model.embed.multimodal.v1": {
        "request": (
            {"schema_version", "input", "purpose", "model", "metadata"},
            {"schema_version", "input", "purpose", "model"},
        ),
        "response": (
            {"schema_version", "vectors", "vector_space"},
            {"schema_version", "vectors", "vector_space"},
        ),
    },
    "memory.observe.v1": {
        "request": (
            {"schema_version", "input"},
            {"schema_version", "input"},
        ),
        "response": (
            {"schema_version", "disposition"},
            {"schema_version", "disposition"},
        ),
    },
    "memory.recall.v1": {
        "request": (
            {"schema_version", "input"},
            {"schema_version", "input"},
        ),
        "response": (
            {"schema_version", "items"},
            {"schema_version", "items"},
        ),
    },
    "memory.revectorize.v1": {
        "request": ({"schema_version"}, {"schema_version"}),
        "response": (
            {"schema_version", "outcome"},
            {"schema_version", "outcome"},
        ),
    },
    "memory.items.query.v1": {
        "request": (
            {"schema_version", "limit", "search", "cursor"},
            {"schema_version", "limit"},
        ),
        "response": (
            {"schema_version", "items", "next_cursor"},
            {"schema_version", "items"},
        ),
    },
    "memory.item.forget.v1": {
        "request": (
            {
                "schema_version",
                "action_id",
                "memory_id",
                "memory_scope_id",
                "expected_revision",
            },
            {
                "schema_version",
                "action_id",
                "memory_id",
                "memory_scope_id",
                "expected_revision",
            },
        ),
        "response": (
            {"schema_version", "outcome"},
            {"schema_version", "outcome"},
        ),
    },
}


def _invalid_payloads(
    contract_id: str,
    *,
    role: str,
    valid_payload: dict[str, Any],
) -> tuple[tuple[str, dict[str, Any]], ...]:
    unsupported_version = deepcopy(valid_payload)
    unsupported_version["schema_version"] = 2
    unknown_field = deepcopy(valid_payload)
    unknown_field["unexpected"] = True
    invalid: list[tuple[str, dict[str, Any]]] = [
        ("unsupported schema version", unsupported_version),
        ("unknown top-level field", unknown_field),
    ]

    contract_role = (contract_id, role)
    if contract_role in {
        ("model.embed.v1", "request"),
        ("model.embed.multimodal.v1", "request"),
    }:
        empty_input = deepcopy(valid_payload)
        empty_input["input"] = []
        unsupported_purpose = deepcopy(valid_payload)
        unsupported_purpose["purpose"] = "generation"
        invalid.extend(
            (
                ("empty embedding batch", empty_input),
                ("unsupported embedding purpose", unsupported_purpose),
            )
        )
    elif contract_role in {
        ("model.embed.v1", "response"),
        ("model.embed.multimodal.v1", "response"),
    }:
        no_vectors = deepcopy(valid_payload)
        no_vectors["vectors"] = []
        zero_dimensions = deepcopy(valid_payload)
        zero_dimensions["vector_space"]["dimensions"] = 0
        invalid.extend(
            (
                ("empty vector batch", no_vectors),
                ("non-positive dimensions", zero_dimensions),
            )
        )
    elif contract_role in {
        ("memory.observe.v1", "request"),
        ("memory.recall.v1", "request"),
    }:
        empty_input = deepcopy(valid_payload)
        empty_input["input"] = []
        invalid.append(("empty prompt input", empty_input))
    elif contract_role == ("memory.observe.v1", "response"):
        unsupported_disposition = deepcopy(valid_payload)
        unsupported_disposition["disposition"] = "unknown"
        invalid.append(("unsupported disposition", unsupported_disposition))
    elif contract_role == ("memory.recall.v1", "response"):
        private_identity = deepcopy(valid_payload)
        private_identity["items"][0]["memory_id"] = "private.memory.one"
        invalid.append(("private identity escape", private_identity))
    elif contract_role == ("memory.revectorize.v1", "response"):
        failure_as_success = deepcopy(valid_payload)
        failure_as_success["outcome"] = "failed"
        invalid.append(("failure encoded as success", failure_as_success))

    return tuple(invalid)


class ADR121CapabilityContractPackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins([PLUGIN_ROOT])
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.records_by_id = {record.manifest.id: record for record in cls.discovery.records}
        cls.packages_by_identity = {
            (package.declared_steward_plugin_id, package.contract_id): package
            for package in cls.catalog.packages()
        }

    def _package(self, contract_id: str) -> DeclaredCapabilityContractPackage:
        steward_plugin_id = (
            CORE_MODELS_PLUGIN_ID if contract_id.startswith("model.") else CORE_MEMORY_PLUGIN_ID
        )
        identity = (steward_plugin_id, contract_id)
        self.assertIn(
            identity,
            self.packages_by_identity,
            f"missing accepted ADR-121 package {steward_plugin_id}/{contract_id}",
        )
        return self.packages_by_identity[identity]

    def test_repository_discovers_both_contract_stewards_in_source_order(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(
            tuple(
                record.manifest.id
                for record in self.discovery.records
                if record.manifest.id in STEWARD_PLUGIN_IDS
            ),
            STEWARD_PLUGIN_IDS,
        )

    def test_catalog_contains_exact_adr121_packages_plus_existing_infer_in_order(
        self,
    ) -> None:
        selected_package_order = tuple(
            (package.declared_steward_plugin_id, package.contract_id)
            for package in self.catalog.packages()
            if (package.declared_steward_plugin_id, package.contract_id)
            in EXPECTED_PACKAGE_IDENTITIES
        )

        self.assertTrue(self.catalog.structurally_valid())
        self.assertEqual(self.catalog.diagnostic_count(), 0)
        self.assertEqual(selected_package_order, EXPECTED_CATALOG_ORDER)

    def test_steward_manifests_declare_exact_package_order(self) -> None:
        self.assertEqual(
            set(self.records_by_id).intersection(STEWARD_PLUGIN_IDS),
            set(STEWARD_PLUGIN_IDS),
        )
        core_memory = self.records_by_id[CORE_MEMORY_PLUGIN_ID].manifest
        core_models = self.records_by_id[CORE_MODELS_PLUGIN_ID].manifest

        self.assertEqual(core_memory.version, "0.1.2")
        self.assertEqual(core_models.version, "0.1.7")
        self.assertEqual(
            tuple(package.contract_id for package in core_memory.capabilities.contracts),
            (
                "memory.observe.v1",
                "memory.recall.v1",
                "memory.revectorize.v1",
                "memory.items.query.v1",
                "memory.item.forget.v1",
            ),
        )
        self.assertEqual(
            tuple(
                package.contract_id
                for package in core_models.capabilities.contracts
                if (CORE_MODELS_PLUGIN_ID, package.contract_id) in EXPECTED_PACKAGE_IDENTITIES
            ),
            (
                "model.infer.v1",
                "model.infer.contextual.v1",
                "model.embed.v1",
                "model.embed.multimodal.v1",
            ),
        )

    def test_packages_use_exact_public_component_identities_and_schema_language(
        self,
    ) -> None:
        actual = {
            identity: (
                package.capability_name,
                package.profile_id,
                package.request_schema_id,
                package.response_schema_id,
            )
            for identity, package in self.packages_by_identity.items()
            if identity in EXPECTED_PACKAGE_IDENTITIES
        }
        self.assertEqual(actual, EXPECTED_PACKAGE_IDENTITIES)

        for identity in EXPECTED_PACKAGE_IDENTITIES:
            with self.subTest(identity=identity):
                package = self.packages_by_identity[identity]
                self.assertEqual(
                    package.media_type,
                    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
                )
                self.assertEqual(
                    package.request_schema_language,
                    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
                )
                self.assertEqual(
                    package.response_schema_language,
                    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
                )

        embed_package = self.packages_by_identity[(CORE_MODELS_PLUGIN_ID, "model.embed.v1")]
        self.assertEqual(
            embed_package.response_schema["properties"]["vector_space"]["properties"]["schema_id"][
                "const"
            ],
            "model.embed.vector_space.v1",
        )
        multimodal_package = self.packages_by_identity[
            (CORE_MODELS_PLUGIN_ID, "model.embed.multimodal.v1")
        ]
        self.assertEqual(
            multimodal_package.response_schema["properties"]["vector_space"]["properties"][
                "schema_id"
            ]["const"],
            "model.embed.multimodal.vector_space.v1",
        )

    def test_new_packages_pin_literal_component_and_package_digests(self) -> None:
        infer_package = self._package("model.infer.v1")
        self.assertEqual(infer_package.contract_digest, MODEL_INFER_CONTRACT_DIGEST)

        for contract_id, expected in EXPECTED_NEW_PACKAGE_DIGESTS.items():
            with self.subTest(contract_id=contract_id):
                package = self._package(contract_id)
                self.assertEqual(
                    package.semantic_profile_digest,
                    expected["semantic_profile"],
                )
                self.assertEqual(
                    package.request_schema_digest,
                    expected["request_schema"],
                )
                self.assertEqual(
                    package.response_schema_digest,
                    expected["response_schema"],
                )
                self.assertEqual(package.contract_digest, expected["package"])

    def test_memory_management_packages_pin_cross_language_integer_and_uuid_rules(
        self,
    ) -> None:
        query = self._package("memory.items.query.v1")
        item_properties = query.response_schema["properties"]["items"]["items"]["properties"]
        self.assertEqual(
            item_properties["revision"]["maximum"],
            MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        self.assertEqual(
            item_properties["retained_sequence"]["maximum"],
            MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )

        forget = self._package("memory.item.forget.v1")
        forget_properties = forget.request_schema["properties"]
        self.assertEqual(
            forget_properties["expected_revision"]["maximum"],
            MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        self.assertEqual(
            forget_properties["action_id"],
            {
                "type": "string",
                "minLength": 36,
                "maxLength": 36,
                "unpadded": True,
            },
        )
        self.assertIn(
            "action_id is a canonical lowercase hyphenated UUID string",
            forget.semantic_profile_document,
        )

        query_payload = _memory_items_query_response()
        query_payload["items"][0]["revision"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER
        query_payload["items"][0]["retained_sequence"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER
        validate_capability_contract_instance(
            query.response_schema,
            query_payload,
            budget=VALIDATION_BUDGET,
        )
        for field_name in ("revision", "retained_sequence"):
            with self.subTest(contract="query", field_name=field_name):
                invalid_query = deepcopy(query_payload)
                invalid_query["items"][0][field_name] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1
                with self.assertRaises(CapabilityContractInstanceValidationError):
                    validate_capability_contract_instance(
                        query.response_schema,
                        invalid_query,
                        budget=VALIDATION_BUDGET,
                    )

        forget_payload = _memory_item_forget_request()
        forget_payload["expected_revision"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER
        validate_capability_contract_instance(
            forget.request_schema,
            forget_payload,
            budget=VALIDATION_BUDGET,
        )
        forget_payload["expected_revision"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1
        with self.assertRaises(CapabilityContractInstanceValidationError):
            validate_capability_contract_instance(
                forget.request_schema,
                forget_payload,
                budget=VALIDATION_BUDGET,
            )

    def test_stewards_are_provider_requirement_and_runtime_free(self) -> None:
        self.assertEqual(
            set(self.records_by_id).intersection(STEWARD_PLUGIN_IDS),
            set(STEWARD_PLUGIN_IDS),
        )
        manifests = tuple(
            self.records_by_id[plugin_id].manifest for plugin_id in STEWARD_PLUGIN_IDS
        )
        capability_catalog = CapabilityCatalog.from_manifests(manifests)

        for manifest in manifests:
            with self.subTest(plugin_id=manifest.id):
                self.assertEqual(manifest.entrypoints, {})
                self.assertEqual(manifest.capabilities.provides, ())
                self.assertEqual(manifest.capabilities.requires, ())
                self.assertEqual(manifest.capabilities.contract_requirements, ())
                self.assertEqual(manifest.runtime_artifacts, ())
                self.assertEqual(manifest.migrations, ())

        for capability_name in (
            "model.embed",
            "model.infer",
            "memory.observe",
            "memory.recall",
            "memory.revectorize",
            "memory.items.query",
            "memory.item.forget",
        ):
            with self.subTest(capability_name=capability_name):
                self.assertEqual(capability_catalog.providers_for(capability_name), ())
                self.assertEqual(capability_catalog.required_by(capability_name), ())

    def test_contract_risk_is_fixed_high_without_granting_steward_authority(self) -> None:
        self.assertEqual(
            (
                MODEL_EMBED_REQUIRED_RISK_CLASS,
                MEMORY_OBSERVE_REQUIRED_RISK_CLASS,
                MEMORY_RECALL_REQUIRED_RISK_CLASS,
                MEMORY_REVECTORIZE_REQUIRED_RISK_CLASS,
                MEMORY_ITEMS_QUERY_REQUIRED_RISK_CLASS,
                MEMORY_ITEM_FORGET_REQUIRED_RISK_CLASS,
            ),
            (RiskClass.HIGH,) * 6,
        )

    def test_contract_steward_directories_contain_only_inert_metadata(self) -> None:
        for directory_name in ("core.memory", "core.models"):
            with self.subTest(directory_name=directory_name):
                plugin_directory = PLUGIN_ROOT / directory_name
                files = tuple(
                    sorted(
                        str(path.relative_to(plugin_directory))
                        for path in plugin_directory.rglob("*")
                        if path.is_file()
                    )
                )
                self.assertEqual(files, ("catalog.json", "plugin.json"))

    def test_contract_stewards_remain_non_activatable_source_data(self) -> None:
        candidates = {
            candidate.plugin_id: candidate
            for candidate in discover_activation_manifest_candidates(self.discovery)
            if candidate.plugin_id in STEWARD_PLUGIN_IDS
        }

        self.assertEqual(set(candidates), set(STEWARD_PLUGIN_IDS))
        for plugin_id, candidate in candidates.items():
            with self.subTest(plugin_id=plugin_id):
                self.assertIsNone(candidate.manifest)
                self.assertIsNotNone(candidate.validation_error)
                self.assertIn("entrypoints must not be empty", candidate.validation_error)

    def test_contract_schemas_lock_the_minimal_top_level_payload_shapes(self) -> None:
        for contract_id, role_shapes in EXPECTED_TOP_LEVEL_FIELDS.items():
            package = self._package(contract_id)
            for role, (expected_properties, expected_required) in role_shapes.items():
                with self.subTest(contract_id=contract_id, role=role):
                    schema = (
                        package.request_schema if role == "request" else package.response_schema
                    )
                    self.assertEqual(schema["type"], "object")
                    self.assertEqual(set(schema["properties"]), expected_properties)
                    self.assertEqual(set(schema["required"]), expected_required)
                    self.assertIs(schema["additionalProperties"], False)

    def test_generic_schema_validator_accepts_each_closed_golden_exchange(self) -> None:
        for contract_id, (request_factory, response_factory) in VALID_EXCHANGE_FACTORIES.items():
            package = self._package(contract_id)
            for role, schema, payload in (
                ("request", package.request_schema, request_factory()),
                ("response", package.response_schema, response_factory()),
            ):
                with self.subTest(contract_id=contract_id, role=role):
                    validate_capability_contract_instance(
                        schema,
                        payload,
                        budget=VALIDATION_BUDGET,
                    )

    def test_generic_schema_validator_rejects_closed_shape_smoke_vectors(self) -> None:
        for contract_id, (request_factory, response_factory) in VALID_EXCHANGE_FACTORIES.items():
            package = self._package(contract_id)
            for role, schema, valid_payload in (
                ("request", package.request_schema, request_factory()),
                ("response", package.response_schema, response_factory()),
            ):
                for case_name, invalid_payload in _invalid_payloads(
                    contract_id,
                    role=role,
                    valid_payload=valid_payload,
                ):
                    with (
                        self.subTest(
                            contract_id=contract_id,
                            role=role,
                            case=case_name,
                        ),
                        self.assertRaises(CapabilityContractInstanceValidationError),
                    ):
                        validate_capability_contract_instance(
                            schema,
                            invalid_payload,
                            budget=VALIDATION_BUDGET,
                        )


if __name__ == "__main__":
    unittest.main()
