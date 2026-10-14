"""Exercise immutable source capture and ordinary Core discovery together."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop import catalog
from branespace.app.runtime.desktop.files import DesktopServiceError
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution import starter_plugins

ROOT = Path(__file__).resolve().parents[4]
PLUGIN = "ai.branespace.core.conversations"


class StarterPluginPackagingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir(mode=0o700)
        self.git("init", "--initial-branch=main", "--quiet")
        self.git("config", "user.name", "Starter fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.plugin = self.repo / "catalog/conversations"
        self.plugin.mkdir(parents=True)
        shutil.copyfile(
            ROOT / "plugins/core.conversations/plugin.json", self.plugin / "plugin.json"
        )
        (self.repo / "LICENSE").write_text("Fixture license\n")
        (self.plugin / "NOTICE.md").write_text("Fixture notice\n")
        # Unrelated tracked source and tooling must not enter the runtime catalog.
        (self.plugin / "test_private.py").write_text("raise AssertionError('must not import')\n")
        (self.repo / "README.md").write_text("Unrelated\n")
        self.commit()
        self.output = self.root / "resources"
        self.output.mkdir(mode=0o700)
        self.enterContext(
            patch.object(starter_plugins, "starter_plugin_ids", return_value={PLUGIN})
        )
        self.enterContext(patch.object(catalog, "starter_plugin_ids", return_value={PLUGIN}))

    def git(self, *args):
        return subprocess.check_output(
            ["/usr/bin/git", "-C", str(self.repo), *args], stderr=subprocess.PIPE, text=True
        ).strip()

    def commit(self):
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", "fixture")
        self.source = starter_plugins.PluginSource(
            self.repo, self.git("rev-parse", "HEAD"), "catalog"
        )

    def capture(self, sources=None):
        starter_plugins.capture_starter_plugins(sources or (self.source,), self.output)

    def test_captured_catalog_is_inert_relocatable_and_preserves_license_provenance(self):
        self.capture()
        inventory = json.loads((self.output / "starter-plugins.json").read_text())
        self.assertFalse(inventory["release_qualified"])
        self.assertEqual(inventory["plugins"][PLUGIN]["commit"], self.source.commit)
        self.assertEqual(len(inventory["plugins"][PLUGIN]["licenses"]), 2)
        self.assertEqual(len(inventory["files"]), 3)
        self.assertFalse(list(self.output.rglob("test_private.py")))
        self.assertFalse((self.output / ".starter-manifest.json").exists())
        moved = self.root / "relocated app resources"
        self.output.rename(moved)
        self.assertEqual(catalog.catalog_roots(moved), (moved / "plugins",))
        self.assertFalse((moved / "home").exists())

    def test_missing_required_identity_refuses_an_incomplete_catalog(self):
        with (
            patch.object(starter_plugins, "starter_plugin_ids", return_value={PLUGIN, "missing"}),
            self.assertRaisesRegex(ReleaseValidationError, "cover onboarding"),
        ):
            self.capture()
        self.assertFalse((self.output / "starter-plugins.json").exists())

    def test_static_requirements_come_from_nearest_pinned_project_without_building(self):
        (self.repo / "pyproject.toml").write_text('[project]\ndependencies=["wrong==1"]\n')
        (self.plugin / "pyproject.toml").write_text(
            '[project]\ndependencies=["numpy==2.5.2"]\n'
            '[build-system]\nbuild-backend="must_not_import"\n'
        )
        self.commit()
        self.capture()
        inventory = json.loads((self.output / "starter-plugins.json").read_text())
        project = inventory["plugins"][PLUGIN]["python_project"]
        self.assertEqual(project["requirements"], ["numpy==2.5.2"])
        self.assertEqual(project["path"], "catalog/conversations/pyproject.toml")
        self.assertTrue(project["sha256"].startswith("sha256:"))
        self.assertFalse(list(self.output.rglob("pyproject.toml")))

    def test_dynamic_runtime_dependencies_fail_before_catalog_is_reported_complete(self):
        (self.plugin / "pyproject.toml").write_text('[project]\ndynamic=["dependencies"]\n')
        self.commit()
        with self.assertRaisesRegex(ReleaseValidationError, "requirements are invalid"):
            self.capture()
        self.assertFalse((self.output / "starter-plugins.json").exists())

    def test_duplicate_source_identity_is_not_silently_selected(self):
        with self.assertRaisesRegex(ReleaseValidationError, "multiple sources"):
            self.capture((self.source, self.source))

    def test_missing_declared_migration_refuses_the_build(self):
        manifest = json.loads((self.plugin / "plugin.json").read_text())
        manifest["migrations"] = ["missing.sql"]
        (self.plugin / "plugin.json").write_text(json.dumps(manifest))
        self.commit()
        with self.assertRaisesRegex(ReleaseValidationError, "absent"):
            self.capture()

    def test_migration_also_declared_as_runtime_artifact_is_copied_once(self):
        manifest = json.loads((self.plugin / "plugin.json").read_text())
        manifest["migrations"] = ["migration.sql"]
        manifest["runtime_artifacts"] = ["migration.sql"]
        (self.plugin / "plugin.json").write_text(json.dumps(manifest))
        migration = self.plugin / "migration.sql"
        migration.write_text("-- inert fixture; never executed by packaging\n")
        migration.chmod(0o755)
        self.commit()
        self.capture()
        copied = list(self.output.rglob("migration.sql"))
        self.assertEqual(len(copied), 1)
        self.assertEqual(copied[0].read_bytes(), migration.read_bytes())
        self.assertEqual(copied[0].stat().st_mode & 0o777, 0o700)

    def test_unlicensed_input_is_not_bundled(self):
        (self.repo / "LICENSE").unlink()
        self.commit()
        with self.assertRaisesRegex(ReleaseValidationError, "license"):
            self.capture()

    def test_dirty_worktree_does_not_claim_pinned_provenance(self):
        (self.plugin / "plugin.json").write_text("{}")
        with self.assertRaises(ReleaseValidationError):
            self.capture()

    def test_symlink_and_hardlink_sources_are_rejected(self):
        path = self.plugin / "test_private.py"
        path.unlink()
        path.symlink_to("../../LICENSE")
        self.commit()
        with self.assertRaises(ReleaseValidationError):
            self.capture()
        path.unlink()
        os.link(self.repo / "LICENSE", path)
        self.commit()
        with self.assertRaises(ReleaseValidationError):
            self.capture()

    def test_catalog_root_cannot_escape_the_source_repository(self):
        source = starter_plugins.PluginSource(self.repo, self.source.commit, "../catalog")
        with self.assertRaisesRegex(ReleaseValidationError, "unsafe"):
            self.capture((source,))

    def test_app_rejects_missing_plugin_and_aliased_catalog_root(self):
        self.capture()
        manifest = next((self.output / "plugins").rglob("plugin.json"))
        manifest.unlink()
        with self.assertRaisesRegex(DesktopServiceError, "catalog_unavailable"):
            catalog.catalog_roots(self.output)
        (self.output / "plugins").rename(self.output / "elsewhere")
        (self.output / "plugins").symlink_to("elsewhere")
        with self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.output)
