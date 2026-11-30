"""Native APT authentication, using only disposable local signing identities."""

import hashlib
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from uuid import uuid4

from tools.web_shell.package_apt import build as apt_build


@unittest.skipUnless(
    sys.platform == "linux"
    and os.getuid() == 0
    and os.environ.get("BRANESPACE_DISPOSABLE_PACKAGE_TEST") == "1"
    and shutil.which("gpg")
    and Path("/usr/include/apt-pkg/acquire.h").exists(),
    "explicit disposable native APT authentication fixture only",
)
class AptAuthenticationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = Path(tempfile.mkdtemp(prefix="brane-apt-auth-build-"))
        cls.build.chmod(0o755)
        cls.addClassCleanup(shutil.rmtree, cls.build)
        cls.binary = cls.build / "authenticate"
        source = Path(__file__).resolve().parents[3]
        result = subprocess.run(
            [
                "/usr/bin/cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                str(source / "tools/web_shell/linux/fingerprint.c"),
                "-o",
                str(cls.build / "fingerprint.o"),
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode())
        result = subprocess.run(
            [
                "/usr/bin/g++",
                "-std=c++20",
                "-Wall",
                "-Wextra",
                "-Werror",
                str(Path(__file__).with_name("apt_authentication_fixture.cpp")),
                f'-DBRANE_APT_DISTRIBUTION="{apt_build.host_distribution()}"',
                str(source / "tools/web_shell/package_apt/signature.cpp"),
                str(source / "tools/web_shell/package_apt/authentication.cpp"),
                str(source / "tools/web_shell/package_apt/deb_stage.cpp"),
                str(source / "tools/web_shell/package_apt/protocol.cpp"),
                str(cls.build / "fingerprint.o"),
                "-lapt-pkg",
                "-larchive",
                "-o",
                str(cls.binary),
            ],
            capture_output=True,
            timeout=30,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode())
        cls.signing = cls.build / "disposable-key"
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
        result = subprocess.run(
            [
                *cls.gpg,
                "--quick-generate-key",
                "Brane disposable <fixture@example.invalid>",
                "ed25519",
                "sign",
                "1d",
            ],
            capture_output=True,
            timeout=20,
        )
        if result.returncode:
            raise AssertionError(result.stderr.decode())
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
        cls.key = cls.build / "public-key.gpg"
        cls.key.write_bytes(
            subprocess.check_output([*cls.gpg, "--export", cls.fingerprint], timeout=10)
        )
        cls.key.chmod(0o444)

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="brane-apt-auth-")))
        self.root.chmod(0o755)
        self.release = self.root / "Release"
        self.release.write_text(
            "Origin: Brane disposable\nDescription: native verification fixture\n"
        )
        self.inrelease = self.root / "InRelease"
        self.sign()

    def sign(self):
        result = subprocess.run(
            [
                *self.gpg,
                "--yes",
                "--digest-algo",
                "SHA256",
                "--local-user",
                self.fingerprint,
                "--output",
                str(self.inrelease),
                "--clearsign",
                str(self.release),
            ],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.inrelease.chmod(0o444)

    def signature(self, *, success=True, keys=None, path=None):
        result = subprocess.run(
            [
                str(self.binary),
                "signature",
                str(path or self.inrelease),
                keys or f"{self.key},{self.fingerprint}",
            ],
            capture_output=True,
            timeout=40,
        )
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        if success:
            self.assertEqual(result.stdout, b"verified\n")
        return result

    def test_native_verifier_accepts_the_exact_scoped_signer(self):
        self.signature()

    def test_changed_signature_unsigned_file_and_wrong_pin_are_refused(self):
        self.signature(success=False, keys=f"{self.key},{'A' * 40}")
        self.signature(success=False, path=self.release)
        self.inrelease.chmod(0o644)
        self.inrelease.write_bytes(
            self.inrelease.read_bytes().replace(b"Brane disposable", b"Brane substituted")
        )
        self.inrelease.chmod(0o444)
        self.signature(success=False)

    def repository(self, *, source_options=""):
        self.arch = (
            subprocess.check_output(["dpkg", "--print-architecture"], timeout=10).decode().strip()
        )
        self.repo = self.root / "repository"
        self.repo.mkdir()
        (self.repo / "pool").mkdir()
        self.package = self.repo / f"pool/branespace-rd_1_{self.arch}.deb"
        payload = self.root / "payload"
        (payload / "DEBIAN").mkdir(parents=True)
        control = (
            "Package: branespace-rd\nVersion: 1\n"
            f"Architecture: {self.arch}\nMaintainer: Fixture <fixture@example.invalid>\n"
            f"X-Branespace-APT-Distribution: {apt_build.host_distribution()}\n"
            "Description: signed acquisition fixture\n"
        )
        (payload / "DEBIAN/control").write_text(control)
        (payload / "DEBIAN/postinst").write_text(f"#!/bin/sh\ntouch '{self.root}/executed'\n")
        (payload / "DEBIAN/postinst").chmod(0o755)
        (payload / "opt/branespace-rd/bin").mkdir(parents=True)
        for name in ("branespace", "branespace-desktop"):
            launcher = payload / "opt/branespace-rd/bin" / name
            launcher.write_text(f"#!/bin/sh\ntouch '{self.root}/launcher-ran'\n")
            launcher.chmod(0o755)
        subprocess.run(
            ["dpkg-deb", "--build", "--root-owner-group", str(payload), str(self.package)],
            check=True,
            capture_output=True,
            timeout=10,
        )
        self.digest = hashlib.sha256(self.package.read_bytes()).hexdigest()
        self.index_name = f"main/binary-{self.arch}/Packages"
        self.suite = self.repo / "dists/stable"
        self.index = self.suite / self.index_name
        self.index.parent.mkdir(parents=True)
        self.index.write_text(
            control + f"Filename: pool/{self.package.name}\n"
            f"Size: {self.package.stat().st_size}\nSHA256: {self.digest}\n\n"
        )
        self.release = self.suite / "Release"
        self.inrelease = self.suite / "InRelease"
        self.release_record()
        self.scoped_key = self.root / "repository-key.gpg"
        shutil.copyfile(self.key, self.scoped_key)
        self.scoped_key.chmod(0o444)
        self.sources = self.root / "sources.list"
        self.sources.write_text(
            f"deb [arch={self.arch} signed-by={self.scoped_key},{self.fingerprint} {source_options}] "
            f"file:{self.repo} stable main\n"
        )
        (self.root / "sources.list.d").mkdir()
        self.lists = self.root / "lists"
        self.lists.mkdir()
        (self.root / "cache").mkdir()
        (self.root / "status").touch()
        self.config = self.root / "apt.conf"
        self.config.write_text(
            f'Dir::Etc::sourcelist "{self.sources}";\n'
            f'Dir::Etc::sourceparts "{self.root}/sources.list.d";\n'
            f'Dir::State::lists "{self.lists}";\n'
            f'Dir::State::status "{self.root}/status";\n'
            f'Dir::Cache "{self.root}/cache";\n'
            'Dir::Cache::pkgcache "";\nDir::Cache::srcpkgcache "";\n'
            'Acquire::Languages "none";\n'
        )
        self.refresh()

    def release_record(self, *, date=None, until=None, extra=""):
        now = datetime.now(UTC)
        self.release.write_text(
            "Origin: Brane disposable\nLabel: Brane disposable\nSuite: stable\nCodename: stable\n"
            f"Date: {format_datetime(date or now, usegmt=True)}\n"
            f"Valid-Until: {format_datetime(until or now + timedelta(days=1), usegmt=True)}\n"
            f"Architectures: {self.arch}\nComponents: main\n"
            "SHA256:\n"
            f" {hashlib.sha256(self.index.read_bytes()).hexdigest()} {self.index.stat().st_size} {self.index_name}\n"
            + extra
        )
        self.sign()

    def refresh(self, *, success=True):
        result = subprocess.run(
            ["apt-get", "-c", str(self.config), "-o", "APT::Update::Error-Mode=any", "update"],
            capture_output=True,
            timeout=40,
        )
        if success:
            self.assertEqual(result.returncode, 0, (result.stdout + result.stderr).decode())
        else:
            self.assertNotEqual(result.returncode, 0)
        return result

    def authenticate(self, *, success=True):
        workspace = self.root / ("proof-" + str(uuid4()))
        result = subprocess.run(
            [
                str(self.binary),
                "candidate",
                str(self.package),
                "branespace-rd",
                "1",
                self.arch,
                str(workspace),
                str(self.config),
            ],
            capture_output=True,
            timeout=40,
        )
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        if success:
            self.assertEqual(result.stdout.decode().strip(), self.digest)
        self.assertFalse((self.root / "executed").exists())
        return result

    def test_exact_deb_is_authenticated_against_the_configured_signed_repository(self):
        self.repository()
        self.authenticate()

    def cached_release(self):
        return next(path for path in self.lists.iterdir() if path.name.endswith("_InRelease"))

    def replace_cached_index(self, contents):
        cached = next(path for path in self.lists.iterdir() if "_Packages" in path.name)
        target = cached.with_name(cached.name.split("_Packages")[0] + "_Packages")
        cached.unlink()
        target.write_bytes(contents)

    def test_changed_package_bytes_are_refused_before_execution(self):
        self.repository()
        self.package.write_bytes(self.package.read_bytes() + b"changed")
        result = self.authenticate(success=False)
        self.assertIn(b"not the exact package", result.stderr)

    def test_original_dpkg_input_must_remain_protected_from_ordinary_users(self):
        self.repository()
        os.chown(self.package, 65534, 65534)
        result = self.authenticate(success=False)
        self.assertIn(b"writable outside the installation owner", result.stderr)
        os.chown(self.package, 0, 0)
        self.package.chmod(0o666)
        self.authenticate(success=False)
        self.package.chmod(0o644)
        self.package.parent.chmod(0o777)
        self.authenticate(success=False)

    def test_valid_but_changed_cached_index_is_refused(self):
        self.repository()
        self.replace_cached_index(
            self.index.read_bytes().replace(
                b"signed acquisition fixture", b"substituted description"
            )
        )
        result = self.authenticate(success=False)
        self.assertIn(b"differs from its signed Release", result.stderr)

    def test_changed_cached_signature_is_refused(self):
        self.repository()
        cached = self.cached_release()
        cached.write_bytes(cached.read_bytes().replace(b"Brane disposable", b"Brane substituted"))
        result = self.authenticate(success=False)
        self.assertIn(b"rejected the repository signature", result.stderr)

    def test_current_key_files_and_pins_are_rechecked_after_refresh(self):
        self.repository()
        source = self.sources.read_text()
        self.sources.write_text(source.replace(self.fingerprint, "A" * 40))
        result = self.authenticate(success=False)
        self.assertIn(b"rejected the repository signature", result.stderr)
        self.sources.write_text(source)
        key_bytes = self.scoped_key.read_bytes()
        self.scoped_key.write_bytes(b"not a signing key\n")
        self.authenticate(success=False)
        self.scoped_key.write_bytes(key_bytes)
        self.scoped_key.chmod(0o666)
        result = self.authenticate(success=False)
        self.assertIn(b"not protected", result.stderr)

    def test_expired_future_or_unbounded_signed_metadata_is_refused(self):
        self.repository()
        now = datetime.now(UTC)
        for date, until in (
            (now - timedelta(days=2), now - timedelta(days=1)),
            (now + timedelta(hours=1), now + timedelta(days=1)),
            (now, now - timedelta(seconds=1)),
        ):
            with self.subTest(date=date, until=until):
                self.release_record(date=date, until=until)
                shutil.copyfile(self.inrelease, self.cached_release())
                self.authenticate(success=False)
        self.release_record()
        self.release.write_text(
            "\n".join(
                line
                for line in self.release.read_text().splitlines()
                if not line.startswith("Valid-Until:")
            )
            + "\n"
        )
        self.sign()
        shutil.copyfile(self.inrelease, self.cached_release())
        result = self.authenticate(success=False)
        self.assertIn(b"validity interval", result.stderr)

    def test_signed_expiry_cannot_be_extended_by_source_configuration(self):
        self.repository()
        now = datetime.now(UTC)
        self.release_record(date=now - timedelta(days=2), until=now - timedelta(days=1))
        shutil.copyfile(self.inrelease, self.cached_release())
        self.sources.write_text(self.sources.read_text().replace("]", " valid-until-min=31536000]"))
        result = self.authenticate(success=False)
        self.assertIn(b"validity interval", result.stderr)

    def test_native_stricter_expiry_and_disabled_date_checks_are_respected(self):
        self.repository()
        now = datetime.now(UTC)
        self.release_record(date=now - timedelta(hours=1))
        shutil.copyfile(self.inrelease, self.cached_release())
        source = self.sources.read_text()
        for option in ("valid-until-max=60", "check-valid-until=no", "check-date=no"):
            with self.subTest(option=option):
                self.sources.write_text(source.replace("]", f" {option}]"))
                result = self.authenticate(success=False)
                self.assertIn(b"native date or expiry admission", result.stderr)

    def test_repository_cannot_use_implicit_trust_or_global_keys(self):
        self.repository()
        source = self.sources.read_text()
        for options in (
            "trusted=yes",
            "allow-insecure=yes",
            "allow-weak=yes",
            "allow-downgrade-to-insecure=yes",
        ):
            with self.subTest(options=options):
                self.sources.write_text(source.replace("]", f" {options}]"))
                result = self.authenticate(success=False)
                self.assertIn(b"unverified or implicitly trusted", result.stderr)
        self.sources.write_text(
            source.replace(f"signed-by={self.scoped_key},{self.fingerprint}", "")
        )
        self.authenticate(success=False)

    def test_signed_duplicate_package_fields_are_refused(self):
        self.repository()
        self.index.write_text(
            self.index.read_text().replace("\n\n", f"\nSHA256: {self.digest}\n\n")
        )
        self.release_record()
        self.refresh()
        result = self.authenticate(success=False)
        self.assertIn(b"repeats a field", result.stderr)

    def test_configured_authentication_bypasses_are_refused(self):
        self.repository()
        config = self.config.read_text()
        for name, value in (
            ("APT::Get::AllowUnauthenticated", "true"),
            ("Acquire::Check-Date", "false"),
            ("Acquire::Check-Valid-Until", "false"),
            ("Acquire::AllowInsecureRepositories", "true"),
            ("Acquire::AllowWeakRepositories", "true"),
            ("Acquire::AllowDowngradeToInsecureRepositories", "true"),
        ):
            with self.subTest(name=name):
                self.config.write_text(config + f'{name} "{value}";\n')
                self.authenticate(success=False)

    def manager_hook(self):
        # This is the real APT/dpkg boundary. Only this method selects the actual
        # disposable container's dpkg state; all metadata-only tests are isolated.
        self.assertTrue(Path("/.dockerenv").exists())
        self.assertFalse(Path("/opt/branespace-rd").exists())
        self.addCleanup(
            subprocess.run, ["dpkg", "--purge", "branespace-rd"], capture_output=True, timeout=15
        )
        self.prepared = self.root / "prepared"
        self.prepared.mkdir(mode=0o755)
        self.config.write_text(
            self.config.read_text() + 'Dir::State::status "/var/lib/dpkg/status";\n'
            f'DPkg::Pre-Install-Pkgs {{ "{self.binary} hook {self.prepared}"; }};\n'
            f'DPkg::Tools::Options::{self.binary}::Version "3";\n'
            f'DPkg::Tools::Options::{self.binary}::InfoFD "0";\n'
        )

    def manager_install(self, *, success=True, local=True):
        result = subprocess.run(
            [
                "apt-get",
                "-c",
                str(self.config),
                "-y",
                "install",
                str(self.package) if local else "branespace-rd=1",
            ],
            capture_output=True,
            timeout=45,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"},
        )
        self.assertEqual(result.returncode == 0, success, (result.stdout + result.stderr).decode())
        return result

    def test_actual_apt_hook_authenticates_and_stages_before_dpkg_executes(self):
        self.repository()
        self.manager_hook()
        self.manager_install()
        self.assertEqual(
            (self.prepared / "stage/package.deb").read_bytes(), self.package.read_bytes()
        )
        self.assertEqual((self.prepared / "proof/Packages").read_bytes(), self.index.read_bytes())
        self.assertTrue((self.root / "executed").exists())
        self.assertFalse((self.root / "launcher-ran").exists())

    def test_actual_apt_hook_refuses_changed_scope_before_dpkg_executes(self):
        self.repository()
        self.manager_hook()
        self.sources.write_text(self.sources.read_text().replace(self.fingerprint, "A" * 40))
        result = self.manager_install(success=False)
        self.assertIn(b"rejected the repository signature", result.stderr)
        self.assertFalse((self.root / "executed").exists())
        self.assertFalse(Path("/opt/branespace-rd").exists())

    def test_native_repository_download_keeps_dpkg_input_under_root_custody(self):
        self.repository()
        repository = self.repo

        class Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *arguments, **keywords):
                super().__init__(*arguments, directory=repository, **keywords)

            def log_message(self, *_):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.sources.write_text(
            self.sources.read_text().replace(
                f"file:{self.repo}", f"http://127.0.0.1:{server.server_port}"
            )
        )
        self.refresh()
        self.manager_hook()
        self.manager_install(local=False)
        captured = self.prepared / "stage/package.deb"
        self.assertEqual(hashlib.sha256(captured.read_bytes()).hexdigest(), self.digest)
        self.assertTrue((self.root / "executed").exists())
        self.assertFalse((self.root / "launcher-ran").exists())

    def test_protocol_requires_exact_matching_actions_and_canonical_configuration(self):
        before = "branespace-rd 1 arm64 none < 2 arm64 none "
        actions = before + "/tmp/candidate.deb\n" + before + "**CONFIGURE**\n"
        header = "VERSION 3\nAPT::Architecture=arm64\n\n"
        for value in (
            header + actions.replace("< 2", "> 0"),
            header + actions.replace("none <", "foreign <"),
            header + actions.replace("2 arm64", "2 amd64"),
            header + before + "/tmp/candidate.deb\n",
            header + before + "**CONFIGURE**\n",
            header + before + "**REMOVE**\n",
            header + actions + before + "/tmp/another.deb\n",
            header + actions.replace("**CONFIGURE**", "**ERROR**"),
            "VERSION 2\n\n" + actions,
            "VERSION 3\nName=%00\n\n" + actions,
            "VERSION 3\nName=%xx\n\n" + actions,
            "VERSION 3\nName=first\nname=second\n\n" + actions,
            header + actions.rstrip("\n"),
        ):
            with self.subTest(value=value):
                result = subprocess.run(
                    [str(self.binary), "protocol"],
                    input=value.encode(),
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 75, result.stderr.decode())
        for value in (
            header + actions,
            header + actions.replace("candidate.deb", "candidate with space.deb"),
            "VERSION 3\nItems::=first\nItems::=second\n\n" + actions,
        ):
            result = subprocess.run(
                [str(self.binary), "protocol"], input=value.encode(), capture_output=True, timeout=5
            )
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            self.assertEqual(result.stdout, b"2\n")

    def test_protocol_removal_requires_one_exact_installed_package(self):
        header = "VERSION 3\nAPT::Architecture=arm64\n\n"
        removal = "branespace-rd 1 arm64 none > - - none **REMOVE**\n"
        install = "branespace-rd 1 arm64 none < 2 arm64 none /tmp/candidate.deb\n"
        configure = "branespace-rd 1 arm64 none < 2 arm64 none **CONFIGURE**\n"
        accepted = subprocess.run(
            [str(self.binary), "protocol"],
            input=(header + removal).encode(),
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(accepted.returncode, 0, accepted.stderr.decode())
        self.assertEqual(accepted.stdout, b"1\n")
        for actions in (
            removal + removal,
            removal + install + configure,
            install + configure + removal,
            configure + removal,
            removal.replace("1 arm64", "- -"),
            removal.replace("arm64 none", "arm64 foreign"),
            removal.replace(" > ", " = "),
            removal.replace("- - none", "2 arm64 none"),
        ):
            with self.subTest(actions=actions):
                result = subprocess.run(
                    [str(self.binary), "protocol"],
                    input=(header + actions).encode(),
                    capture_output=True,
                    timeout=5,
                )
                self.assertEqual(result.returncode, 75, result.stderr.decode())
