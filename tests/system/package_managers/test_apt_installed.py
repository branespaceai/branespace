"""Package-owned native APT hooks with two real ordinary-user SQLite stores.

Only release admission and loaded systemd state remain fixture substitutions.
The actual installed configuration selects the hook, transaction and candidate.
"""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

from tools.web_shell.delivery.linux_coordinates import RND_COORDINATES
from tools.web_shell.delivery.linux_package import deb_postinst
from tools.web_shell.package_apt import build as apt_build

from ..package_lifecycle import test_package_update as native_update


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and all(shutil.which(name) for name in ("gpg", "apt-get", "dpkg-deb")),
    "explicit disposable native APT integration fixture only",
)
class AptInstalledTransactionTests(native_update.PackageTransactionFixture):
    package_coordinates = RND_COORDINATES
    package_versions = {"1": "1", "2": "2"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        workspace = cls.binary.parents[2] / "apt-integration"
        workspace.mkdir(mode=0o700)
        cls.installed_hook = workspace / cls.package_coordinates.apt_hook.name
        try:
            apt_build.build_hook(
                cls.installed_hook, workspace=workspace, package_name=cls.package_coordinates.name
            )
        except Exception:
            # Retain useful bounded compiler output in the disposable runner log.
            for log in sorted(workspace.glob("*.log")):
                print(log.read_text()[-12000:], flush=True)
            raise
        cls.signing = workspace / "disposable-key"
        cls.signing.mkdir(mode=0o700)
        cls.gpg = [
            "gpg",
            "--homedir",
            str(cls.signing),
            "--batch",
            "--pinentry-mode",
            "loopback",
            "--passphrase",
            "",
        ]
        subprocess.run(
            [
                *cls.gpg,
                "--quick-generate-key",
                "Brane APT fixture <fixture@example.invalid>",
                "ed25519",
                "sign",
                "1d",
            ],
            check=True,
            capture_output=True,
            timeout=20,
        )
        cls.addClassCleanup(
            subprocess.run,
            ["gpgconf", "--homedir", str(cls.signing), "--kill", "gpg-agent"],
            capture_output=True,
            timeout=10,
        )
        listing = subprocess.check_output(
            [*cls.gpg, "--with-colons", "--list-keys"], stderr=subprocess.DEVNULL, timeout=10
        )
        cls.fingerprint = next(
            line.split(b":")[9].decode()
            for line in listing.splitlines()
            if line.startswith(b"fpr:")
        )

    def application_location(self):
        return self.package_coordinates.target

    @property
    def candidates(self):
        return Path("/var/lib") / self.package_coordinates.name / "package-candidates"

    def setUp(self):
        self.assertTrue(Path("/.dockerenv").exists())
        self.assertFalse(self.application_location().exists())
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.*")))
        self.assertFalse(apt_build.HOOK.exists())
        self.assertFalse(apt_build.CONFIGURATION.exists())

        def remove_fixture():
            for path in [
                self.application_location(),
                *Path("/opt").glob(".branespace-rd.*"),
                apt_build.HOOK,
                apt_build.CONFIGURATION,
                Path("/var/lib/branespace-rd"),
                Path("/run/branespace-rd-apt-retirement"),
                Path("/usr/libexec/branespace-rd-apt-retirement"),
            ]:
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink(missing_ok=True)

        self.addCleanup(remove_fixture)
        super().setUp()
        self.workspace = self.root / "apt"
        self.workspace.mkdir(mode=0o755)
        self.log = self.workspace / "native.log"
        self.log.touch()
        self.arch = (
            subprocess.check_output(["dpkg", "--print-architecture"], timeout=10).decode().strip()
        )
        self.sources = self.workspace / "sources.list"
        self.sources.touch()
        (self.workspace / "sources.d").mkdir()
        (self.workspace / "lists").mkdir()
        (self.workspace / "cache").mkdir()
        self.config = self.workspace / "apt.conf"
        self.config.write_text(
            f'Dir::Etc::sourcelist "{self.sources}";\n'
            f'Dir::Etc::sourceparts "{self.workspace}/sources.d";\n'
            f'Dir::State::lists "{self.workspace}/lists";\n'
            f'Dir::Cache "{self.workspace}/cache";\n'
            'Dir::Cache::pkgcache "";\nDir::Cache::srcpkgcache "";\n'
            'Acquire::Languages "none";\nAPT::Update::Error-Mode "any";\n'
            "#clear DPkg::Options;\n"
        )
        self.apt = ("apt-get", "-c", str(self.config), "-y")
        (self.application / "version").write_text("1")
        (self.candidate / "version").write_text("2")

    def run_command(self, *arguments, success=True, environment=None):
        result = subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=90,
            env={
                "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
                "LC_ALL": "C",
                "DEBIAN_FRONTEND": "noninteractive",
                **(environment or {}),
            },
        )
        with self.log.open("ab") as stream:
            stream.write(result.stdout + result.stderr)
        self.assertEqual(result.returncode == 0, success, (result.stdout + result.stderr).decode())
        return result.stdout.decode()

    def package(self, source, version):
        identity = self.package_coordinates
        package_version = self.package_versions[version]
        payload = self.workspace / ("payload-" + version)
        control = payload / "DEBIAN"
        control.mkdir(parents=True)
        (control / "control").write_text(
            f"Package: {identity.name}\nVersion: {package_version}\nArchitecture: {self.arch}\n"
            f"X-Branespace-APT-Distribution: {apt_build.host_distribution()}\n"
            "Maintainer: Fixture <fixture@example.invalid>\nDescription: installed APT integration fixture\n"
        )
        (payload / "opt").mkdir()
        shutil.copytree(source, payload / identity.target.relative_to("/"))
        hook = payload / identity.apt_hook.relative_to("/")
        hook.parent.mkdir(parents=True)
        shutil.copyfile(self.installed_hook, hook)
        hook.chmod(0o755)
        config = payload / identity.apt_configuration.relative_to("/")
        config.parent.mkdir(parents=True)
        config.write_text(apt_build.configuration(identity.name))
        postinst = control / "postinst"
        postinst.write_text(
            (
                "#!/bin/sh\nset -eu\n"
                f"if test -f '{self.workspace}/tamper-integration'; then\n"
                f"  printf changed > '{identity.apt_configuration}'\n"
                "fi\n"
            )
            + deb_postinst(identity).removeprefix("#!/bin/sh\n")
        )
        postinst.chmod(0o755)
        if version == "2":
            preinst = control / "preinst"
            preinst.write_text(
                "#!/bin/sh\nset -eu\n"
                f"test -f '{self.pending}'\n"
                f"touch '{self.workspace}/under-hold'\n"
                f"test ! -f '{self.workspace}/reject-dpkg'\n"
                f"while test -f '{self.workspace}/pause'; do sleep 0.1; done\n"
            )
            preinst.chmod(0o755)
        for name, body in getattr(self, "extra_package_scripts", {}).items():
            script = control / name
            script.write_text(body)
            script.chmod(0o755)
        package = self.workspace / f"{identity.name}_{package_version}_{self.arch}.deb"
        self.run_command("dpkg-deb", "--build", "--root-owner-group", str(payload), str(package))
        return package

    def repository(self, package):
        repo = self.workspace / "repository"
        suite = repo / "dists/stable"
        index_name = f"main/binary-{self.arch}/Packages"
        index = suite / index_name
        index.parent.mkdir(parents=True)
        (repo / "pool").mkdir()
        published = repo / "pool" / package.name
        shutil.copyfile(package, published)
        index.write_text(
            f"Package: {self.package_coordinates.name}\n"
            f"Version: {self.package_versions['2']}\nArchitecture: {self.arch}\n"
            f"Filename: pool/{package.name}\nSize: {package.stat().st_size}\n"
            f"SHA256: {hashlib.sha256(package.read_bytes()).hexdigest()}\n"
            "Description: native package update fixture\n\n"
        )
        now = datetime.now(UTC)
        release = suite / "Release"
        release.write_text(
            "Origin: Brane disposable\nSuite: stable\nCodename: stable\n"
            f"Date: {format_datetime(now, usegmt=True)}\n"
            f"Valid-Until: {format_datetime(now + timedelta(days=1), usegmt=True)}\n"
            f"Architectures: {self.arch}\nComponents: main\nSHA256:\n"
            f" {hashlib.sha256(index.read_bytes()).hexdigest()} {index.stat().st_size} {index_name}\n"
        )
        key = self.workspace / "key.gpg"
        key.write_bytes(
            subprocess.check_output([*self.gpg, "--export", self.fingerprint], timeout=10)
        )
        key.chmod(0o444)
        subprocess.run(
            [
                *self.gpg,
                "--digest-algo",
                "SHA256",
                "--output",
                str(suite / "InRelease"),
                "--local-user",
                self.fingerprint,
                "--clearsign",
                str(release),
            ],
            check=True,
            capture_output=True,
            timeout=10,
        )
        self.sources.write_text(
            f"deb [arch={self.arch} signed-by={key},{self.fingerprint}] file:{repo} stable main\n"
        )
        self.run_command(*self.apt, "update")

    def prepare_transaction(self):
        before, after = self.package(self.application, "1"), self.package(self.candidate, "2")
        self.run_command(*self.apt, "install", str(before))
        self.addCleanup(self.run_command, "dpkg", "--purge", self.package_coordinates.name)
        self.repository(after)
        self.assertEqual(
            self.run_command("dpkg-query", "-S", str(self.package_coordinates.apt_hook)).strip(),
            f"{self.package_coordinates.name}: {self.package_coordinates.apt_hook}",
        )

    def request(self):
        self.before_candidates = (
            set(self.candidates.iterdir()) if self.candidates.exists() else set()
        )

    def new_attempt(self, *, prepared=True):
        paths = [
            path
            for path in self.candidates.iterdir()
            if (path / "application").is_dir()
            and path not in getattr(self, "before_candidates", set())
        ]
        self.assertEqual(len(paths), 1)
        stage = paths[0]
        self.assertEqual((stage / "control/BranespacePackageGuard").is_file(), prepared)
        return stage.name, Path("/opt/.branespace-rd.branespace-package-updates") / stage.name

    def test_native_desktop_update_waits_then_installs_the_exact_reviewed_package(self):
        record = self.candidate / "release/shell-compatibility.json"
        record.parent.mkdir(exist_ok=True)
        record.write_bytes(b'{"disposable_compatibility":"native-update"}\n')
        configuration = self.application / "distribution.json"
        configuration.write_bytes(b'{"disposable_distribution":"native-update"}\n')
        configuration.chmod(0o644)

        self.prepare_transaction()
        # This fixture's real repository becomes the container's native default;
        # the production command accepts no caller-selected configuration path.
        configuration_path = Path("/etc/apt/apt.conf.d/99branespace-disposable-update")
        self.assertFalse(configuration_path.exists())
        configuration_path.write_text(self.config.read_text())
        self.addCleanup(configuration_path.unlink)
        package = next((self.workspace / "repository/pool").glob("*.deb"))
        owner, version = "apt", self.package_versions["2"]
        arguments = [
            str(self.application / "bin/branespace"),
            "--branespace-reviewed-update",
            owner,
            version,
            hashlib.sha256(package.read_bytes()).hexdigest(),
            hashlib.sha256(record.read_bytes()).hexdigest(),
            hashlib.sha256(configuration.read_bytes()).hexdigest(),
            "1",
            "1",
            "v1",
        ]
        for position, value in ((2, "shell"), (3, "2;id"), (4, "bad"), (6, "0" * 64), (9, "v2")):
            invalid = arguments.copy()
            invalid[position] = value
            self.run_command(*invalid, success=False)
            self.assertFalse(self.pending.exists())
            self.assertEqual((self.application / "version").read_text(), "1")
        authentication = self.workspace / "repository/dists/stable/InRelease"
        retained_authentication = authentication.with_name(authentication.name + ".retained")
        authentication.rename(retained_authentication)
        try:
            self.run_command(*arguments, success=False)
            self.assertFalse(self.pending.exists())
            self.assertEqual((self.application / "version").read_text(), "1")
        finally:
            retained_authentication.rename(authentication)
        desktop = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(30)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(self.close, desktop)
        observed = Path(f"/proc/{desktop.pid}/stat").read_text()
        birth = observed[observed.rindex(")") + 2 :].split()[19]
        arguments[7:9] = [str(desktop.pid), birth]
        self.request()
        process = subprocess.Popen(
            arguments,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin", "LD_LIBRARY_PATH": "/unused"},
        )
        self.addCleanup(self.close, process)
        self.assertEqual(
            self.line(process), "Branespace update: waiting for the desktop window to close."
        )
        self.assertIsNone(process.poll())
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        desktop.terminate()
        desktop.communicate(timeout=5)
        stdout, stderr = process.communicate(timeout=30)
        with self.log.open("ab") as stream:
            stream.write(stdout + stderr)
        self.assertEqual(process.returncode, 0, (stdout + stderr).decode())
        self.assertIn(b"The selected Branespace release is installed.", stdout)
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_reviewed_update_rejects_changed_offer_before_owner_preparation(self):
        record = self.candidate / "release/shell-compatibility.json"
        record.parent.mkdir(exist_ok=True)
        record.write_bytes(b'{"disposable_compatibility":"reviewed"}\n')
        configuration = self.application / "distribution.json"
        configuration.write_bytes(b'{"disposable_distribution":"reviewed"}\n')
        configuration.chmod(0o644)
        self.prepare_transaction()
        package = next((self.workspace / "repository/pool").glob("*.deb"))
        selection = [
            "v1",
            "apt",
            self.package_coordinates.name,
            self.package_versions["2"],
            hashlib.sha256(package.read_bytes()).hexdigest(),
            hashlib.sha256(record.read_bytes()).hexdigest(),
            hashlib.sha256(configuration.read_bytes()).hexdigest(),
        ]
        before = {p.name: p.read_bytes() for p in self.registry.iterdir()}
        self.run_command(
            *self.apt,
            "remove",
            self.package_coordinates.name,
            success=False,
            environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(selection)},
        )
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.registry.iterdir()})
        self.assertIn("cannot remove the package", self.log.read_text())
        for index, replacement in (
            (0, "v2"),
            (1, "dnf"),
            (2, "other"),
            (3, "3"),
            (4, "0" * 64),
            (5, "0" * 64),
            (6, "0" * 64),
        ):
            changed = selection.copy()
            changed[index] = replacement
            with self.subTest(field=index):
                self.request()
                self.run_command(
                    *self.apt,
                    "install",
                    "branespace-rd=2",
                    success=False,
                    environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(changed)},
                )
                update_id, journal = self.new_attempt(prepared=False)
                staged = self.candidates / update_id / "application"
                self.assertTrue(
                    (staged / "release/shell-compatibility.json").is_file(),
                    sorted(str(p.relative_to(staged)) for p in staged.rglob("*")),
                )
                self.assertFalse(journal.exists())
                self.assertFalse(self.pending.exists())
                self.assertFalse((self.workspace / "under-hold").exists())
                self.assertEqual((self.application / "version").read_text(), "1")
        self.assertIn("package selection changed", self.log.read_text())
        self.request()
        self.run_command(
            *self.apt,
            "install",
            "branespace-rd=2",
            environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(selection)},
        )
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_installed_apt_hooks_complete_both_ordinary_accounts(self):
        self.prepare_transaction()
        self.run_command(*self.apt, "install", "branespace-rd=2")
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.assertTrue((self.workspace / "under-hold").exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_remove_retires_both_accounts_and_preserves_their_data(self):
        self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertFalse(apt_build.HOOK.exists())
        self.assertFalse(apt_build.CONFIGURATION.exists())
        self.assertEqual(list(self.registry.iterdir()), [])
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_removal_prepares_every_account_before_any_retirement(self):
        self.prepare_transaction()
        before = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.probe("starting", uid=65534)
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        self.assertEqual(before, {path.name: path.read_bytes() for path in self.registry.iterdir()})
        self.assertTrue(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.probe("stopped", uid=65534)
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())

    def test_failed_dpkg_removal_retries_only_the_exact_original_hold(self):
        rejected = self.workspace / "reject-removal"
        self.extra_package_scripts = {
            "prerm": "#!/bin/sh\nset -eu\n"
            f"test -f '{self.pending}'\n"
            f"touch '{self.workspace}/removal-under-hold'\n"
            f"test ! -f '{rejected}'\n"
        }
        self.prepare_transaction()
        self.addCleanup(rejected.unlink, missing_ok=True)
        rejected.touch()
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        self.assertTrue((self.workspace / "removal-under-hold").exists())
        original = self.pending.read_bytes()
        self.assertTrue(original.startswith(b"branespace.package_removal.v1\n"))
        self.assertTrue(self.application.exists())
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*")))
        rejected.unlink()
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        receipts = list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0].read_bytes(), original)
        self.assertEqual(receipts[0].stat().st_mode & 0o777, 0o444)

    def test_foreign_removal_callback_cannot_release_the_live_hold(self):
        pause = self.workspace / "pause-removal"
        self.extra_package_scripts = {
            "prerm": "#!/bin/sh\nset -eu\n"
            f"test -f '{self.pending}'\n"
            f"touch '{self.workspace}/removal-under-hold'\n"
            f"while test -f '{pause}'; do sleep 0.1; done\n"
        }
        self.prepare_transaction()
        pause.touch()
        callback = Path("/usr/libexec/branespace-rd-apt-retirement/post")
        with self.log.open("ab") as output:
            process = subprocess.Popen(
                [*self.apt, "remove", "branespace-rd"],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
            )
            self.addCleanup(self.close, process)
            try:
                deadline = time.monotonic() + 45
                while not (self.workspace / "removal-under-hold").exists():
                    self.assertIsNone(process.poll(), self.log.read_text())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                original = self.pending.read_bytes()
                self.assertEqual(callback.stat().st_mode & 0o777, 0o500)
                self.run_command(str(callback), "post-remove")
                self.assertEqual(self.pending.read_bytes(), original)
                self.assertTrue(self.application.exists())
            finally:
                pause.unlink(missing_ok=True)
            self.assertEqual(process.wait(timeout=45), 0, self.log.read_text())
        self.assertFalse(self.pending.exists())
        self.assertFalse(self.application.exists())
        self.assertFalse(callback.exists())

    def test_partial_private_retirement_prevents_dpkg_removal(self):
        self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        self.probe("retirement-reject-disable", uid=65534)
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        records = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.assertEqual(len(records), 1)
        self.assertTrue(next(iter(records.values())).endswith(b"\nretiring\n"))
        self.assertTrue(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        self.assertEqual(
            records, {path.name: path.read_bytes() for path in self.registry.iterdir()}
        )
        self.assertIn("Finish disabling background startup", self.log.read_text())

        self.probe("retirement-allow-disable", uid=65534)
        self.probe("retirement-finish", uid=65534)
        self.assertEqual(list(self.registry.iterdir()), [])
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_owner_finishes_removal_after_native_reload_was_unconfirmed(self):
        self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        self.probe("retirement-reject-reload", uid=65534)
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        self.assertTrue(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual(len(list(self.registry.iterdir())), 1)
        self.assertIn("Finish disabling background startup", self.log.read_text())
        self.probe("retirement-allow-reload", uid=65534)
        self.probe("retirement-finish", uid=65534)
        self.assertEqual(list(self.registry.iterdir()), [])
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_unsafe_retained_callback_is_refused_before_any_retirement(self):
        self.prepare_transaction()
        before = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        control = Path("/usr/libexec/branespace-rd-apt-retirement")
        control.mkdir(mode=0o700)
        callback = control / "post"
        source = self.workspace / "callback-target"
        source.write_bytes(b"unchanged target")
        for form in ("symlink", "writable"):
            with self.subTest(form=form):
                if form == "symlink":
                    callback.symlink_to(source)
                else:
                    callback.write_bytes(b"untrusted callback")
                    callback.chmod(0o777)
                self.run_command(*self.apt, "remove", "branespace-rd", success=False)
                self.assertEqual(
                    before, {path.name: path.read_bytes() for path in self.registry.iterdir()}
                )
                self.assertFalse(self.pending.exists())
                self.assertTrue(self.application.exists())
                self.assertEqual(source.read_bytes(), b"unchanged target")
                callback.unlink()
        self.run_command(*self.apt, "remove", "branespace-rd")
        self.assertFalse(self.application.exists())

    def test_unowned_application_files_prevent_a_removal_completion_claim(self):
        self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        unknown = self.application / "unowned-file"
        unknown.write_bytes(b"preserve this file")
        self.run_command(*self.apt, "remove", "branespace-rd", success=False)
        self.assertTrue(self.pending.exists())
        self.assertEqual(unknown.read_bytes(), b"preserve this file")
        self.assertFalse(list(Path("/opt").glob(".branespace-rd.branespace-update-completed-*")))
        self.assertIn("Removal is incomplete", self.log.read_text())
        self.assert_retained_removal_recovery(
            unknown,
            native_locks=("/var/lib/dpkg/lock-frontend", "/var/lib/dpkg/lock"),
            native_database="/var/lib/dpkg/status",
        )
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_healthy_reinstall_keeps_the_same_release_and_both_private_instances(self):
        self.prepare_transaction()
        self.run_command(*self.apt, "install", "branespace-rd=2")
        first_update, _ = self.new_attempt()
        self.request()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        update_id, journal = self.new_attempt()
        self.assertNotEqual(update_id, first_update)
        request = (journal / "request").read_bytes().splitlines()
        intent = json.loads(request[2])
        self.assertEqual(intent["previous_sha256"], intent["candidate_sha256"])
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_stale_removal_callback_does_not_hide_successful_update(self):
        self.prepare_transaction()
        control = Path("/usr/libexec/branespace-rd-apt-retirement")
        control.mkdir(mode=0o700)
        callback = control / "post"
        shutil.copyfile(self.installed_hook, callback)
        callback.chmod(0o500)
        self.run_command(*self.apt, "install", "branespace-rd=2")
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_busy_owner_postpones_identical_reinstall_before_dpkg(self):
        self.prepare_transaction()
        self.run_command(*self.apt, "install", "branespace-rd=2")
        (self.workspace / "under-hold").unlink()
        self.probe("starting", uid=65534)
        self.request()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2", success=False)
        _, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "inspecting\n")
        self.assertFalse((self.workspace / "under-hold").exists())
        self.assertFalse(self.pending.exists())
        self.probe("stopped", uid=65534)
        self.request()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_interrupted_identical_reinstall_recovers_its_original_hold(self):
        self.prepare_transaction()
        self.run_command(*self.apt, "install", "branespace-rd=2")
        rejected = self.workspace / "reject-dpkg"
        rejected.touch()
        self.request()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        request = (journal / "request").read_bytes()
        self.assertTrue(self.pending.exists())
        intent = json.loads(request.splitlines()[2])
        self.assertEqual(intent["previous_sha256"], intent["candidate_sha256"])
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped:b", uid=uid)
        rejected.unlink()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        self.assertEqual((journal / "request").read_bytes(), request)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_busy_owner_postpones_before_dpkg_then_fresh_attempt_completes(self):
        self.prepare_transaction()
        self.probe("starting", uid=65534)
        self.request()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "inspecting\n")
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "under-hold").exists())
        self.probe("verify:" + update_id + ":cancelled", uid=10001)
        self.probe("stopped", uid=65534)
        self.request()
        self.run_command(*self.apt, "install", "branespace-rd=2")
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_explicit_retry_recovers_failed_dpkg_without_repeating_private_preparation(self):
        self.prepare_transaction()
        rejected = self.workspace / "reject-dpkg"
        rejected.touch()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        request = (journal / "request").read_bytes()
        self.assertTrue(self.pending.exists())
        self.assertTrue((self.workspace / "under-hold").exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        rejected.unlink()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        self.assertEqual((journal / "request").read_bytes(), request)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_reinstall_restores_missing_files_and_recovers_private_publication(self):
        (self.candidate / "fixture-mode").write_text("second-publish-error")
        self.prepare_transaction()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        request = (journal / "request").read_bytes()
        self.assertTrue(self.pending.exists())
        self.assertEqual((journal / "state").read_text(), "admitting\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertIn("apt-get install --reinstall", self.log.read_text())
        (self.application / "version").unlink()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        self.assertEqual((journal / "request").read_bytes(), request)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_changed_installed_configuration_keeps_the_native_and_private_holds(self):
        self.prepare_transaction()
        (self.workspace / "tamper-integration").touch()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        self.assertTrue(self.pending.exists())
        self.assertEqual((journal / "state").read_text(), "held\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertIn("Installed APT integration", self.log.read_text())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped", uid=uid)

    def test_foreign_post_hook_cannot_finish_another_live_transaction(self):
        self.prepare_transaction()
        pause = self.workspace / "pause"
        pause.touch()
        with self.log.open("ab") as output:
            process = subprocess.Popen(
                [*self.apt, "install", "branespace-rd=2"],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
            )
            self.addCleanup(self.close, process)
            try:
                deadline = time.monotonic() + 45
                while not (self.workspace / "under-hold").exists():
                    self.assertIsNone(process.poll(), self.log.read_text())
                    self.assertLess(time.monotonic(), deadline)
                    time.sleep(0.05)
                update_id, journal = self.new_attempt()
                self.run_command(str(apt_build.HOOK), "post")
                self.assertTrue(self.pending.exists())
                self.assertEqual((journal / "state").read_text(), "held\n")
                self.assertEqual((self.application / "version").read_text(), "1")
            finally:
                pause.unlink(missing_ok=True)
            self.assertEqual(process.wait(timeout=45), 0, self.log.read_text())
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_changed_retained_deb_refuses_retry_before_replacement(self):
        self.prepare_transaction()
        rejected = self.workspace / "reject-dpkg"
        rejected.touch()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        request = (journal / "request").read_bytes()
        (self.candidates / update_id / "package.deb").write_bytes(b"changed retained package")
        rejected.unlink()
        (self.workspace / "under-hold").unlink()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2", success=False)
        self.assertFalse((self.workspace / "under-hold").exists())
        self.assertEqual((journal / "request").read_bytes(), request)
        self.assertEqual((journal / "state").read_text(), "held\n")
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")

    def test_retry_replaces_only_the_unserved_root_socket_after_restoration(self):
        self.prepare_transaction()
        rejected = self.workspace / "reject-dpkg"
        rejected.touch()
        self.run_command(*self.apt, "install", "branespace-rd=2", success=False)
        update_id, journal = self.new_attempt()
        endpoint = self.candidates / update_id / "control/apt.sock"
        deadline = time.monotonic() + 8
        # Deliberately construct crash-shaped stale evidence only after normal
        # cleanup. The immediate-retry tests above contain no such test-side wait.
        while endpoint.exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            directory = os.open(endpoint.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                stale.bind(f"/proc/self/fd/{directory}/apt.sock")
                endpoint.chmod(0o600)
            finally:
                os.close(directory)
        rejected.unlink()
        self.run_command(*self.apt, "install", "--reinstall", "branespace-rd=2")
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)
