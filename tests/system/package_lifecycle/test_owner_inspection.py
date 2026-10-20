"""Actual native root-to-user inspection; inert release/home admission fixture.

Linux gives the existing nobody account a disposable /nonexistent tmpfs. The
opt-in macOS run drops to the invoking sudo user and substitutes a temporary
account-home lookup only inside this fixture. No real home, database or service
manager is changed; the portable interpreter/release admission are fixture seams.
"""

import os
import shlex
import signal
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from .fixtures import NativePackageFixture


def private_fixture(application, operation, user=None):
    import pwd
    from types import SimpleNamespace

    account = pwd.getpwuid(os.getuid())
    expected_uid = user.stat().st_uid if user is not None else 65534
    assert os.getuid() == os.geteuid() == expected_uid != 0
    assert os.getgid() == os.getegid() == account.pw_gid
    if user is not None:
        assert sys.platform == "darwin" and user.parent == application.parent
        with patch.object(
            pwd, "getpwuid", return_value=SimpleNamespace(pw_dir=str(user), pw_gid=account.pw_gid)
        ):
            return private_records_fixture(application, operation)
    return private_records_fixture(application, operation)


def private_records_fixture(application, operation):
    import pwd

    from branespace.app.runtime.custody import registrations
    from branespace.app.runtime.desktop import launchd, systemd
    from branespace.app.runtime.desktop.files import json_bytes, write_bytes
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

    if operation == "inspect":
        assert not any(key in os.environ for key in ("BRANE_PRIVATE_SENTINEL", "PYTHONPATH"))
        if sys.platform == "linux":
            status = dict(
                line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
            )
            assert all(
                int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb")
            )
        else:
            try:
                os.seteuid(0)
            except PermissionError:
                pass
            else:
                raise AssertionError("The private inspector retained root authority")
        sys.argv = ["owner-inspection", "--package-owner-inspect", str(application)]
        with patch.object(DesktopSelection, "require_home"):
            return registrations._inspection_main()
    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    home = user / (
        "instance-" + application.parent.name + ("-extra" if operation == "extra" else "")
    )
    home.mkdir(mode=0o700, exist_ok=True)
    paths = ServicePaths(home, user, sys.platform)
    paths.prepare()
    resources = application / "Contents/Resources" if sys.platform == "darwin" else application
    selected = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=resources / "release/shell-compatibility.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=resources / "release/compatibility-lock.json",
            shell_archive_path=resources / "release/shell.tar.gz",
            core_wheel_path=resources / "release/core.whl",
            integration_contract_path=resources / "release/contract.md",
            app_home=home,
        ),
        "00000000-0000-0000-0000-000000000001",
        resources / "runtime/bin/python3.14",
    )
    if operation == "change":
        selected = load(paths)
        selected = replace(
            selected,
            spec=replace(selected.spec, expected_compatibility_record_sha256="sha256:" + "b" * 64),
        )
        write_bytes(paths.selection, json_bytes(selected.payload()), replace=True)
        return 0
    save(paths, selected)
    manager = systemd if sys.platform == "linux" else launchd
    write_bytes(
        paths.unit if sys.platform == "linux" else paths.plist, manager.definition(paths, selected)
    )
    if operation == "prepare":
        shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
        assert shared is not None
        shared.prepare()
        shared.activate()
    return 0


class PackageOwnerInspectionTests(NativePackageFixture):
    macos_inventory = True

    def setUp(self):
        import pwd

        super().setUp()
        source = Path(__file__).resolve().parents[3]
        user = None
        if sys.platform == "darwin":
            self.owner_uid = int(os.environ.get("SUDO_UID", "0"))
            if self.owner_uid <= 0:
                self.skipTest("macOS fixture requires the invoking sudo user's UID")
            account = pwd.getpwuid(self.owner_uid)
            user = self.root / "user"
            user.mkdir(mode=0o700)
            os.chown(user, self.owner_uid, account.pw_gid)
            resources = self.application / "Contents/Resources"
        else:
            self.owner_uid = 65534
            self.assertEqual(pwd.getpwuid(self.owner_uid).pw_dir, "/nonexistent")
            self.assertEqual(Path("/nonexistent").stat().st_uid, self.owner_uid)
            resources = self.application
        runtime = resources / "runtime/bin"
        runtime.mkdir(parents=True, mode=0o755)
        # mkdir(parents=True) follows the root process's umask for ancestors;
        # the actual participant must be able to traverse the synthetic runtime.
        for parent in (resources, resources / "runtime"):
            parent.chmod(0o755)
        self.wrapper = runtime / "python3.14"
        # Only portable runtime/home admission is substituted. The actual
        # native launcher, UID drop, pipes and private inventory owner all run.
        self.driver = (
            f"import sys;from pathlib import Path;sys.path.insert(0,{str(source)!r});"
            "from tests.system.package_lifecycle.test_owner_inspection import private_fixture;"
            "raise SystemExit(private_fixture(Path(sys.argv[1]),sys.argv[2],"
            + (f"Path({str(user)!r})" if user is not None else "None")
            + "))"
        )
        self.wrapper.write_text(
            "#!/bin/sh\nexec "
            + shlex.join([sys.executable, "-I", "-B", "-c", self.driver])
            + ' "$6" inspect\n'
        )
        self.wrapper.chmod(0o755)
        self.probe("prepare")

    @staticmethod
    def as_user(uid):
        import pwd

        gid = pwd.getpwuid(uid).pw_gid

        def enter():
            os.setgroups([])
            os.setgid(gid)
            os.setuid(uid)

        return enter

    def probe(self, operation):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                self.driver,
                str(self.application),
                operation,
            ],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(self.owner_uid),
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual((result.stdout, result.stderr), (b"", b""))

    def test_root_observes_exact_private_inventory_only_after_native_uid_drop(self):
        before = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        result = subprocess.run(
            [
                str(self.command),
                "--branespace-package-consumers",
                "inspect-owner",
                str(self.owner_uid),
            ],
            env={
                "PATH": "/usr/bin:/bin",
                "BRANE_PRIVATE_SENTINEL": "fixture-only",
                "PYTHONPATH": "/untrusted",
            },
            capture_output=True,
            timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"1\n", b""))
        self.assertEqual({path.name: path.read_bytes() for path in self.registry.iterdir()}, before)
        self.assertFalse(self.pending.exists())

    def test_changed_private_selection_cannot_match_the_public_snapshot(self):
        self.probe("change")
        self.assertEqual(self.native("inspect-owner", str(self.owner_uid), uid=0), b"-1\n")
        self.assertFalse(self.pending.exists())

    def test_an_unlisted_private_consumer_does_not_disappear_from_inspection(self):
        self.probe("extra")
        self.assertEqual(self.native("inspect-owner", str(self.owner_uid), uid=0), b"-1\n")

    def test_root_and_absent_or_noncanonical_uid_cannot_be_the_private_owner(self):
        for uid in ("0", f"0{self.owner_uid}", "-1", "4294967295", "99999"):
            self.assertEqual(self.native("inspect-owner", uid, uid=0), b"-1\n")
        self.assertEqual(
            self.native("inspect-owner", str(self.owner_uid), uid=self.owner_uid), b"-1\n"
        )

    def test_missing_runtime_and_unexpected_private_output_remain_closed(self):
        self.wrapper.write_text("#!/bin/sh\nprintf 'private fixture diagnostic\\n'\n")
        self.assertEqual(self.native("inspect-owner", str(self.owner_uid), uid=0), b"-1\n")
        self.wrapper.unlink()
        self.assertEqual(self.native("inspect-owner", str(self.owner_uid), uid=0), b"-1\n")

    def test_inherited_ignored_child_signal_does_not_lose_process_ownership(self):
        result = subprocess.run(
            [
                str(self.command),
                "--branespace-package-consumers",
                "inspect-owner",
                str(self.owner_uid),
            ],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=lambda: signal.signal(signal.SIGCHLD, signal.SIG_IGN),
            capture_output=True,
            timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"1\n", b""))

    def test_timed_out_inspection_releases_the_child_application_lease(self):
        import fcntl

        self.wrapper.write_text("#!/bin/sh\nexec /bin/sleep 60\n")
        self.assertEqual(self.native("inspect-owner", str(self.owner_uid), uid=0), b"-1\n")
        with self.command.open("rb") as image:
            fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertFalse(self.pending.exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux signal capability custody")
    def test_root_without_signal_capability_cannot_spawn_the_private_inspector(self):
        import ctypes

        def drop_kill():
            class Header(ctypes.Structure):
                _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]

            class Data(ctypes.Structure):
                _fields_ = [
                    (field, ctypes.c_uint32) for field in ("effective", "permitted", "inheritable")
                ]

            libc, header, data = ctypes.CDLL(None), Header(0x20080522, 0), (Data * 2)()
            if libc.capget(ctypes.byref(header), data):
                raise RuntimeError("Fixture capability inspection failed")
            data[0].effective &= ~(1 << 5)
            data[0].permitted &= ~(1 << 5)
            if libc.capset(ctypes.byref(header), data):
                raise RuntimeError("Fixture capability reduction failed")
            # UID 0 would regain the effective capability on exec while it
            # remains in the bounding set. Remove that source as well.
            if libc.prctl(24, 5, 0, 0, 0):  # PR_CAPBSET_DROP, CAP_KILL
                raise RuntimeError("Fixture capability bounding reduction failed")

        marker = Path("/nonexistent") / ("spawned-" + self.application.parent.name)
        self.wrapper.write_text(f"#!/bin/sh\nprintf 'called' > '{marker}'\n")
        result = subprocess.run(
            [str(self.command), "--branespace-package-consumers", "inspect-owner", "65534"],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=drop_kill,
            capture_output=True,
            timeout=5,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"-1\n", b""))
        self.assertFalse(marker.exists())
