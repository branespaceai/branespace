from __future__ import annotations

import importlib
import importlib.resources
import shutil
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import ModuleType
from unittest.mock import patch

from branespace.app.runtime.plugins import snapshot_imports as runtime_imports
from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactIntegrityError
from branespace.app.runtime.plugins.artifacts import (
    snapshot_plugin_runtime_artifact_stage,
    stage_plugin_runtime_artifacts,
)
from branespace.app.runtime.plugins.manifest_io import source_path_for_io
from branespace.bootstrap.home.paths import ensure_home


class _EqualityEvasiveModuleName(str):
    __hash__ = str.__hash__

    def __eq__(self, other: object) -> bool:
        del other
        return False

    def __str__(self) -> str:
        return "runtime_cleanup_unrelated_fixture"

    def startswith(self, prefix: object, *args: object) -> bool:
        del prefix, args
        return False

    def partition(self, separator: str):
        raise AssertionError("A module-name subclass must not control root matching")


class _CountingModuleRoots:
    def __init__(self, values: frozenset[str]) -> None:
        self._values = values
        self.probes = 0

    def __contains__(self, value: object) -> bool:
        self.probes += 1
        return value in self._values


class PluginRuntimeSnapshotImportTests(unittest.TestCase):
    def test_long_module_origin_requires_the_same_existing_file(self) -> None:
        root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, source_path_for_io(root))
        package = root / "runtime_artifacts" / ("a" * 64)
        while len(str(package / "runtime.py").encode("utf-16-le")) // 2 < 260:
            package /= "plugin_package"
        source_path_for_io(package).mkdir(parents=True)
        entry = package / "runtime.py"
        other = package / "another.py"
        missing = package / "missing.py"
        for path in (entry, other):
            source_path_for_io(path).write_bytes(b"def register(): pass\n")

        module = ModuleType("runtime")
        for origin, expected, matches in (
            (entry, entry, True),
            (entry, other, False),
            (entry, missing, False),
            (missing, missing, False),
        ):
            with self.subTest(origin=origin.name, expected=expected.name):
                module.__file__ = str(origin)
                self.assertEqual(runtime_imports.module_file_matches(module, expected), matches)

    def test_exact_owned_name_needs_one_probe_regardless_of_name_depth_or_owner_count(
        self,
    ) -> None:
        roots = _CountingModuleRoots(
            frozenset(
                {
                    *(f"runtime_cleanup_owned_{index}" for index in range(4_096)),
                    "runtime_cleanup_target",
                }
            )
        )

        self.assertFalse(
            runtime_imports.exact_module_name_is_owned(
                "runtime_cleanup_unrelated" + ".deep" * 64,
                roots,
            )
        )
        self.assertEqual(roots.probes, 1)

        roots.probes = 0
        self.assertTrue(
            runtime_imports.exact_module_name_is_owned(
                "runtime_cleanup_target" + ".child" * 64,
                roots,
            )
        )
        self.assertEqual(roots.probes, 1)

    def test_root_ownership_matches_complete_parent_prefix_ownership(self) -> None:
        owners = ("plugin.child.entry", "second", "third.deep.helper")
        roots = frozenset(name.partition(".")[0] for name in owners)
        prefixes = {
            ".".join(parts[:index])
            for owner in owners
            for parts in (owner.split("."),)
            for index in range(1, len(parts) + 1)
        }

        def previous(name):
            while name:
                if name in prefixes:
                    return True
                name, separator, _ = name.rpartition(".")
                if not separator:
                    return False
            return False

        for root in ("", "plugin", "plugin_extra", "second", "third", "unrelated"):
            for suffix in ("", ".", ".child", ".child.entry", "..odd", ".deep" * 64):
                name = root + suffix
                with self.subTest(name=name):
                    self.assertEqual(
                        runtime_imports.exact_module_name_is_owned(name, roots), previous(name)
                    )

    def test_scope_restores_preexisting_identities_and_keeps_only_unrelated_new_modules(
        self,
    ) -> None:
        owned_name = "runtime_cleanup_owned_fixture"
        owned_child_name = f"{owned_name}.child"
        replaced_name = "runtime_cleanup_replaced_fixture"
        deleted_name = "runtime_cleanup_deleted_fixture"
        plugin_alias_name = "runtime_cleanup_plugin_alias_fixture"
        external_name = "runtime_cleanup_external_fixture"
        touched_names = (
            owned_name,
            owned_child_name,
            replaced_name,
            deleted_name,
            plugin_alias_name,
            external_name,
        )
        before = {name: sys.modules.get(name) for name in touched_names}
        was_present = {name: name in sys.modules for name in touched_names}
        owned = ModuleType(owned_name)
        owned_child = ModuleType(owned_child_name)
        replaced = ModuleType(replaced_name)
        deleted = ModuleType(deleted_name)
        sys.modules.update(
            {
                owned_name: owned,
                owned_child_name: owned_child,
                replaced_name: replaced,
                deleted_name: deleted,
            }
        )

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                plugin_dir = root / "plugin"
                plugin_dir.mkdir()
                manifest_path = plugin_dir / "plugin.json"
                manifest_path.write_text("{}", encoding="utf-8")

                plugin_alias = ModuleType(plugin_alias_name)
                plugin_alias.__file__ = str(plugin_dir / "aliased.py")
                external = ModuleType(external_name)
                external.__file__ = str(root / "external.py")

                with runtime_imports.isolated_runtime_modules(
                    owned_child_name,
                    manifest_path=str(manifest_path),
                    owned_module_names=(owned_name,),
                ):
                    self.assertNotIn(owned_name, sys.modules)
                    self.assertNotIn(owned_child_name, sys.modules)
                    sys.modules[owned_name] = ModuleType(owned_name)
                    sys.modules[owned_child_name] = ModuleType(owned_child_name)
                    sys.modules[plugin_alias_name] = plugin_alias
                    sys.modules[replaced_name] = ModuleType(replaced_name)
                    sys.modules.pop(deleted_name)
                    sys.modules[external_name] = external

                self.assertIs(sys.modules[owned_name], owned)
                self.assertIs(sys.modules[owned_child_name], owned_child)
                self.assertIs(sys.modules[replaced_name], replaced)
                self.assertIs(sys.modules[deleted_name], deleted)
                self.assertNotIn(plugin_alias_name, sys.modules)
                self.assertIs(sys.modules[external_name], external)
        finally:
            for name in touched_names:
                if was_present[name]:
                    sys.modules[name] = before[name]
                else:
                    sys.modules.pop(name, None)

    def test_runtime_import_scope_removes_plugin_local_transitive_imports(self) -> None:
        module_name = "runtime_cleanup_entry_fixture"
        helper_name = "runtime_cleanup_helper_fixture"
        previous = {name: sys.modules.get(name) for name in (module_name, helper_name)}
        was_present = {name: name in sys.modules for name in (module_name, helper_name)}
        sys.modules.pop(module_name, None)
        sys.modules.pop(helper_name, None)

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                plugin_dir = Path(tmpdir)
                manifest_path = plugin_dir / "plugin.json"
                manifest_path.write_text("{}", encoding="utf-8")
                (plugin_dir / f"{helper_name}.py").write_text(
                    "VALUE = 'plugin-local'\n",
                    encoding="utf-8",
                )
                (plugin_dir / f"{module_name}.py").write_text(
                    f"import {helper_name}\nVALUE = {helper_name}.VALUE\n",
                    encoding="utf-8",
                )

                with runtime_imports.runtime_import_scope(
                    module_name,
                    manifest_path=str(manifest_path),
                    runtime_artifact_snapshot=None,
                ):
                    imported = importlib.import_module(module_name)
                    self.assertEqual(imported.VALUE, "plugin-local")
                    self.assertIn(helper_name, sys.modules)

                self.assertNotIn(module_name, sys.modules)
                self.assertNotIn(helper_name, sys.modules)
        finally:
            for name in (module_name, helper_name):
                if was_present[name]:
                    sys.modules[name] = previous[name]
                else:
                    sys.modules.pop(name, None)

    def test_scope_origin_checks_only_new_candidate_modules(self) -> None:
        unchanged_names = tuple(
            f"runtime_cleanup_unchanged_fixture_{index}" for index in range(400)
        )
        plugin_name = "runtime_cleanup_new_plugin_fixture"
        external_name = "runtime_cleanup_new_external_fixture"
        touched_names = (*unchanged_names, plugin_name, external_name)
        previous = {name: sys.modules.get(name) for name in touched_names}
        was_present = {name: name in sys.modules for name in touched_names}
        unchanged_modules = tuple(ModuleType(name) for name in unchanged_names)
        sys.modules.update(dict(zip(unchanged_names, unchanged_modules, strict=True)))

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                plugin_dir = root / "plugin"
                plugin_dir.mkdir()
                manifest_path = plugin_dir / "plugin.json"
                manifest_path.write_text("{}", encoding="utf-8")
                plugin_module = ModuleType(plugin_name)
                plugin_module.__file__ = str(plugin_dir / "plugin_module.py")
                external_module = ModuleType(external_name)
                external_module.__file__ = str(root / "external_module.py")

                with (
                    patch.object(
                        runtime_imports,
                        "module_originates_from",
                        wraps=runtime_imports.module_originates_from,
                    ) as origin_check,
                    runtime_imports.isolated_runtime_modules(
                        "runtime_cleanup_entrypoint_fixture",
                        manifest_path=str(manifest_path),
                    ),
                ):
                    sys.modules[plugin_name] = plugin_module
                    sys.modules[external_name] = external_module

                self.assertEqual(origin_check.call_count, 2)
                self.assertNotIn(plugin_name, sys.modules)
                self.assertIs(sys.modules[external_name], external_module)
                for name, module in zip(unchanged_names, unchanged_modules, strict=True):
                    self.assertIs(sys.modules[name], module)
        finally:
            for name in touched_names:
                if was_present[name]:
                    sys.modules[name] = previous[name]
                else:
                    sys.modules.pop(name, None)

    def test_scope_rejects_equality_evasive_entries_and_restores_module_registry(
        self,
    ) -> None:
        owned_name = "runtime_cleanup_evasive_owned_fixture"
        evasive_name = _EqualityEvasiveModuleName(f"{owned_name}.child")
        invalid_value_name = "runtime_cleanup_invalid_value_fixture"
        original_registry = sys.modules
        previous_owned = original_registry.get(owned_name)
        owned_was_present = owned_name in original_registry
        owned = ModuleType(owned_name)
        sys.modules[owned_name] = owned

        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                manifest_path = Path(tmpdir) / "plugin.json"
                manifest_path.write_text("{}", encoding="utf-8")
                with runtime_imports.isolated_runtime_modules(
                    owned_name,
                    manifest_path=str(manifest_path),
                ):
                    original_registry[evasive_name] = ModuleType(str.__str__(evasive_name))
                    original_registry[invalid_value_name] = object()  # type: ignore[assignment]

                self.assertNotIn(evasive_name, original_registry)
                self.assertNotIn(invalid_value_name, original_registry)
                self.assertIs(original_registry[owned_name], owned)

                with runtime_imports.isolated_runtime_modules(
                    owned_name,
                    manifest_path=str(manifest_path),
                ):
                    sys.modules = {"runtime_cleanup_replacement_registry": ModuleType("other")}

                self.assertIs(sys.modules, original_registry)
                self.assertIs(sys.modules[owned_name], owned)
        finally:
            sys.modules = original_registry
            original_registry.pop(evasive_name, None)
            original_registry.pop(invalid_value_name, None)
            if owned_was_present:
                original_registry[owned_name] = previous_owned
            else:
                original_registry.pop(owned_name, None)


class SnapshotResourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def load(self, name, content, code):
        source = self.root / name / "source"
        package = source / "resource_fixture"
        (package / "data").mkdir(parents=True)
        (package / "__init__.py").write_text("")
        (package / "entry.py").write_text(code)
        (package / "data" / "migration.sql").write_text(content)
        (package / "unlisted.txt").write_text("not in the admitted artifact")
        home = ensure_home(self.root / name / "home")
        artifact = stage_plugin_runtime_artifacts(
            app_home=home,
            plugin_id="fixture.resources",
            source_root=source,
            artifact_paths=(
                "resource_fixture/__init__.py",
                "resource_fixture/entry.py",
                "resource_fixture/data/migration.sql",
            ),
        )
        snapshot = snapshot_plugin_runtime_artifact_stage(
            app_home=home,
            plugin_id=artifact.plugin_id,
            runtime_artifact_revision=artifact.runtime_artifact_revision,
        )
        with runtime_imports.runtime_entrypoint_target(
            "resource_fixture.entry:read",
            manifest_path=str(snapshot.root_path / "plugin.json"),
            runtime_artifact_snapshot=snapshot,
        ) as (target, _):
            return target, snapshot

    def test_resource_imports_and_anchors_remain_usable_after_loading(self):
        original_files = importlib.resources.files
        target, _ = self.load(
            "forms",
            "SELECT 1;\n",
            """
from importlib import resources
from importlib import import_module
import importlib.resources as dotted
from importlib.resources import files, read_text
import resource_fixture

def read():
    inferred = files().joinpath('data/migration.sql')
    named = resources.files('resource_fixture').joinpath('data', 'migration.sql')
    module = dotted.files(resource_fixture) / 'data' / 'migration.sql'
    with resources.as_file(named) as extracted:
        extracted_bytes = extracted.read_bytes()
    return (
        inferred.read_bytes(), named.read_bytes(), module.read_bytes(),
        read_text('resource_fixture', 'data/migration.sql').encode(),
        extracted_bytes,
        import_module('importlib.resources').files('resource_fixture').joinpath('data/migration.sql').read_bytes(),
        resources.files('branespace').joinpath('__init__.py').is_file(),
    )
""",
        )
        self.assertEqual(target(), (b"SELECT 1;\n",) * 6 + (True,))
        self.assertIs(importlib.resources.files, original_files)
        self.assertNotIn("resource_fixture", sys.modules)

    def test_resources_keep_captured_bytes_and_exclude_unlisted_files(self):
        target, snapshot = self.load(
            "captured",
            "admitted bytes",
            """
def read():
    from importlib.resources import files
    return files('resource_fixture')
""",
        )
        path = snapshot.root_path / "resource_fixture/data/migration.sql"
        path.chmod(0o600)
        path.write_text("later filesystem bytes")
        path.chmod(0o400)
        captured = target()
        self.assertEqual((captured / "data/migration.sql").read_text(), "admitted bytes")
        self.assertEqual(
            {child.name for child in captured.iterdir()}, {"__init__.py", "entry.py", "data"}
        )
        self.assertFalse((captured / "unlisted.txt").is_file())
        with self.assertRaises(FileNotFoundError):
            (captured / "unlisted.txt").read_bytes()
        with self.assertRaises(PluginRuntimeArtifactIntegrityError):
            snapshot_plugin_runtime_artifact_stage(
                app_home=snapshot.root_path.parent.parent,
                plugin_id=snapshot.plugin_id,
                runtime_artifact_revision=snapshot.runtime_artifact_revision,
            )

    def test_concurrent_snapshots_resolve_their_own_resource_names(self):
        code = """
def read(barrier):
    from importlib import resources
    barrier.wait(timeout=5)
    return resources.read_text('resource_fixture', 'data/migration.sql')
"""
        first, _ = self.load("one", "first", code)
        second, _ = self.load("two", "second", code)
        barrier = Barrier(2)
        host_module = ModuleType("resource_fixture")
        with (
            patch.dict(sys.modules, {"resource_fixture": host_module}),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            futures = (executor.submit(first, barrier), executor.submit(second, barrier))
            self.assertEqual(
                tuple(future.result(timeout=10) for future in futures), ("first", "second")
            )
            self.assertIs(sys.modules["resource_fixture"], host_module)
        self.assertNotIn("resource_fixture", sys.modules)

    def test_resource_paths_are_read_only_and_cannot_escape_the_snapshot(self):
        target, _ = self.load(
            "paths",
            "bytes",
            "def read():\n    from importlib.resources import files\n    return files()\n",
        )
        root = target()
        with self.assertRaises(ValueError):
            root.joinpath("../outside.txt")
        with self.assertRaises(ValueError):
            root.joinpath(str(self.root / "outside.txt"))
        with self.assertRaises(ValueError):
            (root / "data/migration.sql").open("w")
        with self.assertRaises(IsADirectoryError):
            (root / "data").open("rb")
        with self.assertRaises(NotADirectoryError):
            tuple((root / "data/migration.sql").iterdir())


if __name__ == "__main__":
    unittest.main()
