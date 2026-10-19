"""Fresh-process owner repair after a real native package completion receipt.

Only release admission and loaded systemd readback use the existing fixture
substitutions. Native custody, two accounts, SQLite and private journals are real.
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import test_package_update as transaction


def repair_fixture(resources, home, operation):
    from branespace.app.cli.main import main
    from branespace.app.runtime.custody import direct_repair

    def invoke(action, digest=None):
        arguments = [
            "shell",
            "desktop",
            action,
            "--resources",
            str(resources),
            "--home",
            str(home),
        ]
        if digest is not None:
            arguments.extend(("--expected-update", digest))
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = main(arguments)
        return code, json.loads(output.getvalue())

    code, inspected = invoke("package-repair-plan")
    if operation == "repair:refuse":
        assert code == 1 and inspected["state"] == "needs_attention", inspected
        return 0
    assert code == 0, inspected
    assert inspected["state"] in {"package_update_repair_ready", "updated"}, inspected
    assert inspected["instances"] == 1 and inspected["running_instances"] == 0, inspected
    if operation == "repair:plan":
        assert inspected["state"] == "package_update_repair_ready", inspected
        return 0
    if operation == "repair:wrong-digest":
        code, result = invoke("package-repair", "0" * 64)
        assert code == 1 and result == {
            "state": "needs_attention",
            "reason": "update_selection_changed",
        }, result
        return 0
    if operation in {"repair:interrupt", "repair:interrupt-tail"}:
        original = direct_repair.write_bytes

        def interrupted(*_args, **_kwargs):
            os._exit(42)

        def interrupt_tail(path, raw, **kwargs):
            if path.name == "state.json" and json.loads(raw)["phase"] == "completed":
                os._exit(42)
            return original(path, raw, **kwargs)

        with patch.object(
            direct_repair,
            "write_bytes"
            if operation == "repair:interrupt-tail"
            else "complete_stopped_registration_update",
            side_effect=interrupt_tail if operation == "repair:interrupt-tail" else interrupted,
        ):
            invoke("package-repair", inspected["expected_update"])
        raise AssertionError("Did not reach private completion")
    assert operation in {"repair:apply", "repair:readback"}
    assert inspected["state"] == (
        "updated" if operation == "repair:readback" else "package_update_repair_ready"
    ), inspected
    code, result = invoke("package-repair", inspected["expected_update"])
    assert code == 0 and result["state"] == "updated", result
    assert result["restarted_instances"] == 0, result
    return 0


class CompletedPackageRepairTests(transaction.PackageTransactionFixture):
    def incomplete_finish(self):
        process = self.ready(mode="second-finish-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "1 4")
        self.assertEqual(self.phase(process, "finish"), "0 -1")
        self.end(process, successful=False)
        self.assertFalse(self.pending.exists())
        self.probe("verify:" + self.intent.update_id + ":completed", uid=10001)
        self.probe("verify:" + self.intent.update_id + ":selected", uid=65534)

    def test_new_owner_process_completes_only_its_unfinished_private_tail(self):
        self.incomplete_finish()
        root_evidence = {path.name: path.read_bytes() for path in self.journal.iterdir()}
        before = self.observed()
        self.probe("repair:plan")
        self.probe("repair:wrong-digest")
        self.assertEqual(self.observed(), before)
        self.probe("repair:apply")
        self.probe("verify:" + self.intent.update_id + ":completed")
        self.probe("verify:" + self.intent.update_id + ":completed", uid=10001)
        completed = self.observed()
        self.probe("repair:readback")
        self.assertEqual(self.observed(), completed)
        self.assertEqual(
            {path.name: path.read_bytes() for path in self.journal.iterdir()}, root_evidence
        )

    def test_lost_final_journal_write_only_finishes_the_account_receipt(self):
        self.incomplete_finish()
        self.probe("repair:interrupt-tail", expected_returncode=42)
        self.assertEqual(
            json.loads((self.private_attempt / "state.json").read_bytes())["phase"], "repairing"
        )
        before = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.probe("repair:readback")
        self.probe("verify:" + self.intent.update_id + ":completed")
        self.assertEqual({path.name: path.read_bytes() for path in self.registry.iterdir()}, before)

    @property
    def private_attempt(self):
        import pwd

        from branespace.app.runtime.desktop.selection import ServicePaths

        paths = ServicePaths(self.home, Path(pwd.getpwuid(65534).pw_dir), "linux")
        return paths.directory.parent.parent / "package-updates" / self.intent.update_id

    def test_changed_inventory_helper_and_file_receipt_refuse_without_writes(self):
        self.incomplete_finish()
        inventory = self.private_attempt / "public-inventory"
        helper = self.private_attempt / "BranespacePackageGuard"
        receipt = self.root / (
            "." + self.application.name + ".branespace-update-completed-" + self.intent.update_id
        )
        for path in (inventory, helper, receipt):
            with self.subTest(path=path.name):
                original = path.read_bytes()
                path.write_bytes(
                    original.replace(b"active", b"retire", 1)
                    if path == inventory
                    else original + b"x"
                )
                before = self.observed()
                self.probe("repair:refuse")
                self.assertEqual(self.observed(), before)
                path.write_bytes(original)
        self.probe("repair:apply")

    def test_root_pending_hold_cannot_be_cleared_by_private_repair(self):
        process = self.ready(mode="second-publish-error")
        self.replace(process)
        self.assertEqual(self.phase(process, "publish"), "0 -1")
        self.end(process, successful=False)
        before = self.observed()
        self.probe("repair:refuse", uid=10001)
        self.assertTrue(self.pending.exists())
        self.assertEqual(self.observed(), before)

    def test_interrupted_private_completion_is_reconciled_by_a_second_fresh_process(self):
        self.incomplete_finish()
        # Invoke the same ordinary-user CLI fixture, but expect intentional exit
        # after native public registration publication and before private completion.
        self.probe("repair:interrupt", expected_returncode=42)
        self.assertEqual(
            json.loads((self.private_attempt / "state.json").read_bytes())["phase"], "repairing"
        )
        self.probe("repair:apply")
        self.probe("verify:" + self.intent.update_id + ":completed")


class PublicPackageInventoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "public-inventory"
        self.record = (
            b"branespace.package_consumer.v1\n65534\nlabel\ninstallation\n"
            + b"a" * 64
            + b"\n"
            + b"b" * 64
            + b"\nactive\n"
        )

    def test_native_sized_inventory_roundtrips_above_the_service_json_bound(self):
        from branespace.app.runtime.custody.registrations import (
            read_package_records,
            retain_package_records,
        )

        records = (self.record,) * 4096
        retain_package_records(self.path, records)
        self.assertGreater(self.path.stat().st_size, 64 * 1024)
        self.assertEqual(read_package_records(self.path), records)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            retain_package_records(self.path, records)

    def test_truncated_oversized_and_nonprivate_inventory_is_rejected(self):
        from branespace.app.runtime.custody.registrations import read_package_records
        from branespace.app.runtime.desktop.files import DesktopServiceError

        for raw in (b"", self.record[:-1], self.record * 4097, b"a" * 512 + b"\n" * 7):
            with self.subTest(size=len(raw)):
                self.path.write_bytes(raw)
                self.path.chmod(0o600)
                with self.assertRaises(DesktopServiceError):
                    read_package_records(self.path)
        self.path.write_bytes(self.record)
        self.path.chmod(0o644)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            read_package_records(self.path)
        self.path.chmod(0o600)
        alias = self.root / "alias"
        alias.hardlink_to(self.path)
        with self.assertRaisesRegex(DesktopServiceError, "unsafe_service_file"):
            read_package_records(self.path)
        alias.unlink()
        alias.symlink_to(self.path)
        with self.assertRaises(OSError):
            read_package_records(alias)
