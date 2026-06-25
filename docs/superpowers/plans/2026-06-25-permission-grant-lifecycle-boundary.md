# Permission Grant Lifecycle Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-046 by adding CLI-only permission grant revocation, active/revoked grant inspection, and effective active-only admission semantics.

**Architecture:** Extend the existing durable permission grant registry with a tiny lifecycle state machine: `active` and `revoked`. Keep mutation CLI-only through command admission, keep SQL in the data layer, keep read-only HTTP as inspection only, and keep the permission broker receiving only effective active grants.

**Tech Stack:** Python, SQLite migrations, unittest, FastAPI test client, ruff.

---

## File Structure

- Modify `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`
  - Mark the approved ADR as `Accepted` during implementation.
- Modify `branespace/kernel/domain/permissions.py`
  - Add `PermissionGrantStatus`, `PERMISSION_REVOKED_EVENT_TYPE`, and lifecycle fields on `PermissionGrantRecord`.
- Modify `branespace/kernel/ports/permissions.py`
  - Extend the grant store protocol with active filtering and revoke support.
- Modify `branespace/kernel/services/permissions/grants.py`
  - Add revoke lifecycle logic and reactivation-on-grant semantics.
- Create `branespace/data_layer/sqlite/migrations/0005_permission_grant_lifecycle.sql`
  - Add lifecycle columns to the existing permission grant table.
- Modify `branespace/data_layer/sqlite/permissions/store.py`
  - Persist active/revoked state, expose retained rows for inspection, and expose active rows for admission.
- Modify `branespace/app/services/permissions/dtos.py`
  - Add lifecycle fields and revoke command result DTOs.
- Modify `branespace/app/services/permissions/commands.py`
  - Add `kernel.permission_grants.revoke`, local CLI admission, and `revoke_permission(...)`.
- Modify `branespace/app/services/permissions/queries.py`
  - Return lifecycle fields from read-only list inspection.
- Modify `branespace/app/services/permissions/decision_queries.py`
  - Use active grants only.
- Modify `branespace/app/services/capability_admissions/queries.py`
  - Use active grants only.
- Modify `branespace/app/runtime/status.py`
  - Report active/total grant counts without treating revoked rows as active.
- Modify `branespace/app/server/permissions.py`
  - Project lifecycle fields for read-only HTTP inspection.
- Modify `branespace/surfaces/http/contracts/permissions.py`
  - Add lifecycle fields to permission grant projections.
- Modify `branespace/surfaces/http/schemas/permissions.py`
  - Add lifecycle fields to HTTP response schema.
- Modify `branespace/app/cli/main.py`
  - Add `permission-grants revoke`, lifecycle-aware grant output, and lifecycle-aware list output.
- Modify tests:
  - `tests/test_permission_grant_service.py`
  - `tests/test_permission_grants_sqlite.py`
  - `tests/test_permission_grant_commands.py`
  - `tests/test_cli.py`
  - `tests/test_http_permission_grants.py`
  - `tests/test_permission_decision_inspection.py`
  - `tests/test_capability_admission_inspection.py`
  - `tests/test_http_capability_invocation_preflights.py`
  - `tests/test_capability_invocation_traces.py`
  - `tests/test_local_http_capability_invocations.py`
  - `tests/test_http_capability_invocations.py`
  - `tests/test_local_status.py`
  - `tests/test_http_status.py`
  - `tests/test_architecture.py`

---

## Task 1: ADR Status And Domain Lifecycle Contract

**Files:**
- Modify: `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`
- Modify: `tests/test_permission_grant_service.py`
- Modify: `branespace/kernel/domain/permissions.py`
- Modify: `branespace/kernel/ports/permissions.py`
- Modify: `branespace/kernel/services/permissions/grants.py`

- [ ] **Step 1: Mark ADR-046 accepted**

Change in `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`:

```markdown
## Status

Proposed
```

to:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Write failing service lifecycle tests**

In `tests/test_permission_grant_service.py`, update imports:

```python
from branespace.kernel.domain.permissions import (
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionValidationError,
    RiskClass,
)
```

Add tests to `PermissionGrantServiceTests`:

```python
    def test_revoke_active_grant_appends_revoked_event_once(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user",
        )
        first = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )
        second = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )

        self.assertTrue(first.grant_found)
        self.assertFalse(first.already_revoked)
        self.assertIsNotNone(first.record)
        self.assertIs(first.record.status, PermissionGrantStatus.REVOKED)
        self.assertEqual(first.record.revoked_by, "revoke-user")
        self.assertEqual(first.record.revoked_at, "2026-06-16T00:00:01.000Z")
        self.assertTrue(second.grant_found)
        self.assertTrue(second.already_revoked)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            ["kernel.permission.granted", "kernel.permission.revoked"],
        )
        self.assertEqual(
            events.appended[-1]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "high",
            },
        )

    def test_revoke_missing_grant_is_idempotent_noop(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        result = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )

        self.assertFalse(result.grant_found)
        self.assertTrue(result.already_revoked)
        self.assertIsNone(result.record)
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})

    def test_grant_reactivates_revoked_grant_and_appends_new_grant_event(self) -> None:
        store = FakePermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = PermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        original = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user",
        )
        service.revoke(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="revoke-user",
        )
        reactivated = service.grant(
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
            actor_id="grant-user-2",
        )

        self.assertEqual(original.granted_at, "2026-06-16T00:00:00.000Z")
        self.assertIs(reactivated.status, PermissionGrantStatus.ACTIVE)
        self.assertEqual(reactivated.granted_by, "grant-user-2")
        self.assertEqual(reactivated.granted_at, "2026-06-16T00:00:02.000Z")
        self.assertIsNone(reactivated.revoked_by)
        self.assertIsNone(reactivated.revoked_at)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [
                "kernel.permission.granted",
                "kernel.permission.revoked",
                "kernel.permission.granted",
            ],
        )
```

Replace `FakePermissionGrantStore` with this lifecycle-aware fake:

```python
class FakePermissionGrantStore:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str, RiskClass], PermissionGrantRecord] = {}
        self.clock = (
            "2026-06-16T00:00:00.000Z",
            "2026-06-16T00:00:01.000Z",
            "2026-06-16T00:00:02.000Z",
        )
        self.clock_index = 0

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord:
        record = PermissionGrantRecord(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            granted_by=granted_by,
            granted_at=self.next_timestamp(),
            status=PermissionGrantStatus.ACTIVE,
            revoked_by=None,
            revoked_at=None,
        )
        self.records[(caller_plugin_id, capability_name, risk_class)] = record
        return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord:
        key = (caller_plugin_id, capability_name, risk_class)
        existing = self.records[key]
        record = PermissionGrantRecord(
            caller_plugin_id=existing.caller_plugin_id,
            capability_name=existing.capability_name,
            risk_class=existing.risk_class,
            granted_by=existing.granted_by,
            granted_at=existing.granted_at,
            status=PermissionGrantStatus.REVOKED,
            revoked_by=revoked_by,
            revoked_at=self.next_timestamp(),
        )
        self.records[key] = record
        return record

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
    ) -> PermissionGrantRecord | None:
        return self.records.get((caller_plugin_id, capability_name, risk_class))

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return tuple(self.records[key] for key in sorted(self.records))

    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]:
        return tuple(
            record
            for record in self.list_grants()
            if record.status is PermissionGrantStatus.ACTIVE
        )

    def next_timestamp(self) -> str:
        value = self.clock[self.clock_index]
        self.clock_index += 1
        return value
```

- [ ] **Step 3: Run service tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_service
```

Expected: FAIL with missing `PermissionGrantStatus` or missing `PermissionGrantService.revoke`.

- [ ] **Step 4: Add domain lifecycle values**

In `branespace/kernel/domain/permissions.py`, add:

```python
PERMISSION_REVOKED_EVENT_TYPE = "kernel.permission.revoked"


class PermissionGrantStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
```

Replace `PermissionGrantRecord` with:

```python
@dataclass(frozen=True)
class PermissionGrantRecord:
    caller_plugin_id: str
    capability_name: str
    risk_class: RiskClass
    granted_by: str | None
    granted_at: str
    status: PermissionGrantStatus = PermissionGrantStatus.ACTIVE
    revoked_by: str | None = None
    revoked_at: str | None = None

    def __post_init__(self) -> None:
        require_non_empty("caller_plugin_id", self.caller_plugin_id)
        require_non_empty("capability_name", self.capability_name)
        object.__setattr__(self, "risk_class", validate_risk_class(self.risk_class))
        object.__setattr__(self, "status", validate_grant_status(self.status))
        if self.granted_by is not None:
            require_non_empty("granted_by", self.granted_by)
        require_non_empty("granted_at", self.granted_at)
        if self.revoked_by is not None:
            require_non_empty("revoked_by", self.revoked_by)
        if self.revoked_at is not None:
            require_non_empty("revoked_at", self.revoked_at)
        if self.status is PermissionGrantStatus.ACTIVE:
            if self.revoked_by is not None or self.revoked_at is not None:
                raise PermissionValidationError(
                    "active permission grants must not have revoke metadata."
                )
        if self.status is PermissionGrantStatus.REVOKED and self.revoked_at is None:
            raise PermissionValidationError("revoked permission grants require revoked_at.")

    def to_grant(self) -> PermissionGrant:
        if self.status is not PermissionGrantStatus.ACTIVE:
            raise PermissionValidationError("revoked permission grants are not effective.")
        return PermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
        )
```

Add:

```python
def validate_grant_status(value: PermissionGrantStatus | str) -> PermissionGrantStatus:
    if isinstance(value, PermissionGrantStatus):
        return value
    if isinstance(value, str):
        try:
            return PermissionGrantStatus(value)
        except ValueError as exc:
            raise PermissionValidationError("permission grant status is not supported.") from exc
    raise PermissionValidationError("permission grant status must be a string.")
```

- [ ] **Step 5: Extend the permission store port**

In `branespace/kernel/ports/permissions.py`, replace the protocol with:

```python
class PermissionGrantStore(Protocol):
    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord: ...

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord: ...

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
    ) -> PermissionGrantRecord | None: ...

    def list_grants(self) -> tuple[PermissionGrantRecord, ...]: ...

    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]: ...
```

- [ ] **Step 6: Add service revoke behavior**

In `branespace/kernel/services/permissions/grants.py`, update imports:

```python
from dataclasses import dataclass

from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    RiskClass,
    require_non_empty,
)
```

Add:

```python
@dataclass(frozen=True)
class PermissionRevokeResult:
    record: PermissionGrantRecord | None
    grant_found: bool
    already_revoked: bool
```

In `PermissionGrantService.grant(...)`, change the existing check:

```python
            if existing is not None:
                return existing
```

to:

```python
            if existing is not None and existing.status is PermissionGrantStatus.ACTIVE:
                return existing
```

Add this method to `PermissionGrantService`:

```python
    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        actor_id: str | None,
    ) -> PermissionRevokeResult:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)

        with self._transactions.transaction():
            existing = self._grants.get(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
            )
            if existing is None:
                return PermissionRevokeResult(
                    record=None,
                    grant_found=False,
                    already_revoked=True,
                )
            if existing.status is PermissionGrantStatus.REVOKED:
                return PermissionRevokeResult(
                    record=existing,
                    grant_found=True,
                    already_revoked=True,
                )

            record = self._grants.revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                revoked_by=actor_id,
            )
            self._events.append(
                event_type=PERMISSION_REVOKED_EVENT_TYPE,
                actor_id=actor_id,
                source=PERMISSION_EVENT_SOURCE,
                payload={
                    "caller_plugin_id": record.caller_plugin_id,
                    "capability_name": record.capability_name,
                    "risk_class": record.risk_class.value,
                },
            )
            return PermissionRevokeResult(
                record=record,
                grant_found=True,
                already_revoked=False,
            )
```

- [ ] **Step 7: Run service tests and verify pass**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_service
```

Expected: PASS.

- [ ] **Step 8: Commit task 1**

Run:

```sh
git add docs/adr/ADR-046-permission-grant-lifecycle-boundary.md \
  branespace/kernel/domain/permissions.py \
  branespace/kernel/ports/permissions.py \
  branespace/kernel/services/permissions/grants.py \
  tests/test_permission_grant_service.py
git commit -m "Add permission grant lifecycle domain"
```

---

## Task 2: SQLite Lifecycle Persistence

**Files:**
- Create: `branespace/data_layer/sqlite/migrations/0005_permission_grant_lifecycle.sql`
- Modify: `tests/test_permission_grants_sqlite.py`
- Modify: `branespace/data_layer/sqlite/permissions/store.py`

- [ ] **Step 1: Write failing SQLite lifecycle tests**

In `tests/test_permission_grants_sqlite.py`, update imports:

```python
from branespace.kernel.domain.permissions import (
    PermissionGrantStatus,
    PermissionRequest,
    RiskClass,
)
```

Add to `PermissionGrantSQLiteIntegrationTests`:

```python
    def test_revoke_marks_grant_revoked_and_excludes_it_from_effective_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePermissionGrantStore(connection)
                service = PermissionGrantService(
                    grants=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user",
                )
                revoked = service.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="revoke-user",
                )
                retained_records = store.list_grants()
                effective_records = store.list_active_grants()
                events = SQLiteEventStore(connection).list_events()

        self.assertTrue(revoked.grant_found)
        self.assertFalse(revoked.already_revoked)
        self.assertEqual(len(retained_records), 1)
        self.assertIs(retained_records[0].status, PermissionGrantStatus.REVOKED)
        self.assertEqual(retained_records[0].revoked_by, "revoke-user")
        self.assertIsNotNone(retained_records[0].revoked_at)
        self.assertEqual(effective_records, ())
        self.assertEqual(
            [event.event_type for event in events],
            ["kernel.permission.granted", "kernel.permission.revoked"],
        )

    def test_regrant_revoked_row_reactivates_without_creating_duplicate_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePermissionGrantStore(connection)
                service = PermissionGrantService(
                    grants=store,
                    events=SQLiteEventStore(connection),
                    transactions=SQLiteUnitOfWork(connection),
                )

                first = service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user",
                )
                service.revoke(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="revoke-user",
                )
                second = service.grant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                    actor_id="grant-user-2",
                )
                retained_records = store.list_grants()
                effective_records = store.list_active_grants()
                events = SQLiteEventStore(connection).list_events()

        self.assertNotEqual(second.granted_at, first.granted_at)
        self.assertEqual(len(retained_records), 1)
        self.assertEqual(effective_records, retained_records)
        self.assertIs(retained_records[0].status, PermissionGrantStatus.ACTIVE)
        self.assertEqual(retained_records[0].granted_by, "grant-user-2")
        self.assertIsNone(retained_records[0].revoked_by)
        self.assertIsNone(retained_records[0].revoked_at)
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.permission.granted",
                "kernel.permission.revoked",
                "kernel.permission.granted",
            ],
        )

    def test_permission_grant_schema_rejects_invalid_status_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        """
                        INSERT INTO permission_grants (
                            caller_plugin_id,
                            capability_name,
                            risk_class,
                            granted_by,
                            status
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        ("core.chat", "filesystem.write", "high", "user", "unknown"),
                    )
```

In `test_grant_round_trip_appends_event_and_can_feed_permission_broker`, replace:

```python
            grants=[record.to_grant() for record in records],
```

with:

```python
            grants=[record.to_grant() for record in active_records],
```

and capture `active_records = store.list_active_grants()` in the database block.

- [ ] **Step 2: Run SQLite tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grants_sqlite
```

Expected: FAIL with missing migration columns, missing store `revoke`, or missing `list_active_grants`.

- [ ] **Step 3: Add migration**

Create `branespace/data_layer/sqlite/migrations/0005_permission_grant_lifecycle.sql`:

```sql
ALTER TABLE permission_grants
ADD COLUMN status TEXT NOT NULL
    DEFAULT 'active'
    CHECK (status IN ('active', 'revoked'));

ALTER TABLE permission_grants
ADD COLUMN revoked_by TEXT CHECK (
    revoked_by IS NULL
    OR (
        typeof(revoked_by) = 'text'
        AND length(revoked_by) > 0
        AND revoked_by = trim(revoked_by)
    )
);

ALTER TABLE permission_grants
ADD COLUMN revoked_at TEXT CHECK (
    revoked_at IS NULL
    OR (
        typeof(revoked_at) = 'text'
        AND length(revoked_at) > 0
        AND revoked_at = trim(revoked_at)
    )
);

CREATE INDEX permission_grants_status_idx
ON permission_grants (status, capability_name, risk_class);
```

- [ ] **Step 4: Update SQLite store lifecycle behavior**

In `branespace/data_layer/sqlite/permissions/store.py`, update imports:

```python
from branespace.kernel.domain.permissions import (
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    PermissionValidationError,
    RiskClass,
    require_non_empty,
)
```

Replace `grant(...)` with:

```python
    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        granted_by: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if granted_by is not None:
            require_non_empty("granted_by", granted_by)
        self._connection.execute(
            """
            INSERT INTO permission_grants (
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                status,
                revoked_by,
                revoked_at
            )
            VALUES (?, ?, ?, ?, 'active', NULL, NULL)
            ON CONFLICT(caller_plugin_id, capability_name, risk_class)
            DO UPDATE SET
                granted_by = excluded.granted_by,
                granted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now'),
                status = 'active',
                revoked_by = NULL,
                revoked_at = NULL
            WHERE permission_grants.status = 'revoked'
            """,
            (
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
                granted_by,
            ),
        )
        record = self.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if record is None:
            raise PermissionValidationError(
                f"permission grant was not persisted: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value}."
            )
        return record
```

Add `revoke(...)`:

```python
    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        revoked_by: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if revoked_by is not None:
            require_non_empty("revoked_by", revoked_by)
        self._connection.execute(
            """
            UPDATE permission_grants
            SET
                status = 'revoked',
                revoked_by = ?,
                revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE caller_plugin_id = ?
                AND capability_name = ?
                AND risk_class = ?
                AND status = 'active'
            """,
            (
                revoked_by,
                grant.caller_plugin_id,
                grant.capability_name,
                grant.risk_class.value,
            ),
        )
        record = self.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if record is None:
            raise PermissionValidationError(
                f"permission grant was not revoked: {grant.caller_plugin_id} "
                f"{grant.capability_name} {grant.risk_class.value}."
            )
        return record
```

Update all `SELECT` lists in `get`, `list_grants`, and `query_permission_grants` to include:

```sql
                status,
                revoked_by,
                revoked_at
```

Add:

```python
    def list_active_grants(self) -> tuple[PermissionGrantRecord, ...]:
        rows = self._connection.execute(
            """
            SELECT
                caller_plugin_id,
                capability_name,
                risk_class,
                granted_by,
                granted_at,
                status,
                revoked_by,
                revoked_at
            FROM permission_grants
            WHERE status = 'active'
            ORDER BY caller_plugin_id, capability_name, risk_class
            """
        ).fetchall()
        return tuple(record_from_row(row) for row in rows)
```

Update `read_permission_grants(...)` and `query_permission_grants(...)` signatures to accept a keyword-only `status: PermissionGrantStatus | None = None`, validate it, and add this filter:

```python
    if status is not None:
        clauses.append("status = ?")
        parameters.append(status.value)
```

Update `record_from_row(...)`:

```python
def record_from_row(row: sqlite3.Row) -> PermissionGrantRecord:
    return PermissionGrantRecord(
        caller_plugin_id=row["caller_plugin_id"],
        capability_name=row["capability_name"],
        risk_class=RiskClass(row["risk_class"]),
        granted_by=row["granted_by"],
        granted_at=row["granted_at"],
        status=PermissionGrantStatus(row["status"]),
        revoked_by=row["revoked_by"],
        revoked_at=row["revoked_at"],
    )
```

- [ ] **Step 5: Update effective grant readers**

In `branespace/app/services/permissions/decision_queries.py`, change:

```python
        grants = tuple(record.to_grant() for record in read_permission_grants(db_path))
```

to:

```python
        grants = tuple(
            record.to_grant()
            for record in read_permission_grants(
                db_path,
                status=PermissionGrantStatus.ACTIVE,
            )
        )
```

Import `PermissionGrantStatus` from `branespace.kernel.domain.permissions`.

Make the same change in `branespace/app/services/capability_admissions/queries.py`.

- [ ] **Step 6: Run SQLite and focused read-path tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_permission_grants_sqlite \
  tests.test_permission_decision_inspection \
  tests.test_capability_admission_inspection
```

Expected: PASS.

- [ ] **Step 7: Commit task 2**

Run:

```sh
git add branespace/data_layer/sqlite/migrations/0005_permission_grant_lifecycle.sql \
  branespace/data_layer/sqlite/permissions/store.py \
  branespace/app/services/permissions/decision_queries.py \
  branespace/app/services/capability_admissions/queries.py \
  tests/test_permission_grants_sqlite.py
git commit -m "Persist permission grant lifecycle state"
```

---

## Task 3: App-Service Revoke Command And CLI

**Files:**
- Modify: `tests/test_permission_grant_commands.py`
- Modify: `tests/test_cli.py`
- Modify: `branespace/app/services/permissions/dtos.py`
- Modify: `branespace/app/services/permissions/commands.py`
- Modify: `branespace/app/cli/main.py`

- [ ] **Step 1: Write failing command tests**

In `tests/test_permission_grant_commands.py`, update imports:

```python
from branespace.app.services.permissions.commands import (
    PERMISSION_GRANTS_GRANT_COMMAND,
    PERMISSION_GRANTS_REVOKE_COMMAND,
    PermissionGrantCommandError,
    grant_permission,
    revoke_permission,
)
```

Add:

```python
    def test_permission_revoke_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_REVOKE_COMMAND,
            "kernel.permission_grants.revoke",
        )

    def test_revoke_denies_http_origin_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "command kernel.permission_grants.revoke is not allowed from origin local.http",
            ):
                revoke_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=HTTP_ORIGIN,
                )

            self.assertFalse(app_home.exists())

    def test_revoke_active_grant_marks_revoked_and_appends_event_once(self) -> None:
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

            first = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="revoke-user",
            )
            second = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="revoke-user",
            )

            self.assertTrue(first.grant_found)
            self.assertFalse(first.already_revoked)
            self.assertEqual(first.status, "revoked")
            self.assertEqual(first.revoked_by, "revoke-user")
            self.assertTrue(second.grant_found)
            self.assertTrue(second.already_revoked)
            self.assertEqual(event_types(app_home), (
                "kernel.permission.granted",
                "kernel.permission.revoked",
            ))

    def test_revoke_missing_grant_is_idempotent_noop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = revoke_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertFalse(result.grant_found)
            self.assertTrue(result.already_revoked)
            self.assertEqual(result.status, "revoked")
            self.assertIsNone(result.revoked_by)
            self.assertIsNone(result.revoked_at)
            self.assertEqual(grant_keys(app_home), ())
            self.assertEqual(event_types(app_home), ())
```

- [ ] **Step 2: Run command tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_commands
```

Expected: FAIL with missing `PERMISSION_GRANTS_REVOKE_COMMAND` or missing `revoke_permission`.

- [ ] **Step 3: Add DTOs**

In `branespace/app/services/permissions/dtos.py`, replace `PermissionGrantCommandResult` with:

```python
@dataclass(frozen=True)
class PermissionGrantCommandResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
    already_granted: bool
    reactivated: bool
```

Add:

```python
@dataclass(frozen=True)
class PermissionRevokeCommandResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
    grant_found: bool
    already_revoked: bool
```

Extend `PermissionGrantResult`:

```python
@dataclass(frozen=True)
class PermissionGrantResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
```

- [ ] **Step 4: Add app-service revoke command**

In `branespace/app/services/permissions/commands.py`, update imports:

```python
from branespace.kernel.domain.permissions import (
    PermissionGrantStatus,
    PermissionValidationError,
    validate_risk_class,
)
from .dtos import PermissionGrantCommandResult, PermissionRevokeCommandResult
```

Add constant:

```python
PERMISSION_GRANTS_REVOKE_COMMAND = "kernel.permission_grants.revoke"
```

Add a second descriptor to `PERMISSION_GRANT_COMMAND_POLICY`:

```python
        CommandDescriptor(
            name=PERMISSION_GRANTS_REVOKE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
```

Before `record = PermissionGrantService(...).grant(...)`, capture:

```python
            existing = grant_store.get(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
            )
            already_granted = (
                existing is not None and existing.status is PermissionGrantStatus.ACTIVE
            )
            reactivated = (
                existing is not None and existing.status is PermissionGrantStatus.REVOKED
            )
```

Return:

```python
    return PermissionGrantCommandResult(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class.value,
        granted_by=record.granted_by,
        granted_at=record.granted_at,
        status=record.status.value,
        revoked_by=record.revoked_by,
        revoked_at=record.revoked_at,
        already_granted=already_granted,
        reactivated=reactivated,
    )
```

Add:

```python
def revoke_permission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionRevokeCommandResult:
    require_permission_grant_command_allowed(
        PERMISSION_GRANTS_REVOKE_COMMAND,
        command_origin,
        actor_id,
        PermissionGrantCommandError,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PermissionGrantCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with closing(connect_database(db_path)) as connection:
            result = PermissionGrantService(
                grants=SQLitePermissionGrantStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).revoke(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise PermissionGrantCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise PermissionGrantCommandError(f"Permission revoke command failed: {exc}") from exc

    record = result.record
    return PermissionRevokeCommandResult(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        risk_class=normalized_risk_class.value,
        status=(record.status.value if record is not None else PermissionGrantStatus.REVOKED.value),
        revoked_by=(record.revoked_by if record is not None else None),
        revoked_at=(record.revoked_at if record is not None else None),
        grant_found=result.grant_found,
        already_revoked=result.already_revoked,
    )
```

- [ ] **Step 5: Run command tests and verify pass**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_grant_commands
```

Expected: PASS.

- [ ] **Step 6: Write failing CLI tests**

In `tests/test_cli.py`, add CLI tests after existing permission grant tests:

```python
    def test_permission_grants_revoke_marks_grant_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            grant_code, grant_stdout, grant_stderr = self.run_cli(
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
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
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
                    "local-user",
                ]
            )

            self.assertEqual(revoke_code, 0)
            self.assertEqual(revoke_stderr, "")
            self.assertIn("Revoked permission: core.chat", revoke_stdout)
            self.assertIn("capability: filesystem.write", revoke_stdout)
            self.assertIn("risk_class: high", revoke_stdout)
            self.assertIn("status: revoked", revoke_stdout)
            self.assertIn("revoked_by: local-user", revoke_stdout)
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "revoked")
            self.assertEqual(event_types, (
                "kernel.permission.granted",
                "kernel.permission.revoked",
            ))

    def test_permission_grants_revoke_is_idempotent_for_missing_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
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
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission already revoked: core.chat", stdout)
            self.assertIn("grant_found: no", stdout)
            self.assertIn("already_revoked: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, ())

    def test_permission_grants_grant_reactivates_revoked_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            grant_command = [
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
            self.run_cli(grant_command)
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
                ]
            )

            code, stdout, stderr = self.run_cli(grant_command)

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Reactivated permission: core.chat", stdout)
            self.assertIn("status: active", stdout)
            self.assertIn("reactivated: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(event_types, (
                "kernel.permission.granted",
                "kernel.permission.revoked",
                "kernel.permission.granted",
            ))
```

- [ ] **Step 7: Run CLI tests and verify failure**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli
```

Expected: FAIL with missing `permission-grants revoke` parser or missing lifecycle output fields.

- [ ] **Step 8: Add CLI parser and output**

In `branespace/app/cli/main.py`, update command imports:

```python
from branespace.app.services.permissions.commands import (
    PermissionGrantCommandError,
    grant_permission,
    revoke_permission,
)
from branespace.app.services.permissions.dtos import (
    PermissionGrantCommandResult,
    PermissionRevokeCommandResult,
)
```

Add parser after the grant parser:

```python
    permission_grants_revoke_parser = permission_grant_subcommands.add_parser(
        "revoke",
        help="Revoke a durable local permission grant.",
    )
    add_home_argument(permission_grants_revoke_parser)
    permission_grants_revoke_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id whose grant should be revoked.",
    )
    permission_grants_revoke_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to revoke.",
    )
    permission_grants_revoke_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared capability risk class.",
    )
    permission_grants_revoke_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who revoked permission.",
    )
    permission_grants_revoke_parser.set_defaults(func=run_permission_grants_revoke)
```

Add:

```python
def run_permission_grants_revoke(args: argparse.Namespace) -> int:
    try:
        result = revoke_permission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        message = str(exc)
        app_home = resolve_home(args.home)
        if not app_home.exists():
            message = f"{message} app_home does not exist: {app_home}"
        print(message, file=sys.stderr)
        return 1

    print_permission_revoke_command_result(result)
    return 0
```

Replace `print_permission_grant_command_result(...)` with:

```python
def print_permission_grant_command_result(result: PermissionGrantCommandResult) -> None:
    if result.already_granted:
        print(f"Permission already granted: {result.caller_plugin_id}")
    elif result.reactivated:
        print(f"Reactivated permission: {result.caller_plugin_id}")
    else:
        print(f"Granted permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"status: {result.status}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at}")
    print(f"revoked_by: {result.revoked_by or 'none'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    already_granted = "yes" if result.already_granted else "no"
    reactivated = "yes" if result.reactivated else "no"
    print(f"already_granted: {already_granted}")
    print(f"reactivated: {reactivated}")
```

Add:

```python
def print_permission_revoke_command_result(result: PermissionRevokeCommandResult) -> None:
    if result.already_revoked:
        print(f"Permission already revoked: {result.caller_plugin_id}")
    else:
        print(f"Revoked permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"status: {result.status}")
    print(f"revoked_by: {result.revoked_by or 'unknown'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    grant_found = "yes" if result.grant_found else "no"
    already_revoked = "yes" if result.already_revoked else "no"
    print(f"grant_found: {grant_found}")
    print(f"already_revoked: {already_revoked}")
```

Update `print_permission_grant(...)`:

```python
def print_permission_grant(grant: PermissionGrantResult) -> None:
    print(grant.caller_plugin_id)
    print(f"  capability: {grant.capability_name}")
    print(f"  risk_class: {grant.risk_class}")
    print(f"  status: {grant.status}")
    print(f"  granted_by: {grant.granted_by or 'unknown'}")
    print(f"  granted_at: {grant.granted_at}")
    print(f"  revoked_by: {grant.revoked_by or 'none'}")
    print(f"  revoked_at: {grant.revoked_at or 'none'}")
```

- [ ] **Step 9: Run command and CLI tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_permission_grant_commands \
  tests.test_cli
```

Expected: PASS.

- [ ] **Step 10: Commit task 3**

Run:

```sh
git add branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/commands.py \
  branespace/app/cli/main.py \
  tests/test_permission_grant_commands.py \
  tests/test_cli.py
git commit -m "Add CLI permission grant revocation"
```

---

## Task 4: Read-Only Inspection And Status Lifecycle Fields

**Files:**
- Modify: `tests/test_http_permission_grants.py`
- Modify: `tests/test_cli.py`
- Modify: `tests/test_local_status.py`
- Modify: `tests/test_http_status.py`
- Modify: `branespace/app/services/permissions/queries.py`
- Modify: `branespace/app/server/permissions.py`
- Modify: `branespace/surfaces/http/contracts/permissions.py`
- Modify: `branespace/surfaces/http/schemas/permissions.py`
- Modify: `branespace/app/runtime/status.py`

- [ ] **Step 1: Update query DTO mapping**

In `branespace/app/services/permissions/queries.py`, update `permission_grant_result(...)`:

```python
def permission_grant_result(grant: PermissionGrantRecord) -> PermissionGrantResult:
    return PermissionGrantResult(
        caller_plugin_id=grant.caller_plugin_id,
        capability_name=grant.capability_name,
        risk_class=grant.risk_class.value,
        granted_by=grant.granted_by,
        granted_at=grant.granted_at,
        status=grant.status.value,
        revoked_by=grant.revoked_by,
        revoked_at=grant.revoked_at,
    )
```

- [ ] **Step 2: Update HTTP projections and schemas**

In `branespace/surfaces/http/contracts/permissions.py`, extend `PermissionGrantProjection`:

```python
@dataclass(frozen=True)
class PermissionGrantProjection:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
```

In `branespace/app/server/permissions.py`, add fields in `PermissionGrantProjection(...)`:

```python
                status=grant.status,
                revoked_by=grant.revoked_by,
                revoked_at=grant.revoked_at,
```

In `branespace/surfaces/http/schemas/permissions.py`, extend `PermissionGrantResponse`:

```python
class PermissionGrantResponse(BaseModel):
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None
```

Update `from_projection(...)`:

```python
            status=grant.status,
            revoked_by=grant.revoked_by,
            revoked_at=grant.revoked_at,
```

- [ ] **Step 3: Update HTTP permission grant test expected JSON**

In `tests/test_http_permission_grants.py`, update `grant_response(...)`:

```python
def grant_response(grant: PermissionGrantRecord) -> dict[str, object]:
    return {
        "caller_plugin_id": grant.caller_plugin_id,
        "capability_name": grant.capability_name,
        "risk_class": grant.risk_class.value,
        "granted_by": grant.granted_by,
        "granted_at": grant.granted_at,
        "status": grant.status.value,
        "revoked_by": grant.revoked_by,
        "revoked_at": grant.revoked_at,
    }
```

Add helper:

```python
def revoke_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )
```

Add test:

```python
    def test_permission_grants_endpoint_returns_revoked_lifecycle_fields(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            revoke_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/permission-grants",
                params={"caller_plugin_id": "core.chat"},
            )

            self.assertEqual(response.status_code, 200)
            grant = response.json()["grants"][0]
            self.assertEqual(grant["status"], "revoked")
            self.assertEqual(grant["revoked_by"], "system")
            self.assertIsNotNone(grant["revoked_at"])
```

- [ ] **Step 4: Add CLI list lifecycle assertions**

In `tests/test_cli.py`, extend `test_permission_grants_list_reports_bounded_filtered_grants`:

```python
            self.assertIn("  status: active", stdout)
            self.assertIn("  revoked_by: none", stdout)
            self.assertIn("  revoked_at: none", stdout)
```

Add:

```python
    def test_permission_grants_list_reports_revoked_lifecycle_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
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
                    "local-user",
                ]
            )

            code, stdout, stderr = self.run_cli(
                ["permission-grants", "list", "--home", str(app_home)]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grants: 1 returned (limit 50)", stdout)
            self.assertIn("  status: revoked", stdout)
            self.assertIn("  revoked_by: local-user", stdout)
            self.assertRegex(stdout, r"  revoked_at: 20\\d\\d-")
```

- [ ] **Step 5: Update status counts**

In `branespace/app/runtime/status.py`, replace `permission_grant_count(...)` with active/total counting:

```python
def permission_grant_count(
    db_path: Path,
    *,
    exists: bool,
    reachable: bool,
    tables: frozenset[str],
) -> tuple[tuple[int, int], str | None]:
    if not exists or not reachable or PERMISSION_GRANTS_TABLE not in tables:
        return (0, 0), None
    try:
        grants = read_permission_grants(db_path)
        active = sum(1 for grant in grants if grant.status.value == "active")
        return (active, len(grants)), None
    except PermissionGrantReadError as exc:
        return (0, 0), str(exc)
```

Update `permission_grants_check(...)` to accept `grant_counts: tuple[int, int]` and return:

```python
    active_count, total_count = grant_counts
    if active_count == total_count:
        return StatusCheck(
            name="permission grants",
            state=StatusState.PASS,
            detail=f"{active_count} active {grant_word(active_count)}",
        )
    return StatusCheck(
        name="permission grants",
        state=StatusState.PASS,
        detail=f"{active_count} active of {total_count} total grants",
    )
```

Update caller variables from `grant_count` to `grant_counts`.

- [ ] **Step 6: Update status tests**

In `tests/test_local_status.py` and `tests/test_http_status.py`, replace expected detail strings:

```python
"0 active grants"
```

for empty initialized homes, and:

```python
"1 active grant"
```

for one active grant.

Add one local status test in `tests/test_local_status.py`:

```python
def test_permission_grant_status_counts_revoked_rows_separately(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        grant_permission(
            app_home,
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
        )
        revoke_permission(
            app_home,
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
        )

        status = local_kernel_status(app_home=app_home)

    permission_grants = check_named(status.checks, "permission grants")
    self.assertEqual(permission_grants.state.value, "pass")
    self.assertEqual(permission_grants.detail, "0 active of 1 total grants")
```

Use the same service pattern as existing `grant_permission(...)` helper to add `revoke_permission(...)`.

- [ ] **Step 7: Run inspection and status tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_grants \
  tests.test_cli \
  tests.test_local_status \
  tests.test_http_status
```

Expected: PASS.

- [ ] **Step 8: Commit task 4**

Run:

```sh
git add branespace/app/services/permissions/queries.py \
  branespace/app/server/permissions.py \
  branespace/surfaces/http/contracts/permissions.py \
  branespace/surfaces/http/schemas/permissions.py \
  branespace/app/runtime/status.py \
  tests/test_http_permission_grants.py \
  tests/test_cli.py \
  tests/test_local_status.py \
  tests/test_http_status.py
git commit -m "Expose permission grant lifecycle inspection"
```

---

## Task 5: Admission, Preflight, And Invocation After Revoke

**Files:**
- Modify: `tests/test_permission_decision_inspection.py`
- Modify: `tests/test_capability_admission_inspection.py`
- Modify: `tests/test_http_capability_invocation_preflights.py`
- Modify: `tests/test_capability_invocation_traces.py`
- Modify: `tests/test_local_http_capability_invocations.py`
- Modify: `tests/test_http_capability_invocations.py`

- [ ] **Step 1: Add permission decision revoke test**

In `tests/test_permission_decision_inspection.py`, add a helper using `PermissionGrantService.revoke(...)` beside the existing grant helper:

```python
def revoke_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )
```

Add test:

```python
def test_permission_decision_denies_high_risk_after_revoke(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        plugin_source_root = PROJECT_ROOT / "plugins"
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        grant_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        revoke_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )

        result = inspect_permission_decision(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            plugin_source_roots=(plugin_source_root,),
        )

    self.assertTrue(result.decision_available)
    self.assertFalse(result.allowed)
    self.assertEqual(result.reason, "risk class high requires an explicit grant.")
    self.assertEqual(result.risk_class, "high")
```

- [ ] **Step 2: Add admission/preflight revoke tests**

In `tests/test_capability_admission_inspection.py`, update imports:

```python
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.permissions import (
    PermissionValidationError,
    RiskClass,
)
from branespace.kernel.services.permissions.grants import PermissionGrantService
```

Add this helper near the existing `grant_keys(...)` helper:

```python
def revoke_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )
```

Then add:

```python
def test_permission_gate_probe_denies_again_after_revoke(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        revoke_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )

        denied = inspect_capability_admission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

    self.assertEqual(denied.admission_state, "denied")
    self.assertEqual(denied.admission_reason, HIGH_RISK_REASON)
    self.assertEqual(denied.selected_risk_class, "high")
    self.assertFalse(denied.permission_allowed)
```

In `tests/test_http_capability_invocation_preflights.py`, add:

```python
def test_preflight_endpoint_reports_permission_gate_denied_after_revoke(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        revoke_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        client = TestClient(
            create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
        )

        response = client.get(
            "/api/v1/capability-invocations/preflight",
            params={
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
            },
        )

    self.assertEqual(response.status_code, 200)
    body = response.json()
    self.assertEqual(body["preflight_state"], "admission_denied")
    self.assertEqual(body["admission_state"], "denied")
    self.assertEqual(body["selected_risk_class"], "high")
    self.assertFalse(body["permission_allowed"])
```

- [ ] **Step 3: Add CLI invocation-after-revoke trace test**

In `tests/test_capability_invocation_traces.py` or `tests/test_cli.py`, add a focused CLI test:

```python
def test_cli_invocation_after_permission_gate_revoke_records_denied_trace(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        self.run_cli(["init", "--home", str(app_home)])
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
        self.run_cli(
            [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]
        )
        self.run_cli(
            [
                "permission-grants",
                "revoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]
        )

        code, stdout, stderr = self.run_cli(
            [
                "capability-invocations",
                "invoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--provider-id",
                PERMISSION_GATE_PROVIDER_ID,
                "--payload-json",
                "{}",
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation: admission_denied", stdout)
        self.assertIn("selected_risk_class: high", stdout)
        self.assertIn("trace_state: recorded", stdout)
        _, event_types = permission_grants_and_event_types(app_home)
        self.assertEqual(event_types.count("kernel.permission.revoked"), 1)
        self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)
```

- [ ] **Step 4: Add local HTTP denied-after-revoke no-mutation tests**

In `tests/test_local_http_capability_invocations.py`, add:

```python
def test_permission_gate_revoke_denies_local_http_without_idempotency_trace_or_event(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        revoke_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        before_event_types = event_types(app_home)

        result = invoke_capability_from_local_http(
            home=app_home,
            authority_scope=f"app_home:{app_home}",
            idempotency_key="permission-gate-revoked",
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            payload={},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            clock=fixed_clock,
        )

        self.assertEqual(result.result_state, "admission_denied")
        self.assertEqual(result.selected_risk_class, "high")
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.trace_state)
        self.assertIsNone(result.request_envelope)
        self.assertEqual(len(command_idempotency_rows(app_home)), 0)
        self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
        self.assertEqual(event_types(app_home), before_event_types)
```

In `tests/test_http_capability_invocations.py`, add:

```python
def test_post_permission_gate_after_revoke_denies_without_idempotency_trace_or_event(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        revoke_permission(
            app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
        )
        before_event_types = event_types(app_home)

        response = TestClient(
            create_server_app_with_local_secret(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
        ).post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, **IDEMPOTENCY},
            json=permission_gate_request_body(
                payload={"client_secret": "revoked-secret-456"},
            ),
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result_state"], "admission_denied")
        self.assertEqual(
            body["result_reason"],
            "risk class high requires an explicit grant.",
        )
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertIsNone(body["idempotency_state"])
        self.assertIsNone(body["request_envelope"])
        self.assertIsNone(body["response_envelope"])
        self.assertNotIn("revoked-secret-456", response.text)
        self.assertEqual(len(command_idempotency_rows(app_home)), 0)
        self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
        self.assertEqual(event_types(app_home), before_event_types)
```

- [ ] **Step 5: Run focused revoke dogfood tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_permission_decision_inspection \
  tests.test_capability_admission_inspection \
  tests.test_http_capability_invocation_preflights \
  tests.test_capability_invocation_traces \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations \
  tests.test_cli
```

Expected: PASS.

- [ ] **Step 6: Commit task 5**

Run:

```sh
git add tests/test_permission_decision_inspection.py \
  tests/test_capability_admission_inspection.py \
  tests/test_http_capability_invocation_preflights.py \
  tests/test_capability_invocation_traces.py \
  tests/test_local_http_capability_invocations.py \
  tests/test_http_capability_invocations.py \
  tests/test_cli.py
git commit -m "Dogfood permission revocation admission"
```

---

## Task 6: Architecture Guards And Full Verification

**Files:**
- Modify: `tests/test_architecture.py`
- Review: `branespace/surfaces/http/routes`
- Review: `shell/web/src`
- Review: `branespace/data_layer`
- Review: `branespace/kernel`

- [ ] **Step 1: Add architecture guard for no HTTP permission mutation**

In `tests/test_architecture.py`, add or extend the existing HTTP permission grant mutation guard:

```python
def test_http_routes_do_not_add_permission_grant_or_revoke_mutation(self) -> None:
    route_root = PROJECT_ROOT / "branespace" / "surfaces" / "http" / "routes"
    forbidden = (
        "grant_permission",
        "revoke_permission",
        "permission-grants grant",
        "permission-grants revoke",
        "kernel.permission_grants.grant",
        "kernel.permission_grants.revoke",
        "kernel.permission.granted",
        "kernel.permission.revoked",
    )
    for path in route_root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        for needle in forbidden:
            self.assertNotIn(needle, source, f"{needle} leaked into {path}")
```

If an existing read-only route legitimately contains the string `permission-grants`, keep that string out of `forbidden` and assert specifically against mutation function names and event type strings.

- [ ] **Step 2: Add Web Shell grant/revoke guard**

In `tests/test_architecture.py`, add:

```python
def test_web_shell_does_not_expose_permission_grant_or_revoke_controls(self) -> None:
    shell_src = PROJECT_ROOT / "shell" / "web" / "src"
    forbidden = (
        "permission-grants",
        "grant_permission",
        "revoke_permission",
        "kernel.permission_grants.grant",
        "kernel.permission_grants.revoke",
        "kernel.permission.revoked",
        "system.permission_gate_probe.observe",
    )
    for path in shell_src.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss"}:
            continue
        source = path.read_text(encoding="utf-8")
        for needle in forbidden:
            self.assertNotIn(needle, source, f"{needle} leaked into {path}")
```

- [ ] **Step 3: Add active-only grant read guard**

In `tests/test_architecture.py`, add a static assertion that admission and permission decision queries request active grants:

```python
def test_admission_and_permission_decision_queries_filter_active_grants(self) -> None:
    files = (
        PROJECT_ROOT / "branespace" / "app" / "services" / "capability_admissions" / "queries.py",
        PROJECT_ROOT / "branespace" / "app" / "services" / "permissions" / "decision_queries.py",
    )
    for path in files:
        source = path.read_text(encoding="utf-8")
        self.assertIn("PermissionGrantStatus.ACTIVE", source)
        self.assertIn("status=PermissionGrantStatus.ACTIVE", source)
```

- [ ] **Step 4: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: PASS.

- [ ] **Step 5: Run focused backend verification**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_permission_grant_service \
  tests.test_permission_grants_sqlite \
  tests.test_permission_grant_commands \
  tests.test_permission_decision_inspection \
  tests.test_capability_admission_inspection \
  tests.test_http_capability_invocation_preflights \
  tests.test_capability_invocation_traces \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations \
  tests.test_http_permission_grants \
  tests.test_local_status \
  tests.test_http_status \
  tests.test_cli \
  tests.test_architecture
```

Expected: PASS.

- [ ] **Step 6: Run full verification**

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

- [ ] **Step 7: Commit final implementation**

Run:

```sh
git status --short
git add -A
git commit -m "Add permission grant lifecycle boundary"
```

Expected: final implementation commit on `codex/adr-046-permission-grant-lifecycle-boundary`.

---

## Self-Review Notes

- This plan keeps permission grant and revoke mutation CLI-only.
- This plan adds no HTTP mutation route and no Web Shell grant/revoke UI.
- This plan keeps SQL and migrations in `branespace/data_layer`.
- This plan keeps admission and permission decision logic active-only without teaching the broker about revoked rows.
- This plan preserves ADR-035 trusted CLI denied trace behavior.
- This plan preserves ADR-045 local HTTP denied behavior after revoke: no idempotency, request envelope, handler invocation, trace append, or event append for the denied HTTP request.
- This plan allows re-grant after revoke as an explicit lifecycle transition with a new grant event.
