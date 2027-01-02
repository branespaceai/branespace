"""Exercise immutable source capture and ordinary Core discovery together."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.desktop import catalog
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.services.onboarding.provider_catalog import (
    onboarding_foundations,
    starter_onboarding_providers,
)
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.distribution import starter_plugins

ROOT = Path(__file__).resolve().parents[4]
PLUGIN = "ai.branespace.core.conversations"
CALLER = "ai.branespace.core.remote_tool_catalog_caller"


class StarterPluginPackagingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir(mode=0o700)
        self.git("init", "--initial-branch=main", "--quiet")
        self.git("config", "maintenance.auto", "false")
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

    def test_explicit_build_target_replaces_only_the_host_computer_source(self):
        from tools.web_shell.windows.preparation.starter import (
            WINDOWS_COMPUTER_PLUGIN,
            capture_starter,
            read_starter,
        )

        target = self.repo / "catalog/windows"
        target.mkdir()
        manifest = {
            "id": WINDOWS_COMPUTER_PLUGIN,
            "name": "Windows source fixture",
            "version": "0.1.0",
            "type": "feature",
            "entrypoints": {},
            "capabilities": {"provides": [], "requires": []},
            "brane_types": [],
            "relation_types": [],
            "event_types": [],
            "projections": [],
            "streams": [],
            "migrations": [],
            "settings_schema": {},
        }
        (target / "plugin.json").write_text(json.dumps(manifest))
        caller = self.repo / "catalog/caller"
        caller.mkdir()
        shutil.copyfile(
            ROOT / "plugins/core.remote_tool_catalog_caller/plugin.json", caller / "plugin.json"
        )
        self.commit()
        host_ids = {PLUGIN, CALLER, "ai.branespace.provider.computer.local_macos"}
        with patch.object(starter_plugins, "starter_plugin_ids", return_value=host_ids):
            output = self.root / "windows-capture"
            report = capture_starter((self.source,), output)
            _files, inventory = read_starter(output / report["archive"], report["sha256"])
            self.assertEqual(set(inventory["plugins"]), {PLUGIN, CALLER, WINDOWS_COMPUTER_PLUGIN})
            self.assertEqual(starter_plugins.starter_plugin_ids(), host_ids)
            self.assertFalse(report["qualified"])
        with self.assertRaises(FileExistsError):
            capture_starter((self.source,), output)

    def test_unknown_computer_target_fails_before_source_or_output_changes(self):
        with self.assertRaisesRegex(ReleaseValidationError, "unsupported"):
            starter_plugins.capture_starter_plugins(
                (self.source,),
                self.output,
                computer_plugin_id="unregistered.target",
            )
        self.assertEqual(list(self.output.iterdir()), [])

    def test_missing_required_identity_refuses_an_incomplete_catalog(self):
        with (
            patch.object(starter_plugins, "starter_plugin_ids", return_value={PLUGIN, "missing"}),
            self.assertRaisesRegex(ReleaseValidationError, "cover the desktop catalog"),
        ):
            self.capture()
        self.assertFalse((self.output / "starter-plugins.json").exists())

    def test_late_invalid_pin_or_oversized_input_leaves_no_partial_catalog(self):
        other = starter_plugins.PluginSource(self.root / "absent", self.source.commit, ".")
        conflict = starter_plugins.PluginSource(self.repo, "f" * 40, ".")
        for invalid in (other, conflict):
            with self.assertRaises(ReleaseValidationError):
                self.capture((self.source, invalid))
            self.assertEqual(list(self.output.iterdir()), [])
        with (
            patch.object(starter_plugins, "MAX_PINNED_FILE_BYTES", 1),
            self.assertRaisesRegex(ReleaseValidationError, "size limit"),
        ):
            self.capture()
        self.assertEqual(list(self.output.iterdir()), [])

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

    def test_select_individual_manifests_from_two_exact_source_revisions(self):
        prior = self.root / "prior"
        subprocess.run(
            ["/usr/bin/git", "clone", "--quiet", "--no-hardlinks", self.repo, prior], check=True
        )
        old = starter_plugins.PluginSource(
            prior, self.source.commit, "catalog/conversations/plugin.json"
        )
        previous_manifest = (self.plugin / "plugin.json").read_bytes()
        source = json.loads(previous_manifest)
        source["version"] = "9.0.0"
        (self.plugin / "plugin.json").write_text(json.dumps(source))
        target = self.repo / "catalog/other"
        target.mkdir()
        source["id"] = other = "ai.branespace.fixture.other"
        (target / "plugin.json").write_text(json.dumps(source))
        self.commit()
        current = starter_plugins.PluginSource(
            self.repo, self.source.commit, "catalog/other/plugin.json"
        )
        with patch.object(starter_plugins, "starter_plugin_ids", return_value={PLUGIN, other}):
            self.capture((old, current))
        audit = json.loads((self.output / "starter-plugins.json").read_bytes())["plugins"]
        self.assertEqual(set(audit), {PLUGIN, other})
        for identity, selected in ((PLUGIN, old), (other, current)):
            self.assertEqual(
                (audit[identity]["commit"], audit[identity]["manifest"]),
                (selected.commit, selected.catalog),
            )
            raw = (
                self.output / "plugins" / audit[identity]["catalog_path"] / "plugin.json"
            ).read_bytes()
            self.assertEqual(raw, (selected.root / selected.catalog).read_bytes())
        self.assertEqual(previous_manifest, (prior / old.catalog).read_bytes())

    def test_missing_explicit_manifest_refuses_even_if_catalog_covers_every_plugin(self):
        absent = starter_plugins.PluginSource(self.repo, self.source.commit, "absent/plugin.json")
        with self.assertRaisesRegex(ReleaseValidationError, "explicit starter manifest"):
            self.capture((self.source, absent))
        self.assertFalse((self.output / "starter-plugins.json").exists())

    def test_explicit_manifest_cannot_select_an_unrelated_or_nested_plugin(self):
        manifest = json.loads((self.plugin / "plugin.json").read_bytes())
        manifest["id"] = "ai.branespace.fixture.other"
        for directory in (self.repo / "catalog/other", self.plugin / "fixture"):
            directory.mkdir()
            (directory / "plugin.json").write_text(json.dumps(manifest))
        self.commit()
        for relative, error in (
            ("catalog/other/plugin.json", "outside the selected set"),
            ("catalog/conversations/fixture/plugin.json", "nested"),
        ):
            with self.subTest(relative=relative):
                output = self.root / ("case-" + error.split()[0])
                output.mkdir()
                source = starter_plugins.PluginSource(self.repo, self.source.commit, relative)
                with self.assertRaisesRegex(ReleaseValidationError, error):
                    starter_plugins.capture_starter_plugins((source,), output)
                self.assertFalse((output / "starter-plugins.json").exists())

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


class CatalogImportBoundaryTests(unittest.TestCase):
    def test_only_the_catalog_caller_is_bundled_outside_onboarding(self):
        setup = {
            item.plugin_id for item in (*onboarding_foundations(), *starter_onboarding_providers())
        }
        self.assertEqual(catalog.starter_plugin_ids() - setup, {CALLER})

    def test_fresh_catalog_reader_does_not_load_onboarding_or_agent_execution(self):
        code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from branespace.app.runtime.desktop.catalog import starter_plugin_ids
from branespace.app.runtime.custody import direct_update
import branespace
assert Path(branespace.__file__).resolve().is_relative_to(Path(sys.argv[1]).resolve())
assert direct_update.__name__ == 'branespace.app.runtime.custody.direct_update'
ids = starter_plugin_ids()
assert ids and all(isinstance(value, str) for value in ids)
assert 'branespace.app.services.onboarding.commands' not in sys.modules
assert 'branespace.app.services.onboarding.queries' not in sys.modules
assert not any(name.startswith('branespace.app.services.agents.') for name in sys.modules)
print(json.dumps({'starter_plugins': sorted(ids), 'execution_imported': False}))
"""
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-c", code, str(ROOT)],
                cwd=temporary,
                capture_output=True,
                text=True,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        observed = json.loads(result.stdout)
        self.assertEqual(len(observed["starter_plugins"]), len(set(observed["starter_plugins"])))
        host = {"darwin": "macos", "win32": "windows", "linux": "linux"}[sys.platform]
        self.assertEqual(
            set(observed["starter_plugins"]),
            {
                "ai.branespace.core.context_assembly",
                "ai.branespace.context.compaction",
                "ai.branespace.core.conversations",
                "ai.branespace.core.artifacts",
                "ai.branespace.core.models",
                "ai.branespace.core.agent_runtime",
                "ai.branespace.core.memory",
                "ai.branespace.core.computer_resources",
                "ai.branespace.core.tools",
                CALLER,
                "ai.branespace.core.spatial_semantics",
                "ai.branespace.core.domain_records",
                "ai.branespace.core.relevance",
                "ai.branespace.core.agentic_engine",
                "ai.branespace.memory.local_vector",
                "ai.branespace.scheduler.local",
                "ai.branespace.relevance.local_vector",
                f"ai.branespace.provider.computer.local_{host}",
                "ai.branespace.provider.openai",
                "ai.branespace.provider.ollama",
                "ai.branespace.provider.vllm",
                "ai.branespace.provider.anthropic",
                "ai.branespace.provider.gemini",
                "ai.branespace.provider.bedrock",
                "ai.branespace.provider.azure",
                "ai.branespace.provider.vertex",
                "ai.branespace.provider.cloudflare",
            },
        )
        self.assertFalse(observed["execution_imported"])
