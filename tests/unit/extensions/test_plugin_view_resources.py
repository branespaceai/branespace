"""Role-specific interpretation of exact staged frontend resources."""

import hashlib
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.services.extensions.views.assets import (
    PluginViewAssetValidationError,
    validate_plugin_view_artifact_snapshot,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactFile
from tests.contract.extensions.catalogs.manifests.test_plugin_view_types_manifest import (
    manifest_data,
    valid_application_view,
)


class PluginViewResourceTests(unittest.TestCase):
    def validate(
        self,
        *,
        script=b"globalThis.editor = true;",
        worker=b"onmessage = () => {};",
        data=b"\x00\xff",
        version=5,
    ):
        declaration = valid_application_view()
        contents = {"web/entries.js": script}
        if version == 5:
            contents.update({"web/compute.js": worker, "web/mesh.bin": data})
        else:
            for field in ("bridge_version", "file_access", "worker_access", "resources"):
                declaration.pop(field)
        manifest = PluginManifest.from_source_mapping(
            manifest_data(view_types=[declaration], runtime_artifacts=list(contents))
        )
        snapshot = PluginRuntimeArtifactSnapshot(
            plugin_id=manifest.id,
            runtime_artifact_revision="sha256:" + "0" * 64,
            root_path=Path("/unused-verified-stage"),
            artifacts=tuple(
                RuntimeArtifactFile(
                    path=path,
                    executable=False,
                    size_bytes=len(content),
                    content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
                )
                for path, content in sorted(contents.items())
            ),
            contents=tuple(sorted(contents.items())),
        )
        return validate_plugin_view_artifact_snapshot(manifest=manifest, snapshot=snapshot)

    def test_binary_data_is_not_interpreted_as_executable_utf8(self):
        for content in (b"\x00\xff", b""):
            with self.subTest(content=content):
                resources = self.validate(data=content)
                data = resources[("fixture.application.v1", "data", "mesh")]
                self.assertEqual(data.content, content)
                self.assertEqual(data.resource_id, "mesh")
                self.assertEqual(
                    data.content_digest, "sha256:" + hashlib.sha256(content).hexdigest()
                )

    def test_workers_require_classic_self_contained_nonempty_utf8(self):
        for worker in (
            b"",
            b"\xff",
            b"\x00",
            b"importScripts('other.js');",
            b"import('other.js');",
            b"export default 1;",
            b"//# sourceMappingURL=source.js",
        ):
            with self.subTest(worker=worker), self.assertRaises(PluginViewAssetValidationError):
                self.validate(worker=worker)

    def test_v5_script_accepts_runtime_artifact_budget_without_relaxing_legacy(self):
        script = b" " * (4 * 1024 * 1024 + 1)
        self.validate(script=script)
        with self.assertRaisesRegex(PluginViewAssetValidationError, "byte bound"):
            self.validate(script=script, version=1)

    def test_v5_does_not_relax_entry_script_import_rejection(self):
        with self.assertRaisesRegex(PluginViewAssetValidationError, "self-contained"):
            self.validate(script=b"import('other.js');")


if __name__ == "__main__":
    unittest.main()
