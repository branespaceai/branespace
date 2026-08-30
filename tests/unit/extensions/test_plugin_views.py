from __future__ import annotations

import unittest

from branespace.kernel.domain.extensions.plugin_views import (
    PluginViewRecordAccessDeclaration,
    PluginViewTypeDeclaration,
    ViewRecordOperation,
    ViewTypeValidationError,
    validate_view_type_declaration_digest,
    validate_view_type_declaration_identity,
    view_type_declaration_digest,
    view_type_declaration_manifest_value,
)


class PluginViewTypeTests(unittest.TestCase):
    def test_declarations_normalize_set_like_access_and_operations(self) -> None:
        declaration = PluginViewTypeDeclaration(
            view_type_id="fixture.workspace.view.v1",
            title="Fixture workspace",
            description="Browse fixture entries.",
            script_path="web/workspace.js",
            style_path="web/workspace.css",
            record_access=(
                PluginViewRecordAccessDeclaration(
                    record_type_id="fixture.zeta.v1",
                    operations=("present_delete", "query"),
                ),
                PluginViewRecordAccessDeclaration(
                    record_type_id="fixture.alpha.v1",
                    operations=("read", "query"),
                ),
            ),
        )

        self.assertEqual(
            tuple(access.record_type_id for access in declaration.record_access),
            ("fixture.alpha.v1", "fixture.zeta.v1"),
        )
        self.assertEqual(
            declaration.record_access[0].operations,
            (ViewRecordOperation.QUERY, ViewRecordOperation.READ),
        )
        self.assertEqual(
            declaration.record_access[1].operations,
            (ViewRecordOperation.QUERY, ViewRecordOperation.PRESENT_DELETE),
        )

    def test_manifest_value_is_closed_and_omits_absent_style(self) -> None:
        declaration = view_declaration(style_path=None)

        value = view_type_declaration_manifest_value(declaration)

        self.assertEqual(
            set(value),
            {
                "view_type_id",
                "title",
                "description",
                "script_path",
                "record_access",
            },
        )
        self.assertEqual(
            value["record_access"],
            [
                {
                    "record_type_id": "fixture.entry.v1",
                    "operations": ["query", "read"],
                }
            ],
        )

    def test_declaration_digest_binds_plugin_and_normalized_meaning(self) -> None:
        declaration = view_declaration()
        equivalent = PluginViewTypeDeclaration(
            view_type_id="fixture.workspace.view.v1",
            title="Fixture workspace",
            description="Browse fixture entries.",
            script_path="web/workspace.js",
            style_path="web/workspace.css",
            record_access=(
                PluginViewRecordAccessDeclaration(
                    record_type_id="fixture.entry.v1",
                    operations=("read", "query"),
                ),
            ),
        )
        changed = PluginViewTypeDeclaration(
            view_type_id="fixture.workspace.view.v1",
            title="Changed workspace",
            description="Browse fixture entries.",
            script_path="web/workspace.js",
            style_path="web/workspace.css",
            record_access=declaration.record_access,
        )

        digest = view_type_declaration_digest(
            "ai.branespace.fixture.views",
            declaration,
        )

        self.assertEqual(
            digest,
            view_type_declaration_digest(
                "ai.branespace.fixture.views",
                equivalent,
            ),
        )
        self.assertNotEqual(
            digest,
            view_type_declaration_digest(
                "ai.branespace.fixture.other",
                equivalent,
            ),
        )
        self.assertNotEqual(
            digest,
            view_type_declaration_digest(
                "ai.branespace.fixture.views",
                changed,
            ),
        )
        self.assertEqual(validate_view_type_declaration_digest(digest), digest)

    def test_identity_and_declaration_validation_fail_closed(self) -> None:
        self.assertEqual(
            validate_view_type_declaration_identity("fixture.workspace.view.v1"),
            "fixture.workspace.view.v1",
        )
        invalid_factories = (
            lambda: validate_view_type_declaration_identity("fixture.workspace.view"),
            lambda: validate_view_type_declaration_digest("sha256:not-a-digest"),
            lambda: PluginViewRecordAccessDeclaration(
                record_type_id="fixture.entry.v1",
                operations=(),
            ),
            lambda: PluginViewRecordAccessDeclaration(
                record_type_id="fixture.entry.v1",
                operations=("query", "query"),
            ),
            lambda: PluginViewTypeDeclaration(
                view_type_id="fixture.workspace.view.v1",
                title="Fixture workspace",
                description="Browse fixture entries.",
                script_path="../workspace.js",
                record_access=(),
            ),
        )

        for factory in invalid_factories:
            with self.subTest(factory=factory), self.assertRaises(ViewTypeValidationError):
                factory()


def view_declaration(*, style_path: str | None = "web/workspace.css") -> PluginViewTypeDeclaration:
    return PluginViewTypeDeclaration(
        view_type_id="fixture.workspace.view.v1",
        title="Fixture workspace",
        description="Browse fixture entries.",
        script_path="web/workspace.js",
        style_path=style_path,
        record_access=(
            PluginViewRecordAccessDeclaration(
                record_type_id="fixture.entry.v1",
                operations=("query", "read"),
            ),
        ),
    )


if __name__ == "__main__":
    unittest.main()
