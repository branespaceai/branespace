from __future__ import annotations

import unittest

from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_OBSERVE_REQUEST_SCHEMA_ID,
    MEMORY_OBSERVE_RESPONSE_SCHEMA_ID,
    MEMORY_RECALL_CAPABILITY_NAME,
    MEMORY_RECALL_REQUEST_SCHEMA_ID,
    MEMORY_RECALL_RESPONSE_SCHEMA_ID,
    MEMORY_REVECTORIZE_CAPABILITY_NAME,
    MEMORY_REVECTORIZE_REQUEST_SCHEMA_ID,
    MEMORY_REVECTORIZE_RESPONSE_SCHEMA_ID,
    MemoryObserveRequest,
    MemoryOperationContractValidationError,
    MemoryRecallRequest,
    MemoryRecallResponse,
)


def text_request_payload(text: str = "remember this") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
    }


def _assert_rejected(test: unittest.TestCase, dto_type: type, **cases: object) -> None:
    for case, payload in cases.items():
        with test.subTest(dto_type=dto_type.__name__, case=case):
            with test.assertRaises(MemoryOperationContractValidationError) as raised:
                dto_type.from_payload(payload)
            test.assertNotIn("secret-token-123", str(raised.exception))


class MemoryOperationIdentityTests(unittest.TestCase):
    def test_capability_and_schema_identities_are_exact(self) -> None:
        self.assertEqual(MEMORY_OBSERVE_CAPABILITY_NAME, "memory.observe")
        self.assertEqual(
            MEMORY_OBSERVE_REQUEST_SCHEMA_ID,
            "memory.observe.request.v1",
        )
        self.assertEqual(
            MEMORY_OBSERVE_RESPONSE_SCHEMA_ID,
            "memory.observe.response.v1",
        )
        self.assertEqual(MEMORY_RECALL_CAPABILITY_NAME, "memory.recall")
        self.assertEqual(
            MEMORY_RECALL_REQUEST_SCHEMA_ID,
            "memory.recall.request.v1",
        )
        self.assertEqual(
            MEMORY_RECALL_RESPONSE_SCHEMA_ID,
            "memory.recall.response.v1",
        )
        self.assertEqual(MEMORY_REVECTORIZE_CAPABILITY_NAME, "memory.revectorize")
        self.assertEqual(
            MEMORY_REVECTORIZE_REQUEST_SCHEMA_ID,
            "memory.revectorize.request.v1",
        )
        self.assertEqual(
            MEMORY_REVECTORIZE_RESPONSE_SCHEMA_ID,
            "memory.revectorize.response.v1",
        )


class MemoryTextRequestContractTests(unittest.TestCase):
    def test_observe_and_recall_reject_invalid_versions_types_and_surrogates(self) -> None:
        for dto_type in (MemoryObserveRequest, MemoryRecallRequest):
            _assert_rejected(
                self,
                dto_type,
                null=None,
                array=[],
                empty={},
                version={**text_request_payload("x"), "schema_version": 2},
                boolean_version={**text_request_payload("x"), "schema_version": True},
                input_type={"schema_version": 1, "input": "not-an-array"},
                block_type={"schema_version": 1, "input": ["not-an-object"]},
                image={"schema_version": 1, "input": [{"type": "image", "text": "x"}]},
                numeric_text={"schema_version": 1, "input": [{"type": "text", "text": 1}]},
                surrogate=text_request_payload("invalid\ud800text"),
                extra={
                    "schema_version": 1,
                    "input": [{"type": "text", "text": "x", "extra": True}],
                },
            )


class MemoryRecallResponseContractTests(unittest.TestCase):
    def test_response_rejects_invalid_shape_without_echoing_content(self) -> None:
        _assert_rejected(
            self,
            MemoryRecallResponse,
            null=None,
            empty={},
            version={"schema_version": 2, "items": []},
            boolean_version={"schema_version": True, "items": []},
            items_type={"schema_version": 1, "items": "not-an-array"},
            item_type={"schema_version": 1, "items": ["not-an-object"]},
            numeric_text={"schema_version": 1, "items": [{"text": 1}]},
            surrogate={"schema_version": 1, "items": [{"text": "invalid\udffftext"}]},
            score={"schema_version": 1, "items": [{"text": "secret-token-123", "score": 1}]},
            private_id={
                "schema_version": 1,
                "items": [{"text": "safe"}],
                "private_memory_id": "secret-token-123",
            },
        )


if __name__ == "__main__":
    unittest.main()
