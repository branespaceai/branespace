from __future__ import annotations

import unittest
import uuid

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.memory.memory_management import (
    MEMORY_ITEM_FORGET_CONTRACT_DIGEST,
    MEMORY_ITEMS_QUERY_CONTRACT_DIGEST,
    MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES,
    MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
    MemoryItemForgetRequest,
    MemoryItemForgetResponse,
    MemoryItemsQueryRequest,
    MemoryItemsQueryResponse,
    MemoryManagementContractValidationError,
)
from branespace.kernel.domain.memory.memory_operations import (
    MemoryProviderDatabaseMode,
    memory_provider_database_mode_for_contract,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


def _item(*, ordinal: int, text: str = "retained memory") -> dict[str, object]:
    return {
        "memory_id": f"memory-{ordinal}",
        "memory_scope_id": "scope-1",
        "revision": 1,
        "retained_sequence": ordinal,
        "text": text,
    }


class MemoryManagementContractTests(unittest.TestCase):
    def test_steward_packages_have_exact_digests_and_fresh_release(self) -> None:
        discovery = discover_source_plugins((REPOSITORY_ROOT / "plugins",))
        self.assertEqual(discovery.errors, ())
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        packages = {
            package.contract_id: package
            for package in catalog.packages()
            if package.declared_steward_plugin_id == "ai.branespace.core.memory"
        }

        self.assertEqual(
            packages["memory.items.query.v1"].contract_digest,
            MEMORY_ITEMS_QUERY_CONTRACT_DIGEST,
        )
        self.assertEqual(
            packages["memory.item.forget.v1"].contract_digest,
            MEMORY_ITEM_FORGET_CONTRACT_DIGEST,
        )
        core_memory = next(
            record
            for record in discovery.records
            if record.manifest.id == "ai.branespace.core.memory"
        )
        self.assertEqual(core_memory.manifest.version, "0.1.2")

    def test_query_request_is_closed_bounded_and_immutable(self) -> None:
        source = {
            "schema_version": 1,
            "limit": 50,
            "search": "von Neumann",
            "cursor": "opaque-page-2",
        }
        request = MemoryItemsQueryRequest.from_payload(source)
        source["search"] = "changed"

        self.assertEqual(request.search, "von Neumann")
        self.assertEqual(request.cursor, "opaque-page-2")
        with self.assertRaises(TypeError):
            request.payload["limit"] = 1

        for case, fields in (
            ("zero limit", {"limit": 0}),
            ("high limit", {"limit": 51}),
            ("boolean limit", {"limit": True}),
            ("empty search", {"search": ""}),
            ("long search", {"search": "x" * 257}),
            ("padded cursor", {"cursor": " padded"}),
            ("long cursor", {"cursor": "x" * 513}),
            ("provider", {"provider_id": "private"}),
        ):
            with self.subTest(case=case):
                with self.assertRaises(MemoryManagementContractValidationError) as raised:
                    MemoryItemsQueryRequest.from_payload(
                        {"schema_version": 1, "limit": 1, **fields}
                    )
                self.assertNotIn("private", str(raised.exception))

    def test_query_response_enforces_exact_aggregate_utf8_bound(self) -> None:
        exact_items = [_item(ordinal=index + 1, text="🙂" * 8_192) for index in range(31)]
        boundary_item = _item(ordinal=32, text="")
        boundary_payload = {"schema_version": 1, "items": [*exact_items, boundary_item]}
        remaining_bytes = MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES - len(
            canonical_json_bytes(boundary_payload)
        )
        emoji_count, ascii_count = divmod(remaining_bytes, 4)
        boundary_text = "🙂" * emoji_count + "x" * ascii_count
        self.assertGreater(len(boundary_text), 0)
        self.assertLessEqual(len(boundary_text), 8_192)
        boundary_item["text"] = boundary_text
        self.assertEqual(
            len(canonical_json_bytes(boundary_payload)),
            MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES,
        )
        response = MemoryItemsQueryResponse.from_payload(boundary_payload)

        self.assertEqual(
            len(canonical_json_bytes(response.payload)),
            MEMORY_ITEMS_QUERY_MAX_OUTPUT_UTF8_BYTES,
        )
        overflow_items = [dict(item) for item in boundary_payload["items"]]
        overflow_items[-1]["text"] += "x"
        with self.assertRaises(MemoryManagementContractValidationError):
            MemoryItemsQueryResponse.from_payload({"schema_version": 1, "items": overflow_items})

    def test_query_response_rejects_private_shape_drift_without_echoing_content(self) -> None:
        for case, fields in (
            ("score", {"items": [_item(ordinal=1) | {"score": 1}]}),
            ("empty text", {"items": [_item(ordinal=1, text="")]}),
            ("long text", {"items": [_item(ordinal=1, text="x" * 8_193)]}),
            ("padded cursor", {"items": [], "next_cursor": " padded"}),
            ("private field", {"items": [], "private": "sentinel-secret"}),
        ):
            with self.subTest(case=case):
                with self.assertRaises(MemoryManagementContractValidationError) as raised:
                    MemoryItemsQueryResponse.from_payload({"schema_version": 1, **fields})
                self.assertNotIn("sentinel-secret", str(raised.exception))

    def test_query_revision_fields_enforce_cross_language_integer_boundary(self) -> None:
        boundary_item = _item(ordinal=1)
        boundary_item["revision"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER
        boundary_item["retained_sequence"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER
        response = MemoryItemsQueryResponse.from_payload(
            {"schema_version": 1, "items": [boundary_item]}
        )

        self.assertEqual(
            response.items[0]["revision"],
            MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        for field_name in ("revision", "retained_sequence"):
            with self.subTest(field_name=field_name):
                overflow_item = dict(boundary_item)
                overflow_item[field_name] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1
                with self.assertRaises(MemoryManagementContractValidationError):
                    MemoryItemsQueryResponse.from_payload(
                        {"schema_version": 1, "items": [overflow_item]}
                    )

    def test_forget_contract_is_revision_guarded_idempotent_and_closed(self) -> None:
        action_id = "01234567-89ab-cdef-0123-456789abcdef"
        valid = {
            "schema_version": 1,
            "action_id": action_id,
            "memory_id": "memory-1",
            "memory_scope_id": "scope-1",
            "expected_revision": 2,
        }
        request = MemoryItemForgetRequest.from_payload(valid.copy())
        self.assertEqual(request.action_id, action_id)

        for outcome in (
            "forgotten",
            "already_forgotten",
            "not_found",
            "revision_conflict",
            "revectorization_in_progress",
        ):
            self.assertEqual(
                MemoryItemForgetResponse.from_payload(
                    {"schema_version": 1, "outcome": outcome}
                ).outcome,
                outcome,
            )

        for case, fields in (
            ("uppercase", {"action_id": "01234567-89AB-CDEF-0123-456789ABCDEF"}),
            ("non-hex", {"action_id": "01234567-89ab-cdef-0123-456789abcdeg"}),
            ("padded memory", {"memory_id": " memory-1"}),
            ("zero revision", {"expected_revision": 0}),
        ):
            payload = valid | fields
            with self.subTest(case=case):
                with self.assertRaises(MemoryManagementContractValidationError) as raised:
                    MemoryItemForgetRequest.from_payload(payload)
                self.assertNotIn(str(payload["action_id"]), str(raised.exception))

    def test_forget_expected_revision_enforces_cross_language_integer_boundary(self) -> None:
        payload = {
            "schema_version": 1,
            "action_id": str(uuid.uuid4()),
            "memory_id": "memory-1",
            "memory_scope_id": "scope-1",
            "expected_revision": MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        }
        request = MemoryItemForgetRequest.from_payload(payload)

        self.assertEqual(
            request.payload["expected_revision"],
            MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
        )
        payload["expected_revision"] = MEMORY_MANAGEMENT_MAX_SAFE_INTEGER + 1
        with self.assertRaises(MemoryManagementContractValidationError):
            MemoryItemForgetRequest.from_payload(payload)

    def test_database_modes_are_exact(self) -> None:
        self.assertIs(
            memory_provider_database_mode_for_contract(
                capability_name="memory.items.query",
                contract_steward_plugin_id="ai.branespace.core.memory",
                contract_id="memory.items.query.v1",
                contract_digest=MEMORY_ITEMS_QUERY_CONTRACT_DIGEST,
            ),
            MemoryProviderDatabaseMode.READ,
        )
        self.assertIs(
            memory_provider_database_mode_for_contract(
                capability_name="memory.item.forget",
                contract_steward_plugin_id="ai.branespace.core.memory",
                contract_id="memory.item.forget.v1",
                contract_digest=MEMORY_ITEM_FORGET_CONTRACT_DIGEST,
            ),
            MemoryProviderDatabaseMode.WRITE,
        )


if __name__ == "__main__":
    unittest.main()
