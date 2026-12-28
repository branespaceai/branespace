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
)


class DomainRecordRelevanceMaterializationTests(unittest.TestCase):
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

    def test_ineligible_record_material(self) -> None:
        record_type = _activated()
        empty = "canonical_facet_material_empty"
        tombstone = replace(_source(record_type), lifecycle_state="tombstoned", document=None)
        for case, source, reason in (
            ("blank text", _source(record_type, document={"name": "  "}), empty),
            ("missing field", _source(record_type, document={"other": "value"}), empty),
            ("missing record", None, "canonical_record_missing"),
            ("tombstone", tombstone, "canonical_record_not_active"),
        ):
            with self.subTest(case=case):
                activated = _activated()
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=_facet(activated),
                    read_current_record=lambda source=source: source,
                )
                self.assertIs(result.state, RelevanceMaterializationState.INELIGIBLE)
                self.assertEqual(result.reason_code, reason)
                self.assertIsNone(result.material)

    def test_unavailable_record_material(self) -> None:
        record_type = _activated()
        too_long = "x" * (MAX_RELEVANCE_MATERIAL_TEXT_CHARACTERS + 1)
        for case, source in (
            ("integer", _source(record_type, document={"name": 7})),
            ("oversized", _source(record_type, document={"name": too_long})),
            ("embedded NUL", _source(record_type, document={"name": "bad\x00text"})),
            (
                "wrong digest",
                replace(_source(record_type), declaration_digest="sha256:" + "f" * 64),
            ),
            ("missing version", replace(_source(record_type), current_version_brane_id="")),
        ):
            with self.subTest(case=case):
                activated = _activated()
                result = materialize_domain_record_text_facet(
                    activated=activated,
                    facet=_facet(activated),
                    read_current_record=lambda source=source: source,
                )
                self.assertIs(result.state, RelevanceMaterializationState.UNAVAILABLE)
                self.assertEqual(result.reason_code, "canonical_facet_material_invalid")
                self.assertIsNone(result.material)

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
