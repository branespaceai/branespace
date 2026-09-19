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
    _json_type_matrix,
    _remove_path,
    _replace_path,
    _request_payload,
    _root_json_type_matrix,
    _text_block,
)


class ModelInferenceRequestContractTests(_ModelInferenceContractCase):
    def test_request_root_and_top_level_field_mutation_matrix(self) -> None:
        full = _request_payload(full=True)
        cases = [
            *_root_json_type_matrix(name="request", accepted_object=full),
            *_json_type_matrix(
                name="request.schema_version",
                base=full,
                path=("schema_version",),
                accepted_type="integer",
                accepted_value=1,
            ),
            *_json_type_matrix(
                name="request.input",
                base=full,
                path=("input",),
                accepted_type="array",
                accepted_value=[_text_block()],
            ),
            *_json_type_matrix(
                name="request.generation",
                base=full,
                path=("generation",),
                accepted_type="object",
                accepted_value={},
            ),
            *_json_type_matrix(
                name="request.model",
                base=full,
                path=("model",),
                accepted_type="object",
                accepted_value={},
            ),
            *_json_type_matrix(
                name="request.metadata",
                base=full,
                path=("metadata",),
                accepted_type="object",
                accepted_value={},
            ),
            DifferentialCase("request.minimal", _request_payload(), True),
            DifferentialCase("request.full", full, True),
            DifferentialCase(
                "request.missing.schema_version",
                _remove_path(full, ("schema_version",)),
                False,
            ),
            DifferentialCase("request.missing.input", _remove_path(full, ("input",)), False),
            DifferentialCase(
                "request.missing.generation",
                _remove_path(full, ("generation",)),
                True,
            ),
            DifferentialCase("request.missing.model", _remove_path(full, ("model",)), True),
            DifferentialCase(
                "request.missing.metadata",
                _remove_path(full, ("metadata",)),
                True,
            ),
            DifferentialCase(
                "request.extra",
                {**full, "extra": None},
                False,
            ),
            DifferentialCase(
                "request.schema_version.wrong_integer",
                _replace_path(full, ("schema_version",), 2),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_block_shape_type_and_cardinality_mutation_matrix(self) -> None:
        base = _request_payload()
        cases = [
            *_json_type_matrix(
                name="request.input.block",
                base=base,
                path=("input", 0),
                accepted_type="object",
                accepted_value=_text_block(),
            ),
            *_json_type_matrix(
                name="request.input.block.type",
                base=base,
                path=("input", 0, "type"),
                accepted_type="string",
                accepted_value="text",
            ),
            *_json_type_matrix(
                name="request.input.block.text",
                base=base,
                path=("input", 0, "text"),
                accepted_type="string",
                accepted_value="hello",
            ),
            DifferentialCase("request.input.cardinality=0", {**base, "input": []}, False),
            DifferentialCase(
                "request.input.cardinality=1",
                {**base, "input": [_text_block("one")]},
                True,
            ),
            DifferentialCase(
                "request.input.cardinality=2",
                {**base, "input": [_text_block("one"), _text_block("two")]},
                True,
            ),
            DifferentialCase(
                "request.input.cardinality=17",
                {**base, "input": [_text_block(str(index)) for index in range(17)]},
                True,
            ),
            DifferentialCase(
                "request.input.block.missing.type",
                _remove_path(base, ("input", 0, "type")),
                False,
            ),
            DifferentialCase(
                "request.input.block.missing.text",
                _remove_path(base, ("input", 0, "text")),
                False,
            ),
            DifferentialCase(
                "request.input.block.extra",
                _replace_path(base, ("input", 0), {**_text_block(), "extra": None}),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.empty",
                _replace_path(base, ("input", 0, "type"), ""),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.wrong",
                _replace_path(base, ("input", 0, "type"), "image"),
                False,
            ),
            DifferentialCase(
                "request.input.block.type.case_changed",
                _replace_path(base, ("input", 0, "type"), "Text"),
                False,
            ),
            DifferentialCase(
                "request.input.block.text.empty",
                _replace_path(base, ("input", 0, "text"), ""),
                False,
            ),
        ]

        self._assert_differential_cases(
            schema=self.package.request_schema,
            validator=validate_model_infer_request_payload,
            cases=cases,
        )

    def test_request_generation_model_and_metadata_mutation_matrix(self) -> None:
        base = _request_payload(full=True)
        cases = [
            *_json_type_matrix(
                name="request.generation.max_output_tokens",
                base=base,
                path=("generation", "max_output_tokens"),
                accepted_type="integer",
                accepted_value=1,
            ),
            *_json_type_matrix(
                name="request.model.requested_model_id",
                base=base,
                path=("model", "requested_model_id"),
                accepted_type="string",
                accepted_value="model.one",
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
