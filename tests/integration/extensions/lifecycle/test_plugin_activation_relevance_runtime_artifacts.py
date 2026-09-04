from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.relevance.query_v1 import RELEVANCE_QUERY_CAPABILITY_NAME


class RelevanceRuntimeArtifactManifestTests(unittest.TestCase):
    def test_relevance_query_provider_runtime_artifact_subset_is_supported(self) -> None:
        manifest = PluginManifest.from_mapping(
            {
                "id": "ai.branespace.fixture.runtime_artifacts",
                "name": "Relevance runtime artifact fixture",
                "version": "0.1.0",
                "type": "provider",
                "entrypoints": {"python": "runtime:register"},
                "capabilities": {
                    "provides": [
                        {
                            "name": RELEVANCE_QUERY_CAPABILITY_NAME,
                            "risk_class": "high",
                        }
                    ],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
                "runtime_artifacts": ["runtime.py"],
                "provider_runtime_artifacts": [
                    {
                        "provider_id": "ai.branespace.fixture.relevance",
                        "capability_name": RELEVANCE_QUERY_CAPABILITY_NAME,
                        "artifact_paths": ["runtime.py"],
                    }
                ],
            }
        )

        self.assertEqual(
            manifest.provider_runtime_artifacts[0].capability_name,
            RELEVANCE_QUERY_CAPABILITY_NAME,
        )


if __name__ == "__main__":
    unittest.main()
