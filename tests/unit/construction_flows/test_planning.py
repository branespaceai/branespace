from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.kernel.domain.construction_flows.plans import ConstructionPlanRequest
from branespace.kernel.domain.construction_flows.primitives import (
    MAX_CONSTRUCTION_STAGES,
    ConstructionExecutionId,
    ConstructionFlowValidationError,
    ConstructionOperationId,
    ConstructionPlanReason,
    ConstructionPlanState,
)
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy

from .fixtures import PORT, TRANSFORM, contract, make_request


class ConstructionPlanPolicyTests(unittest.TestCase):
    def test_arbitrary_namespaced_versioned_contracts_seal_in_explicit_order(self) -> None:
        request = make_request(stage_count=2)

        first = ConstructionPlanPolicy.prepare(request)
        second = ConstructionPlanPolicy.prepare(request)

        self.assertIs(first.state, ConstructionPlanState.READY)
        self.assertIs(first.reason, ConstructionPlanReason.READY)
        self.assertIsNotNone(first.plan)
        self.assertEqual(first.plan, second.plan)
        self.assertEqual(
            tuple(stage.selection.ordinal for stage in first.plan.stages),
            (1, 2),
        )
        self.assertEqual(first.plan.port.port_contract, PORT)
        self.assertEqual(
            first.plan.port.port_contract.contract_id,
            "org.example.flow.public_text.before_disclosure.v17",
        )

    def test_zero_stage_plan_does_not_require_source_port_support(self) -> None:
        preparation = ConstructionPlanPolicy.prepare(
            make_request(stage_count=0, source_supports_port=False)
        )

        self.assertIs(preparation.state, ConstructionPlanState.READY)
        self.assertEqual(preparation.plan.stages, ())

    def test_selected_stage_requires_source_port_support(self) -> None:
        preparation = ConstructionPlanPolicy.prepare(
            make_request(stage_count=1, source_supports_port=False)
        )

        self.assertIs(preparation.state, ConstructionPlanState.BLOCKED)
        self.assertIs(preparation.reason, ConstructionPlanReason.SOURCE_PORT_CLOSED)
        self.assertIsNone(preparation.plan)

    def test_exact_plan_mismatches_are_blocked_before_sealing(self) -> None:
        base = make_request(stage_count=2)
        other_port = contract("org.example.flow.other.before_disclosure.v1")
        other_subject = contract("org.example.subject.other.v1")
        other_sink = contract("org.example.sink.other.v1")
        other_protocol = contract("org.example.transform.other.v1")
        cases: tuple[tuple[ConstructionPlanReason, ConstructionPlanRequest], ...] = (
            (
                ConstructionPlanReason.PROFILE_PORT_MISMATCH,
                replace(base, profile_port_contract=other_port),
            ),
            (
                ConstructionPlanReason.SOURCE_SUBJECT_MISMATCH,
                replace(base, source=replace(base.source, subject_contract=other_subject)),
            ),
            (
                ConstructionPlanReason.PORT_SINK_MISMATCH,
                replace(base, sink=replace(base.sink, sink_contract=other_sink)),
            ),
            (
                ConstructionPlanReason.STAGE_ORDINAL_INVALID,
                replace(base, stages=(replace(base.stages[0], ordinal=2), base.stages[1])),
            ),
            (
                ConstructionPlanReason.STAGE_ID_DUPLICATE,
                replace(
                    base,
                    stages=(
                        base.stages[0],
                        replace(base.stages[1], stage_id=base.stages[0].stage_id),
                    ),
                ),
            ),
            (
                ConstructionPlanReason.OPERATOR_PROTOCOL_MISMATCH,
                replace(
                    base,
                    stages=(
                        replace(
                            base.stages[0],
                            operator=replace(
                                base.stages[0].operator,
                                transform_protocol=other_protocol,
                            ),
                        ),
                        base.stages[1],
                    ),
                ),
            ),
            (
                ConstructionPlanReason.OPERATOR_SUBJECT_MISMATCH,
                replace(
                    base,
                    stages=(
                        replace(
                            base.stages[0],
                            operator=replace(
                                base.stages[0].operator,
                                output_subject_contract=other_subject,
                            ),
                        ),
                        base.stages[1],
                    ),
                ),
            ),
            (
                ConstructionPlanReason.GATE_SUBJECT_MISMATCH,
                replace(base, gate=replace(base.gate, subject_contract=other_subject)),
            ),
            (
                ConstructionPlanReason.SINK_SUBJECT_MISMATCH,
                replace(base, sink=replace(base.sink, subject_contract=other_subject)),
            ),
        )

        for expected_reason, request in cases:
            with self.subTest(reason=expected_reason.value):
                preparation = ConstructionPlanPolicy.prepare(request)
                self.assertIs(preparation.state, ConstructionPlanState.BLOCKED)
                self.assertIs(preparation.reason, expected_reason)
                self.assertIsNone(preparation.plan)

        self.assertEqual(base.port.transform_protocol, TRANSFORM)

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
