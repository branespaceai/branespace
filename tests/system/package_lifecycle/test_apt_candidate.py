"""Disposable native APT experiment: candidate bytes precede file replacement.

This tests the manager interface, not Branespace's unfinished update coordinator.
Run only in an isolated container with no writable host mounts or networking.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and shutil.which("apt-get")
    and shutil.which("dpkg-deb"),
    "explicit disposable native APT fixture only",
)
class AptCandidateTests(unittest.TestCase):
    def run_command(self, *arguments, success=True):
        result = subprocess.run(
            arguments,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        self.log.write_bytes(self.log.read_bytes() + result.stdout + result.stderr)
        if success:
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode())
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout.decode()

    def build(self, version):
        root = self.workspace / version
        (root / "DEBIAN").mkdir(parents=True)
        (root / "opt/branespace-hook-test").mkdir(parents=True)
        (root / "opt/branespace-hook-test/version").write_text(version)
        (root / "DEBIAN/control").write_text(
            "Package: branespace-hook-test\n"
            f"Version: {version}\n"
            "Architecture: all\nMaintainer: Disposable Test <noreply@example.invalid>\n"
            "Description: inert native package hook fixture\n"
        )
        if version == "2":
            preinst = root / "DEBIAN/preinst"
            preinst.write_text(
                "#!/bin/sh\nset -eu\n"
                f"test -f '{self.workspace}/prepared'\n"
                f"touch '{self.workspace}/preinst-ran'\n"
            )
            preinst.chmod(0o755)
            prerm = root / "DEBIAN/prerm"
            prerm.write_text(
                "#!/bin/sh\nset -eu\n"
                f"test -f '{self.workspace}/removal-prepared'\n"
                f"touch '{self.workspace}/prerm-ran'\n"
            )
            prerm.chmod(0o755)
        package = self.workspace / f"branespace-hook-test_{version}_all.deb"
        self.run_command("dpkg-deb", "--build", "--root-owner-group", str(root), str(package))
        return package

    def test_candidate_and_removal_can_be_rejected_before_file_mutation(self):
        workspace = tempfile.TemporaryDirectory(prefix="brane-apt-hook-")
        self.addCleanup(workspace.cleanup)
        self.workspace = Path(workspace.name)
        self.workspace.chmod(0o755)
        self.log = self.workspace / "native.log"
        self.log.touch()
        installed = Path("/opt/branespace-hook-test/version")
        self.assertFalse(installed.parent.exists())
        before, after = self.build("1"), self.build("2")
        (self.workspace / "sources.list").touch()
        (self.workspace / "sources.list.d").mkdir()
        apt = (
            "apt-get",
            "-y",
            "-o",
            f"Dir::Etc::sourcelist={self.workspace}/sources.list",
            "-o",
            f"Dir::Etc::sourceparts={self.workspace}/sources.list.d",
        )
        self.run_command(*apt, "install", str(before))
        self.assertEqual(installed.read_text(), "1")
        hook = self.workspace / "inspect-candidate"
        hook.write_text(
            f"#!{sys.executable}\n"
            "import hashlib,json,sys\nfrom pathlib import Path\n"
            f"root=Path({str(self.workspace)!r})\n"
            "raw=sys.stdin.read()\n(root/'protocol').write_text(raw)\n"
            "header,actions=raw.split('\\n\\n',1)\n"
            "assert header.splitlines()[0]=='VERSION 3'\n"
            "rows=[line.split(' ',8) for line in actions.splitlines()]\n"
            "rows=[row for row in rows if row[0]=='branespace-hook-test']\n"
            "if len(rows)==1 and rows[0][-1]=='**REMOVE**':\n"
            " assert rows[0][1]=='2' and rows[0][5]=='-'\n"
            f" assert Path({str(installed)!r}).read_text()=='2'\n"
            " (root/'removal-observed').touch()\n"
            " if (root/'reject').exists():sys.exit(75)\n"
            " (root/'removal-prepared').touch()\n"
            " sys.exit(0)\n"
            "candidates=[row for row in rows if row[-1].startswith('/')]\n"
            "assert len(candidates)==1\n"
            "row=candidates[0]\nassert row[1]=='1' and row[5]=='2'\n"
            f"candidate=Path(row[-1]);assert candidate==Path({str(after)!r})\n"
            f"assert Path({str(installed)!r}).read_text()=='1'\n"
            "(root/'observed.json').write_text(json.dumps({'sha256':hashlib.sha256("
            "candidate.read_bytes()).hexdigest(),'version_before':'1','rows':rows}))\n"
            "if (root/'reject').exists():sys.exit(75)\n"
            "(root/'prepared').touch()\n"
        )
        hook.chmod(0o755)
        config = self.workspace / "apt.conf"
        config.write_text(
            f'DPkg::Pre-Install-Pkgs {{ "{hook}"; }};\n'
            f'DPkg::Tools::Options::{hook}::Version "3";\n'
            f'DPkg::Tools::Options::{hook}::InfoFD "0";\n'
        )
        self.workspace.joinpath("reject").touch()
        self.run_command(*apt, "-c", str(config), "install", str(after), success=False)
        observed = json.loads((self.workspace / "observed.json").read_text())
        self.assertEqual(observed["sha256"], hashlib.sha256(after.read_bytes()).hexdigest())
        self.assertEqual(installed.read_text(), "1")
        self.assertFalse((self.workspace / "preinst-ran").exists())
        self.assertEqual(
            self.run_command("dpkg-query", "-W", "-f=${Version}", "branespace-hook-test"), "1"
        )

        self.workspace.joinpath("reject").unlink()
        self.run_command(*apt, "-c", str(config), "install", str(after))
        self.assertEqual(installed.read_text(), "2")
        self.assertTrue((self.workspace / "preinst-ran").exists())
        self.assertEqual(
            self.run_command("dpkg-query", "-W", "-f=${Version}", "branespace-hook-test"), "2"
        )
        self.workspace.joinpath("reject").touch()
        self.run_command(*apt, "-c", str(config), "purge", "branespace-hook-test", success=False)
        self.assertTrue((self.workspace / "removal-observed").exists())
        self.assertFalse((self.workspace / "prerm-ran").exists())
        self.assertEqual(installed.read_text(), "2")
        self.assertEqual(
            self.run_command("dpkg-query", "-W", "-f=${Version}", "branespace-hook-test"), "2"
        )
        self.workspace.joinpath("reject").unlink()
        self.run_command(*apt, "-c", str(config), "purge", "branespace-hook-test")
        self.assertTrue((self.workspace / "prerm-ran").exists())
        self.assertFalse(installed.parent.exists())
