"""Owner-selected Windows bootstrap coordinates, without executing a payload."""

import tempfile
import unittest
from pathlib import Path

from tools.web_shell.windows.delivery.render import render_installer


class WindowsBootstrapRenderingTests(unittest.TestCase):
    def setUp(self):
        self.selection = dict(
            channel="staging",
            base_url="https://downloads.example.test/releases/0.1.0rc1/windows-x86_64",
            version="0.1.0rc1",
            architecture="x86_64",
            compatibility_sha256="a" * 64,
            archive_sha256="b" * 64,
            archive_bytes=3 * 1024**3,
            signer_sha256=["c" * 64, "d" * 64],
        )

    def test_native_updater_fixture_preserves_executables_larger_than_service_records(self):
        from tests.unit.release.web_shell_delivery.windows_bootstrap.update_fixture import prepare

        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        source = root / "source"
        source.mkdir()
        raw = b"MZ" + b"inert" * 32768
        (source / "BranespaceInstaller.exe").write_bytes(raw)
        manifest = prepare(root / "old", source, "https://localhost:54443", "a" * 64, "0.0.1", 1)
        self.assertEqual(manifest["installer_bytes"], len(raw))
        self.assertEqual((root / "old/content/bin/Branespace.exe").read_bytes(), raw)
        self.assertLess((root / "old/content/desktop/update.ps1").stat().st_size, 64 * 1024)

    def test_output_is_self_contained_and_preserves_large_exact_coordinates(self):
        script = render_installer(**self.selection)
        self.assertIn("[long]$ExpectedArchiveBytes=3221225472", script)
        self.assertIn("$AllowedSignerSha256=@('" + "c" * 64 + "','" + "d" * 64 + "')", script)
        self.assertIn("public sealed class BootstrapStaging", script)
        self.assertIn("public sealed class WindowsDownloadInputs", script)
        self.assertNotIn("# EMBEDDED_", script)
        self.assertNotIn("# RELEASE_PINS", script)
        self.assertNotIn("$PSScriptRoot", script)

    def test_untrusted_url_components_cannot_become_powershell_or_another_protocol(self):
        for url in (
            "http://downloads.example.test/release",
            "https://user:password@downloads.example.test/release",
            "https://downloads.example.test/release?token=value",
            "https://downloads.example.test/release#fragment",
            "https://downloads.example.test/../release",
            "https://downloads.example.test/release/",
            "https://downloads.example.test/a'; Write-Host injected; '",
            "https://downloads.example.test:65536/release",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                render_installer(**(self.selection | {"base_url": url}))

    def test_explicit_private_https_port_is_preserved(self):
        url = "https://localhost:49217/releases/0.1.0rc1"
        self.assertIn(
            "$BaseUrl='" + url + "'", render_installer(**(self.selection | {"base_url": url}))
        )

    def test_incomplete_or_ambiguous_coordinates_are_rejected(self):
        for changes in (
            {"version": "latest"},
            {"version": "0.1.0';exit"},
            {"channel": "latest"},
            {"architecture": "any"},
            {"compatibility_sha256": "A" * 64},
            {"archive_sha256": "b" * 63},
            {"archive_bytes": 0},
            {"archive_bytes": True},
            {"archive_bytes": 2**63},
            {"signer_sha256": []},
            {"signer_sha256": ["c" * 64] * 2},
            {"signer_sha256": ["signed publisher"]},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                render_installer(**(self.selection | changes))


if __name__ == "__main__":
    unittest.main()
