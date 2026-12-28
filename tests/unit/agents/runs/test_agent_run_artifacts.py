from __future__ import annotations

import base64
import unittest

from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunArtifactProviderResult,
    AgentRunArtifactResponse,
    AgentRunNativeImageArtifactDrafts,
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

    def test_provider_result_rejects_invalid_artifacts(self) -> None:
        valid = {
            "display_name": "report.pdf",
            "media_type": "application/pdf",
            "content_base64": "",
        }
        oversized = base64.b64encode(b"x" * 786_433).decode("ascii")
        for label, artifacts, reason in (
            ("missing padding", [dict(valid, content_base64="YQ")], "content is invalid"),
            ("noncanonical", [dict(valid, content_base64="YR==")], "not canonical base64"),
            ("duplicate", [valid, valid], "display names must be unique"),
            ("traversal", [dict(valid, display_name="../report.pdf")], "display name is invalid"),
            (
                "parameters",
                [dict(valid, media_type="application/pdf;charset=utf-8")],
                "media type is invalid",
            ),
            ("oversized", [dict(valid, content_base64=oversized)], "content is invalid"),
        ):
            with (
                self.subTest(case=label),
                self.assertRaisesRegex(AgentRunContractValidationError, reason),
            ):
                AgentRunArtifactProviderResult.from_payload(
                    {
                        "schema_version": 1,
                        "output": [{"type": "text", "text": "Created."}],
                        "artifacts": artifacts,
                    }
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


def _png_of_size(size: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + (b"x" * (size - 8))


if __name__ == "__main__":
    unittest.main()
