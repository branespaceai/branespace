import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.runtime_support import FEATURES
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import linux_package as package
from tools.web_shell.delivery.linux_installer import render_installer
from tools.web_shell.delivery.linux_package_payload import copy_payload, inventory, inventory_digest


class LinuxInstallerPreparationTests(unittest.TestCase):
    def render(self, **overrides):
        return render_installer(
            **{
                "channel": "staging",
                "base_url": "https://releases.example.test/linux",
                "fingerprint": "A" * 40,
                "architecture": "arm64",
                "release_version": "0.1.0rc1",
                "deb_version": "0.1.0~rc1-1",
                "rpm_version": "0.1.0",
                "rpm_release": "0.1.rc1",
                **overrides,
            }
        )

    def run_script(self, *arguments, script=None):
        return subprocess.run(
            ["/bin/bash", "-s", "--", *arguments],
            input=script or self.render(),
            text=True,
            capture_output=True,
            timeout=5,
        )

    def test_complete_script_parses_and_help_identifies_exact_selection(self):
        script = self.render()
        parsed = subprocess.run(["/bin/bash", "-n"], input=script, text=True, capture_output=True)
        self.assertEqual(parsed.returncode, 0, parsed.stderr)
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("0.1.0rc1 (staging, arm64)", result.stdout)
        self.assertNotIn("# RELEASE_PINS", script)

    def test_omitted_wrong_or_extra_version_arguments_stop_before_system_access(self):
        for args in (
            (),
            ("--version", "latest"),
            ("--version", "0.1.0rc1", "extra"),
            ("--help", "extra"),
        ):
            with self.subTest(args=args):
                result = self.run_script(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Specify --version 0.1.0rc1", result.stderr)

    def test_incomplete_piped_download_cannot_execute_a_partial_installer(self):
        script = self.render().split("    work=$(mktemp", 1)[0]
        result = self.run_script("--version", "0.1.0rc1", script=script)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("syntax error", result.stderr)
        self.assertNotIn("installation stopped", result.stderr)

    def test_rejects_unpinned_or_ambiguous_trust_inputs(self):
        invalid = (
            {"channel": "latest"},
            {"fingerprint": "A" * 16},
            {"fingerprint": "a" * 40},
            {"fingerprint": "A" * 40 + "\n"},
            {"architecture": "i386"},
            {"package": "bash"},
            {"package": "branespace-rd", "channel": "production"},
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.render(**value)

    def test_rejects_transport_and_configuration_injection(self):
        for url in (
            "http://example.test/linux",
            "https://user:password@example.test/linux",
            "https://example.test:8443/linux",
            "https://example.test/linux?channel=latest",
            "https://example.test/linux#pin",
            "https://example.test/../linux",
            "https://example.test/%0aenabled=0",
            "https://example.test/linux\nother",
            "https://example.test/$basearch",
            "https://example.test/linux/",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.render(base_url=url)
        for field in ("release_version", "deb_version", "rpm_version", "rpm_release"):
            for value in ("", "latest", "0.1;touch /tmp/unwanted", "0.1\n", "--nogpgcheck"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.render(**{field: value})


class LinuxPackagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="brane-package-"))
        ).resolve()
        self.root.chmod(0o700)
        self.app = self.root / "input"
        self.output = self.root / "output"
        self.write("bin/branespace", b"never execute this fixture", executable=True)
        self.write("bin/branespace-desktop", b"never execute this fixture", executable=True)
        self.write("runtime/data.txt", b"exact payload\n")
        (self.app / "runtime/alias").symlink_to("data.txt")
        host = {
            "operating_system": "linux",
            "operating_system_version": "7.0.14-test",
            "architecture": "aarch64",
            "python_implementation": "CPython",
            "python_version": "3.14.8",
        }
        lock = json.dumps({"qualified_host": host}).encode()
        self.record = {
            "schema_id": "branespace.web_shell_compatibility.v2",
            "schema_version": 2,
            "core": {"compatibility_lock_sha256": "sha256:" + hashlib.sha256(lock).hexdigest()},
            "envelope": {
                "operating_system": {
                    "name": "linux",
                    "version": "7.0.14-test",
                    "architecture": "aarch64",
                },
                "runtime": {
                    "platform": "linux",
                    "architecture": "aarch64",
                    "implementation": "cpython",
                    "version": "3.14.8",
                },
                "browser": {"name": "firefox", "version": "153.5.0"},
                "support_profile": {
                    "architecture": "arm64",
                    "python": {"implementation": "cpython", "version": "3.14.8"},
                    "operating_system": {
                        "name": "linux",
                        "versions": {"minimum": "7.0.14", "maximum_exclusive": "7.0.15"},
                        "libc": {"family": "glibc", "minimum": "2.41"},
                    },
                    "service": {"manager": "systemd", "scope": "user-login", "minimum": 257},
                    "browser": {
                        "name": "firefox",
                        "versions": {"minimum": "153.5.0", "maximum_exclusive": "153.6"},
                        "required_features": FEATURES,
                    },
                },
            },
        }
        self.write("release/compatibility-lock.json", lock)
        self.write_record()
        self.original = inventory(self.app)
        self.digest = inventory_digest(self.original)

    def write(self, relative, data, *, executable=False):
        path = self.app / relative
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(data)
        path.chmod(0o700 if executable else 0o600)

    def write_record(self):
        raw = json.dumps(self.record).encode()
        self.write("release/shell-compatibility.json", raw)
        self.write(
            "desktop.json",
            json.dumps(
                {
                    "schema": package.APP_SCHEMA,
                    "compatibility_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                }
            ).encode(),
        )

    def prepare(self):
        with patch.object(package.sys, "platform", "linux"):
            return package.prepare(
                app=self.app,
                workspace=self.output,
                expected_sha256=self.digest,
                package_format="deb",
            )

    def fake_build(self, app, workspace, facts, selected):
        extracted = workspace / "extracted"
        (extracted / "opt").mkdir(parents=True)
        copy_payload(app, extracted / package.TARGET.relative_to("/"), selected)
        for path in (package.COMMAND, package.MENU):
            (extracted / path.relative_to("/")).parent.mkdir(parents=True, exist_ok=True)
        (extracted / package.COMMAND.relative_to("/")).symlink_to(package.TARGET / "bin/branespace")
        (extracted / package.MENU.relative_to("/")).write_text(
            package.entry_contents(package.TARGET)
        )
        artifact = workspace / "test.deb"
        artifact.write_bytes(b"inert archive fixture")
        return artifact, extracted

    def test_exact_capture_preserves_links_bytes_and_executable_meaning(self):
        target = self.root / "captured"
        copy_payload(self.app, target, self.original)
        self.assertEqual(inventory(target), self.original)
        self.assertEqual(inventory(self.app), self.original)
        self.assertEqual((target / "bin/branespace").stat().st_mode & 0o777, 0o755)
        self.assertEqual((target / "runtime/data.txt").stat().st_mode & 0o777, 0o644)
        self.assertEqual((self.app / "runtime/data.txt").stat().st_mode & 0o777, 0o600)

    def test_changed_source_refused_before_any_package_command(self):
        self.write("runtime/data.txt", b"changed")
        with patch.object(package, "_deb") as build, self.assertRaises(ReleaseValidationError):
            self.prepare()
        build.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unsafe_source_modes_and_hardlinks_are_refused(self):
        path = self.app / "runtime/data.txt"
        path.chmod(0o666)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        path.chmod(0o600)
        os.link(path, self.app / "runtime/second")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)

    @unittest.skipUnless(sys.platform == "linux", "native Linux set-ID modes")
    def test_set_id_source_files_are_refused(self):
        path = self.app / "runtime/data.txt"
        for mode in (0o4755, 0o2755):
            path.chmod(mode)
            self.assertEqual(path.stat().st_mode & 0o7777, mode)
            with self.subTest(mode=mode), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_links_cannot_escape_or_use_absolute_targets(self):
        link = self.app / "runtime/alias"
        for value in ("../../outside", str(self.app / "runtime/data.txt")):
            link.unlink()
            (self.root / "outside").write_text("outside")
            link.symlink_to(value)
            with self.subTest(target=value), self.assertRaises(ReleaseValidationError):
                inventory(self.app)

    def test_special_files_control_characters_and_indirect_roots_refused(self):
        fifo = self.app / "runtime/fifo"
        os.mkfifo(fifo)
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        fifo.unlink()
        self.write("runtime/line\nbreak", b"bad name")
        with self.assertRaises(ReleaseValidationError):
            inventory(self.app)
        (self.app / "runtime/line\nbreak").unlink()
        indirect = self.root / "indirect"
        indirect.symlink_to(self.app)
        with self.assertRaises(ReleaseValidationError):
            inventory(indirect)

    def test_world_writable_source_ancestor_is_refused(self):
        self.root.chmod(0o777)
        try:
            with self.assertRaises(ReleaseValidationError):
                inventory(self.app)
        finally:
            self.root.chmod(0o700)

    def test_inventory_entry_and_byte_limits_are_enforced(self):
        from tools.web_shell.delivery import linux_package_payload

        for setting in ("MAX_ENTRIES", "MAX_BYTES"):
            with (
                self.subTest(setting=setting),
                patch.object(linux_package_payload, setting, 1),
                self.assertRaises(ReleaseValidationError),
            ):
                inventory(self.app)

    def test_dependency_labels_follow_the_selected_profile(self):
        facts = package.coordinates(self.app)
        self.assertIn("glibc >= 2.41, systemd >= 257", package.rpm_spec(facts))
        self.assertIn("libc6 (>= 2.41), systemd (>= 257)", package.deb_control(facts))
        self.record["envelope"]["support_profile"]["operating_system"]["libc"]["family"] = "musl"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_mismatched_release_and_inconsistent_architecture_refused(self):
        self.write("desktop.json", b"{}")
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)
        self.record["envelope"]["support_profile"]["architecture"] = "x86_64"
        self.write_record()
        with self.assertRaises(ReleaseValidationError):
            package.coordinates(self.app)

    def test_success_retains_digest_and_explicit_unqualified_result(self):
        with patch.object(package, "_deb", side_effect=self.fake_build):
            result = self.prepare()
        self.assertTrue(result["archive_payload_verified"])
        self.assertFalse(result["release_qualified"])
        self.assertFalse(result["publication_eligible"])
        self.assertFalse(result["release_admission_executed"])
        self.assertEqual(result["application_sha256"], self.digest)
        self.assertEqual(json.loads((self.output / "preparation.json").read_text()), result)

    def test_native_archive_payload_mutation_is_detected_and_retained(self):
        def corrupt(*args):
            artifact, extracted = self.fake_build(*args)
            (extracted / package.TARGET.relative_to("/") / "runtime/data.txt").write_bytes(
                b"stripped"
            )
            return artifact, extracted

        with (
            patch.object(package, "_deb", side_effect=corrupt),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertTrue((self.output / "failure.json").is_file())
        self.assertFalse((self.output / "preparation.json").exists())
        self.assertEqual(inventory(self.app), self.original)

    def test_output_reuse_and_rpm_macro_paths_fail_before_build(self):
        for output in (
            self.app,
            self.root / "bad%path",
            self.root / "bad;path",
            self.app / "output",
        ):
            self.output = output
            with (
                self.subTest(output=output),
                patch.object(package, "_deb") as build,
                self.assertRaises(ReleaseValidationError),
            ):
                self.prepare()
            build.assert_not_called()

    def test_no_root_package_preparation(self):
        with (
            patch.object(package.os, "getuid", return_value=0),
            self.assertRaises(ReleaseValidationError),
        ):
            self.prepare()
        self.assertFalse(self.output.exists())

    def test_timed_out_archive_step_retains_phase_without_retry(self):
        self.output.mkdir(mode=0o700)
        with (
            patch.object(
                package.subprocess, "run", side_effect=subprocess.TimeoutExpired("cpio", 180)
            ) as run,
            self.assertRaises(subprocess.TimeoutExpired),
        ):
            package._archive_command(["/usr/bin/cpio"], workspace=self.output, label="extract")
        run.assert_called_once()
        self.assertEqual(
            json.loads((self.output / "progress.json").read_text()),
            {"phase": "extract", "state": "failed"},
        )


if __name__ == "__main__":
    unittest.main()
