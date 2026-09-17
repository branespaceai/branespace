import json
import unittest

from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.support.architecture.adr_corpus import (
    ADR_DIRECTORY,
    adr_declared_amendment_targets,
    adr_records,
    adr_status,
    markdown_section,
)
from tests.support.architecture.paths import PROJECT_ROOT


class AcceptedContextualFeedbackAdrTests(unittest.TestCase):
    def test_shared_fact_boundary_is_accepted_and_reciprocal(self):
        records = {number: contents for number, _, contents in adr_records()}
        self.assertEqual(adr_status(records["166"]), "Accepted")
        self.assertEqual(adr_declared_amendment_targets(records["166"]), {"004", "156"})
        for number in ("004", "156"):
            self.assertIn("Amended by ADR-166", markdown_section(records[number], "Status"))
        register = (ADR_DIRECTORY / "README.md").read_text()
        self.assertIn("ADR-166", markdown_section(register, "Current Decision Spine"))

    def test_immutable_message_source_is_activatable_without_runtime_effects(self):
        payload = json.loads((PROJECT_ROOT / "plugins/core.conversations/plugin.json").read_text())
        manifest = PluginManifest.from_mapping(payload)
        self.assertFalse(manifest.entrypoints)
        self.assertFalse(manifest.migrations)
        self.assertFalse(manifest.capabilities.provides)
        self.assertEqual(manifest.semantic_facets[0].stable_brane_type, "core.message")
        self.assertIsNone(manifest.semantic_facets[0].has_version_relation_type)
