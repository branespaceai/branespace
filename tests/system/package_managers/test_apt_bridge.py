"""Actual APT hooks retain native custody across unpack/configure.

Packages are unsigned local fixtures and candidates are prepared by the test.
Release admission and systemd loaded-state readback stay substituted. This tests
the hook lifetime boundary, not a shipped/authenticated APT distribution path.
"""

import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

from ..package_lifecycle import test_package_update as native_update


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("apt-get", "dpkg-deb", "g++")),
    "explicit disposable native APT fixture only",
)
class AptBridgeTests(native_update.PackageTransactionFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        source = Path(__file__).resolve().parents[3]
        build = cls.binary.parents[2]
        fingerprint = build / "fingerprint.o"
        cls.bridge = build / "apt-bridge"
        for arguments in (
            [
                "/usr/bin/cc",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-std=c11",
                "-c",
                str(source / "tools/web_shell/linux/fingerprint.c"),
                "-o",
                str(fingerprint),
            ],
            [
                "/usr/bin/g++",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-std=c++20",
                str(Path(__file__).with_name("apt_bridge_fixture.cpp")),
                str(source / "tools/web_shell/package_apt/bridge.cpp"),
                str(source / "tools/web_shell/package_linux/manager_session.cpp"),
                str(fingerprint),
                "-o",
                str(cls.bridge),
            ],
        ):
            result = subprocess.run(arguments, capture_output=True, timeout=30)
            if result.returncode:
                raise AssertionError(result.stderr.decode())

    def run_command(self, *arguments, success=True):
        result = subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "LC_ALL": "C",
                "DEBIAN_FRONTEND": "noninteractive",
            },
            timeout=80,
        )
        with self.log.open("ab") as stream:
            stream.write(result.stdout + result.stderr)
        self.assertEqual(result.returncode == 0, success, (result.stdout + result.stderr).decode())
        return result.stdout.decode()

    def setUp(self):
        super().setUp()
        self.workspace = self.root / "apt"
        self.workspace.mkdir(mode=0o755)
        self.log = self.workspace / "apt.log"
        self.log.touch()
        self.assertTrue(Path("/.dockerenv").exists())
        (self.workspace / "sources.list").touch()
        (self.workspace / "sources.d").mkdir()
        self.apt = (
            "apt-get",
            "-y",
            "-o",
            f"Dir::Etc::sourcelist={self.workspace}/sources.list",
            "-o",
            f"Dir::Etc::sourceparts={self.workspace}/sources.d",
        )
        (self.application / "version").write_text("1")
        (self.candidate / "version").write_text("2")
        self.run_command(*self.apt, "install", str(self.package(self.application, "1")))
        self.addCleanup(self.run_command, "dpkg", "--purge", "branespace-apt-fixture")

    def package(self, application, version):
        payload = self.workspace / ("payload-" + version + "-" + str(uuid4()))
        control = payload / "DEBIAN"
        control.mkdir(parents=True)
        (control / "control").write_text(
            f"Package: branespace-apt-fixture\nVersion: {version}\nArchitecture: arm64\n"
            "Maintainer: Disposable Fixture <noreply@example.invalid>\n"
            "Description: Inert APT lifecycle fixture\n"
        )
        target = payload / self.application.relative_to("/")
        target.parent.mkdir(parents=True)
        shutil.copytree(application, target)
        if version == "2":
            preinst = control / "preinst"
            preinst.write_text(
                "#!/bin/sh\nset -eu\n"
                f"test -f '{self.pending}'\n"
                f"touch '{self.workspace}/under-hold'\n"
                f"test ! -f '{self.workspace}/reject'\n"
                f"while test -f '{self.workspace}/pause'; do sleep 0.1; done\n"
            )
            preinst.chmod(0o755)
        package = payload.with_suffix(".deb")
        self.run_command("dpkg-deb", "--build", "--root-owner-group", str(payload), str(package))
        return package

    def transaction(self):
        # Each authenticated staging attempt has a distinct protected workspace.
        stage = self.root / str(uuid4())
        stage.mkdir(mode=0o755)
        candidate = stage / "application"
        shutil.copytree(self.candidate, candidate)
        self.candidate = candidate
        self.intent_for()
        args = (
            str(self.application),
            str(self.candidate),
            self.intent.update_id,
            self.intent.candidate_sha256,
            str(self.workspace),
        )
        self.peer = (str(self.bridge), "peer", *args)
        # APT keys protocol options by the first command token. The bridge
        # verifies the real manager above its short-lived shell, if present.
        pre = " ".join((str(self.bridge), "pre", *args))
        post = " ".join((str(self.bridge), "post", *args))
        config = self.workspace / "hooks.conf"
        config.write_text(
            f'DPkg::Pre-Install-Pkgs {{ "{pre}"; }};\n'
            f'DPkg::Tools::Options::{self.bridge}::Version "3";\n'
            f'DPkg::Tools::Options::{self.bridge}::InfoFD "0";\n'
            f'APT::Install::Post-Invoke-Success {{ "{post}"; }};\n'
        )
        return (*self.apt, "-c", str(config), "install", str(self.package(self.candidate, "2")))

    def completed(self):
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertEqual((self.workspace / "pre-ran").read_text(), "confirmed\n")
        self.assertEqual((self.workspace / "post-ran").read_text(), "confirmed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_separate_apt_hooks_complete_both_ordinary_accounts(self):
        self.run_command(*self.transaction())
        self.completed()

    def test_busy_account_postpones_before_dpkg_then_fresh_attempt_completes(self):
        self.probe("starting", uid=65534)
        self.run_command(*self.transaction(), success=False)
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "under-hold").exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertEqual(
            self.run_command("dpkg-query", "-W", "-f=${Version}", "branespace-apt-fixture"), "1"
        )
        self.probe("stopped", uid=65534)
        self.run_command(*self.transaction())
        self.completed()

    def test_failed_dpkg_preserves_pending_and_does_not_publish_or_restart(self):
        (self.workspace / "reject").touch()
        self.run_command(*self.transaction(), success=False)
        self.wait_bridge_exit()
        self.assertTrue((self.workspace / "under-hold").exists())
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertEqual((self.journal / "state").read_text(), "held\n")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":stopped", uid=uid)

    def wait_bridge_exit(self):
        deadline = time.monotonic() + 8
        while (self.candidate.parent / "control/apt.sock").exists():
            self.assertLess(time.monotonic(), deadline, "Bridge outlived the manager")
            time.sleep(0.05)

    def test_missing_post_hook_keeps_successfully_unpacked_files_under_hold(self):
        command = self.transaction()
        config = self.workspace / "hooks.conf"
        config.write_text(
            "".join(
                line
                for line in config.read_text().splitlines(keepends=True)
                if not line.startswith("APT::Install::Post-Invoke-Success")
            )
        )
        self.run_command(*command)
        self.wait_bridge_exit()
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertEqual((self.journal / "state").read_text(), "held\n")
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":stopped", uid=uid)

    def test_custody_survives_hook_exit_and_unrelated_root_peer_cannot_complete(self):
        pause = self.workspace / "pause"
        pause.touch()
        command = self.transaction()
        with self.log.open("ab") as output:
            process = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=output, stderr=output
            )
            self.addCleanup(self.close, process)
            try:
                deadline = time.monotonic() + 45
                while not (self.workspace / "under-hold").exists():
                    self.assertIsNone(process.poll(), self.log.read_text())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                self.run_command(*self.peer, success=False)
                self.assertEqual((self.journal / "state").read_text(), "held\n")
                before = (self.journal / "request").read_bytes()
                # Cross one real 20-second inspection interval while APT's hook
                # has exited and dpkg is deliberately paused inside preinst.
                time.sleep(22)
                for uid in (10001, 65534):
                    self.check_custody(uid)
                self.assertEqual((self.journal / "request").read_bytes(), before)
            finally:
                pause.unlink(missing_ok=True)
            self.assertEqual(process.wait(timeout=45), 0, self.log.read_text())
        self.completed()

    def check_custody(self, uid):
        code = (
            'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
            "from tests.system.package_managers.test_apt_bridge import check_custody;"
            "check_custody(sys.argv[1])"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", code, self.root.name],
            capture_output=True,
            preexec_fn=self.as_user(uid),
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())


def check_custody(suffix):
    import pwd

    from branespace.app.runtime.web_shell.installed_endpoints import _acquire_installed_runtime_lock
    from branespace.app.runtime.web_shell.processes import WebShellRuntimeAlreadyActiveError
    from branespace.bootstrap.storage.runtime import personal_storage_maintenance
    from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

    home = Path(pwd.getpwuid(os.getuid()).pw_dir) / ("candidate-instance-" + suffix)
    for acquire, failure in (
        (_acquire_installed_runtime_lock, WebShellRuntimeAlreadyActiveError),
        (personal_storage_maintenance, CoreStorageUnavailable),
    ):
        try:
            with acquire(home):
                raise AssertionError("The APT hook gap released private custody")
        except failure:
            pass
