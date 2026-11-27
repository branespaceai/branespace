from __future__ import annotations

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID

from branespace.app.services.extensions.views.tool_results import ToolViewResultService
from branespace.kernel.domain.capabilities.contract_declarations import CapabilityContractReference
from branespace.kernel.domain.extensions.plugin_views import (
    PluginViewRecordAccessDeclaration,
    PluginViewTypeDeclaration,
    ViewRecordOperation,
    ViewTypeValidationError,
    parse_view_type_declarations,
    validate_view_type_declaration_digest,
    validate_view_type_declaration_identity,
    view_type_declaration_digest,
    view_type_declaration_manifest_value,
)


class PluginViewTypeTests(unittest.TestCase):
    def test_legacy_declaration_digests_are_unchanged(self) -> None:
        one = view_declaration()
        two = PluginViewTypeDeclaration(
            view_type_id="fixture.workspace.view.v2",
            title=one.title,
            description=one.description,
            script_path=one.script_path,
            record_access=one.record_access,
            style_path=one.style_path,
            bridge_version=2,
            placement="system.module",
        )
        for declaration, digest in (
            (one, "sha256:c31c7323c98cc3444296fccb6335acbb5308262262bf168b4a854880648f03f9"),
            (two, "sha256:38fd4e2f75fa0db5a99e02777c59cd3bc3581f07102da6a324544609039ea147"),
        ):
            with self.subTest(bridge_version=declaration.bridge_version):
                self.assertEqual(
                    view_type_declaration_digest("ai.branespace.fixture.views", declaration), digest
                )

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

    def test_v2_requires_same_plugin_exact_provided_contract_and_preserves_v1_grammar(self):
        reference = {
            "steward_plugin_id": "example.plugin",
            "contract_id": "game.move.v1",
            "contract_digest": "sha256:" + "a" * 64,
        }
        value = view_type_declaration_manifest_value(view_declaration(style_path=None))
        value.update(
            bridge_version=2,
            placement="system.module",
            record_access=[],
            operation_access=[
                {
                    "operation_id": "move",
                    "provider_id": "example.plugin.move",
                    "capability_name": "game.move",
                    "contract_reference": reference,
                }
            ],
        )

        def parse(candidate, contracts=True):
            return parse_view_type_declarations(
                [candidate],
                plugin_id="example.plugin",
                domain_record_types=(),
                domain_record_presentations=(),
                runtime_artifacts=("web/workspace.js",),
                provided_contracts={"game.move": (CapabilityContractReference(**reference),)}
                if contracts
                else {},
            )

        self.assertEqual(view_type_declaration_manifest_value(parse(value)[0]), value)
        with self.assertRaises(ViewTypeValidationError):
            parse(value, contracts=False)
        for field, changed in (
            ("provider_id", "foreign.plugin.move"),
            ("operation_id", "move/foreign"),
            ("contract_reference", reference | {"contract_digest": "sha256:" + "b" * 64}),
        ):
            candidate = deepcopy(value)
            candidate["operation_access"][0][field] = changed
            with self.subTest(field=field), self.assertRaises(ViewTypeValidationError):
                parse(candidate)
        for changed in (
            {"bridge_version": 1},
            {"bridge_version": 3},
            {"placement": "unknown"},
            {"operation_access": value["operation_access"] * 2},
        ):
            with self.subTest(changed=changed), self.assertRaises(ViewTypeValidationError):
                parse(value | changed)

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


class ToolResultOfferTests(unittest.TestCase):
    def offers(self, captures, *, rejected=(), conversation_available=True):
        storage = MagicMock()
        session = storage.session.return_value.__enter__.return_value
        conversation_id = str(UUID(int=1))
        session.conversations.get_private_session.return_value = (
            object() if conversation_available else None
        )
        session.relevance_messages.focus_revision.return_value = (None, 7)
        events = [
            SimpleNamespace(
                payload={
                    "conversation_id": conversation_id,
                    "result_id": n,
                    "content_object_id": body,
                    "binding": source,
                    "view": view,
                }
            )
            for n, (body, source, view) in enumerate(captures)
        ]
        session.plugin_view_results.read.return_value = events
        service = ToolViewResultService(
            home=".", source_roots=(), mounted_runtime=None, storage_provider=storage
        )

        def eligible(session, event, renderers, selected_conversation):
            self.assertEqual(selected_conversation, event.payload["conversation_id"])
            result = event.payload["result_id"]
            if result in rejected:
                raise ValueError("ineligible capture")
            return {"result_id": result}

        service._eligible = MagicMock(side_effect=eligible)
        service._require_current = MagicMock()
        service._result_renderers = MagicMock()
        result = service.list(conversation_id=conversation_id)
        if captures:
            session.conversations.get_private_session.assert_called_once()
        if result["items"]:
            session.relevance_messages.focus_revision.assert_called_once_with(conversation_id)
            for item in result["items"]:
                self.assertEqual(item["focus_version_id"], conversation_id + "@messages:7")
        else:
            session.relevance_messages.focus_revision.assert_not_called()
        if not conversation_available:
            service._result_renderers.assert_not_called()
        session.structured_content.read.assert_not_called()
        return [row["result_id"] for row in result["items"]], service._eligible.call_count

    def test_identical_captures_use_one_slot_and_backfill_with_the_newest_distinct_results(self):
        current = ("two opportunities", {"provider": "crm"}, {"type": "chart"})
        previous = ("one opportunity", current[1], current[2])
        accounts = ("one account", current[1], current[2])
        contacts = ("two contacts", current[1], current[2])
        ids, checked = self.offers([current] * 4 + [previous, accounts, contacts])
        self.assertEqual(ids, [0, 4, 5])
        self.assertEqual(checked, 3)

    def test_ineligible_duplicate_cannot_suppress_an_eligible_older_capture(self):
        capture = ("body", {"provider": "crm"}, {"type": "chart"})
        self.assertEqual(self.offers([capture] * 3, rejected={0}), ([1], 2))

    def test_unavailable_conversation_skips_all_captures_after_one_lookup(self):
        capture = ("body", {"provider": "crm"}, {"type": "chart"})
        self.assertEqual(self.offers([capture] * 3, conversation_available=False), ([], 0))

    def test_identical_content_from_distinct_sources_or_views_keeps_its_own_slot(self):
        captures = [
            ("body", {"provider": "a"}, {"type": "chart"}),
            ("body", {"provider": "b"}, {"type": "chart"}),
            ("body", {"provider": "b"}, {"type": "table"}),
        ]
        self.assertEqual(self.offers(captures), ([0, 1, 2], 3))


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
