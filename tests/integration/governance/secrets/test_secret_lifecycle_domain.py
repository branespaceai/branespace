from __future__ import annotations

import unittest
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.substrate.secrets import (
    SECRET_DELETED_EVENT_TYPE,
    SECRET_EVENT_SOURCE,
    SECRET_STORED_EVENT_TYPE,
    SECRET_UPDATED_EVENT_TYPE,
    SecretLifecycleValidationError,
    SecretOrigin,
    SecretValue,
    parse_secret_deleted_payload,
    parse_secret_stored_payload,
    parse_secret_updated_payload,
    secret_deleted_payload,
    secret_stored_payload,
    secret_updated_payload,
)

SECRET_REF = "os:conn_0123456789abcdef0123456789abcdef.api_key"
UNBOUND_SECRET_REF = "os:shared.openai.team"
CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
REQUIREMENT_NAME = "api_key"
ORIGIN = SecretOrigin(surface="cli", authority="trusted_local_command")


class SecretLifecycleDomainTests(unittest.TestCase):
    def test_event_constants_are_stable(self) -> None:
        self.assertEqual(SECRET_EVENT_SOURCE, "kernel.secrets")
        self.assertEqual(SECRET_STORED_EVENT_TYPE, "kernel.secret.stored")
        self.assertEqual(SECRET_UPDATED_EVENT_TYPE, "kernel.secret.updated")
        self.assertEqual(SECRET_DELETED_EVENT_TYPE, "kernel.secret.deleted")

    def test_stored_payload_round_trips_and_contains_no_secret_value_fields(self) -> None:
        payload = secret_stored_payload(
            secret_ref=SECRET_REF,
            connection_id=CONNECTION_ID,
            requirement_name=REQUIREMENT_NAME,
            origin=ORIGIN,
        )

        self.assertEqual(payload, expected_payload())
        self.assertEqual(parse_secret_stored_payload(payload), expected_payload())
        self.assert_no_secret_value_keys(payload)

    def test_updated_and_deleted_payloads_use_the_same_metadata_only_shape(self) -> None:
        cases = (
            ("updated", secret_updated_payload, parse_secret_updated_payload),
            ("deleted", secret_deleted_payload, parse_secret_deleted_payload),
        )

        for label, builder, parser in cases:
            with self.subTest(label=label):
                payload = builder(
                    secret_ref=SECRET_REF,
                    connection_id=CONNECTION_ID,
                    requirement_name=REQUIREMENT_NAME,
                    origin=ORIGIN,
                )

                self.assertEqual(payload, expected_payload())
                self.assertEqual(parser(payload), expected_payload())
                self.assert_no_secret_value_keys(payload)

    def test_unbound_standalone_payload_round_trips_without_connection_binding(self) -> None:
        payload = secret_stored_payload(secret_ref=UNBOUND_SECRET_REF, origin=ORIGIN)

        self.assertEqual(payload, expected_unbound_payload())
        self.assertEqual(parse_secret_stored_payload(payload), expected_unbound_payload())
        self.assert_no_secret_value_keys(payload)

    def test_unbound_updated_and_deleted_payloads_omit_connection_binding(self) -> None:
        cases = (
            ("updated", secret_updated_payload, parse_secret_updated_payload),
            ("deleted", secret_deleted_payload, parse_secret_deleted_payload),
        )

        for label, builder, parser in cases:
            with self.subTest(label=label):
                payload = builder(secret_ref=UNBOUND_SECRET_REF, origin=ORIGIN)

                self.assertEqual(payload, expected_unbound_payload())
                self.assertEqual(parser(payload), expected_unbound_payload())
                self.assert_no_secret_value_keys(payload)

    def test_half_bound_payload_builders_are_rejected(self) -> None:
        cases = (
            {"connection_id": CONNECTION_ID, "requirement_name": None},
            {"connection_id": None, "requirement_name": REQUIREMENT_NAME},
        )

        for override in cases:
            with self.subTest(override=override), self.assertRaises(SecretLifecycleValidationError):
                secret_stored_payload(secret_ref=UNBOUND_SECRET_REF, origin=ORIGIN, **override)

    def test_bound_payload_builder_requires_host_generated_ref_for_binding(self) -> None:
        with self.assertRaises(SecretLifecycleValidationError):
            secret_stored_payload(
                secret_ref=UNBOUND_SECRET_REF,
                connection_id=CONNECTION_ID,
                requirement_name=REQUIREMENT_NAME,
                origin=ORIGIN,
            )

    def test_bound_payload_parser_requires_host_generated_ref_for_binding(self) -> None:
        payload = expected_payload()
        payload["secret_ref"] = UNBOUND_SECRET_REF
        payload["namespace"] = "os"

        with self.assertRaises(SecretLifecycleValidationError):
            parse_secret_stored_payload(payload)

    def test_origin_supports_bounded_surfaces_and_command_id_round_trip(self) -> None:
        for surface in ("local_http", "web_shell", "runtime"):
            with self.subTest(surface=surface):
                origin = SecretOrigin(
                    surface=surface,
                    authority="trusted_local_command",
                    command_id="secret-command-001",
                )
                payload = origin.to_payload()

                self.assertEqual(
                    payload,
                    {
                        "surface": surface,
                        "authority": "trusted_local_command",
                        "command_id": "secret-command-001",
                    },
                )
                self.assertEqual(SecretOrigin.from_payload(payload), origin)
                self.assertEqual(
                    parse_secret_stored_payload(
                        secret_stored_payload(secret_ref=UNBOUND_SECRET_REF, origin=origin)
                    )["origin"],
                    payload,
                )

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

    def test_lifecycle_metadata_rejects_raw_secret_shaped_scalar_values(self) -> None:
        raw_secret_refs = (
            "os:sk-live-not-for-output",
            "os:sk_live_not_for_output",
            "os:ghp_notforoutput",
        )

        for raw_secret_ref in raw_secret_refs:
            with self.subTest(raw_secret_ref=raw_secret_ref):
                with self.assertRaises(SecretLifecycleValidationError):
                    secret_stored_payload(secret_ref=raw_secret_ref, origin=ORIGIN)

                payload = expected_unbound_payload()
                payload["secret_ref"] = raw_secret_ref

                with self.assertRaises(SecretLifecycleValidationError):
                    parse_secret_stored_payload(payload)

        with self.assertRaises(SecretLifecycleValidationError):
            SecretOrigin(
                surface="cli",
                authority="trusted_local_command",
                command_id="xoxb-not-for-output",
            )

    def test_raw_secret_like_keys_are_rejected_at_each_payload_level(self) -> None:
        cases = (
            ("top_level_secret_value", ("secret_value",), "sk-live-raw"),
            ("top_level_token", ("token",), "bearer-raw"),
            ("binding_api_key", ("connection_binding", "api_key"), "sk-live-raw"),
            ("binding_value", ("connection_binding", "value"), "sk-live-raw"),
            ("origin_client_secret", ("origin", "client_secret"), "sk-live-raw"),
            ("origin_value", ("origin", "value"), "sk-live-raw"),
        )

        for label, path, value in cases:
            with self.subTest(label=label):
                payload = expected_payload()
                put_nested(payload, path, value)

                with self.assertRaises(SecretLifecycleValidationError):
                    parse_secret_stored_payload(payload)

    def test_malformed_secret_refs_origins_and_bindings_are_rejected(self) -> None:
        malformed_payloads = (
            payload_with("secret_ref", "os:bad ref"),
            payload_with("namespace", "env"),
            payload_without("origin"),
            payload_with("unexpected", True),
            payload_with("connection_binding", "not-an-object"),
            payload_with_nested(("connection_binding", "connection_id"), " conn_bad"),
            payload_with_nested(("connection_binding", "requirement_name"), ""),
            payload_with_nested(("connection_binding", "extra"), True),
            payload_with("origin", "not-an-object"),
            payload_with_nested(("origin", "surface"), "cli shell"),
            payload_with_nested(("origin", "authority"), ""),
            payload_with_nested(("origin", "extra"), True),
        )

        for payload in malformed_payloads:
            with self.subTest(payload=payload), self.assertRaises(SecretLifecycleValidationError):
                parse_secret_stored_payload(payload)

        malformed_builder_args = (
            {"secret_ref": "os:bad ref"},
            {"connection_id": " conn_bad"},
            {"connection_id": "conn_nothexbutcompact"},
            {"requirement_name": ""},
            {"requirement_name": "ApiKey"},
            {"origin": {"surface": "cli", "authority": "trusted_local_command"}},
        )

        for override in malformed_builder_args:
            kwargs: dict[str, Any] = {
                "secret_ref": SECRET_REF,
                "connection_id": CONNECTION_ID,
                "requirement_name": REQUIREMENT_NAME,
                "origin": ORIGIN,
            }
            kwargs.update(override)

            with self.subTest(override=override), self.assertRaises(SecretLifecycleValidationError):
                secret_stored_payload(**kwargs)

        for surface, authority in (
            ("", "trusted_local_command"),
            (" cli", "trusted_local_command"),
            ("cli", ""),
            ("cli", "trusted local command"),
            ("desktop", "trusted_local_command"),
            ("cli", "local_user"),
        ):
            with (
                self.subTest(surface=surface, authority=authority),
                self.assertRaises(SecretLifecycleValidationError),
            ):
                SecretOrigin(surface=surface, authority=authority)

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

    def assert_no_secret_value_keys(self, value: Any) -> None:
        if isinstance(value, Mapping):
            for key, nested_value in value.items():
                self.assertNotIn(
                    key,
                    {"api_key", "client_secret", "password", "secret_value", "token", "value"},
                )
                self.assert_no_secret_value_keys(nested_value)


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


def expected_unbound_payload() -> dict[str, Any]:
    return {
        "secret_ref": UNBOUND_SECRET_REF,
        "namespace": "os",
        "origin": {
            "surface": "cli",
            "authority": "trusted_local_command",
        },
    }


def payload_with(key: str, value: Any) -> dict[str, Any]:
    payload = expected_payload()
    payload[key] = value
    return payload


def payload_without(key: str) -> dict[str, Any]:
    payload = expected_payload()
    del payload[key]
    return payload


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
