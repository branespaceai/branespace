from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from functools import cache
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

from tests.unit.release.plugin_source.plugin_source_release_archive_fixtures import archive_files
from tests.unit.release.plugin_source.test_plugin_source_release import (
    _commit_fixture,
    _fixture,
    _git,
    _source_template,
    _template_root,
)
from tools.compatibility.compatibility_lock import validate_compatibility_lock_bytes
from tools.compatibility.compatibility_primitives import (
    CompatibilityLockError,
    canonical_json_bytes,
)
from tools.plugin_source_release import (
    PluginSourceReleaseError,
    build_plugin_source_artifact,
)
from tools.plugin_source_release.capture import _capture_full_tree, capture_repositories
from tools.plugin_source_release.model import ROLE_CONTRACTS
from tools.release_foundation import repository as git_repository
from tools.web_shell.runtime_harness import runtime


@cache
def _monorepo_template():
    _root, sources, lock_bytes = _source_template()
    mono = _template_root()
    for source in sources:
        shutil.copytree(
            source.root, mono / source.repository_id, ignore=shutil.ignore_patterns(".git")
        )
    (mono / "README.md").write_text("This belongs to the repository, not any project.\n")
    commit = _commit_fixture(mono, "monorepo")
    repositories = tuple(
        replace(
            source,
            repository_id="branespace_plugins",
            root=mono,
            commit=commit,
            source_subpath=source.repository_id,
        )
        for source in sources
    )
    lock = json.loads(lock_bytes)
    for source in repositories:
        lock["source_pins"][source.role] = source.source_pin.as_dict()
    return mono, repositories, canonical_json_bytes(lock)


@contextmanager
def monorepo_fixture():
    with tempfile.TemporaryDirectory() as raw:
        fixture = _fixture(Path(raw), template=_monorepo_template)
        yield fixture, fixture.spec.repositories[0].root, json.loads(fixture.lock_path.read_bytes())


class MonorepoSourceReleaseTests(unittest.TestCase):
    def test_build_and_replay_each_project_without_siblings(self):
        with monorepo_fixture() as (fixture, mono, _lock):
            identity = build_plugin_source_artifact(fixture.spec)
            self.assertEqual(
                identity, fixture.validate(fixture.spec.output, identity.archive_sha256)
            )
            files = archive_files(fixture.spec.output)
            records = json.loads(files["manifest.json"])["repositories"]
            self.assertEqual(len(records), 7)
            for record in records:
                role = record["role"]
                self.assertEqual(record["repository_id"], "branespace_plugins")
                subtree = _git(
                    mono, "rev-parse", record["commit"] + ":" + record["source_subpath"]
                ).stdout.strip()
                self.assertEqual(record["git_tree_sha1"], subtree)
                self.assertEqual(files[f"sources/{role}/README.md"], f"# {role}\n".encode())
                binding = record["runtime_dependencies"]["qualification_binding"]
                self.assertEqual(binding["source_subpath"], record["source_subpath"])
                self.assertEqual(binding["repository_id"], "branespace_plugins")
                self.assertNotIn(f"sources/{role}/memory/plugin.json", files)

    def test_historical_runtime_harness_consumes_locked_monorepo_project_paths(self):
        with monorepo_fixture() as (fixture, mono, lock):
            # This archive projects just the seven external sources. The stable
            # installed harness also consumes Core stewards and Context Compaction.
            lock = {**lock, "release": {**lock["release"], "version": "0.1.0rc1"}}
            context = SimpleNamespace(
                source_pins=lock["source_pins"],
                lock=lock,
                spec=SimpleNamespace(
                    repositories={
                        runtime._CONTEXT_ROLE_BY_RELEASE_ROLE[r.role]: mono / r.source_subpath
                        for r in fixture.spec.repositories
                    }
                ),
            )
            snapshot = runtime._capture_runtime_catalog(context)
            self.assertEqual(len(snapshot.plugin_ids), 7)
            by_role = {r.role: r for r in fixture.spec.repositories}
            self.assertEqual(
                snapshot.coordinates,
                tuple(
                    (
                        contract.role,
                        mono,
                        "branespace_plugins",
                        by_role[contract.role].commit,
                        by_role[contract.role].source_subpath,
                    )
                    for contract in ROLE_CONTRACTS
                ),
            )
            self.assertTrue(
                all(not file.relative.startswith("sources/") for file in snapshot.files)
            )

    def test_common_checkout_is_verified_before_and_after_capture(self):
        with monorepo_fixture() as (fixture, mono, lock):
            with (
                patch(
                    "tools.plugin_source_release.capture.verify_and_capture_worktree",
                    wraps=git_repository.verify_and_capture_worktree,
                ) as capture,
                patch(
                    "tools.plugin_source_release.capture.verify_exact_pinned_worktree",
                    wraps=git_repository.verify_exact_pinned_worktree,
                ) as verify,
            ):
                capture_repositories(fixture.spec.repositories, compatibility_lock=lock)
            capture.assert_called_once()
            verify.assert_called_once_with(
                mono, fixture.spec.repositories[0].commit, "plugin source"
            )
            self.assertEqual(capture.call_args.args, verify.call_args.args)
            self.assertEqual(
                capture.call_args.kwargs["listing_limit"], git_repository.MAX_GIT_METADATA_BYTES
            )
            included = capture.call_args.kwargs["include"]
            self.assertTrue(included("memory/plugin.json"))
            self.assertFalse(included("memory.extra/plugin.json"))

    def test_listing_limit_is_project_relative_and_inclusive(self):
        project = PurePosixPath("memory")
        files = {project / "a": (b"", False), PurePosixPath("other/b"): (b"", False)}
        size = len(b"100644 blob " + b"0" * 40 + b"\ta\0")
        with patch("tools.plugin_source_release.capture.MAX_PINNED_FILE_BYTES", size):
            self.assertEqual(_capture_full_tree(files, project)[0].relative, "a")
            files[project / "ab"] = files.pop(project / "a")
            with self.assertRaisesRegex(PluginSourceReleaseError, "size limit"):
                _capture_full_tree(files, project)

    def test_dirty_sibling_or_ignored_file_is_rejected(self):
        for relative in ("README.md", "memory/.cache/private.txt"):
            with self.subTest(relative=relative), monorepo_fixture() as (fixture, mono, _lock):
                target = mono / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("unrecorded\n")
                with self.assertRaises(PluginSourceReleaseError):
                    build_plugin_source_artifact(fixture.spec)
                self.assertFalse(fixture.spec.output.exists())

    def test_duplicate_role_does_not_collapse_into_a_valid_inventory(self):
        with monorepo_fixture() as (fixture, _mono, lock):
            repositories = fixture.spec.repositories
            with self.assertRaises(PluginSourceReleaseError):
                capture_repositories((*repositories, repositories[0]), compatibility_lock=lock)

    def test_wrong_missing_or_ambiguous_project_pin_is_rejected(self):
        with monorepo_fixture() as (fixture, _mono, lock):
            original = lock["source_pins"]["memory"].copy()
            for change in (
                {"source_subpath": "provider.openai"},
                {"source_subpath": "../memory"},
                {"source_subpath": "."},
                {"repository_id": "memory"},
                {"unknown": "memory"},
            ):
                with self.subTest(change=change):
                    lock["source_pins"]["memory"] = original | change
                    with self.assertRaises(CompatibilityLockError):
                        validate_compatibility_lock_bytes(canonical_json_bytes(lock))
            lock["source_pins"]["memory"] = {
                k: v for k, v in original.items() if k != "source_subpath"
            }
            with self.assertRaises(CompatibilityLockError):
                validate_compatibility_lock_bytes(canonical_json_bytes(lock))
            with self.assertRaises(PluginSourceReleaseError):
                replace(fixture.spec.repositories[1], source_subpath="provider.openai")

    def test_checkout_root_cannot_be_replaced_by_project_path_or_output_parent(self):
        with monorepo_fixture() as (fixture, mono, _lock):
            with self.assertRaises(PluginSourceReleaseError):
                build_plugin_source_artifact(
                    replace(fixture.spec, output=mono / "candidate.tar.gz")
                )
            repositories = tuple(
                replace(r, root=mono / r.source_subpath) for r in fixture.spec.repositories
            )
            with self.assertRaises(PluginSourceReleaseError):
                build_plugin_source_artifact(replace(fixture.spec, repositories=repositories))


if __name__ == "__main__":
    unittest.main()
