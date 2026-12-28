from __future__ import annotations

import base64
import copy
import hashlib
import pickle
import unittest
from uuid import uuid4

from branespace.kernel.domain.computer.resources.artifact_acquisition import (
    ComputerArtifactAcquisitionResponse,
    ComputerArtifactAcquisitionValidationError,
    require_acquisition_maximum_bytes,
)
from branespace.kernel.domain.computer.resources.artifact_acquisition_context import (
    ComputerArtifactAcquisitionContextUnavailable,
    ComputerArtifactAcquisitionProviderContext,
    seal_computer_artifact_acquisition_provider_context,
)


def _artifact(content: bytes = b"fixture") -> dict:
    return {
        "schema_version": 1,
        "outcome": "acquired",
        "artifact": {
            "display_name": "fixture.png",
            "media_type": "image/png",
            "size_bytes": len(content),
            "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
            "data_base64": base64.b64encode(content).decode("ascii"),
        },
    }


class ArtifactAcquisitionContractTests(unittest.TestCase):
    def test_snapshot_requires_exact_bytes_digest_size_and_safe_metadata(self):
        response = ComputerArtifactAcquisitionResponse(_artifact())
        response.require_maximum_bytes(7)
        for field, value in (
            ("size_bytes", True),
            ("size_bytes", 5),
            ("sha256", "sha256:" + "0" * 64),
            ("data_base64", "Zml4dHVyZQ==\n"),
            ("data_base64", "Zml4dHVyZR=="),
            ("display_name", "../fixture.png"),
            ("media_type", "image/png\nprivate"),
        ):
            invalid = _artifact()
            invalid["artifact"][field] = value
            with (
                self.subTest(field=field, value=value),
                self.assertRaises(ComputerArtifactAcquisitionValidationError),
            ):
                ComputerArtifactAcquisitionResponse(invalid)
        with self.assertRaises(ComputerArtifactAcquisitionValidationError):
            response.require_maximum_bytes(6)

    def test_fixed_unavailable_response_carries_no_partial_content(self):
        for reason in ("file_unavailable", "too_large", "cancelled", "deadline_exceeded"):
            response = ComputerArtifactAcquisitionResponse(
                {"schema_version": 1, "outcome": "unavailable", "reason": reason}
            )
            self.assertEqual(response.outcome, "unavailable")
        for reason in ([], {}, None, "private filesystem exception"):
            with (
                self.subTest(reason=reason),
                self.assertRaises(ComputerArtifactAcquisitionValidationError),
            ):
                ComputerArtifactAcquisitionResponse(
                    {"schema_version": 1, "outcome": "unavailable", "reason": reason}
                )
        with self.assertRaises(ComputerArtifactAcquisitionValidationError):
            ComputerArtifactAcquisitionResponse(
                {
                    "schema_version": 1,
                    "outcome": "unavailable",
                    "reason": "changed",
                    "artifact": _artifact()["artifact"],
                }
            )

    def test_host_limit_cannot_exceed_contract_or_be_boolean(self):
        self.assertEqual(require_acquisition_maximum_bytes(16 * 1024 * 1024), 16 * 1024 * 1024)
        for value in (True, 0, -1, 16 * 1024 * 1024 + 1, 1.5):
            with (
                self.subTest(value=value),
                self.assertRaises(ComputerArtifactAcquisitionValidationError),
            ):
                require_acquisition_maximum_bytes(value)


class ArtifactAcquisitionContextTests(unittest.TestCase):
    def test_exact_context_is_affine_immutable_and_cancellable(self):
        operation = str(uuid4())
        control = seal_computer_artifact_acquisition_provider_context(
            operation_id=operation,
            observed_monotonic_ns=100,
            deadline_monotonic_ns=1000,
            maximum_bytes=2048,
        )
        with control as context:
            self.assertIs(type(context), ComputerArtifactAcquisitionProviderContext)
            self.assertEqual((context.operation_id, context.maximum_bytes), (operation, 2048))
            self.assertFalse(context.cancellation_requested())
            control.request_cancellation()
            self.assertTrue(context.cancellation_requested())
            for action in (
                lambda: copy.copy(context),
                lambda: pickle.dumps(context),
                lambda: setattr(context, "_maximum_bytes", 1),
            ):
                with self.assertRaises((TypeError, AttributeError)):
                    action()
        with self.assertRaises(ComputerArtifactAcquisitionContextUnavailable):
            _ = context.maximum_bytes
        with self.assertRaises(ComputerArtifactAcquisitionContextUnavailable):
            control.__enter__()

    def test_context_rejects_unbounded_or_expired_deadline(self):
        for deadline in (True, 100, 120_000_000_101):
            with (
                self.subTest(deadline=deadline),
                self.assertRaises(ComputerArtifactAcquisitionValidationError),
            ):
                seal_computer_artifact_acquisition_provider_context(
                    operation_id=str(uuid4()),
                    observed_monotonic_ns=100,
                    deadline_monotonic_ns=deadline,
                    maximum_bytes=2048,
                )
