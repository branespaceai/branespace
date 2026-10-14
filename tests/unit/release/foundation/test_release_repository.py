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
from tools.release_lock_creation import git_capture as lock_creation_git
from tools.release_support import archives, external_tests, identity, inputs
from tools.release_support import audit as release_audit

_GIT = "/usr/bin/git"


class ExactReleaseRepositoryTests(unittest.TestCase):
    def test_grouped_core_migrations_are_staged_without_admitting_unrelated_sql(self) -> None:
        accepted = "branespace/data_layer/sqlite/migrations/substrate/0001_fixture.sql"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / "accepted"
            archives.stage_release_source(destination, source_payloads={accepted: b"SELECT 1;"})
            self.assertEqual((destination / accepted).read_bytes(), b"SELECT 1;")
            for relative in (
                "branespace/app/migrations/substrate/0001_fixture.sql",
                "branespace/data_layer/sqlite/other/substrate/0001_fixture.sql",
                "branespace/data_layer/sqlite/migrations/substrate/private.txt",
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

            migrations = tuple(
                sorted(
                    path.name
                    for path in (destination / "branespace/data_layer/sqlite/migrations").rglob(
                        "*.sql"
                    )
                )
            )
            # Source staging includes the explicit current migration inventory;
            # the old release profile's expected installed inventory stays separate.
            expected_migrations = identity.EXPECTED_MIGRATIONS + (
                "0024_agent_session_content_deletion_queue.sql",
                "0025_conversation_artifact_output_profiles.sql",
                "0026_durable_conversation_sequential_profile.sql",
                "0027_conversation_sequential_authority_binding.sql",
                "0028_agent_run_sequential_contextual_challenges.sql",
                "0029_conversation_contextual_sequential_profile.sql",
                "0030_contextual_sequential_delegations.sql",
                "0031_conversation_web_presenter_binding.sql",
                "0032_conversation_sequential_contract_profiles.sql",
                "0033_agent_run_sequential_composition_presets_v2.sql",
                "0034_conversation_native_tool_sequential_profiles.sql",
                "0035_conversation_native_tool_sequential_profiles_v3.sql",
                "0036_plugin_domain_record_current.sql",
                "0037_conversation_native_tool_sequential_profiles_v4.sql",
                "0038_conversation_contextual_artifact_custody_profile_v5.sql",
                "0039_relevance_host_projection_coordination.sql",
                "0040_relevance_query_operations.sql",
                "0041_local_shell_browser_bindings.sql",
                "0042_agent_run_sequential_composition_presets_v5.sql",
                "0043_agent_tool_operation_approvals.sql",
                "0044_agent_tool_invocation_lineage.sql",
                "0045_agent_run_function_tool_composition_presets.sql",
                "0046_function_tool_preset_execution_profile.sql",
                "0047_function_tool_sequential_delegations.sql",
                "0048_custom_remote_tool_sources.sql",
                "0049_catalog_operation_lineage.sql",
                "0050_function_tool_conversation_turn_profiles.sql",
                "0051_function_tool_initial_challenge_profiles.sql",
                "0052_external_authorization_registration_slots.sql",
                "0053_derived_tool_operation_approvals.sql",
                "0054_contextual_feedback.sql",
                "0055_conversation_relevance_source.sql",
                "0056_relation_adjacency_lookup.sql",
                "0057_event_identity_lookups.sql",
                "0058_optional_contextual_function_tool_presets.sql",
                "0059_optional_contextual_function_tool_delegations.sql",
                "0060_optional_contextual_function_tool_turns.sql",
                "0061_optional_contextual_function_tool_challenges.sql",
                "0062_operational_failures.sql",
            )
            self.assertEqual(migrations, expected_migrations)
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
                ollama_provider_repository=Path("/tmp/ollama"),
                openai_provider_repository=Path("/tmp/openai"),
                public_text_link_filter_repository=Path("/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
                spatial_local_lexical_repository=Path("/tmp/spatial-local-lexical"),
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
                ollama_provider_repository=Path("/tmp/ollama"),
                openai_provider_repository=Path("/tmp/openai"),
                public_text_link_filter_repository=Path("/tmp/public-text-link-filter"),
                agentic_engine_repository=Path("/tmp/engine"),
                memory_repository=Path("/tmp/memory"),
                macos_computer_repository=Path("/tmp/computer"),
                spatial_local_lexical_repository=Path("/tmp/spatial-local-lexical"),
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

    def test_aggregate_limit_is_enforced_before_reading_blob_payloads(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            commit = _commit(root)
            with (
                patch.object(repository_support, "_MAX_AGGREGATE_BYTES", 6),
                self.assertRaisesRegex(ReleaseValidationError, "aggregate size limit"),
            ):
                verify_exact_pinned_worktree(root, commit, "bounded source")
            with patch.object(repository_support, "_MAX_AGGREGATE_BYTES", 7):
                self.assertEqual(verify_exact_pinned_worktree(root, commit, "exact bound"), root)

    def test_source_larger_than_one_capture_is_read_in_bounded_batches(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = _repository(Path(temporary).resolve() / "source")
            (root / "second.txt").write_bytes(b"second")
            (root / "third.txt").write_bytes(b"third!")
            commit = _commit(root)
            with (
                patch.object(repository_support, "_MAX_FILE_BYTES", 8),
                patch.object(
                    repository_support, "_git_bytes", wraps=repository_support._git_bytes
                ) as reads,
            ):
                self.assertEqual(verify_exact_pinned_worktree(root, commit, "batched"), root)
            blobs = [call for call in reads.call_args_list if "--batch" in call.args]
            self.assertEqual(len(blobs), 3)
            self.assertTrue(all(call.kwargs["max_stdout"] <= 8 + 96 for call in blobs))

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
        redirects = (
            (Path(".git/objects/info/alternates"), "alternate-object", "file"),
            (Path(".git/commondir"), "common-directory", "file"),
            (Path(".git/info/grafts"), "graft", "file"),
            (Path(".git/refs/replace"), "replacement-ref", "directory"),
        )
        for relative, message, kind in redirects:
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as temporary:
                root = _repository(Path(temporary).resolve() / "source")
                commit = _commit(root)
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
                patch.object(lock_creation_git, "run_captured_process_bytes") as run,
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
                        lock_creation_git,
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
