"""Native root file custody and ordinary-account completion readback.

The package files are inert fixtures. No candidate Python, private instance,
database or service is opened by root; this does not simulate settled consumers.
"""

import json
import os
import select
import shutil
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.custody.application_guard import ApplicationUpdateIntent
from branespace.app.runtime.desktop import bundles

from .fixtures import NativePackageFixture


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class NativeSharedPackageGuardTests(NativePackageFixture):
    macos_inventory = True

    def setUp(self):
        super().setUp()
        self.owner_uid = int(os.environ.get("SUDO_UID", "0")) if sys.platform == "darwin" else 65534
        if self.owner_uid <= 0:
            self.skipTest("macOS fixture requires the invoking sudo user's UID")
        (self.application / "version").write_text("old")
        self.candidate = self.root / ("candidate.app" if sys.platform == "darwin" else "candidate")
        shutil.copytree(self.application, self.candidate)
        (self.candidate / "version").write_text("new")
        self.intent = ApplicationUpdateIntent(
            self.application,
            "homebrew" if sys.platform == "darwin" else "apt",
            str(uuid4()),
            bundles.fingerprint(self.application),
            bundles.fingerprint(self.candidate),
            "a" * 64,
        )
        private = self.root / "root-helper"
        private.mkdir(mode=0o700)
        self.helper = private / "BranespacePackageGuard"
        shutil.copyfile(self.command, self.helper)
        self.helper.chmod(0o500)
        user = self.user_home(self.owner_uid)
        self.user_helper = user / "BranespacePackageGuard"
        shutil.copyfile(self.command, self.user_helper)
        self.user_helper.chmod(0o500)
        os.chown(self.user_helper, self.owner_uid, user.stat().st_gid)
        self.receipt = self.root / (
            "." + self.application.name + ".branespace-update-completed-" + self.intent.update_id
        )

    def start(self, *, uid=0, mode="begin", intent=None):
        raw = canonical(
            (intent or self.intent).payload()
            | {"schema": "branespace.application_guard_request.v1", "mode": mode}
        )
        process = subprocess.Popen(
            [
                str(self.helper if uid == 0 else self.user_helper),
                "--branespace-application-guard",
                str(len(raw)),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(uid),
        )
        self.addCleanup(self.close, process)
        process.stdin.write(raw)
        process.stdin.flush()
        return process

    @staticmethod
    def close(process):
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=5)

    def reply(self, process):
        self.assertTrue(select.select([process.stdout], [], [], 5)[0])
        raw = process.stdout.readline()
        if not raw:
            self.fail(process.stderr.read().decode())
        value = json.loads(raw)
        self.assertEqual(value["schema"], "branespace.application_guard_result.v1")
        self.assertEqual(value["update_id"], self.intent.update_id)
        return value["state"]

    def operation(self, process, operation):
        raw = canonical(
            {
                "schema": "branespace.application_guard_command.v1",
                "operation": operation,
                "update_id": self.intent.update_id,
            }
        )
        process.stdin.write(len(raw).to_bytes(4, "big") + raw)
        process.stdin.flush()
        return self.reply(process)

    def replace_files(self):
        self.application.rename(self.root / "retained")
        self.candidate.rename(self.application)

    def complete(self):
        process = self.start()
        self.assertEqual(self.reply(process), "held")
        self.replace_files()
        self.assertEqual(self.operation(process, "verify_candidate"), "candidate_bytes_verified")
        self.assertEqual(self.operation(process, "complete_update"), "completed")
        self.assertEqual(process.wait(timeout=5), 0)

    def observe_as_user(self):
        # Exercise the same Python client used by an ordinary instance owner.
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import json,sys;from pathlib import Path;"
                f"sys.path.insert(0,{str(Path(__file__).resolve().parents[3])!r});"
                "from branespace.app.runtime.custody.application_guard import "
                "ApplicationUpdateIntent,NativeApplicationGuard;"
                "v=json.loads(sys.argv[1]);v.pop('schema');v['application']=Path(v['application']);"
                "intent=ApplicationUpdateIntent(**v);"
                "client=NativeApplicationGuard(Path(sys.argv[2]),intent,mode='resume');"
                "client.__enter__();client.require_completed();client.close();print('completed')",
                canonical(self.intent.payload()).decode(),
                str(self.user_helper),
            ],
            preexec_fn=self.as_user(self.owner_uid),
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0, b"completed\n", b"")
        )

    def assert_refused(self, process):
        process.stdin.close()
        process.stdin = None
        output, errors = process.communicate(timeout=5)
        self.assertEqual(
            (process.returncode, output), (126 if sys.platform == "darwin" else 75, b"")
        )
        self.assertIn(
            b"Application update guard" if sys.platform == "darwin" else b"could not confirm",
            errors,
        )

    def test_root_package_completion_is_readable_but_not_writable_by_instance_owner(self):
        self.complete()
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.receipt.stat().st_uid, 0)
        self.assertEqual(self.receipt.stat().st_mode & 0o7777, 0o444)
        self.assertEqual(self.receipt.read_bytes(), canonical(self.intent.payload()))
        self.observe_as_user()
        attempted = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                "import sys;open(sys.argv[1],'wb')",
                str(self.receipt),
            ],
            preexec_fn=self.as_user(self.owner_uid),
            capture_output=True,
            timeout=5,
        )
        self.assertNotEqual(attempted.returncode, 0)
        self.assertEqual(self.receipt.read_bytes(), canonical(self.intent.payload()))

    def test_native_package_reinstall_can_replace_identical_release_bytes(self):
        shutil.rmtree(self.candidate)
        shutil.copytree(self.application, self.candidate)
        self.intent = replace(self.intent, candidate_sha256=self.intent.previous_sha256)
        self.complete()
        self.assertEqual(bundles.fingerprint(self.application), self.intent.previous_sha256)
        self.observe_as_user()

    def test_hold_survives_installer_exit_and_exact_root_resume_finishes_without_replacement_replay(
        self,
    ):
        self.intent = replace(self.intent, owner="homebrew" if sys.platform == "darwin" else "dnf")
        process = self.start()
        self.assertEqual(self.reply(process), "held")
        self.replace_files()
        self.close(process)
        self.assertTrue(self.pending.exists())
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))
        names = (
            ("BranespaceCLI", "Branespace")
            if sys.platform == "darwin"
            else ("branespace", "branespace-desktop")
        )
        for name in names:
            result = subprocess.run(
                [str(self.command.parent / name)],
                preexec_fn=self.as_user(self.owner_uid),
                capture_output=True,
                timeout=5,
            )
            self.assertEqual((result.returncode, result.stdout), (126, b""))
            self.assertIn(b"update is unfinished", result.stderr)
        resumed = self.start(mode="resume")
        self.assertEqual(self.reply(resumed), "held")
        self.assertEqual(self.operation(resumed, "verify_candidate"), "candidate_bytes_verified")
        self.assertEqual(self.operation(resumed, "complete_update"), "completed")
        self.assertEqual(resumed.wait(timeout=5), 0)
        self.observe_as_user()

    def test_root_direct_and_ordinary_package_mutations_are_refused(self):
        self.assert_refused(self.start(intent=replace(self.intent, owner="direct")))
        self.assert_refused(self.start(uid=self.owner_uid))
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.receipt.exists())

    def test_writable_foreign_or_aliased_receipt_is_not_package_completion(self):
        self.complete()
        self.receipt.chmod(0o644)
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))
        self.receipt.chmod(0o600)
        os.chown(self.receipt, self.owner_uid, self.owner_uid)
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))
        os.chown(self.receipt, 0, 0)
        self.receipt.chmod(0o444)
        retained = self.receipt.with_name("retained-receipt")
        self.receipt.rename(retained)
        self.receipt.symlink_to(retained.name)
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))

    def test_new_pending_guard_or_changed_candidate_invalidates_old_completion(self):
        self.complete()
        self.pending.write_bytes(b"later update")
        self.pending.chmod(0o600)
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))
        self.pending.unlink()
        (self.application / "version").write_text("changed")
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))

    def test_partial_completion_keeps_startup_held(self):
        process = self.start()
        self.assertEqual(self.reply(process), "held")
        self.replace_files()
        self.assertEqual(self.operation(process, "verify_candidate"), "candidate_bytes_verified")
        self.receipt.write_bytes(canonical(self.intent.payload())[:20])
        self.receipt.chmod(0o444)
        self.assertEqual(self.operation(process, "complete_update"), "completion_unverified")
        self.assertEqual(process.wait(timeout=5), 75)
        self.assertTrue(self.pending.exists())
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))

    def test_exact_published_receipt_still_requires_root_to_finish_the_pending_guard(self):
        process = self.start()
        self.assertEqual(self.reply(process), "held")
        self.replace_files()
        self.assertEqual(self.operation(process, "verify_candidate"), "candidate_bytes_verified")
        raw = canonical(self.intent.payload())
        self.receipt.write_bytes(raw)
        self.receipt.chmod(0o444)
        before = self.receipt.stat()
        self.assert_refused(self.start(uid=self.owner_uid, mode="resume"))
        self.assertEqual(self.operation(process, "complete_update"), "completed")
        self.assertEqual(process.wait(timeout=5), 0)
        self.assertEqual(self.receipt.read_bytes(), raw)
        after = self.receipt.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.observe_as_user()


@unittest.skipUnless(sys.platform == "darwin", "native macOS vendor file removal")
class MacosApplicationRemovalTests(NativePackageFixture):
    """Real native file removal in /private/tmp, with an empty public inventory.

    This does not qualify Homebrew or pretend that root settled private owners.
    The separate retirement fixtures exercise those owner participants.
    """

    macos_inventory = True

    def setUp(self):
        super().setUp()
        self.owner_uid = int(os.environ.get("SUDO_UID", "0"))
        if self.owner_uid <= 0:
            self.skipTest("requires the invoking sudo user's UID")
        private = self.root / "root-helper"
        private.mkdir(mode=0o700)
        self.helper = private / "BranespacePackageGuard"
        shutil.copyfile(self.command, self.helper)
        self.helper.chmod(0o500)
        self.operation = str(uuid4())
        self.coordinates = "branespace:1.0.0"
        self.recovery = self.root / f".{self.application.name}.branespace-removal-recovery"
        self.retained = self.recovery / "BranespacePackageGuard"
        self.intent = self.recovery / "intent"
        self.receipt = self.root / (
            f".{self.application.name}.branespace-update-completed-{self.operation}"
        )
        self.private = self.user_home(self.owner_uid)
        self.sentinel = self.private / "physical-file"
        self.sentinel.write_bytes(b"retain the owner's database and physical files")
        os.chown(self.sentinel, self.owner_uid, self.private.stat().st_gid)
        self.sentinel.chmod(0o600)

    def run_native(self, *arguments, helper=None, status=0):
        result = subprocess.run(
            [str(helper or self.helper), *arguments],
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            timeout=15,
        )
        self.assertEqual(result.returncode, status, result.stderr.decode())
        self.assertEqual(
            self.sentinel.read_bytes(), b"retain the owner's database and physical files"
        )
        return result

    def remove(self, *, coordinates=None, operation=None, helper=None, status=0):
        return self.run_native(
            "--branespace-package-remove",
            str(self.application),
            coordinates or self.coordinates,
            operation or self.operation,
            helper=helper,
            status=status,
        )

    def finish(self, *, helper=None, status=0):
        return self.run_native(
            "--branespace-finish-package-removal", helper=helper or self.retained, status=status
        )

    def test_removal_retains_private_data_and_native_recovery_after_application_is_gone(self):
        # Symlink removal must never descend into the owner's directory.
        (self.application / "external-link").symlink_to(self.private, target_is_directory=True)
        result = self.remove()
        self.assertIn(b"Instance data was retained", result.stdout)
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.recovery.stat().st_mode & 0o7777, 0o700)
        self.assertEqual(self.retained.stat().st_mode & 0o7777, 0o500)
        self.assertEqual(self.intent.stat().st_mode & 0o7777, 0o400)
        self.assertEqual(self.receipt.read_bytes(), self.intent.read_bytes())
        self.assertEqual(self.receipt.stat().st_mode & 0o7777, 0o444)
        before = self.receipt.stat()
        self.finish()
        self.remove(helper=self.retained)
        after = self.receipt.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_invalid_requests_and_in_bundle_entry_have_no_removal_effects(self):
        self.remove(helper=self.command, status=126)
        nested = self.application / "private-helper"
        nested.mkdir(mode=0o700)
        inside = nested / self.helper.name
        shutil.copy2(self.helper, inside)
        self.remove(helper=inside, status=126)
        for coordinates, operation in (("invalid\ncoordinates", self.operation), ("1", "bad")):
            self.remove(coordinates=coordinates, operation=operation, status=126)
        self.run_native(
            "--branespace-package-remove",
            str(self.private),
            self.coordinates,
            self.operation,
            status=126,
        )
        self.assertTrue(self.command.is_file())
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.recovery.exists())

    def test_unrecognized_tree_entries_keep_files_and_exact_pending_custody(self):
        original = None
        for kind in ("writable", "foreign", "fifo", "hardlink"):
            with self.subTest(kind=kind):
                unexpected = self.application / "unexpected"
                if kind == "fifo":
                    os.mkfifo(unexpected, 0o600)
                elif kind == "hardlink":
                    target = self.root / "linked-resource"
                    target.write_bytes(b"external root-owned file")
                    os.link(target, unexpected)
                else:
                    unexpected.write_bytes(b"refuse before deleting any application file")
                    if kind == "writable":
                        unexpected.chmod(0o666)
                    else:
                        os.chown(unexpected, self.owner_uid, self.private.stat().st_gid)
                try:
                    self.remove(status=75)
                    self.assertTrue(self.command.is_file())
                    self.assertTrue(unexpected.lstat())
                    original = original or self.pending.read_bytes()
                    self.assertEqual(self.pending.read_bytes(), original)
                    self.assertEqual(self.intent.read_bytes(), original)
                    self.finish(status=75)  # Completion never removes leftover files.
                finally:
                    unexpected.unlink()
        self.remove(coordinates="branespace:2.0.0", status=75)
        self.assertEqual(self.pending.read_bytes(), original)
        # A new explicit retry joins the original operation, never invents a receipt.
        self.remove(helper=self.retained, operation=str(uuid4()))
        self.assertEqual(self.receipt.read_bytes(), original)
        self.assertFalse(self.pending.exists())

    def test_partial_removal_and_changed_inventory_require_explicit_owner_retry(self):
        unexpected = self.application / "unexpected"
        os.mkfifo(unexpected, 0o600)
        self.remove(status=75)
        original = self.pending.read_bytes()
        unexpected.unlink()
        # Model the filesystem state after an interrupted native rm, without
        # introducing fault flags into the privileged production entrypoint.
        shutil.rmtree(self.application / "Contents")
        self.finish(status=75)
        self.assertTrue(self.application.is_dir())
        self.finish(helper=self.helper, status=126)
        unresolved = self.registry / "unsettled-registration"
        unresolved.write_bytes(b"unresolved public consumer")
        try:
            self.remove(helper=self.retained, status=75)
            self.assertEqual(self.pending.read_bytes(), original)
        finally:
            unresolved.unlink()
        self.remove(helper=self.retained)
        self.assertFalse(self.application.exists())
        self.assertEqual(self.receipt.read_bytes(), original)

    def test_running_image_postpones_before_a_durable_removal_hold(self):
        import fcntl

        with self.command.open("rb") as image:
            fcntl.flock(image, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.remove(status=75)
            self.assertFalse(self.pending.exists())
            self.assertTrue(self.command.is_file())
        self.remove()
        self.assertFalse(self.application.exists())
