from __future__ import annotations

import unittest
from collections.abc import Mapping

from branespace.app.services.construction_flows.json_custody import (
    _freeze_bounded_json_object,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionFlowValidationError,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

_MAX_SUBJECT_BLOCKS = 4_096
_MAX_SUBJECT_NODES = 12_291


def _budget(*, max_nodes: int = _MAX_SUBJECT_NODES) -> CapabilityContractInstanceValidationBudget:
    return CapabilityContractInstanceValidationBudget(
        max_nodes=max_nodes,
        max_depth=4,
        max_string_utf8_bytes=1_048_576,
        max_array_items=_MAX_SUBJECT_BLOCKS,
        max_integer_bits=64,
    )


def _subject(block_count: int) -> dict[str, object]:
    return {
        "schema_version": 1,
        "blocks": [
            {
                "type": "text",
                "text": "",
            }
            for _ in range(block_count)
        ],
    }


class ConstructionJsonCustodyTests(unittest.TestCase):
    def test_exact_4096_block_subject_fits_the_application_node_ceiling(self) -> None:
        frozen = _freeze_bounded_json_object(
            _subject(_MAX_SUBJECT_BLOCKS),
            budget=_budget(),
        )

        self.assertEqual(frozen["schema_version"], 1)
        blocks = frozen["blocks"]
        self.assertIsInstance(blocks, FrozenJsonArray)
        if not isinstance(blocks, FrozenJsonArray):
            self.fail("subject blocks were not frozen")
        self.assertEqual(len(blocks), _MAX_SUBJECT_BLOCKS)
        for block in blocks:
            self.assertIsInstance(block, Mapping)
            self.assertEqual(block["type"], "text")
            self.assertEqual(block["text"], "")

    def test_one_node_over_the_subject_ceiling_fails_closed(self) -> None:
        value = _subject(_MAX_SUBJECT_BLOCKS)
        value["overflow"] = None

        with self.assertRaises(ConstructionFlowValidationError):
            _freeze_bounded_json_object(value, budget=_budget())

    def test_one_block_over_the_array_ceiling_fails_closed(self) -> None:
        with self.assertRaises(ConstructionFlowValidationError):
            _freeze_bounded_json_object(
                _subject(_MAX_SUBJECT_BLOCKS + 1),
                budget=_budget(),
            )

    def test_budget_above_the_application_node_ceiling_is_rejected(self) -> None:
        with self.assertRaises(ConstructionFlowValidationError):
            _freeze_bounded_json_object(
                _subject(0),
                budget=_budget(max_nodes=_MAX_SUBJECT_NODES + 1),
            )


if __name__ == "__main__":
    unittest.main()
