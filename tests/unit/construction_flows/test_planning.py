from __future__ import annotations

import unittest

from branespace.kernel.domain.construction_flows.primitives import (
    MAX_CONSTRUCTION_STAGES,
    ConstructionExecutionId,
    ConstructionFlowValidationError,
    ConstructionOperationId,
    ConstructionPlanReason,
    ConstructionPlanState,
)
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy

from .fixtures import make_request


class ConstructionPlanPolicyTests(unittest.TestCase):
    def test_selected_stage_requires_source_port_support(self) -> None:
        preparation = ConstructionPlanPolicy.prepare(
            make_request(stage_count=1, source_supports_port=False)
        )

        self.assertIs(preparation.state, ConstructionPlanState.BLOCKED)
        self.assertIs(preparation.reason, ConstructionPlanReason.SOURCE_PORT_CLOSED)
        self.assertIsNone(preparation.plan)

    def test_process_local_ids_are_log_safe_and_stage_count_is_bounded(self) -> None:
        for constructor in (ConstructionOperationId, ConstructionExecutionId):
            with (
                self.subTest(constructor=constructor.__name__),
                self.assertRaises(ConstructionFlowValidationError),
            ):
                constructor("safe-prefix\nforged-log-line")

        with self.assertRaises(ConstructionFlowValidationError):
            make_request(stage_count=MAX_CONSTRUCTION_STAGES + 1)

        rejected_secret = "secret\ud800value"
        with self.assertRaises(ConstructionFlowValidationError) as captured:
            ConstructionOperationId(rejected_secret)
        self.assertNotIn("secret", str(captured.exception))
        self.assertIsNone(captured.exception.__cause__)


if __name__ == "__main__":
    unittest.main()
