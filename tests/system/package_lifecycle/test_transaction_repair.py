"""Resume native installation custody with fresh, ordinary-account participants."""

import os
import shutil
import subprocess
from contextlib import closing, contextmanager
from unittest.mock import patch

from . import test_package_update as transaction


def storage_probe(home, operation):
    from branespace.bootstrap.storage.binding import CoreStorageBinding
    from branespace.bootstrap.storage.files import read_bindings
    from branespace.bootstrap.storage.maintenance import read_maintenance
    from branespace.data_layer.sqlite.database.manager import (
        connect_readonly_database,
        database_path,
    )

    current = read_bindings(home)[1]
    captured = home / "fixture-storage-binding"
    if operation == "storage:original":
        assert current.artifact_digest == "0" * 64
        captured.write_bytes(current.to_bytes())
        captured.chmod(0o600)
        return 0
    before = CoreStorageBinding.from_bytes(captured.read_bytes())
    if operation == "storage:pending":
        assert current == before and read_maintenance(home) is not None
        return 0
    assert operation == "storage:completed"
    assert current.identity == before.identity
    assert current.selection_revision == before.selection_revision + 1
    with closing(connect_readonly_database(database_path(home))) as connection:
        assert (
            connection.execute(
                "SELECT count(*) FROM events WHERE event_type='kernel.storage.provider_admitted.v1'"
            ).fetchone()[0]
            == 1
        )
    return 0


@contextmanager
def storage_fault(home, operation, mode):
    if mode != "storage-publication-error" or os.getuid() != 65534:
        yield
        return
    if operation == "--package-owner-update":
        # Commit the real selected database's admission, then lose its boot
        # publication. A subsequent repair must read that canonical receipt.
        with patch(
            "branespace.app.runtime.storage.maintenance.publish_maintained_binding",
            side_effect=OSError("fixture lost storage publication"),
        ):
            yield
        return
    from branespace.app.runtime.custody import storage
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    with patch.object(
        storage, "maintain_selected_core_under_maintenance", side_effect=AssertionError("replay")
    ):
        if (home / "fixture-unknown-storage").exists():
            with patch.object(
                storage, "_selected_provider", side_effect=CoreStorageUnavailable("unavailable")
            ):
                yield
        else:
            yield


class HeldPackageRepairTests(transaction.PackageTransactionFixture):
    def resume(self, *, action="--branespace-package-repair"):
        process = subprocess.Popen(
            [
                str(self.driver),
                action,
                str(self.application),
                str(self.candidate),
                self.intent.owner,
                self.intent.update_id,
                self.intent.previous_sha256,
                self.intent.candidate_sha256,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "BRANE_PRIVATE_SENTINEL": "fixture-only"},
            bufsize=0,
        )
        self.addCleanup(self.close, process)
        return process

    def assert_refused(self):
        before = self.observed()
        root_state = {path.name: path.read_bytes() for path in self.journal.iterdir()}
        process = self.resume()
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.assertEqual(self.observed(), before)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.journal.iterdir()}, root_state
        )
        self.assertTrue(self.pending.exists())

    def complete(self):
        request = (self.journal / "request").read_bytes()
        process = self.resume()
        self.assertEqual(self.line(process), "1 3")
        self.assertEqual(self.phase(process, "prepare"), "0 3")
        self.assertEqual(self.phase(process, "stop"), "0 3")
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.end(process)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "request").read_bytes(), request)
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_fresh_native_coordinator_reconciles_partial_private_publication(self):
        process = self.ready(mode="second-publish-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.probe("verify:" + self.intent.update_id + ":selected", uid=10001)
        self.probe("verify:" + self.intent.update_id + ":backed_up", uid=65534)
        self.complete()

    def test_repair_waits_for_original_coordinator_and_exact_completed_files(self):
        process = self.ready()
        self.replace(process)
        self.assert_refused()  # A live owner still has the actual native locks.
        self.end(process, successful=False)
        version = self.application / "version"
        original = version.read_bytes()
        version.write_bytes(b"partially replaced package")
        self.assert_refused()
        version.write_bytes(original)
        self.complete()

    def test_changed_root_request_inventory_and_phase_are_not_new_authority(self):
        process = self.ready()
        self.replace(process)
        self.end(process, successful=False)
        for path, raw in (
            (self.journal / "request", b"unrelated request\n"),
            (self.journal / "state", b"unrecognized\n"),
            (next(self.registry.iterdir()), b"unrelated inventory\n"),
        ):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(raw)
                self.assert_refused()
                path.write_bytes(original)
        self.complete()

    def test_repair_can_rejoin_again_after_private_selection_is_published(self):
        process = self.ready()
        self.replace(process)
        self.end(process, successful=False)
        process = self.resume()
        self.assertEqual(self.line(process), "1 3")
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.end(process, successful=False)
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":selected", uid=uid)
        orphan = self.journal / ("state-" + "0" * 32)
        orphan.write_bytes(b"partial prior state publication")
        self.complete()
        self.assertEqual(orphan.read_bytes(), b"partial prior state publication")

    def test_manager_restores_files_under_hold_before_any_private_owner_joins(self):
        process = self.ready()
        self.assertEqual(self.phase(process, "stop"), "1 3")
        self.end(process, successful=False)
        self.application.rename(self.root / "previous")
        before = self.observed()
        process = self.resume(action="--branespace-package-restore")
        self.assertEqual(self.line(process), "1 7")
        self.assertEqual(self.observed(), before)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.assertTrue(self.pending.exists())
        self.assertEqual(self.observed(), before)
        process = self.resume(action="--branespace-package-restore")
        self.assertEqual(self.line(process), "1 7")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.end(process)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)


class HeldPackageStorageRepairTests(transaction.PackageTransactionFixture):
    old_storage = True
    resume = HeldPackageRepairTests.resume
    complete = HeldPackageRepairTests.complete

    def test_committed_admission_survives_lost_publication_and_unavailable_readback(self):
        self.probe("storage:original")
        process = self.ready(mode="storage-publication-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.probe("storage:pending")
        marker = self.home / "fixture-unknown-storage"
        marker.write_text("fixture only")
        marker.chmod(0o444)
        process = self.resume()
        self.assertEqual(self.line(process), "1 3")
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.assertTrue(self.pending.exists())
        self.probe("storage:pending")
        marker.unlink()
        self.complete()
        self.probe("storage:completed")


class PackageBackupBoundaryTests(transaction.PackageTransactionFixture):
    resume = HeldPackageRepairTests.resume

    def test_same_payload_reinstall_recovers_each_owners_original_backup_stage(self):
        from .test_candidate_preflight import _resources

        (self.application / "version").write_bytes((self.candidate / "version").read_bytes())
        (_resources(self.application) / "fixture-mode").write_text("second-backup-error")
        self.recover_original_backup_stage()
        self.assertEqual(self.intent.previous_sha256, self.intent.candidate_sha256)

    def test_repair_finishes_each_owners_backup_before_replacing_old_files(self):
        self.recover_original_backup_stage()

    def recover_original_backup_stage(self):
        process = self.ready(mode="second-backup-error")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.end(process, successful=False)
        request = (self.journal / "request").read_bytes()
        process = self.resume(action="--branespace-package-restore")
        self.assertEqual(self.line(process), "1 7")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":backed_up", uid=uid)
        self.assertEqual(self.phase(process, "hold"), "1 7")
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "1 5")
        self.end(process)
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "request").read_bytes(), request)
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_unfinished_backup_cannot_authorize_restoring_partial_application_files(self):
        process = self.ready(mode="second-backup-error")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.end(process, successful=False)
        self.application.rename(self.root / "previous")
        before = self.observed()
        state = (self.journal / "state").read_bytes()
        process = self.resume(action="--branespace-package-restore")
        self.assertEqual(self.line(process), "0 -1")
        stdout, stderr = process.communicate(timeout=5)
        self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
        self.assertEqual(self.observed(), before)
        self.assertEqual((self.journal / "state").read_bytes(), state)
        self.assertFalse(self.application.exists())
        self.assertTrue(self.pending.exists())

    def test_failed_backup_retains_hold_before_shared_files_are_replaced(self):
        process = self.ready(mode="second-backup-error")
        self.assertEqual(self.phase(process, "stop"), "0 -1")
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "backing_up\n")
        from branespace.app.runtime.desktop.bundles import fingerprint

        self.assertEqual(fingerprint(self.application), self.intent.previous_sha256)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        self.probe("verify:" + self.intent.update_id + ":backed_up", uid=10001)
        self.probe("verify:" + self.intent.update_id + ":stopped", uid=65534)

    def test_native_manager_consumes_repair_backup_liveness_before_exposing_file_hold(self):
        from uuid import uuid4

        from .fixtures import compile_manager_client

        executable = compile_manager_client(self.root)
        update_id = str(uuid4())
        candidates = self.root / "candidates"
        retained = candidates / update_id
        retained.mkdir(parents=True)
        self.candidate.rename(retained / "application")
        self.candidate = retained / "application"
        self.intent_for(mode="slow-backup", update_id=update_id)
        for operation in ("prepare", "restore"):
            process = subprocess.Popen(
                [
                    str(executable),
                    operation,
                    str(self.application),
                    str(self.candidate if operation == "prepare" else candidates),
                    self.intent.owner,
                    self.intent.update_id,
                    self.intent.candidate_sha256,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
            self.addCleanup(self.close, process)
            self.assertEqual(self.line(process), "held")
            if operation == "prepare":
                stdout, stderr = process.communicate(input=b"interrupt\n", timeout=10)
                self.assertEqual((process.returncode, stdout, stderr), (75, b"", b""))
            else:
                self.assertEqual(self.phase(process, "hold"), "held")
                self.application.rename(self.root / "previous")
                shutil.copytree(self.candidate, self.application)
                self.assertEqual(self.phase(process, "complete"), "completed")
                stdout, stderr = process.communicate(timeout=10)
                self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_native_manager_consumes_backup_liveness_then_completes_once(self):
        from .fixtures import compile_manager_client

        executable = compile_manager_client(self.root)
        self.intent_for(mode="slow-backup")
        process = subprocess.Popen(
            [
                str(executable),
                "prepare",
                str(self.application),
                str(self.candidate),
                self.intent.owner,
                self.intent.update_id,
                self.intent.candidate_sha256,
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self.addCleanup(self.close, process)
        self.assertEqual(self.line(process), "held")
        self.assertTrue(self.pending.exists())
        self.application.rename(self.root / "previous")
        shutil.copytree(self.candidate, self.application)
        self.assertEqual(self.phase(process, "complete"), "completed")
        stdout, stderr = process.communicate(timeout=10)
        self.assertEqual((process.returncode, stdout, stderr), (0, b"", b""))
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)
