# Permission Grant Audit Inspection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-047 by adding a read-only CLI/app-service audit view over permission grant and revoke lifecycle events.

**Architecture:** Keep the event ledger as truth and read permission lifecycle events directly through bounded SQLite event reads. Put payload validation in the permission domain, SQL in the data layer, transport-neutral composition in `app/services/permissions`, and CLI formatting in `app/cli/main.py`. Do not add HTTP audit endpoints, Web Shell audit UI, grant/revoke mutation, projection tables, or runtime/plugin behavior.

**Tech Stack:** Python, SQLite, unittest, ruff.

---

## File Structure

- Modify `docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md`
  - Mark the approved ADR as `Accepted` during implementation.
- Modify `branespace/kernel/domain/permissions.py`
  - Add a tiny audit action enum and metadata-only grant/revoke payload parser.
- Modify `branespace/data_layer/sqlite/events/store.py`
  - Add a bounded multi-event-type event read helper with row-level invalid diagnostics.
- Modify `branespace/app/services/permissions/dtos.py`
  - Add permission audit entry, invalid audit entry, and audit list result DTOs.
- Create `branespace/app/services/permissions/audit_queries.py`
  - Add `list_permission_grant_audit_entries(...)`.
- Modify `branespace/app/services/permissions/__init__.py`
  - Export the read-only audit DTOs and query without importing mutation commands.
- Modify `branespace/app/cli/main.py`
  - Add `permission-grants audit` and deterministic output formatting.
- Modify `tests/test_events.py`
  - Cover bounded multi-event-type reads and row-level invalid diagnostics.
- Modify `tests/test_capability_invocation_traces.py`
  - Update the existing `EventReadResult` fixture if the dataclass gains an
    event type field for row-level diagnostics.
- Create `tests/test_permission_grant_audit_queries.py`
  - Cover domain parser and app-service audit query behavior.
- Modify `tests/test_cli.py`
  - Cover CLI audit output, filters, missing DB, invalid args, and invalid diagnostics.
- Modify `tests/test_architecture.py`
  - Guard read-only package boundaries and no HTTP/Web Shell audit/control additions.

---

## Task 1: ADR Status And Permission Audit Domain Contract

**Files:**
- Modify: `docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md`
- Modify: `branespace/kernel/domain/permissions.py`
- Create: `tests/test_permission_grant_audit_queries.py`

- [ ] **Step 1: Mark ADR-047 accepted**

Change in `docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md`:

```markdown
## Status

Proposed
```

to:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Write failing domain audit parser tests**

Create `tests/test_permission_grant_audit_queries.py` with this initial content:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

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

        self.assertIn("permission grant audit payload fields do not match schema", str(raised.exception))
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
```

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_audit_queries
```

Expected: FAIL with missing `PermissionGrantAuditAction`, `parse_permission_grant_audit_payload`, and `permission_grant_audit_action_for_event_type`.

- [ ] **Step 3: Add permission audit domain helpers**

In `branespace/kernel/domain/permissions.py`, add imports near the top:

```python
from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.json_values import freeze_json_like
```

Add after `PermissionGrantStatus`:

```python
class PermissionGrantAuditAction(StrEnum):
    GRANTED = "granted"
    REVOKED = "revoked"


PERMISSION_GRANT_AUDIT_PAYLOAD_FIELDS = frozenset(
    {
        "caller_plugin_id",
        "capability_name",
        "risk_class",
    }
)
```

Add near the validation helpers:

```python
def permission_grant_audit_action_for_event_type(
    event_type: str,
) -> PermissionGrantAuditAction:
    if event_type == PERMISSION_GRANTED_EVENT_TYPE:
        return PermissionGrantAuditAction.GRANTED
    if event_type == PERMISSION_REVOKED_EVENT_TYPE:
        return PermissionGrantAuditAction.REVOKED
    raise PermissionValidationError("event type is not a permission grant audit event.")


def parse_permission_grant_audit_payload(payload: Mapping[str, Any]) -> Mapping[str, str]:
    if frozenset(payload) != PERMISSION_GRANT_AUDIT_PAYLOAD_FIELDS:
        raise PermissionValidationError(
            "permission grant audit payload fields do not match schema."
        )
    risk_class = validate_risk_class(payload["risk_class"])
    parsed = {
        "caller_plugin_id": _audit_required_text(
            "caller_plugin_id",
            payload["caller_plugin_id"],
        ),
        "capability_name": _audit_required_text(
            "capability_name",
            payload["capability_name"],
        ),
        "risk_class": risk_class.value,
    }
    return freeze_json_like(parsed)


def _audit_required_text(field_name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise PermissionValidationError(f"{field_name} must be a string.")
    require_non_empty(field_name, value)
    return value
```

- [ ] **Step 4: Run domain audit parser tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_audit_queries
```

Expected: PASS for the initial domain parser tests.

- [ ] **Step 5: Commit task 1**

Run:

```sh
git add docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md \
  branespace/kernel/domain/permissions.py \
  tests/test_permission_grant_audit_queries.py
git commit -m "Add permission grant audit domain"
```

---

## Task 2: Bounded Multi-Type Event Read

**Files:**
- Modify: `tests/test_events.py`
- Modify: `tests/test_capability_invocation_traces.py`
- Modify: `branespace/data_layer/sqlite/events/store.py`

- [ ] **Step 1: Write failing event read tests**

In `tests/test_events.py`, update the import from `branespace.data_layer.sqlite.events.store` to include:

```python
read_event_results_by_types_after,
```

Add this test beside `test_read_event_results_by_type_after_returns_row_errors_without_aborting`:

```python
    def test_read_event_results_by_types_after_reads_multiple_types_in_sequence_order(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            invalid_event_id = "invalid-permission-event"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                store.append(
                    event_type="kernel.permission.granted",
                    actor_id="grant-user",
                    source="kernel.permissions",
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                ignored = store.append(
                    event_type="kernel.unrelated",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                revoked = store.append(
                    event_type="kernel.permission.revoked",
                    actor_id="revoke-user",
                    source="kernel.permissions",
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                    },
                )
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        invalid_event_id,
                        "kernel.permission.granted",
                        None,
                        "kernel.permissions",
                        raw_payload_json,
                    ),
                )
                invalid_row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (invalid_event_id,),
                ).fetchone()

            results = read_event_results_by_types_after(
                db_path,
                event_types=(
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                ),
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(results), 3)
        self.assertEqual(results[0].event.event_type, "kernel.permission.granted")
        self.assertEqual(results[1].event, revoked)
        self.assertGreater(results[1].sequence, ignored.sequence)
        self.assertIsNone(results[2].event)
        self.assertEqual(results[2].event_id, invalid_event_id)
        self.assertEqual(results[2].event_type, "kernel.permission.granted")
        self.assertEqual(results[2].sequence, invalid_row["sequence"])
        self.assertIn("payload must not contain raw secret values", results[2].error or "")
        self.assertNotIn("never-print-this", repr(results))
        self.assertNotIn("token", repr(results))
        self.assertNotIn(raw_payload_json, repr(results))

    def test_read_event_results_by_types_after_applies_after_sequence_and_limit(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                store = SQLiteEventStore(connection)
                first = store.append(
                    event_type="target.a",
                    actor_id=None,
                    source="test",
                    payload={"n": 1},
                )
                second = store.append(
                    event_type="target.b",
                    actor_id=None,
                    source="test",
                    payload={"n": 2},
                )
                third = store.append(
                    event_type="target.a",
                    actor_id=None,
                    source="test",
                    payload={"n": 3},
                )

            results = read_event_results_by_types_after(
                db_path,
                event_types=("target.a", "target.b"),
                after_sequence=first.sequence,
                limit=1,
            )

        self.assertEqual([result.event for result in results], [second])
        self.assertNotEqual(results[0].event, third)
```

Add this validation test:

```python
    def test_read_event_results_by_types_after_rejects_empty_event_type(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(EventValidationError):
                read_event_results_by_types_after(
                    db_path,
                    event_types=("target", ""),
                    after_sequence=0,
                    limit=1,
                )
```

Run:

```sh
.venv/bin/python -m unittest tests.test_events
```

Expected: FAIL with missing `read_event_results_by_types_after`.

- [ ] **Step 2: Implement bounded multi-type event read**

In `branespace/data_layer/sqlite/events/store.py`, update `EventReadResult`:

```python
@dataclass(frozen=True)
class EventReadResult:
    sequence: int
    event_id: str
    event_type: str
    created_at: str
    event: Event | None
    error: str | None
```

Update `_event_read_result_from_row(...)` so both branches include
`event_type=row["event_type"]`:

```python
def _event_read_result_from_row(row: sqlite3.Row) -> EventReadResult:
    try:
        event = event_from_row(row)
    except EventValidationError as exc:
        return EventReadResult(
            sequence=row["sequence"],
            event_id=row["id"],
            event_type=row["event_type"],
            created_at=row["created_at"],
            event=None,
            error=_bounded_event_read_error(str(exc)),
        )
    return EventReadResult(
        sequence=event.sequence,
        event_id=event.id,
        event_type=event.event_type,
        created_at=event.created_at,
        event=event,
        error=None,
    )
```

Add after `read_event_results_by_type_after(...)`:

```python
def read_event_results_by_types_after(
    path: Path,
    *,
    event_types: tuple[str, ...],
    after_sequence: int,
    limit: int,
) -> tuple[EventReadResult, ...]:
    if not event_types:
        return ()
    normalized_event_types = tuple(
        require_non_empty("event_type", event_type) for event_type in event_types
    )
    placeholders = ", ".join("?" for _ in normalized_event_types)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                f"""
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type IN ({placeholders})
                  AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (*normalized_event_types, after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(str(exc)) from exc
    return tuple(_event_read_result_from_row(row) for row in rows)
```

In `tests/test_capability_invocation_traces.py`, update the manual
`EventReadResult(...)` fixture by adding:

```python
                        event_type=event.event_type,
```

- [ ] **Step 3: Run event tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_events
```

Expected: PASS.

- [ ] **Step 4: Commit task 2**

Run:

```sh
git add branespace/data_layer/sqlite/events/store.py tests/test_events.py
git commit -m "Add bounded permission audit event reads"
```

---

## Task 3: Transport-Neutral Permission Grant Audit Query

**Files:**
- Modify: `branespace/app/services/permissions/dtos.py`
- Create: `branespace/app/services/permissions/audit_queries.py`
- Modify: `branespace/app/services/permissions/__init__.py`
- Modify: `tests/test_permission_grant_audit_queries.py`

- [ ] **Step 1: Write failing audit query tests**

In `tests/test_permission_grant_audit_queries.py`, add imports:

```python
from contextlib import closing

from branespace.app.services.permissions import list_permission_grant_audit_entries
from branespace.app.services.permissions.commands import grant_permission, revoke_permission
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import PERMISSION_EVENT_SOURCE
```

Add these tests after `PermissionGrantAuditPayloadTests`:

```python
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

            self.assertEqual(result.database_error, "database does not exist.")
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.entries, ())
            self.assertEqual(result.invalid_entries, ())
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())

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
        self.assertIn(
            "permission grant audit payload fields do not match schema",
            result.invalid_entries[0].error,
        )
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("note", repr(result))

    def test_audit_query_reports_row_level_invalid_payload_without_raw_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            event_id = "invalid-permission-audit-row"
            raw_payload_json = '{"token":"never-print-this"}'
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        PERMISSION_GRANTED_EVENT_TYPE,
                        "grant-user",
                        PERMISSION_EVENT_SOURCE,
                        raw_payload_json,
                    ),
                )
                row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (event_id,),
                ).fetchone()

            result = list_permission_grant_audit_entries(home=app_home)

        self.assertEqual(result.entries, ())
        self.assertEqual(result.invalid_entry_count, 1)
        self.assertEqual(result.invalid_entries[0].sequence, row["sequence"])
        self.assertEqual(result.invalid_entries[0].event_id, event_id)
        self.assertEqual(result.invalid_entries[0].created_at, row["created_at"])
        self.assertIn(
            "payload must not contain raw secret values",
            result.invalid_entries[0].error,
        )
        self.assertNotIn("never-print-this", repr(result))
        self.assertNotIn("token", repr(result))
        self.assertNotIn(raw_payload_json, repr(result))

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


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home
```

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_audit_queries
```

Expected: FAIL with missing audit DTOs/query.

- [ ] **Step 2: Add audit DTOs**

In `branespace/app/services/permissions/dtos.py`, add after `PermissionGrantListResult`:

```python
@dataclass(frozen=True)
class PermissionGrantAuditEntry:
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    action: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class InvalidPermissionGrantAuditEntry:
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str


@dataclass(frozen=True)
class PermissionGrantAuditListResult:
    app_home: Path
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntry, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntry, ...]
```

For this first read-only audit query, `returned_count` means the number of
returned valid audit entries plus returned invalid diagnostics. Valid entries
filtered out by `caller_plugin_id` or `capability_name` are not counted.
Invalid diagnostics are returned regardless of caller/capability filters because
malformed rows cannot be safely matched to those filters without trusting a
payload that already failed validation.

- [ ] **Step 3: Add audit query implementation**

Create `branespace/app/services/permissions/audit_queries.py`:

```python
from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    EventReadResult,
    read_event_results_by_types_after,
)
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.permissions import (
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionValidationError,
    parse_permission_grant_audit_payload,
    permission_grant_audit_action_for_event_type,
    require_non_empty,
)

from .dtos import (
    InvalidPermissionGrantAuditEntry,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
)

DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT = 50
MAX_PERMISSION_GRANT_AUDIT_LIMIT = 100
PERMISSION_GRANT_AUDIT_EVENT_TYPES = (
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
)


def list_permission_grant_audit_entries(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT,
    caller_plugin_id: str | None = None,
    capability_name: str | None = None,
) -> PermissionGrantAuditListResult:
    normalized_after_sequence = _validate_after_sequence(after_sequence)
    normalized_limit = _validate_limit(limit)
    normalized_caller_plugin_id = _validate_optional_filter(
        "caller_plugin_id",
        caller_plugin_id,
    )
    normalized_capability_name = _validate_optional_filter(
        "capability_name",
        capability_name,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return PermissionGrantAuditListResult(
            app_home=app_home,
            database_error="database does not exist.",
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            returned_count=0,
            invalid_entry_count=0,
            entries=(),
            invalid_entries=(),
        )

    try:
        event_results = read_event_results_by_types_after(
            db_path,
            event_types=PERMISSION_GRANT_AUDIT_EVENT_TYPES,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
        )
    except EventReadError as exc:
        return PermissionGrantAuditListResult(
            app_home=app_home,
            database_error=str(exc),
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            returned_count=0,
            invalid_entry_count=0,
            entries=(),
            invalid_entries=(),
        )

    entries: list[PermissionGrantAuditEntry] = []
    invalid_entries: list[InvalidPermissionGrantAuditEntry] = []
    for event_result in event_results:
        if event_result.event is None:
            invalid_entries.append(_invalid_entry_from_read_result(event_result))
            continue
        try:
            entry = _entry_from_event(event_result.event)
        except PermissionValidationError as exc:
            invalid_entries.append(
                _invalid_entry_from_event(event_result.event, error=str(exc))
            )
            continue
        if _entry_matches_filters(
            entry,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
        ):
            entries.append(entry)

    return PermissionGrantAuditListResult(
        app_home=app_home,
        database_error=None,
        after_sequence=normalized_after_sequence,
        limit=normalized_limit,
        caller_plugin_id=normalized_caller_plugin_id,
        capability_name=normalized_capability_name,
        returned_count=len(entries) + len(invalid_entries),
        invalid_entry_count=len(invalid_entries),
        entries=tuple(entries),
        invalid_entries=tuple(invalid_entries),
    )


def _validate_after_sequence(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_sequence must be an integer.")
    if value < 0:
        raise ValueError("after_sequence must be non-negative.")
    return value


def _validate_limit(value: int) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 1
        or value > MAX_PERMISSION_GRANT_AUDIT_LIMIT
    ):
        raise ValueError(f"limit must be between 1 and {MAX_PERMISSION_GRANT_AUDIT_LIMIT}.")
    return value


def _validate_optional_filter(field_name: str, value: str | None) -> str | None:
    if value is None:
        return None
    try:
        require_non_empty(field_name, value)
    except PermissionValidationError as exc:
        raise ValueError(str(exc)) from exc
    return value


def _entry_from_event(event: Event) -> PermissionGrantAuditEntry:
    action = permission_grant_audit_action_for_event_type(event.event_type)
    payload = parse_permission_grant_audit_payload(event.payload)
    return PermissionGrantAuditEntry(
        sequence=event.sequence,
        event_id=event.id,
        actor_id=event.actor_id,
        source=event.source,
        created_at=event.created_at,
        action=action.value,
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        risk_class=payload["risk_class"],
    )


def _entry_matches_filters(
    entry: PermissionGrantAuditEntry,
    *,
    caller_plugin_id: str | None,
    capability_name: str | None,
) -> bool:
    if caller_plugin_id is not None and entry.caller_plugin_id != caller_plugin_id:
        return False
    if capability_name is not None and entry.capability_name != capability_name:
        return False
    return True


def _invalid_entry_from_event(
    event: Event,
    *,
    error: str,
) -> InvalidPermissionGrantAuditEntry:
    return InvalidPermissionGrantAuditEntry(
        sequence=event.sequence,
        event_id=event.id,
        created_at=event.created_at,
        event_type=event.event_type,
        error=error,
    )


def _invalid_entry_from_read_result(
    event_result: EventReadResult,
) -> InvalidPermissionGrantAuditEntry:
    return InvalidPermissionGrantAuditEntry(
        sequence=event_result.sequence,
        event_id=event_result.event_id,
        created_at=event_result.created_at,
        event_type=event_result.event_type,
        error=event_result.error or "event row could not be materialized.",
    )
```

- [ ] **Step 4: Export read-only audit query**

In `branespace/app/services/permissions/__init__.py`, add:

```python
from branespace.app.services.permissions.audit_queries import (
    DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT,
    MAX_PERMISSION_GRANT_AUDIT_LIMIT,
    list_permission_grant_audit_entries,
)
```

Update the DTO import:

```python
from branespace.app.services.permissions.dtos import (
    InvalidPermissionGrantAuditEntry,
    PermissionDecisionInspectionResult,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    PermissionGrantResult,
)
```

Add to `__all__`:

```python
    "DEFAULT_PERMISSION_GRANT_AUDIT_LIMIT",
    "InvalidPermissionGrantAuditEntry",
    "MAX_PERMISSION_GRANT_AUDIT_LIMIT",
    "PermissionGrantAuditEntry",
    "PermissionGrantAuditListResult",
    "list_permission_grant_audit_entries",
```

Do not import `branespace.app.services.permissions.commands` from this package.

- [ ] **Step 5: Run audit query tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_audit_queries
```

Expected: PASS.

- [ ] **Step 6: Commit task 3**

Run:

```sh
git add branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/audit_queries.py \
  branespace/app/services/permissions/__init__.py \
  tests/test_permission_grant_audit_queries.py
git commit -m "Add permission grant audit query"
```

---

## Task 4: CLI Permission Grant Audit Command

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI audit tests**

In `tests/test_cli.py`, add tests near the existing permission grant CLI tests:

```python
    def test_permission_grants_audit_lists_grant_revoke_and_regrant_history(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "grant-user",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "revoke-user",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "grant-user-2",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 3 returned (limit 50)", stdout)
        self.assertIn("database_error: none", stdout)
        self.assertIn("invalid_entry_count: 0", stdout)
        self.assertIn("action: granted", stdout)
        self.assertIn("action: revoked", stdout)
        self.assertIn("actor_id: grant-user", stdout)
        self.assertIn("actor_id: revoke-user", stdout)
        self.assertIn("actor_id: grant-user-2", stdout)
        self.assertIn("caller_plugin_id: core.chat", stdout)
        self.assertIn("capability: filesystem.write", stdout)
        self.assertIn("risk_class: high", stdout)
        self.assertIn("invalid_entries: none", stdout)

    def test_permission_grants_audit_filters_and_paginates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("caller_plugin_id: core.mail", stdout)
        self.assertIn("capability_name: network.send", stdout)
        self.assertIn("Permission grant audit entries: 1 returned (limit 50)", stdout)
        self.assertIn("capability: network.send", stdout)
        self.assertNotIn("filesystem.write", stdout)

    def test_permission_grants_audit_missing_database_exits_zero_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grant audit entries: 0 returned", stdout)
            self.assertIn("database_error: database does not exist.", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_permission_grants_audit_rejects_invalid_limit_and_plugin_source_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--limit",
                    "0",
                ]
            )
            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("limit must be between 1 and 100", stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(code, 2, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --plugin-source-root", stderr)

    def test_permission_grants_audit_prints_invalid_entries_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                        "note": "never-print-this",
                    },
                )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 0 returned", stdout)
        self.assertIn("invalid_entry_count: 1", stdout)
        self.assertIn("invalid_entries:", stdout)
        self.assertIn("event_type: kernel.permission.granted", stdout)
        self.assertIn("permission grant audit payload fields do not match schema", stdout)
        self.assertNotIn("never-print-this", stdout)
        self.assertNotIn("note", stdout)
        self.assertNotIn("Traceback", stdout)
        self.assertNotIn("Traceback", stderr)
```

Update imports in `tests/test_cli.py` if needed:

```python
from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
)
```

Run:

```sh
.venv/bin/python -m unittest tests.test_cli
```

Expected: FAIL with missing `permission-grants audit`.

- [ ] **Step 2: Wire CLI parser**

In `branespace/app/cli/main.py`, update the permissions service import to include:

```python
    PermissionGrantAuditListResult,
    list_permission_grant_audit_entries,
```

After the `permission_grants_list_parser` block, add:

```python
    permission_grants_audit_parser = permission_grant_subcommands.add_parser(
        "audit",
        help="Inspect durable local permission grant lifecycle events.",
    )
    add_home_argument(permission_grants_audit_parser)
    permission_grants_audit_parser.add_argument(
        "--after-sequence",
        type=int,
        default=0,
        help="Return permission grant audit events after this ledger sequence.",
    )
    permission_grants_audit_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum audit event rows to inspect. Defaults to 50.",
    )
    permission_grants_audit_parser.add_argument(
        "--caller-plugin-id",
        default=None,
        help="Filter valid audit entries by caller plugin id.",
    )
    permission_grants_audit_parser.add_argument(
        "--capability-name",
        default=None,
        help="Filter valid audit entries by capability name.",
    )
    permission_grants_audit_parser.set_defaults(func=run_permission_grants_audit)
```

Add a runner near `run_permission_grants_list(...)`:

```python
def run_permission_grants_audit(args: argparse.Namespace) -> int:
    try:
        result = list_permission_grant_audit_entries(
            home=args.home,
            after_sequence=args.after_sequence,
            limit=args.limit,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_grant_audit_list_result(result)
    return 0
```

- [ ] **Step 3: Add CLI output formatting**

Add near the permission grant print helpers:

```python
def print_permission_grant_audit_list_result(
    result: PermissionGrantAuditListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Filters:")
    print(f"  caller_plugin_id: {result.caller_plugin_id or 'all'}")
    print(f"  capability_name: {result.capability_name or 'all'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"database_error: {result.database_error or 'none'}")

    print(
        "Permission grant audit entries: "
        f"{len(result.entries)} returned (limit {result.limit})"
    )
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_entry_count: {result.invalid_entry_count}")
    if result.database_error is not None:
        return

    if result.entries:
        print("entries:")
        for entry in result.entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    actor_id: {entry.actor_id or 'none'}")
            print(f"    source: {entry.source}")
            print(f"    action: {entry.action}")
            print(f"    caller_plugin_id: {entry.caller_plugin_id}")
            print(f"    capability: {entry.capability_name}")
            print(f"    risk_class: {entry.risk_class}")
    else:
        print("entries: none")

    if result.invalid_entries:
        print("invalid_entries:")
        for entry in result.invalid_entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    event_type: {entry.event_type}")
            print(f"    error: {entry.error}")
    else:
        print("invalid_entries: none")
```

- [ ] **Step 4: Run CLI tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli
```

Expected: PASS.

- [ ] **Step 5: Run permission audit focused tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_events \
  tests.test_permission_grant_audit_queries \
  tests.test_permission_grant_commands \
  tests.test_cli
```

Expected: PASS.

- [ ] **Step 6: Commit task 4**

Run:

```sh
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add permission grant audit CLI"
```

---

## Task 5: Architecture Guards And Full Verification

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add architecture guards**

In `tests/test_architecture.py`, add a test near the permission grant architecture tests:

```python
    def test_permission_grant_audit_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        audit_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "audit_queries.py"
        source = audit_path.read_text(encoding="utf-8")
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugin_runtime",
            "branespace.app.services.capability_invocations",
            "branespace.data_layer.sqlite.permissions",
            "branespace.data_layer.sqlite.plugins",
            "branespace.data_layer.sqlite.command_idempotency",
            "plugins",
        )
        forbidden_symbols = (
            "grant_permission",
            "revoke_permission",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "load_plugin_runtime_providers",
            "invoke_capability_provider",
            "reserve_command_idempotency",
            "append_event",
        )
        offenders = []

        for reference in import_references(audit_path):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{audit_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(audit_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_permission_grant_audit_does_not_add_http_or_web_shell_surface(
        self,
    ) -> None:
        http_route_sources = "\n".join(
            path.read_text(encoding="utf-8")
            for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py"))
        )
        shell_sources = shell_web_source_map()

        self.assertNotIn("permission-grants/audit", http_route_sources)
        self.assertNotIn("permission grant audit", http_route_sources.lower())
        for symbol in (
            "permission-grants/audit",
            "permission grant audit",
            "grant audit",
            "revoke audit",
        ):
            for relative_path in shell_web_files_containing_case_insensitive(
                shell_sources,
                symbol,
            ):
                self.fail(f"{relative_path} references {symbol}")
```

Do not weaken existing guards for HTTP grant/revoke mutation or Web Shell grant/revoke controls.

- [ ] **Step 2: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: PASS.

- [ ] **Step 3: Run focused backend verification**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_events \
  tests.test_permission_grant_audit_queries \
  tests.test_permission_grant_commands \
  tests.test_cli \
  tests.test_architecture
```

Expected: PASS.

- [ ] **Step 4: Run full verification**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

Expected:

- unittest reports all tests OK;
- ruff check passes;
- ruff format check passes;
- shell typecheck passes;
- shell build passes;
- `git diff --check` prints no whitespace errors.

- [ ] **Step 5: Commit final implementation**

Run:

```sh
git status --short
git add -A
git commit -m "Add permission grant audit inspection"
```

Expected: final implementation commit on `codex/adr-047-permission-grant-audit-inspection`.

---

## Self-Review Notes

- This plan keeps permission audit inspection read-only.
- This plan adds no HTTP audit endpoint and no Web Shell audit UI.
- This plan adds no grant/revoke mutation beyond ADR-046.
- This plan keeps SQL in `branespace/data_layer/sqlite/events/store.py`.
- This plan keeps app-service audit composition transport-neutral.
- This plan reads the event ledger directly and does not add migrations or projection tables.
- This plan reports invalid audit events without raw payload, secret, header, idempotency, provider, handler, module, path, traceback, or local values.
- This plan preserves existing HTTP/Web Shell grant/revoke mutation guards.
