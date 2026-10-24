"""The Windows UI passes only reviewed delivery coordinates to its native owner."""

import base64
import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.desktop import inputs_windows, windows
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.inspection import application_updates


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

    def test_direct_continues_to_select_the_bounded_payload_manifest(self):
        self.distribution.installation_owner = "direct"
        self.candidate["delivery"].update(
            path="/downloads/windows/staging/0.1.0rc2/x86_64/2/payload.json", bytes=420
        )
        self.assertEqual(self.selection()[-1], 420)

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
