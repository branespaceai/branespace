"""Initial native package publication and consumer-inventory initialization."""

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from tools.web_shell.delivery import linux_package as package

from .fixtures import NativePackageFixture


class InitialPackageHookTests(NativePackageFixture):
    def script(self, package_format):
        # Keep the effects under this test's private root; all other bytes are
        # the product hook. Exact /opt payloads are inspected in native archives.
        with patch.object(package, "TARGET", self.application):
            return package.deb_postinst() if package_format == "deb" else package.rpm_postinstall()

    def invoke(self, package_format, *arguments, uid=0):
        return subprocess.run(
            ["/bin/sh", "-s", "--", *arguments],
            input=self.script(package_format).encode(),
            capture_output=True,
            preexec_fn=self.as_user(uid),
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
            timeout=10,
        )

    def test_both_hooks_initialize_idempotently_without_python_or_private_data(self):
        for package_format in ("deb", "rpm"):
            with self.subTest(package_format=package_format):
                self.registry.rmdir()
                for _ in range(2):
                    result = self.invoke(
                        package_format, "configure" if package_format == "deb" else "1"
                    )
                    self.assertEqual(
                        (result.returncode, result.stdout, result.stderr), (0, b"", b"")
                    )
                self.assertEqual(self.registry.stat().st_mode & 0o7777, 0o1777)
                self.assertEqual(self.registry.stat().st_uid, 0)
                self.assertEqual(list(self.registry.iterdir()), [])
                self.assertFalse((self.application / "runtime").exists())

    def test_reconfiguration_preserves_existing_user_registration(self):
        self.assertEqual(self.change(None, "preparing"), b"1\n")
        self.assertEqual(self.change("preparing", "active"), b"1\n")
        before = self.native("observe", self.registration)
        for package_format in ("deb", "rpm"):
            self.assertEqual(
                self.invoke(
                    package_format, "configure" if package_format == "deb" else "2"
                ).returncode,
                0,
            )
        self.assertEqual(self.native("observe", self.registration), before)

    def test_hooks_report_pending_or_unauthorized_initialization_without_clear(self):
        for package_format in ("deb", "rpm"):
            arguments = ("configure",) if package_format == "deb" else ("1",)
            with self.subTest(package_format=package_format):
                self.assertNotEqual(
                    self.invoke(package_format, *arguments, uid=10001).returncode, 0
                )
                self.pending.touch(mode=0o600)
                result = self.invoke(package_format, *arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"could not be initialized", result.stderr)
                self.assertTrue(self.pending.exists())
                self.pending.unlink()

    def test_debian_abort_actions_do_not_initialize_or_repair_anything(self):
        self.registry.rmdir()
        for operation in ("abort-upgrade", "abort-remove", "abort-deconfigure"):
            result = self.invoke("deb", operation, "prior-version")
            self.assertEqual(result.returncode, 0)
            self.assertFalse(self.registry.exists())
        for arguments in ((), ("unexpected",)):
            self.assertNotEqual(self.invoke("deb", *arguments).returncode, 0)
            self.assertFalse(self.registry.exists())


@unittest.skipUnless(sys.platform == "darwin", "opt-in disposable macOS first installation")
class MacInitialPackageTests(NativePackageFixture):
    macos_inventory = True

    @classmethod
    def setUpClass(cls):
        if int(os.environ.get("SUDO_UID", "0")) <= 0:
            raise unittest.SkipTest("Requires the invoking ordinary owner through sudo")
        super().setUpClass()
        cls.driver = Path(cls.build.name) / "BranespacePackageGuard"
        shutil.copyfile(cls.binary, cls.driver)
        cls.driver.chmod(0o500)

    def setUp(self):
        super().setUp()
        from branespace.app.runtime.desktop import bundles

        self.registry.rmdir()
        staging = self.root / "candidates" / str(uuid4())
        staging.mkdir(parents=True, mode=0o755)
        self.candidate = self.application.rename(staging / "application")
        self.expected = bundles.fingerprint(self.candidate)
        self.replacement = staging / "replacement.app"
        # A pre-existing, unrelated private file must not be opened or changed.
        self.private = self.root / "private-data"
        self.private.write_bytes(b"unrelated private bytes")
        self.private.chmod(0o600)
        self.owner_uid = int(os.environ["SUDO_UID"])
        os.chown(self.private, self.owner_uid, -1)

    def install(self, *, success=True, digest=None, apply=False):
        result = subprocess.run(
            [
                str(self.driver),
                "--branespace-macos-package-apply"
                if apply
                else "--branespace-macos-package-install",
                str(self.application),
                str(self.candidate),
                digest or self.expected,
            ],
            input=b"",
            capture_output=True,
            env={"PATH": "/usr/bin:/bin"},
            timeout=30,
        )
        self.assertEqual(result.returncode, 0 if success else 75, result.stderr.decode())
        self.assertEqual(result.stdout, b"installed\n" if success else b"")
        self.assertEqual(self.private.read_bytes(), b"unrelated private bytes")
        self.assertEqual(self.private.stat().st_uid, self.owner_uid)

    def test_initial_install_publishes_complete_app_and_empty_registry_without_python(self):
        from branespace.app.runtime.desktop import bundles

        self.install()
        self.assertEqual(bundles.fingerprint(self.application), self.expected)
        self.assertEqual(bundles.fingerprint(self.candidate), self.expected)
        self.assertFalse(self.replacement.exists())
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertEqual(self.registry.stat().st_mode & 0o7777, 0o1777)
        self.assertEqual(self.registry.stat().st_uid, 0)
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.application / "Contents/Resources").exists())
        self.install(success=False)
        self.assertEqual(bundles.fingerprint(self.application), self.expected)

    def test_initial_install_preserves_prior_package_or_interruption_state(self):
        for suffix in (
            ".branespace-consumers",
            ".branespace-update-pending",
            ".branespace-package-updates",
            ".branespace-removal-recovery",
        ):
            with self.subTest(suffix=suffix):
                retained = self.root / ("." + self.application.name + suffix)
                retained.mkdir(mode=0o700)
                (retained / "evidence").write_bytes(b"retained")
                self.install(success=False)
                self.assertFalse(self.application.exists())
                self.assertFalse(self.replacement.exists())
                self.assertEqual((retained / "evidence").read_bytes(), b"retained")
                (retained / "evidence").unlink()
                retained.rmdir()

    def test_initial_install_rejects_changed_candidate_before_creating_registry(self):
        self.install(success=False, digest="0" * 64)
        self.assertFalse(self.registry.exists())
        self.assertFalse(self.application.exists())
        self.assertFalse(self.replacement.exists())

    def test_apply_uses_initial_publication_and_preserves_existing_entries(self):
        from branespace.app.runtime.desktop import bundles

        self.application.symlink_to("missing-application")
        inode = self.application.lstat().st_ino
        self.install(apply=True, success=False)
        self.assertEqual(self.application.lstat().st_ino, inode)
        self.assertFalse(self.registry.exists())
        self.application.unlink()
        self.install(apply=True)
        self.assertEqual(bundles.fingerprint(self.application), self.expected)
        self.assertEqual(list(self.registry.iterdir()), [])
