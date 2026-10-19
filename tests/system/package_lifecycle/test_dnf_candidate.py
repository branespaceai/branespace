"""Disposable libdnf5 candidate and native-update integration checks.

The native hook is loaded only by these explicit commands, from a temporary path.
The locally built packages are unsigned fixtures. Candidate staging and runtime
authentication remain separate; no installed distribution hook is claimed.
"""

import hashlib
import http.server
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from pathlib import Path

from . import test_package_update as native_update


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("dnf5", "rpmbuild", "g++", "createrepo_c"))
    and Path("/usr/include/libdnf5/plugin/iplugin.hpp").exists(),
    "explicit disposable native DNF5 fixture only",
)
class DnfCandidateTests(unittest.TestCase):
    def repository(self, candidate):
        repository = self.workspace / "repository"
        repository.mkdir()
        shutil.copyfile(candidate, repository / candidate.name)
        self.run_command("createrepo_c", str(repository))

        class QuietHandler(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *arguments):
                pass

        server = http.server.ThreadingHTTPServer(
            ("127.0.0.1", 0), partial(QuietHandler, directory=str(repository))
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def close():
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.addCleanup(close)
        return (
            f"--repofrompath=brane-hook-fixture,http://127.0.0.1:{server.server_port}/",
            "--repo=brane-hook-fixture",
            "--setopt=brane-hook-fixture.gpgcheck=0",
            "--setopt=brane-hook-fixture.repo_gpgcheck=0",
            f"--setopt=cachedir={self.workspace}/cache",
        )

    def run_command(self, *arguments, success=True):
        result = subprocess.run(
            arguments,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
        )
        with self.log.open("ab") as stream:
            stream.write(result.stdout + result.stderr)
        if success:
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode())
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout.decode()

    def build(self, version):
        root = self.workspace / version
        for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
            (root / directory).mkdir(parents=True)
        scripts = ""
        if version == "2":
            scripts = (
                "%pre -p /bin/sh\n"
                f"test -f '{self.workspace}/prepared' || exit 1\n"
                f"touch '{self.workspace}/pre-ran'\n"
                "%preun -p /bin/sh\n"
                f"test -f '{self.workspace}/removal-prepared' || exit 1\n"
                f"touch '{self.workspace}/preun-ran'\n"
            )
        spec = root / "SPECS/fixture.spec"
        spec.write_text(
            "%global debug_package %{nil}\n%global __os_install_post %{nil}\n"
            "Name: branespace-hook-test\n"
            f"Version: {version}\n"
            "Release: 1\nSummary: Inert native package hook fixture\n"
            "License: AGPL-3.0-only\nBuildArch: noarch\nAutoReqProv: no\n"
            "%description\nDisposable native interface experiment only.\n"
            "%install\nmkdir -p %{buildroot}/opt/branespace-hook-test\n"
            f"printf '%s' '{version}' > %{{buildroot}}/opt/branespace-hook-test/version\n"
            + scripts
            + "%files\n/opt/branespace-hook-test\n"
        )
        self.run_command("rpmbuild", "-bb", "--define", f"_topdir {root}", str(spec))
        packages = list((root / "RPMS").rglob("*.rpm"))
        self.assertEqual(len(packages), 1)
        return packages[0]

    def exercise(self, from_repository):
        # Keep failed experiment files in the disposable container for inspection.
        self.workspace = Path(tempfile.mkdtemp(prefix="brane-dnf-hook-", dir="/var/tmp"))
        self.log = self.workspace / "native.log"
        self.log.touch()
        print(f"Disposable DNF experiment: {self.workspace}", flush=True)
        installed = Path("/opt/branespace-hook-test/version")
        self.assertFalse(installed.parent.exists())
        self.run_command("rpm", "-q", "branespace-hook-test", success=False)
        before, after = self.build("1"), self.build("2")
        binary, config = self.workspace / "bin", self.workspace / "conf"
        binary.mkdir()
        config.mkdir()
        flags = shlex.split(self.run_command("pkg-config", "--cflags", "--libs", "libdnf5"))
        self.run_command(
            "g++",
            "-std=c++20",
            "-shared",
            "-fPIC",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-DFIXTURE_ROOT={json.dumps(str(self.workspace))}",
            str(Path(__file__).with_name("dnf_inspection.cpp")),
            "-o",
            str(binary / "brane_fixture.so"),
            *flags,
        )
        (config / "brane_fixture.conf").write_text("[main]\nname=brane_fixture\nenabled=yes\n")
        dnf = ("dnf5", "-y", "--setopt=localpkg_gpgcheck=0")
        self.run_command(*dnf, "--disable-repo=*", "install", str(before))
        self.assertEqual(installed.read_text(), "1")

        def cleanup():
            if not installed.exists():
                return
            version = installed.read_text()
            self.assertIn(version, {"1", "2"})
            (self.workspace / "removal-prepared").touch()
            self.run_command("rpm", "-e", f"branespace-hook-test-{version}-1.noarch")

        self.addCleanup(cleanup)
        hooked = (*dnf, f"--setopt=pluginpath={binary}", f"--setopt=pluginconfpath={config}")
        candidate = str(after)
        if from_repository:
            hooked = (*hooked, *self.repository(after))
            candidate = "branespace-hook-test-2-1.noarch"
        else:
            hooked = (*hooked, "--disable-repo=*")
        reject = self.workspace / "reject"
        reject.touch()
        self.run_command(*hooked, "install", candidate, success=False)
        observed = (self.workspace / "observed").read_text().splitlines()
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[0], "1")
        if from_repository:
            self.assertTrue(Path(observed[1]).is_relative_to(self.workspace / "cache"))
            self.assertNotEqual(Path(observed[1]), after)
        else:
            self.assertEqual(observed[1], str(after))
        self.assertEqual(
            hashlib.sha256((self.workspace / "candidate-copy").read_bytes()).hexdigest(),
            hashlib.sha256(after.read_bytes()).hexdigest(),
        )
        self.assertEqual(installed.read_text(), "1")
        self.assertFalse((self.workspace / "pre-ran").exists())
        self.assertFalse((self.workspace / "after").exists())
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", "branespace-hook-test"), "1"
        )
        reject.unlink()
        self.run_command(*hooked, "install", candidate)
        self.assertEqual(installed.read_text(), "2")
        self.assertTrue((self.workspace / "pre-ran").exists())
        self.assertEqual((self.workspace / "after").read_text(), "2")
        reject.touch()
        self.run_command(*hooked, "remove", "branespace-hook-test", success=False)
        self.assertEqual((self.workspace / "observed").read_text(), "2\n")
        self.assertFalse((self.workspace / "preun-ran").exists())
        self.assertEqual(installed.read_text(), "2")
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", "branespace-hook-test"), "2"
        )
        reject.unlink()
        self.run_command(*hooked, "remove", "branespace-hook-test")
        self.assertTrue((self.workspace / "preun-ran").exists())
        self.assertFalse(installed.parent.exists())
        self.assertEqual((self.workspace / "after").read_text(), "absent")
        self.run_command("rpm", "-q", "branespace-hook-test", success=False)

    def test_local_candidate_and_removal_are_rejected_before_file_mutation(self):
        self.exercise(False)

    def test_downloaded_candidate_uses_native_path_before_file_mutation(self):
        self.exercise(True)


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("dnf5", "rpmbuild", "g++"))
    and Path("/usr/include/libdnf5/plugin/iplugin.hpp").exists(),
    "explicit disposable two-account DNF5 fixture only",
)
class DnfTransactionTests(native_update.PackageTransactionFixture):
    """DNF actually replaces files while the real native coordinator holds owners.

    These locally built RPMs are unsigned fixtures. Candidate staging, release
    authentication and systemd readback stay explicit fixture inputs; this is
    lifecycle integration evidence, not installation or repository qualification.
    """

    run_command = DnfCandidateTests.run_command

    def package(self, source, version):
        top = self.workspace / ("rpm-" + version)
        for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
            (top / directory).mkdir(parents=True)
        scripts = ""
        if version == "2":
            scripts = (
                "%pre -p /bin/sh\n"
                f"test -f '{self.pending}' || exit 1\n"
                f"touch '{self.workspace}/pre-under-hold'\n"
                f"test ! -f '{self.workspace}/reject-rpm' || exit 1\n"
            )
        spec = top / "SPECS/fixture.spec"
        spec.write_text(
            "%global debug_package %{nil}\n%global __os_install_post %{nil}\n"
            "%global _build_id_links none\n"
            "Name: branespace-hook-test\n"
            f"Version: {version}\n"
            "Release: 1\nSummary: Disposable native update fixture\n"
            "License: AGPL-3.0-only\nAutoReqProv: no\n"
            "%description\nNative package lifecycle integration only.\n"
            "%install\n"
            f"mkdir -p '%{{buildroot}}{self.application.parent}'\n"
            f"cp -a '{source}' '%{{buildroot}}{self.application}'\n"
            + scripts
            + f"%files\n%defattr(-,root,root,-)\n{self.application}\n"
        )
        self.run_command("rpmbuild", "-bb", "--define", f"_topdir {top}", str(spec))
        packages = list((top / "RPMS").rglob("*.rpm"))
        self.assertEqual(len(packages), 1)
        return packages[0]

    def request(self):
        self.intent_for(owner="dnf")
        (self.workspace / "transaction-arguments").write_text(
            "\n".join(
                (
                    str(self.driver),
                    "--branespace-package-transaction",
                    str(self.application),
                    str(self.candidate),
                    "dnf",
                    self.intent.update_id,
                    self.intent.previous_sha256,
                    self.intent.candidate_sha256,
                )
            )
            + "\n"
        )

    def prepare_transaction(self):
        self.workspace = Path(tempfile.mkdtemp(prefix="brane-dnf-transaction-", dir="/var/tmp"))
        self.log = self.workspace / "native.log"
        self.log.touch()
        print(f"Disposable DNF transaction: {self.workspace}", flush=True)
        self.run_command("rpm", "-q", "branespace-hook-test", success=False)
        (self.application / "version").write_text("1")
        (self.candidate / "version").write_text("2")
        before, after = self.package(self.application, "1"), self.package(self.candidate, "2")
        binary, config = self.workspace / "bin", self.workspace / "conf"
        binary.mkdir()
        config.mkdir()
        flags = shlex.split(self.run_command("pkg-config", "--cflags", "--libs", "libdnf5"))
        self.run_command(
            "g++",
            "-std=c++20",
            "-shared",
            "-fPIC",
            "-Wall",
            "-Wextra",
            "-Werror",
            f"-DFIXTURE_ROOT={json.dumps(str(self.workspace))}",
            str(Path(__file__).with_name("dnf_inspection.cpp")),
            "-o",
            str(binary / "brane_fixture.so"),
            *flags,
        )
        (config / "brane_fixture.conf").write_text("[main]\nname=brane_fixture\nenabled=yes\n")
        (self.workspace / "installed-application").write_text(str(self.application) + "\n")
        dnf = ("dnf5", "-y", "--disable-repo=*", "--setopt=localpkg_gpgcheck=0")
        self.run_command(*dnf, "install", str(before))
        # Removal below is test cleanup of the exact inert package, not the
        # as-yet unfinished consumer-retiring uninstall path.
        self.addCleanup(self.run_command, "rpm", "-e", "--noscripts", "branespace-hook-test")
        hooked = (*dnf, f"--setopt=pluginpath={binary}", f"--setopt=pluginconfpath={config}")
        return hooked, after

    def test_dnf_postpones_busy_owner_then_completes_both_accounts(self):
        hooked, after = self.prepare_transaction()
        self.probe("starting", uid=65534)
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "pre-under-hold").exists())
        self.assertEqual((self.workspace / "native-phases").read_text(), "0 -1\n")
        self.assertEqual((self.journal / "state").read_text(), "inspecting\n")
        self.probe("verify:" + self.intent.update_id + ":cancelled", uid=10001)

        self.probe("stopped", uid=65534)
        self.request()
        self.run_command(*hooked, "install", str(after))
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertTrue((self.workspace / "pre-under-hold").is_file())
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.journal / "state").read_text(), "completed\n")
        self.assertEqual((self.workspace / "after").read_text(), "2")
        self.assertEqual(
            (self.workspace / "native-phases").read_text(), "0 -1\n1 1\n1 2\n1 3\n1 4\n1 5\n"
        )
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", "branespace-hook-test"), "2"
        )
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":completed", uid=uid)

    def test_rpm_failure_after_preparation_retains_the_native_and_private_holds(self):
        hooked, after = self.prepare_transaction()
        (self.workspace / "reject-rpm").touch()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        self.assertTrue((self.workspace / "pre-under-hold").is_file())
        self.assertTrue(self.pending.is_file())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertIn((self.journal / "state").read_text(), {"held\n", "admitting\n"})
        self.assertNotIn("1 5", (self.workspace / "native-phases").read_text())
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", "branespace-hook-test"), "1"
        )
        for uid in (10001, 65534):
            self.probe("verify:" + self.intent.update_id + ":stopped", uid=uid)
        refused = subprocess.run(
            [str(self.application / "bin/branespace"), "--version"],
            env={"PATH": "/usr/bin:/bin"},
            capture_output=True,
            timeout=5,
            preexec_fn=self.as_user(10001),
        )
        self.assertEqual(refused.returncode, 126)
        self.assertEqual(refused.stdout, b"")
        self.assertIn(b"update", refused.stderr.lower())
