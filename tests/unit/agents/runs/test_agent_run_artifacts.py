from __future__ import annotations

import base64
import unittest

from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
    AgentRunArtifactDraft,
    AgentRunArtifactProviderResult,
    AgentRunArtifactPublication,
    AgentRunArtifactResponse,
    AgentRunNativeImageArtifactDrafts,
    validate_agent_run_artifact_drafts,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AgentRunContractValidationError,
)


class AgentRunArtifactContractTests(unittest.TestCase):
    def test_provider_result_decodes_exact_bounded_artifact_and_builds_public_response(
        self,
    ) -> None:
        pdf = b"%PDF-1.4\n%%EOF\n"
        provider = AgentRunArtifactProviderResult.from_payload(
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "Created the PDF."}],
                "artifacts": [
                    {
                        "display_name": "john-von-neumann.pdf",
                        "media_type": "application/pdf",
                        "content_base64": base64.b64encode(pdf).decode("ascii"),
                    }
                ],
            }
        )

        self.assertEqual(provider.text_outputs, ("Created the PDF.",))
        self.assertEqual(provider.artifacts[0].content, pdf)
        response = AgentRunArtifactResponse.from_result(
            job_id="job-id",
            run_id="run-id",
            move_id="move-id",
            provider_result=provider,
        )
        self.assertEqual(response.artifacts, provider.artifacts)
        self.assertEqual(response.payload["job_id"], "job-id")

    def test_provider_result_rejects_noncanonical_base64_and_duplicate_names(self) -> None:
        valid = {
            "display_name": "report.pdf",
            "media_type": "application/pdf",
            "content_base64": "",
        }
        invalid_payloads = (
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "Created."}],
                "artifacts": [{**valid, "content_base64": "YQ"}],
            },
            {
                "schema_version": 1,
                "output": [{"type": "text", "text": "Created."}],
                "artifacts": [valid, valid],
            },
        )
        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(AgentRunContractValidationError):
                AgentRunArtifactProviderResult.from_payload(payload)

    def test_provider_result_rejects_unsafe_names_media_parameters_and_oversize(self) -> None:
        invalid_artifacts = (
            {
                "display_name": "../report.pdf",
                "media_type": "application/pdf",
                "content_base64": "",
            },
            {
                "display_name": "report.pdf",
                "media_type": "application/pdf;charset=utf-8",
                "content_base64": "",
            },
            {
                "display_name": "report.pdf",
                "media_type": "application/pdf",
                "content_base64": base64.b64encode(b"x" * 786_433).decode("ascii"),
            },
        )
        for artifact in invalid_artifacts:
            with (
                self.subTest(artifact=artifact),
                self.assertRaises(AgentRunContractValidationError),
            ):
                AgentRunArtifactProviderResult.from_payload(
                    {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "Created."}],
                        "artifacts": [artifact],
                    }
                )

    def test_in_process_drafts_require_exact_integer_positions(self) -> None:
        with self.assertRaises(AgentRunContractValidationError):
            validate_agent_run_artifact_drafts(
                (
                    AgentRunArtifactDraft(
                        position=True,  # type: ignore[arg-type]
                        display_name="generated.png",
                        media_type="image/png",
                        content=b"image",
                    ),
                )
            )

    def test_generic_draft_limit_remains_exactly_786432_bytes(self) -> None:
        exact = AgentRunArtifactDraft(
            position=1,
            display_name="generic.bin",
            media_type="application/octet-stream",
            content=b"x" * AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
        )

        self.assertEqual(validate_agent_run_artifact_drafts((exact,)), (exact,))
        with self.assertRaises(AgentRunContractValidationError):
            validate_agent_run_artifact_drafts(
                (
                    AgentRunArtifactDraft(
                        position=1,
                        display_name="generated.png",
                        media_type="image/png",
                        content=_png_of_size(AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES + 1),
                    ),
                )
            )

    def test_native_image_draft_accepts_eight_mebibytes_and_rejects_plus_one(self) -> None:
        exact = AgentRunArtifactDraft(
            position=1,
            display_name="generated.png",
            media_type="image/png",
            content=_png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
        )

        self.assertEqual(AgentRunNativeImageArtifactDrafts((exact,)), (exact,))
        with self.assertRaises(AgentRunContractValidationError):
            AgentRunNativeImageArtifactDrafts(
                (
                    AgentRunArtifactDraft(
                        position=1,
                        display_name="generated.png",
                        media_type="image/png",
                        content=_png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES + 1),
                    ),
                )
            )

    def test_native_image_drafts_reject_label_suffix_and_signature_spoofing(self) -> None:
        invalid = (
            AgentRunArtifactDraft(1, "generated.jpg", "image/png", _png_of_size(16)),
            AgentRunArtifactDraft(1, "generated.png", "image/png", b"not-a-png"),
            AgentRunArtifactDraft(1, "generated.png", "application/octet-stream", b"x"),
        )
        for draft in invalid:
            with self.subTest(draft=draft), self.assertRaises(AgentRunContractValidationError):
                AgentRunNativeImageArtifactDrafts((draft,))

    def test_publication_revalidates_even_a_bypassed_native_wrapper(self) -> None:
        invalid = AgentRunArtifactDraft(1, "generated.png", "image/png", b"not-a-png")
        bypassed = tuple.__new__(AgentRunNativeImageArtifactDrafts, (invalid,))

        with self.assertRaises(AgentRunContractValidationError):
            AgentRunArtifactPublication(
                generic_artifacts=(),
                native_image_artifacts=bypassed,
            )


def _png_of_size(size: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + (b"x" * (size - 8))


if __name__ == "__main__":
    unittest.main()
