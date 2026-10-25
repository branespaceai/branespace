from __future__ import annotations

import unittest
import uuid
from dataclasses import replace

from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordLifecycleState,
    DomainRecordReferenceDeclaration,
    DomainRecordTypeDeclaration,
    DomainRecordValidationError,
    domain_record_declaration_digest,
    project_domain_record_text,
    validate_domain_record_action_id,
    validate_domain_record_declaration_digest,
    validate_domain_record_document,
    validate_domain_record_lifecycle_state,
    validate_domain_record_revision,
    validate_domain_record_uuid,
)


class DomainRecordTests(unittest.TestCase):
    def test_document_validation_returns_deeply_immutable_closed_value(self) -> None:
        declaration = domain_record_declaration()

        document = validate_domain_record_document(
            declaration,
            {
                "name": "Example",
                "organization": "Branespace",
                "status": "active",
                "tags": ["local", "durable"],
            },
        )

        self.assertEqual(document["name"], "Example")
        self.assertEqual(document["tags"], ["local", "durable"])
        with self.assertRaises(TypeError):
            document["name"] = "Changed"
        with self.assertRaises(TypeError):
            document["tags"][0] = "changed"

    def test_document_validation_rejects_schema_mismatch_and_unknown_fields(self) -> None:
        declaration = domain_record_declaration()
        invalid_values = (
            {
                "organization": "Branespace",
                "status": "active",
                "tags": [],
            },
            {
                "name": "Example",
                "organization": "Branespace",
                "status": "unknown",
                "tags": [],
            },
            {
                "name": "Example",
                "organization": "Branespace",
                "status": "active",
                "tags": [],
                "extra": True,
            },
            [],
        )

        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(DomainRecordValidationError):
                validate_domain_record_document(declaration, value)

    def test_document_validation_caps_canonical_content_envelope_at_sixty_four_kib(self) -> None:
        declaration = domain_record_declaration(maximum_name_length=100_000)
        value = {
            "name": "x" * 65_536,
            "organization": "Branespace",
            "status": "active",
            "tags": [],
        }

        with self.assertRaisesRegex(DomainRecordValidationError, "byte limit"):
            validate_domain_record_document(declaration, value)

    def test_document_validation_uses_canonical_signed_integer_contract(self) -> None:
        declaration = DomainRecordTypeDeclaration(
            record_type_id="fixture.counter.v1",
            stable_brane_type="fixture.counter",
            version_brane_type="fixture.counter_version",
            has_version_relation_type="fixture.counter.has_version",
            version_content_relation_type="fixture.counter.has_content",
            created_event_type="fixture.counter.created",
            replaced_event_type="fixture.counter.replaced",
            tombstoned_event_type="fixture.counter.tombstoned",
            record_schema_id="fixture.counter.schema.v1",
            record_schema={
                "type": "object",
                "properties": {
                    "label": {"type": "string", "minLength": 1, "maxLength": 10},
                    "count": {"type": "integer"},
                },
                "required": ["label", "count"],
                "additionalProperties": False,
            },
            display=DomainRecordDisplayDeclaration(label_field="/label", summary_fields=()),
            semantic_fields=("/label",),
        )

        with self.assertRaisesRegex(DomainRecordValidationError, "signed 64-bit"):
            validate_domain_record_document(
                declaration,
                {"label": "counter", "count": 1 << 80},
            )

    def test_record_reference_value_must_be_one_canonical_uuid(self) -> None:
        declaration = DomainRecordTypeDeclaration(
            record_type_id="fixture.contact.v1",
            stable_brane_type="fixture.contact",
            version_brane_type="fixture.contact_version",
            has_version_relation_type="fixture.contact.has_version",
            version_content_relation_type="fixture.contact.has_content",
            created_event_type="fixture.contact.created",
            replaced_event_type="fixture.contact.replaced",
            tombstoned_event_type="fixture.contact.tombstoned",
            record_schema_id="fixture.contact.schema.v1",
            record_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 160},
                    "account_id": {"type": "string", "minLength": 36, "maxLength": 36},
                },
                "required": ["name", "account_id"],
                "additionalProperties": False,
            },
            display=DomainRecordDisplayDeclaration(label_field="/name", summary_fields=()),
            semantic_fields=("/name",),
            record_references=(
                DomainRecordReferenceDeclaration(
                    field="account_id",
                    target_record_type_id="fixture.account.v1",
                    relation_type="fixture.contact.belongs_to_account",
                ),
            ),
        )
        account_id = str(uuid.uuid4())

        self.assertEqual(
            validate_domain_record_document(
                declaration,
                {"name": "Ada", "account_id": account_id},
            )["account_id"],
            account_id,
        )
        for invalid in (account_id.upper(), "not-a-uuid"):
            with self.subTest(invalid=invalid), self.assertRaises(DomainRecordValidationError):
                validate_domain_record_document(
                    declaration,
                    {"name": "Ada", "account_id": invalid},
                )

    def test_text_projection_follows_declared_selector_order(self) -> None:
        declaration = domain_record_declaration()

        projected = project_domain_record_text(
            declaration,
            {
                "name": "Example",
                "organization": "Branespace",
                "status": "active",
                "tags": [],
            },
        )

        self.assertEqual(
            projected,
            (
                "Example",
                "Branespace\nactive",
                "Example\nBranespace\nactive",
            ),
        )

    def test_text_projection_omits_absent_optional_selected_fields(self) -> None:
        declaration = DomainRecordTypeDeclaration(
            record_type_id="fixture.optional.v1",
            stable_brane_type="fixture.optional",
            version_brane_type="fixture.optional_version",
            has_version_relation_type="fixture.optional.has_version",
            version_content_relation_type="fixture.optional.has_content",
            created_event_type="fixture.optional.created",
            replaced_event_type="fixture.optional.replaced",
            tombstoned_event_type="fixture.optional.tombstoned",
            record_schema_id="fixture.optional.schema.v1",
            record_schema={
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 100},
                    "organization": {"type": "string", "maxLength": 160},
                    "status": {"type": "string", "enum": ["active", "inactive"]},
                },
                "required": ["name"],
                "additionalProperties": False,
            },
            display=DomainRecordDisplayDeclaration(
                label_field="/name",
                summary_fields=("/organization", "/status"),
            ),
            semantic_fields=("/name", "/organization", "/status"),
        )

        self.assertEqual(
            project_domain_record_text(
                declaration,
                {"name": "Example", "status": "active"},
            ),
            ("Example", "active", "Example\nactive"),
        )
        self.assertEqual(
            project_domain_record_text(declaration, {"name": "Example"}),
            ("Example", "", "Example"),
        )

    def test_text_projection_rejects_non_printable_or_excessive_selected_text(self) -> None:
        declaration = domain_record_declaration(maximum_name_length=5_000)
        base = {
            "organization": "Branespace",
            "status": "active",
            "tags": [],
        }

        with self.assertRaisesRegex(DomainRecordValidationError, "printable"):
            project_domain_record_text(declaration, {**base, "name": "line one\nline two"})
        with self.assertRaisesRegex(DomainRecordValidationError, "display text"):
            project_domain_record_text(declaration, {**base, "name": "x" * 4_096})

    def test_multiline_projection_preserves_document_and_normalizes_only_selected_text(
        self,
    ) -> None:
        declaration = domain_record_declaration()
        for text, expected in (
            ("First\nSecond", "First Second"),
            ("First\r\nSecond", "First Second"),
            ("First\rSecond", "First Second"),
            ("First\tSecond", "First Second"),
            (" First\n\n\t Second ", " First    Second "),
        ):
            with self.subTest(text=text):
                value = {
                    "name": "Example",
                    "organization": text,
                    "status": "active",
                    "tags": [],
                }
                document = validate_domain_record_document(declaration, value)
                self.assertEqual(
                    project_domain_record_text(declaration, document),
                    ("Example", f"{expected}\nactive", f"Example\n{expected}\nactive"),
                )
                self.assertEqual(document["organization"], text)
                self.assertEqual(value["organization"], text)

    def test_multiline_projection_retains_label_nfc_and_other_control_rejections(self) -> None:
        declaration = domain_record_declaration()
        base = {"name": "Example", "organization": "Example", "status": "active", "tags": []}
        for field, invalid in (
            *(("name", f"First{separator}Second") for separator in ("\n", "\r", "\r\n", "\t")),
            *(
                ("organization", f"First{control}Second")
                for control in ("\x00", "\x1b", "\v", "\f", "\u202e")
            ),
            ("organization", "Cafe\u0301\nSecond"),
        ):
            with (
                self.subTest(field=field, invalid=invalid),
                self.assertRaises(DomainRecordValidationError),
            ):
                project_domain_record_text(declaration, base | {field: invalid})

    def test_multiline_projection_retains_semantic_byte_limit(self) -> None:
        declaration = domain_record_declaration(maximum_name_length=5_000)
        declaration = replace(
            declaration,
            display=DomainRecordDisplayDeclaration(label_field="/status", summary_fields=()),
            semantic_fields=("/name",),
        )
        base = {"organization": "Label", "status": "active", "tags": []}
        self.assertEqual(
            project_domain_record_text(declaration, base | {"name": "x\r\n" * 1_024})[2],
            "x " * 1_024,
        )
        with self.assertRaisesRegex(DomainRecordValidationError, "semantic text.*byte limit"):
            project_domain_record_text(declaration, base | {"name": "x\r\n" * 1_025})

    def test_declaration_digest_binds_plugin_and_normalized_declaration(self) -> None:
        declaration = domain_record_declaration()
        same = domain_record_declaration()

        first = domain_record_declaration_digest("ai.branespace.fixture.records", declaration)

        self.assertEqual(
            first,
            domain_record_declaration_digest("ai.branespace.fixture.records", same),
        )
        self.assertNotEqual(
            first,
            domain_record_declaration_digest("ai.branespace.fixture.other", same),
        )
        self.assertEqual(validate_domain_record_declaration_digest(first), first)

    def test_canonical_identity_action_revision_and_lifecycle_validators(self) -> None:
        record_id = str(uuid.uuid4())
        action_id = str(uuid.uuid4())

        self.assertEqual(validate_domain_record_uuid("record_id", record_id), record_id)
        self.assertEqual(validate_domain_record_action_id(action_id), action_id)
        self.assertEqual(validate_domain_record_revision(1), 1)
        self.assertIs(
            validate_domain_record_lifecycle_state("active"),
            DomainRecordLifecycleState.ACTIVE,
        )
        for invalid in (record_id.upper(), record_id.replace("-", ""), "not-a-uuid"):
            with self.subTest(invalid=invalid), self.assertRaises(DomainRecordValidationError):
                validate_domain_record_uuid("record_id", invalid)
        for invalid_revision in (True, 0, -1, 1 << 63):
            with (
                self.subTest(invalid_revision=invalid_revision),
                self.assertRaises(DomainRecordValidationError),
            ):
                validate_domain_record_revision(invalid_revision)
        with self.assertRaises(DomainRecordValidationError):
            validate_domain_record_lifecycle_state("deleted")

    def test_json_pointer_escaping_resolves_declared_nested_property(self) -> None:
        declaration = DomainRecordTypeDeclaration(
            record_type_id="fixture.nested.v1",
            stable_brane_type="fixture.nested",
            version_brane_type="fixture.nested_version",
            has_version_relation_type="fixture.nested.has_version",
            version_content_relation_type="fixture.nested.has_content",
            created_event_type="fixture.nested.created",
            replaced_event_type="fixture.nested.replaced",
            tombstoned_event_type="fixture.nested.tombstoned",
            record_schema_id="fixture.nested.schema.v1",
            record_schema={
                "type": "object",
                "properties": {
                    "profile": {
                        "type": "object",
                        "properties": {
                            "display/name": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 100,
                            }
                        },
                        "required": ["display/name"],
                        "additionalProperties": False,
                    }
                },
                "required": ["profile"],
                "additionalProperties": False,
            },
            display=DomainRecordDisplayDeclaration(
                label_field="/profile/display~1name",
                summary_fields=(),
            ),
            semantic_fields=("/profile/display~1name",),
        )

        self.assertEqual(
            project_domain_record_text(
                declaration,
                {"profile": {"display/name": "Nested"}},
            ),
            ("Nested", "", "Nested"),
        )


def domain_record_declaration(*, maximum_name_length: int = 160) -> DomainRecordTypeDeclaration:
    return DomainRecordTypeDeclaration(
        record_type_id="fixture.record.v1",
        stable_brane_type="fixture.record",
        version_brane_type="fixture.record_version",
        has_version_relation_type="fixture.record.has_version",
        version_content_relation_type="fixture.record.has_content",
        created_event_type="fixture.record.created",
        replaced_event_type="fixture.record.replaced",
        tombstoned_event_type="fixture.record.tombstoned",
        record_schema_id="fixture.record.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": maximum_name_length,
                },
                "organization": {"type": "string", "maxLength": 160},
                "status": {"type": "string", "enum": ["active", "inactive"]},
                "tags": {
                    "type": "array",
                    "items": {"type": "string", "maxLength": 32},
                    "maxItems": 8,
                },
            },
            "required": ["name", "organization", "status", "tags"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/name",
            summary_fields=("/organization", "/status"),
        ),
        semantic_fields=("/name", "/organization", "/status"),
    )


if __name__ == "__main__":
    unittest.main()
