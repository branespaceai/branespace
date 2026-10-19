"""Actual native root-to-user inspection; inert release/home admission fixture.

The runner gives the existing nobody account a disposable /nonexistent tmpfs.
No real home, database, service manager or application runtime is started.
"""

import os
import signal
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from .fixtures import NativePackageFixture


def private_fixture(application, operation):
    import pwd

    from branespace.app.runtime.custody import registrations
    from branespace.app.runtime.desktop import systemd
    from branespace.app.runtime.desktop.files import json_bytes, write_bytes
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, load, save
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

    assert os.getuid() == os.geteuid() == 65534
    assert os.getgid() == os.getegid() == pwd.getpwuid(65534).pw_gid
    if operation == "inspect":
        assert not any(key in os.environ for key in ("BRANE_PRIVATE_SENTINEL", "PYTHONPATH"))
        status = dict(
            line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
        )
        assert all(int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb"))
        sys.argv = ["owner-inspection", "--package-owner-inspect", str(application)]
        with patch.object(DesktopSelection, "require_home"):
            return registrations._inspection_main()
    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    home = user / (
        "instance-" + application.parent.name + ("-extra" if operation == "extra" else "")
    )
    home.mkdir(mode=0o700, exist_ok=True)
    paths = ServicePaths(home, user, "linux")
    paths.prepare()
    selected = DesktopSelection(
        WebShellLaunchSpec(
            compatibility_record_path=application / "release/shell-compatibility.json",
            expected_compatibility_record_sha256="sha256:" + "a" * 64,
            compatibility_lock_path=application / "release/compatibility-lock.json",
            shell_archive_path=application / "release/shell.tar.gz",
            core_wheel_path=application / "release/core.whl",
            integration_contract_path=application / "release/contract.md",
            app_home=home,
        ),
        "00000000-0000-0000-0000-000000000001",
        application / "runtime/bin/python3.14",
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
    write_bytes(paths.unit, systemd.definition(paths, selected))
    if operation == "prepare":
        shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
        assert shared is not None
        shared.prepare()
        shared.activate()
    return 0


class PackageOwnerInspectionTests(NativePackageFixture):
    def setUp(self):
        import pwd

        super().setUp()
        self.assertEqual(pwd.getpwuid(65534).pw_dir, "/nonexistent")
        self.assertEqual(Path("/nonexistent").stat().st_uid, 65534)
        runtime = self.application / "runtime/bin"
        runtime.mkdir(parents=True, mode=0o755)
        self.wrapper = runtime / "python3.14"
        # Only portable runtime/home admission is substituted. The actual
        # native launcher, UID drop, pipes and private inventory owner all run.
        self.wrapper.write_text(
            "#!/bin/sh\nexec /usr/local/bin/python3.14 -I -B -c '"
            'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
            "from tests.system.package_lifecycle.test_owner_inspection import private_fixture;"
            'raise SystemExit(private_fixture(Path(sys.argv[1]),"inspect"))'
            '\' "$6"\n'
        )
        self.wrapper.chmod(0o755)
        self.probe("prepare")

    def probe(self, operation):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
                "from tests.system.package_lifecycle.test_owner_inspection import private_fixture;"
                "raise SystemExit(private_fixture(Path(sys.argv[1]),sys.argv[2]))",
                str(self.application),
                operation,
            ],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(65534),
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual((result.stdout, result.stderr), (b"", b""))

    def test_root_observes_exact_private_inventory_only_after_native_uid_drop(self):
        before = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        result = subprocess.run(
            [str(self.command), "--branespace-package-consumers", "inspect-owner", "65534"],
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
        self.assertEqual(self.native("inspect-owner", "65534", uid=0), b"-1\n")
        self.assertFalse(self.pending.exists())

    def test_an_unlisted_private_consumer_does_not_disappear_from_inspection(self):
        self.probe("extra")
        self.assertEqual(self.native("inspect-owner", "65534", uid=0), b"-1\n")

    def test_root_and_absent_or_noncanonical_uid_cannot_be_the_private_owner(self):
        for uid in ("0", "065534", "-1", "4294967295", "99999"):
            self.assertEqual(self.native("inspect-owner", uid, uid=0), b"-1\n")
        self.assertEqual(self.native("inspect-owner", "65534", uid=65534), b"-1\n")

    def test_missing_runtime_and_unexpected_private_output_remain_closed(self):
        self.wrapper.write_text("#!/bin/sh\nprintf 'private fixture diagnostic\\n'\n")
        self.assertEqual(self.native("inspect-owner", "65534", uid=0), b"-1\n")
        self.wrapper.unlink()
        self.assertEqual(self.native("inspect-owner", "65534", uid=0), b"-1\n")

    def test_inherited_ignored_child_signal_does_not_lose_process_ownership(self):
        result = subprocess.run(
            [str(self.command), "--branespace-package-consumers", "inspect-owner", "65534"],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=lambda: signal.signal(signal.SIGCHLD, signal.SIG_IGN),
            capture_output=True,
            timeout=15,
        )
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"1\n", b""))

    def test_timed_out_inspection_releases_the_child_application_lease(self):
        import fcntl

        self.wrapper.write_text("#!/bin/sh\nexec /bin/sleep 60\n")
        self.assertEqual(self.native("inspect-owner", "65534", uid=0), b"-1\n")
        with self.command.open("rb") as image:
            fcntl.flock(image, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.assertFalse(self.pending.exists())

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
