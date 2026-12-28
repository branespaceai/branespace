from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateSnapshot,
)
from tests.integration.spatial.record_neighborhood_fixtures import _id
from tests.integration.spatial.spatial_adversarial_fixtures import (
    AUTHORIZATION,
    CORE_PLUGIN_SOURCE_ROOT,
    SPATIAL_QUERY_PATH,
    _projected_snapshot,
    _spatial_http_client,
    _spatial_storage,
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
            with _projected_snapshot(endpoint._service, no_focus):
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


if __name__ == "__main__":
    unittest.main()
