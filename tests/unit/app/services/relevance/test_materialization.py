from __future__ import annotations

import unittest
from dataclasses import replace

from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.domain_records.dtos import DomainRecordRelevanceSource
from branespace.app.services.relevance.sources.materialization import (
    MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS,
    TEXT_FIELD_REPRESENTATION_RECIPE_ID,
    RelevanceMaterializationState,
    materialize_domain_record_text_facet,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticFacetDeclaration,
    SemanticMaterialKind,
    semantic_facet_declaration_digest,
)


class DomainRecordRelevanceMaterializationTests(unittest.TestCase):
    def test_materializes_exact_current_record_version_and_normalized_selected_text(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        source = _source(activated, document={"name": "  Ångström  ", "other": "ignore"})

        result = materialize_domain_record_text_facet(
            activated=activated,
            facet=facet,
            read_current_record=lambda: source,
        )

        self.assertIs(result.state, RelevanceMaterializationState.MATERIALIZED)
        material = result.material
        assert material is not None
        self.assertEqual(material.text, "Ångström")
        self.assertEqual(material.corpus_revision, 19)
        self.assertEqual(material.changed_event_sequence, 17)
        self.assertEqual(
            material.facet_declaration_digest,
            semantic_facet_declaration_digest(activated.declaring_plugin_id, facet),
        )
        expected_reference = {
            "authority_id": "example.records/local",
            "brane_type_id": "example.record",
            "brane_id": "00000000-0000-4000-8000-000000000001",
            "version_brane_type_id": "example.record.version",
            "version_brane_id": "00000000-0000-4000-8000-000000000002",
        }
        self.assertEqual(dict(material.target), expected_reference)
        self.assertEqual(dict(material.presentable_parent), expected_reference)
        self.assertEqual(
            tuple(dict(item) for item in material.source_lineage),
            (
                {
                    "relation_type_id": "example.record.has_version",
                    "source": expected_reference,
                },
            ),
        )

    def test_material_digest_changes_with_exact_canonical_version(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        first = materialize_domain_record_text_facet(
            activated=activated,
            facet=facet,
            read_current_record=lambda: _source(activated),
        )
        second_source = replace(
            _source(activated),
            revision=2,
            current_version_brane_id="00000000-0000-4000-8000-000000000003",
            changed_event_sequence=18,
        )
        second = materialize_domain_record_text_facet(
            activated=activated,
            facet=facet,
            read_current_record=lambda: second_source,
        )

        assert first.material is not None and second.material is not None
        self.assertNotEqual(first.material.material_digest, second.material.material_digest)

    def test_empty_or_missing_selected_text_is_ineligible(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        for document in ({"name": "  "}, {"other": "value"}):
            with self.subTest(document=document):
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=facet,
                    read_current_record=lambda document=document: _source(
                        activated,
                        document=document,
                    ),
                )
                self.assertIs(result.state, RelevanceMaterializationState.INELIGIBLE)
                self.assertEqual(result.reason_code, "canonical_facet_material_empty")

    def test_tombstoned_or_missing_record_is_ineligible(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        tombstoned = replace(_source(activated), lifecycle_state="tombstoned", document=None)
        for reader, reason in (
            (lambda: None, "canonical_record_missing"),
            (lambda: tombstoned, "canonical_record_not_active"),
        ):
            with self.subTest(reason=reason):
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=facet,
                    read_current_record=reader,
                )
                self.assertIs(result.state, RelevanceMaterializationState.INELIGIBLE)
                self.assertEqual(result.reason_code, reason)

    def test_invalid_or_oversized_canonical_text_is_unavailable(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        for value in (7, "x" * (MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS + 1), "bad\x00text"):
            with self.subTest(value_type=type(value).__name__):
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=facet,
                    read_current_record=lambda value=value: _source(
                        activated,
                        document={"name": value},
                    ),
                )
                self.assertIs(result.state, RelevanceMaterializationState.UNAVAILABLE)
                self.assertEqual(result.reason_code, "canonical_facet_material_invalid")

    def test_unsupported_recipe_or_material_kind_does_not_read_canonical_record(self) -> None:
        activated = _activated()
        calls = 0

        def reader() -> DomainRecordRelevanceSource:
            nonlocal calls
            calls += 1
            return _source(activated)

        cases = (
            replace(_facet(activated), representation_recipe_id="example.other_recipe.v1"),
            replace(
                _facet(activated),
                material_kind=SemanticMaterialKind.RASTER_IMAGE,
                representation_recipe_id="example.raster.v1",
            ),
        )
        for facet in cases:
            with self.subTest(kind=facet.material_kind):
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=facet,
                    read_current_record=reader,
                )
                self.assertIs(result.state, RelevanceMaterializationState.UNSUPPORTED)
        self.assertEqual(calls, 0)

    def test_stale_or_mismatched_source_fails_closed(self) -> None:
        activated = _activated()
        facet = _facet(activated)
        cases = (
            replace(_source(activated), declaration_digest="sha256:" + "f" * 64),
            replace(_source(activated), current_version_brane_id=""),
        )
        for source in cases:
            with self.subTest(source=source):
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=facet,
                    read_current_record=lambda source=source: source,
                )
                self.assertIs(result.state, RelevanceMaterializationState.UNAVAILABLE)
                self.assertEqual(result.reason_code, "canonical_facet_material_invalid")

    def test_reader_failure_is_explicitly_unavailable(self) -> None:
        activated = _activated()

        def fail() -> DomainRecordRelevanceSource:
            raise RuntimeError("private failure")

        result = materialize_domain_record_text_facet(
            activated=activated,
            facet=_facet(activated),
            read_current_record=fail,
        )
        self.assertIs(result.state, RelevanceMaterializationState.UNAVAILABLE)
        self.assertEqual(result.reason_code, "canonical_record_read_failed")


def _activated() -> ActivatedDomainRecordType:
    declaration = DomainRecordTypeDeclaration(
        record_type_id="example.record.v1",
        stable_brane_type="example.record",
        version_brane_type="example.record.version",
        has_version_relation_type="example.record.has_version",
        version_content_relation_type="example.record.has_content",
        created_event_type="example.record.created",
        replaced_event_type="example.record.replaced",
        tombstoned_event_type="example.record.tombstoned",
        record_schema_id="example.record.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "minLength": 1, "maxLength": 65_536},
                "other": {"type": "string", "maxLength": 32},
            },
            "required": ["name"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/name",
            summary_fields=("/other",),
        ),
        semantic_fields=("/name",),
    )
    return ActivatedDomainRecordType(
        declaring_plugin_id="example.records",
        declaration_digest=domain_record_declaration_digest("example.records", declaration),
        declaration=declaration,
        presentations=(),
        plugin_version="1.0.0",
        manifest_digest="sha256:" + "a" * 64,
        runtime_artifact_revision="sha256:" + "b" * 64,
    )


def _facet(activated: ActivatedDomainRecordType) -> SemanticFacetDeclaration:
    declaration = activated.declaration
    return SemanticFacetDeclaration(
        facet_id="example.record.name",
        stable_brane_type=declaration.stable_brane_type,
        version_brane_type=declaration.version_brane_type,
        has_version_relation_type=declaration.has_version_relation_type,
        material_kind=SemanticMaterialKind.TEXT,
        material_selector="/name",
        representation_recipe_id=TEXT_FIELD_REPRESENTATION_RECIPE_ID,
        presentable_source_relation_type=declaration.has_version_relation_type,
    )


def _source(
    activated: ActivatedDomainRecordType,
    *,
    document: object = ...,
) -> DomainRecordRelevanceSource:
    selected_document = {"name": "Alpha", "other": "Summary"} if document is ... else document
    assert selected_document is None or isinstance(selected_document, dict)
    return DomainRecordRelevanceSource(
        declaring_plugin_id=activated.declaring_plugin_id,
        record_type_id=activated.declaration.record_type_id,
        declaration_digest=activated.declaration_digest,
        record_id="00000000-0000-4000-8000-000000000001",
        revision=1,
        current_version_brane_id="00000000-0000-4000-8000-000000000002",
        lifecycle_state="active",
        document=selected_document,
        corpus_revision=19,
        changed_event_sequence=17,
    )


if __name__ == "__main__":
    unittest.main()
