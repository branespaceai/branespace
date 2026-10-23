"""Disposable libdnf5 candidate and native-update integration checks.

The native hook is loaded only by these explicit commands, from a temporary path.
Packages are disposable fixtures, unsigned or signed with disposable local keys.
Runtime authentication remains separate; no installed distribution hook is claimed.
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

from ..package_lifecycle import test_package_update as native_update


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("dnf5", "rpmbuild", "g++", "createrepo_c"))
    and Path("/usr/include/libdnf5/plugin/iplugin.hpp").exists(),
    "explicit disposable native DNF5 fixture only",
)
class DnfCandidateTests(unittest.TestCase):
    command_timeout_seconds = 30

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

    def run_command(self, *arguments, success=True, environment=None):
        result = subprocess.run(
            arguments,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", **(environment or {})},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=self.command_timeout_seconds,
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

    command_timeout_seconds = DnfCandidateTests.command_timeout_seconds
    run_command = DnfCandidateTests.run_command
    repository = DnfCandidateTests.repository
    package_name = "branespace-hook-test"
    package_versions = {"1": "1", "2": "2"}
    stage_package = False
    local_signature_check = "0"

    def package(self, source, version):
        top = self.workspace / ("rpm-" + version)
        for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
            (top / directory).mkdir(parents=True)
        scripts = ""
        integration_install = integration_files = ""
        if getattr(self, "installed_plugin", None):
            configuration = self.workspace / f"{self.package_name}.conf"
            configuration.write_text(f"[main]\nname={self.package_name}\nenabled=yes\n")
            integration_install = (
                f"install -D -m 644 '{self.installed_plugin}' "
                f"'%{{buildroot}}/usr/lib64/libdnf5/plugins/{self.package_name}.so'\n"
                f"install -D -m 644 '{configuration}' "
                f"'%{{buildroot}}/etc/dnf/libdnf5-plugins/{self.package_name}.conf'\n"
            )
            integration_files = (
                f"/usr/lib64/libdnf5/plugins/{self.package_name}.so\n"
                f"/etc/dnf/libdnf5-plugins/{self.package_name}.conf\n"
            )
        if version == "2":
            scripts = (
                "%pre -p /bin/sh\n"
                f"test -f '{self.pending}' || exit 1\n"
                f"touch '{self.workspace}/pre-under-hold'\n"
                f"test ! -f '{self.workspace}/reject-rpm' || exit 1\n"
            )
            if getattr(self, "installed_plugin", None):
                from tools.web_shell.delivery.linux_package import rpm_postinstall

                scripts += (
                    "%post -p /bin/sh\n"
                    f"if test -f '{self.workspace}/tamper-integration'; then\n"
                    f"  printf changed > /etc/dnf/libdnf5-plugins/{self.package_name}.conf\n"
                    "fi\n" + rpm_postinstall(self.package_coordinates)
                )
        spec = top / "SPECS/fixture.spec"
        spec.write_text(
            "%global debug_package %{nil}\n%global __os_install_post %{nil}\n"
            "%global _build_id_links none\n"
            f"Name: {self.package_name}\n"
            f"Version: {self.package_versions[version]}\n"
            "Release: 1\nSummary: Disposable native update fixture\n"
            "License: AGPL-3.0-only\nAutoReqProv: no\n"
            "%description\nNative package lifecycle integration only.\n"
            "%install\n"
            f"mkdir -p '%{{buildroot}}{self.application.parent}'\n"
            f"cp -a '{source}' '%{{buildroot}}{self.application}'\n"
            + integration_install
            + scripts
            + getattr(self, "extra_package_scripts", "")
            + f"%files\n%defattr(-,root,root,-)\n{self.application}\n"
            + integration_files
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
        self.workspace.chmod(0o755)
        print(f"Disposable DNF transaction: {self.workspace}", flush=True)
        self.run_command("rpm", "-q", self.package_name, success=False)
        (self.application / "version").write_text("1")
        (self.candidate / "version").write_text("2")
        before, after = self.package(self.application, "1"), self.package(self.candidate, "2")
        if getattr(self, "installed_plugin", None):
            dnf = ("dnf5", "-y", "--setopt=localpkg_gpgcheck=1")
            self.run_command(*dnf, "--disable-repo=*", "install", str(before))

            def remove_remaining_package():
                found = subprocess.run(
                    ["rpm", "-q", self.package_name], capture_output=True, timeout=10
                )
                if found.returncode == 0:
                    self.run_command("rpm", "-e", "--noscripts", self.package_name)

            self.addCleanup(remove_remaining_package)
            return (
                *dnf,
                *self.repository(after),
            ), f"{self.package_name}-{self.package_versions['2']}-1.{os.uname().machine}"
        binary, config = self.workspace / "bin", self.workspace / "conf"
        binary.mkdir()
        config.mkdir()
        flags = shlex.split(self.run_command("pkg-config", "--cflags", "--libs", "libdnf5"))
        staging = []
        if self.stage_package:
            source = Path(__file__).resolve().parents[3]
            object_file = self.workspace / "fingerprint.o"
            self.run_command(
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fPIC",
                "-c",
                str(source / "tools/web_shell/linux/fingerprint.c"),
                "-o",
                str(object_file),
            )
            staging = [
                "-DBRANE_STAGE_RPM",
                str(source / "tools/web_shell/package_linux/rpm_stage.cpp"),
                str(object_file),
            ]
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
            *staging,
            "-o",
            str(binary / "brane_fixture.so"),
            *flags,
        )
        (config / "brane_fixture.conf").write_text("[main]\nname=brane_fixture\nenabled=yes\n")
        (self.workspace / "installed-application").write_text(str(self.application) + "\n")
        (self.workspace / "package-name").write_text(self.package_name + "\n")
        dnf = ("dnf5", "-y", "--setopt=localpkg_gpgcheck=" + self.local_signature_check)
        self.run_command(*dnf, "--disable-repo=*", "install", str(before))
        # Removal below is test cleanup of the exact inert package, not the
        # as-yet unfinished consumer-retiring uninstall path.
        self.addCleanup(self.run_command, "rpm", "-e", "--noscripts", self.package_name)
        hooked = (*dnf, f"--setopt=pluginpath={binary}", f"--setopt=pluginconfpath={config}")
        if self.stage_package:
            hooked = (*hooked, *self.repository(after))
            return (
                hooked,
                f"{self.package_name}-{self.package_versions['2']}-1.{os.uname().machine}",
            )
        hooked = (*hooked, "--disable-repo=*")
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
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", self.package_name), "2"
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
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", self.package_name), "1"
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


class DnfStagedTransactionTests(DnfTransactionTests):
    """Same DNF scenarios, with native staging from DNF's exact selected RPM."""

    package_name = "branespace-rd"
    stage_package = True

    def application_location(self):
        return Path("/opt") / self.package_name

    def setUp(self):
        self.assertTrue(Path("/.dockerenv").exists(), "Disposable container only")
        self.assertFalse(self.application_location().exists())
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.*")))

        def remove_fixture():
            paths = [self.application_location(), *Path("/opt").glob(".branespace-rd.*")]
            for path in paths:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)

        self.addCleanup(remove_fixture)
        super().setUp()

    def tearDown(self):
        staged = self.workspace / "staged-application" if hasattr(self, "workspace") else None
        if staged and staged.exists():
            candidate = Path(staged.read_text().strip())
            self.assertNotEqual(candidate, self.candidate)
            self.assertTrue(candidate.is_relative_to(self.workspace))
            self.assertTrue((candidate.parent / "package.rpm").is_file())
        super().tearDown()


@unittest.skipUnless(shutil.which("gpg"), "disposable OpenPGP fixture tooling required")
class DnfSignedTransactionTests(DnfStagedTransactionTests):
    """Native DNF verifies both signatures before staged owner coordination."""

    local_signature_check = "1"

    def package(self, source, version):
        package = super().package(source, version)
        shutil.copyfile(package, package.with_suffix(".unsigned"))
        if not hasattr(self, "signing_home"):
            self.signing_home = self.workspace / "disposable-signing-key"
            self.signing_home.mkdir(mode=0o700)
            self.gpg(
                "--pinentry-mode",
                "loopback",
                "--passphrase",
                "",
                "--quick-generate-key",
                "Branespace disposable DNF fixture",
                "rsa2048",
                "sign",
                "1d",
            )
            self.addCleanup(
                self.run_command, "gpgconf", "--homedir", str(self.signing_home), "--kill", "all"
            )
            keys = self.gpg("--with-colons", "--fingerprint", "--list-keys")
            self.fingerprint = next(
                line.split(":")[9] for line in keys.splitlines() if line.startswith("fpr:")
            )
            self.public_key = self.workspace / "disposable-key.asc"
            self.gpg("--armor", "--output", str(self.public_key), "--export", self.fingerprint)
            self.run_command("rpm", "--import", str(self.public_key))
            # The minimal Fedora image has librpmsign but no rpmsign executable.
            # Exercise the same native signing API with this fixture-only driver.
            driver = self.workspace / "sign-fixture.c"
            driver.write_text(
                "#include <rpm/rpmlib.h>\n#include <rpm/rpmmacro.h>\n#include <rpm/rpmsign.h>\n"
                "int main(int argc,char **argv) {\n"
                " if(argc!=4 || rpmReadConfigFiles(0,0)) return 2;\n"
                ' rpmPushMacro(0,"_openpgp_sign",0,"gpg",RMIL_CMDLINE);\n'
                ' rpmPushMacro(0,"_openpgp_sign_id",0,argv[2],RMIL_CMDLINE);\n'
                ' rpmPushMacro(0,"_gpg_path",0,argv[3],RMIL_CMDLINE);\n'
                ' rpmPushMacro(0,"_gpg_digest_algo",0,"sha256",RMIL_CMDLINE);\n'
                " struct rpmSignArgs args={0};\n"
                " return rpmPkgSign(argv[1],&args) != 0;\n}\n"
            )
            self.signer = self.workspace / "sign-fixture"
            self.run_command(
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(driver),
                "-lrpmsign",
                "-lrpm",
                "-lrpmio",
                "-o",
                str(self.signer),
            )
        self.run_command(str(self.signer), str(package), self.fingerprint, str(self.signing_home))
        return package

    def gpg(self, *arguments):
        return self.run_command("gpg", "--homedir", str(self.signing_home), "--batch", *arguments)

    def sign_catalog(self):
        self.gpg(
            "--yes",
            "--armor",
            "--local-user",
            self.fingerprint,
            "--detach-sign",
            str(self.workspace / "repository/repodata/repomd.xml"),
        )

    def repository(self, candidate):
        self.repository_package = self.workspace / "repository" / candidate.name
        self.unsigned_package = candidate.with_suffix(".unsigned")
        options = super().repository(candidate)
        self.sign_catalog()
        return (
            *(
                value
                for value in options
                if ".gpgcheck=" not in value and ".repo_gpgcheck=" not in value
            ),
            "--refresh",
            "--setopt=brane-hook-fixture.gpgcheck=1",
            "--setopt=brane-hook-fixture.repo_gpgcheck=1",
            "--setopt=brane-hook-fixture.skip_if_unavailable=0",
            "--setopt=brane-hook-fixture.gpgkey=" + self.public_key.as_uri(),
        )

    def assert_rejected_before_contact(self, hooked, after, reason):
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertIn(reason, self.log.read_text())
        for name in ("observed", "native-phases", "staged-application", "pre-under-hold"):
            self.assertFalse((self.workspace / name).exists(), name)
        self.assertFalse(self.pending.exists())

    def test_unsigned_repository_is_refused_before_owner_contact(self):
        hooked, after = self.prepare_transaction()
        (self.workspace / "repository/repodata/repomd.xml.asc").unlink()
        self.assert_rejected_before_contact(hooked, after, "GPG signature is not available")

    def test_signed_repository_cannot_admit_an_unsigned_package(self):
        hooked, after = self.prepare_transaction()
        shutil.copyfile(self.unsigned_package, self.repository_package)
        # Do not reuse size/mtime metadata: signing can change bytes without
        # changing their size or timestamp, especially within one fixture second.
        self.run_command("createrepo_c", str(self.workspace / "repository"))
        self.sign_catalog()
        self.assert_rejected_before_contact(hooked, after, "not signed")


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("rpmbuild", "g++", "cc"))
    and Path("/usr/include/rpm/rpmarchive.h").exists(),
    "explicit disposable native RPM staging fixture only",
)
class RpmStageTests(unittest.TestCase):
    command_timeout_seconds = DnfCandidateTests.command_timeout_seconds
    run_command = DnfCandidateTests.run_command

    @classmethod
    def setUpClass(cls):
        cls.build = Path(tempfile.mkdtemp(prefix="brane-rpm-stage-build-", dir="/var/tmp"))
        cls.source = Path(__file__).resolve().parents[3]
        cls.probe = cls.build / "stage-probe"
        driver = cls.build / "probe.cpp"
        driver.write_text(
            '#include "tools/web_shell/package_linux/rpm_stage.hpp"\n'
            "#include <rpm/rpmlib.h>\n#include <iostream>\n"
            "int main(int argc,char **argv) {\n"
            " if(argc!=6) return 2;\n"
            " try {\n"
            "  if(rpmReadConfigFiles(nullptr,nullptr)) return 3;\n"
            "  branespace::package_linux::RpmStageRequest request{\n"
            '   argv[1],argv[2],argv[3],"branespace-rd",argv[4],"1",argv[5],0};\n'
            "  auto result=branespace::package_linux::stage_rpm(request);\n"
            '  std::cout << result.application_sha256 << "\\n"; return 0;\n'
            ' } catch(const std::exception &error) { std::cerr << error.what() << "\\n"; return 75; }\n'
            "}\n"
        )
        commands = (
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(cls.source / "tools/web_shell/linux/fingerprint.c"),
                "-o",
                str(cls.build / "fingerprint.o"),
            ],
            [
                "g++",
                "-std=c++20",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-I",
                str(cls.source),
                str(driver),
                str(cls.source / "tools/web_shell/package_linux/rpm_stage.cpp"),
                str(cls.build / "fingerprint.o"),
                "-lrpm",
                "-lrpmio",
                "-o",
                str(cls.probe),
            ],
        )
        for command in commands:
            result = subprocess.run(command, capture_output=True, timeout=30)
            with (cls.build / "build.log").open("ab") as stream:
                stream.write(result.stdout + result.stderr)
            if result.returncode:
                raise AssertionError((result.stdout + result.stderr).decode())

    def setUp(self):
        self.workspace = Path(tempfile.mkdtemp(prefix="brane-rpm-stage-", dir="/var/tmp"))
        self.workspace.chmod(0o755)
        self.log = self.workspace / "native.log"
        self.log.touch()
        self.marker = self.workspace / "script-executed"
        self.assertFalse(Path("/opt/branespace-rd").exists())

    def package(self, *, defect="", compression="gzdio"):
        top = self.workspace / "rpm"
        for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
            (top / directory).mkdir(parents=True)
        payload = top / "SOURCES/payload"
        (payload / "bin").mkdir(parents=True)
        for name in ("branespace", "branespace-desktop"):
            (payload / "bin" / name).write_text("inert native fixture: " + name)
            (payload / "bin" / name).chmod(0o755)
        (payload / "empty").write_bytes(b"")
        (payload / "data").write_bytes(b"streamed content\n" * 100000)
        (payload / "data-link").symlink_to("data" if defect != "escape" else "../outside")
        if defect == "hardlink":
            os.link(payload / "data", payload / "hardlink")
        if defect == "setuid":
            (payload / "bin/branespace").chmod(0o4755)
        extra = ""
        integration_files = ""
        if defect.startswith("integration-"):
            plugin = "/usr/lib64/libdnf5/plugins/branespace-rd.so"
            configuration = "/etc/dnf/libdnf5-plugins/branespace-rd.conf"
            extra = (
                f"mkdir -p %{{buildroot}}{Path(plugin).parent}\n"
                f"printf inert-library > %{{buildroot}}{plugin}\n"
            )
            integration_files = plugin + "\n"
            if defect != "integration-incomplete":
                config = top / "SOURCES/hook.conf"
                config.write_text(
                    "[main]\nname=branespace-rd\nenabled=yes\n"
                    if defect == "integration-valid"
                    else "[main]\nenabled=no\n"
                )
                extra += f"install -D -m 644 '{config}' %{{buildroot}}{configuration}\n"
                integration_files += configuration + "\n"
        if defect == "outside":
            extra = (
                "mkdir -p %{buildroot}/etc\nprintf bad > %{buildroot}/etc/brane-staging-outside\n"
            )
        spec = top / "SPECS/fixture.spec"
        spec.write_text(
            "%global debug_package %{nil}\n%global __os_install_post %{nil}\n"
            "%global _build_id_links none\n"
            f"%global _binary_payload w1.{compression}\n"
            "Name: branespace-rd\nVersion: 1\nRelease: 1\nSummary: Native staging fixture\n"
            "License: AGPL-3.0-only\nAutoReqProv: no\n"
            "%description\nInert RPM bytes; never installed.\n"
            "%install\nmkdir -p %{buildroot}/opt %{buildroot}/usr/bin %{buildroot}/usr/share/applications\n"
            f"cp -a '{payload}' %{{buildroot}}/opt/branespace-rd\n"
            "ln -s /opt/branespace-rd/bin/branespace %{buildroot}/usr/bin/branespace-rd\n"
            "printf desktop > %{buildroot}/usr/share/applications/branespace-rd.desktop\n"
            + extra
            + f"%pre\ntouch '{self.marker}'\n%post\ntouch '{self.marker}'\n"
            "%files\n%defattr(-,root,root,-)\n/opt/branespace-rd\n/usr/bin/branespace-rd\n"
            "/usr/share/applications/branespace-rd.desktop\n"
            + ("/etc/brane-staging-outside\n" if defect == "outside" else "")
            + ("%doc /opt/branespace-rd/data\n" if defect == "documentation" else "")
            + integration_files
        )
        self.run_command("rpmbuild", "-bb", "--define", f"_topdir {top}", str(spec))
        packages = list((top / "RPMS").rglob("*.rpm"))
        self.assertEqual(len(packages), 1)
        return packages[0], payload

    def stage(self, package, *, expected=None, version="1", stage="stage", success=True, uid=None):
        digest = expected or hashlib.sha256(package.read_bytes()).hexdigest()
        probe = self.probe
        if uid is not None:
            probe = self.workspace / "public-probe"
            shutil.copyfile(self.probe, probe)
            probe.chmod(0o755)
        result = subprocess.run(
            [
                str(probe),
                str(package),
                str(self.workspace / stage),
                digest,
                version,
                os.uname().machine,
            ],
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            capture_output=True,
            timeout=15,
            preexec_fn=native_update.PackageTransactionFixture.as_user(uid)
            if uid is not None
            else None,
        )
        with self.log.open("ab") as stream:
            stream.write(result.stdout + result.stderr)
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        self.assertFalse(self.marker.exists())
        self.assertFalse(Path("/opt/branespace-rd").exists())
        return result

    def test_verified_payload_is_streamed_without_installation_or_scripts(self):
        from branespace.app.runtime.desktop import bundles

        package, payload = self.package()
        result = self.stage(package)
        staged = self.workspace / "stage/application"
        self.assertEqual(result.stdout.decode().strip(), bundles.fingerprint(payload))
        self.assertEqual(bundles.fingerprint(staged), bundles.fingerprint(payload))
        self.assertEqual((staged / "data").read_bytes(), (payload / "data").read_bytes())
        self.assertEqual(os.readlink(staged / "data-link"), "data")
        self.assertEqual((self.workspace / "stage/package.rpm").stat().st_mode & 0o777, 0o400)
        self.assertEqual((self.workspace / "stage").stat().st_mode & 0o777, 0o755)
        self.stage(package, success=False)

    def test_wrong_bytes_and_identity_are_rejected_before_extraction(self):
        package, _ = self.package()
        self.stage(package, expected="0" * 64, stage="wrong-bytes", success=False)
        self.stage(package, version="2", stage="wrong-version", success=False)
        for name in ("wrong-bytes", "wrong-version"):
            self.assertFalse((self.workspace / name / "application").exists())
            self.assertEqual((self.workspace / name).stat().st_mode & 0o777, 0o700)

    def test_xz_and_zstd_payloads_preserve_the_exact_application(self):
        from branespace.app.runtime.desktop import bundles

        original = self.workspace
        try:
            for compression in ("xzdio", "zstdio"):
                with self.subTest(compression=compression):
                    self.workspace = original / compression
                    self.workspace.mkdir(mode=0o755)
                    package, payload = self.package(compression=compression)
                    result = self.stage(package)
                    self.assertEqual(result.stdout.decode().strip(), bundles.fingerprint(payload))
        finally:
            self.workspace = original

    def test_corrupt_or_truncated_payload_is_never_published(self):
        package, _ = self.package()
        raw = package.read_bytes()
        for name, content in (
            ("truncated", raw[:-32]),
            ("corrupt", raw[:-64] + bytes([raw[-64] ^ 0xFF]) + raw[-63:]),
        ):
            with self.subTest(defect=name):
                damaged = self.workspace / (name + ".rpm")
                damaged.write_bytes(content)
                # Even an exact caller digest cannot replace RPM's independent
                # header/payload validation of these malformed package bytes.
                self.stage(damaged, stage=name, success=False)
                self.assertEqual((self.workspace / name).stat().st_mode & 0o777, 0o700)

    def test_unsafe_or_inaccessible_staging_ancestry_is_rejected(self):
        package, _ = self.package()
        for name, mode in (("mutable", 0o777), ("private", 0o700)):
            parent = self.workspace / name
            parent.mkdir()
            parent.chmod(mode)
            self.stage(package, stage=name + "/stage", success=False)
            self.assertFalse((parent / "stage").exists())
        (self.workspace / "alias").symlink_to(self.workspace, target_is_directory=True)
        self.stage(package, stage="alias/stage", success=False)
        self.assertFalse((self.workspace / "stage").exists())

    def test_unrelated_installation_paths_are_rejected(self):
        package, _ = self.package(defect="outside")
        self.stage(package, success=False)
        self.assertFalse((self.workspace / "stage/application").exists())
        self.assertFalse(Path("/etc/brane-staging-outside").exists())

    def test_escaping_links_are_rejected_before_extraction(self):
        package, _ = self.package(defect="escape")
        self.stage(package, success=False)
        self.assertFalse((self.workspace / "stage/application").exists())

    def test_hardlinked_payloads_are_rejected(self):
        package, _ = self.package(defect="hardlink")
        self.stage(package, success=False)

    def test_privileged_payload_modes_are_rejected(self):
        package, _ = self.package(defect="setuid")
        self.stage(package, success=False)

    def test_optional_documentation_payload_is_rejected(self):
        package, _ = self.package(defect="documentation")
        result = self.stage(package, success=False)
        self.assertIn(b"not an immutable bounded payload", result.stderr)

    def test_dnf_integration_requires_both_fixed_files_and_the_enabled_configuration(self):
        original = self.workspace
        try:
            for defect in ("integration-valid", "integration-incomplete", "integration-changed"):
                with self.subTest(defect=defect):
                    self.workspace = original / defect
                    self.workspace.mkdir(mode=0o755)
                    package, _ = self.package(defect=defect)
                    result = self.stage(package, success=defect == "integration-valid")
                    if defect == "integration-valid":
                        self.assertEqual(
                            (self.workspace / "stage/dnf-plugin").read_bytes(), b"inert-library"
                        )
                    else:
                        self.assertIn(b"Package DNF", result.stderr)
                        self.assertEqual((self.workspace / "stage").stat().st_mode & 0o777, 0o700)
        finally:
            self.workspace = original

    def test_ordinary_accounts_cannot_stage_a_shared_package(self):
        package, _ = self.package()
        result = self.stage(package, success=False, uid=10001)
        self.assertIn(b"requires its native installation owner", result.stderr)
        self.assertFalse((self.workspace / "stage").exists())
