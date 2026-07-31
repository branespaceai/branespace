from __future__ import annotations

import unittest
from typing import Any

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
    MemoryObserveResponse,
    MemoryOperationContractValidationError,
    MemoryRecallRequest,
    MemoryRecallResponse,
    MemoryRevectorizeRequest,
    MemoryRevectorizeResponse,
    validate_memory_observe_request_payload,
    validate_memory_observe_response_payload,
    validate_memory_recall_request_payload,
    validate_memory_recall_response_payload,
    validate_memory_revectorize_request_payload,
    validate_memory_revectorize_response_payload,
)


def text_request_payload(text: str = "remember this") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
    }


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
    def test_observe_and_recall_requests_accept_text_and_freeze_source(self) -> None:
        cases = (
            (
                MemoryObserveRequest,
                validate_memory_observe_request_payload,
            ),
            (
                MemoryRecallRequest,
                validate_memory_recall_request_payload,
            ),
        )

        for dto_type, validator in cases:
            with self.subTest(dto_type=dto_type.__name__):
                source = text_request_payload("stable memory input")
                request = dto_type.from_payload(source)
                validated = validator(source)

                source["input"][0]["text"] = "changed"  # type: ignore[index]

                self.assertEqual(
                    request.payload["input"][0]["text"],
                    "stable memory input",
                )
                self.assertEqual(
                    validated["input"][0]["text"],
                    "stable memory input",
                )
                with self.assertRaises(TypeError):
                    request.payload["schema_version"] = 2
                with self.assertRaises(TypeError):
                    request.payload["input"][0]["text"] = "changed"
                with self.assertRaises(TypeError):
                    validated["input"][0]["text"] = "changed"

    def test_observe_and_recall_direct_construction_validates_payload(self) -> None:
        for dto_type in (MemoryObserveRequest, MemoryRecallRequest):
            with self.subTest(dto_type=dto_type.__name__):
                request = dto_type(text_request_payload("direct input"))

                self.assertEqual(request.payload["schema_version"], 1)
                self.assertEqual(request.payload["input"][0]["type"], "text")
                with self.assertRaises(MemoryOperationContractValidationError):
                    dto_type({"schema_version": 1, "input": []})

    def test_observe_and_recall_enforce_input_and_text_bounds(self) -> None:
        invalid_payloads = (
            {"schema_version": 1, "input": []},
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "x"} for _ in range(65)],
            },
            text_request_payload(""),
            text_request_payload("x" * 32_769),
        )

        for dto_type in (MemoryObserveRequest, MemoryRecallRequest):
            for index, payload in enumerate(invalid_payloads):
                with (
                    self.subTest(dto_type=dto_type.__name__, case=index),
                    self.assertRaises(MemoryOperationContractValidationError),
                ):
                    dto_type.from_payload(payload)

        boundary_payload = {
            "schema_version": 1,
            "input": [{"type": "text", "text": "x" * 32_768} for _ in range(64)],
        }
        self.assertEqual(
            len(MemoryObserveRequest.from_payload(boundary_payload).payload["input"]),
            64,
        )
        self.assertEqual(
            len(MemoryRecallRequest.from_payload(boundary_payload).payload["input"]),
            64,
        )

    def test_observe_and_recall_accept_schema_valid_multibyte_aggregate(self) -> None:
        payload = {
            "schema_version": 1,
            "input": [{"type": "text", "text": chr(0x1F642) * 32_768} for _ in range(17)],
        }

        self.assertEqual(len(MemoryObserveRequest.from_payload(payload).payload["input"]), 17)
        self.assertEqual(len(MemoryRecallRequest.from_payload(payload).payload["input"]), 17)

    def test_observe_and_recall_reject_invalid_versions_types_and_surrogates(self) -> None:
        invalid_payloads: tuple[Any, ...] = (
            None,
            [],
            {},
            {"schema_version": 2, "input": [{"type": "text", "text": "x"}]},
            {"schema_version": True, "input": [{"type": "text", "text": "x"}]},
            {"schema_version": 1, "input": "not-an-array"},
            {"schema_version": 1, "input": ["not-an-object"]},
            {"schema_version": 1, "input": [{"type": "image", "text": "x"}]},
            {"schema_version": 1, "input": [{"type": "text", "text": 1}]},
            text_request_payload("invalid\ud800text"),
            {
                "schema_version": 1,
                "input": [{"type": "text", "text": "x", "extra": True}],
            },
        )

        for dto_type in (MemoryObserveRequest, MemoryRecallRequest):
            for index, payload in enumerate(invalid_payloads):
                with (
                    self.subTest(dto_type=dto_type.__name__, case=index),
                    self.assertRaises(MemoryOperationContractValidationError),
                ):
                    dto_type.from_payload(payload)

    def test_mediation_context_is_not_admitted_to_memory_request_payloads(self) -> None:
        mediation_fields = (
            "authority_scope",
            "binding",
            "database",
            "metadata",
            "model",
            "provider_id",
        )

        for dto_type in (MemoryObserveRequest, MemoryRecallRequest):
            for field_name in mediation_fields:
                payload = text_request_payload("secret-token-123")
                payload[field_name] = "secret-token-123"
                with (
                    self.subTest(dto_type=dto_type.__name__, field_name=field_name),
                    self.assertRaises(
                        MemoryOperationContractValidationError,
                    ) as raised,
                ):
                    dto_type.from_payload(payload)

                self.assertNotIn("secret-token-123", str(raised.exception))


class MemoryObserveResponseContractTests(unittest.TestCase):
    def test_response_accepts_both_dispositions_and_is_immutable(self) -> None:
        for disposition in ("retained", "declined"):
            source = {"schema_version": 1, "disposition": disposition}

            response = MemoryObserveResponse.from_payload(source)
            validated = validate_memory_observe_response_payload(source)
            source["disposition"] = "changed"

            self.assertEqual(response.payload["disposition"], disposition)
            self.assertEqual(validated["disposition"], disposition)
            with self.assertRaises(TypeError):
                response.payload["disposition"] = "declined"
            with self.assertRaises(TypeError):
                validated["disposition"] = "declined"

    def test_response_rejects_invalid_shape_without_echoing_content(self) -> None:
        invalid_payloads: tuple[Any, ...] = (
            None,
            {},
            {"schema_version": 2, "disposition": "retained"},
            {"schema_version": True, "disposition": "retained"},
            {"schema_version": 1},
            {"schema_version": 1, "disposition": True},
            {"schema_version": 1, "disposition": "secret-token-123"},
            {
                "schema_version": 1,
                "disposition": "retained",
                "memory_id": "secret-token-123",
            },
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(
                    MemoryOperationContractValidationError,
                ) as raised,
            ):
                MemoryObserveResponse.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))


class MemoryRecallResponseContractTests(unittest.TestCase):
    def test_response_accepts_empty_or_ordered_items_and_freezes_source(self) -> None:
        empty = MemoryRecallResponse.from_payload({"schema_version": 1, "items": []})
        self.assertEqual(empty.payload["items"], ())

        source = {
            "schema_version": 1,
            "items": [{"text": "first"}, {"text": "second"}],
        }
        response = MemoryRecallResponse.from_payload(source)
        validated = validate_memory_recall_response_payload(source)
        source["items"][0]["text"] = "changed"  # type: ignore[index]

        self.assertEqual(response.payload["items"][0]["text"], "first")
        self.assertEqual(response.payload["items"][1]["text"], "second")
        self.assertEqual(validated["items"][0]["text"], "first")
        with self.assertRaises(TypeError):
            response.payload["items"][0]["text"] = "changed"
        with self.assertRaises(TypeError):
            validated["items"][0]["text"] = "changed"

    def test_response_enforces_item_and_text_bounds(self) -> None:
        boundary = {
            "schema_version": 1,
            "items": [{"text": "x" * 8_192} for _ in range(32)],
        }
        self.assertEqual(
            len(MemoryRecallResponse.from_payload(boundary).payload["items"]),
            32,
        )

        invalid_payloads = (
            {
                "schema_version": 1,
                "items": [{"text": "x"} for _ in range(33)],
            },
            {"schema_version": 1, "items": [{"text": ""}]},
            {"schema_version": 1, "items": [{"text": "x" * 8_193}]},
        )
        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(MemoryOperationContractValidationError),
            ):
                MemoryRecallResponse.from_payload(payload)

    def test_response_accepts_schema_valid_multibyte_aggregate(self) -> None:
        payload = {
            "schema_version": 1,
            "items": [{"text": chr(0x1F642) * 8_192} for _ in range(9)],
        }

        response = MemoryRecallResponse.from_payload(payload)

        self.assertEqual(len(response.payload["items"]), 9)

    def test_response_rejects_invalid_shape_without_echoing_content(self) -> None:
        invalid_payloads: tuple[Any, ...] = (
            None,
            {},
            {"schema_version": 2, "items": []},
            {"schema_version": True, "items": []},
            {"schema_version": 1, "items": "not-an-array"},
            {"schema_version": 1, "items": ["not-an-object"]},
            {"schema_version": 1, "items": [{"text": 1}]},
            {"schema_version": 1, "items": [{"text": "invalid\udffftext"}]},
            {
                "schema_version": 1,
                "items": [{"text": "secret-token-123", "score": 1}],
            },
            {
                "schema_version": 1,
                "items": [{"text": "safe"}],
                "private_memory_id": "secret-token-123",
            },
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(
                    MemoryOperationContractValidationError,
                ) as raised,
            ):
                MemoryRecallResponse.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))


class MemoryRevectorizeContractTests(unittest.TestCase):
    def test_request_is_exact_and_immutable(self) -> None:
        source = {"schema_version": 1}

        request = MemoryRevectorizeRequest.from_payload(source)
        validated = validate_memory_revectorize_request_payload(source)
        source["schema_version"] = 2

        self.assertEqual(request.payload["schema_version"], 1)
        self.assertEqual(validated["schema_version"], 1)
        with self.assertRaises(TypeError):
            request.payload["schema_version"] = 2
        with self.assertRaises(TypeError):
            validated["schema_version"] = 2

    def test_request_rejects_versions_types_and_mediation_fields_content_blindly(self) -> None:
        invalid_payloads: tuple[Any, ...] = (
            None,
            {},
            {"schema_version": 2},
            {"schema_version": True},
            {"schema_version": "1"},
            {"schema_version": 1, "model": "secret-token-123"},
            {"schema_version": 1, "database": "secret-token-123"},
            {"schema_version": 1, "provider_id": "secret-token-123"},
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(
                    MemoryOperationContractValidationError,
                ) as raised,
            ):
                MemoryRevectorizeRequest.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))

    def test_response_accepts_exact_outcomes_and_is_immutable(self) -> None:
        for outcome in ("activated", "already_active"):
            source = {"schema_version": 1, "outcome": outcome}

            response = MemoryRevectorizeResponse.from_payload(source)
            validated = validate_memory_revectorize_response_payload(source)
            source["outcome"] = "changed"

            self.assertEqual(response.payload["outcome"], outcome)
            self.assertEqual(validated["outcome"], outcome)
            with self.assertRaises(TypeError):
                response.payload["outcome"] = "activated"
            with self.assertRaises(TypeError):
                validated["outcome"] = "activated"

    def test_response_rejects_invalid_shape_without_echoing_content(self) -> None:
        invalid_payloads: tuple[Any, ...] = (
            None,
            {},
            {"schema_version": 2, "outcome": "activated"},
            {"schema_version": True, "outcome": "activated"},
            {"schema_version": 1},
            {"schema_version": 1, "outcome": True},
            {"schema_version": 1, "outcome": "secret-token-123"},
            {
                "schema_version": 1,
                "outcome": "activated",
                "memory_count": "secret-token-123",
            },
        )

        for index, payload in enumerate(invalid_payloads):
            with (
                self.subTest(case=index),
                self.assertRaises(
                    MemoryOperationContractValidationError,
                ) as raised,
            ):
                MemoryRevectorizeResponse.from_payload(payload)

            self.assertNotIn("secret-token-123", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
