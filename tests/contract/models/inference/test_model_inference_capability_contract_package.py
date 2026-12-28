from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from branespace.kernel.domain.models.model_inference import (
    validate_model_infer_response_payload,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
)
from tests.contract.models.inference.model_inference_contract_fixture import (
    _ModelInferenceContractCase,
)
from tests.support.models.inference_contract_vectors import (
    _block_cases,
    _provider_trace,
    _response_payload,
    _root_cases,
    _text_block,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

MODEL_CONTRACT_DIGEST = "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"

MODEL_SEMANTIC_DIGEST = "sha256:e35a43b3169490b5a38d1834dd03a24ec7453d3eeece9cb5a8542e1875b9dc0c"

MODEL_REQUEST_SCHEMA_DIGEST = (
    "sha256:0c58f9f7df27fb096118021673394e2628ecf80fdb371dd0cd25a508cec02884"
)

MODEL_RESPONSE_SCHEMA_DIGEST = (
    "sha256:2a75c16b1500d986c14e1a3b74e444f76241989e25571d389437f5c75c468d33"
)


class ModelInferenceCapabilityContractPackageTests(_ModelInferenceContractCase):
    def test_contextual_package_is_additive_and_both_provider_fixtures_reference_it(
        self,
    ) -> None:
        self.assertEqual(
            self.contextual_package.contract_digest,
            MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
        )
        references = tuple(
            reference
            for reference in self.catalog.references()
            if reference.contract_id == "model.infer.contextual.v1"
        )
        self.assertEqual(
            [reference.declaring_plugin_id for reference in references],
            ["ai.branespace.provider.ollama", "ai.branespace.provider.openai"],
        )
        self.assertTrue(all(reference.reference_resolved for reference in references))
        self.assertTrue(
            all(
                reference.declared_contract_digest == MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST
                for reference in references
            )
        )

    def test_repository_package_and_provider_references_use_literal_digests(self) -> None:
        self.assertEqual(self.discovery.errors, ())
        self.assertEqual(self.discovery.conflicts, ())
        self.assertEqual(self.package.semantic_profile_digest, MODEL_SEMANTIC_DIGEST)
        self.assertEqual(self.package.request_schema_digest, MODEL_REQUEST_SCHEMA_DIGEST)
        self.assertEqual(self.package.response_schema_digest, MODEL_RESPONSE_SCHEMA_DIGEST)
        self.assertEqual(self.package.contract_digest, MODEL_CONTRACT_DIGEST)
        references = tuple(
            reference
            for reference in self.catalog.references()
            if reference.contract_id == "model.infer.v1"
        )
        self.assertEqual(
            [reference.declaring_plugin_id for reference in references],
            ["ai.branespace.provider.ollama", "ai.branespace.provider.openai"],
        )
        self.assertTrue(all(reference.reference_resolved for reference in references))
        self.assertTrue(
            all(
                reference.declared_contract_digest == MODEL_CONTRACT_DIGEST
                for reference in references
            )
        )
        records = {record.manifest.id: record for record in self.discovery.records}
        provenance = CONFORMANCE_PLUGIN_SOURCE_ROOT.parent / "plugin_catalog_provenance"
        for provider in ("provider.ollama", "provider.openai"):
            with self.subTest(provider=provider):
                receipt = json.loads((provenance / f"{provider}.json").read_bytes())
                record = records[f"ai.branespace.{provider}"]
                self.assertEqual(receipt["origin"]["plugin_root"], provider)
                self.assertEqual(receipt["fixture"]["plugin_id"], record.manifest.id)
                (manifest_file,) = (
                    file for file in receipt["fixture"]["files"] if file["path"] == "plugin.json"
                )
                self.assertEqual(
                    "sha256:" + hashlib.sha256(Path(record.manifest_path).read_bytes()).hexdigest(),
                    manifest_file["sha256"],
                )

    def test_response_root_and_top_level_field_mutation_matrix(self) -> None:
        cases = _root_cases(
            "response",
            _response_payload(),
            _response_payload(full=True),
            ("schema_version", "integer", 1, False),
            ("output", "array", [_text_block("done")], False),
            ("stop_reason", "string", "complete", True),
            ("usage", "object", {}, True),
            ("provider_trace", "object", _provider_trace(), True),
        )
        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=cases,
        )

    def test_response_block_shape_type_and_cardinality_mutation_matrix(self) -> None:
        cases = _block_cases(
            "response",
            _response_payload(),
            "output",
            block=_text_block("done"),
            text="",
            empty_allowed=True,
            single="",
            pair=("text", ""),
        )
        self._assert_differential_cases(
            schema=self.package.response_schema,
            validator=validate_model_infer_response_payload,
            cases=cases,
        )


if __name__ == "__main__":
    unittest.main()
