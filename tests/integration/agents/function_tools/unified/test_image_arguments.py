"""Owner image constraints precede pending operation custody."""

import json
import unittest
from uuid import uuid4

from branespace.app.services.agents.tools.unified_execution.catalogue import (
    bound_operation_definitions,
)
from branespace.app.services.agents.tools.unified_execution.custody import RunOperationCustody
from branespace.kernel.domain.models.model_inference_tools import ModelUnifiedToolProposal
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    ImageGenerationContractValidationError,
    ImageGenerationRequest,
)
from tests.contract.tools.agent.test_definition_validation_work import binding_set


class UnifiedImageArgumentsTests(unittest.TestCase):
    def custody(self, *, image_model_id="fixture-image"):
        custody = RunOperationCustody(
            saved_bindings=binding_set(("remote",)),
            run_binding_digest="sha256:" + "a" * 64,
            operations=bound_operation_definitions(
                computer=False, image=True, web=False, acquisition=False, skills=False
            ),
            image_model_id=image_model_id,
        )
        self.addCleanup(custody.close)
        return custody

    def propose(self, custody, name, *, prompt="Synthetic image"):
        return custody.admit(
            proposal=ModelUnifiedToolProposal(
                "operation_0002", json.dumps({"prompt": prompt, "display_name": name})
            ),
            source_model_move_id=str(uuid4()),
            selected_entry_count=0,
        )

    def test_invalid_owner_names_do_not_poison_custody_or_rewrite_arguments(self):
        for name in (
            "image",
            "image.svg",
            "/tmp/image.png",
            "../image.png",
            "folder\\image.png",
            " image.png",
            "image.png ",
            "image\x00.png",
            "image\u202e.png",
            "e\u0301.png",
            "é" * 126 + ".png",
        ):
            with self.subTest(name=name):
                custody = self.custody()
                with self.assertRaises(ValueError):
                    self.propose(custody, name)
                self.assertEqual(custody.merge(()), ())
                frame = self.propose(custody, "repaired.png")
                self.assertEqual(
                    json.loads(frame["arguments_canonical_json"])["display_name"], "repaired.png"
                )

    def test_valid_raster_names_remain_exact_including_case_and_unicode_boundary(self):
        for name in (
            "image.png",
            "image.jpg",
            "image.jpeg",
            "image.webp",
            "IMAGE.PNG",
            "é" * 125 + "a.png",
        ):
            with self.subTest(name=name):
                frame = self.propose(self.custody(), name)
                self.assertEqual(
                    json.loads(frame["arguments_canonical_json"])["display_name"], name
                )

    def test_missing_bound_image_model_fails_composition(self):
        for model in (None, "", 123):
            with self.subTest(model=model), self.assertRaisesRegex(ValueError, "bound_image_model"):
                self.custody(image_model_id=model)

    def test_owner_reasons_are_closed_and_do_not_change_filename_admission(self):
        cases = (
            (123, "filename_type"),
            ("", "filename_empty"),
            ("e\u0301.png", "filename_not_nfc"),
            (" image.png", "filename_padded"),
            ("image.png ", "filename_padded"),
            ("../image.png", "filename_not_basename"),
            ("folder\\image.png", "filename_not_basename"),
            ("image\x00.png", "filename_non_printable"),
            ("image\u202e.png", "filename_non_printable"),
            ("image.svg", "filename_raster_suffix"),
            ("image", "filename_raster_suffix"),
            ("é" * 126 + ".png", "filename_utf8_limit"),
        )
        for name, reason in cases:
            with (
                self.subTest(reason=reason),
                self.assertRaises(ImageGenerationContractValidationError) as raised,
            ):
                ImageGenerationRequest.from_payload(
                    {
                        "schema_version": 2,
                        "prompt": "Synthetic image",
                        "display_name": name,
                        "model": {"requested_model_id": "fixture-image"},
                    }
                )
            self.assertEqual(raised.exception.reason_code, reason)
        self.assertIsNone(
            ImageGenerationContractValidationError("private", reason_code="private").reason_code
        )
