from __future__ import annotations

import argparse
import json
import os
import signal
import stat
import sys
import tempfile
import unittest
import uuid
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.four_role.test_four_role_acceptance import (
    PROJECT_ROOT,
    _digest,
    _lock_fixture,
    _minimal_config,
)
from tools.compatibility.compatibility_lock import (
    ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
    ACCEPTANCE_PROCEDURES_SOURCE_PATH,
    canonical_json_bytes,
)
from tools.four_role_acceptance_support import cli as live_cli
from tools.four_role_acceptance_support import evidence_staging, evidence_transaction, report
from tools.four_role_acceptance_support import four_role_acceptance as acceptance
from tools.four_role_acceptance_support.acceptance_lock import FourRoleLock, load_four_role_lock
from tools.four_role_acceptance_support.base import (
    SEED_MOVE_TYPES,
    WORKFLOW_MOVE_TYPES,
    AcceptanceOutcome,
    FourRoleAcceptanceError,
    RunIdentity,
)

PROCEDURE_REGISTRY = PROJECT_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH
PUBLISHED_NAMES = tuple(f"{gate_id}.json" for gate_id in report.PUBLISHED_GATE_IDS)
STARTED = "2026-08-08T10:00:00Z"
COMPLETED = "2026-08-08T10:09:00Z"
PRIVATE_SENTINEL = "BRANESPACE_RC_PRIVATE_CONTENT_MUST_NOT_ESCAPE"


class FourRoleAcceptanceTests(unittest.TestCase):
    def test_live_home_activates_all_dependencies_before_agentic_engine(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "compatibility-lock.json"
            path.write_bytes(canonical_json_bytes(_lock_fixture()))
            lock = load_four_role_lock(path)
            config = _minimal_config(core=PROJECT_ROOT, workspace=root)
            expected = {item.plugin_id: item for item in lock.plugins}
            activated: list[str] = []

            def run_cli_fixture(_config, _label, arguments, **_kwargs):
                if arguments[:2] == ["plugins", "activate"]:
                    plugin_id = arguments[2]
                    activated.append(plugin_id)
                    plugin = expected[plugin_id]
                    return argparse.Namespace(
                        stdout="\n".join(
                            (
                                f"Activated plugin: {plugin.plugin_id}",
                                f"version: {plugin.plugin_version}",
                                "activated: yes",
                                "runtime_loaded: no",
                                f"manifest_digest: {plugin.activated_manifest_digest}",
                                f"runtime_artifact_revision: {plugin.runtime_artifact_revision}",
                            )
                        )
                    )
                return argparse.Namespace(stdout="")

            with (
                patch.object(live_cli, "run_cli", side_effect=run_cli_fixture),
                patch.object(live_cli, "grant_model_inference"),
                patch.object(live_cli, "grant_model_embedding"),
                patch.object(live_cli, "replace_memory_settings", return_value="revision"),
            ):
                revision = live_cli.initialize_live_home(config, locked_plugins=lock.plugins)

            self.assertEqual(revision, "revision")
            self.assertEqual(len(activated), 6)
            self.assertLess(
                activated.index("ai.branespace.context.compaction"),
                activated.index("ai.branespace.core.agentic_engine"),
            )
            self.assertEqual(set(activated), set(expected))
            self.assertIn("ai.branespace.provider.public_text_link_filter", activated)

            invalid_workspace = root / "invalid-cardinality"
            invalid_workspace.mkdir()
            invalid_config = _minimal_config(core=PROJECT_ROOT, workspace=invalid_workspace)
            with (
                patch.object(live_cli, "run_cli", side_effect=run_cli_fixture),
                self.assertRaisesRegex(FourRoleAcceptanceError, "cardinality"),
            ):
                live_cli.initialize_live_home(invalid_config, locked_plugins=lock.plugins[:-1])


class FourRoleEvidencePublicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.lock_path, self.lock, self.outcome = _release_inputs(self.root)
        self.evidence = self.root / "evidence"
        self.evidence.mkdir(mode=0o700)
        self.prepared = report.prepare_four_role_evidence(
            compatibility_lock=self.lock_path,
            procedure_registry=PROCEDURE_REGISTRY,
            lock=self.lock,
            outcome=self.outcome,
            started_at_utc=STARTED,
            completed_at_utc=COMPLETED,
        )

    def _publish(self, require_current: Callable[[], None] = lambda: None) -> tuple[Path, ...]:
        return report.publish_four_role_evidence(
            self.evidence,
            prepared=self.prepared,
            compatibility_lock=self.lock_path,
            procedure_registry=PROCEDURE_REGISTRY,
            require_runtime_current=require_current,
        )

    def test_prepare_builds_exact_sanitized_direct_and_derived_records(self) -> None:
        self.assertEqual(
            tuple(item.gate_id for item in self.prepared.records), report.PUBLISHED_GATE_IDS
        )
        cli_raw = self.prepared.record("four_role_cli_live").contents
        http_raw = self.prepared.record("four_role_http_live").contents
        cli = _decode(cli_raw)
        http = _decode(http_raw)
        self.assertEqual(cli["four_role_details"]["surface"], "cli")
        self.assertEqual(http["four_role_details"]["surface"], "http")
        self.assertEqual(
            cli["four_role_details"]["combined_catalog_sha256"],
            self.outcome.catalog_sha256,
        )
        self.assertIs(cli["four_role_details"]["role_paths_exact"], True)
        self.assertEqual(cli["compatibility_lock_sha256"], self.lock.sha256)
        cli_sha256 = _digest(cli_raw)
        http_sha256 = _digest(http_raw)
        for gate_id in report.DERIVED_GATE_IDS:
            value = _decode(self.prepared.record(gate_id).contents)
            details = value["generic_details"]
            self.assertEqual(details["derivation"], "four_role_derived")
            self.assertEqual(details["source_cli_evidence_sha256"], cli_sha256)
            self.assertEqual(details["source_http_evidence_sha256"], http_sha256)
            self.assertEqual(value["required_checks_failed"], 0)
            self.assertEqual(value["required_checks_skipped"], 0)
        combined = b"".join(item.contents for item in self.prepared.records)
        self.assertNotIn(PRIVATE_SENTINEL.encode(), combined)
        self.assertNotIn(str(self.root).encode(), combined)
        self.assertNotIn(b'"command"', combined)
        self.assertNotIn(b'"token"', combined)

    def test_publish_is_no_replace_private_and_leaves_unrelated_evidence(self) -> None:
        unrelated = self.evidence / "architecture_contracts.json"
        unrelated.write_bytes(b"unrelated")

        published = self._publish()

        self.assertEqual(tuple(path.name for path in published), PUBLISHED_NAMES)
        self.assertEqual(unrelated.read_bytes(), b"unrelated")
        self.assertEqual(
            {path.name for path in self.evidence.iterdir()},
            {*PUBLISHED_NAMES, unrelated.name},
        )
        for path in published:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_bytes(), canonical_json_bytes(_decode(path.read_bytes())))

    def test_preexisting_target_refuses_the_entire_transaction(self) -> None:
        existing = self.evidence / "four_role_http_live.json"
        existing.write_bytes(b"owned by another producer")

        with self.assertRaisesRegex(FourRoleAcceptanceError, "already exists"):
            self._publish()

        self.assertEqual(tuple(path.name for path in self.evidence.iterdir()), (existing.name,))
        self.assertEqual(existing.read_bytes(), b"owned by another producer")

    def test_second_link_failure_rolls_back_only_owned_publications(self) -> None:
        unrelated = self.evidence / "existing-gate.json"
        unrelated.write_bytes(b"preserve")
        real_link = os.link
        calls = 0

        def fail_second_link(source: Path, target: Path, **kwargs: object) -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected publication failure")
            real_link(source, target, **kwargs)

        with (
            patch.object(report.os, "link", side_effect=fail_second_link),
            self.assertRaisesRegex(FourRoleAcceptanceError, "failed closed"),
        ):
            self._publish()

        self.assertEqual({path.name for path in self.evidence.iterdir()}, {unrelated.name})
        self.assertEqual(unrelated.read_bytes(), b"preserve")

    def test_directory_fsync_failure_is_bounded_and_rolls_back(self) -> None:
        real_fsync = os.fsync
        failed = False

        def fail_first_directory_fsync(descriptor: int) -> None:
            nonlocal failed
            if not failed and stat.S_ISDIR(os.fstat(descriptor).st_mode):
                failed = True
                raise OSError("injected directory fsync failure")
            real_fsync(descriptor)

        with (
            patch.object(report.os, "fsync", side_effect=fail_first_directory_fsync),
            self.assertRaisesRegex(FourRoleAcceptanceError, "failed closed"),
        ):
            self._publish()

        self.assertEqual(tuple(self.evidence.iterdir()), ())

    def test_replaced_validated_stage_is_detected_before_link(self) -> None:
        real_check = report._require_stage_current

        def replace_before_link(directory_descriptor: int, stage: object, record: object) -> None:
            if check.call_count == 1:
                os.unlink(stage.name, dir_fd=directory_descriptor)
                descriptor = os.open(
                    stage.name,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                    0o600,
                    dir_fd=directory_descriptor,
                )
                os.write(descriptor, b"unvalidated replacement")
                os.close(descriptor)
            real_check(directory_descriptor, stage, record)

        with (
            patch.object(
                report, "_require_stage_current", side_effect=replace_before_link
            ) as check,
            self.assertRaises(FourRoleAcceptanceError),
        ):
            self._publish()

        self.assertFalse(any(path.name in PUBLISHED_NAMES for path in self.evidence.iterdir()))
        replacements = tuple(
            path
            for path in self.evidence.iterdir()
            if path.name.startswith(".four-role-evidence-")
            and path.read_bytes() == b"unvalidated replacement"
        )
        self.assertEqual(len(replacements), 1)

    def test_directory_swap_is_detected_and_anchored_rollback_is_complete(self) -> None:
        moved = self.root / "evidence-moved"
        sentinel = b"replacement directory"
        real_check = report._require_stage_current

        def swap_directory(directory_descriptor: int, stage: object, record: object) -> None:
            if check.call_count == 1:
                self.evidence.rename(moved)
                self.evidence.mkdir(mode=0o700)
                (self.evidence / "sentinel").write_bytes(sentinel)
            real_check(directory_descriptor, stage, record)

        with (
            patch.object(report, "_require_stage_current", side_effect=swap_directory) as check,
            self.assertRaisesRegex(FourRoleAcceptanceError, "directory changed"),
        ):
            self._publish()

        self.assertEqual((self.evidence / "sentinel").read_bytes(), sentinel)
        self.assertEqual(tuple(moved.iterdir()), ())

    def test_changed_lock_refuses_publication_before_any_target(self) -> None:
        value = _decode(self.lock_path.read_bytes())
        value["ollama"]["client_version"] = "0.32.7"
        self.lock_path.write_bytes(canonical_json_bytes(value))

        with self.assertRaises(FourRoleAcceptanceError):
            self._publish()

        self.assertEqual(tuple(self.evidence.iterdir()), ())

    def test_runtime_currentness_is_reproved_inside_the_transaction(self) -> None:
        calls = 0

        def require_current() -> None:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise FourRoleAcceptanceError("runtime changed")

        with self.assertRaisesRegex(FourRoleAcceptanceError, "runtime changed"):
            self._publish(require_current)

        self.assertEqual(calls, 2)
        self.assertEqual(tuple(self.evidence.iterdir()), ())

    def test_successful_main_recovers_then_uses_the_real_transactional_publisher(
        self,
    ) -> None:
        wheelhouse = self.root / "wheelhouse"
        wheelhouse.mkdir(mode=0o700)
        _sigkill_publish("partial_links", self._publish)

        def config_from_args(_args: object, *, workspace: Path, lock: FourRoleLock) -> object:
            return _minimal_config(core=PROJECT_ROOT, workspace=workspace)

        runtime_snapshot = object()

        def run_after_recovery(*_args, **_kwargs) -> tuple[AcceptanceOutcome, object]:
            self.assertEqual(tuple(self.evidence.iterdir()), ())
            return self.outcome, runtime_snapshot

        with (
            patch.object(acceptance, "_config_from_args", side_effect=config_from_args),
            patch.object(
                acceptance, "materialize_clean_checkouts", side_effect=lambda config: config
            ),
            patch.object(acceptance, "run_acceptance", side_effect=run_after_recovery),
            patch.object(acceptance, "verify_all_repository_pins") as verify_source_pins,
            patch.object(acceptance, "require_runtime_environment_current") as runtime_current,
            patch.object(acceptance, "_require_authority_interpreter"),
        ):
            args = ["--compatibility-lock", str(self.lock_path), "--python", sys.executable]
            args += [
                "--dependency-wheelhouse",
                str(wheelhouse),
                "--evidence-dir",
                str(self.evidence),
            ]
            result = acceptance.main(args)

        self.assertEqual(result, 0)
        verify_source_pins.assert_called_once()
        self.assertEqual(runtime_current.call_count, 2)
        runtime_current.assert_called_with(runtime_snapshot)
        self.assertEqual({path.name for path in self.evidence.iterdir()}, set(PUBLISHED_NAMES))
        cli = _decode((self.evidence / "four_role_cli_live.json").read_bytes())
        self.assertEqual(cli["compatibility_lock_sha256"], self.lock.sha256)

    def test_sigkill_before_marker_is_idempotently_rerunnable(self) -> None:
        self._assert_sigkill_recovery("before_marker")

    def test_sigkill_during_pre_journal_stage_write_is_rerunnable(self) -> None:
        self._assert_sigkill_recovery("stage_write")

    def test_sigkill_after_partial_links_is_idempotently_rerunnable(self) -> None:
        self._assert_sigkill_recovery("partial_links")

    def test_sigkill_after_publish_fsync_before_cleanup_is_idempotently_rerunnable(
        self,
    ) -> None:
        self._assert_sigkill_recovery("before_cleanup")

    def test_recovery_never_deletes_a_foreign_replacement(self) -> None:
        _sigkill_publish("partial_links", self._publish)
        target = self.evidence / PUBLISHED_NAMES[0]
        self.assertTrue(target.is_file())
        target.unlink()
        target.write_bytes(b"foreign replacement")
        target.chmod(0o600)

        with self.assertRaises(FourRoleAcceptanceError):
            evidence_transaction.recover_four_role_evidence_directory(self.evidence)

        self.assertEqual(target.read_bytes(), b"foreign replacement")

    def _assert_sigkill_recovery(self, cut: str) -> None:
        _sigkill_publish(cut, self._publish)

        evidence_transaction.recover_four_role_evidence_directory(self.evidence)
        self.assertEqual(tuple(self.evidence.iterdir()), ())
        evidence_transaction.recover_four_role_evidence_directory(self.evidence)
        published = self._publish()

        self.assertEqual(tuple(path.name for path in published), PUBLISHED_NAMES)
        self.assertEqual({path.name for path in self.evidence.iterdir()}, set(PUBLISHED_NAMES))


def _release_inputs(root: Path) -> tuple[Path, FourRoleLock, AcceptanceOutcome]:
    registry_bytes = PROCEDURE_REGISTRY.read_bytes()
    value = _lock_fixture()
    value["operator_documents"]["acceptance_procedure_registry"] = {
        "bundle_path": ACCEPTANCE_PROCEDURES_BUNDLE_PATH,
        "sha256": _digest(registry_bytes),
    }
    lock_path = root / "compatibility-lock.json"
    lock_path.write_bytes(canonical_json_bytes(value))
    lock = load_four_role_lock(lock_path)
    outcome = AcceptanceOutcome(
        compatibility_lock_sha256=lock.sha256,
        catalog_sha256=_digest(b"combined-catalog"),
        role_catalog_sha256=lock.catalog_tree_sha256,
        fact_sha256=_digest(PRIVATE_SENTINEL.encode()),
        cli_seed=RunIdentity(_uuid(1), _uuid(2), SEED_MOVE_TYPES),
        cli_recall=RunIdentity(_uuid(3), _uuid(4), WORKFLOW_MOVE_TYPES),
        http_run=RunIdentity(_uuid(5), _uuid(6), WORKFLOW_MOVE_TYPES),
        post_revectorization=RunIdentity(_uuid(7), _uuid(8), WORKFLOW_MOVE_TYPES),
        revectorization_job_id=_uuid(9),
        source_vector_space_digest=_digest(b"source-vector-space"),
        source_dimensions=lock.source_embedding_model.dimensions,
        target_vector_space_digest=_digest(b"target-vector-space"),
        target_dimensions=1024,
        sqlite_database_count=3,
    )
    return lock_path, lock, outcome


def _decode(contents: bytes) -> dict[str, object]:
    value = json.loads(contents)
    if type(value) is not dict:
        raise AssertionError("fixture JSON must be an object")
    return value


def _sigkill_publish(cut: str, publish: Callable[[], tuple[Path, ...]]) -> None:
    def kill(*_args: object, **_kwargs: object) -> None:
        os.kill(os.getpid(), signal.SIGKILL)

    process_id = os.fork()
    if process_id == 0:
        try:
            if cut == "before_marker":
                context = patch.object(evidence_transaction, "_create_marker", side_effect=kill)
            elif cut == "stage_write":
                real_write = os.write

                def kill_during_stage_write(descriptor: int, contents: bytes) -> None:
                    partial = memoryview(contents)[: max(1, len(contents) // 2)]
                    real_write(descriptor, partial)
                    kill()

                context = patch.object(
                    evidence_staging.os, "write", side_effect=kill_during_stage_write
                )
            elif cut == "partial_links":
                real_link = os.link
                link_count = 0

                def kill_after_third_link(*args: object, **kwargs: object) -> None:
                    nonlocal link_count
                    real_link(*args, **kwargs)
                    target_name = str(args[1])
                    if target_name.endswith(".json"):
                        link_count += 1
                    if link_count == 3:
                        kill()

                context = patch.object(report.os, "link", side_effect=kill_after_third_link)
            elif cut == "before_cleanup":
                context = patch.object(
                    evidence_transaction, "_unlink_exact_owned_name", side_effect=kill
                )
            else:
                os._exit(72)
            with context:
                publish()
        except BaseException:
            os._exit(73)
        os._exit(74)
    waited, status = os.waitpid(process_id, 0)
    if waited != process_id or not os.WIFSIGNALED(status) or os.WTERMSIG(status) != signal.SIGKILL:
        raise AssertionError(f"crash fixture did not reach {cut}: {status}")


def _uuid(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
