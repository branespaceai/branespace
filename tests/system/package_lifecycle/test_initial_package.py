"""Initial package hooks call only the bounded native initializer."""

import subprocess
from unittest.mock import patch

from tools.web_shell.delivery import linux_package as package

from .fixtures import NativePackageFixture


class InitialPackageHookTests(NativePackageFixture):
    def script(self, package_format):
        # Keep the effects under this test's private root; all other bytes are
        # the product hook. Exact /opt payloads are inspected in native archives.
        with patch.object(package, "TARGET", self.application):
            return (
                package.deb_postinst()
                if package_format == "deb"
                else package.initialize_consumers_script()
            )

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
