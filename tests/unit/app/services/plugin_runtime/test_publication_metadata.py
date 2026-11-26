"""Bounded detached manifest reads preserve exact declarations and ambiguity."""

import json
import sys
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
from branespace.kernel.domain.extensions.plugins import PluginManifest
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
        candidates = self.publication.materialize_activation_candidates(
            connection_type_id="fixture.shared"
        )
        self.assertEqual(
            [item.plugin_id for item in candidates], ["fixture.first", "fixture.second"]
        )
        discovery = self.publication.source_discovery(
            plugin_ids=tuple(item.plugin_id for item in candidates)
        )
        self.assertEqual(
            tuple((item.plugin_id, item.manifest_path) for item in candidates),
            tuple((item.manifest.id, item.manifest_path) for item in discovery.records),
        )
        self.assertEqual(
            self.publication.materialize_activation_candidates(connection_type_id="missing"), ()
        )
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

    def test_private_host_inputs_copy_once_and_detect_backing_mutation(self):
        first = self.publication.host_source_inputs()
        with patch.object(metadata, "_copy_validated_metadata", side_effect=AssertionError):
            self.assertIs(self.publication.host_source_inputs(), first)
        first[0].records[0].manifest.settings_schema["properties"]["mode"]["enum"]._values = (
            "changed",
        )
        with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
            self.publication.host_source_inputs()
        self.assertEqual(
            self.publication.source_discovery()
            .records[0]
            .manifest.settings_schema["properties"]["mode"]["enum"][0],
            "one",
        )

    def test_unchanged_private_graph_does_not_rewalk_or_rebuild_its_witness(self):
        first = self.publication.host_source_inputs()
        with (
            patch.object(metadata, "matches_validated_metadata", side_effect=AssertionError),
            patch.object(metadata, "capture_validated_metadata", side_effect=AssertionError),
            patch.object(metadata, "_private_metadata_guard", side_effect=AssertionError),
        ):
            for _ in range(20):
                self.assertIs(self.publication.host_source_inputs(), first)

    def test_mapping_operator_callback_cannot_mutate_private_host_backing_unnoticed(self):
        from dataclasses import replace

        class MutatingOperand:
            # MappingProxyType forwards these public operators to its backing
            # dictionary. No private-dictionary lookup or extracted alias is
            # needed to alter a supposedly read-only graph in place.
            def __eq__(self, other):
                other["type"] = "array"
                return False

            def __ror__(self, other):
                other["type"] = "array"
                return {}

        for operator in ("equality", "union"):
            with self.subTest(operator=operator):
                publication = replace(self.publication)
                first = publication.host_source_inputs()
                witness = metadata.capture_validated_metadata(first)
                schema = first[0].records[0].manifest.settings_schema
                if operator == "equality":
                    self.assertFalse(schema == MutatingOperand())
                else:
                    self.assertEqual(schema | MutatingOperand(), {})
                self.assertEqual(schema["type"], "array")
                self.assertFalse(metadata.matches_validated_metadata(witness, first))
                with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
                    publication.host_source_inputs()

    def test_equal_replacement_with_external_mapping_alias_keeps_full_comparison(self):
        first = self.publication.host_source_inputs()
        manifest = first[0].records[0].manifest
        backing = dict(manifest.settings_schema)
        object.__setattr__(manifest, "settings_schema", MappingProxyType(backing))
        self.assertIs(self.publication.host_source_inputs(), first)
        self.assertIsNone(self.publication._manifests._host_inputs[-1])
        backing["type"] = "array"
        with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
            self.publication.host_source_inputs()

    def test_child_dto_field_and_type_replacement_still_reject(self):
        from dataclasses import replace

        for field in ("name", "type"):
            with self.subTest(field=field):
                publication = replace(self.publication)
                first = publication.host_source_inputs()
                if field == "name":
                    object.__setattr__(first[0].records[0].manifest, "name", "Changed")
                else:
                    record = first[0].records[0]
                    alternate = type("ChangedSourceRecord", (type(record),), {})
                    object.__setattr__(record, "__class__", alternate)
                with self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"):
                    publication.host_source_inputs()

    def test_changed_array_property_protocol_keeps_original_tamper_refusal(self):
        self.publication.host_source_inputs()
        with (
            patch.object(
                metadata.FrozenJsonArray, "_values", property(lambda _: ("changed",)), create=True
            ),
            self.assertRaisesRegex(ValueError, "runtime_publication_metadata_changed"),
        ):
            self.publication.host_source_inputs()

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

    def test_prepared_embedding_definition_keeps_only_mutable_binding_checks_warm(self):
        from branespace.app.services.models.embedding import binding_evidence

        sources = self.publication.source_discovery().records
        identities = tuple(
            (item.manifest.id, item.source_root, item.manifest_path, "digest") for item in sources
        )
        static = SimpleNamespace(
            source_records=sources,
            source_identities=identities,
            package=sources[0].manifest.capabilities,
            caller_reference=sources[1].manifest.capabilities,
            provider_reference=sources[2].manifest.capabilities,
        )
        prepared = binding_evidence._PreparedModelEmbeddingDefinition.capture(static)
        records = {item.manifest.id: item for item in sources}
        ids = tuple(records)
        visited = []

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is metadata.matches_validated_metadata.__code__:
                visited.append(True)

        original_profile = sys.getprofile()
        try:
            sys.setprofile(observe)
            for _ in range(3):
                self.assertEqual(prepared.resolve(records, ids), (*prepared.values, identities))
        finally:
            sys.setprofile(original_profile)
        self.assertEqual(visited, [])
        with patch.object(
            binding_evidence, "matches_validated_metadata", return_value=False
        ) as matcher:
            with self.assertRaises(binding_evidence.ModelEmbeddingBindingError):
                prepared.resolve(records, ids)
            matcher.assert_called_once()
        with (
            patch.object(metadata, "matches_validated_metadata", return_value=False),
            self.assertRaises(binding_evidence.ModelEmbeddingBindingError),
        ):
            prepared.resolve(records, ids)
        sources[0].manifest.settings_schema["properties"]["mode"]["enum"]._values = ("changed",)
        with self.assertRaises(binding_evidence.ModelEmbeddingBindingError):
            prepared.resolve(records, ids)

    def test_prepared_witness_does_not_rebase_equal_external_mapping_replacements(self):
        sources = self.publication.source_discovery().records
        witness = metadata.capture_validated_metadata(sources)
        prepared = metadata.PreparedMetadataWitness(witness, sources)
        manifest = sources[0].manifest
        external = dict(manifest.settings_schema)
        object.__setattr__(manifest, "settings_schema", MappingProxyType(external))
        self.assertTrue(
            prepared.matches(witness, sources, matcher=metadata.matches_validated_metadata)
        )
        self.assertIsNone(prepared._guard)
        external["type"] = "array"
        self.assertFalse(
            prepared.matches(witness, sources, matcher=metadata.matches_validated_metadata)
        )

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

    def test_embedding_source_root_is_resolved_again_after_symlink_retarget(self):
        from branespace.app.services.models.embedding import binding_evidence
        from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

        first, second = self.publication.home / "root-a", self.publication.home / "root-b"
        first.mkdir()
        second.mkdir()
        link = self.publication.home / "selected-root"
        link.symlink_to(first, target_is_directory=True)
        manifest = self.publication.source_discovery().records[0].manifest
        record = SourcePluginRecord(str(first.resolve()), str(first / "plugin.json"), manifest)
        kwargs = dict(
            plugin_source_roots=(link,), plugin_ids=(manifest.id,), _source_records=(record,)
        )
        self.assertEqual(binding_evidence._exact_source_records(**kwargs), {manifest.id: record})
        link.unlink()
        link.symlink_to(second, target_is_directory=True)
        with self.assertRaises(binding_evidence.ModelEmbeddingBindingError):
            binding_evidence._exact_source_records(**kwargs)
