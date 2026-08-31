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
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    connection_created_payload,
    connection_default_set_payload,
    connection_deleted_payload,
    connection_disabled_payload,
    connection_updated_payload,
    new_connection_id,
    parse_connection_created_payload,
    parse_connection_default_set_payload,
    parse_connection_deleted_payload,
    parse_connection_disabled_payload,
    parse_connection_updated_payload,
    validate_connection_id,
    validate_connection_type_digest,
    validate_secret_ref_map,
)
from branespace.kernel.domain.substrate.events import Event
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

    def test_connection_type_digest_requires_sha256_hex(self) -> None:
        value = validate_connection_type_digest("sha256:" + "a" * 64)

        self.assertEqual(value, "sha256:" + "a" * 64)
        for invalid in ("", "sha256:" + "g" * 64, "sha256:" + "a" * 63, "md5:" + "a" * 64):
            with self.subTest(invalid=invalid), self.assertRaises(ConnectionValidationError):
                validate_connection_type_digest(invalid)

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

    def test_secret_ref_map_accepts_compact_refs_and_rejects_missing_unknown_or_invalid_refs(
        self,
    ) -> None:
        refs = validate_secret_ref_map(
            {"api_key": "os:openai.personal", "env_key": "env:OPENAI_API_KEY"},
            required_names=frozenset({"api_key"}),
            allowed_names=frozenset({"api_key", "env_key"}),
        )

        self.assertEqual(refs, {"api_key": "os:openai.personal", "env_key": "env:OPENAI_API_KEY"})
        invalid_cases = (
            ({}, "missing required secret ref: api_key"),
            ({"api_key": "not-a-ref"}, "secret ref must use"),
            ({"api_key": "os:openai", "extra": "os:extra"}, "unknown secret ref requirement"),
            ({" api_key": "os:openai"}, "secret ref requirement name must not be empty or padded"),
            ({"api_key": "os:sk-live-not-for-output"}, "secret ref name"),
            ({"api_key": "dotenv:/Users/alice/private.env"}, "secret ref name"),
            ({"api_key": "env:https://example.test/key"}, "secret ref name"),
            ({"api_key": r"dotenv:C:\Users\alice\private.env"}, "secret ref name"),
        )
        for value, message in invalid_cases:
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ConnectionValidationError, message),
            ):
                validate_secret_ref_map(
                    value,
                    required_names=frozenset({"api_key"}),
                    allowed_names=frozenset({"api_key"}),
                )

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

    def test_connection_created_payload_round_trips_and_is_event_safe(self) -> None:
        payload = connection_created_payload(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI personal",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "a" * 64,
            settings={"organization_id": "org_123"},
            secret_refs={"api_key": "os:openai.personal"},
            origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
        )
        parsed = parse_connection_created_payload(payload)

        self.assertEqual(parsed["connection_id"], "conn_0123456789abcdef0123456789abcdef")
        self.assertEqual(parsed["secret_refs"], {"api_key": "os:openai.personal"})
        Event(
            sequence=1,
            id="event",
            event_type=CONNECTION_CREATED_EVENT_TYPE,
            actor_id="user",
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
            created_at="2026-07-02T00:00:00.000Z",
        )

    def test_connection_updated_payload_round_trips_full_snapshot_and_is_event_safe(self) -> None:
        payload = connection_updated_payload(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI work",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "b" * 64,
            settings={"organization_id": "org_456", "project_id": "proj_123"},
            secret_refs={"api_key": "os:openai.work"},
            origin=ConnectionOrigin(
                surface="cli",
                authority="trusted_local_command",
                command_id="connection-update-001",
            ),
        )
        parsed = parse_connection_updated_payload(payload)

        self.assertEqual(
            parsed,
            {
                "connection_id": "conn_0123456789abcdef0123456789abcdef",
                "display_name": "OpenAI work",
                "connection_type_id": "ai.branespace.provider.openai.connection.account",
                "declaring_plugin_id": "ai.branespace.provider.openai",
                "connection_type_digest": "sha256:" + "b" * 64,
                "settings": {"organization_id": "org_456", "project_id": "proj_123"},
                "secret_refs": {"api_key": "os:openai.work"},
                "origin": {
                    "surface": "cli",
                    "authority": "trusted_local_command",
                    "command_id": "connection-update-001",
                },
            },
        )
        Event(
            sequence=1,
            id="event",
            event_type=CONNECTION_UPDATED_EVENT_TYPE,
            actor_id="user",
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
            created_at="2026-07-02T00:00:00.000Z",
        )

    def test_connection_snapshot_validation_reports_declaring_plugin_id_field(self) -> None:
        with self.assertRaisesRegex(ConnectionValidationError, "declaring_plugin_id"):
            connection_created_payload(
                connection_id="conn_0123456789abcdef0123456789abcdef",
                display_name="OpenAI personal",
                connection_type_id="ai.branespace.provider.openai.connection.account",
                declaring_plugin_id="Invalid.Plugin",
                connection_type_digest="sha256:" + "a" * 64,
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
            )

    def test_connection_settings_reject_raw_secret_like_values(self) -> None:
        with self.assertRaises(ConnectionValidationError):
            connection_created_payload(
                connection_id="conn_0123456789abcdef0123456789abcdef",
                display_name="OpenAI personal",
                connection_type_id="ai.branespace.provider.openai.connection.account",
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest="sha256:" + "a" * 64,
                settings={"api_key": "sk-raw-value"},
                secret_refs={"api_key": "os:openai.personal"},
                origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
            )

    def test_connection_settings_reject_credentials_embedded_in_urls(self) -> None:
        for endpoint_url in (
            "https://fixture-user:embedded-value@example.invalid/api",
            "https://example.invalid/api?access_token=embedded-value",
            "https://example.invalid/api?key=embedded-value",
            "https://example.invalid/api?X-Amz-Signature=embedded-value",
            "https://example.invalid/api#token=embedded-value",
        ):
            with (
                self.subTest(endpoint_url=endpoint_url),
                self.assertRaises(ConnectionValidationError),
            ):
                connection_created_payload(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    display_name="Remote service",
                    connection_type_id="example.remote.connection",
                    declaring_plugin_id="example.remote",
                    connection_type_digest="sha256:" + "a" * 64,
                    settings={"endpoint_url": endpoint_url},
                    secret_refs={"authority_credential": "os:example.remote"},
                    origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
                )

        payload = connection_created_payload(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="Remote service",
            connection_type_id="example.remote.connection",
            declaring_plugin_id="example.remote",
            connection_type_digest="sha256:" + "a" * 64,
            settings={"endpoint_url": "https://example.invalid/api?region=eu&limit=10"},
            secret_refs={"authority_credential": "os:example.remote"},
            origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
        )

        self.assertEqual(
            payload["settings"]["endpoint_url"],
            "https://example.invalid/api?region=eu&limit=10",
        )

    def test_lifecycle_payloads_round_trip(self) -> None:
        origin = ConnectionOrigin(surface="cli", authority="trusted_local_command")

        self.assertEqual(
            parse_connection_disabled_payload(
                connection_disabled_payload(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_id"],
            "conn_0123456789abcdef0123456789abcdef",
        )
        self.assertEqual(
            parse_connection_deleted_payload(
                connection_deleted_payload(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_id"],
            "conn_0123456789abcdef0123456789abcdef",
        )
        self.assertEqual(
            parse_connection_default_set_payload(
                connection_default_set_payload(
                    connection_type_id="ai.branespace.provider.openai.connection.account",
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_type_id"],
            "ai.branespace.provider.openai.connection.account",
        )

    def test_connection_record_validates_deleted_metadata(self) -> None:
        record = ConnectionRecord(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI personal",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "a" * 64,
            status=ConnectionStatus.ACTIVE,
            settings={},
            secret_refs={"api_key": "os:openai.personal"},
            created_at="2026-07-02T00:00:00.000Z",
            updated_at="2026-07-02T00:00:00.000Z",
        )

        self.assertEqual(record.status, ConnectionStatus.ACTIVE)
        with self.assertRaises(ConnectionValidationError):
            ConnectionRecord(
                connection_id="conn_0123456789abcdef0123456789abcdef",
                display_name="OpenAI personal",
                connection_type_id="ai.branespace.provider.openai.connection.account",
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest="sha256:" + "a" * 64,
                status=ConnectionStatus.DELETED,
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                created_at="2026-07-02T00:00:00.000Z",
                updated_at="2026-07-02T00:00:00.000Z",
                deleted_at=None,
            )


if __name__ == "__main__":
    unittest.main()
