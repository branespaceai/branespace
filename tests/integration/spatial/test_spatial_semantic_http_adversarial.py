from __future__ import annotations

import json
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateSnapshot,
)
from tests.integration.spatial.spatial_adversarial_fixtures import (
    AUTHORIZATION,
    CORE_PLUGIN_SOURCE_ROOT,
    SPATIAL_QUERY_PATH,
    _all_mapping_keys,
    _id,
    _load_conformance_provider,
    _provider_invoking_runtime,
    _service_with_admitted_test_provider,
    _spatial_http_client,
    _spatial_storage,
    _stored_record,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT


class SpatialSemanticNeighborhoodHttpAdversarialTests(unittest.TestCase):
    def test_http_fails_closed_for_early_empty_with_inactive_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            initialize_database(app_home)
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                storage_provider=_spatial_storage(app_home, None),
                app_home=app_home,
                plugin_source_roots=(
                    CORE_PLUGIN_SOURCE_ROOT,
                    CONFORMANCE_PLUGIN_SOURCE_ROOT,
                ),
            )
            no_focus = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )
            with (
                patch.object(
                    endpoint._service,
                    "_read_snapshot",
                    return_value=no_focus,
                ),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                response = _spatial_http_client(endpoint).post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": _id(1), "max_neighbors": 4},
                )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": "Spatial semantic-neighborhood provider is unavailable."},
        )
        self.assertNotIn("inactive", response.text.casefold())

    def test_http_omitted_focus_turn_ranks_the_bounded_conversation_after_thanks(
        self,
    ) -> None:
        runtime = _load_conformance_provider()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            earlier_topic = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Borland compiler Windows programming",
                output_text="The requested source was created.",
            )
            terminal_social_turn = _stored_record(
                app_home,
                identity=20,
                session_id=focus_session_id,
                submitted_text="Thanks",
                output_text="You're welcome.",
            )
            related = _stored_record(
                app_home,
                identity=30,
                session_id=_id(2),
                submitted_text="Borland compiler Windows programming",
                output_text="Unrelated completion note.",
            )
            provider_payloads: list[object] = []
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_invoking_runtime(
                    runtime,
                    payloads=provider_payloads,
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(earlier_topic, terminal_social_turn),
                candidate_records=(related,),
            )
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                storage_provider=_spatial_storage(app_home, None),
                app_home=app_home,
                plugin_source_roots=(),
            )
            endpoint._service = service

            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                response = _spatial_http_client(endpoint).post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": focus_session_id, "max_neighbors": 24},
                )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["state"], "ready")
        self.assertIsNone(body["focus_turn_id"])
        self.assertEqual(len(provider_payloads), 1)
        provider_payload = provider_payloads[0]
        self.assertIsInstance(provider_payload, Mapping)
        assert isinstance(provider_payload, Mapping)
        self.assertNotIn("focus_turn_id", provider_payload)
        self.assertEqual(
            {item["message_id"] for item in provider_payload["focus_items"]},
            {
                earlier_topic.submitted_message_id,
                earlier_topic.output_message_id,
                terminal_social_turn.submitted_message_id,
                terminal_social_turn.output_message_id,
            },
        )
        self.assertEqual(len(body["edges"]), 1)
        self.assertEqual(body["edges"][0]["source_brane_id"], earlier_topic.submitted_message_id)
        self.assertEqual(body["edges"][0]["target_brane_id"], related.submitted_message_id)

    def test_http_projection_is_no_store_bounded_and_contains_no_private_spatial_data(
        self,
    ) -> None:
        runtime = _load_conformance_provider()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_raw_tail = "FOCUS_RAW_FULL_CORPUS_SENTINEL"
            candidate_raw_tail = "CANDIDATE_RAW_FULL_CORPUS_SENTINEL"
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text=("shared semantic neighborhood " + "f" * 600 + focus_raw_tail),
                output_text="shared semantic neighborhood focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text=("shared semantic neighborhood " + "c" * 600 + candidate_raw_tail),
                output_text="shared semantic neighborhood candidate answer",
            )
            provider_payloads: list[object] = []
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_invoking_runtime(
                    runtime,
                    payloads=provider_payloads,
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                storage_provider=_spatial_storage(app_home, None),
                app_home=app_home,
                plugin_source_roots=(),
            )
            endpoint._service = service
            client = _spatial_http_client(endpoint)

            with (
                patch.object(service, "_read_snapshot", return_value=snapshot),
                patch(
                    "branespace.app.services.relevance.spatial_neighborhoods.candidates.SpatialCandidateAccess.require_disclosure"
                ),
            ):
                response = client.post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={
                        "focus_session_id": focus_session_id,
                        "max_neighbors": 4,
                    },
                )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(
            set(body),
            {
                "schema_id",
                "state",
                "focus_session_id",
                "focus_turn_id",
                "source_watermark",
                "provider_id",
                "provider_plugin_id",
                "provider_capability_name",
                "truncated",
                "nodes",
                "edges",
            },
        )
        self.assertEqual(body["state"], "ready")
        self.assertEqual(body["focus_turn_id"], None)
        self.assertEqual(len(provider_payloads), 1)
        self.assertNotIn("focus_turn_id", provider_payloads[0])
        self.assertTrue(body["nodes"])
        self.assertTrue(body["edges"])
        self.assertTrue(
            all(
                set(node)
                == {
                    "brane_id",
                    "session_id",
                    "turn_id",
                    "role",
                    "title",
                    "summary",
                    "created_at",
                    "source_event_sequence",
                    "is_focus",
                }
                and len(node["summary"]) <= 280
                for node in body["nodes"]
            )
        )
        self.assertTrue(
            all(
                set(edge)
                == {
                    "source_brane_id",
                    "target_brane_id",
                    "kind",
                    "score",
                    "rank",
                }
                and type(edge["score"]) is float
                and 0.0 <= edge["score"] <= 1.0
                for edge in body["edges"]
            )
        )
        serialized = json.dumps(body, sort_keys=True)
        self.assertNotIn(focus_raw_tail, serialized)
        self.assertNotIn(candidate_raw_tail, serialized)
        forbidden_key_fragments = (
            "coordinate",
            "corpus",
            "credential",
            "diagnostic",
            "embedding",
            "lexical_feature",
            "model_prompt",
            "position",
            "private_id",
            "raw_text",
            "secret",
            "vector",
        )
        for key in _all_mapping_keys(body):
            self.assertFalse(
                any(fragment in key.casefold() for fragment in forbidden_key_fragments),
                key,
            )


if __name__ == "__main__":
    unittest.main()
