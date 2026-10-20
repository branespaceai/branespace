"""Native label order and explicit identity for normal Linux package updates."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.delivery.linux_coordinates import PackageCoordinates, package_identity


class LinuxPackageCoordinatesTests(unittest.TestCase):
    def test_prereleases_and_package_rebuilds_have_unambiguous_native_versions(self):
        for release, native in (
            ("1.2.3a2", "1.2.3~a2"),
            ("1.2.3b1", "1.2.3~b1"),
            ("1.2.3rc4", "1.2.3~rc4"),
            ("1.2.3", "1.2.3"),
        ):
            for revision in (1, 2):
                selected = PackageCoordinates("branespace", release, revision)
                self.assertEqual(selected.deb_version, f"{native}-{revision}")
                self.assertEqual(selected.native_version, native)
                self.assertEqual(selected.rpm_release, str(revision))
                self.assertEqual(
                    package_identity({"package_coordinates": selected.record()}), selected
                )
                self.assertEqual(selected.target, Path("/opt/branespace"))
                self.assertEqual(selected.apt_hook, Path("/usr/libexec/branespace-apt"))
                self.assertEqual(
                    selected.dnf_plugin, Path("/usr/lib64/libdnf5/plugins/branespace.so")
                )

    def test_fixture_identity_stays_separate_and_cannot_claim_a_normal_release(self):
        fixture = PackageCoordinates()
        self.assertEqual(fixture.deb_version, "0.0.0~rd1")
        self.assertEqual(fixture.rpm_release, "0.rd1")
        self.assertEqual(fixture.target, Path("/opt/branespace-rd"))
        for selection in (
            ("branespace-rd", "1.2.3", None),
            ("branespace-rd", None, 1),
            ("apt", "1.2.3", 1),
            ("../branespace", "1.2.3", 1),
        ):
            with self.subTest(selection=selection), self.assertRaises(ReleaseValidationError):
                PackageCoordinates(*selection)

    def test_missing_ambiguous_and_injectable_versions_or_revisions_are_rejected(self):
        for version in (
            None,
            "",
            "latest",
            "1.2",
            "01.2.3",
            "1.2.3rc0",
            "1.2.3+local",
            "1.2.3\n",
            "1.2.3;%post",
        ):
            with self.subTest(version=version), self.assertRaises(ReleaseValidationError):
                PackageCoordinates("branespace", version, 1)
        for revision in (None, 0, -1, 10000, True, "1", 1.5):
            with self.subTest(revision=revision), self.assertRaises(ReleaseValidationError):
                PackageCoordinates("branespace", "1.2.3", revision)

    def test_serialized_records_cannot_override_derived_versions_or_paths(self):
        selected = PackageCoordinates("branespace", "1.2.3rc1", 2).record()
        for change in (
            {"deb_version": "999:1"},
            {"target": "/etc"},
            {"rpm_release": "3"},
            {"revision": True},
        ):
            with self.subTest(change=change), self.assertRaises(ReleaseValidationError):
                package_identity({"package_coordinates": {**selected, **change}})

    @unittest.skipUnless(sys.platform == "linux", "native Linux version comparison")
    def test_native_managers_sort_prereleases_rebuilds_and_patch_releases(self):
        selections = [
            ("1.2.3a1", 1),
            ("1.2.3a2", 1),
            ("1.2.3a10", 1),
            ("1.2.3b1", 1),
            ("1.2.3rc1", 1),
            ("1.2.3rc1", 2),
            ("1.2.3", 1),
            ("1.2.3", 2),
            ("1.2.4", 1),
        ]
        if not any(Path(p).exists() for p in ("/usr/bin/dpkg", "/usr/bin/rpm")):
            self.skipTest("native package manager absent")
        for first, second in zip(selections, selections[1:], strict=False):
            a, b = (PackageCoordinates("branespace", *value) for value in (first, second))
            if Path("/usr/bin/dpkg").exists():
                subprocess.run(
                    ["/usr/bin/dpkg", "--compare-versions", a.deb_version, "lt", b.deb_version],
                    check=True,
                    timeout=5,
                )
            if Path("/usr/bin/rpm").exists():
                left, right = (
                    f"{a.native_version}-{a.rpm_release}",
                    f"{b.native_version}-{b.rpm_release}",
                )
                value = subprocess.check_output(
                    [
                        "/usr/bin/rpm",
                        "--eval",
                        f"%{{lua:print(rpm.vercmp({json.dumps(left)}, {json.dumps(right)}))}}",
                    ],
                    text=True,
                    timeout=5,
                )
                self.assertEqual(value.strip(), "-1")
