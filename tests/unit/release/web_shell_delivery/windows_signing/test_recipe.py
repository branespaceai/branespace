"""Signing preparation binds native packed bytes to the existing trusted renderer."""

import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from tools.web_shell.windows.signing.chocolatey_recipe import (
    TOOLS,
    capture_recipe,
    render_recipe,
)


class RecipeSigningInputsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manifest = self.root / "payload.json"
        self.recipe = self.root / "recipe"
        value = dict(
            schema="branespace.windows_download.v1",
            version="0.1.0rc1",
            architecture="x86_64",
            compatibility_sha256="a" * 64,
            archive_sha256="b" * 64,
            archive_bytes=3 * 1024**3,
            installer_sha256="c" * 64,
            installer_bytes=300000,
        )
        self.raw = (json.dumps(value, separators=(",", ":")) + "\n").encode()
        self.manifest.write_bytes(self.raw)
        self.digest = hashlib.sha256(self.raw).hexdigest()

    def render(self, **changes):
        return render_recipe(
            **(
                dict(manifest=self.manifest, sha256=self.digest, revision=2, output=self.recipe)
                | changes
            )
        )

    def packed(self, changes=None, *, extra=None, community=False):
        version = self.render(community=community)
        document = ET.fromstring((self.recipe / "branespace.nuspec").read_bytes())
        document.remove(document[-1])  # Native packing consumes the <files> directive.
        nuspec = ET.tostring(document).replace(
            b"https://branespace.ai<", b"https://branespace.ai/<"
        )
        if community:
            nuspec = nuspec.replace(b"/2015/06/nuspec.xsd", b"/2013/05/nuspec.xsd")
        entries = {
            "branespace.nuspec": nuspec,
            "_rels/.rels": b"metadata",
            "[Content_Types].xml": b"metadata",
            "package/services/metadata/core-properties/" + "d" * 32 + ".psmdcp": b"metadata",
        }
        entries.update(
            {"tools/" + name: (self.recipe / "tools" / name).read_bytes() for name in TOOLS}
        )
        if changes:
            entries.update(changes(entries))
        if extra:
            entries.update(extra)
        package = self.root / f"branespace.{version}.nupkg"
        with zipfile.ZipFile(package, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        return package

    def test_renderer_binds_exact_manifest_revision_and_source_owned_staging_policy(self):
        self.assertEqual(self.render(), "0.1.0-rc0001r0002")
        self.assertEqual((self.recipe / "tools/payload.json").read_bytes(), self.raw)
        bootstrap = (self.recipe / "tools/branespace.ps1").read_text()
        self.assertIn("/downloads/windows/staging/0.1.0rc1/x86_64/2/chocolatey", bootstrap)
        self.assertIn("https://branespace-site-staging.ivansivak.workers.dev", bootstrap)
        self.assertIn("[long]$ExpectedArchiveBytes=3221225472", bootstrap)

    def test_changed_selection_or_invalid_revision_writes_no_recipe(self):
        for changes in (
            {"sha256": "0" * 64},
            {"revision": 0},
            {"revision": True},
            {"revision": 10000},
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.render(**changes)
            self.assertFalse(self.recipe.exists())

    def test_ambiguous_or_extra_manifest_data_is_not_signed(self):
        for raw in (
            self.raw.replace(b'"schema":', b'"schema":"extra","schema":'),
            self.raw.replace(b'"version":', b'"unknown":true,"version":'),
            b"[]",
        ):
            self.manifest.write_bytes(raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.render(sha256=hashlib.sha256(raw).hexdigest())
            self.assertFalse(self.recipe.exists())

    def test_native_package_shape_is_bound_to_renderer_bytes(self):
        package = self.packed()
        self.assertEqual(
            capture_recipe(recipe=self.recipe, package=package),
            hashlib.sha256(package.read_bytes()).hexdigest(),
        )
        project = self.recipe
        self.recipe = self.root / "community"
        community = self.packed(community=True)
        metadata = ET.parse(self.recipe / "branespace.nuspec").find("{*}metadata")
        self.assertEqual(metadata.find("{*}iconUrl").text, "https://branespace.ai/favicon.png")
        self.assertIn("Visual C++", metadata.find("{*}releaseNotes").text)
        self.assertEqual(
            metadata.find("{*}dependencies/{*}dependency").attrib,
            {"id": "vcredist140", "version": "14.44.35228"},
        )
        for name in TOOLS:
            self.assertEqual(
                (self.recipe / "tools" / name).read_bytes(), (project / "tools" / name).read_bytes()
            )
        self.assertEqual(
            capture_recipe(recipe=self.recipe, package=community),
            hashlib.sha256(community.read_bytes()).hexdigest(),
        )
        with self.assertRaisesRegex(ValueError, "Unsupported package metadata namespace"):
            capture_recipe(recipe=project, package=community)
        self.recipe = self.root / "wrong-icon"
        changed = self.packed(
            lambda entries: {
                "branespace.nuspec": entries["branespace.nuspec"].replace(
                    b"/favicon.png<", b"/favicon.png/<"
                )
            },
            community=True,
        )
        with self.assertRaisesRegex(ValueError, "metadata differs"):
            capture_recipe(recipe=self.recipe, package=changed)

    def test_changed_script_is_refused_before_signing(self):
        package = self.packed(lambda entries: {"tools/branespace.ps1": b"changed script"})
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)
        self.recipe = self.root / "community"
        package = self.packed(
            lambda entries: {"tools/chocolateyInstall.ps1": b"changed script"}, community=True
        )
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)

    def test_unrecognized_nuspec_namespace_is_refused_before_signing(self):
        package = self.packed(
            lambda entries: {
                "branespace.nuspec": entries["branespace.nuspec"].replace(
                    b"/2015/06/nuspec.xsd", b"/2010/08/nuspec.xsd"
                )
            }
        )
        with self.assertRaisesRegex(ValueError, "Unsupported package metadata namespace"):
            capture_recipe(recipe=self.recipe, package=package)

    def test_extra_script_is_refused_before_signing(self):
        package = self.packed(extra={"tools/extra.ps1": b"unselected"})
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)

    def test_changed_identity_is_refused_before_signing(self):
        package = self.packed(
            lambda entries: {
                "branespace.nuspec": entries["branespace.nuspec"].replace(
                    b"0.1.0-rc0001r0002", b"0.1.0-rc0001r0003"
                )
            }
        )
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)

    def test_dependencies_are_refused_before_signing(self):
        package = self.packed(
            lambda entries: {
                "branespace.nuspec": entries["branespace.nuspec"].replace(
                    b"</ns0:metadata>",
                    b'<ns0:dependencies><ns0:dependency id="other" /></ns0:dependencies></ns0:metadata>',
                )
            }
        )
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)
        declared = b'<ns0:dependency id="vcredist140" version="14.44.35228" />'
        for index, replacement in enumerate(
            (
                b"",
                declared.replace(b"vcredist140", b"unreviewed"),
                declared.replace(b"14.44.35228", b"14.0"),
                declared + declared,
                declared.replace(b" />", b' extra="1" />'),
                b"<ns0:group>" + declared + b"</ns0:group>",
            )
        ):
            with self.subTest(replacement=replacement):
                self.recipe = self.root / f"community-{index}"

                def change_dependency(entries, replacement=replacement):
                    body = entries["branespace.nuspec"]
                    self.assertIn(declared, body)
                    return {"branespace.nuspec": body.replace(declared, replacement)}

                package = self.packed(change_dependency, community=True)
                with self.assertRaises(ValueError):
                    capture_recipe(recipe=self.recipe, package=package)

    def test_extra_package_section_is_refused_before_signing(self):
        package = self.packed(
            lambda entries: {
                "branespace.nuspec": entries["branespace.nuspec"].replace(
                    b"</ns0:package>", b"<ns0:extra /></ns0:package>"
                )
            }
        )
        with self.assertRaises(ValueError):
            capture_recipe(recipe=self.recipe, package=package)
