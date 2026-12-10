from __future__ import annotations

import json
import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.support.architecture.paths import PROJECT_ROOT


class AcceptedContextualFeedbackAdrTests(unittest.TestCase):
    def test_immutable_message_source_is_activatable_without_runtime_effects(self) -> None:
        payload = json.loads(
            (PROJECT_ROOT / "plugins/core.conversations/plugin.json").read_text(encoding="utf-8")
        )
        manifest = PluginManifest.from_mapping(payload)
        self.assertFalse(manifest.entrypoints)
        self.assertFalse(manifest.migrations)
        self.assertFalse(manifest.capabilities.provides)
        self.assertEqual(manifest.semantic_facets[0].stable_brane_type, "core.message")
        self.assertIsNone(manifest.semantic_facets[0].has_version_relation_type)


if __name__ == "__main__":
    unittest.main()
