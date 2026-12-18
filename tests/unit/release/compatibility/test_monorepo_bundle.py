from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.compatibility.test_provider_snapshot_provenance import _commit, _repository
from tests.unit.release.plugin_source.test_monorepo_source_release import monorepo_fixture
from tools.compatibility.compatibility_primitives import canonical_json_bytes
from tools.plugin_source_release.model import ROLE_CONTRACTS
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.source_coordinates import SourcePin, locate_project_source
from tools.release_lock_creation import git_capture
from tools.release_support import bundle


class MonorepoBundleTests(unittest.TestCase):
    def test_every_bundle_catalog_reads_only_its_locked_project_blobs(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, lock = monorepo_fixture(Path(raw))
            core = _repository(fixture.root / "core")
            template = json.loads((mono / "agentic_engine/plugin.json").read_bytes())
            for directory, plugin_id in bundle.CORE_CATALOG_PLUGINS:
                plugin = core / "plugins" / directory
                plugin.mkdir(parents=True)
                (plugin / "plugin.json").write_text(
                    json.dumps({**template, "id": plugin_id, "runtime_artifacts": []})
                )
            compaction = mono / "context.compaction"
            compaction.mkdir()
            (compaction / "plugin.json").write_text(
                json.dumps({**template, "id": bundle.COMPACTION_PLUGIN_ID})
            )
            (compaction / "runtime.py").write_text("# compaction\n")
            commit = _commit(mono)
            sources = {"core": git_capture.ExactRepository.locate("core", core, _commit(core))}
            repositories = {"core": bundle.BundleRepository("core", core, sources["core"].commit)}
            for source in fixture.spec.repositories:
                role, project = source.role, mono / source.source_subpath
                lock["source_pins"][role]["commit"] = commit
                sources[role] = git_capture.ExactRepository.locate(role, project, commit)
                repository = bundle._bind_project(
                    bundle.BundleRepository(role, project, commit), lock
                )
                self.assertEqual(repository.root, mono)
                self.assertEqual(repository.source_subpath, source.source_subpath)
                repositories[role] = repository
            with patch.object(
                bundle, "_validate_repository", wraps=bundle._validate_repository
            ) as check:
                previous = bundle.BundleRepository(
                    "agentic_engine", mono, fixture.spec.repositories[0].commit
                )
                bundle._validate_repositories((*repositories.values(), previous))
                self.assertEqual(check.call_count, 3)
            # Fixture plugins do not offer model capabilities.
            with patch.object(git_capture, "_derive_sidecars", return_value={}):
                captured = git_capture.capture_catalogs(sources, workspace=fixture.root / "capture")
            lock.update(catalogs=captured.catalogs, plugins=captured.plugins)
            stage = fixture.root / "bundle"
            bundle._stage_catalogs(stage, lock=lock, repositories=repositories)
            lock["catalogs"]["memory"]["bundle_path"] = "catalogs/agentic_engine"
            with self.assertRaisesRegex(ReleaseValidationError, "paths overlap"):
                bundle._stage_catalogs(
                    fixture.root / "collision", lock=lock, repositories=repositories
                )
            catalogs = stage / "catalogs"
            self.assertEqual(
                (catalogs / "agentic_engine/context.compaction/runtime.py").read_bytes(),
                (compaction / "runtime.py").read_bytes(),
            )
            for contract in ROLE_CONTRACTS:
                target = catalogs / contract.role / contract.catalog_directory
                origin = mono / contract.repository_id / contract.source_root
                manifest = json.loads((origin / "plugin.json").read_bytes())
                expected = {"plugin.json", *manifest["runtime_artifacts"], *manifest["migrations"]}
                actual = {
                    p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()
                }
                self.assertEqual(actual, expected)
                for relative in expected:
                    self.assertEqual(
                        (target / relative).read_bytes(), (origin / relative).read_bytes()
                    )

    def test_constructor_and_verifier_pass_bound_projects_to_source_consumers(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, lock = monorepo_fixture(Path(raw))
            core = _repository(fixture.root / "core")
            (core / "README.md").write_text("Core source\n")
            historical_lock = Path("docs/release/locks/compatibility-lock.json")
            (core / historical_lock).parent.mkdir(parents=True)
            (core / historical_lock).write_bytes(b"historical RC lock\n")
            core_pin = _commit(core)
            lock["source_pins"]["core"]["commit"] = core_pin
            lock_bytes = canonical_json_bytes(lock)
            fixture.lock_path.write_bytes(lock_bytes)
            closeout_root = fixture.root / "closeout"
            shutil.copytree(core, closeout_root)
            closeout_files = {
                "docs/release/locks/0.1.0/compatibility-lock.json": lock_bytes,
                bundle.CLOSEOUT_DOCUMENT[0]: b"{}",
            }
            for relative, content in closeout_files.items():
                path = closeout_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            closeout = bundle.BundleRepository("closeout", closeout_root, _commit(closeout_root))
            self.assertEqual(
                (closeout_root / historical_lock).read_bytes(), b"historical RC lock\n"
            )
            bundle.validate_closeout_derivation(closeout, runtime_pin=core_pin)
            wrong_root = fixture.root / "wrong-closeout"
            shutil.copytree(core, wrong_root)
            (wrong_root / historical_lock).write_bytes(lock_bytes)
            wrong_audit = wrong_root / bundle.CLOSEOUT_DOCUMENT[0]
            wrong_audit.parent.mkdir(parents=True)
            wrong_audit.write_bytes(b"{}")
            wrong = bundle.BundleRepository("closeout", wrong_root, _commit(wrong_root))
            with self.assertRaisesRegex(ReleaseValidationError, "exact closeout allowlist"):
                bundle.validate_closeout_derivation(wrong, runtime_pin=core_pin)
            artifacts = fixture.root / "artifacts"
            evidence = fixture.root / "evidence"
            artifacts.mkdir(mode=0o700)
            evidence.mkdir(mode=0o700)
            output = fixture.root / "candidate-bundle"
            projects = {}
            for source in fixture.spec.repositories:
                argument = (
                    "macos_computer" if source.role == "macos_computer_resource" else source.role
                )
                projects[argument] = bundle.BundleRepository(
                    source.role,
                    mono / source.source_subpath,
                    source.commit,
                )
            observed = []

            def inspect(repositories):
                observed.append(repositories)
                for source in fixture.spec.repositories:
                    bound = repositories[source.role]
                    self.assertEqual(bound.root, mono)
                    self.assertEqual(bound.source_subpath, source.source_subpath)
                    self.assertEqual(
                        bundle.read_pinned_file(bound, PurePosixPath("README.md")),
                        (mono / source.source_subpath / "README.md").read_bytes(),
                    )

            def populate(_stage, **options):
                inspect(options["repositories"])
                raise ReleaseValidationError("stop after source binding")

            with (
                patch.object(bundle, "REPOSITORY_ROOT", core),
                patch.object(bundle, "validate_release_inputs"),
                patch.object(bundle, "_populate_bundle", side_effect=populate),
                self.assertRaisesRegex(ReleaseValidationError, "stop after source binding"),
            ):
                bundle.construct_release_bundle(
                    output,
                    runtime_pin=core_pin,
                    compatibility_lock=fixture.lock_path,
                    artifact_directory=artifacts,
                    evidence_directory=evidence,
                    closeout=closeout,
                    **projects,
                )
            self.assertFalse(output.exists())
            self.assertFalse(list(fixture.root.glob(".candidate-bundle.stage-*")))
            with (
                patch.object(bundle, "REPOSITORY_ROOT", core),
                patch.object(bundle, "validate_release_inputs"),
                self.assertRaisesRegex(ReleaseValidationError, "project inventory"),
            ):
                bundle.construct_release_bundle(
                    output,
                    runtime_pin=core_pin,
                    compatibility_lock=fixture.lock_path,
                    artifact_directory=artifacts,
                    evidence_directory=evidence,
                    closeout=closeout,
                    **(projects | {"ollama_provider": projects["memory"]}),
                )
            output.mkdir(mode=0o700)
            (output / "compatibility-lock.json").write_bytes(lock_bytes)
            with (
                patch.object(bundle, "REPOSITORY_ROOT", core),
                patch.object(bundle, "verify_closed_bundle", return_value=lock),
                patch.object(
                    bundle,
                    "_verify_bundle_sources",
                    side_effect=lambda _root, **opts: inspect(opts["repositories"]),
                ),
            ):
                result = bundle.verify_qualified_release_bundle(
                    output,
                    runtime_pin=core_pin,
                    closeout=closeout,
                    **{name + "_root": project.root for name, project in projects.items()},
                )
            self.assertEqual(result, lock)
            self.assertEqual(len(observed), 2)

    def test_project_input_rejects_missing_files_aliases_and_wrong_subpaths(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw).resolve()
            project = root / "memory"
            project.mkdir()
            pin = SourcePin.parse(
                "memory",
                {
                    "repository_id": "branespace_plugins",
                    "commit": "a" * 40,
                    "source_subpath": "memory",
                },
            )
            alias = root / "alias"
            alias.symlink_to(project, target_is_directory=True)
            file = root / "ordinary-file"
            file.write_text("not a directory\n")
            for bad in (root / "missing", file, alias, root):
                with self.subTest(path=bad), self.assertRaises(ReleaseValidationError):
                    pin.repository_root(bad)
            found, repository = locate_project_source("memory", project, pin.commit)
            self.assertEqual(found, pin)
            self.assertEqual(repository, root)


if __name__ == "__main__":
    unittest.main()
