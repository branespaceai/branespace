"""The Windows UI passes only reviewed delivery coordinates to its native owner."""

import base64
import copy
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.desktop import inputs, inputs_windows, windows
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.inspection import application_updates
from tools.web_shell.windows.delivery.render import render_updater


class WindowsUpdateSelectionTests(unittest.TestCase):
    def setUp(self):
        self.application = Path("/protected/application")
        self.distribution = SimpleNamespace(
            platform="windows",
            architecture="x86_64",
            installation_owner="chocolatey",
            channel="staging",
            configuration_sha256="c" * 64,
        )
        self.candidate = {
            "version": "0.1.0rc2",
            "revision": 2,
            "package_version": "0.1.0-rc0002r0002",
            "compatibility_sha256": "sha256:" + "a" * 64,
            "delivery": {
                "path": "/downloads/windows/staging/0.1.0rc2/x86_64/2/chocolatey/branespace.0.1.0-rc0002r0002.nupkg",
                "sha256": "sha256:" + "b" * 64,
                "bytes": 40000,
            },
        }
        self.observation = {
            "status": "selected",
            "configuration_sha256": "c" * 64,
            "candidate": self.candidate,
        }
        self.select = self.enterContext(
            patch.object(application_updates, "select_update", return_value=self.observation)
        )
        self.enterContext(
            patch.object(application_updates, "read_distribution", return_value=self.distribution)
        )
        self.shared = self.enterContext(
            patch.object(inputs_windows, "shared_directory", return_value=True)
        )
        self.enterContext(
            patch.object(inputs_windows, "read_bytes", return_value=b"protected updater")
        )

    def selection(self):
        value = windows._application_update_selection(self.application, "d" * 64)
        return json.loads(base64.b64decode(value))

    def test_chocolatey_passes_exact_recipe_coordinates_without_commands_or_paths(self):
        self.assertEqual(self.selection(), ["c" * 64, "0.1.0rc2", 2, "a" * 64, "b" * 64, 40000])
        self.select.assert_called_once_with(self.application, expected_proposal="d" * 64)
        self.distribution.architecture = "arm64"
        self.candidate["delivery"]["path"] = self.candidate["delivery"]["path"].replace(
            "/x86_64/", "/arm64/"
        )
        with patch.object(windows, "_elevate_application_update") as broker:
            result = windows.launch_application_update(self.application, expected_proposal="d" * 64)
            self.assertEqual(result["status"], "failed")
            broker.assert_not_called()

    def test_direct_continues_to_select_the_bounded_payload_manifest(self):
        self.distribution.installation_owner = "direct"
        self.candidate["package_version"] = None
        self.candidate["delivery"]["bytes"] = 420
        for arch in ("x86_64", "arm64"):
            self.distribution.architecture = arch
            prefix = f"/downloads/windows/staging/0.1.0rc2/{arch}/2/"
            self.candidate["delivery"]["path"] = prefix + "payload.json"
            with (
                self.subTest(architecture=arch),
                patch.object(
                    windows, "_elevate_application_update", return_value="cancelled"
                ) as broker,
            ):
                result = windows.launch_application_update(
                    self.application, expected_proposal="d" * 64
                )
                self.assertEqual(result["status"], "cancelled")
                broker.assert_called_once()
                application, coordinates = broker.call_args.args
                self.assertEqual(application, self.application)
                self.assertEqual(
                    json.loads(base64.b64decode(coordinates)),
                    ["c" * 64, "0.1.0rc2", 2, "a" * 64, "b" * 64, 420],
                )
            other = "arm64" if arch == "x86_64" else "x86_64"
            for changed in (
                prefix.replace(f"/{arch}/", f"/{other}/") + "payload.json",
                prefix.replace("/2/", "/1/") + "payload.json",
                prefix + "chocolatey/branespace.0.1.0-rc0002r0002.nupkg",
            ):
                self.candidate["delivery"]["path"] = changed
                with (
                    self.subTest(architecture=arch, path=changed),
                    self.assertRaises(DesktopServiceError),
                ):
                    self.selection()
        self.distribution.architecture = "ia64"
        self.candidate["delivery"]["path"] = (
            "/downloads/windows/staging/0.1.0rc2/ia64/2/payload.json"
        )
        with self.assertRaises(DesktopServiceError):
            self.selection()

    def test_rendered_direct_updater_requires_its_own_manifest_architecture(self):
        powershell = (
            os.environ.get("BRANESPACE_TEST_POWERSHELL")
            or shutil.which("powershell.exe")
            or shutil.which("pwsh")
        )
        if not powershell:
            self.skipTest("PowerShell required to exercise the installed update selection")
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        probe = root / "probe.ps1"
        command = [powershell, "-NoProfile", "-NonInteractive", "-File", str(probe)]
        self.distribution.installation_owner = "direct"
        self.distribution.version = "0.1.0rc1"
        self.distribution.revision = 1
        self.distribution.origin = "https://downloads.example.test"
        self.distribution.signer_sha256 = ["e" * 64]
        self.candidate["package_version"] = None
        self.enterContext(patch.object(inputs, "read_json", return_value={}))
        for arch in ("x86_64", "arm64"):
            self.distribution.architecture = arch
            script = render_updater(self.application)
            # Run only the installed selection and local manifest checks, with no acquisition.
            start = script.index("$InstalledConfigurationSha256=")
            end = script.index("\nAssert-UpdateConfiguration\n")
            manifest = script.index("$manifestBytes=Get-UpdateBytes")
            verified = script.index("Copy-BranespaceInput 'payload.cat'", manifest)
            probe.write_text(
                "param([string]$Selection)\n$ErrorActionPreference='Stop'\n"
                + script[start:end]
                + "\n$workspace=$PSScriptRoot\ntry {\n"
                + script[manifest:verified]
                + "\n$ExpectedArchiveSha256\n} catch { $_.Exception.Message }\n"
            )
            for payload_arch in ("x86_64", "arm64"):
                with self.subTest(installed=arch, payload=payload_arch):
                    payload = {
                        "schema": "branespace.windows_download.v1",
                        "version": self.candidate["version"],
                        "architecture": payload_arch,
                        "compatibility_sha256": "a" * 64,
                        "archive_sha256": "b" * 64,
                        "archive_bytes": 100,
                        "installer_sha256": "c" * 64,
                        "installer_bytes": 200,
                    }
                    raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode()
                    (root / "payload.json").write_bytes(raw)
                    self.candidate["delivery"] = {
                        "path": f"/downloads/windows/staging/0.1.0rc2/{arch}/2/payload.json",
                        "sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
                        "bytes": len(raw),
                    }
                    selection = windows._application_update_selection(self.application, "d" * 64)
                    result = subprocess.run(
                        [*command, selection], capture_output=True, text=True, timeout=30
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(
                        result.stdout.strip(),
                        "b" * 64 if arch == payload_arch else "The update manifest is invalid.",
                    )

    def test_changed_recipe_identity_location_or_size_is_refused(self):
        original = copy.deepcopy(self.candidate)
        variants = [
            {"package_version": "0.1.0-rc0002r0001"},
            {"delivery": original["delivery"] | {"bytes": 16777217}},
            {
                "delivery": original["delivery"]
                | {"path": original["delivery"]["path"].replace("/2/", "/1/")}
            },
            {"delivery": original["delivery"] | {"path": "/downloads/elsewhere.nupkg"}},
            {
                "delivery": original["delivery"]
                | {"path": "/downloads/windows/staging/0.1.0rc2/x86_64/2/payload.json"}
            },
        ]
        for variant in variants:
            with self.subTest(variant=variant), self.assertRaises(DesktopServiceError):
                self.observation["candidate"] = original | variant
                self.selection()

    def test_unprotected_application_never_checks_or_selects_a_release(self):
        self.shared.return_value = False
        with self.assertRaises(DesktopServiceError):
            self.selection()
        self.select.assert_not_called()
