from __future__ import annotations

import unittest
from typing import Any

from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretValue,
    parse_secret_stored_payload,
)

SECRET_REF = "os:conn_0123456789abcdef0123456789abcdef.api_key"
CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
REQUIREMENT_NAME = "api_key"


class SecretLifecycleDomainTests(unittest.TestCase):
    def test_event_constants_are_stable(self) -> None:
        self.assertEqual(SECRET_EVENT_SOURCE, "kernel.secrets")
        self.assertEqual(SECRET_STORED_EVENT_TYPE, "kernel.secret.stored")
        self.assertEqual(SECRET_UPDATED_EVENT_TYPE, "kernel.secret.updated")
        self.assertEqual(SECRET_DELETED_EVENT_TYPE, "kernel.secret.deleted")

    def test_origin_rejects_invalid_command_id(self) -> None:
        for command_id in ("", " padded ", "command id", "command:id"):
            with (
                self.subTest(command_id=command_id),
                self.assertRaises(SecretLifecycleValidationError),
            ):
                SecretOrigin(
                    surface="cli",
                    authority="trusted_local_command",
                    command_id=command_id,
                )

    def test_compact_but_invalid_lifecycle_metadata_is_rejected(self) -> None:
        compact_invalid_payloads = (
            payload_with_nested(("connection_binding", "connection_id"), "conn_nothexbutcompact"),
            payload_with_nested(("connection_binding", "requirement_name"), "ApiKey"),
            payload_with_nested(("origin", "surface"), "desktop"),
            payload_with_nested(("origin", "authority"), "local_user"),
        )

        for payload in compact_invalid_payloads:
            with self.subTest(payload=payload), self.assertRaises(SecretLifecycleValidationError):
                parse_secret_stored_payload(payload)

    def test_secret_value_rejects_empty_padded_values_and_sanitizes_repr_and_str(self) -> None:
        raw_value = "sk-live-not-for-output"
        secret_value = SecretValue(raw_value)

        self.assertEqual(secret_value.reveal(), raw_value)
        self.assertNotIn(raw_value, repr(secret_value))
        self.assertNotIn(raw_value, str(secret_value))
        self.assertIn("redacted", repr(secret_value).lower())
        self.assertIn("redacted", str(secret_value).lower())

        for value in ("", " ", " padded", "padded ", "\nsecret"):
            with self.subTest(value=value), self.assertRaises(SecretLifecycleValidationError):
                SecretValue(value)


def expected_payload() -> dict[str, Any]:
    return {
        "secret_ref": SECRET_REF,
        "namespace": "os",
        "connection_binding": {
            "connection_id": CONNECTION_ID,
            "requirement_name": REQUIREMENT_NAME,
        },
        "origin": {
            "surface": "cli",
            "authority": "trusted_local_command",
        },
    }


def payload_with_nested(path: tuple[str, str], value: Any) -> dict[str, Any]:
    payload = expected_payload()
    put_nested(payload, path, value)
    return payload


def put_nested(payload: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    target: Any = payload
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value


if __name__ == "__main__":
    unittest.main()
