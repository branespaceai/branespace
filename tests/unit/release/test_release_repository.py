from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation import repository as repository_support
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_gate_runner.execution import sanitized_environment
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_support import audit as release_audit
from tools.release_support import identity, inputs

_GIT = "/usr/bin/git"


class ExactReleaseRepositoryTests(unittest.TestCase):
    def test_audit_registry_input_mode_and_stability_contract(self) -> None:
        runtime_pin = "a" * 40
        procedure_path = identity.REPOSITORY_ROOT / release_audit.ACCEPTANCE_PROCEDURES_BUNDLE_PATH
        procedure_bytes = procedure_path.read_bytes()
        lock = {
            "source_pins": {"core": {"commit": runtime_pin}},
            "operator_documents": {
                "acceptance_procedure_registry": {
                    "bundle_path": release_audit.ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
                    "sha256": release_audit._digest(procedure_bytes),
                }
            },
        }
        self.assertEqual(stat.S_IMODE(procedure_path.stat().st_mode), 0o644)
        with (
            patch.object(release_audit, "validate_release_inputs"),
            patch.object(
                release_audit,
                "_read_private_file",
                return_value=release_audit.canonical_json_bytes(lock),
            ),
            patch.object(release_audit, "_load_exact_lock", return_value=lock),
            patch.object(
                release_audit,
                "validate_acceptance_procedures_bytes",
                side_effect=ReleaseValidationError("stop after registry validation"),
            ) as validate,
            self.assertRaisesRegex(ReleaseValidationError, "stop after registry validation"),
        ):
            release_audit.create_acceptance_audit(
                Path("/tmp/acceptance-audit.json"),
                compatibility_lock=Path("/tmp/compatibility-lock.json"),
                evidence_directory=Path("/tmp/evidence"),
                runtime_pin=runtime_pin,
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
            )
        validate.assert_called_once_with(procedure_bytes)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for mode in (0o600, 0o664, 0o755):
                with self.subTest(mode=oct(mode)):
                    registry = root / f"registry-{mode:o}.json"
                    registry.write_bytes(b"{}")
                    registry.chmod(mode)
                    with self.assertRaisesRegex(
                        ReleaseValidationError,
                        "canonical tracked regular file",
                    ):
                        release_audit._read_tracked_registry_file(registry)
            directory = root / "registry-directory"
            directory.mkdir(mode=0o755)
            with self.assertRaisesRegex(ReleaseValidationError, "canonical tracked regular file"):
                release_audit._read_tracked_registry_file(directory)

            registry = root / "registry.json"
            registry.write_bytes(b"{}")
            registry.chmod(0o644)
            with (
                patch.object(release_audit.os, "geteuid", return_value=os.geteuid() + 1),
                self.assertRaisesRegex(
                    ReleaseValidationError,
                    "canonical tracked regular file",
                ),
            ):
                release_audit._read_tracked_registry_file(registry)
            symlink = root / "registry-symlink.json"
            symlink.symlink_to(registry)
            with self.assertRaisesRegex(ReleaseValidationError, "registry is unavailable"):
                release_audit._read_tracked_registry_file(symlink)
            os.link(registry, root / "registry-hardlink.json")
            with self.assertRaisesRegex(ReleaseValidationError, "canonical tracked regular file"):
                release_audit._read_tracked_registry_file(registry)

        with tempfile.TemporaryDirectory() as temporary:
            registry = Path(temporary) / "registry.json"
            registry.write_bytes(b"{}")
            registry.chmod(0o644)
            real_fstat = release_audit.os.fstat
            calls = 0

            def fstat_then_change_mode(descriptor: int) -> os.stat_result:
                nonlocal calls
                status = real_fstat(descriptor)
                calls += 1
                if calls == 1:
                    registry.chmod(0o600)
                return status

            with (
                patch.object(release_audit.os, "fstat", side_effect=fstat_then_change_mode),
                self.assertRaisesRegex(ReleaseValidationError, "changed while it was read"),
            ):
                release_audit._read_tracked_registry_file(registry)

        with tempfile.TemporaryDirectory() as temporary:
            private_lock = Path(temporary) / "compatibility-lock.json"
            private_lock.write_bytes(b"{}")
            private_lock.chmod(0o644)
            with self.assertRaisesRegex(ReleaseValidationError, "private regular file"):
                release_audit._read_private_file(
                    private_lock,
                    label="compatibility lock",
                )

        mismatched_lock = {
            **lock,
            "operator_documents": {
                "acceptance_procedure_registry": {
                    "bundle_path": release_audit.ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
                    "sha256": "sha256:" + "0" * 64,
                }
            },
        }
        with (
            patch.object(release_audit, "validate_release_inputs"),
            patch.object(
                release_audit,
                "_read_private_file",
                return_value=release_audit.canonical_json_bytes(mismatched_lock),
            ),
            patch.object(release_audit, "_load_exact_lock", return_value=mismatched_lock),
            patch.object(release_audit, "validate_acceptance_procedures_bytes") as validate,
            patch.object(release_audit, "publish_durable_record") as publish,
            self.assertRaisesRegex(
                ReleaseValidationError,
                "runtime procedure registry differs from the final lock",
            ),
        ):
            release_audit.create_acceptance_audit(
                Path("/tmp/acceptance-audit.json"),
                compatibility_lock=Path("/tmp/compatibility-lock.json"),
                evidence_directory=Path("/tmp/evidence"),
                runtime_pin=runtime_pin,
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
            )
        validate.assert_not_called()
        publish.assert_not_called()

    def test_qualified_core_gate_delegates_to_the_exact_scanner(self) -> None:
        runtime_pin = "a" * 40
        error = ReleaseValidationError("Core runtime worktree contains undeclared material")

        with (
            patch.object(inputs, "verify_exact_pinned_worktree", side_effect=error) as verify,
            self.assertRaisesRegex(ReleaseValidationError, "undeclared material"),
        ):
            inputs.validate_release_git_state(runtime_pin)

        verify.assert_called_once_with(identity.REPOSITORY_ROOT, runtime_pin, "Core runtime")

    def test_accepts_an_exact_closed_worktree(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = _repository(base / "source")
            commit = _commit(root)

            self.assertEqual(
                verify_exact_pinned_worktree(root, commit, "probe"),
                root,
            )
            workspace = base / "workspace"
            workspace.mkdir(mode=0o700)
            previous_umask = os.umask(0o077)
            try:
                materialized = materialize_pinned_checkout(
                    root,
                    expected_commit=commit,
                    role="core_runtime",
                    workspace=workspace,
                    environment=sanitized_environment(workspace),
                )
            finally:
                os.umask(previous_umask)
            self.assertEqual(stat.S_IMODE((materialized / "tracked.txt").stat().st_mode), 0o644)

    def test_rejects_assume_unchanged_byte_drift(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            _git(root, "update-index", "--assume-unchanged", "tracked.txt")
            (root / "tracked.txt").write_text("drift\n", encoding="utf-8")

            with self.assertRaisesRegex(ReleaseValidationError, "index flags"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_skip_worktree_index_flags(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            _git(root, "update-index", "--skip-worktree", "tracked.txt")

            with self.assertRaisesRegex(ReleaseValidationError, "index flags"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_staged_index_coordinates_that_differ_from_head(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            (root / "tracked.txt").write_text("staged drift\n", encoding="utf-8")
            _git(root, "add", "tracked.txt")

            with self.assertRaisesRegex(ReleaseValidationError, "index differs"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_ignored_or_untracked_material(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            (root / ".gitignore").write_text("ignored.tmp\n", encoding="utf-8")
            commit = _commit(root)
            (root / "ignored.tmp").write_text("undeclared\n", encoding="utf-8")

            with self.assertRaisesRegex(ReleaseValidationError, "undeclared material"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_hardlinks_and_non_git_modes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            os.link(root / "tracked.txt", root / "alias.txt")

            with self.assertRaisesRegex(ReleaseValidationError, "non-private file"):
                verify_exact_pinned_worktree(root, commit, "probe")

            (root / "alias.txt").unlink()
            (root / "tracked.txt").chmod(0o600)
            with self.assertRaisesRegex(ReleaseValidationError, "mode or identity"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_noncanonical_symlinked_repository_spelling(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            root = _repository(base / "source")
            commit = _commit(root)
            alias = base / "alias"
            alias.symlink_to(root, target_is_directory=True)

            with self.assertRaisesRegex(ReleaseValidationError, "must be canonical"):
                verify_exact_pinned_worktree(alias, commit, "probe")

    def test_rejects_a_git_replace_attempt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            original = _commit(root)
            (root / "tracked.txt").write_text("replacement\n", encoding="utf-8")
            replacement = _commit(root)
            _git(root, "replace", original, replacement)
            _git(root, "checkout", "--detach", original)

            with self.assertRaises(ReleaseValidationError):
                verify_exact_pinned_worktree(root, original, "probe")

    def test_local_fsmonitor_configuration_cannot_execute(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            marker = root.parent / "fsmonitor-executed"
            hook = root / ".git/fsmonitor-hook"
            hook.write_text(f"#!/bin/sh\n/usr/bin/touch {marker}\n", encoding="utf-8")
            hook.chmod(0o755)
            _git(root, "config", "core.fsmonitor", str(hook))

            verify_exact_pinned_worktree(root, commit, "probe")

            self.assertFalse(marker.exists())

    def test_rejects_repository_alternate_object_authority(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            alternates = root / ".git/objects/info/alternates"
            alternates.write_text("/private/tmp/foreign-objects\n", encoding="utf-8")

            with self.assertRaisesRegex(ReleaseValidationError, "alternate-object"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_a_late_nested_inventory_change(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            nested = root / "nested"
            nested.mkdir()
            (nested / "value.txt").write_text("nested\n", encoding="utf-8")
            commit = _commit(root)
            real_listdir = repository_support.os.listdir
            calls = 0

            def add_after_nested_snapshot(descriptor: int) -> list[str]:
                nonlocal calls
                result = real_listdir(descriptor)
                calls += 1
                if calls == 2:
                    (nested / "late.txt").write_text("late\n", encoding="utf-8")
                return result

            with (
                patch.object(
                    repository_support.os,
                    "listdir",
                    side_effect=add_after_nested_snapshot,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "inventory changed"),
            ):
                verify_exact_pinned_worktree(root, commit, "probe")
            self.assertTrue((nested / "late.txt").is_file())


def _repository(path: Path) -> Path:
    path.mkdir(mode=0o700)
    _git(path, "init", "--initial-branch=main")
    _git(path, "config", "user.name", "Release Test")
    _git(path, "config", "user.email", "release@example.invalid")
    (path / "tracked.txt").write_text("pinned\n", encoding="utf-8")
    (path / "tracked.txt").chmod(0o644)
    return path


def _commit(repository: Path) -> str:
    _git(repository, "add", "--all")
    _git(repository, "commit", "--quiet", "--message", "fixture")
    return _git(repository, "rev-parse", "HEAD").stdout.strip()


def _git(repository: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        (_GIT, "-C", str(repository), *arguments),
        check=True,
        capture_output=True,
        text=True,
    )


if __name__ == "__main__":
    unittest.main()
