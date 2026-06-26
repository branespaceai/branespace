# Permission Audit HTTP Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-048 by adding a read-only local HTTP inspection endpoint for permission grant audit history.

**Architecture:** Reuse the ADR-047 transport-neutral audit query as the only source of audit data. Keep HTTP as an inbound read surface with typed schemas and projection adapters only. Do not add HTTP grant or revoke mutation, Web Shell audit UI, plugin source root handling, runtime loading, provider routing, idempotency, event append, request envelopes, jobs, runs, moves, settings, secrets, or frontend behavior.

**Tech Stack:** Python, FastAPI, SQLite, unittest, ruff.

---

## File Structure

- Modify `docs/adr/ADR-048-permission-audit-http-read-boundary.md`
  - Mark the approved ADR as `Accepted` during implementation.
- Modify `branespace/surfaces/http/contracts/permissions.py`
  - Add HTTP permission audit projection dataclasses and a read-only protocol.
- Modify `branespace/app/server/permissions.py`
  - Add an app-server audit reader adapter that calls the ADR-047 query and projects DTOs into HTTP contracts.
- Modify `branespace/surfaces/http/schemas/permissions.py`
  - Add Pydantic response schemas for valid and invalid audit entries.
- Modify `branespace/surfaces/http/routes/permissions.py`
  - Add `GET /api/v1/permission-grants/audit` only.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add a `permission_grant_audit_reader` slot to `HttpServices`.
- Modify `branespace/app/server/main.py`
  - Wire the audit reader in the server composition root.
- Modify `tests/test_http_permission_grants.py`
  - Cover projection adapter behavior, the endpoint response, filters, pagination, missing DB behavior, invalid params, invalid diagnostics, ignored plugin source root query, and no event append.
- Modify `tests/test_architecture.py`
  - Update ADR-047's no-HTTP-audit guard for ADR-048 and add explicit read-only/no-Web-Shell/no-mutation guards.

---

## Task 1: Accept ADR And Add HTTP Audit Projection Adapter

**Files:**
- Modify: `docs/adr/ADR-048-permission-audit-http-read-boundary.md`
- Modify: `tests/test_http_permission_grants.py`
- Modify: `branespace/surfaces/http/contracts/permissions.py`
- Modify: `branespace/app/server/permissions.py`

- [ ] **Step 1: Mark ADR-048 accepted**

Change in `docs/adr/ADR-048-permission-audit-http-read-boundary.md`:

```markdown
## Status

Proposed
```

to:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Add failing app-server projection test**

In `tests/test_http_permission_grants.py`, import the app-server reader after it exists:

```python
from branespace.app.server.permissions import AppPermissionGrantAuditReader
from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PermissionGrantRecord,
    RiskClass,
)
```

Add a focused test to `HttpPermissionGrantSurfaceTests`:

```python
def test_app_server_permission_grant_audit_reader_projects_query_result(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        grant = grant_permission(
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

        result = AppPermissionGrantAuditReader(app_home=app_home).list_audit_entries(
            after_sequence=0,
            limit=50,
            caller_plugin_id=None,
            capability_name=None,
        )

    self.assertEqual(result.app_home, str(app_home))
    self.assertEqual(result.database_error, None)
    self.assertEqual(result.after_sequence, 0)
    self.assertEqual(result.limit, 50)
    self.assertEqual(result.caller_plugin_id, None)
    self.assertEqual(result.capability_name, None)
    self.assertEqual(result.returned_count, 2)
    self.assertEqual(result.invalid_entry_count, 0)
    self.assertEqual(result.invalid_entries, ())
    self.assertEqual(len(result.entries), 2)
    self.assertEqual([entry.action for entry in result.entries], ["granted", "revoked"])
    self.assertEqual(result.entries[0].actor_id, "system")
    self.assertEqual(result.entries[0].source, PERMISSION_EVENT_SOURCE)
    self.assertEqual(result.entries[0].caller_plugin_id, "core.chat")
    self.assertEqual(result.entries[0].capability_name, "filesystem.write")
    self.assertEqual(result.entries[0].risk_class, "high")
    self.assertEqual(result.entries[0].event_id, grant_event_id(app_home, grant))
```

Add helper functions near the existing helpers:

```python
def grant_event_id(app_home: Path, grant: PermissionGrantRecord) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        events = SQLiteEventStore(connection).list_events()
    for event in events:
        if (
            event.event_type == PERMISSION_GRANTED_EVENT_TYPE
            and event.payload["caller_plugin_id"] == grant.caller_plugin_id
            and event.payload["capability_name"] == grant.capability_name
            and event.payload["risk_class"] == grant.risk_class.value
        ):
            return event.id
    raise AssertionError("permission grant event was not found")
```

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_app_server_permission_grant_audit_reader_projects_query_result
```

Expected: FAIL because `AppPermissionGrantAuditReader` and HTTP audit projections do not exist yet.

- [ ] **Step 3: Add HTTP audit contract projections**

In `branespace/surfaces/http/contracts/permissions.py`, add these dataclasses next to the existing permission grant projections:

```python
@dataclass(frozen=True)
class PermissionGrantAuditEntryProjection:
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
class InvalidPermissionGrantAuditEntryProjection:
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str


@dataclass(frozen=True)
class PermissionGrantAuditListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntryProjection, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntryProjection, ...]
```

Add a separate protocol rather than expanding the existing grant-list protocol:

```python
class PermissionGrantAuditReader(Protocol):
    def list_audit_entries(
        self,
        *,
        after_sequence: int,
        limit: int,
        caller_plugin_id: str | None,
        capability_name: str | None,
    ) -> PermissionGrantAuditListProjection: ...
```

- [ ] **Step 4: Add app-server projection adapter**

In `branespace/app/server/permissions.py`, import the ADR-047 query and DTOs:

```python
from branespace.app.services.permissions import (
    InvalidPermissionGrantAuditEntry,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    list_permission_grant_audit_entries,
    list_permission_grants,
)
```

Import the new HTTP projection contracts:

```python
from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)
```

Add:

```python
class AppPermissionGrantAuditReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_audit_entries(
        self,
        *,
        after_sequence: int,
        limit: int,
        caller_plugin_id: str | None,
        capability_name: str | None,
    ) -> PermissionGrantAuditListProjection:
        return permission_grant_audit_list_projection_from_result(
            list_permission_grant_audit_entries(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
        )
```

Add conversion helpers:

```python
def permission_grant_audit_list_projection_from_result(
    result: PermissionGrantAuditListResult,
) -> PermissionGrantAuditListProjection:
    return PermissionGrantAuditListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        returned_count=result.returned_count,
        invalid_entry_count=result.invalid_entry_count,
        entries=tuple(
            permission_grant_audit_entry_projection_from_entry(entry)
            for entry in result.entries
        ),
        invalid_entries=tuple(
            invalid_permission_grant_audit_entry_projection_from_entry(invalid_entry)
            for invalid_entry in result.invalid_entries
        ),
    )


def permission_grant_audit_entry_projection_from_entry(
    entry: PermissionGrantAuditEntry,
) -> PermissionGrantAuditEntryProjection:
    return PermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        action=entry.action,
        caller_plugin_id=entry.caller_plugin_id,
        capability_name=entry.capability_name,
        risk_class=entry.risk_class,
    )


def invalid_permission_grant_audit_entry_projection_from_entry(
    entry: InvalidPermissionGrantAuditEntry,
) -> InvalidPermissionGrantAuditEntryProjection:
    return InvalidPermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        event_type=entry.event_type,
        error=entry.error,
    )
```

- [ ] **Step 5: Verify and commit Task 1**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_app_server_permission_grant_audit_reader_projects_query_result
.venv/bin/python -m ruff check branespace/app/server/permissions.py branespace/surfaces/http/contracts/permissions.py tests/test_http_permission_grants.py
.venv/bin/python -m ruff format --check branespace/app/server/permissions.py branespace/surfaces/http/contracts/permissions.py tests/test_http_permission_grants.py
```

Commit:

```sh
git add -A
git commit -m "Add permission audit HTTP projection adapter"
```

---

## Task 2: Add Read-Only Audit HTTP Route And Wiring

**Files:**
- Modify: `tests/test_http_permission_grants.py`
- Modify: `branespace/surfaces/http/schemas/permissions.py`
- Modify: `branespace/surfaces/http/routes/permissions.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Add failing endpoint response tests**

In `tests/test_http_permission_grants.py`, add:

```python
def test_permission_grant_audit_endpoint_returns_typed_history_response(self) -> None:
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
        grant_permission(
            app_home,
            caller_plugin_id="core.chat",
            capability_name="filesystem.write",
            risk_class=RiskClass.HIGH,
        )

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit"
        )
        body = response.json()

    self.assertEqual(response.status_code, 200)
    self.assertEqual(body["app_home"], str(app_home))
    self.assertEqual(body["database_error"], None)
    self.assertEqual(body["after_sequence"], 0)
    self.assertEqual(body["limit"], 50)
    self.assertEqual(body["caller_plugin_id"], None)
    self.assertEqual(body["capability_name"], None)
    self.assertEqual(body["returned_count"], 3)
    self.assertEqual(body["invalid_entry_count"], 0)
    self.assertEqual(body["invalid_entries"], [])
    self.assertEqual([entry["action"] for entry in body["entries"]], ["granted", "revoked", "granted"])
    self.assertEqual([entry["caller_plugin_id"] for entry in body["entries"]], ["core.chat", "core.chat", "core.chat"])
    self.assertEqual(body["entries"][0]["risk_class"], "high")
```

Add filter and pagination coverage:

```python
def test_permission_grant_audit_endpoint_filters_and_paginates(self) -> None:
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
        mail_grant = grant_permission(
            app_home,
            caller_plugin_id="core.mail",
            capability_name="network.send",
            risk_class=RiskClass.HIGH,
        )

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit",
            params={
                "caller_plugin_id": "core.mail",
                "capability_name": "network.send",
                "limit": 1,
            },
        )
        body = response.json()

    self.assertEqual(response.status_code, 200)
    self.assertEqual(body["caller_plugin_id"], "core.mail")
    self.assertEqual(body["capability_name"], "network.send")
    self.assertEqual(body["limit"], 1)
    self.assertEqual(body["returned_count"], 1)
    self.assertEqual(len(body["entries"]), 1)
    self.assertEqual(body["entries"][0]["caller_plugin_id"], mail_grant.caller_plugin_id)
    self.assertEqual(body["entries"][0]["capability_name"], mail_grant.capability_name)
```

Add missing database coverage:

```python
def test_permission_grant_audit_endpoint_reports_missing_database_without_creating_it(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit"
        )
        body = response.json()

    self.assertEqual(response.status_code, 200)
    self.assertEqual(body["database_error"], "database does not exist.")
    self.assertEqual(body["returned_count"], 0)
    self.assertEqual(body["invalid_entry_count"], 0)
    self.assertEqual(body["entries"], [])
    self.assertEqual(body["invalid_entries"], [])
    self.assertFalse(database_path(app_home).exists())
    self.assertFalse(app_home.exists())
```

Add query validation coverage:

```python
def test_permission_grant_audit_endpoint_rejects_invalid_query_parameters(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        client = TestClient(create_server_app(app_home=app_home))

        invalid_params = (
            {"after_sequence": -1},
            {"limit": 0},
            {"limit": 101},
            {"caller_plugin_id": ""},
            {"capability_name": ""},
        )
        for params in invalid_params:
            with self.subTest(params=params):
                self.assertEqual(
                    client.get("/api/v1/permission-grants/audit", params=params).status_code,
                    422,
                )
```

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_permission_grant_audit_endpoint_returns_typed_history_response \
  tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_permission_grant_audit_endpoint_filters_and_paginates \
  tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_permission_grant_audit_endpoint_reports_missing_database_without_creating_it \
  tests.test_http_permission_grants.HttpPermissionGrantSurfaceTests.test_permission_grant_audit_endpoint_rejects_invalid_query_parameters
```

Expected: FAIL with missing route and schemas.

- [ ] **Step 2: Add Pydantic audit response schemas**

In `branespace/surfaces/http/schemas/permissions.py`, import the new projection classes:

```python
from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)
```

Add:

```python
class PermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    action: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditEntryProjection,
    ) -> PermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            actor_id=projection.actor_id,
            source=projection.source,
            created_at=projection.created_at,
            action=projection.action,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
        )


class InvalidPermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str

    @classmethod
    def from_projection(
        cls,
        projection: InvalidPermissionGrantAuditEntryProjection,
    ) -> InvalidPermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            created_at=projection.created_at,
            event_type=projection.event_type,
            error=projection.error,
        )


class PermissionGrantAuditListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntryResponse, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntryResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditListProjection,
    ) -> PermissionGrantAuditListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            returned_count=projection.returned_count,
            invalid_entry_count=projection.invalid_entry_count,
            entries=tuple(
                PermissionGrantAuditEntryResponse.from_projection(entry)
                for entry in projection.entries
            ),
            invalid_entries=tuple(
                InvalidPermissionGrantAuditEntryResponse.from_projection(invalid_entry)
                for invalid_entry in projection.invalid_entries
            ),
        )
```

- [ ] **Step 3: Add route without mutation authority**

In `branespace/surfaces/http/routes/permissions.py`, extend the schema import:

```python
from branespace.surfaces.http.schemas.permissions import (
    PermissionGrantAuditListResponse,
    PermissionGrantListResponse,
)
```

Add this route below the existing `GET /permission-grants` route:

```python
@router.get("/permission-grants/audit", response_model=PermissionGrantAuditListResponse)
def get_permission_grant_audit(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    caller_plugin_id: Annotated[str | None, Query(min_length=1)] = None,
    capability_name: Annotated[str | None, Query(min_length=1)] = None,
) -> PermissionGrantAuditListResponse:
    reader = services.permission_grant_audit_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission grant audit service was not configured.",
        )
    return PermissionGrantAuditListResponse.from_projection(
        reader.list_audit_entries(
            after_sequence=after_sequence,
            limit=limit,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
        )
    )
```

Do not import `branespace.app.services.permissions`, `branespace.data_layer`, `branespace.kernel.services`, or plugin runtime modules in this route.

- [ ] **Step 4: Wire services**

In `branespace/surfaces/http/contracts/services.py`, import and add the reader:

```python
from branespace.surfaces.http.contracts.permissions import (
    PermissionGrantAuditReader,
    PermissionGrantReader,
)
```

Add to `HttpServices`:

```python
permission_grant_audit_reader: PermissionGrantAuditReader | None = None
```

In `branespace/app/server/main.py`, import and wire:

```python
from branespace.app.server.permissions import (
    AppPermissionGrantAuditReader,
    AppPermissionGrantReader,
)
```

Add to the `HttpServices(...)` composition:

```python
permission_grant_audit_reader=AppPermissionGrantAuditReader(app_home=app_home),
```

- [ ] **Step 5: Verify and commit Task 2**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_grants
.venv/bin/python -m ruff check branespace/surfaces/http/schemas/permissions.py branespace/surfaces/http/routes/permissions.py branespace/surfaces/http/contracts/services.py branespace/app/server/main.py tests/test_http_permission_grants.py
.venv/bin/python -m ruff format --check branespace/surfaces/http/schemas/permissions.py branespace/surfaces/http/routes/permissions.py branespace/surfaces/http/contracts/services.py branespace/app/server/main.py tests/test_http_permission_grants.py
```

Commit:

```sh
git add -A
git commit -m "Add permission audit HTTP read route"
```

---

## Task 3: Cover Diagnostics, Ignored Inputs, And No Mutation

**Files:**
- Modify: `tests/test_http_permission_grants.py`
- Modify only if tests expose a real gap: route/schema/adapter files from Tasks 1 and 2.

- [ ] **Step 1: Add invalid event helpers**

Add helpers near the existing permission grant helpers:

```python
def append_invalid_permission_grant_audit_event(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=PERMISSION_GRANTED_EVENT_TYPE,
            actor_id="system",
            source=PERMISSION_EVENT_SOURCE,
            payload={
                "caller_plugin_id": "core.chat",
                "capability_name": "filesystem.write",
                "risk_class": "high",
                "note": "never-print-this",
            },
        )


def insert_malformed_permission_grant_audit_row(app_home: Path) -> tuple[int, str, str]:
    event_id = "malformed-permission-grant-audit-row"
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
                "system",
                PERMISSION_EVENT_SOURCE,
                raw_payload_json,
            ),
        )
        row = connection.execute(
            """
            SELECT sequence, id, created_at
            FROM events
            WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
    if row is None:
        raise AssertionError("malformed permission audit row was not inserted")
    return row["sequence"], row["id"], row["created_at"]


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())
```

- [ ] **Step 2: Add diagnostics and no-mutation tests**

Add:

```python
def test_permission_grant_audit_endpoint_reports_invalid_payload_without_raw_payload(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        event = append_invalid_permission_grant_audit_event(app_home)

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit"
        )
        body = response.json()

    self.assertEqual(response.status_code, 200)
    self.assertEqual(body["returned_count"], 1)
    self.assertEqual(body["invalid_entry_count"], 1)
    self.assertEqual(body["entries"], [])
    self.assertEqual(
        body["invalid_entries"],
        [
            {
                "sequence": event.sequence,
                "event_id": event.id,
                "created_at": event.created_at,
                "event_type": PERMISSION_GRANTED_EVENT_TYPE,
                "error": "permission grant audit payload fields do not match schema.",
            }
        ],
    )
    self.assertNotIn("never-print-this", repr(body))
    self.assertNotIn("note", repr(body))
```

Add malformed row coverage:

```python
def test_permission_grant_audit_endpoint_reports_malformed_row_without_raw_payload(self) -> None:
    from branespace.app.server.main import create_server_app

    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        sequence, event_id, created_at = insert_malformed_permission_grant_audit_row(app_home)

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit"
        )
        body = response.json()

    self.assertEqual(response.status_code, 200)
    self.assertEqual(body["returned_count"], 1)
    self.assertEqual(body["invalid_entry_count"], 1)
    self.assertEqual(body["entries"], [])
    self.assertEqual(body["invalid_entries"][0]["sequence"], sequence)
    self.assertEqual(body["invalid_entries"][0]["event_id"], event_id)
    self.assertEqual(body["invalid_entries"][0]["created_at"], created_at)
    self.assertEqual(body["invalid_entries"][0]["event_type"], PERMISSION_GRANTED_EVENT_TYPE)
    self.assertIn("payload must not contain raw secret values", body["invalid_entries"][0]["error"])
    self.assertNotIn("never-print-this", repr(body))
    self.assertNotIn("token", repr(body))
    self.assertNotIn("Traceback", repr(body))
```

Add no-event-append coverage:

```python
def test_permission_grant_audit_endpoint_does_not_append_events(self) -> None:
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
        before_event_ids = event_ids(app_home)

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit"
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(event_ids(app_home), before_event_ids)
```

Add plugin source root ignore coverage:

```python
def test_permission_grant_audit_endpoint_ignores_plugin_source_root_query_parameter(self) -> None:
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
        before_event_ids = event_ids(app_home)

        response = TestClient(create_server_app(app_home=app_home)).get(
            "/api/v1/permission-grants/audit",
            params={"plugin_source_root": "plugins"},
        )
        body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["returned_count"], 1)
        self.assertNotIn("plugin_source_root", repr(body))
        self.assertEqual(event_ids(app_home), before_event_ids)
```

- [ ] **Step 3: Verify and commit Task 3**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_grants
.venv/bin/python -m ruff check tests/test_http_permission_grants.py branespace/surfaces/http
.venv/bin/python -m ruff format --check tests/test_http_permission_grants.py branespace/surfaces/http
```

Commit:

```sh
git add -A
git commit -m "Cover permission audit HTTP diagnostics"
```

---

## Task 4: Update Architecture Guards For ADR-048

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Update the ADR-047 no-surface guard**

Replace `test_permission_grant_audit_does_not_add_http_or_web_shell_surface` with a guard that permits the new read-only HTTP route but still forbids Web Shell audit UI:

```python
def test_permission_grant_audit_does_not_add_web_shell_surface(
    self,
) -> None:
    shell_sources = shell_web_source_map()
    audit_surface_symbols = (
        "permission-grants/audit",
        "permission grant audit",
        "grant audit",
        "revoke audit",
    )

    for symbol in audit_surface_symbols:
        for relative_path in shell_web_files_containing_case_insensitive(
            shell_sources,
            symbol,
        ):
            self.fail(f"{relative_path} references {symbol}")
```

- [ ] **Step 2: Add read-only HTTP audit route guard**

Add:

```python
def test_permission_grant_audit_http_route_is_read_only_and_surface_only(
    self,
) -> None:
    route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "permissions.py"
    route_source = route_path.read_text(encoding="utf-8")
    normalized_route_source = route_source.casefold()
    forbidden_import_roots = (
        "branespace.app",
        "branespace.bootstrap",
        "branespace.data_layer",
        "branespace.kernel",
        "plugins",
    )
    forbidden_symbols = (
        "@router.post(\"/permission-grants/audit",
        "@router.put(\"/permission-grants/audit",
        "@router.patch(\"/permission-grants/audit",
        "@router.delete(\"/permission-grants/audit",
        "grant_permission",
        "revoke_permission",
        "append_event",
        "reserve_command_idempotency",
        "complete_command_idempotency",
        "fail_command_idempotency",
        "prepare_capability_invocation_envelope",
        "invoke_capability_provider",
        "load_plugin_runtime_providers",
        "plugin_source_root",
    )
    offenders = []

    self.assertIn("@router.get(\"/permission-grants/audit\"", route_source)

    for reference in import_references(route_path):
        if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
            offenders.append(
                f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
    for symbol in forbidden_symbols:
        if symbol.casefold() in normalized_route_source:
            offenders.append(f"{route_path.relative_to(PACKAGE_ROOT)} references {symbol}")

    self.assertEqual(offenders, [])
```

If this guard conflicts with a legitimate existing symbol in the shared `permissions.py` route file, narrow the guard to the audit route source span instead of weakening the architectural assertion. The allowed route behavior is only reading from `services.permission_grant_audit_reader` and returning `PermissionGrantAuditListResponse`.

- [ ] **Step 3: Add no HTTP grant/revoke mutation regression check if needed**

Keep the existing `test_http_routes_do_not_expose_permission_grant_lifecycle_mutation` intact. If the new audit route introduces text that falsely trips it, adjust only the false-positive term and replace it with a more specific mutation check. Do not remove the lifecycle mutation guard.

- [ ] **Step 4: Verify and commit Task 4**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m ruff check tests/test_architecture.py
.venv/bin/python -m ruff format --check tests/test_architecture.py
```

Commit:

```sh
git add -A
git commit -m "Guard permission audit HTTP read boundary"
```

---

## Task 5: Focused And Full Verification

**Files:**
- No code changes expected unless verification exposes a defect.

- [ ] **Step 1: Run focused ADR-048 verification**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_grants \
  tests.test_permission_grant_audit_queries \
  tests.test_architecture
```

- [ ] **Step 2: Run full project verification**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

The recurring HTTP test warning may appear:

```text
httpx2/_models.py:397: DeprecationWarning: Use 'content=<...>' to upload raw bytes/text content.
```

Treat it as non-blocking only if the test command exits successfully.

- [ ] **Step 3: Inspect final diff and architecture**

Run:

```sh
git status --short --branch
git diff --stat
git diff -- docs/adr/ADR-048-permission-audit-http-read-boundary.md branespace tests
```

Confirm:
- ADR-048 is `Accepted`.
- The only new endpoint is `GET /api/v1/permission-grants/audit`.
- No HTTP grant or revoke mutation was added.
- No Web Shell audit UI was added.
- No top-level `plugins` imports were added.
- No `plugins/__init__.py` was created.
- No HTTP route imports `branespace.app`, `branespace.data_layer`, `branespace.kernel.services`, or top-level `plugins`.
- Missing DB audit requests do not create the home or database.
- Audit reads do not append events.
- `plugin_source_root` is ignored and not reflected.

- [ ] **Step 4: Final implementation commit if needed**

If Tasks 1-4 were committed separately and Task 5 only verifies, do not create an empty commit. If verification required fixes, commit them:

```sh
git add -A
git commit -m "Add permission audit HTTP read boundary"
```

---

## Completion Report

Report:
- Branch name and latest commit hash.
- Full verification command results.
- Whether the `httpx2/_models.py` warning appeared.
- Confirmation that worktree is clean.
- A concise summary of the endpoint and preserved non-goals.
