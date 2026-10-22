"""Real native package images and OS UIDs in disposable POSIX directories."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.web_shell.linux.launcher import install_launcher


def compile_manager_client(workspace: Path) -> Path:
    """Actual native installer-side API; the test driver owns file replacement."""
    sources = Path(__file__).resolve().parents[3] / "tools/web_shell"
    fixture = workspace / "manager-client.cpp"
    fixture.write_text(r"""
#include "package_linux/manager_session.hpp"
#include <iostream>
#include <stdexcept>
using branespace::package_linux::ManagerSession;
int main(int argc, char **argv) {
    if (argc != 7) return 2;
    try {
        if (std::string(argv[1]) == "pending") {
            auto pending = ManagerSession::pending(argv[2], argv[3], argv[4]);
            std::cout << (pending ? "pending" : "absent") << std::endl;
            return 0;
        }
        std::unique_ptr<ManagerSession> session;
        if (std::string(argv[1]) == "restore") {
            auto pending = ManagerSession::pending(argv[2], argv[3], argv[4]);
            if (!pending) throw std::runtime_error("missing fixture intent");
            session = ManagerSession::restore(argv[2], *pending, argv[4]);
        } else session = ManagerSession::prepare(argv[2], argv[3], argv[4], argv[5], argv[6]);
        std::cout << "held" << std::endl;
        std::string operation;
        while (std::getline(std::cin, operation)) {
            if (operation == "hold") { session->inspect_hold(); std::cout << "held" << std::endl; }
            else if (operation == "complete") { session->complete(); std::cout << "completed" << std::endl; return 0; }
            else throw std::runtime_error("unsupported fixture operation");
        }
    } catch (const std::exception &) { return 75; }
    return 75;
}
""")
    fingerprint = workspace / "manager-fingerprint.o"
    executable = workspace / "manager-client"
    for command in (
        [
            "/usr/bin/cc",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-c",
            str(sources / "linux/fingerprint.c"),
            "-o",
            str(fingerprint),
        ],
        [
            "/usr/bin/c++",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-std=c++20",
            "-I",
            str(sources),
            str(fixture),
            str(sources / "package_linux/manager_session.cpp"),
            str(fingerprint),
            "-o",
            str(executable),
        ],
    ):
        result = subprocess.run(command, capture_output=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr.decode())
    return executable


@unittest.skipUnless(
    sys.platform in {"linux", "darwin"}
    and os.getuid() == 0
    and (
        sys.platform == "linux"
        or (sys.platform == "darwin" and os.environ.get("BRANESPACE_TEST_MACOS_PACKAGE") == "1")
    ),
    "isolated Linux container or opt-in disposable macOS root/UID fixture",
)
class NativePackageFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sys.platform == "darwin":
            if not getattr(cls, "macos_inventory", False):
                raise unittest.SkipTest("Linux package-owner integration")
            from unittest.mock import patch

            from tests.unit.release.web_shell_delivery.posix.fixtures import (
                NativeApplicationGuardFixture,
            )

            with patch("tempfile.tempdir", "/private/tmp"):
                NativeApplicationGuardFixture.setUpClass.__func__(cls)
            return
        build = tempfile.TemporaryDirectory(prefix="brane-package-native-")
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        workspace, application = root / "build", root / "application"
        workspace.mkdir(mode=0o700)
        application.mkdir(mode=0o700)
        install_launcher(application, workspace=workspace)
        cls.binary = application / "bin/branespace"

    def setUp(self):
        self.root = Path(
            self.enterContext(
                tempfile.TemporaryDirectory(
                    dir="/private/tmp" if sys.platform == "darwin" else None
                )
            )
        ).resolve()
        self.root.chmod(0o755)
        self.application = self.application_location()
        self.application.mkdir(mode=0o755)
        if sys.platform == "darwin":
            (self.application / "Contents").mkdir(mode=0o755)
        binary = self.application / ("Contents/MacOS" if sys.platform == "darwin" else "bin")
        binary.mkdir(mode=0o755)
        names = (
            ("BranespaceCLI", "Branespace")
            if sys.platform == "darwin"
            else ("branespace", "branespace-desktop")
        )
        for name in names:
            shutil.copyfile(self.binary, binary / name)
            (binary / name).chmod(0o755)
        self.command = binary / names[0]
        self.registry = self.application.parent / f".{self.application.name}.branespace-consumers"
        self.pending = (
            self.application.parent / f".{self.application.name}.branespace-update-pending"
        )
        self.registration = "ai.branespace.desktop." + "a" * 24
        self.installation = "00000000-0000-0000-0000-000000000001"
        self.assertEqual(self.native("initialize", uid=0), b"1\n")

    def application_location(self):
        return self.root / ("Branespace-rd.app" if sys.platform == "darwin" else "branespace-rd")

    @staticmethod
    def as_user(uid):
        import pwd

        try:
            gid = pwd.getpwuid(uid).pw_gid if sys.platform == "darwin" else uid
        except KeyError:
            gid = uid  # Deliberately absent identity in public-inventory fixtures.

        def enter():
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)

        return enter

    def native(self, *arguments, payload=b"", uid=10001, command=None):
        result = subprocess.run(
            [str(command or self.command), "--branespace-package-consumers", *arguments],
            input=payload,
            capture_output=True,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            preexec_fn=self.as_user(uid),
            timeout=15,
            check=True,
        )
        self.assertEqual(result.stderr, b"")
        return result.stdout

    def raw(self, state, *, uid=10001):
        if state is None:
            return b""
        return (
            f"branespace.package_consumer.v1\n{uid}\n{self.registration}\n"
            f"{self.installation}\n{'b' * 64}\n{'c' * 64}\n{state}\n"
        ).encode("ascii")

    def change(self, before, after, *, uid=10001):
        old, new = self.raw(before, uid=uid), self.raw(after, uid=uid)
        return self.native("change", str(len(old)), str(len(new)), payload=old + new, uid=uid)

    def user_home(self, uid=10001):
        user = self.root / f"user-{uid}"
        user.mkdir(mode=0o700)
        os.chown(user, uid, uid)
        return user

    def assert_retained_removal_recovery(self, unknown, *, native_locks, native_database):
        """Real retained native command after the manager deleted its own hook."""
        import fcntl

        recovery = Path("/var/lib/branespace-rd/package-removal-recovery")
        helper = recovery / "BranespacePackageGuard"
        original = self.pending.read_bytes()
        self.assertEqual((recovery / "intent").read_bytes(), original)
        self.assertEqual(helper.stat().st_mode & 0o7777, 0o500)
        self.assertEqual(recovery.stat().st_mode & 0o7777, 0o700)
        command = (str(helper), "--branespace-finish-package-removal")

        copied = self.root / "copied-removal-helper"
        copied.mkdir(mode=0o700)
        shutil.copy2(helper, copied / helper.name)
        self.run_command(
            str(copied / helper.name), "--branespace-finish-package-removal", success=False
        )
        self.assertEqual(self.pending.read_bytes(), original)

        self.run_command(*command, success=False)
        self.assertTrue(unknown.exists())
        self.assertEqual(self.pending.read_bytes(), original)
        # Only the owner/test moves the identified leftover; repair never does.
        retained = self.root / "retained-unowned-file"
        shutil.move(unknown, retained)
        self.application.rmdir()
        self.pending.write_bytes(
            original.replace(b"branespace.package_removal.v1", b"branespace.package_removal.v2")
        )
        self.run_command(*command, success=False)
        self.pending.write_bytes(original)

        for native_lock in native_locks:
            with Path(native_lock).open("r+b") as descriptor:
                fcntl.lockf(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.run_command(*command, success=False)
                self.assertEqual(self.pending.read_bytes(), original)
                self.assertIn("database is unavailable or busy", self.log.read_text())

        database = Path(native_database)
        unavailable = database.with_name(database.name + ".disposable-removal-test")
        database.rename(unavailable)
        try:
            self.run_command(*command, success=False)
            self.assertFalse(database.exists())  # No query manufactured an empty DB.
            self.assertEqual(self.pending.read_bytes(), original)
        finally:
            unavailable.rename(database)

        unresolved = self.registry / "unsettled-registration"
        unresolved.write_bytes(b"interrupted registration fixture")
        self.run_command(*command, success=False)
        self.assertTrue(unresolved.exists())
        self.assertEqual(self.pending.read_bytes(), original)
        unresolved.unlink()
        result = self.run_command(*command)
        self.assertIn("Package removal finished. Instance data was retained.", result)
        self.assertFalse(self.pending.exists())
        receipts = list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0].read_bytes(), original)
        self.assertEqual(receipts[0].stat().st_mode & 0o7777, 0o444)
        self.assertTrue(retained.exists())
