from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from unittest.mock import patch

from tests.unit.release.compatibility.test_provider_snapshot_provenance import (
    _commit,
    _repository,
    _scenario,
)
from tests.unit.release.plugin_source.test_monorepo_source_release import monorepo_fixture
from tools.compatibility import provider_snapshot_provenance as provenance
from tools.plugin_source_release.model import ROLE_CONTRACTS
from tools.release_foundation import bundle_io
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_lock_creation import git_capture


class MonorepoCaptureTests(unittest.TestCase):
    def test_lock_capture_uses_project_blobs_and_one_full_checkout_check(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, lock = monorepo_fixture(Path(raw))
            inputs = {
                r.role: (mono / r.source_subpath, r.commit) for r in fixture.spec.repositories
            }
            with patch.object(
                git_capture, "verify_exact_pinned_worktree", wraps=verify_exact_pinned_worktree
            ) as verify:
                sources = git_capture.exact_clean_repositories(inputs)
            self.assertEqual(verify.call_count, 1)
            self.assertEqual(verify.call_args.args[0], mono)
            for contract in ROLE_CONTRACTS:
                source = sources[contract.role]
                self.assertEqual(source.source_pin.as_dict(), lock["source_pins"][contract.role])
                capture = git_capture._capture_plugin(
                    source,
                    source_root=contract.source_root,
                    destination=fixture.root / "catalog" / contract.role,
                    expected_id=contract.plugin_id,
                )
                self.assertEqual(capture.plugin_id, contract.plugin_id)
                self.assertEqual(
                    git_capture.read_pinned_file(source, PurePosixPath("README.md")).contents,
                    (source.project_root / "README.md").read_bytes(),
                )

    def test_literal_subtree_blob_keeps_mode_and_distinct_bundle_path_policy(self):
        with tempfile.TemporaryDirectory() as raw:
            root = _repository(Path(raw).resolve() / "repo")
            project = root / "memory"
            project.mkdir()
            path = project / "λ[1].sh"
            path.write_bytes(b"test")
            path.chmod(0o700)
            source = git_capture.ExactRepository("memory", "repo", root, _commit(root), "memory")
            path.unlink()
            self.assertEqual(
                git_capture.read_pinned_file(source, PurePosixPath(path.name)),
                git_capture.PinnedFile(b"test", True),
            )
            with self.assertRaisesRegex(ReleaseValidationError, "ASCII"):
                bundle_io.read_pinned_file(source, PurePosixPath("memory", path.name))
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe"):
                git_capture.read_pinned_file(source, PurePosixPath("../memory", path.name))

    def test_shared_checkout_with_conflicting_pins_or_dirty_siblings_is_rejected(self):
        with tempfile.TemporaryDirectory() as raw:
            fixture, mono, _lock = monorepo_fixture(Path(raw))
            inputs = {
                r.role: (mono / r.source_subpath, r.commit) for r in fixture.spec.repositories
            }
            with self.assertRaisesRegex(ReleaseValidationError, "conflicting"):
                git_capture.exact_clean_repositories(
                    inputs | {"memory": (mono / "memory", "a" * 40)}
                )
            (mono / "README.md").write_text("dirty outside requested project\n")
            with self.assertRaises(ReleaseValidationError):
                git_capture.exact_clean_repositories({"memory": inputs["memory"]})

    def test_provider_provenance_binds_the_monorepo_commit_and_exact_project(self):
        for snapshot in provenance.SNAPSHOT_NAMES:
            with self.subTest(snapshot=snapshot), tempfile.TemporaryDirectory() as raw:
                scenario, mono = monorepo_snapshot(Path(raw).resolve(), snapshot)
                self.assertEqual(
                    scenario.verify().runtime_artifact_revision, scenario.runtime_artifact_revision
                )
                receipt = scenario.receipt()
                receipt["origin"]["plugin_root"] = "."
                scenario.write_receipt(receipt)
                scenario.commit_runtime()
                with self.assertRaisesRegex(ReleaseValidationError, "exact pin"):
                    scenario.verify()
                self.assertTrue((mono / snapshot / "plugin.json").is_file())

    def test_provider_provenance_rechecks_sibling_changes_after_reading_blobs(self):
        with tempfile.TemporaryDirectory() as raw:
            scenario, mono = monorepo_snapshot(Path(raw).resolve(), "provider.openai")
            real_read = git_capture.read_pinned_file
            changed = False

            def read(source, relative):
                nonlocal changed
                result = real_read(source, relative)
                if not changed and source.role == "provider_snapshot_origin":
                    (mono / "README.md").write_text("changed during verification\n")
                    changed = True
                return result

            with (
                patch.object(git_capture, "read_pinned_file", side_effect=read),
                self.assertRaises(ReleaseValidationError),
            ):
                scenario.verify()
            self.assertTrue(changed)


def monorepo_snapshot(root, snapshot):
    scenario = _scenario(root, snapshot=snapshot)
    mono = _repository(root / "plugins")
    project = mono / snapshot
    shutil.copytree(scenario.provider_repository, project, ignore=shutil.ignore_patterns(".git"))
    (mono / "README.md").write_text("Common repository\n")
    scenario.provider_pin = _commit(mono)
    scenario.provider_repository = project
    receipt = scenario.receipt()
    receipt["origin"] = {
        "repository_id": "branespace_plugins",
        "commit": scenario.provider_pin,
        "plugin_root": snapshot,
    }
    scenario.write_receipt(receipt)
    scenario.commit_runtime()
    return scenario, mono


if __name__ == "__main__":
    unittest.main()
