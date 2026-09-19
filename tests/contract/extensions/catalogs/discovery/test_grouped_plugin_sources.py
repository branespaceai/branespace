from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.services.extensions.plugins.source_catalog import PluginLifecycleState
from tests.contract.extensions.catalogs.discovery.test_plugin_source_catalog import write_manifest


class GroupedPluginSourceTests(unittest.TestCase):
    def test_grouped_sources_remain_inert_under_the_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            grouped = root / "mcp" / "provider" / "plugin.json"
            flat = root / "core" / "plugin.json"
            write_manifest(grouped, plugin_id="ai.branespace.grouped")
            write_manifest(flat, plugin_id="ai.branespace.flat")
            discovery = discover_source_plugins((root,))

            self.assertEqual(discovery.errors, ())
            self.assertEqual(discovery.conflicts, ())
            self.assertEqual(
                [record.manifest_path for record in discovery.records],
                [str(flat), str(grouped)],
            )
            for record in discovery.records:
                self.assertEqual(record.source_root, str(root))
                self.assertEqual(
                    record.lifecycle_states, frozenset({PluginLifecycleState.SOURCE_DISCOVERED})
                )

    def test_discovery_stops_inside_plugins_and_after_one_group(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            write_manifest(root / "leaf/plugin.json", plugin_id="ai.branespace.leaf")
            write_manifest(root / "leaf/embedded/plugin.json", plugin_id="ai.branespace.embedded")
            write_manifest(
                root / "group/deeper/hidden/plugin.json", plugin_id="ai.branespace.hidden"
            )
            discovery = discover_source_plugins((root,))

        self.assertEqual(discovery.errors, ())
        self.assertEqual([r.manifest.id for r in discovery.records], ["ai.branespace.leaf"])

    def test_invalid_manifest_entries_do_not_become_groups(self) -> None:
        for kind in ("invalid_json", "broken_symlink", "directory"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                write_manifest(
                    root / "leaf/embedded/plugin.json", plugin_id="ai.branespace.embedded"
                )
                manifest = root / "leaf/plugin.json"
                if kind == "invalid_json":
                    manifest.write_text("{broken")
                elif kind == "broken_symlink":
                    manifest.symlink_to(root / "missing.json")
                else:
                    manifest.mkdir()
                discovery = discover_source_plugins((root,))

                self.assertEqual(discovery.records, ())
                self.assertEqual(discovery.conflicts, ())
                self.assertEqual(len(discovery.errors), 1)

    def test_symlinked_groups_require_their_own_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "catalog"
            root.mkdir()
            outside = base / "outside"
            write_manifest(outside / "leaf/plugin.json", plugin_id="ai.branespace.external")
            (root / "linked_group").symlink_to(outside, target_is_directory=True)

            self.assertEqual(discover_source_plugins((root,)).records, ())
            explicit = discover_source_plugins((root / "linked_group",))
            self.assertEqual(explicit.errors, ())
            self.assertEqual([r.manifest.id for r in explicit.records], ["ai.branespace.external"])

    def test_grouped_manifest_cannot_escape_the_explicit_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            root = base / "catalog"
            target = base / "external/plugin.json"
            write_manifest(target, plugin_id="ai.branespace.external")
            leaf = root / "group/leaf"
            leaf.mkdir(parents=True)
            (leaf / "plugin.json").symlink_to(target)
            discovery = discover_source_plugins((root,))

        self.assertEqual(discovery.records, ())
        self.assertEqual(len(discovery.errors), 1)
        self.assertIn("resolves outside source root", discovery.errors[0].message)

    def test_duplicate_ids_across_flat_and_grouped_sources_remain_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            paths = (root / "flat/plugin.json", root / "group/leaf/plugin.json")
            for path in paths:
                write_manifest(path, plugin_id="ai.branespace.duplicate")
            discovery = discover_source_plugins((root,))

        self.assertEqual(discovery.records, ())
        self.assertEqual(discovery.errors, ())
        self.assertEqual(len(discovery.conflicts), 1)
        self.assertEqual(discovery.conflicts[0].manifest_paths, tuple(map(str, paths)))
