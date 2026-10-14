import hashlib
import json
import platform
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.unit.release.web_shell_delivery.fixtures import coordinates
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery import macos_package
from tools.web_shell.delivery.macos_release import release_coordinates
from tools.web_shell.distribution.desktop_app import AppBuildError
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
        image = self.prepare()
        prepared = image.parent
        app = prepared / "Branespace.app"
        report = json.loads((prepared / "package.json").read_bytes())
        self.assertEqual(image.read_bytes(), b"inert image fixture")
        self.assertEqual(payload_inventory(self.app), self.original)
        self.assertEqual(
            payload_inventory(app / "Contents/Resources"),
            payload_inventory(self.resources),
        )
        self.assertFalse(report["release_qualified"])
        self.assertFalse(report["publication_eligible"])
        self.assertEqual(report["notarization"], "not_submitted")
        self.assertEqual(report["image_sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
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
