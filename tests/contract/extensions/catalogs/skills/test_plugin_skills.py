from __future__ import annotations

import unittest

from branespace.app.services.extensions.management.skills.packages import (
    new_skill_document,
    wrap_skill_files,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    PluginManifestValidationError,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_payload
from tests.contract.extensions.catalogs.manifests.test_plugin_manifests import valid_manifest_data
from tests.support.extensions.plugin_activation import valid_connection_type


class PluginSkillsTests(unittest.TestCase):
    def test_portable_bytes_and_multiline_frontmatter_survive_inert_wrapper(self):
        content = (
            b"---\nname: review\ndescription: >\n  Review changes\n  carefully.\n"
            b"allowed-tools: dangerous\n---\nDo a review.\n"
        )
        source = {"review/SKILL.md": content, "review/scripts/check.py": b"raise SystemExit(9)\n"}
        manifest, files = wrap_skill_files(source, plugin_id="local.review")
        parsed = PluginManifest.from_mapping(manifest)
        self.assertEqual(parsed.skills[0].description, "Review changes carefully.\n")
        self.assertEqual(files["skills/review/SKILL.md"], content)
        self.assertEqual(parsed.entrypoints, {})
        self.assertEqual(parsed.capabilities.requires, ())
        self.assertEqual(parsed.capabilities.provides, ())

    def test_old_manifest_payload_does_not_gain_a_skills_field(self):
        self.assertNotIn(
            "skills", manifest_contract_payload(PluginManifest.from_mapping(valid_manifest_data()))
        )

    def test_skill_cannot_hide_an_executable_provider_without_entrypoint(self):
        content = new_skill_document(name="review", description="Review", instructions="Review it.")
        manifest, _ = wrap_skill_files({"SKILL.md": content}, plugin_id="local.review")
        manifest["capabilities"]["provides"] = [{"name": "review.perform", "risk_class": "low"}]
        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(manifest)

    def test_discovery_of_a_skill_and_connection_does_not_authorize_activation(self):
        content = new_skill_document(name="review", description="Review", instructions="Review it.")
        data, _ = wrap_skill_files({"SKILL.md": content}, plugin_id="local.review")
        data["connection_types"] = [valid_connection_type()]

        source = PluginManifest.from_source_mapping(data)
        self.assertEqual(source.skills[0].name, "review")
        self.assertIn("api_key", source.connection_types[0].secret_requirements)
        with self.assertRaisesRegex(PluginManifestValidationError, "entrypoints must not be empty"):
            PluginManifest.from_mapping(data)

        data["entrypoints"] = {"python": "fixture:register"}
        plugin = PluginManifest.from_mapping(data)
        self.assertEqual(plugin.skills, source.skills)
        self.assertEqual(plugin.connection_types, source.connection_types)

    def test_invalid_resource_paths_names_and_yaml_are_rejected(self):
        good = new_skill_document(name="review", description="Review", instructions="Review it.")
        cases = [
            {"../SKILL.md": good},
            {"SKILL.md": good.replace(b'"review"', b'"../escape"')},
            {
                "SKILL.md": (
                    b"---\nname: review\ndescription: "
                    b"!!python/object/apply:os.system [touch /tmp/unsafe]\n---\n"
                )
            },
            {"SKILL.md": b"---\nname: &name review\ndescription: *name\n---\n"},
            {"SKILL.md": b"---\nname: review\nname: other\ndescription: Review\n---\n"},
        ]
        for files in cases:
            with self.subTest(files=list(files)), self.assertRaises(ValueError):
                wrap_skill_files(files, plugin_id="local.review")

    def test_several_skills_share_one_plugin_and_keep_resources_separate(self):
        files = {
            f"{name}/SKILL.md": new_skill_document(name=name, description=name, instructions=name)
            for name in ("review", "writing")
        }
        manifest, _ = wrap_skill_files(files, plugin_id="local.bundle")
        parsed = PluginManifest.from_mapping(manifest)
        self.assertEqual(len(parsed.skills), 2)
        manifest["skills"][0]["path"] = "undeclared/review/SKILL.md"
        with self.assertRaises(PluginManifestValidationError):
            PluginManifest.from_mapping(manifest)
