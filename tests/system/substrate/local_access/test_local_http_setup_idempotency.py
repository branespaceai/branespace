from __future__ import annotations

import unittest
from datetime import UTC, datetime, timedelta, timezone

from branespace.app.services.governance.local_access.http_setup import (
    IDEMPOTENCY_TTL,
    redacted_setup_payload,
    setup_request_digest,
    timestamp_string,
    utc_now,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyScope,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN


class LocalHttpSetupIdempotencyTests(unittest.TestCase):
    def test_redacts_secret_value_fields_before_digesting(self) -> None:
        payload = {
            "secret_ref": "os:shared.openai",
            "secret_value": "sk-live-not-for-output",
        }

        redacted = redacted_setup_payload(payload)

        self.assertEqual(redacted["secret_value"], "<secret-supplied>")
        self.assertNotIn("sk-live-not-for-output", repr(redacted))

    def test_redacts_nested_secret_values_mapping_before_digesting(self) -> None:
        payload = {
            "connection_type_id": "ai.branespace.provider.openai.connection.account",
            "display_name": "OpenAI",
            "settings": {},
            "secret_values": {"api_key": "sk-live-not-for-output"},
            "explicit_secret_refs": {},
            "set_default": True,
        }

        redacted = redacted_setup_payload(payload)

        self.assertEqual(redacted["secret_values"], {"api_key": "<secret-supplied>"})
        self.assertNotIn("sk-live-not-for-output", repr(redacted))

    def test_digest_ignores_secret_material_but_not_non_secret_shape(self) -> None:
        scope = CommandIdempotencyScope(
            command_name="kernel.connections.onboard",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="app_home:/tmp/example",
        )
        first = {
            "connection_type_id": "ai.branespace.provider.openai.connection.account",
            "display_name": "OpenAI",
            "settings": {},
            "secret_values": {"api_key": "sk-first"},
            "explicit_secret_refs": {},
            "set_default": True,
        }
        second = {**first, "secret_values": {"api_key": "sk-second"}}
        third = {**first, "display_name": "OpenAI work"}

        self.assertEqual(
            setup_request_digest(scope=scope, payload=first),
            setup_request_digest(scope=scope, payload=second),
        )
        self.assertNotEqual(
            setup_request_digest(scope=scope, payload=first),
            setup_request_digest(scope=scope, payload=third),
        )

    def test_timestamp_helpers_use_utc_seconds(self) -> None:
        now = utc_now()

        self.assertIsNotNone(now.tzinfo)
        self.assertEqual(now.utcoffset(), timedelta(0))
        self.assertEqual(IDEMPOTENCY_TTL, timedelta(hours=24))
        self.assertEqual(
            timestamp_string(
                datetime(2026, 7, 3, 15, 4, 5, 123456, tzinfo=timezone(timedelta(hours=2)))
            ),
            "2026-07-03T13:04:05Z",
        )
        self.assertEqual(
            timestamp_string(datetime(2026, 7, 3, 13, 4, 5, 999999, tzinfo=UTC)),
            "2026-07-03T13:04:05Z",
        )

    def test_setup_request_digest_requires_json_object_payload(self) -> None:
        scope = CommandIdempotencyScope(
            command_name="kernel.secrets.store",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="app_home:/tmp/example",
        )

        with self.assertRaisesRegex(ValueError, "setup payload must be a JSON object."):
            setup_request_digest(scope=scope, payload=["not", "an", "object"])  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
