from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from unittest.mock import patch

from tools.release_foundation import bundle_io, trusted_tools
from tools.release_foundation import repository as repository_support
from tools.release_foundation.errors import ReleaseValidationError
from tools.release_foundation.repository import verify_exact_pinned_worktree
from tools.release_gate_runner.execution import sanitized_environment
from tools.release_gate_runner.materialization import materialize_pinned_checkout
from tools.release_lock_creation import git_capture as lock_creation_git
from tools.release_support import archives, external_tests, identity, inputs
from tools.release_support import audit as release_audit

_GIT = "/usr/bin/git"


class BundleStagingTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX private files")
    def test_exclusive_write_without_path_chmod(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("os.chmod", side_effect=NotImplementedError):
                bundle_io.write_file(root, "notice", b"first")
                with self.assertRaises(ReleaseValidationError):
                    bundle_io.write_file(root, "notice", b"second")
            self.assertEqual((root / "notice").read_bytes(), b"first")
            self.assertEqual(stat.S_IMODE((root / "notice").stat().st_mode), 0o600)


class TrustedGitPlatformTests(unittest.TestCase):
    def test_linux_keeps_unix_checks_without_requiring_macos_stat_flags(self):
        status = SimpleNamespace(st_mode=stat.S_IFREG | 0o755, st_uid=0)
        with (
            patch.object(trusted_tools.sys, "platform", "linux"),
            patch.object(Path, "lstat", return_value=status),
        ):
            self.assertEqual(trusted_tools.trusted_git_executable(), _GIT)

    def test_macos_still_requires_the_protected_file_flag(self):
        for flags in (None, 0, stat.SF_RESTRICTED):
            status = SimpleNamespace(st_mode=stat.S_IFREG | 0o755, st_uid=0)
            if flags is not None:
                status.st_flags = flags
            with (
                patch.object(trusted_tools.sys, "platform", "darwin"),
                patch.object(Path, "lstat", return_value=status),
            ):
                if flags == stat.SF_RESTRICTED:
                    self.assertEqual(trusted_tools.trusted_git_executable(), _GIT)
                else:
                    with self.assertRaises(ReleaseValidationError):
                        trusted_tools.trusted_git_executable()

    def test_linux_does_not_admit_unowned_writable_nonexecutable_or_linked_git(self):
        for mode, uid in (
            (stat.S_IFREG | 0o755, 501),
            (stat.S_IFREG | 0o775, 0),
            (stat.S_IFREG | 0o644, 0),
            (stat.S_IFLNK | 0o777, 0),
        ):
            status = SimpleNamespace(st_mode=mode, st_uid=uid)
            with (
                patch.object(trusted_tools.sys, "platform", "linux"),
                patch.object(Path, "lstat", return_value=status),
                self.assertRaises(ReleaseValidationError),
            ):
                trusted_tools.trusted_git_executable()


class ExactReleaseRepositoryTests(unittest.TestCase):
    def test_grouped_core_migrations_are_staged_without_admitting_unrelated_sql(self) -> None:
        accepted = "branespace/data_layer/sqlite/migrations/substrate/0001_fixture.sql"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "accepted"
            archives.stage_release_source(destination, source_payloads={accepted: b"SELECT 1;"})
            self.assertEqual((destination / accepted).read_bytes(), b"SELECT 1;")
            for relative in (
                "branespace/app/migrations/0001_fixture.sql",
                "branespace/app/migrations/substrate/0001_fixture.sql",
                "branespace/data_layer/sqlite/other/substrate/0001_fixture.sql",
                "branespace/data_layer/sqlite/migrations/substrate/private.txt",
                "branespace/data_layer/mysql/database/credentials.json",
                "branespace/data_layer/mysql/database/nested/fingerprint_profile.json",
                "branespace/kernel/fingerprint_profile.json",
                "branespace/app/services/onboarding/other.json",
                "branespace/app/services/onboarding/provider_policy.toml",
                "branespace/app/services/onboarding/nested/provider_policy.json",
            ):
                with self.subTest(path=relative), self.assertRaises(ReleaseValidationError):
                    archives.stage_release_source(
                        root / "rejected", source_payloads={relative: b"unclassified"}
                    )
            self.assertFalse((root / "rejected").exists())

    def test_release_source_staging_is_a_package_only_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "source"

            archives.stage_release_source(destination)

            for backend in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
                relative = Path(f"branespace/data_layer/{backend}/migrations")
                origin = identity.REPOSITORY_ROOT / relative
                staged = destination / relative
                expected = {p.relative_to(origin): p.read_bytes() for p in origin.rglob("*.sql")}
                copied = {p.relative_to(staged): p.read_bytes() for p in staged.rglob("*.sql")}
                self.assertTrue(expected)
                self.assertEqual(copied, expected)
            for relative in (
                *identity.CORE_LEGAL_SOURCE_FILES,
                *identity.CORE_DATABASE_PROFILE_FILES,
                *identity.CORE_ONBOARDING_POLICY_FILES,
            ):
                self.assertEqual(
                    (destination / relative).read_bytes(),
                    (identity.REPOSITORY_ROOT / relative).read_bytes(),
                )
            for relative in identity.CORE_SOURCE_ONLY_DOCUMENTS:
                self.assertFalse((destination / relative).exists())
            self.assertTrue((destination / "branespace/release_identity/__init__.py").is_file())
            self.assertFalse((destination / "tests").exists())
            self.assertFalse(any(path.name == ".DS_Store" for path in destination.rglob("*")))

    def test_acceptance_audit_output_is_outside_every_source_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            evidence = root / "evidence"
            evidence.mkdir()
            closeout = root / "closeout"
            closeout.mkdir()
            sources = tuple(root / name for name in ("core", "ollama", "openai", "plugin"))
            for source in sources:
                source.mkdir()

            for source in sources:
                with (
                    self.subTest(source=source.name),
                    self.assertRaisesRegex(
                        ReleaseValidationError,
                        "outside source repositories",
                    ),
                ):
                    release_audit._canonical_absent_output(
                        source / "acceptance-audit.json",
                        evidence_root=evidence,
                        source_roots=sources,
                    )

            destination = release_audit._canonical_absent_output(
                closeout / "acceptance-audit.json",
                evidence_root=evidence,
                source_roots=sources,
            )
            self.assertEqual(destination, closeout / "acceptance-audit.json")

    def test_audit_registry_input_mode_and_stability_contract(self) -> None:
        runtime_pin = "a" * 40
        procedure_path = identity.REPOSITORY_ROOT / release_audit.ACCEPTANCE_PROCEDURES_SOURCE_PATH
        procedure_bytes = procedure_path.read_bytes()
        self.assertEqual(stat.S_IMODE(procedure_path.stat().st_mode), 0o644)

        def check_registry(digest: str, expected_error: str):
            lock = {
                "source_pins": {"core": {"commit": runtime_pin}},
                "operator_documents": {
                    "acceptance_procedure_registry": {
                        "bundle_path": release_audit.ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
                        "sha256": digest,
                    }
                },
            }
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
                patch.object(release_audit, "publish_durable_record") as publish,
                self.assertRaisesRegex(ReleaseValidationError, expected_error),
            ):
                release_audit.create_acceptance_audit(
                    Path("/tmp/acceptance-audit.json"),
                    compatibility_lock=Path("/tmp/compatibility-lock.json"),
                    evidence_directory=Path("/tmp/evidence"),
                    runtime_pin=runtime_pin,
                    ollama_provider_repository=Path("/tmp/ollama"),
                    openai_provider_repository=Path("/tmp/openai"),
                    public_text_link_filter_repository=Path("/tmp/public-text-link-filter"),
                    agentic_engine_repository=Path("/tmp/engine"),
                    memory_repository=Path("/tmp/memory"),
                    macos_computer_repository=Path("/tmp/computer"),
                    spatial_local_lexical_repository=Path("/tmp/spatial-local-lexical"),
                )
            publish.assert_not_called()
            return validate

        check_registry(
            release_audit._digest(procedure_bytes), "stop after registry validation"
        ).assert_called_once_with(procedure_bytes)
        check_registry(
            "sha256:" + "0" * 64, "runtime procedure registry differs from the final lock"
        ).assert_not_called()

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
        with _committed_source() as (root, commit):
            base = root.parent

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

    def test_aggregate_limit_is_enforced_before_reading_blob_payloads(self) -> None:
        with _committed_source() as (root, commit):
            with (
                patch.object(repository_support, "_MAX_AGGREGATE_BYTES", 6),
                self.assertRaisesRegex(ReleaseValidationError, "aggregate size limit"),
            ):
                verify_exact_pinned_worktree(root, commit, "bounded source")
            with (
                patch.object(repository_support, "_MAX_FILE_BYTES", 6),
                self.assertRaisesRegex(ReleaseValidationError, "tree entry is unsupported"),
            ):
                verify_exact_pinned_worktree(root, commit, "oversized file")
            with patch.object(repository_support, "_MAX_AGGREGATE_BYTES", 7):
                self.assertEqual(verify_exact_pinned_worktree(root, commit, "exact bound"), root)

    def test_source_larger_than_one_capture_is_read_in_bounded_batches(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "line\nbreak")
            (root / "same.txt").write_bytes(b"pinned\n")
            (root / "same.txt").chmod(0o755)
            (root / "second.txt").write_bytes(b"second")
            (root / "third.txt").write_bytes(b"third!")
            commit = _commit(root)
            with (
                patch.object(repository_support, "_MAX_FILE_BYTES", 8),
                patch.object(
                    repository_support, "_git_bytes", wraps=repository_support._git_bytes
                ) as reads,
            ):
                verified, files = repository_support.verify_and_capture_worktree(
                    root, commit, "batched", include=lambda path: path == "same.txt"
                )
            self.assertEqual(verified, root)
            self.assertEqual(files, {PurePosixPath("same.txt"): (b"pinned\n", True)})
            blobs = [call for call in reads.call_args_list if "--batch" in call.args]
            (listing,) = (call for call in reads.call_args_list if "ls-tree" in call.args)
            self.assertEqual(listing.kwargs["max_stdout"], 16 * 1024 * 1024)
            self.assertEqual(sum("rev-parse" in call.args for call in reads.call_args_list), 2)
            self.assertEqual(sum("cat-file" in call.args for call in reads.call_args_list), 3)
            self.assertEqual(len(blobs), 3)
            self.assertTrue(all(call.kwargs["max_stdout"] <= 8 + 96 for call in blobs))

    def test_rejects_assume_unchanged_byte_drift(self) -> None:
        with _committed_source() as (root, commit):
            _git(root, "update-index", "--assume-unchanged", "tracked.txt")
            (root / "tracked.txt").write_text("drift\n", encoding="utf-8")

            with self.assertRaisesRegex(ReleaseValidationError, "index flags"):
                repository_support.verify_and_capture_worktree(
                    root, commit, "probe", include=lambda _: False
                )

    def test_rejects_skip_worktree_index_flags(self) -> None:
        with _committed_source() as (root, commit):
            _git(root, "update-index", "--skip-worktree", "tracked.txt")

            with self.assertRaisesRegex(ReleaseValidationError, "index flags"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_staged_index_coordinates_that_differ_from_head(self) -> None:
        with _committed_source() as (root, commit):
            (root / "tracked.txt").write_text("staged drift\n", encoding="utf-8")
            _git(root, "add", "tracked.txt")

            with self.assertRaisesRegex(ReleaseValidationError, "index differs"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_index_flags_changed_during_the_worktree_scan_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            name = "test\t日本語\nfile"
            (root / "tracked.txt").rename(root / name)
            commit = _commit(root)
            scan = repository_support._scan_directory

            def change_after_scan(*args, **kwargs):
                scan(*args, **kwargs)
                _git(root, "update-index", "--skip-worktree", name)

            with (
                patch.object(repository_support, "_scan_directory", change_after_scan),
                self.assertRaisesRegex(ReleaseValidationError, "index flags"),
            ):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_ignored_or_untracked_material(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            (root / ".gitignore").write_text("ignored.tmp\n", encoding="utf-8")
            commit = _commit(root)
            (root / "ignored.tmp").write_text("undeclared\n", encoding="utf-8")

            with self.assertRaisesRegex(ReleaseValidationError, "undeclared material"):
                verify_exact_pinned_worktree(root, commit, "probe")

            (root / "ignored.tmp").unlink()
            (root / "extra" / "empty").mkdir(parents=True)
            with self.assertRaisesRegex(ReleaseValidationError, "inventory differs"):
                verify_exact_pinned_worktree(root, commit, "probe")

    def test_rejects_hardlinks_and_non_git_modes(self) -> None:
        with _committed_source() as (root, commit):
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
            (root / "tests").mkdir()
            commit = _commit(root)
            alias = base / "alias"
            alias.symlink_to(root, target_is_directory=True)

            with self.assertRaisesRegex(ReleaseValidationError, "must be canonical"):
                verify_exact_pinned_worktree(alias, commit, "probe")

            ollama = _repository(base / "ollama")
            (ollama / "tests").mkdir()
            agentic = base / "agentic"
            agentic.mkdir()
            environment = external_tests._canonical_provider_repository_environment(
                repository=agentic,
                openai_provider_repository=root,
                ollama_provider_repository=ollama,
            )
            self.assertEqual(
                environment,
                {
                    external_tests.OPENAI_PROVIDER_REPOSITORY_ENV: str(root),
                    external_tests.OLLAMA_PROVIDER_REPOSITORY_ENV: str(ollama),
                },
            )
            with self.assertRaisesRegex(ReleaseValidationError, "not canonical"):
                external_tests._canonical_provider_repository_environment(
                    repository=agentic,
                    openai_provider_repository=alias,
                    ollama_provider_repository=ollama,
                )
            with self.assertRaisesRegex(ReleaseValidationError, "must be distinct"):
                external_tests._canonical_provider_repository_environment(
                    repository=agentic,
                    openai_provider_repository=root,
                    ollama_provider_repository=root,
                )

    def test_rejects_a_git_replace_attempt(self) -> None:
        with _committed_source() as (root, original):
            (root / "tracked.txt").write_text("replacement\n", encoding="utf-8")
            replacement = _commit(root)
            _git(root, "replace", original, replacement)
            _git(root, "checkout", "--detach", original)

            with self.assertRaises(ReleaseValidationError):
                verify_exact_pinned_worktree(root, original, "probe")

    def test_local_fsmonitor_configuration_cannot_execute(self) -> None:
        with _committed_source() as (root, commit):
            marker = root.parent / "fsmonitor-executed"
            hook = root / ".git/fsmonitor-hook"
            hook.write_text(f"#!/bin/sh\n/usr/bin/touch {marker}\n", encoding="utf-8")
            hook.chmod(0o755)
            _git(root, "config", "core.fsmonitor", str(hook))

            verify_exact_pinned_worktree(root, commit, "probe")

            self.assertFalse(marker.exists())

    def test_rejects_repository_alternate_object_authority(self) -> None:
        redirects = (
            (Path(".git/objects/info/alternates"), "alternate-object", "file"),
            (Path(".git/commondir"), "common-directory", "file"),
            (Path(".git/info/grafts"), "graft", "file"),
            (Path(".git/refs/replace"), "replacement-ref", "directory"),
        )
        for relative, message, kind in redirects:
            with self.subTest(relative=relative), _committed_source() as (root, commit):
                redirect = root / relative
                if kind == "directory":
                    redirect.mkdir()
                else:
                    redirect.write_text("/private/tmp/foreign-objects\n", encoding="utf-8")

                with self.assertRaisesRegex(ReleaseValidationError, message):
                    verify_exact_pinned_worktree(root, commit, "probe")

        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            alternates = root / ".git/objects/info/alternates"
            alternates.write_text("/private/tmp/foreign-objects\n", encoding="utf-8")
            with (
                patch.object(lock_creation_git.bundle_io, "run_captured_process_bytes") as run,
                self.assertRaisesRegex(ReleaseValidationError, "alternate-object"),
            ):
                lock_creation_git.git_bytes(root, "rev-parse", "HEAD")
            run.assert_not_called()

        transient_authorities = (
            *((relative, kind) for relative, _message, kind in redirects),
            (Path(".git/packed-refs"), "file"),
        )
        for relative, kind in transient_authorities:
            with self.subTest(late_relative=relative), tempfile.TemporaryDirectory() as temporary:
                root = _repository(Path(temporary).resolve() / "source")
                redirect = root / relative

                def inject_redirect(
                    *_args: object,
                    target: Path = redirect,
                    target_kind: str = kind,
                    **_kwargs: object,
                ) -> bytes:
                    if target_kind == "directory":
                        target.mkdir()
                        target.rmdir()
                    else:
                        target.write_text("/private/tmp/foreign-objects\n", encoding="utf-8")
                        target.unlink()
                    return b"trusted output"

                with (
                    patch.object(
                        lock_creation_git.bundle_io,
                        "run_captured_process_bytes",
                        side_effect=inject_redirect,
                    ) as run,
                    self.assertRaisesRegex(
                        ReleaseValidationError,
                        "object authority changed",
                    ),
                ):
                    lock_creation_git.git_bytes(root, "rev-parse", "HEAD")
                run.assert_called_once()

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


@contextmanager
def _committed_source():
    with tempfile.TemporaryDirectory() as temporary:
        root = _repository(Path(temporary).resolve() / "source")
        yield root, _commit(root)


def _repository(path: Path) -> Path:
    path.mkdir(mode=0o700)
    _git(path, "init", "--initial-branch=main")
    _git(path, "config", "maintenance.auto", "false")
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
