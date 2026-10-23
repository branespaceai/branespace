import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.web_shell.runtime_support import RuntimeHost
from tests.unit.release.web_shell_distribution.test_web_shell_compatibility import (
    _desktop_input_fixture,
)
from tools.web_shell.delivery.macos_installer import render_installer
from tools.web_shell.delivery.macos_release import DeliveryError, release_coordinates

from .fixtures import COMMAND_FIXTURE, coordinates


class MacOSReleaseCoordinatesTests(unittest.TestCase):
    def test_v2_projects_native_desktop_inputs_and_refuses_the_legacy_envelope(self):
        raw, _, _ = coordinates(bounded=True)
        record = json.loads(raw)
        lock, _, _ = _desktop_input_fixture(
            RuntimeHost("macos", "27.0.1", "arm64", "CPython", "3.14.5")
        )
        record["core"]["compatibility_lock_sha256"] = "sha256:" + hashlib.sha256(lock).hexdigest()
        raw = json.dumps(record).encode()
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        release = release_coordinates(raw, lock, expected_digest=digest, bundle_build=17)
        self.assertEqual(release.version, "0.1.0rc1")
        self.assertEqual(release.os_version, "27.0")
        record["schema_id"] = "branespace.web_shell_compatibility.v1"
        record["schema_version"] = 1
        raw = json.dumps(record).encode()
        with self.assertRaises(DeliveryError):
            release_coordinates(
                raw,
                lock,
                expected_digest="sha256:" + hashlib.sha256(raw).hexdigest(),
                bundle_build=17,
            )

    def test_v2_projects_authenticated_bounds_without_rewriting_tested_host(self):
        record, lock, digest = coordinates(bounded=True)
        release = release_coordinates(record, lock, expected_digest=digest, bundle_build=17)
        self.assertEqual(release.os_version, "27.0")
        self.assertEqual(release.os_maximum_exclusive, "28.0")
        self.assertEqual(release.plist_values()["LSMinimumSystemVersion"], "27.0")
        self.assertEqual(release.plist_values()["BranespaceRuntimeAdmission"], "bounded-v2")
        self.assertEqual(json.loads(lock)["qualified_host"]["operating_system_version"], "27.0.1")

    def test_labels_retain_prerelease_and_exact_compatibility_identity(self):
        record, lock, digest = coordinates()
        value = release_coordinates(record, lock, expected_digest=digest, bundle_build=17)
        self.assertEqual(
            value.plist_values(),
            {
                "CFBundleShortVersionString": "0.1.0",
                "CFBundleVersion": "17",
                "BranespaceReleaseVersion": "0.1.0rc1",
                "BranespaceArchitecture": "arm64",
                "BranespaceTargetOSVersion": "27.0.1",
                "LSMinimumSystemVersion": "27.0.1",
                "BranespaceCompatibilitySHA256": digest,
            },
        )

    def test_changed_record_or_lock_cannot_supply_labels(self):
        record, lock, digest = coordinates()
        for first, second in ((record + b" ", lock), (record, lock + b" ")):
            with self.subTest(record=first), self.assertRaises(DeliveryError):
                release_coordinates(first, second, expected_digest=digest, bundle_build=1)

    def test_host_mismatch_and_duplicate_fields_are_rejected(self):
        record, lock, _ = coordinates()
        for bad in (
            record.replace(b'"arm64"', b'"x86_64"'),
            record.replace(b'"schema_version": 1', b'"schema_version": 1, "schema_version": 1'),
        ):
            with self.subTest(record=bad), self.assertRaises(DeliveryError):
                release_coordinates(
                    bad,
                    lock,
                    expected_digest="sha256:" + hashlib.sha256(bad).hexdigest(),
                    bundle_build=1,
                )

    def test_build_number_is_explicit_and_versions_are_bounded(self):
        record, lock, digest = coordinates()
        for build in (0, -1, True, 10000, "1"):
            with self.subTest(build=build), self.assertRaises(DeliveryError):
                release_coordinates(record, lock, expected_digest=digest, bundle_build=build)
        record, lock, digest = coordinates(version="0.1.0;echo unsafe")
        with self.assertRaises(DeliveryError):
            release_coordinates(record, lock, expected_digest=digest, bundle_build=1)


class MacOSInstallerTests(unittest.TestCase):
    bounded = False

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        record, lock, digest = coordinates(bounded=self.bounded)
        self.release = release_coordinates(record, lock, expected_digest=digest, bundle_build=17)
        self.image = self.root / "release.dmg"
        self.image.write_bytes(b"inert image fixture\n")
        self.state = {
            "root": str(self.root),
            "image": str(self.image),
            "record": record.decode(),
            "plist": {"CFBundleIdentifier": "ai.branespace.desktop", **self.release.plist_values()},
            "journal": str(self.root / "journal.jsonl"),
            "opened": str(self.root / "opened"),
        }
        self.state_path = self.root / "state.json"
        self.script = self.root / "install.sh"
        body = self.render()
        fixture_bin = self.root / "os commands"
        fixture_bin.mkdir()
        # Only this test copy substitutes OS commands. The shipped script has
        # absolute OS tool paths and no environment/flag to bypass verification.
        commands = {
            "/usr/bin/": (
                "uname",
                "id",
                "sw_vers",
                "stat",
                "mktemp",
                "curl",
                "codesign",
                "hdiutil",
                "plutil",
                "open",
            ),
            "/usr/sbin/": ("sysctl", "spctl"),
        }
        for prefix, names in commands.items():
            for name in names:
                command = fixture_bin / name
                command.write_text("#!" + sys.executable + "\n" + COMMAND_FIXTURE)
                command.chmod(0o700)
                body = body.replace(prefix + name, shlex.quote(str(command)))
        self.script.write_text(body)

    def render(self, **overrides):
        args = {
            "release": self.release,
            "image": self.image,
            "image_url": "https://example.invalid/releases/0.1.0rc1/macos-arm64.dmg",
            "team_id": "A1B2C3D4E5",
        }
        return render_installer(**(args | overrides))

    def test_v2_installer_uses_numeric_patch_bounds_before_any_download(self):
        self.bounded = True
        self.setUp()
        for observed in ("27.0", "27.0.1", "27.0.99", "27.10.0"):
            self.state["os_version"] = observed
            with self.subTest(observed=observed):
                result = self.run_script("--verify-only")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(Path(self.state["opened"]).exists())
        for observed in ("26.99.0", "28.0", "28.0.1", "27.00", "27.0beta", "", "27.0.1.1.1"):
            Path(self.state["journal"]).unlink(missing_ok=True)
            self.state["os_version"] = observed
            with self.subTest(observed=observed):
                self.assert_no_candidate(self.run_script())
                self.assertNotIn("curl", [event[0] for event in self.journal()])
                self.assertNotIn("mktemp", [event[0] for event in self.journal()])

    def test_v2_installer_requires_matching_signed_app_support_labels(self):
        self.bounded = True
        self.setUp()
        for key, replacement in (
            ("BranespaceRuntimeAdmission", "legacy"),
            ("BranespaceOSMaximumExclusive", "99.0"),
            ("LSMinimumSystemVersion", "26.0"),
        ):
            with self.subTest(key=key):
                old = self.state["plist"][key]
                self.state["plist"][key] = replacement
                self.assert_no_candidate(self.run_script())
                self.state["plist"][key] = old

    def run_script(self, *arguments):
        self.state_path.write_text(json.dumps(self.state))
        return subprocess.run(
            ["/bin/bash", str(self.script), *arguments],
            capture_output=True,
            env={"PATH": "/invalid", "DELIVERY_FIXTURE": str(self.state_path)},
            timeout=15,
        )

    def journal(self):
        path = Path(self.state["journal"])
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def assert_no_candidate(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(Path(self.state["opened"]).exists())

    def test_complete_flow_authenticates_container_and_app_before_waiting_for_native_ui(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        events = self.journal()
        open_index = next(i for i, event in enumerate(events) if event[0] == "open")
        self.assertEqual(len([event for event in events[:open_index] if event[0] == "codesign"]), 2)
        self.assertEqual(
            len([event for event in events[:open_index] if event[:2] == ["spctl", "--assess"]]), 2
        )
        self.assertEqual(events[open_index][1:3], ["-n", "-W"])
        self.assertEqual(events[-1][:2], ["hdiutil", "detach"])
        self.assertFalse(list(self.root.glob("installer-*")))
        request = next(event for event in events if event[0] == "curl")
        self.assertEqual(request[1], "--disable")  # Ignore ambient curl configuration.
        self.assertIn("=https", request)
        self.assertNotIn("--location", request)
        self.assertNotIn("--insecure", request)

    def test_verify_only_does_not_open_or_install(self):
        result = self.run_script("--verify-only", "--image", str(self.image))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(Path(self.state["opened"]).exists())
        self.assertNotIn("curl", [event[0] for event in self.journal()])

    @unittest.skipUnless(sys.platform == "darwin", "native Apple requirement compiler")
    def test_inline_signing_requirements_parse_as_native_expressions(self):
        result = self.run_script("--verify-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        signatures = [event for event in self.journal() if event[0] == "codesign"]
        self.assertEqual(len(signatures), 2)
        for event in signatures:
            requirement = event[event.index("-R") + 1]
            # Both csreq and codesign otherwise interpret the argument as a filename.
            compiled = subprocess.run(
                ["/usr/bin/csreq", "-r", requirement, "-t"],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            self.assertIn(b"certificate leaf[subject.OU] = A1B2C3D4E5", compiled.stdout)

    def test_wrong_image_bytes_fail_before_native_parsing(self):
        self.image.write_bytes(b"changed image bytes\n")
        result = self.run_script("--image", str(self.image))
        self.assert_no_candidate(result)
        self.assertNotIn("codesign", [event[0] for event in self.journal()])
        self.assertNotIn("hdiutil", [event[0] for event in self.journal()])

    def test_each_native_verification_failure_prevents_launch(self):
        for change in (
            {"image_signature": "reject"},
            {"app_signature": "reject"},
            {"assessment_error": True},
            {"authority": "Developer ID"},
            {"verdict": False},
            {"changed_record": True},
            {"missing_app": True},
            {"attach_error": True},
        ):
            with self.subTest(change=change):
                self.state.update(change)
                self.assert_no_candidate(self.run_script())
                for key in change:
                    self.state.pop(key)

    def test_every_signed_release_coordinate_must_match_the_requested_one(self):
        for key in tuple(self.state["plist"]):
            if key in {"CFBundleShortVersionString", "LSMinimumSystemVersion"}:
                continue  # Presentation labels are not independent release authority.
            with self.subTest(key=key):
                original = self.state["plist"][key]
                self.state["plist"][key] = "different"
                self.assert_no_candidate(self.run_script())
                self.state["plist"][key] = original

    def test_wrong_host_disabled_gatekeeper_or_root_fail_before_download(self):
        for change in (
            {"machine": "x86_64", "arm64": 0},
            {"os_version": "27.0"},
            {"policy": "assessments disabled"},
            {"uid": 0},
        ):
            with self.subTest(change=change):
                self.state.update(change)
                Path(self.state["journal"]).unlink(missing_ok=True)
                self.assert_no_candidate(self.run_script())
                self.assertNotIn("curl", [event[0] for event in self.journal()])
                for key in change:
                    self.state.pop(key)

    def test_partial_download_or_redirect_fails_before_signature_inspection(self):
        for change in ({"download_error": True}, {"http_status": "302"}):
            with self.subTest(change=change):
                self.state.update(change)
                Path(self.state["journal"]).unlink(missing_ok=True)
                self.assert_no_candidate(self.run_script())
                self.assertNotIn("codesign", [event[0] for event in self.journal()])
                for key in change:
                    self.state.pop(key)

    def test_uncertain_detachment_retains_work_and_fails(self):
        self.state["detach_error"] = True
        result = self.run_script("--verify-only")
        self.assert_no_candidate(result)
        self.assertIn(b"Retained files", result.stderr)
        self.assertEqual(len(list(self.root.glob("installer-*"))), 1)

    def test_renderer_rejects_unsafe_urls_missing_identity_and_nonregular_inputs(self):
        for url in (
            "http://example.invalid/a.dmg",
            "https://user:pass@example.invalid/a.dmg",
            "https://example.invalid/../a.dmg",
            "https://example.invalid/a.dmg?q=secret",
            "https://example.invalid/a.dmg#fragment",
        ):
            with self.subTest(url=url), self.assertRaises(DeliveryError):
                self.render(image_url=url)
        with self.assertRaises(DeliveryError):
            self.render(team_id="")
        fifo = self.root / "pipe.dmg"
        os.mkfifo(fifo)
        with self.assertRaises(DeliveryError):
            self.render(image=fifo)
        link = self.root / "link.dmg"
        link.symlink_to(self.image)
        with self.assertRaises(OSError):
            self.render(image=link)

    def test_rendered_shell_has_no_syntax_errors(self):
        result = subprocess.run(
            ["/bin/bash", "-n"], input=self.render().encode(), capture_output=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class MacOSInstallerCommandTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        record, lock, self.digest = coordinates()
        self.release = self.root / "release"
        self.release.mkdir()
        (self.release / "shell-compatibility.json").write_bytes(record)
        (self.release / "compatibility-lock.json").write_bytes(lock)
        self.image = self.root / "final notarized image.dmg"
        self.image.write_bytes(b"inert final-image fixture")
        self.helper = self.root / "BranespaceCLI"
        self.helper.write_bytes(b"inert independently signed helper fixture")
        self.output = self.root / "install.sh"
        self.tool = (
            Path(__file__).resolve().parents[5] / "tools/web_shell/delivery/macos_installer.py"
        )

    def command(self, *extra):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                str(self.tool),
                "--release",
                str(self.release),
                "--expected-compatibility-sha256",
                self.digest,
                "--bundle-build",
                "17",
                "--image",
                str(self.image),
                "--image-url",
                "https://example.invalid/downloads/0.1.0rc1/macos-27.0.1/arm64/17/Branespace.dmg",
                "--team-id",
                "A1B2C3D4E5",
                "--output",
                str(self.output),
                *extra,
            ],
            cwd=self.root,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_package_option_renders_exact_final_image_and_native_helper_pins(self):
        result = self.command("--package-helper", str(self.helper))
        self.assertEqual(result.returncode, 0, result.stderr)
        body = self.output.read_text()
        self.assertIn(
            "readonly IMAGE_SHA256=" + hashlib.sha256(self.image.read_bytes()).hexdigest(), body
        )
        self.assertIn(
            "readonly HELPER_SHA256=" + hashlib.sha256(self.helper.read_bytes()).hexdigest(), body
        )
        self.assertIn("package-apply", body)
        self.assertIn("macOS administrator authorization", body)
        self.assertNotIn("/usr/bin/open -n -W", body)
        self.assertNotIn("# ROOT_RELEASE_PINS", body)
        syntax = subprocess.run(
            ["/bin/bash", "-n", str(self.output)], capture_output=True, text=True, timeout=5
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        self.assertEqual(self.helper.read_bytes(), b"inert independently signed helper fixture")

    def test_omitting_package_option_preserves_interactive_installer_mode(self):
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stderr)
        body = self.output.read_text()
        self.assertIn("/usr/bin/open -n -W", body)
        self.assertNotIn("readonly HELPER_SHA256=", body)

    def test_missing_or_linked_helper_creates_no_script(self):
        linked = self.root / "linked-helper"
        linked.symlink_to(self.helper)
        for helper in (self.root / "missing-helper", linked):
            with self.subTest(helper=helper):
                self.assertNotEqual(self.command("--package-helper", str(helper)).returncode, 0)
                self.assertFalse(self.output.exists())

    def test_existing_script_is_preserved(self):
        self.output.write_bytes(b"existing operator input")
        self.assertNotEqual(self.command("--package-helper", str(self.helper)).returncode, 0)
        self.assertEqual(self.output.read_bytes(), b"existing operator input")

    def test_changed_compatibility_record_cannot_render_package_script(self):
        with (self.release / "shell-compatibility.json").open("ab") as stream:
            stream.write(b" ")
        self.assertNotEqual(self.command("--package-helper", str(self.helper)).returncode, 0)
        self.assertFalse(self.output.exists())
