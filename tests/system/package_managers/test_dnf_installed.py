"""RPM-owned DNF integration loaded through ordinary installed configuration.

Only the application release and systemd readback remain fixture substitutions.
No fixture plugin, transaction-arguments file or alternate plugin path drives DNF.
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from tools.web_shell.delivery.linux_coordinates import RND_COORDINATES

from . import test_dnf_candidate as candidates


class DnfInstalledTransactionTests(candidates.DnfSignedTransactionTests):
    package_coordinates = RND_COORDINATES

    @classmethod
    def setUpClass(cls):
        from tools.web_shell.package_linux.dnf_build import build_plugin

        super().setUpClass()
        workspace = cls.binary.parents[2] / "dnf-integration"
        workspace.mkdir(mode=0o700)
        cls.installed_plugin = workspace / f"{cls.package_name}.so"
        build_plugin(cls.installed_plugin, workspace=workspace, package_name=cls.package_name)

    def setUp(self):
        self.assertFalse(Path("/usr/lib64/libdnf5/plugins/branespace-rd.so").exists())
        self.assertFalse(Path("/etc/dnf/libdnf5-plugins/branespace-rd.conf").exists())
        super().setUp()

    @property
    def candidates(self):
        return Path("/var/lib") / self.package_name / "package-candidates"

    def request(self):
        # Observation only: the installed plugin owns the actual ID/coordinates.
        self.before_candidates = (
            set(self.candidates.iterdir()) if self.candidates.exists() else set()
        )

    def new_attempt(self, *, prepared=True):
        paths = set(self.candidates.iterdir()) - self.before_candidates
        self.assertEqual(len(paths), 1)
        stage = paths.pop()
        self.assertTrue((stage / "application/bin/branespace").is_file())
        self.assertEqual((stage / "control/BranespacePackageGuard").is_file(), prepared)
        if prepared:
            self.assertEqual((stage / "control").stat().st_mode & 0o777, 0o700)
        return (
            stage.name,
            self.application.parent / ".branespace-rd.branespace-package-updates" / stage.name,
        )

    def test_native_desktop_update_waits_then_installs_the_exact_reviewed_package(self):
        record = self.candidate / "release/shell-compatibility.json"
        record.parent.mkdir(exist_ok=True)
        record.write_bytes(b'{"disposable_compatibility":"native-update"}\n')
        configuration = self.application / "distribution.json"
        configuration.write_bytes(b'{"disposable_distribution":"native-update"}\n')
        configuration.chmod(0o644)

        hooked, _ = self.prepare_transaction()
        repository_url = next(
            value.split(",", 1)[1] for value in hooked if value.startswith("--repofrompath=")
        )
        repository = self.workspace / "default-repositories"
        repository.mkdir()
        (repository / "fixture.repo").write_text(
            "[brane-hook-fixture]\nname=Disposable native update\n"
            f"baseurl={repository_url}\nenabled=1\ngpgcheck=1\nrepo_gpgcheck=1\n"
            f"skip_if_unavailable=0\ngpgkey={self.public_key.as_uri()}\n"
        )
        configuration_path = Path("/etc/dnf/dnf.conf")
        original = configuration_path.read_bytes()
        configuration_path.write_text(
            f"[main]\nreposdir={repository}\ncachedir={self.workspace}/native-cache\n"
        )
        self.addCleanup(configuration_path.write_bytes, original)
        package = next((self.workspace / "repository").glob("*.rpm"))
        owner, version = "dnf", self.package_versions["2"] + "-1"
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
        authentication = self.workspace / "repository/repodata/repomd.xml.asc"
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
        hooked, after = self.prepare_transaction()
        package = next((self.workspace / "repository").glob("*.rpm"))
        selection = [
            "v1",
            "dnf",
            self.package_name,
            self.package_versions["2"] + "-1",
            hashlib.sha256(package.read_bytes()).hexdigest(),
            hashlib.sha256(record.read_bytes()).hexdigest(),
            hashlib.sha256(configuration.read_bytes()).hexdigest(),
        ]
        before = {p.name: p.read_bytes() for p in self.registry.iterdir()}
        self.run_command(
            *hooked,
            "remove",
            self.package_name,
            success=False,
            environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(selection)},
        )
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.registry.iterdir()})
        self.assertIn("cannot remove the package", self.log.read_text())
        for index, replacement in (
            (0, "v2"),
            (1, "apt"),
            (2, "other"),
            (3, "3-1"),
            (4, "0" * 64),
            (5, "0" * 64),
            (6, "0" * 64),
        ):
            changed = selection.copy()
            changed[index] = replacement
            with self.subTest(field=index):
                self.request()
                self.run_command(
                    *hooked,
                    "install",
                    str(after),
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
                self.assertFalse((self.workspace / "pre-under-hold").exists())
                self.assertEqual((self.application / "version").read_text(), "1")
        self.assertIn("package selection changed", self.log.read_text())
        self.request()
        self.run_command(
            *hooked,
            "install",
            str(after),
            environment={"BRANESPACE_REVIEWED_UPDATE": "\n".join(selection)},
        )
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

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

    def test_remove_retires_both_ordinary_accounts_and_preserves_their_data(self):
        hooked, _ = self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        self.run_command(*hooked, "remove", self.package_name)
        self.assertFalse(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual(list(self.registry.iterdir()), [])
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_removal_prepares_every_owner_before_any_retirement(self):
        hooked, _ = self.prepare_transaction()
        original = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.probe("starting", uid=65534)
        self.run_command(*hooked, "remove", self.package_name, success=False)
        self.assertTrue(self.application.exists())
        self.assertFalse(self.pending.exists())
        self.assertEqual(
            original, {path.name: path.read_bytes() for path in self.registry.iterdir()}
        )
        self.probe("stopped", uid=65534)
        self.run_command(*hooked, "remove", self.package_name)
        self.assertFalse(self.application.exists())

    def test_uncertain_private_retirement_never_reaches_package_removal(self):
        hooked, _ = self.prepare_transaction()
        for uid in (10001, 65534):
            self.probe("retirement-capture", uid=uid)
        self.probe("retirement-reject-disable", uid=65534)
        self.run_command(*hooked, "remove", self.package_name, success=False)
        self.assertTrue(self.application.exists())
        self.assertFalse(self.pending.exists())
        records = {path.name: path.read_bytes() for path in self.registry.iterdir()}
        self.assertEqual(len(records), 1)
        self.assertTrue(next(iter(records.values())).endswith(b"\nretiring\n"))
        self.run_command(*hooked, "remove", self.package_name, success=False)
        self.assertEqual(
            records, {path.name: path.read_bytes() for path in self.registry.iterdir()}
        )
        for uid in (10001, 65534):
            self.probe("retirement-check-data", uid=uid)
        self.assertIn("Finish disabling background startup", self.log.read_text())
        self.probe("retirement-allow-disable", uid=65534)
        self.probe("retirement-finish", uid=65534)
        self.assertEqual(list(self.registry.iterdir()), [])
        self.run_command(*hooked, "remove", self.package_name)
        self.assertFalse(self.application.exists())
        for uid in (10001, 65534):
            self.probe("retirement-verify", uid=uid, resources=self.candidate)

    def test_lost_retirement_reply_requires_a_new_explicit_removal_attempt(self):
        hooked, _ = self.prepare_transaction()
        self.probe("retirement-drop-completion", uid=65534)
        self.run_command(*hooked, "remove", self.package_name, success=False)
        self.assertTrue(self.application.exists())
        self.assertEqual(list(self.registry.iterdir()), [])
        self.assertFalse(self.pending.exists())
        self.run_command(*hooked, "remove", self.package_name)
        self.assertFalse(self.application.exists())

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

    def test_healthy_reinstall_keeps_the_same_release_and_both_private_instances(self):
        hooked, after = self.prepare_transaction()
        self.request()
        self.run_command(*hooked, "install", str(after))
        first_update, _ = self.new_attempt()
        self.request()
        self.run_command(*hooked, "reinstall", str(after))
        update_id, journal = self.new_attempt()
        self.assertNotEqual(update_id, first_update)
        intent = json.loads((journal / "request").read_bytes().splitlines()[2])
        self.assertEqual(intent["previous_sha256"], intent["candidate_sha256"])
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_interrupted_identical_reinstall_recovers_its_original_hold(self):
        hooked, after = self.prepare_transaction()
        self.request()
        self.run_command(*hooked, "install", str(after))
        rejected = self.workspace / "reject-rpm"
        rejected.touch()
        self.request()
        self.run_command(*hooked, "reinstall", str(after), success=False)
        update_id, journal = self.new_attempt()
        original = (journal / "request").read_bytes()
        intent = json.loads(original.splitlines()[2])
        self.assertEqual(intent["previous_sha256"], intent["candidate_sha256"])
        self.assertTrue(self.pending.exists())
        self.assertNotEqual((journal / "state").read_text(), "completed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped:b", uid=uid)
        rejected.unlink()
        self.run_command(*hooked, "reinstall", str(after))
        self.assertEqual((journal / "request").read_bytes(), original)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_busy_owner_postpones_identical_reinstall_before_rpm(self):
        hooked, after = self.prepare_transaction()
        self.request()
        self.run_command(*hooked, "install", str(after))
        (self.workspace / "pre-under-hold").unlink()
        self.probe("starting", uid=65534)
        self.request()
        self.run_command(*hooked, "reinstall", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "inspecting\n")
        self.assertFalse(self.pending.exists())
        self.assertFalse((self.workspace / "pre-under-hold").exists())
        self.probe("verify:" + update_id + ":cancelled:b", uid=10001)
        self.probe("stopped", uid=65534)
        self.request()
        self.run_command(*hooked, "reinstall", str(after))
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_disabled_or_mutable_history_is_refused_before_owner_contact(self):
        hooked, after = self.prepare_transaction()
        self.assert_rejected_before_contact(
            (*hooked, "--setopt=history_record=0"), after, "requires native DNF transaction history"
        )
        directory = self.workspace / "unsafe-history"
        directory.mkdir()
        directory.chmod(0o777)
        self.assert_rejected_before_contact(
            (*hooked, "--setopt=transaction_history_dir=" + str(directory)),
            after,
            "DNF history ancestry is not protected",
        )

    def test_empty_native_history_confirms_only_the_current_transaction(self):
        hooked, after = self.prepare_transaction()
        directory = self.workspace / "empty-history"
        directory.mkdir(mode=0o755)
        self.request()
        self.run_command(
            *hooked, "--setopt=transaction_history_dir=" + str(directory), "install", str(after)
        )
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_explicit_retry_restores_failed_rpm_and_completes_original_update(self):
        hooked, after = self.prepare_transaction()
        rejected = self.workspace / "reject-rpm"
        rejected.touch()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        original = (journal / "request").read_bytes()
        self.assertTrue(self.pending.exists())
        rejected.unlink()
        self.run_command(*hooked, "install", str(after))
        self.assertEqual((journal / "request").read_bytes(), original)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        self.assertEqual(
            self.run_command("rpm", "-q", "--qf", "%{VERSION}", self.package_name), "2"
        )
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_reinstall_restores_missing_files_and_recovers_private_publication(self):
        (self.candidate / "fixture-mode").write_text("second-publish-error")
        hooked, after = self.prepare_transaction()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertEqual((journal / "state").read_text(), "admitting\n")
        self.assertTrue(self.pending.exists())
        self.assertIn("use dnf reinstall for that version", self.log.read_text())
        self.assertEqual((self.application / "version").read_text(), "2")
        original = (journal / "request").read_bytes()
        (self.application / "version").unlink()
        log_offset = self.log.stat().st_size
        self.run_command(*hooked, "reinstall", str(after))
        self.assertNotIn("scriptlet failed", self.log.read_bytes()[log_offset:].decode().lower())
        self.assertEqual((journal / "request").read_bytes(), original)
        self.assertEqual((journal / "state").read_text(), "completed\n")
        self.assertFalse(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "2")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":completed", uid=uid)

    def test_changed_retained_rpm_is_refused_before_replacement(self):
        hooked, after = self.prepare_transaction()
        rejected = self.workspace / "reject-rpm"
        rejected.touch()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        original = (journal / "request").read_bytes()
        rejected.unlink()
        marker = self.pending.read_bytes()
        for changed in (b"", marker.replace(b'"owner":"dnf"', b'"owner":"apt"'), marker + b" "):
            with self.subTest(pending=changed[:30]):
                self.pending.write_bytes(changed)
                self.request()
                self.run_command(*hooked, "install", str(after), success=False)
                self.assertEqual(set(self.candidates.iterdir()), self.before_candidates)
                self.assertEqual((journal / "request").read_bytes(), original)
                self.assertEqual((self.application / "version").read_text(), "1")
                self.pending.write_bytes(marker)
        captured = self.candidates / update_id / "package.rpm"
        with captured.open("ab") as stream:
            stream.write(b"changed retained package")
        self.run_command(*hooked, "install", str(after), success=False)
        self.assertIn(
            "Package differs from the manager's authenticated bytes", self.log.read_text()
        )
        self.assertEqual((journal / "request").read_bytes(), original)
        self.assertTrue(self.pending.exists())
        self.assertEqual((self.application / "version").read_text(), "1")
        for uid in (10001, 65534):
            self.probe("verify:" + update_id + ":stopped", uid=uid)

    def test_completed_file_receipt_directs_unfinished_account_to_private_repair(self):
        (self.candidate / "fixture-mode").write_text("second-finish-error")
        hooked, after = self.prepare_transaction()
        self.request()
        self.run_command(*hooked, "install", str(after), success=False)
        update_id, journal = self.new_attempt()
        self.assertFalse(self.pending.exists())
        self.assertEqual((journal / "state").read_text(), "completing\n")
        self.assertIn("Use Repair interrupted update", self.log.read_text())
        self.assertNotIn("use dnf reinstall for that version", self.log.read_text())
        self.probe("verify:" + update_id + ":completed", uid=10001)
        self.probe("verify:" + update_id + ":selected", uid=65534)
        self.probe("repair:apply", uid=65534)
        self.probe("verify:" + update_id + ":completed", uid=65534)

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
