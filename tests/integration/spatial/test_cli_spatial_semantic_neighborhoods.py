from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodResult,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.substrate.cli import LocalCliTestCase

FOCUS_SESSION_ID = "bba74cb5-8104-4732-a9d0-63fd624b88b2"
FOCUS_TURN_ID = "52731a1b-fe77-4613-b109-6039d1f9f5f5"
FOCUS_MESSAGE_ID = "f72d8ad6-e754-4919-bbc4-c2191225345c"
TARGET_SESSION_ID = "97ea1dc4-0f90-4d84-a01f-962ca48debc4"
TARGET_TURN_ID = "0f179833-8685-481f-8520-3f44ed17af99"
TARGET_MESSAGE_ID = "72c8bf43-76c7-42fe-9455-ef75a52e3868"


def _ready_result() -> SpatialSemanticNeighborhoodResult:
    return SpatialSemanticNeighborhoodResult(
        schema_id="spatial.semantic_neighborhood.v1",
        schema_version=1,
        state="ready",
        reason_code=None,
        reason=None,
        focus_session_id=FOCUS_SESSION_ID,
        focus_turn_id=FOCUS_TURN_ID,
        source_watermark=37,
        provider=SpatialSemanticNeighborhoodProvider(
            provider_id="ai.branespace.spatial.semantic_neighborhood_rank.default",
            provider_plugin_id="ai.branespace.spatial.semantic_neighborhood_rank",
            capability_name="spatial.semantic_neighborhood.rank",
        ),
        truncated=False,
        nodes=(
            SpatialSemanticNeighborhoodNode(
                brane_id=FOCUS_MESSAGE_ID,
                session_id=FOCUS_SESSION_ID,
                turn_id=FOCUS_TURN_ID,
                role="user",
                title="Focus session",
                summary="Who was John von Neumann?",
                created_at="2026-08-24T08:00:00Z",
                source_event_sequence=35,
                is_focus=True,
            ),
            SpatialSemanticNeighborhoodNode(
                brane_id=TARGET_MESSAGE_ID,
                session_id=TARGET_SESSION_ID,
                turn_id=TARGET_TURN_ID,
                role="assistant",
                title="Related mathematicians",
                summary="Von Neumann made foundational contributions.",
                created_at="2026-08-24T08:01:00Z",
                source_event_sequence=37,
                is_focus=False,
            ),
        ),
        edges=(
            SpatialSemanticNeighborhoodEdge(
                source_brane_id=FOCUS_MESSAGE_ID,
                target_brane_id=TARGET_MESSAGE_ID,
                kind="semantic_similarity",
                score=0.875,
                rank=1,
            ),
        ),
    )


def _non_ready_result(
    *,
    state: str,
    reason_code: str,
    provider_plugin_id: str | None,
) -> SpatialSemanticNeighborhoodResult:
    ready = _ready_result()
    return SpatialSemanticNeighborhoodResult(
        schema_id=ready.schema_id,
        schema_version=ready.schema_version,
        state=state,
        reason_code=reason_code,
        reason="Bounded transport-neutral spatial result.",
        focus_session_id=ready.focus_session_id,
        focus_turn_id=None,
        source_watermark=ready.source_watermark,
        provider=SpatialSemanticNeighborhoodProvider(
            provider_id="ai.branespace.spatial.local_lexical.default",
            provider_plugin_id=provider_plugin_id,
            capability_name="spatial.semantic_neighborhood.rank",
        ),
        truncated=False,
        nodes=ready.nodes[:1],
        edges=(),
    )


class SpatialSemanticNeighborhoodCliTests(LocalCliTestCase):
    def test_neighborhood_delegates_to_transport_neutral_service(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            app_home = Path(temp_dir) / "home"
            first_source = Path(temp_dir) / "plugins"
            second_source = Path(temp_dir) / "external-plugins"
            with patch(
                "branespace.app.cli.commands.common.spatial."
                "query_spatial_semantic_neighborhood_from_local_operator",
                return_value=_ready_result(),
            ) as query_neighborhood:
                code, stdout, stderr = self.run_cli(
                    [
                        "spatial",
                        "neighborhood",
                        FOCUS_SESSION_ID,
                        "--focus-turn-id",
                        FOCUS_TURN_ID,
                        "--max-neighbors",
                        "7",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(first_source),
                        "--plugin-source-root",
                        str(second_source),
                    ]
                )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        query_neighborhood.assert_called_once_with(
            home=app_home,
            plugin_source_roots=(first_source, second_source),
            query=SpatialSemanticNeighborhoodQuery(
                focus_session_id=FOCUS_SESSION_ID,
                focus_turn_id=FOCUS_TURN_ID,
                max_neighbors=7,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            ),
        )
        self.assertIn("state: ready", stdout)
        self.assertIn("neighbors: 1", stdout)
        self.assertIn("score: 0.875", stdout)
        self.assertIn(f'target_session_id: "{TARGET_SESSION_ID}"', stdout)
        self.assertIn('target_title: "Related mathematicians"', stdout)
        self.assertIn(
            'target_summary: "Von Neumann made foundational contributions."',
            stdout,
        )

    def test_neighborhood_rejects_neighbor_limit_before_service_composition(self) -> None:
        with patch(
            "branespace.app.cli.commands.common.spatial.query_spatial_semantic_neighborhood_from_local_operator"
        ) as query_neighborhood:
            code, stdout, stderr = self.run_cli(
                [
                    "spatial",
                    "neighborhood",
                    FOCUS_SESSION_ID,
                    "--max-neighbors",
                    "25",
                ]
            )

        self.assertEqual(code, 1, stdout + stderr)
        self.assertEqual(stdout, "")
        self.assertIn("max-neighbors must not exceed 24", stderr)
        query_neighborhood.assert_not_called()

    def test_neighborhood_help_exposes_no_provider_selection(self) -> None:
        code, stdout, stderr = self.run_cli(["spatial", "neighborhood", "--help"])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("--focus-turn-id", stdout)
        self.assertIn("--max-neighbors", stdout)
        self.assertNotIn("--provider", stdout)

    def test_unavailable_projection_is_printed_as_a_typed_result(self) -> None:
        unavailable = _ready_result()
        unavailable = SpatialSemanticNeighborhoodResult(
            schema_id=unavailable.schema_id,
            schema_version=unavailable.schema_version,
            state="unavailable",
            reason_code="provider_invocation_unavailable",
            reason="The local semantic-neighborhood provider could not be invoked.",
            focus_session_id=unavailable.focus_session_id,
            focus_turn_id=None,
            source_watermark=unavailable.source_watermark,
            provider=unavailable.provider,
            truncated=True,
            nodes=unavailable.nodes[:1],
            edges=(),
        )
        with patch(
            "branespace.app.cli.commands.common.spatial.query_spatial_semantic_neighborhood_from_local_operator",
            return_value=unavailable,
        ):
            code, stdout, stderr = self.run_cli(["spatial", "neighborhood", FOCUS_SESSION_ID])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("state: unavailable", stdout)
        self.assertIn('reason_code: "provider_invocation_unavailable"', stdout)
        self.assertIn("truncated: yes", stdout)
        self.assertIn("neighbors: 0", stdout)

    def test_cli_preserves_early_empty_and_deadline_as_typed_results(self) -> None:
        cases = (
            (
                _non_ready_result(
                    state="empty",
                    reason_code="no_cross_session_candidates",
                    provider_plugin_id="ai.branespace.spatial.local_lexical",
                ),
                'provider_plugin_id: "ai.branespace.spatial.local_lexical"',
            ),
            (
                _non_ready_result(
                    state="unavailable",
                    reason_code="provider_deadline_exceeded",
                    provider_plugin_id=None,
                ),
                'reason_code: "provider_deadline_exceeded"',
            ),
        )
        for result, expected in cases:
            with (
                self.subTest(state=result.state),
                patch(
                    "branespace.app.cli.commands.common.spatial."
                    "query_spatial_semantic_neighborhood_from_local_operator",
                    return_value=result,
                ),
            ):
                code, stdout, stderr = self.run_cli(["spatial", "neighborhood", FOCUS_SESSION_ID])

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn(f"state: {result.state}", stdout)
            self.assertIn(expected, stdout)
            self.assertIn("neighbors: 0", stdout)
