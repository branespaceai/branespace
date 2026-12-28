from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.permissions import list_permission_grant_audit_entries
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrantAuditAction,
    PermissionValidationError,
    parse_permission_grant_audit_payload,
    permission_grant_audit_action_for_event_type,
)
from tests.support.substrate.home import initialized_home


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

    def test_permission_grant_audit_action_rejects_unknown_event_type_without_echoing_it(
        self,
    ) -> None:
        with self.assertRaises(PermissionValidationError) as raised:
            permission_grant_audit_action_for_event_type("kernel.permission.secret-never-print")

        self.assertIn("event type is not a permission grant audit event", str(raised.exception))
        self.assertNotIn("secret-never-print", str(raised.exception))


def _append_grant(events, **extra):
    return events.append(
        event_type=PERMISSION_GRANTED_EVENT_TYPE,
        actor_id="grant-user",
        source=PERMISSION_EVENT_SOURCE,
        payload={
            "caller_plugin_id": "core.chat",
            "capability_name": "filesystem.write",
            "risk_class": "high",
            **extra,
        },
    )


class PermissionGrantAuditQueryTests(unittest.TestCase):
    def test_elapsed_page_budget_discards_partial_invalid_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                first = _append_grant(events)
                for extra in ({"unexpected": "diagnostic"}, {}):
                    _append_grant(events, **extra)
            with patch(
                "branespace.app.services.governance.permissions.audit_queries.monotonic",
                side_effect=(0.0, 0.0, 5.0),
            ):
                result = list_permission_grant_audit_entries(
                    home=app_home,
                    caller_plugin_id="absent.caller",
                    after_sequence=first.sequence,
                    limit=2,
                )
        self.assertEqual(result.database_error, "Permission audit inspection budget exhausted.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_entry_count, 0)
        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entries, ())
        self.assertEqual(result.after_sequence, first.sequence)

    def test_audit_query_rejects_invalid_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            invalid_calls = (
                {"after_sequence": -1},
                {"after_sequence": True},
                {"limit": 0},
                {"limit": 101},
                {"limit": True},
                {"caller_plugin_id": " core.chat "},
                {"capability_name": ""},
            )
            for kwargs in invalid_calls:
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    list_permission_grant_audit_entries(home=app_home, **kwargs)


if __name__ == "__main__":
    unittest.main()
