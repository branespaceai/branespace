from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.permissions import list_permission_grant_audit_entries
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrantAuditAction,
    PermissionValidationError,
    parse_permission_grant_audit_payload,
    permission_grant_audit_action_for_event_type,
)
from tests.integration.governance.permissions.grant_fixture import (
    MALFORMED_AUDIT_PAYLOAD,
    append_audit_marker,
    insert_malformed_audit_row,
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


class PermissionGrantAuditQueryTests(unittest.TestCase):
    def test_lists_grant_revoke_and_regrant_history_in_ledger_order(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="grant-user",
            )
            revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="revoke-user",
            )
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="grant-user-2",
            )

            result = list_permission_grant_audit_entries(home=app_home)

        self.assertIsNone(result.database_error)
        self.assertEqual(result.after_sequence, 0)
        self.assertEqual(result.limit, 50)
        self.assertEqual(result.caller_plugin_id, None)
        self.assertEqual(result.capability_name, None)
        self.assertEqual(result.returned_count, 3)
        self.assertEqual(result.invalid_entry_count, 0)
        self.assertEqual(result.invalid_entries, ())
        self.assertEqual(
            [entry.action for entry in result.entries],
            ["granted", "revoked", "granted"],
        )
        self.assertEqual(
            [entry.actor_id for entry in result.entries],
            ["grant-user", "revoke-user", "grant-user-2"],
        )
        self.assertEqual(
            [entry.caller_plugin_id for entry in result.entries],
            ["core.chat", "core.chat", "core.chat"],
        )
        self.assertEqual(result.entries[0].risk_class, "high")
        self.assertLess(result.entries[0].sequence, result.entries[1].sequence)
        self.assertLess(result.entries[1].sequence, result.entries[2].sequence)

    def test_audit_query_filters_valid_entries_by_caller_and_capability(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = list_permission_grant_audit_entries(
                home=app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
            )

        self.assertEqual(result.caller_plugin_id, "core.mail")
        self.assertEqual(result.capability_name, "network.send")
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.entries[0].caller_plugin_id, "core.mail")
        self.assertEqual(result.entries[0].capability_name, "network.send")

    def test_audit_query_applies_limit_after_valid_entry_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            grant_permission(
                home=app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = list_permission_grant_audit_entries(
                home=app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
                limit=1,
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_entry_count, 0)
        self.assertEqual(len(result.entries), 1)
        self.assertEqual(result.entries[0].caller_plugin_id, "core.mail")
        self.assertEqual(result.entries[0].capability_name, "network.send")

    def test_audit_query_keeps_invalid_diagnostics_when_filters_exclude_valid_entries(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                event_store = SQLiteEventStore(connection)
                event_store.append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                event_store.append(
                    event_type=PERMISSION_REVOKED_EVENT_TYPE,
                    actor_id="revoke-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                        "note": "never-print-this",
                    },
                )

            result = list_permission_grant_audit_entries(
                home=app_home,
                caller_plugin_id="core.mail",
                capability_name="network.send",
            )

        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entry_count, 1)
        self.assertEqual(len(result.invalid_entries), 1)
        self.assertEqual(result.returned_count, 1)
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("note", repr(result))

    def test_audit_query_applies_after_sequence_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            all_entries = list_permission_grant_audit_entries(home=app_home)

            result = list_permission_grant_audit_entries(
                home=app_home,
                after_sequence=all_entries.entries[0].sequence,
                limit=1,
            )

        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.entries[0].action, "revoked")
        self.assertGreater(result.entries[0].sequence, all_entries.entries[0].sequence)

    def test_audit_query_missing_database_returns_diagnostic_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = list_permission_grant_audit_entries(home=app_home)

            self.assertEqual(result.database_error, "Permission persistence is unavailable.")
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.entries, ())
            self.assertEqual(result.invalid_entries, ())
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())

    def test_absent_filter_fails_closed_after_native_scan_row_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                with SQLiteUnitOfWork(connection).transaction():
                    for _ in range(10_001):
                        events.append(
                            event_type=PERMISSION_GRANTED_EVENT_TYPE,
                            actor_id="grant-user",
                            source=PERMISSION_EVENT_SOURCE,
                            payload={
                                "caller_plugin_id": "core.chat",
                                "capability_name": "filesystem.write",
                                "risk_class": "high",
                            },
                        )
            with patch(
                "branespace.app.services.governance.permissions.audit_queries.monotonic",
                return_value=0.0,
            ):
                result = list_permission_grant_audit_entries(
                    home=app_home, caller_plugin_id="absent.caller", limit=100
                )
        self.assertEqual(result.database_error, "Permission audit inspection budget exhausted.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.invalid_entry_count, 0)
        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entries, ())
        self.assertEqual(result.after_sequence, 0)

    def test_elapsed_page_budget_discards_partial_invalid_diagnostics(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection)
                first = events.append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                for extra in ({"unexpected": "diagnostic"}, {}):
                    events.append(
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

    def test_audit_query_reports_invalid_payload_without_raw_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                valid = SQLiteEventStore(connection).append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                invalid = SQLiteEventStore(connection).append(
                    event_type=PERMISSION_REVOKED_EVENT_TYPE,
                    actor_id="revoke-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                        "note": "never-print-this",
                    },
                )

            result = list_permission_grant_audit_entries(home=app_home)

        self.assertEqual(result.returned_count, 2)
        self.assertEqual(len(result.entries), 1)
        self.assertEqual(result.entries[0].sequence, valid.sequence)
        self.assertEqual(result.invalid_entry_count, 1)
        self.assertEqual(result.invalid_entries[0].sequence, invalid.sequence)
        self.assertEqual(result.invalid_entries[0].event_type, PERMISSION_REVOKED_EVENT_TYPE)
        self.assertEqual(result.invalid_entries[0].error, "Permission audit event is invalid.")
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("note", repr(result))

    def test_malformed_latest_event_blocks_audit_without_exposing_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(app_home))) as connection:
                insert_malformed_audit_row(
                    connection, event_id="invalid-permission-audit-row", actor_id="grant-user"
                )
            result = list_permission_grant_audit_entries(home=app_home)

        self.assertEqual(result.database_error, "Permission persistence is unavailable.")
        self.assertEqual(result.returned_count, 0)
        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entries, ())
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("token", repr(result))

    def test_audit_query_reports_row_level_invalid_payload_without_raw_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            event_id = "invalid-permission-audit-row"
            with closing(connect_database(database_path(app_home))) as connection:
                row = insert_malformed_audit_row(
                    connection, event_id=event_id, actor_id="grant-user"
                )
                append_audit_marker(connection)

            result = list_permission_grant_audit_entries(home=app_home)

        self.assertIsNone(result.database_error)
        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entry_count, 1)
        self.assertEqual(result.invalid_entries[0].sequence, row["sequence"])
        self.assertEqual(result.invalid_entries[0].event_id, event_id)
        self.assertEqual(result.invalid_entries[0].created_at, row["created_at"])
        self.assertEqual(result.invalid_entries[0].error, "Permission audit event is invalid.")
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("token", repr(result))
        self.assertNotIn(MALFORMED_AUDIT_PAYLOAD, repr(result))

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
