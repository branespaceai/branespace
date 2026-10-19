"""Real native package images and OS users inside a disposable Linux container."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.web_shell.linux.launcher import install_launcher


@unittest.skipUnless(
    sys.platform == "linux" and os.getuid() == 0, "isolated Linux root/UID fixture"
)
class NativePackageFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build = tempfile.TemporaryDirectory(prefix="brane-package-native-")
        cls.addClassCleanup(build.cleanup)
        root = Path(build.name).resolve()
        workspace, application = root / "build", root / "application"
        workspace.mkdir(mode=0o700)
        application.mkdir(mode=0o700)
        install_launcher(application, workspace=workspace)
        cls.binary = application / "bin/branespace"

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root.chmod(0o755)
        self.application = self.application_location()
        self.application.mkdir(mode=0o755)
        binary = self.application / "bin"
        binary.mkdir(mode=0o755)
        for name in ("branespace", "branespace-desktop"):
            shutil.copyfile(self.binary, binary / name)
            (binary / name).chmod(0o755)
        self.command = binary / "branespace"
        self.registry = self.application.parent / ".branespace-rd.branespace-consumers"
        self.pending = self.application.parent / ".branespace-rd.branespace-update-pending"
        self.registration = "ai.branespace.desktop." + "a" * 24
        self.installation = "00000000-0000-0000-0000-000000000001"
        self.assertEqual(self.native("initialize", uid=0), b"1\n")

    def application_location(self):
        return self.root / "branespace-rd"

    @staticmethod
    def as_user(uid):
        def enter():
            os.setgroups([])
            os.setgid(uid)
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
