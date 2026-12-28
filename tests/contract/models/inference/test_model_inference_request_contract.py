from __future__ import annotations

import unittest

from branespace.kernel.domain.models.model_inference import (
    validate_model_infer_request_payload,
)
from tests.contract.models.inference.model_inference_contract_fixture import (
    _ModelInferenceContractCase,
)
from tests.support.models.inference_contract_vectors import (
    DifferentialCase,
    _block_cases,
    _json_type_matrix,
    _replace_path,
    _request_payload,
    _root_cases,
    _text_block,
)


class ModelInferenceRequestContractTests(_ModelInferenceContractCase):
    def test_request_root_and_top_level_field_mutation_matrix(self) -> None:
        cases = _root_cases(
            "request",
            _request_payload(),
            _request_payload(full=True),
            ("schema_version", "integer", 1, False),
            ("input", "array", [_text_block()], False),
            ("generation", "object", {}, True),
            ("model", "object", {}, True),
            ("metadata", "object", {}, True),
        )
        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_block_shape_type_and_cardinality_mutation_matrix(self) -> None:
        cases = _block_cases(
            "request",
            _request_payload(),
            "input",
            block=_text_block(),
            text="hello",
            empty_allowed=False,
            single="one",
            pair=("one", "two"),
        )
        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_generation_model_and_metadata_mutation_matrix(self) -> None:
        base = _request_payload(full=True)
        cases = [
            *_json_type_matrix(
                base,
                (
                    "request.generation.max_output_tokens",
                    ("generation", "max_output_tokens"),
                    "integer",
                    1,
                ),
                (
                    "request.model.requested_model_id",
                    ("model", "requested_model_id"),
                    "string",
                    "model.one",
                ),
            ),
            DifferentialCase(
                "request.generation.empty",
                _replace_path(base, ("generation",), {}),
                True,
            ),
            DifferentialCase(
                "request.generation.extra",
                _replace_path(
                    base,
                    ("generation",),
                    {"max_output_tokens": 64, "temperature": 0},
                ),
                False,
            ),
            DifferentialCase(
                "request.model.empty",
                _replace_path(base, ("model",), {}),
                True,
            ),
            DifferentialCase(
                "request.model.extra",
                _replace_path(
                    base,
                    ("model",),
                    {
                        "requested_model_id": "model.one",
                        "provider_id": "provider.one",
                    },
                ),
                False,
            ),
            DifferentialCase("request.metadata.empty", base, True),
            DifferentialCase(
                "request.metadata.extra",
                _replace_path(base, ("metadata",), {"correlation_id": "one"}),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )


if __name__ == "__main__":
    unittest.main()
