"""Rendered Chocolatey recipes preserve release trust and upgrade ordering."""

import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.web_shell.windows.chocolatey.render import render_package


class ChocolateyRecipeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / "recipe"
        self.selection = dict(
            channel="staging",
            base_url="https://downloads.example.test/releases/0.1.0rc1/windows-x86_64",
            version="0.1.0rc1",
            revision=1,
            architecture="x86_64",
            compatibility_sha256="a" * 64,
            archive_sha256="b" * 64,
            archive_bytes=3 * 1024**3,
            signer_sha256=["c" * 64],
        )

    def test_recipe_retains_exact_download_selection_and_explicit_lifecycle(self):
        version = render_package(output=self.output, **self.selection)
        self.assertEqual(version, "0.1.0-rc0001r0001")
        ns = {"n": "http://schemas.microsoft.com/packaging/2015/06/nuspec.xsd"}
        document = ET.parse(self.output / "branespace.nuspec")
        self.assertEqual(document.findtext("n:metadata/n:id", namespaces=ns), "branespace")
        self.assertEqual(document.findtext("n:metadata/n:version", namespaces=ns), version)
        tools = self.output / "tools"
        self.assertEqual(
            {path.name for path in tools.iterdir()},
            {"branespace.ps1", "chocolateyInstall.ps1", "chocolateyUninstall.ps1"},
        )
        bootstrap = (tools / "branespace.ps1").read_text()
        self.assertIn("$ExpectedVersion='0.1.0rc1'", bootstrap)
        self.assertIn("[long]$ExpectedArchiveBytes=3221225472", bootstrap)
        self.assertIn("-Action Install", (tools / "chocolateyInstall.ps1").read_text())
        self.assertIn("-Action Uninstall", (tools / "chocolateyUninstall.ps1").read_text())
        self.assertNotIn("ChocolateyPackageVersion", bootstrap)

    def test_package_revision_distinguishes_rebuilds_of_stable_and_prerelease_core(self):
        for index, (core, revision, expected) in enumerate(
            (
                ("0.1.0a1", 1, "0.1.0-alpha0001r0001"),
                ("0.1.0b1", 2, "0.1.0-beta0001r0002"),
                ("0.1.0rc9", 9999, "0.1.0-rc0009r9999"),
                ("0.1.0rc10", 1, "0.1.0-rc0010r0001"),
                ("0.1.0rc10", 2, "0.1.0-rc0010r0002"),
                ("0.1.0", 1, "0.1.0.1"),
                ("0.1.0", 2, "0.1.0.2"),
                ("9999.9999.9999", 9999, "9999.9999.9999.9999"),
            )
        ):
            with self.subTest(core=core, revision=revision):
                result = render_package(
                    output=self.output.with_name(f"recipe{index}"),
                    **(self.selection | {"version": core, "revision": revision}),
                )
                self.assertEqual(result, expected)

    def test_ambiguous_release_or_revision_is_rejected_before_recipe_creation(self):
        selections = [{"revision": value} for value in (0, -1, 10000, True, "1", 1.0, None)]
        selections += [
            {"version": value}
            for value in ("01.0.0", "1.0.0rc0", "1.0.0rc01", "1.0.0.1", "1.0.0+build", None)
        ]
        for selection in selections:
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                render_package(output=self.output, **(self.selection | selection))
            self.assertFalse(self.output.exists())

    def test_invalid_selection_writes_nothing_and_existing_recipe_is_preserved(self):
        with self.assertRaises(ValueError):
            render_package(
                output=self.output, **(self.selection | {"base_url": "http://untrusted.test"})
            )
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        marker = self.output / "owner.txt"
        marker.write_text("retain")
        with self.assertRaises(FileExistsError):
            render_package(output=self.output, **self.selection)
        self.assertEqual(marker.read_text(), "retain")
        self.assertEqual(list(self.output.iterdir()), [marker])


if __name__ == "__main__":
    unittest.main()
