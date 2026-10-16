from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins import manifest_io as loader
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.kernel.domain.extensions.plugins import (
    ManifestValidationPhase,
    PluginManifestValidationError,
)
from tests.contract.extensions.catalogs.manifests.test_plugin_manifests import valid_manifest_data


class PluginManifestFailureMemoTests(unittest.TestCase):
    def setUp(self) -> None:
        loader._validated_manifest.cache_clear()
        self.addCleanup(loader._validated_manifest.cache_clear)
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "plugin.json"
        self.data = valid_manifest_data()
        self.data["entrypoints"] = {}
        self.write()

    def write(self) -> None:
        self.path.write_text(json.dumps(self.data), encoding="utf-8")

    def invalid(self) -> PluginManifestValidationError:
        with self.assertRaisesRegex(
            PluginManifestValidationError, "^entrypoints must not be empty\\.$"
        ) as caught:
            loader.load_plugin_manifest(self.path)
        return caught.exception

    def test_unchanged_invalid_bytes_reuse_only_message_and_raise_fresh_errors(self) -> None:
        with (
            patch.object(
                loader, "validate_plugin_manifest", wraps=loader.validate_plugin_manifest
            ) as validate,
            patch.object(
                loader,
                "_read_bounded_regular_manifest",
                wraps=loader._read_bounded_regular_manifest,
            ) as read,
        ):
            first = self.invalid()
            second = self.invalid()

        self.assertEqual(validate.call_count, 1)
        self.assertEqual(read.call_count, 2)
        self.assertIsNot(first, second)
        self.assertEqual(first.args, second.args)
        self.assertIsNone(second.__cause__)
        self.assertIsNone(second.__context__)
        cached = loader._validated_manifest(
            self.path.read_bytes(), ManifestValidationPhase.ACTIVATION
        )
        self.assertIs(type(cached), str)
        self.assertEqual(cached, str(first))

    def test_corrected_bytes_are_immediately_valid_and_success_identity_is_preserved(self) -> None:
        self.invalid()
        self.data["entrypoints"] = {"python": "core_chat.plugin:Plugin"}
        self.write()
        first = loader.load_plugin_manifest(self.path)
        self.assertIs(loader.load_plugin_manifest(self.path), first)

        self.data["entrypoints"] = {}
        self.write()
        self.invalid()
        self.data["entrypoints"] = {"python": "core_chat.plugin:Plugin"}
        self.write()
        self.assertIs(loader.load_plugin_manifest(self.path), first)

    def test_source_success_and_activation_failure_are_independent(self) -> None:
        with patch.object(
            loader, "validate_plugin_manifest", wraps=loader.validate_plugin_manifest
        ) as validate:
            self.invalid()
            source = loader.load_plugin_manifest(self.path, phase=ManifestValidationPhase.SOURCE)
            self.invalid()
            self.assertIs(
                loader.load_plugin_manifest(self.path, phase=ManifestValidationPhase.SOURCE),
                source,
            )

        self.assertEqual(validate.call_count, 2)
        self.assertEqual(loader._validated_manifest.cache_info().currsize, 2)

    def test_warm_failure_still_rejects_missing_nonregular_and_oversized_file(self) -> None:
        self.invalid()
        before = loader._validated_manifest.cache_info()
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            loader.load_plugin_manifest(self.path)

        self.path.mkdir()
        with self.assertRaisesRegex(PluginManifestValidationError, "regular file"):
            loader.load_plugin_manifest(self.path)
        self.path.rmdir()

        target = self.path.with_name("target.json")
        target.write_text(json.dumps(self.data))
        self.path.symlink_to(target)
        with self.assertRaisesRegex(PluginManifestValidationError, "regular file"):
            loader.load_plugin_manifest(self.path)
        self.path.unlink()

        self.path.write_bytes(b" " * (loader.MAX_PLUGIN_MANIFEST_BYTES + 1))
        with self.assertRaisesRegex(PluginManifestValidationError, "must not exceed"):
            loader.load_plugin_manifest(self.path)
        self.assertEqual(loader._validated_manifest.cache_info(), before)
        self.write()
        self.invalid()
        self.assertEqual(loader._validated_manifest.cache_info().hits, before.hits + 1)

    def test_warm_failure_still_checks_file_stability_after_read(self) -> None:
        self.invalid()
        before = loader._validated_manifest.cache_info()
        real_stat = self.path.stat()
        changed = SimpleNamespace(
            **{
                field: getattr(real_stat, field)
                for field in (
                    "st_dev",
                    "st_ino",
                    "st_mode",
                    "st_size",
                    "st_mtime_ns",
                    "st_ctime_ns",
                )
            }
        )
        changed.st_mtime_ns += 1
        with (
            patch.object(loader.os, "fstat", side_effect=(real_stat, changed)),
            self.assertRaisesRegex(PluginManifestValidationError, "stable regular file"),
        ):
            loader.load_plugin_manifest(self.path)
        self.assertEqual(loader._validated_manifest.cache_info(), before)

    def test_unexpected_validation_exceptions_are_never_memoized(self) -> None:
        for exception_type in (OSError, RuntimeError):
            with (
                self.subTest(exception_type=exception_type),
                patch.object(
                    loader, "validate_plugin_manifest", side_effect=exception_type
                ) as validate,
            ):
                for _ in range(2):
                    with self.assertRaises(exception_type):
                        loader.load_plugin_manifest(self.path)
                self.assertEqual(validate.call_count, 2)
                self.assertEqual(loader._validated_manifest.cache_info().currsize, 0)

        self.invalid()
        self.assertEqual(loader._validated_manifest.cache_info().currsize, 1)

    def test_repeated_65_plugin_catalog_does_not_revalidate_unchanged_contents(self) -> None:
        root = self.path.parent / "catalog"
        for index in range(65):
            data = valid_manifest_data()
            data["id"] = f"example.plugin{index:02}"
            data["migrations"] = []
            directory = root / data["id"]
            directory.mkdir(parents=True)
            (directory / "plugin.json").write_text(json.dumps(data))

        def discover():
            sources = discover_source_plugins((root,))
            self.assertFalse(sources.errors)
            candidates = discover_activation_manifest_candidates(sources)
            self.assertEqual(len(candidates), 65)
            self.assertTrue(all(item.manifest is not None for item in candidates))
            return candidates

        with (
            patch.object(
                loader, "validate_plugin_manifest", wraps=loader.validate_plugin_manifest
            ) as validate,
            patch.object(
                loader,
                "_read_bounded_regular_manifest",
                wraps=loader._read_bounded_regular_manifest,
            ) as read,
        ):
            first = discover()
            self.assertEqual(validate.call_count, 130)
            self.assertEqual(discover(), first)
            self.assertEqual(validate.call_count, 130)
            self.assertEqual(read.call_count, 260)

            changed = root / "example.plugin00" / "plugin.json"
            data = json.loads(changed.read_text())
            data["name"] = "Changed declaration"
            changed.write_text(json.dumps(data))
            current = discover()
            self.assertEqual(current[0].manifest.name, "Changed declaration")
            self.assertNotEqual(current[0], first[0])
            self.assertEqual(validate.call_count, 132)

    def test_failure_values_share_bounded_validation_cache(self) -> None:
        capacity = loader.MAX_CACHED_MANIFEST_VALIDATIONS
        self.assertEqual(capacity, 256)
        for value in range(capacity + 1):
            self.path.write_text(str(value))
            with self.assertRaisesRegex(PluginManifestValidationError, "must be a JSON object"):
                loader.load_plugin_manifest(self.path)
        before = loader._validated_manifest.cache_info()
        self.assertEqual(before.maxsize, capacity)
        self.assertEqual(before.currsize, capacity)
        self.path.write_text("0")
        with self.assertRaisesRegex(PluginManifestValidationError, "must be a JSON object"):
            loader.load_plugin_manifest(self.path)
        after = loader._validated_manifest.cache_info()
        self.assertEqual(after.misses, before.misses + 1)
        self.assertEqual(after.currsize, capacity)


if __name__ == "__main__":
    unittest.main()
