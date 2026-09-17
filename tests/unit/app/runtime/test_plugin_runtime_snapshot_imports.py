from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

from branespace.app.runtime import plugin_runtime_snapshot_imports as runtime_imports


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


if __name__ == "__main__":
    unittest.main()
