from __future__ import annotations

import unittest
import uuid

from branespace.kernel.domain.memory.memory_management import (
    MEMORY_MANAGEMENT_MAX_SAFE_INTEGER,
    MemoryItemForgetRequest,
    MemoryItemForgetResponse,
    MemoryItemsQueryRequest,
    MemoryItemsQueryResponse,
    MemoryManagementContractValidationError,
)


def _item(*, ordinal: int, text: str = "retained memory") -> dict[str, object]:
    return {
        "memory_id": f"memory-{ordinal}",
        "memory_scope_id": "scope-1",
        "revision": 1,
        "retained_sequence": ordinal,
        "text": text,
    }


class MemoryManagementContractTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
