"""Bounded detached manifest reads preserve exact declarations and ambiguity."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, sentinel

from branespace.app.services.extensions.runtime.mounted import publication_metadata as metadata
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest
from tests.support.extensions.runtime_loading import write_manifest


class PublicationMetadataSelectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources, candidates = [], []
        for name in ("first", "second", "unrelated"):
            plugin_id = f"fixture.{name}"
            path = write_manifest(root / name / "plugin.json", plugin_id=plugin_id, entrypoint="runtime:register")
            value = json.loads(path.read_text())
            value["settings_schema"] = {"type": "object", "properties": {"mode": {"enum": ["one"]}}}
            value["connection_types"] = [{
                "id": "fixture.shared" if name != "unrelated" else "fixture.other",
                "display_name": "Fixture", "aliases": [],
                "settings_schema": {"type": "object", "additionalProperties": False},
                "secret_requirements": {}, "advertised_roles": [], "default_recommended": False,
            }]
            raw = json.dumps(value)
            sources.append((str(root), str(path), raw))
            candidates.append((plugin_id, str(path), raw, None, ()))
        self.publication = metadata.RuntimePublicationMetadata(
            cursor=sentinel.cursor, home=root, storage_provider=sentinel.storage,
            source_records=tuple(sources), source_errors=((str(root), "bad", "invalid"),),
            source_conflicts=(("fixture.conflict", ("one", "two")),), releases=(),
            activation_namespace=(), activation_candidates=tuple(candidates),
        )

    def test_selection_copies_only_requested_graphs_and_preserves_catalogue_failures(self):
        # Warm the private parser, then observe only the outer copy boundary.
        self.publication.source_discovery()
        original = metadata._copy_validated_metadata
        copied = []

        def copy_graph(value):
            if isinstance(value, PluginManifest):
                copied.append(value.id)
            return original(value)

        with patch.object(metadata, "_copy_validated_metadata", side_effect=copy_graph):
            discovery = self.publication.source_discovery(plugin_ids=("fixture.second",))
        self.assertEqual(copied, ["fixture.second"])
        self.assertEqual([record.manifest.id for record in discovery.records], copied)
        self.assertEqual(discovery.errors, self.publication.source_discovery().errors)
        self.assertEqual(discovery.conflicts, self.publication.source_discovery().conflicts)
        self.assertEqual(self.publication.source_discovery(plugin_ids=()).records, ())
        self.assertEqual(self.publication.source_discovery(plugin_ids=("missing",)).records, ())

    def test_connection_selection_keeps_every_declarer_and_matching_source_order(self):
        candidates = self.publication.materialize_activation_candidates(connection_type_id="fixture.shared")
        self.assertEqual([item.plugin_id for item in candidates], ["fixture.first", "fixture.second"])
        discovery = self.publication.source_discovery(plugin_ids=tuple(item.plugin_id for item in candidates))
        self.assertEqual(
            tuple((item.plugin_id, item.manifest_path) for item in candidates),
            tuple((item.manifest.id, item.manifest_path) for item in discovery.records),
        )
        self.assertEqual(self.publication.materialize_activation_candidates(connection_type_id="missing"), ())
        self.assertEqual(self.publication.materialize_activation_candidates(plugin_ids=()), ())

    def test_selected_graphs_remain_detached_across_concurrent_callers(self):
        def read(_):
            return (
                self.publication.source_discovery(plugin_ids=("fixture.first",)),
                self.publication.materialize_activation_candidates(plugin_ids=("fixture.first",)),
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            snapshots = tuple(pool.map(read, range(8)))
        manifest = snapshots[0][0].records[0].manifest
        manifest.settings_schema["properties"]["mode"]["enum"]._values = ("changed",)
        object.__setattr__(snapshots[0][1][0].manifest, "connection_types", ())
        self.assertTrue(all(item == snapshots[1] for item in snapshots[1:]))
        self.assertEqual(read(None), snapshots[1])
        candidates = self.publication.materialize_activation_candidates(connection_type_id="fixture.shared")
        self.assertEqual(len(candidates), 2)

    def test_bound_connection_inputs_keep_competing_owners_and_catalogue_failures(self):
        participant = _PublishedRuntimeParticipant(
            SimpleNamespace(publication=self.publication), self.publication.home, (), (),
        )
        discovery, candidates = participant._connection_inputs("fixture.shared")
        self.assertEqual([item.plugin_id for item in candidates], ["fixture.first", "fixture.second"])
        self.assertEqual([item.manifest.id for item in discovery.records], ["fixture.first", "fixture.second"])
        self.assertEqual(discovery.errors, self.publication.source_discovery().errors)
        self.assertEqual(discovery.conflicts, self.publication.source_discovery().conflicts)
        # An unbound resolver cannot request any connection through its context.
        empty, candidates = participant._connection_inputs(None)
        self.assertEqual((empty.records, candidates), ((), ()))
        self.assertEqual((empty.errors, empty.conflicts), (discovery.errors, discovery.conflicts))

    def test_private_host_inputs_copy_once_and_detect_backing_mutation(self):
        first = self.publication.host_source_inputs()
        with patch.object(metadata, "_copy_validated_metadata", side_effect=AssertionError):
            self.assertIs(self.publication.host_source_inputs(), first)
        first[0].records[0].manifest.settings_schema["properties"]["mode"]["enum"]._values = ("changed",)
        with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
            self.publication.host_source_inputs()
        self.assertEqual(self.publication.source_discovery().records[0].manifest.settings_schema[
            "properties"]["mode"]["enum"][0], "one")
