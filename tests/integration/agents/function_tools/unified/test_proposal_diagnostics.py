"""Proposal diagnostics identify closed stages without retaining rejected content."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.unified_execution.catalogue import (
    bound_operation_definitions,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.app.services.agents.tools.unified_execution.diagnostics import (
    report_proposal_rejection,
)
from branespace.kernel.domain.models.model_inference_tools import ModelUnifiedToolProposal
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationContractValidationError,
)
from tests.contract.tools.agent.test_definition_validation_work import binding_set

LOGGER = "branespace.app.services.agents.tools.unified_execution.diagnostics"
OWNER = "branespace.app.services.agents.tools.unified_execution.custody.ImageGenerationRequest"
PRIVATE = "private content must not reach diagnostics"


class UnifiedProposalDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.move = str(uuid4())
        self.custody = RunOperationCustody(
            saved_bindings=binding_set(("remote",)),
            run_binding_digest="sha256:" + "a" * 64,
            operations=bound_operation_definitions(
                computer=False, image=True, web=False, acquisition=False, skills=False
            ),
            image_model_id="fixture-image",
        )
        self.addCleanup(self.custody.close)

    def admit(self, arguments):
        return self.custody.admit(
            proposal=ModelUnifiedToolProposal("operation_0002", arguments),
            source_model_move_id=self.move,
            selected_entry_count=0,
        )

    def assert_stage(self, records, stage, reason=None):
        suffix = f" reason={reason or 'image_request_invalid'}" if stage == "image_owner" else ""
        self.assertEqual(
            [record.getMessage() for record in records],
            [f"agent_tool_proposal_rejected model_move={self.move} stage={stage}{suffix}"],
        )
        self.assertTrue(all(record.exc_info is None for record in records))
        self.assertNotIn(PRIVATE, repr(records))

    def test_json_schema_and_owner_rejections_report_only_fixed_stage_and_move(self):
        cases = (
            ('{"prompt":"' + PRIVATE + '"', "arguments_json", None),
            (json.dumps({"prompt": PRIVATE, "filename": PRIVATE}), "arguments_schema", None),
            (
                json.dumps({"prompt": PRIVATE, "display_name": PRIVATE + ".svg"}),
                "image_owner",
                "filename_raster_suffix",
            ),
        )
        for arguments, stage, reason in cases:
            with self.subTest(stage=stage), self.assertLogs(LOGGER) as logs:
                with self.assertRaises(ValueError):
                    self.admit(arguments)
                self.assert_stage(logs.records, stage, reason)
                self.assertEqual(self.custody.merge(()), ())

    def test_owner_exception_details_are_neither_logged_nor_replaced(self):
        error = ValueError(PRIVATE)
        arguments = json.dumps({"prompt": PRIVATE, "display_name": "synthetic.png"})
        with (
            patch(OWNER + ".from_payload", side_effect=error),
            self.assertLogs(LOGGER) as logs,
            self.assertRaises(ValueError) as raised,
        ):
            self.admit(arguments)
        self.assertIs(raised.exception, error)
        self.assert_stage(logs.records, "image_owner")

    def test_valid_image_stays_quiet_and_pending_state_has_its_own_stage(self):
        arguments = json.dumps({"prompt": PRIVATE, "display_name": "synthetic.png"})
        with self.assertNoLogs(LOGGER):
            result = self.admit(arguments)
        self.assertEqual(result["operation"], "image.generate")
        with self.assertLogs(LOGGER) as logs, self.assertRaises(ValueError):
            self.admit(arguments)
        self.assert_stage(logs.records, "admission_state")

    def test_unvalidated_identity_or_stage_cannot_enter_logs(self):
        with self.assertNoLogs(LOGGER):
            report_proposal_rejection(source_model_move_id=PRIVATE, stage="image_owner")
            report_proposal_rejection(source_model_move_id=self.move, stage=PRIVATE)
            report_proposal_rejection(source_model_move_id=[], stage="image_owner")

    def test_diagnostic_failure_cannot_replace_the_original_rejection(self):
        error = ValueError(PRIVATE)
        arguments = json.dumps({"prompt": PRIVATE, "display_name": "synthetic.png"})
        with (
            patch(OWNER + ".from_payload", side_effect=error),
            patch(LOGGER + "._LOGGER.warning", side_effect=RuntimeError("logger unavailable")),
            self.assertRaises(ValueError) as raised,
        ):
            self.admit(arguments)
        self.assertIs(raised.exception, error)

    def test_non_validation_owner_failure_is_not_reclassified(self):
        error = RuntimeError(PRIVATE)
        arguments = json.dumps({"prompt": PRIVATE, "display_name": "synthetic.png"})
        with (
            patch(OWNER + ".from_payload", side_effect=error),
            self.assertNoLogs(LOGGER),
            self.assertRaises(RuntimeError) as raised,
        ):
            self.admit(arguments)
        self.assertIs(raised.exception, error)

    def test_hostile_and_unrecognized_exception_reason_fields_never_enter_logs(self):
        class HostileError(ValueError):
            @property
            def reason_code(self):
                raise AssertionError("arbitrary exception metadata was read")

            def __str__(self):
                raise AssertionError("arbitrary exception text was read")

        class HostileValue:
            def __str__(self):
                raise AssertionError("arbitrary reason was formatted")

        arguments = json.dumps({"prompt": PRIVATE, "display_name": "synthetic.png"})
        errors = [HostileError(PRIVATE)]
        missing_reason = ImageGenerationContractValidationError(PRIVATE)
        del missing_reason.reason_code
        errors.append(missing_reason)
        for reason in (PRIVATE, [], HostileValue()):
            error = ImageGenerationContractValidationError(PRIVATE)
            error.reason_code = reason
            errors.append(error)
        for error in errors:
            with (
                self.subTest(kind=type(error).__name__),
                patch(OWNER + ".from_payload", side_effect=error),
                self.assertLogs(LOGGER) as logs,
                self.assertRaises(ValueError) as raised,
            ):
                self.admit(arguments)
            self.assertIs(raised.exception, error)
            self.assert_stage(logs.records, "image_owner")

    def test_reason_is_ignored_outside_the_image_owner_stage(self):
        with self.assertLogs(LOGGER) as logs:
            report_proposal_rejection(
                source_model_move_id=self.move, stage="arguments_json", reason_code=PRIVATE
            )
        self.assert_stage(logs.records, "arguments_json")
