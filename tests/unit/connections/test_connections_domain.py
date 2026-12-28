from __future__ import annotations

import unittest

from branespace.kernel.domain.substrate.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionOrigin,
    ConnectionValidationError,
    new_connection_id,
    validate_connection_id,
)
from branespace.kernel.domain.substrate.secrets import (
    SecretValueValidationError,
    validate_no_raw_secret_values,
)


class ConnectionDomainTests(unittest.TestCase):
    def test_connection_event_constants_are_stable(self) -> None:
        self.assertEqual(CONNECTION_EVENT_SOURCE, "kernel.connections")
        self.assertEqual(CONNECTION_CREATED_EVENT_TYPE, "kernel.connection.created")
        self.assertEqual(CONNECTION_UPDATED_EVENT_TYPE, "kernel.connection.updated")
        self.assertEqual(CONNECTION_DISABLED_EVENT_TYPE, "kernel.connection.disabled")
        self.assertEqual(CONNECTION_DELETED_EVENT_TYPE, "kernel.connection.deleted")
        self.assertEqual(CONNECTION_DEFAULT_SET_EVENT_TYPE, "kernel.connection.default_set")

    def test_connection_id_requires_host_generated_shape(self) -> None:
        value = validate_connection_id("conn_0123456789abcdef0123456789abcdef")

        self.assertEqual(value, "conn_0123456789abcdef0123456789abcdef")
        for invalid in (
            "",
            " conn_0123456789abcdef0123456789abcdef",
            "connection_0123456789abcdef0123456789abcdef",
            "conn_0123456789abcdef0123456789abcdeg",
            "conn_0123",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ConnectionValidationError):
                validate_connection_id(invalid)

    def test_new_connection_id_uses_host_generated_shape(self) -> None:
        self.assertRegex(new_connection_id(), r"^conn_[0-9a-f]{32}$")

    def test_origin_is_bounded(self) -> None:
        origin = ConnectionOrigin(surface="cli", authority="trusted_local_command")

        self.assertEqual(
            origin.to_payload(), {"surface": "cli", "authority": "trusted_local_command"}
        )
        for payload in (
            {"surface": "browser", "authority": "trusted_local_command"},
            {"surface": "cli", "authority": "plugin"},
            {"surface": "cli", "authority": "trusted_local_command", "token": "secret"},
            {"surface": "cli", "authority": "trusted_local_command", "command_id": " padded "},
        ):
            with self.subTest(payload=payload), self.assertRaises(ConnectionValidationError):
                ConnectionOrigin.from_payload(payload)

    def test_compact_secret_refs_map_is_allowed_in_durable_payloads(self) -> None:
        validate_no_raw_secret_values({"secret_refs": {"api_key": "os:openai.personal"}})

        for invalid_ref in (
            "sk-raw-value",
            "dotenv:/Users/alice/private.env",
            "env:https://example.test/key",
            r"dotenv:C:\Users\alice\private.env",
        ):
            with (
                self.subTest(invalid_ref=invalid_ref),
                self.assertRaises(SecretValueValidationError),
            ):
                validate_no_raw_secret_values({"secret_refs": {"api_key": invalid_ref}})


if __name__ == "__main__":
    unittest.main()
