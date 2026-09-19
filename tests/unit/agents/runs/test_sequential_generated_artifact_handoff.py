from __future__ import annotations

import base64
import hashlib
import pickle
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.terminal_results import (
    _result_after_terminalization,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.execution.terminal.terminalization import (
    SequentialTerminalizationResult,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation import (
    SequentialMemoryObservation,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AgentRunArtifactDraft,
    AgentRunNativeImageArtifactDrafts,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import ImageGenerationResponse


def _id(ordinal: int) -> str:
    return f"00000000-0000-4000-8000-{ordinal:012d}"


class SequentialGeneratedArtifactHandoffTests(unittest.TestCase):
    def test_registered_strict_success_is_claimable_once_and_nonserializable(self) -> None:
        handoff = SequentialGeneratedArtifactHandoff()
        draft = _draft("generated.png", b"image bytes")
        with tempfile.TemporaryDirectory() as temporary:
            workspace = AgentSessionOperationWorkspace.prepare(
                home=ensure_home(Path(temporary) / ".branespace"),
                turn_id=_id(4),
                attachments=(),
            )
            handoff.expect(
                invocation_id=_id(1),
                operation_workspace=workspace,
            )
            self.assertIs(
                handoff.expected_operation_workspace(invocation_id=_id(1)),
                workspace,
            )

            self.assertTrue(
                handoff.publish_proven_success(
                    invocation_id=_id(1),
                    job_id=_id(2),
                    run_id=_id(3),
                    artifacts=AgentRunNativeImageArtifactDrafts((draft,)),
                )
            )
            self.assertEqual(
                handoff.claim_proven_success(
                    invocation_id=_id(1),
                    job_id=_id(2),
                    run_id=_id(3),
                ),
                (draft,),
            )
            self.assertIsNone(handoff.expected_operation_workspace(invocation_id=_id(1)))
        with self.assertRaises(RuntimeError):
            handoff.claim_proven_success(
                invocation_id=_id(1),
                job_id=_id(2),
                run_id=_id(3),
            )
        with self.assertRaises(TypeError):
            pickle.dumps(handoff)

    def test_direct_run_without_registered_conversation_retains_no_bytes(self) -> None:
        handoff = SequentialGeneratedArtifactHandoff()

        self.assertFalse(
            handoff.publish_proven_success(
                invocation_id=_id(1),
                job_id=_id(2),
                run_id=_id(3),
                artifacts=AgentRunNativeImageArtifactDrafts(
                    (_draft("generated.png", b"image bytes"),)
                ),
            )
        )
        with self.assertRaises(RuntimeError):
            handoff.claim_proven_success(
                invocation_id=_id(1),
                job_id=_id(2),
                run_id=_id(3),
            )

    def test_registered_handoff_rejects_unsealed_generated_artifact_provenance(self) -> None:
        handoff = SequentialGeneratedArtifactHandoff()
        handoff.expect(invocation_id=_id(1))

        with self.assertRaises(TypeError):
            handoff.publish_proven_success(
                invocation_id=_id(1),
                job_id=_id(2),
                run_id=_id(3),
                artifacts=(_draft("generated.png", b"image bytes"),),  # type: ignore[arg-type]
            )
        with self.assertRaises(RuntimeError):
            handoff.claim_proven_success(
                invocation_id=_id(1),
                job_id=_id(2),
                run_id=_id(3),
            )

    def test_failed_and_cancelled_runs_discard_generated_drafts_without_claiming(self) -> None:
        prepared = SimpleNamespace(
            session=SimpleNamespace(
                job=SimpleNamespace(id=_id(2)),
                run=SimpleNamespace(id=_id(3)),
            )
        )
        for state, agent_state in (("failed", "failed"), ("cancelled", "cancelled")):
            with self.subTest(state=state):
                custody = _image_custody()
                observation = SequentialMemoryObservation(
                    memory_mode="disabled",
                    identity=None,
                    original_input=("make an image",),
                    owner=None,
                    ledger=None,
                    clock=lambda: "2026-08-29T00:00:00Z",
                )
                result = _result_after_terminalization(
                    prepared=prepared,  # type: ignore[arg-type]
                    terminal=SequentialTerminalizationResult(
                        state=state,
                        reason_code=(
                            "operator_cancelled" if state == "cancelled" else "worker_failed"
                        ),
                        terminal_event_id=_id(4),
                        delegation_revision=2,
                    ),
                    observation=observation,
                    destination=None,
                    image_drafts=custody,
                )

                self.assertEqual(result.state, state)
                self.assertEqual(result.generated_artifacts, ())
                self.assertEqual(result.observation.agent_terminal_state, agent_state)
                with self.assertRaises(RuntimeError):
                    custody.claim_after_success()

    def test_success_claims_generated_drafts_after_observation_is_known(self) -> None:
        custody = _image_custody()

        result = _result_after_terminalization(
            prepared=_prepared(),  # type: ignore[arg-type]
            terminal=SequentialTerminalizationResult(
                state="succeeded",
                reason_code="provider handler returned a JSON object.",
                response={"schema_version": 1},
                terminal_event_id=_id(4),
                delegation_revision=2,
            ),
            observation=_disabled_observation(),
            destination=None,
            image_drafts=custody,
        )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.generated_artifacts[0].display_name, "generated.png")
        with self.assertRaises(RuntimeError):
            custody.claim_after_success()

    def test_outcome_unknown_discards_generated_drafts(self) -> None:
        custody = _image_custody()

        result = _result_after_terminalization(
            prepared=_prepared(),  # type: ignore[arg-type]
            terminal=SequentialTerminalizationResult(
                state="outcome_unknown",
                reason_code="terminalization_outcome_unknown",
            ),
            observation=_disabled_observation(),
            destination=None,
            image_drafts=custody,
        )

        self.assertEqual(result.state, "outcome_unknown")
        self.assertEqual(result.generated_artifacts, ())
        with self.assertRaises(RuntimeError):
            custody.claim_after_success()


def _draft(display_name: str, content: bytes) -> AgentRunArtifactDraft:
    return AgentRunArtifactDraft(
        position=1,
        display_name=display_name,
        media_type="image/png",
        content=b"\x89PNG\r\n\x1a\n" + content,
    )


def _prepared() -> SimpleNamespace:
    return SimpleNamespace(
        session=SimpleNamespace(
            job=SimpleNamespace(id=_id(2)),
            run=SimpleNamespace(id=_id(3)),
        )
    )


def _disabled_observation() -> SequentialMemoryObservation:
    return SequentialMemoryObservation(
        memory_mode="disabled",
        identity=None,
        original_input=("make an image",),
        owner=None,
        ledger=None,
        clock=lambda: "2026-08-29T00:00:00Z",
    )


def _image_custody() -> SequentialImageDraftCustody:
    content = b"\x89PNG\r\n\x1a\nexact generated bytes"
    display_name = "generated.png"
    response = ImageGenerationResponse.from_payload(
        {
            "schema_version": 2,
            "image": {
                "display_name": display_name,
                "media_type": "image/png",
                "encoding": "base64_chunks",
                "data_base64_chunks": [base64.b64encode(content).decode("ascii")],
                "size_bytes": len(content),
                "sha256": f"sha256:{hashlib.sha256(content).hexdigest()}",
            },
            "provider_trace": {
                "provider_id": "ai.example.image.default",
                "provider_plugin_id": "ai.example.image",
                "request_schema": "image.generate.request.v2",
                "response_schema": "image.generate.response.v2",
            },
        }
    )
    custody = SequentialImageDraftCustody()
    if not custody.reserve(display_name):
        raise AssertionError("test image name was not reserved")
    custody.retain_reserved(response)
    return custody


if __name__ == "__main__":
    unittest.main()
