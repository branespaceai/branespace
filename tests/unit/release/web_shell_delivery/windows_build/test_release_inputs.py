"""Cross-job release composition rejects different bytes, sources and host profiles."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.runtime_support import SupportProfileError
from tests.unit.release.web_shell_delivery.windows_build import test_inputs
from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.pipeline import inputs, release_inputs


class ReleaseInputTests(unittest.TestCase):
    def fixture(self, root):
        source, sha, files, _record = test_inputs.BuildInputTests().fixture(root)
        core = {
            "schema_id": "branespace.desktop_release_inputs.v1",
            "schema_version": 1,
            "release": {"product": "branespace", "version": "1.0.0"},
            "source_pins": {"core": {"repository_id": "branespace", "commit": test_inputs.COMMIT}},
            "artifacts": {
                role: {"sha256": "sha256:" + test_inputs.sha(value)}
                for role, value in (
                    ("core_wheel", files["wheels/core.whl"]),
                    ("dependency_lock", files["pylock.toml"]),
                    ("runtime_preparation", b"runtime"),
                    ("starter_inventory", b"starter"),
                )
            },
            "observed_host": {
                "architecture": "x86_64",
                "operating_system": "windows",
                "operating_system_version": "10.0.26100",
                "windows_kind": "server",
                "python_implementation": "CPython",
                "python_version": "3.14.8",
                "libc_family": "",
                "libc_version": "",
                "systemd_version": 0,
            },
        }
        desktop = root / "desktop-inputs.json"
        desktop.write_text(json.dumps(core))
        build = root / "shell"
        build.mkdir()
        receipt = build / "disposable-build-receipt.json"
        receipt.write_bytes(b"receipt")
        report = {
            "qualified": False,
            "passed": True,
            "release_published": False,
            "source_commit": test_inputs.COMMIT,
            "receipt_sha256": inputs.digest(receipt),
        }
        (build / "result.json").write_text(json.dumps(report))
        return dict(
            shell_output=build,
            desktop_inputs=desktop,
            desktop_inputs_sha256=inputs.digest(desktop),
            source_archive=source,
            source_sha256=sha,
            core_commit=test_inputs.COMMIT,
        )

    def test_exact_native_and_source_bytes_are_returned_without_output_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            arguments = self.fixture(Path(temporary))
            before = set(Path(temporary).rglob("*"))
            _build, raw, core, wheel = release_inputs.capture(**arguments)
            self.assertEqual(wheel, b"core")
            self.assertEqual(json.loads(raw), core)
            self.assertEqual(set(Path(temporary).rglob("*")), before)

    def test_changed_bytes_or_crossed_source_refuses_before_artifact_build(self):
        for field in ("desktop_inputs_sha256", "source_sha256", "core_commit"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                arguments = self.fixture(root)
                arguments[field] = "b" * (40 if field == "core_commit" else 64)
                with patch.object(release_inputs, "build_artifact") as build:
                    with self.assertRaises(ReleaseValidationError):
                        release_inputs.prepare(**arguments, output=root / "output")
                    build.assert_not_called()
                self.assertFalse((root / "output").exists())

    def test_changed_receipt_or_publication_claim_is_not_accepted(self):
        for change in ("receipt", "release_published", "qualified"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temporary:
                arguments = self.fixture(Path(temporary))
                build = arguments["shell_output"]
                if change == "receipt":
                    (build / "disposable-build-receipt.json").write_bytes(b"changed")
                else:
                    path = build / "result.json"
                    report = json.loads(path.read_bytes())
                    report[change] = True
                    path.write_text(json.dumps(report))
                with self.assertRaises(ReleaseValidationError):
                    release_inputs.capture(**arguments)

    def test_other_native_host_cannot_inherit_the_selected_server_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            arguments = self.fixture(root)
            path = arguments["desktop_inputs"]
            core = json.loads(path.read_bytes())
            core["observed_host"]["windows_kind"] = "client"
            path.write_text(json.dumps(core))
            arguments["desktop_inputs_sha256"] = inputs.digest(path)
            with patch.object(release_inputs, "build_artifact") as build:
                with self.assertRaises(SupportProfileError):
                    release_inputs.prepare(**arguments, output=root / "output")
                build.assert_not_called()
            self.assertFalse((root / "output").exists())
