"""Bounded detached manifest reads preserve exact declarations and ambiguity."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from unittest.mock import patch, sentinel

from branespace.app.services.extensions.runtime.mounted import publication_metadata as metadata
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _PublishedRuntimeParticipant,
)
from tests.support.extensions.runtime_loading import write_manifest


class PublicationMetadataSelectionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sources, candidates = [], []
        for name in ("first", "second", "unrelated"):
            plugin_id = f"fixture.{name}"
            path = write_manifest(
                root / name / "plugin.json", plugin_id=plugin_id, entrypoint="runtime:register"
            )
            value = json.loads(path.read_text())
            value["settings_schema"] = {"type": "object", "properties": {"mode": {"enum": ["one"]}}}
            value["connection_types"] = [
                {
                    "id": "fixture.shared" if name != "unrelated" else "fixture.other",
                    "display_name": "Fixture",
                    "aliases": [],
                    "settings_schema": {"type": "object", "additionalProperties": False},
                    "secret_requirements": {},
                    "advertised_roles": [],
                    "default_recommended": False,
                }
            ]
            raw = json.dumps(value)
            sources.append((str(root), str(path), raw))
            candidates.append((plugin_id, str(path), raw, None, ()))
        self.publication = metadata.RuntimePublicationMetadata(
            cursor=sentinel.cursor,
            home=root,
            storage_provider=sentinel.storage,
            source_records=tuple(sources),
            source_errors=((str(root), "bad", "invalid"),),
            source_conflicts=(("fixture.conflict", ("one", "two")),),
            releases=(),
            activation_namespace=(),
            activation_candidates=tuple(candidates),
        )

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
        candidates = self.publication.materialize_activation_candidates(
            connection_type_id="fixture.shared"
        )
        self.assertEqual(len(candidates), 2)

    def test_bound_connection_inputs_keep_competing_owners_and_catalogue_failures(self):
        participant = _PublishedRuntimeParticipant(
            SimpleNamespace(publication=self.publication),
            self.publication.home,
            (),
            (),
        )
        discovery, candidates = participant._connection_inputs("fixture.shared")
        self.assertEqual(
            [item.plugin_id for item in candidates], ["fixture.first", "fixture.second"]
        )
        self.assertEqual(
            [item.manifest.id for item in discovery.records], ["fixture.first", "fixture.second"]
        )
        self.assertEqual(discovery.errors, self.publication.source_discovery().errors)
        self.assertEqual(discovery.conflicts, self.publication.source_discovery().conflicts)
        # An unbound resolver cannot request any connection through its context.
        empty, candidates = participant._connection_inputs(None)
        self.assertEqual((empty.records, candidates), ((), ()))
        self.assertEqual((empty.errors, empty.conflicts), (discovery.errors, discovery.conflicts))

    def test_substituted_materializer_cannot_claim_private_mapping_ownership(self):
        external = self.publication.source_discovery()
        manifest = external.records[0].manifest
        backing = dict(manifest.settings_schema)
        object.__setattr__(manifest, "settings_schema", MappingProxyType(backing))
        with patch.object(
            metadata.RuntimePublicationMetadata, "source_discovery", return_value=external
        ):
            self.publication.host_source_inputs()
        self.assertIsNone(self.publication._manifests._host_inputs[-1])
        backing["type"] = "array"
        with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
            self.publication.host_source_inputs()

    def test_prepared_witness_detects_mapping_operator_and_scalar_type_mutation(self):
        class ChangeType:
            def __ror__(self, backing):
                backing["type"] = "array"
                return {}

        for change in ("mapping", "scalar"):
            with self.subTest(change=change):
                sources = self.publication.source_discovery().records
                witness = metadata.capture_validated_metadata(sources)
                prepared = metadata.PreparedMetadataWitness(witness, sources)
                if change == "mapping":
                    _ = sources[0].manifest.settings_schema | ChangeType()
                else:
                    object.__setattr__(
                        sources[0].manifest.connection_types[0], "default_recommended", 0
                    )
                self.assertFalse(
                    prepared.matches(witness, sources, matcher=metadata.matches_validated_metadata)
                )
