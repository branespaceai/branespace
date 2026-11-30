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
from tools.four_role_acceptance_support.acceptance_lock import load_four_role_lock
from tools.four_role_acceptance_support.base import (
    SEED_MOVE_TYPES,
    WORKFLOW_MOVE_TYPES,
    AcceptanceOutcome,
    FourRoleAcceptanceError,
    RunIdentity,
)
from tools.four_role_acceptance_support.cli import initialize_live_home
from tools.four_role_acceptance_support.evidence_transaction import (
    recover_four_role_evidence_directory,
)
from tools.four_role_acceptance_support.four_role_acceptance import main
from tools.four_role_acceptance_support.report import (
    DERIVED_GATE_IDS,
    PUBLISHED_GATE_IDS,
    prepare_four_role_evidence,
    publish_four_role_evidence,
)

PROCEDURE_REGISTRY = PROJECT_ROOT / ACCEPTANCE_PROCEDURES_SOURCE_PATH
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
                revision = initialize_live_home(config, locked_plugins=lock.plugins)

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
                initialize_live_home(invalid_config, locked_plugins=lock.plugins[:-1])


class FourRoleEvidencePublicationTests(unittest.TestCase):
    def test_prepare_builds_exact_sanitized_direct_and_derived_records(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)

            prepared = prepare_four_role_evidence(
                compatibility_lock=lock_path,
                procedure_registry=PROCEDURE_REGISTRY,
                lock=lock,
                outcome=outcome,
                started_at_utc=STARTED,
                completed_at_utc=COMPLETED,
            )

            self.assertEqual(tuple(item.gate_id for item in prepared.records), PUBLISHED_GATE_IDS)
            cli = _decode(prepared.record("four_role_cli_live").contents)
            http = _decode(prepared.record("four_role_http_live").contents)
            self.assertEqual(cli["four_role_details"]["surface"], "cli")
            self.assertEqual(http["four_role_details"]["surface"], "http")
            self.assertEqual(
                cli["four_role_details"]["combined_catalog_sha256"],
                outcome.catalog_sha256,
            )
            self.assertIs(cli["four_role_details"]["role_paths_exact"], True)
            self.assertEqual(cli["compatibility_lock_sha256"], lock.sha256)
            cli_sha256 = _digest(prepared.record("four_role_cli_live").contents)
            http_sha256 = _digest(prepared.record("four_role_http_live").contents)
            for gate_id in DERIVED_GATE_IDS:
                value = _decode(prepared.record(gate_id).contents)
                details = value["generic_details"]
                self.assertEqual(details["derivation"], "four_role_derived")
                self.assertEqual(details["source_cli_evidence_sha256"], cli_sha256)
                self.assertEqual(details["source_http_evidence_sha256"], http_sha256)
                self.assertEqual(value["required_checks_failed"], 0)
                self.assertEqual(value["required_checks_skipped"], 0)
            combined = b"".join(item.contents for item in prepared.records)
            self.assertNotIn(PRIVATE_SENTINEL.encode(), combined)
            self.assertNotIn(str(root).encode(), combined)
            self.assertNotIn(b'"command"', combined)
            self.assertNotIn(b'"token"', combined)

    def test_publish_is_no_replace_private_and_leaves_unrelated_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            unrelated = evidence / "architecture_contracts.json"
            unrelated.write_bytes(b"unrelated")
            prepared = _prepare(lock_path, lock, outcome)

            published = publish_four_role_evidence(
                evidence,
                prepared=prepared,
                compatibility_lock=lock_path,
                procedure_registry=PROCEDURE_REGISTRY,
                require_runtime_current=lambda: None,
            )

            self.assertEqual(tuple(path.name for path in published), _published_names())
            self.assertEqual(unrelated.read_bytes(), b"unrelated")
            self.assertEqual(
                {path.name for path in evidence.iterdir()},
                {*_published_names(), unrelated.name},
            )
            for path in published:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    path.read_bytes(), canonical_json_bytes(_decode(path.read_bytes()))
                )

    def test_preexisting_target_refuses_the_entire_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            existing = evidence / "four_role_http_live.json"
            existing.write_bytes(b"owned by another producer")
            prepared = _prepare(lock_path, lock, outcome)

            with self.assertRaisesRegex(FourRoleAcceptanceError, "already exists"):
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertEqual(tuple(path.name for path in evidence.iterdir()), (existing.name,))
            self.assertEqual(existing.read_bytes(), b"owned by another producer")

    def test_second_link_failure_rolls_back_only_owned_publications(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            unrelated = evidence / "existing-gate.json"
            unrelated.write_bytes(b"preserve")
            prepared = _prepare(lock_path, lock, outcome)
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
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertEqual({path.name for path in evidence.iterdir()}, {unrelated.name})
            self.assertEqual(unrelated.read_bytes(), b"preserve")

    def test_directory_fsync_failure_is_bounded_and_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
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
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertEqual(tuple(evidence.iterdir()), ())

    def test_replaced_validated_stage_is_detected_before_link(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            real_check = report._require_stage_current
            calls = 0

            def replace_before_link(
                directory_descriptor: int,
                stage: object,
                record: object,
            ) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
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
                    report,
                    "_require_stage_current",
                    side_effect=replace_before_link,
                ),
                self.assertRaises(FourRoleAcceptanceError),
            ):
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertFalse(any(path.name in _published_names() for path in evidence.iterdir()))
            replacements = tuple(
                path
                for path in evidence.iterdir()
                if path.name.startswith(".four-role-evidence-")
                and path.read_bytes() == b"unvalidated replacement"
            )
            self.assertEqual(len(replacements), 1)

    def test_directory_swap_is_detected_and_anchored_rollback_is_complete(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            moved = root / "evidence-moved"
            sentinel = b"replacement directory"
            real_check = report._require_stage_current
            calls = 0

            def swap_directory(
                directory_descriptor: int,
                stage: object,
                record: object,
            ) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    evidence.rename(moved)
                    evidence.mkdir(mode=0o700)
                    (evidence / "sentinel").write_bytes(sentinel)
                real_check(directory_descriptor, stage, record)

            with (
                patch.object(report, "_require_stage_current", side_effect=swap_directory),
                self.assertRaisesRegex(FourRoleAcceptanceError, "directory changed"),
            ):
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertEqual((evidence / "sentinel").read_bytes(), sentinel)
            self.assertEqual(tuple(moved.iterdir()), ())

    def test_changed_lock_refuses_publication_before_any_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            value = _decode(lock_path.read_bytes())
            value["ollama"]["client_version"] = "0.32.7"
            lock_path.write_bytes(canonical_json_bytes(value))

            with self.assertRaises(FourRoleAcceptanceError):
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )

            self.assertEqual(tuple(evidence.iterdir()), ())

    def test_runtime_currentness_is_reproved_inside_the_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            calls = 0

            def require_current() -> None:
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise FourRoleAcceptanceError("runtime changed")

            with self.assertRaisesRegex(FourRoleAcceptanceError, "runtime changed"):
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=require_current,
                )

            self.assertEqual(calls, 2)
            self.assertEqual(tuple(evidence.iterdir()), ())

    def test_successful_main_recovers_then_uses_the_real_transactional_publisher(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            wheelhouse = root / "wheelhouse"
            wheelhouse.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            _sigkill_publish(
                "partial_links",
                evidence=evidence,
                prepared=prepared,
                lock_path=lock_path,
            )

            def config_from_args(
                _args: object,
                *,
                workspace: Path,
                lock: object,
            ) -> object:
                del lock
                return _minimal_config(core=PROJECT_ROOT, workspace=workspace)

            runtime_snapshot = object()

            def run_after_recovery(
                *_args: object,
                **_kwargs: object,
            ) -> tuple[AcceptanceOutcome, object]:
                self.assertEqual(tuple(evidence.iterdir()), ())
                return outcome, runtime_snapshot

            with (
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance._config_from_args",
                    side_effect=config_from_args,
                ),
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance.materialize_clean_checkouts",
                    side_effect=lambda config: config,
                ),
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance.run_acceptance",
                    side_effect=run_after_recovery,
                ),
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance.verify_all_repository_pins"
                ) as verify_source_pins,
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance.require_runtime_environment_current"
                ) as runtime_current,
                patch(
                    "tools.four_role_acceptance_support.four_role_acceptance._require_authority_interpreter"
                ),
            ):
                result = main(
                    [
                        "--compatibility-lock",
                        str(lock_path),
                        "--python",
                        sys.executable,
                        "--dependency-wheelhouse",
                        str(wheelhouse),
                        "--evidence-dir",
                        str(evidence),
                    ]
                )

            self.assertEqual(result, 0)
            verify_source_pins.assert_called_once()
            self.assertEqual(runtime_current.call_count, 2)
            runtime_current.assert_called_with(runtime_snapshot)
            self.assertEqual({path.name for path in evidence.iterdir()}, set(_published_names()))
            self.assertEqual(
                _decode(evidence.joinpath("four_role_cli_live.json").read_bytes())[
                    "compatibility_lock_sha256"
                ],
                lock.sha256,
            )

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
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            _sigkill_publish(
                "partial_links",
                evidence=evidence,
                prepared=prepared,
                lock_path=lock_path,
            )
            target = evidence / _published_names()[0]
            self.assertTrue(target.is_file())
            target.unlink()
            target.write_bytes(b"foreign replacement")
            target.chmod(0o600)

            with self.assertRaises(FourRoleAcceptanceError):
                recover_four_role_evidence_directory(evidence)

            self.assertEqual(target.read_bytes(), b"foreign replacement")

    def _assert_sigkill_recovery(self, cut: str) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            lock_path, lock, outcome = _release_inputs(root)
            evidence = root / "evidence"
            evidence.mkdir(mode=0o700)
            prepared = _prepare(lock_path, lock, outcome)
            _sigkill_publish(
                cut,
                evidence=evidence,
                prepared=prepared,
                lock_path=lock_path,
            )

            recover_four_role_evidence_directory(evidence)
            self.assertEqual(tuple(evidence.iterdir()), ())
            recover_four_role_evidence_directory(evidence)
            published = publish_four_role_evidence(
                evidence,
                prepared=prepared,
                compatibility_lock=lock_path,
                procedure_registry=PROCEDURE_REGISTRY,
                require_runtime_current=lambda: None,
            )

            self.assertEqual(tuple(path.name for path in published), _published_names())
            self.assertEqual({path.name for path in evidence.iterdir()}, set(_published_names()))


def _release_inputs(root: Path) -> tuple[Path, object, AcceptanceOutcome]:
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


def _prepare(lock_path: Path, lock: object, outcome: AcceptanceOutcome) -> object:
    return prepare_four_role_evidence(
        compatibility_lock=lock_path,
        procedure_registry=PROCEDURE_REGISTRY,
        lock=lock,
        outcome=outcome,
        started_at_utc=STARTED,
        completed_at_utc=COMPLETED,
    )


def _published_names() -> tuple[str, ...]:
    return tuple(f"{gate_id}.json" for gate_id in PUBLISHED_GATE_IDS)


def _decode(contents: bytes) -> dict[str, object]:
    value = json.loads(contents)
    if type(value) is not dict:
        raise AssertionError("fixture JSON must be an object")
    return value


def _sigkill_publish(
    cut: str,
    *,
    evidence: Path,
    prepared: object,
    lock_path: Path,
) -> None:
    process_id = os.fork()
    if process_id == 0:
        try:
            if cut == "before_marker":

                def kill_before_marker(*_args: object, **_kwargs: object) -> None:
                    os.kill(os.getpid(), signal.SIGKILL)

                context = patch.object(
                    evidence_transaction,
                    "_create_marker",
                    side_effect=kill_before_marker,
                )
            elif cut == "stage_write":
                real_write = os.write

                def kill_during_stage_write(
                    descriptor: int,
                    contents: object,
                ) -> None:
                    partial = memoryview(contents)[: max(1, len(contents) // 2)]
                    real_write(descriptor, partial)
                    os.kill(os.getpid(), signal.SIGKILL)

                context = patch.object(
                    evidence_staging.os,
                    "write",
                    side_effect=kill_during_stage_write,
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
                        os.kill(os.getpid(), signal.SIGKILL)

                context = patch.object(report.os, "link", side_effect=kill_after_third_link)
            elif cut == "before_cleanup":

                def kill_before_cleanup(*_args: object, **_kwargs: object) -> None:
                    os.kill(os.getpid(), signal.SIGKILL)

                context = patch.object(
                    evidence_transaction,
                    "_unlink_exact_owned_name",
                    side_effect=kill_before_cleanup,
                )
            else:
                os._exit(72)
            with context:
                publish_four_role_evidence(
                    evidence,
                    prepared=prepared,
                    compatibility_lock=lock_path,
                    procedure_registry=PROCEDURE_REGISTRY,
                    require_runtime_current=lambda: None,
                )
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
