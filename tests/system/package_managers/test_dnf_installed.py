"""RPM-owned DNF integration loaded through ordinary installed configuration.

Only the application release and systemd readback remain fixture substitutions.
No fixture plugin, transaction-arguments file or alternate plugin path drives DNF.
"""

import os
from pathlib import Path

from . import test_dnf_candidate as candidates


class DnfInstalledTransactionTests(candidates.DnfSignedTransactionTests):
    @classmethod
    def setUpClass(cls):
        from tools.web_shell.package_linux.dnf_build import build_plugin

        super().setUpClass()
        workspace = cls.binary.parents[2] / "dnf-integration"
        workspace.mkdir(mode=0o700)
        cls.installed_plugin = workspace / "branespace-rd.so"
        build_plugin(cls.installed_plugin, workspace=workspace)

    def setUp(self):
        self.assertFalse(Path("/usr/lib64/libdnf5/plugins/branespace-rd.so").exists())
        self.assertFalse(Path("/etc/dnf/libdnf5-plugins/branespace-rd.conf").exists())
        super().setUp()

    @property
    def candidates(self):
        return Path("/var/lib/branespace-rd/package-candidates")

    def request(self):
        # Observation only: the installed plugin owns the actual ID/coordinates.
        self.before_candidates = (
            set(self.candidates.iterdir()) if self.candidates.exists() else set()
        )

    def new_attempt(self):
        paths = set(self.candidates.iterdir()) - self.before_candidates
        self.assertEqual(len(paths), 1)
        stage = paths.pop()
        self.assertTrue((stage / "application/bin/branespace").is_file())
        self.assertTrue((stage / "control/BranespacePackageGuard").is_file())
        self.assertEqual((stage / "control").stat().st_mode & 0o777, 0o700)
        return (
            stage.name,
            self.application.parent / ".branespace-rd.branespace-package-updates" / stage.name,
        )

    def test_dnf_postpones_busy_owner_then_completes_both_accounts(self):
        hooked, after = self.prepare_transaction()
        self.assertNotIn("pluginpath=", " ".join(hooked))
        self.assertEqual(
            self.run_command("rpm", "-qf", "/usr/lib64/libdnf5/plugins/branespace-rd.so").strip(),
            "branespace-rd-1-1." + os.uname().machine,
        )
        self.probe("starting", uid=65534)
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "inspecting\n")
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "pre-under-hold").exists())
        self.probe("verify:" + update_id + ":cancelled", uid=10001)

        self.probe("stopped", uid=65534)
        self.request()
        self.run_command(*hooked, "install", str(after))
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", self.package_name), "2"
        )
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_rpm_failure_after_preparation_retains_the_native_and_private_holds(self):
        hooked, after = self.prepare_transaction()
        (self.workspace / "reject-rpm").touch()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertTrue((self.workspace / "pre-under-hold").is_file())
        self.assertTrue(self.pending.is_file())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertIn((journal / "state").read_text(), {"held\n", "admitting\n"})
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped", uid=uid)

    def assert_rejected_before_contact(self, hooked, after, reason):
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        self.assertIn(reason, self.log.read_text())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertFalse((self.workspace / "pre-under-hold").exists())
        self.assertFalse(self.pending.exists())
        observed = set(self.candidates.iterdir()) if self.candidates.exists() else set()
        self.assertEqual(observed, self.before_candidates)

    def test_signature_bypass_and_unsafe_transaction_are_rejected_before_staging(self):
        hooked, after = self.prepare_transaction()
        for option, reason in (
            (
                "--setopt=brane-hook-fixture.pkg_gpgcheck=0",
                "require repository and package signature",
            ),
            ("--setopt=tsflags=noscripts", "ordinary RPM transaction"),
        ):
            with self.subTest(option=option):
                self.assert_rejected_before_contact((*hooked, option), after, reason)

    def test_replaced_dnf_configuration_keeps_the_application_hold(self):
        hooked, after = self.prepare_transaction()
        # An RPM script that tampers with the integration must not get a public
        # completion merely because the application tree has the expected bytes.
        (self.workspace / "tamper-integration").touch()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertIn("Installed DNF integration", self.log.read_text())
        self.assertEqual((journal / "state").read_text(), "held\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertTrue(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped", uid=uid)
