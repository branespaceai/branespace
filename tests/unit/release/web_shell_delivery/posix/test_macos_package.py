import hashlib
import json
import platform
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.posix.fixtures import coordinates
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import macos_package
from tools.web_shell.delivery.macos_release import release_coordinates
from tools.web_shell.distribution.desktop_app import AppBuildError, check_prepared_starter_inventory
from tools.web_shell.distribution.desktop_runtime import (
    payload_inventory,
    runtime_inventory,
)
from tools.web_shell.distribution.macos_python import DeveloperID


@unittest.skipUnless(sys.platform == "darwin", "macOS package preparation")
class MacPackagePreparationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "Input app.app"
        self.resources = self.app / "Contents/Resources"
        self.runtime = self.resources / "runtime"
        self.output = self.root / "output"
        self.signing = DeveloperID("A" * 40, "A1B2C3D4E5")
        record, lock, self.digest = coordinates(architecture=platform.machine())
        release = release_coordinates(record, lock, expected_digest=self.digest, bundle_build=7)
        self.write(self.resources / "release/shell-compatibility.json", record)
        self.write(self.resources / "release/compatibility-lock.json", lock)
        self.write(
            self.resources / "desktop.json",
            json.dumps(
                {
                    "schema": macos_package.APP_SCHEMA,
                    "compatibility_sha256": self.digest,
                }
            ).encode(),
        )
        self.write(
            self.app / "Contents/Info.plist",
            plistlib.dumps(
                {
                    "CFBundleIdentifier": macos_package.APP_ID,
                    "CFBundleExecutable": "Branespace",
                    "CFBundlePackageType": "APPL",
                    **release.plist_values(),
                }
            ),
        )
        starter = b"starter fixture"
        self.write(self.resources / "starter-plugins.json", starter)
        for relative in (
            "Python",
            "bin/python3.14",
            "Resources/Python.app/Contents/MacOS/Python",
            "Frameworks/Tcl.framework/Tcl",
            "Frameworks/Tk.framework/Tk",
        ):
            self.write(self.runtime / relative, b"\xcf\xfa\xed\xfesigned runtime", executable=True)
        self.marker = self.runtime / "desktop-runtime.json"
        self.write(
            self.marker,
            json.dumps(
                {
                    "schema": "branespace.desktop_runtime_preparation.v1",
                    "release_qualified": False,
                    "starter_inventory_sha256": hashlib.sha256(starter).hexdigest(),
                    "python_signing": {
                        "certificate_sha1": self.signing.certificate_sha1,
                        "team_id": self.signing.team_id,
                    },
                    "files": runtime_inventory(self.runtime),
                }
            ).encode(),
        )
        for name in ("Branespace", "BranespaceCLI"):
            self.write(
                self.app / "Contents/MacOS" / name,
                b"\xcf\xfa\xed\xfeunsigned launcher",
                executable=True,
            )
        self.original = payload_inventory(self.app)
        self.sign = self.enterContext(
            patch.object(DeveloperID, "sign", autospec=True, side_effect=self.seal)
        )
        self.verify = self.enterContext(patch.object(DeveloperID, "verify", autospec=True))
        self.signature = self.enterContext(
            patch.object(DeveloperID, "verify_signature", autospec=True)
        )
        self.execute = self.enterContext(patch.object(macos_package, "verify_app"))
        self.command = self.enterContext(
            patch.object(macos_package, "run_step", side_effect=self.native)
        )

    def write(self, path, contents, *, executable=False):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_bytes(contents)
        path.chmod(0o700 if executable else 0o600)

    def seal(self, _identity, path, **kwargs):
        if path.suffix == ".app":
            self.write(path / "Contents/_CodeSignature/CodeResources", b"outer seal")
        else:
            path.write_bytes(path.read_bytes() + b" signed")

    def native(self, command, *, workspace, label, **kwargs):
        if label == "create-image":
            self.assertEqual(command[:2], ["/usr/bin/hdiutil", "create"])
            self.assertNotIn("-ov", command)
            self.write(Path(command[-1]), b"inert image fixture")
        if label == "sign-image":
            self.assertTrue(kwargs["user_keychain"])
            self.assertEqual(command[command.index("--identifier") + 1], macos_package.IMAGE_ID)
            self.assertIn("--timestamp", command)
        if label == "describe-image":
            (workspace / (label + ".log")).write_text("Timestamp=fixture\n")
        return b""

    def prepare(self):
        return macos_package.prepare_package(
            app=self.app,
            output=self.output,
            expected_digest=self.digest,
            bundle_build=7,
            signing=self.signing,
        )

    def assert_failed_privately(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(payload_inventory(self.app), self.original)
        workspaces = list(self.root.glob(".macos-package-*"))
        self.assertEqual(len(workspaces), 1)
        self.assertTrue((workspaces[0] / "failure.json").is_file())
        self.assertEqual(workspaces[0].stat().st_mode & 0o777, 0o700)

    def test_package_preserves_source_and_runtime_and_does_not_claim_notarization(self):
        # Exercise the package's seal on a specific owner, using the ordinary
        # distribution parser against the matching v2 compatibility envelope.
        record, lock, _ = coordinates(architecture=platform.machine(), bounded=True)
        lock = json.dumps(
            json.loads(lock)
            | {"schema_id": "branespace.release_compatibility_lock.v1", "schema_version": 1}
        ).encode()
        record = json.loads(record)
        record["core"]["compatibility_lock_sha256"] = "sha256:" + hashlib.sha256(lock).hexdigest()
        record = json.dumps(record).encode()
        self.digest = "sha256:" + hashlib.sha256(record).hexdigest()
        coordinates_now = release_coordinates(
            record, lock, expected_digest=self.digest, bundle_build=7
        )
        (self.resources / "release/shell-compatibility.json").write_bytes(record)
        (self.resources / "release/compatibility-lock.json").write_bytes(lock)
        (self.resources / "desktop.json").write_text(
            json.dumps({"schema": macos_package.APP_SCHEMA, "compatibility_sha256": self.digest})
        )
        info = self.app / "Contents/Info.plist"
        info.write_bytes(
            plistlib.dumps(plistlib.loads(info.read_bytes()) | coordinates_now.plist_values())
        )
        distribution = json.dumps(
            {
                "schema": "branespace.application_distribution.v1",
                "origin": "https://branespace.ai",
                "channel": "production",
                "track": "stable",
                "platform": "macos",
                "installation_owner": "homebrew",
                "architecture": coordinates_now.architecture,
                "revision": 7,
                "version": coordinates_now.version,
                "compatibility_sha256": self.digest,
            }
        ).encode()
        self.write(self.resources / "distribution.json", distribution)
        source_link = self.resources / "starter-link"
        source_link.symlink_to("starter-plugins.json")
        source_link.chmod(0o700, follow_symlinks=False)
        notice = self.resources / "notice"
        self.write(notice, b"immutable notice")
        notice.chmod(0o400)
        self.original = payload_inventory(self.app)
        image = self.prepare()
        prepared = image.parent
        app = prepared / "Branespace.app"
        report = json.loads((prepared / "package.json").read_bytes())
        self.assertEqual(image.read_bytes(), b"inert image fixture")
        self.assertEqual(payload_inventory(self.app), self.original)
        public = app / "Contents/Resources"
        link = public / "starter-link"
        self.assertEqual(link.readlink(), Path("starter-plugins.json"))
        self.assertEqual(source_link.lstat().st_mode & 0o777, 0o700)
        self.assertEqual(link.lstat().st_mode & 0o777, 0o755)
        link.chmod(0o700, follow_symlinks=False)
        with self.assertRaisesRegex(ReleaseValidationError, "inaccessible to installed users"):
            macos_package.distribution_modes(app)
        link.chmod(0o755, follow_symlinks=False)
        for name, old in payload_inventory(self.resources).items():
            path = public / name
            if "mode" in old:
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), old["sha256"])
                expected = 0o444 | (old["mode"] & 0o200) | (0o111 if old["mode"] & 0o111 else 0)
                self.assertEqual(path.stat().st_mode & 0o777, expected)
            elif "directory" in old:
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)
        self.assertEqual(app.stat().st_mode & 0o777, 0o755)
        self.assertEqual((app / "Contents/MacOS/BranespaceCLI").stat().st_mode & 0o777, 0o755)
        self.assertEqual(
            (app / "Contents/_CodeSignature/CodeResources").stat().st_mode & 0o777, 0o644
        )
        self.assertEqual(
            (public / "runtime/desktop-runtime.json").read_bytes(), self.marker.read_bytes()
        )
        check_prepared_starter_inventory(public / "runtime", public, shared=True)
        interpreter = public / "runtime/bin/python3.14"
        interpreter.chmod(0o644)
        with self.assertRaisesRegex(AppBuildError, "recorded file inventory"):
            check_prepared_starter_inventory(public / "runtime", public, shared=True)
        interpreter.chmod(0o755)
        self.assertEqual(
            plistlib.loads((app / "Contents/Info.plist").read_bytes())["BranespaceDeveloperTeamID"],
            self.signing.team_id,
        )
        self.assertFalse(report["release_qualified"])
        self.assertFalse(report["publication_eligible"])
        self.assertEqual(report["notarization"], "not_submitted")
        self.assertEqual(report["image_sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
        self.assertEqual(report["distribution_sha256"], hashlib.sha256(distribution).hexdigest())
        self.assertEqual(report["installation_owner"], "homebrew")
        self.assertEqual(
            report["package_helper"], payload_inventory(app)["Contents/MacOS/BranespaceCLI"]
        )
        self.assertEqual(
            [call.args[1].name for call in self.sign.call_args_list],
            ["Branespace", "BranespaceCLI", "Branespace.app"],
        )
        for call in self.sign.call_args_list:
            self.assertFalse(call.args[1].is_relative_to(self.app))
        self.assertEqual(self.execute.call_count, 2)
        self.assertTrue(any(call.kwargs.get("deep") for call in self.signature.call_args_list))

    def test_changed_runtime_fails_before_signing_or_executing(self):
        (self.runtime / "Python").write_bytes(b"modified")
        with self.assertRaisesRegex(AppBuildError, "inventory"):
            self.prepare()
        self.sign.assert_not_called()
        self.execute.assert_not_called()
        self.command.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_unsigned_preparation_is_not_silently_resigned(self):
        record = json.loads(self.marker.read_bytes())
        record["python_signing"] = None
        self.marker.write_text(json.dumps(record))
        self.original = payload_inventory(self.app)
        with self.assertRaisesRegex(ReleaseValidationError, "private diagnostics"):
            self.prepare()
        self.sign.assert_not_called()
        self.execute.assert_not_called()
        self.assert_failed_privately()

    def test_native_image_outside_runtime_is_rejected(self):
        self.write(self.resources / "unexpected.dylib", b"\xcf\xfa\xed\xfeunexpected")
        self.original = payload_inventory(self.app)
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.sign.assert_not_called()
        self.execute.assert_not_called()
        self.assert_failed_privately()

    def test_runtime_signature_failure_precedes_candidate_execution(self):
        self.verify.side_effect = ReleaseValidationError("wrong native signer")
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.sign.assert_not_called()
        self.execute.assert_not_called()
        self.assert_failed_privately()

    def test_outer_sealing_cannot_change_prepared_resources(self):
        def changed(identity, path, **kwargs):
            self.seal(identity, path, **kwargs)
            if path.suffix == ".app":
                (path / "Contents/Resources/runtime/Python").write_bytes(b"resigned")

        self.sign.side_effect = changed
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.execute.assert_not_called()
        self.command.assert_not_called()
        self.assert_failed_privately()

    def test_failed_image_build_retains_diagnostics_and_publishes_nothing(self):
        self.command.side_effect = ReleaseValidationError("create-image failed")
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.assert_failed_privately()

    def test_outer_seal_cannot_add_a_resource_named_like_the_runtime_inventory(self):
        def changed(identity, path, **kwargs):
            self.seal(identity, path, **kwargs)
            if path.suffix == ".app":
                self.write(path / "Contents/Resources/desktop-runtime.json", b"unexpected")

        self.sign.side_effect = changed
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.execute.assert_not_called()
        self.command.assert_not_called()
        self.assert_failed_privately()

    def test_missing_disk_image_timestamp_never_publishes_a_package(self):
        def native(command, *, workspace, label, **kwargs):
            self.native(command, workspace=workspace, label=label, **kwargs)
            if label == "describe-image":
                (workspace / (label + ".log")).write_text("Signature=adhoc\n")
            return b""

        self.command.side_effect = native
        with self.assertRaises(ReleaseValidationError):
            self.prepare()
        self.assert_failed_privately()

    def test_wrong_coordinates_fail_before_any_signing(self):
        info_path = self.app / "Contents/Info.plist"
        info = plistlib.loads(info_path.read_bytes())
        info["CFBundleVersion"] = "8"
        info_path.write_bytes(plistlib.dumps(info))
        with self.assertRaisesRegex(ReleaseValidationError, "coordinates"):
            self.prepare()
        self.sign.assert_not_called()
        self.execute.assert_not_called()

    def test_existing_output_is_preserved(self):
        self.output.mkdir()
        sentinel = self.output / "existing"
        sentinel.write_bytes(b"preserve")
        with self.assertRaisesRegex(ReleaseValidationError, "new absolute"):
            self.prepare()
        self.assertEqual(sentinel.read_bytes(), b"preserve")
        self.sign.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "macOS notarization preparation")
class MacNotarizationPreparationTests(unittest.TestCase):
    def setUp(self):
        from tools.web_shell.delivery import macos_notarization

        self.tool = macos_notarization
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.image = self.root / "original.dmg"
        self.original = b"inert signed disk-image fixture"
        self.image.write_bytes(self.original)
        self.image.chmod(0o600)
        self.digest = hashlib.sha256(self.original).hexdigest()
        self.attempt = self.root / "attempt"
        self.output = self.root / "finished"
        self.signing = DeveloperID("A" * 40, "A1B2C3D4E5")
        self.identity = "12345678-1234-4234-8234-123456789abc"
        self.status = "Accepted"
        self.log = {
            "jobId": self.identity,
            "status": "Accepted",
            "sha256": self.digest,
            "issues": None,
        }
        self.verdict = {
            "assessment:verdict": True,
            "assessment:authority": {"assessment:authority:source": "Notarized Developer ID"},
        }
        self.calls = []
        self.verify = self.enterContext(patch.object(DeveloperID, "verify_signature"))
        self.native = self.enterContext(patch.object(self.tool, "_call", side_effect=self.command))

    def command(self, arguments, **options):
        self.calls.append(arguments)
        if arguments[1:3] == ["notarytool", "submit"]:
            self.assertIn("--no-wait", arguments)
            self.assertIn("--keychain-profile", arguments)
            self.assertNotIn("--password", arguments)
            return json.dumps({"id": self.identity}).encode()
        if arguments[1:3] == ["notarytool", "info"]:
            self.assertEqual(arguments[3], self.identity)
            return json.dumps({"id": self.identity, "status": self.status}).encode()
        if arguments[1:3] == ["notarytool", "log"]:
            self.assertEqual(arguments[3], self.identity)
            return json.dumps(self.log).encode()
        if arguments[1:3] == ["stapler", "staple"]:
            Path(arguments[-1]).write_bytes(self.original + b" ticket")
            return b"stapled"
        if arguments[1:3] == ["stapler", "validate"]:
            return b"validated"
        if arguments == ["/usr/sbin/spctl", "--status"]:
            return b"assessments enabled\n"
        if arguments[0] == "/usr/sbin/spctl" and "--raw" in arguments:
            return plistlib.dumps(self.verdict)
        raise AssertionError(arguments)

    def submit(self):
        return self.tool.submit(
            image=self.image,
            expected_sha256=self.digest,
            attempt=self.attempt,
            signing=self.signing,
            profile="fixture-notary",
        )

    def test_submit_inspect_finish_preserves_original_and_pins_stapled_bytes(self):
        self.assertEqual(self.submit()["id"], self.identity)
        self.assertEqual(self.tool.inspect(self.attempt)["status"], "Accepted")
        result = self.tool.finish(attempt=self.attempt, output=self.output)
        self.assertEqual(result["state"], "stapled_verified")
        self.assertFalse(result["release_qualified"])
        self.assertFalse(result["publication_eligible"])
        self.assertEqual(result["submitted_image"]["sha256"], self.digest)
        self.assertEqual(
            result["image"]["sha256"], hashlib.sha256(self.original + b" ticket").hexdigest()
        )
        self.assertEqual(self.image.read_bytes(), self.original)
        self.assertEqual((self.attempt / "submitted.dmg").read_bytes(), self.original)
        self.assertEqual((self.output / "result.json").stat().st_mode & 0o777, 0o600)
        self.assertEqual(sum(args[1:3] == ["notarytool", "submit"] for args in self.calls), 1)

    def test_existing_attempt_cannot_resubmit_and_remains_unchanged(self):
        self.submit()
        before = (self.attempt / "submission.json").read_bytes()
        self.native.reset_mock()
        with self.assertRaises(FileExistsError):
            self.submit()
        self.native.assert_not_called()
        self.assertEqual((self.attempt / "submission.json").read_bytes(), before)

    def test_uncertain_submission_is_retained_and_never_replayed(self):
        self.native.side_effect = ReleaseValidationError("native response unavailable")
        with self.assertRaises(ReleaseValidationError):
            self.submit()
        self.assertEqual(self.native.call_count, 1)
        self.assertTrue((self.attempt / "submission-intent.json").is_file())
        self.assertEqual(
            json.loads((self.attempt / "submission-unknown.json").read_bytes())["state"],
            "outcome_unknown",
        )
        self.assertFalse((self.attempt / "submission.json").exists())
        with self.assertRaises(FileNotFoundError):
            self.tool.inspect(self.attempt)
        with self.assertRaises(FileExistsError):
            self.submit()
        self.assertEqual(self.native.call_count, 1)

    def test_malformed_submission_response_is_not_an_absent_external_effect(self):
        self.native.return_value = b'{"id":"bad","account":"not retained"}'
        self.native.side_effect = None
        with self.assertRaises(ReleaseValidationError):
            self.submit()
        self.assertTrue((self.attempt / "submission-unknown.json").is_file())
        self.assertNotIn(b"not retained", (self.attempt / "submission-unknown.json").read_bytes())

    def test_changed_or_unsafe_source_never_contacts_apple(self):
        for kind in ("digest", "symlink", "writable", "hardlink"):
            with self.subTest(kind=kind):
                source = self.root / f"{kind}.dmg"
                if kind == "symlink":
                    source.symlink_to(self.image)
                elif kind == "hardlink":
                    source.hardlink_to(self.image)
                else:
                    source.write_bytes(b"changed" if kind == "digest" else self.original)
                    source.chmod(0o666 if kind == "writable" else 0o600)
                try:
                    with self.assertRaises((OSError, ReleaseValidationError)):
                        self.tool.submit(
                            image=source,
                            expected_sha256=self.digest,
                            attempt=self.root / kind,
                            signing=self.signing,
                            profile="fixture-notary",
                        )
                finally:
                    source.unlink()
        self.native.assert_not_called()
        self.verify.assert_not_called()

    def test_signature_failure_or_input_mutation_prevents_submission(self):
        self.verify.side_effect = ReleaseValidationError("signature differs")
        with self.assertRaises(ReleaseValidationError):
            self.submit()
        self.native.assert_not_called()
        self.assertFalse((self.attempt / "submission-intent.json").exists())
        self.attempt = self.root / "changed-attempt"
        self.verify.side_effect = lambda path, **kw: path.write_bytes(b"different image")
        with self.assertRaises(ReleaseValidationError):
            self.submit()
        self.native.assert_not_called()

    def test_pending_or_rejected_job_never_staples_or_resubmits(self):
        self.submit()
        for status in ("In Progress", "Invalid", "Rejected"):
            with self.subTest(status=status):
                self.status = status
                self.calls.clear()
                with self.assertRaises(ReleaseValidationError):
                    self.tool.finish(attempt=self.attempt, output=self.output)
                self.assertFalse(self.output.exists())
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.calls[0][1:3], ["notarytool", "info"])

    def test_acceptance_must_bind_the_same_job_and_original_digest(self):
        self.submit()
        original = dict(self.log)
        for key, value in (
            ("jobId", "different"),
            ("sha256", "0" * 64),
            ("status", "Invalid"),
            ("issues", "bad"),
        ):
            with self.subTest(key=key):
                self.log = {**original, key: value}
                with self.assertRaises(ReleaseValidationError):
                    self.tool.finish(attempt=self.attempt, output=self.output)
                self.assertFalse(self.output.exists())

    def test_changed_retained_input_prevents_any_status_lookup(self):
        self.submit()
        self.native.reset_mock()
        (self.attempt / "submitted.dmg").write_bytes(b"changed")
        with self.assertRaises(ReleaseValidationError):
            self.tool.inspect(self.attempt)
        self.native.assert_not_called()

    def test_stapling_failure_keeps_partial_output_without_a_success_receipt(self):
        self.submit()

        def native(arguments, **options):
            value = self.command(arguments, **options)
            if arguments[1:3] == ["stapler", "staple"]:
                raise ReleaseValidationError("stapler response lost")
            return value

        self.native.side_effect = native
        with self.assertRaises(ReleaseValidationError):
            self.tool.finish(attempt=self.attempt, output=self.output)
        self.assertTrue((self.output / "Branespace.dmg").exists())
        self.assertTrue((self.output / "stapling-intent.json").exists())
        self.assertFalse((self.output / "result.json").exists())
        with self.assertRaises(FileExistsError):
            self.tool.finish(attempt=self.attempt, output=self.output)
        self.assertEqual(sum(args[1:3] == ["notarytool", "submit"] for args in self.calls), 1)

    def test_gatekeeper_false_or_untyped_verdict_never_publishes_success(self):
        self.submit()
        for value in (False, "true", 1):
            with self.subTest(value=value):
                self.verdict["assessment:verdict"] = value
                output = self.root / ("verdict-" + str(value))
                with self.assertRaises(ReleaseValidationError):
                    self.tool.finish(attempt=self.attempt, output=output)
                self.assertFalse((output / "result.json").exists())

    def test_changed_image_during_gatekeeper_verification_has_no_success_receipt(self):
        self.submit()

        def native(arguments, **options):
            value = self.command(arguments, **options)
            if "--raw" in arguments:
                Path(arguments[-1]).write_bytes(b"changed after signature verification")
            return value

        self.native.side_effect = native
        with self.assertRaises(ReleaseValidationError):
            self.tool.finish(attempt=self.attempt, output=self.output)
        self.assertFalse((self.output / "result.json").exists())

    def test_disabled_or_malformed_gatekeeper_has_no_success_receipt(self):
        self.submit()
        for index, verdict in enumerate(
            (
                [],
                {"assessment:verdict": True},
                {"assessment:verdict": True, "assessment:authority": []},
            )
        ):
            with self.subTest(verdict=verdict):
                self.verdict = verdict
                output = self.root / f"malformed-{index}"
                with self.assertRaises(ReleaseValidationError):
                    self.tool.finish(attempt=self.attempt, output=output)
                self.assertFalse((output / "result.json").exists())

        def disabled(arguments, **options):
            if arguments == ["/usr/sbin/spctl", "--status"]:
                return b"assessments disabled\n"
            return self.command(arguments, **options)

        self.native.side_effect = disabled
        with self.assertRaises(ReleaseValidationError):
            self.tool.finish(attempt=self.attempt, output=self.output)
        self.assertFalse((self.output / "result.json").exists())
