"""Signable production recipes require the selected Windows owner sealed in the archive."""

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from tests.unit.release.web_shell_distribution.web_shell_fixtures import windows_edge_profile
from tools.web_shell.windows.signing.chocolatey_recipe import TOOLS, render_recipe


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, separators=(",", ":")) + "\n").encode("ascii")


class ProductionRecipeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.archive = self.root / "application.zip"
        self.manifest = self.root / "payload.json"
        self.output = self.root / "recipe"
        self.pin = "a" * 64

    def select(
        self, *, distro=None, profile_change=None, host_arch="x86_64", bad_lock=False, alias=False
    ):
        lock = encode(
            {
                "schema_id": "branespace.desktop_release_inputs.v1",
                "schema_version": 1,
                "release": {"product": "branespace", "version": "0.1.0"},
                "observed_host": {"operating_system": "windows", "architecture": host_arch},
            }
        )
        support = windows_edge_profile()
        support["operating_system"].update(
            kind="client",
            versions={"minimum": "10.0.22631", "maximum_exclusive": "11.0"},
            server_desktop_builds=[20348, 26100],
        )
        profile = encode(
            {
                "schema_id": "branespace.web_shell_compatibility.v2",
                "schema_version": 2,
                "core": {"compatibility_lock_sha256": "sha256:" + digest(lock)},
                "envelope": {
                    "operating_system": {"name": "windows", "architecture": "x86_64"},
                    "support_profile": support,
                },
                **(profile_change or {}),
            }
        )
        distribution = encode(
            {
                "schema": "branespace.application_distribution.v1",
                "origin": "https://branespace.ai",
                "channel": "production",
                "track": "stable",
                "platform": "windows",
                "architecture": "x86_64",
                "installation_owner": "chocolatey",
                "version": "0.1.0",
                "revision": 1,
                "compatibility_sha256": "sha256:" + digest(profile),
                "signer_sha256": [self.pin],
                **(distro or {}),
            }
        )
        with zipfile.ZipFile(self.archive, "w", zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("distribution.json", distribution)
            bundle.writestr("release/shell-compatibility.json", profile)
            bundle.writestr("release/compatibility-lock.json", lock + (b" " if bad_lock else b""))
            if alias:
                bundle.writestr("Distribution.JSON", distribution)
        raw = self.archive.read_bytes()
        payload = encode(
            {
                "schema": "branespace.windows_download.v1",
                "version": "0.1.0",
                "architecture": "x86_64",
                "compatibility_sha256": digest(profile),
                "archive_sha256": digest(raw),
                "archive_bytes": len(raw),
                "installer_sha256": "c" * 64,
                "installer_bytes": 300000,
            }
        )
        self.manifest.write_bytes(payload)
        return {
            "manifest": self.manifest,
            "sha256": digest(payload),
            "revision": 1,
            "output": self.output,
            "signer_sha256": [self.pin],
            "production_archive": self.archive,
        }

    def test_production_renderer_binds_the_stable_owner_route_and_exact_selected_package(self):
        options = self.select()
        self.assertEqual(render_recipe(**options), "0.1.0.1")
        script = (self.output / "tools/branespace.ps1").read_text()
        self.assertLessEqual(len(script.encode("ascii")), 65536)
        self.assertIn("[Branespace.WindowsHostV1]::CheckWindows(", script)
        self.assertIn("[int[]]@(20348,26100)", script)
        self.assertIn("$Channel='production'\n", script)
        self.assertIn(
            "$BaseUrl='https://branespace.ai/downloads/windows/production/0.1.0/x86_64/1/chocolatey'\n",
            script,
        )
        self.assertIn("$AllowedSignerSha256=@('" + self.pin + "')\n", script)
        self.assertEqual(
            (self.output / "tools/payload.json").read_bytes(), self.manifest.read_bytes()
        )

    def test_production_cli_admits_only_an_independently_approved_unsigned_package(self):
        options = self.select()
        render_recipe(**options)
        package = self.root / "branespace.0.1.0.1.nupkg"
        nuspec = ET.fromstring((self.output / "branespace.nuspec").read_bytes())
        nuspec.remove(nuspec[-1])
        # Chocolatey 2.7.4 emits the 2010/07 schema for a numeric stable version.
        packed_nuspec = ET.tostring(nuspec).replace(b"/2015/06/nuspec.xsd", b"/2010/07/nuspec.xsd")
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("branespace.nuspec", packed_nuspec)
            archive.writestr("_rels/.rels", b"fixture")
            archive.writestr("[Content_Types].xml", b"fixture")
            archive.writestr(
                "package/services/metadata/core-properties/" + "d" * 32 + ".psmdcp", b"fixture"
            )
            for name in TOOLS:
                archive.write(self.output / "tools" / name, "tools/" + name)
        pinned = digest(package.read_bytes())
        command = [
            sys.executable,
            "-B",
            "-m",
            "tools.web_shell.windows.signing.chocolatey_recipe",
            "admit-production",
            "--manifest",
            str(self.manifest),
            "--sha256",
            options["sha256"],
            "--revision",
            "1",
            "--production-archive",
            str(self.archive),
            "--signer-sha256",
            self.pin,
            "--package",
            str(package),
            "--package-sha256",
        ]
        success = subprocess.run([*command, pinned], capture_output=True, check=True, text=True)
        self.assertEqual(success.stdout.strip(), pinned)
        wrong = subprocess.run([*command, "e" * 64], capture_output=True, text=True)
        self.assertNotEqual(wrong.returncode, 0)
        self.assertIn("independently approved bytes", wrong.stderr)

    def test_staging_direct_different_signer_and_release_substitutions_stop_before_render(self):
        for change in (
            {"installation_owner": "direct"},
            {"channel": "staging"},
            {"track": "preview"},
            {"origin": "https://example.test"},
            {"revision": True},
            {"revision": 2},
            {"version": "0.1.1"},
            {"signer_sha256": ["b" * 64]},
            {"compatibility_sha256": "sha256:" + "d" * 64},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                render_recipe(**self.select(distro=change))
            self.assertFalse(self.output.exists())

    def test_package_cannot_select_an_archive_independent_of_the_pinned_manifest(self):
        selected = self.select()
        original = self.archive.read_bytes()
        self.archive.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(ValueError, "independently selected manifest"):
            render_recipe(**selected)
        self.assertFalse(self.output.exists())

    def test_unbound_lock_ambiguous_record_and_partial_options_fail_closed(self):
        for selection in (
            {"bad_lock": True},
            {"host_arch": "arm64"},
            {"alias": True},
            {
                "profile_change": {
                    "envelope": {"operating_system": {"name": "linux", "architecture": "x86_64"}}
                }
            },
        ):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                render_recipe(**self.select(**selection))
        options = self.select()
        for missing in ("production_archive", "signer_sha256"):
            with (
                self.subTest(missing=missing),
                self.assertRaisesRegex(ValueError, "Production requires"),
            ):
                render_recipe(**{**options, missing: None})
        self.assertFalse(self.output.exists())
