from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import (
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrantAuditAction,
    PermissionValidationError,
    parse_permission_grant_audit_payload,
    permission_grant_audit_action_for_event_type,
)


class PermissionGrantAuditPayloadTests(unittest.TestCase):
    def test_permission_grant_audit_action_matches_event_type(self) -> None:
        self.assertIs(
            permission_grant_audit_action_for_event_type(PERMISSION_GRANTED_EVENT_TYPE),
            PermissionGrantAuditAction.GRANTED,
        )
        self.assertIs(
            permission_grant_audit_action_for_event_type(PERMISSION_REVOKED_EVENT_TYPE),
            PermissionGrantAuditAction.REVOKED,
        )

    def test_parse_permission_grant_audit_payload_accepts_exact_metadata_shape(
        self,
    ) -> None:
        parsed = parse_permission_grant_audit_payload(
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "high",
            }
        )

        self.assertEqual(parsed["caller_plugin_id"], "core.chat")
        self.assertEqual(parsed["capability_name"], "filesystem.write")
        self.assertEqual(parsed["risk_class"], "high")
        with self.assertRaises(TypeError):
            parsed["risk_class"] = "low"

    def test_parse_permission_grant_audit_payload_rejects_schema_drift_without_leaks(
        self,
    ) -> None:
        payload = {
            "caller_plugin_id": "core.chat",
            "capability_name": "filesystem.write",
            "risk_class": "high",
            "note": "never-print-this",
        }

        with self.assertRaises(PermissionValidationError) as raised:
            parse_permission_grant_audit_payload(payload)

        self.assertIn(
            "permission grant audit payload fields do not match schema", str(raised.exception)
        )
        self.assertNotIn("never-print-this", str(raised.exception))
        self.assertNotIn("note", str(raised.exception))

    def test_parse_permission_grant_audit_payload_rejects_invalid_field_values(
        self,
    ) -> None:
        cases = (
            {
                "caller_plugin_id": " core.chat ",
                "capability_name": "filesystem.write",
                "risk_class": "high",
            },
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "",
                "risk_class": "high",
            },
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "unsupported",
            },
        )

        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(PermissionValidationError):
                parse_permission_grant_audit_payload(payload)

    def test_permission_grant_audit_action_rejects_unknown_event_type_without_echoing_it(
        self,
    ) -> None:
        with self.assertRaises(PermissionValidationError) as raised:
            permission_grant_audit_action_for_event_type("kernel.permission.secret-never-print")

        self.assertIn("event type is not a permission grant audit event", str(raised.exception))
        self.assertNotIn("secret-never-print", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
