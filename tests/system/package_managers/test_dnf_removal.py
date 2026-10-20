"""Actual installed DNF hook: terminal removal with no registered consumers.

The RPM is a disposable unsigned fixture installed directly before invoking
DNF. This exercises file custody and native removal only; runtime startup,
selected-database access, source trust and service retirement remain separate.
"""

import os
import shutil
import subprocess
import unittest
from pathlib import Path

from ..package_lifecycle import fixtures
from . import test_dnf_candidate as candidates


@unittest.skipUnless(
    os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("dnf5", "rpmbuild", "g++")),
    "explicit disposable DNF removal fixture only",
)
class DnfRemovalTests(fixtures.NativePackageFixture):
    run_command = candidates.DnfCandidateTests.run_command
    package = candidates.DnfTransactionTests.package
    package_name = "branespace-rd"

    @classmethod
    def setUpClass(cls):
        from tools.web_shell.package_linux.dnf_build import build_plugin

        super().setUpClass()
        workspace = cls.binary.parents[2] / "dnf-integration"
        workspace.mkdir(mode=0o700)
        cls.installed_plugin = workspace / "branespace-rd.so"
        try:
            build_plugin(cls.installed_plugin, workspace=workspace)
        except Exception:
            for log in sorted(workspace.glob("*.log")):
                print(log.read_text()[-12000:], flush=True)
            raise

    def application_location(self):
        return Path("/opt/branespace-rd")

    def setUp(self):
        self.assertTrue(Path("/.dockerenv").exists())
        self.assertFalse(self.application_location().exists())
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.*")))
        self.assertFalse(Path("/usr/lib64/libdnf5/plugins/branespace-rd.so").exists())
        super().setUp()
        self.workspace = self.root
        self.log = self.workspace / "native.log"
        self.log.touch()
        self.dnf = ("dnf5", "-y", "--disable-repo=*")
        print(f"Disposable DNF removal: {self.workspace}", flush=True)

        def cleanup():
            installed = subprocess.run(
                ["rpm", "-q", self.package_name], capture_output=True, timeout=10
            )
            if installed.returncode == 0:
                self.run_command("rpm", "-e", "--noscripts", self.package_name)
            for path in (
                self.application,
                *Path("/opt").glob(".branespace-rd.*"),
                Path("/var/lib/branespace-rd/package-removal-recovery"),
            ):
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)

        self.addCleanup(cleanup)
        self.extra_package_scripts = (
            "%preun -p /bin/sh\n"
            f"test -f '{self.pending}' || exit 1\n"
            f"touch '{self.workspace}/preun-under-hold'\n"
            f"test ! -f '{self.workspace}/reject-removal' || exit 1\n"
        )
        self.run_command("rpm", "-i", str(self.package(self.application, "1")))

    def test_empty_inventory_removal_completes_after_native_rpm_success(self):
        private = self.user_home()
        sentinel = private / "physical-file"
        sentinel.write_bytes(b"retained owner data")
        self.run_command(*self.dnf, "remove", self.package_name)
        self.assertTrue((self.workspace / "preun-under-hold").is_file())
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertFalse(Path("/usr/lib64/libdnf5/plugins/branespace-rd.so").exists())
        self.assertEqual(sentinel.read_bytes(), b"retained owner data")
        self.run_command("rpm", "-q", self.package_name, success=False)

    def test_running_executable_postpones_before_rpm_or_durable_hold(self):
        import fcntl

        with (self.application / "bin/branespace").open("rb") as image:
            fcntl.flock(image, fcntl.LOCK_SH | fcntl.LOCK_NB)
            self.run_command(*self.dnf, "remove", self.package_name, success=False)
            self.assertIn("application files are in use", self.log.read_text())
            self.assertFalse(self.pending.exists())
            self.assertFalse((self.workspace / "preun-under-hold").exists())
            self.assertTrue(self.command.is_file())
        self.run_command(*self.dnf, "remove", self.package_name)
        self.assertFalse(self.pending.exists())

    def test_unavailable_recovery_record_refuses_before_a_durable_hold(self):
        recovery = Path("/var/lib/branespace-rd/package-removal-recovery")
        recovery.mkdir(parents=True, mode=0o700)
        foreign = self.workspace / "foreign-intent"
        foreign.write_bytes(b"retain unrelated file")
        (recovery / "intent").symlink_to(foreign)
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "preun-under-hold").exists())
        self.assertTrue(self.command.is_file())
        self.assertEqual(foreign.read_bytes(), b"retain unrelated file")
        (recovery / "intent").unlink()
        self.run_command(*self.dnf, "remove", self.package_name)
        self.assertFalse(self.application.exists())

    def test_registered_or_unsettled_consumers_prevent_removal(self):
        for uid in (10001, 65534):
            self.assertEqual(self.change(None, "preparing", uid=uid), b"1\n")
            self.assertEqual(self.change("preparing", "active", uid=uid), b"1\n")
        original = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertIn("Finish disabling background startup", self.log.read_text())
        self.assertEqual(
            original, {path.name: path.read_bytes() for path in self.registry.iterdir()}
        )
        self.assertEqual(self.change("active", "retiring"), b"1\n")
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "preun-under-hold").exists())

    def test_failed_rpm_removal_retries_the_exact_original_hold(self):
        failure = self.workspace / "reject-removal"
        failure.touch()
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertTrue((self.workspace / "preun-under-hold").is_file())
        original = self.pending.read_bytes()
        self.assertTrue(original.startswith(b"branespace.package_removal.v1\n"))
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*")))
        self.run_command("rpm", "-q", self.package_name)
        refused = subprocess.run(
            [str(self.command), "--version"],
            capture_output=True,
            timeout=5,
            preexec_fn=self.as_user(10001),
            env={"PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(refused.returncode, 126)
        failure.unlink()
        self.run_command(*self.dnf, "remove", self.package_name)
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        receipts = list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0].read_bytes(), original)
        self.assertEqual(receipts[0].stat().st_mode & 0o777, 0o444)

    def test_changed_pending_package_coordinates_refuse_rpm_retry(self):
        failure = self.workspace / "reject-removal"
        failure.touch()
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        original = self.pending.read_bytes()
        changed = original.replace(b"branespace-rd-0:1-1.", b"branespace-rd-0:2-1.")
        self.assertNotEqual(changed, original)
        self.pending.write_bytes(changed)
        failure.unlink()
        (self.workspace / "preun-under-hold").unlink()
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertEqual(self.pending.read_bytes(), changed)
        self.assertFalse((self.workspace / "preun-under-hold").exists())
        self.assertTrue(self.command.is_file())

    def test_remaining_application_files_cannot_be_reported_as_complete(self):
        unknown = self.application / "unowned-file"
        unknown.write_bytes(b"preserve unrecognized file")
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertEqual(unknown.read_bytes(), b"preserve unrecognized file")
        self.assertTrue(self.pending.is_file(), self.log.read_text())
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*")))
        self.run_command("rpm", "-q", self.package_name, success=False)
        self.assert_retained_removal_recovery(
            unknown,
            native_locks=("/usr/lib/sysimage/rpm/.rpm.lock",),
            native_database="/usr/lib/sysimage/rpm/rpmdb.sqlite",
        )

    def test_retained_repair_cannot_complete_an_installed_package(self):
        (self.workspace / "reject-removal").touch()
        self.run_command(*self.dnf, "remove", self.package_name, success=False)
        self.assertTrue(self.pending.is_file(), self.log.read_text())
        original = self.pending.read_bytes()
        helper = Path("/var/lib/branespace-rd/package-removal-recovery/BranespacePackageGuard")
        self.run_command(str(helper), "--branespace-finish-package-removal", success=False)
        self.assertEqual(self.pending.read_bytes(), original)
        self.assertTrue(self.command.is_file())
        self.run_command("rpm", "-q", self.package_name)
        denied = subprocess.run(
            [str(self.command), "--branespace-finish-package-removal"],
            capture_output=True,
            preexec_fn=self.as_user(10001),
            timeout=5,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        )
        self.assertEqual(denied.returncode, 126)
        self.assertEqual(self.pending.read_bytes(), original)
