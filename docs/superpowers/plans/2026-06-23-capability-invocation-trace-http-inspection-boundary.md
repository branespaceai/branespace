# Capability Invocation Trace HTTP Inspection Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-037's read-only HTTP endpoint for typed capability invocation trace inspection.

**Architecture:** Reuse the ADR-036 transport-neutral app-service query from `branespace/app/services/capability_invocation_traces/queries.py`. Follow the existing HTTP pattern: app/server reader adapter -> `surfaces/http` contract protocol -> response schemas -> route. The HTTP surface remains read-only and must not import app services, data-layer code, runtime loaders, or plugins directly.

**Tech Stack:** FastAPI route/query validation, Pydantic response schemas, Python dataclasses/protocols, existing app-service DTOs, SQLite-backed test fixtures, `unittest`, `ruff`.

---

## File Structure

- Create `branespace/surfaces/http/contracts/capability_invocation_traces.py`
  - Projection dataclasses and reader protocol for HTTP trace inspection.
- Create `branespace/app/server/capability_invocation_traces.py`
  - App/server adapter that calls `list_capability_invocation_traces`.
  - Converts app-service DTOs to HTTP contract projections.
- Create `branespace/surfaces/http/schemas/capability_invocation_traces.py`
  - Pydantic response models for valid traces, invalid traces, and list result.
- Create `branespace/surfaces/http/routes/capability_invocation_traces.py`
  - `GET /api/v1/capability-invocations/traces`.
  - Uses `HttpServices.capability_invocation_trace_reader`.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add optional `capability_invocation_trace_reader`.
- Modify `branespace/surfaces/http/application/asgi.py`
  - Include the new router.
- Modify `branespace/app/server/main.py`
  - Wire `AppCapabilityInvocationTraceReader(app_home=app_home)`.
- Create `tests/test_http_capability_invocation_traces.py`
  - HTTP behavior tests for valid traces, missing DB, invalid/malformed traces, validation, and inert read behavior.
- Modify `tests/test_architecture.py`
  - Keep `surfaces/http` import boundaries and public output redaction guards covering new HTTP files.
- Modify this plan file as tasks are completed.

---

## Task 1: HTTP Contract Projections And App/Server Adapter

**Files:**
- Create: `branespace/surfaces/http/contracts/capability_invocation_traces.py`
- Create: `branespace/app/server/capability_invocation_traces.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Test: `tests/test_http_capability_invocation_traces.py`

- [ ] **Step 1: Write adapter projection tests first**

Create `tests/test_http_capability_invocation_traces.py` with the imports and adapter test below:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.capability_invocation_traces import (
    AppCapabilityInvocationTraceReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
```

Add constants and a helper:

```python
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"
PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"


def append_trace_event(app_home: Path, *, payload_overrides: dict[str, object] | None = None):
    payload = dict(
        capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            requested_provider_id=None,
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            selected_capability_name=CAPABILITY_NAME,
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )
    )
    if payload_overrides is not None:
        payload.update(payload_overrides)
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=CALLER_PLUGIN_ID,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=payload,
        )
```

Add the first test:

```python
class HttpCapabilityInvocationTraceSurfaceTests(unittest.TestCase):
    def test_app_server_reader_projects_trace_query_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_trace_event(app_home)

            result = AppCapabilityInvocationTraceReader(app_home=app_home).list_traces(
                after_sequence=0,
                limit=50,
            )

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.database_error, None)
        self.assertEqual(result.after_sequence, 0)
        self.assertEqual(result.limit, 50)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.invalid_trace_count, 0)
        self.assertEqual(result.invalid_traces, ())
        self.assertEqual(len(result.traces), 1)
        trace = result.traces[0]
        self.assertEqual(trace.sequence, event.sequence)
        self.assertEqual(trace.event_id, event.id)
        self.assertEqual(trace.actor_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
        self.assertEqual(trace.schema_version, 1)
        self.assertEqual(trace.invocation_id, "invocation-1")
        self.assertEqual(trace.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(trace.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(trace.capability_name, CAPABILITY_NAME)
        self.assertEqual(trace.selected_provider_id, PROVIDER_ID)
        self.assertEqual(trace.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(trace.payload_persisted, False)
        self.assertEqual(trace.response_data_persisted, False)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_traces
```

Expected failure: `branespace.app.server.capability_invocation_traces` is not importable.

- [ ] **Step 2: Add HTTP contract projection dataclasses**

Create `branespace/surfaces/http/contracts/capability_invocation_traces.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CapabilityInvocationTraceProjection:
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    schema_version: int
    invocation_id: str | None
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str
    invocation_reason: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool
    response_data_persisted: bool


@dataclass(frozen=True)
class InvalidCapabilityInvocationTraceProjection:
    sequence: int
    event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class CapabilityInvocationTraceListProjection:
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceProjection, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceProjection, ...]


class CapabilityInvocationTraceReader(Protocol):
    def list_traces(
        self,
        *,
        after_sequence: int,
        limit: int,
    ) -> CapabilityInvocationTraceListProjection: ...
```

Do not include raw payload fields, raw JSON fields, response data fields, handler fields, module fields, source path fields, or tracebacks.

- [ ] **Step 3: Add app/server adapter**

Create `branespace/app/server/capability_invocation_traces.py`:

```python
from __future__ import annotations

from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
    list_capability_invocation_traces,
)
from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class AppCapabilityInvocationTraceReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_traces(
        self,
        *,
        after_sequence: int,
        limit: int,
    ) -> CapabilityInvocationTraceListProjection:
        return capability_invocation_trace_list_projection_from_result(
            list_capability_invocation_traces(
                home=self._app_home,
                after_sequence=after_sequence,
                limit=limit,
            )
        )


def capability_invocation_trace_list_projection_from_result(
    result: CapabilityInvocationTraceListResult,
) -> CapabilityInvocationTraceListProjection:
    return CapabilityInvocationTraceListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        returned_count=result.returned_count,
        invalid_trace_count=result.invalid_trace_count,
        traces=tuple(
            capability_invocation_trace_projection_from_entry(trace)
            for trace in result.traces
        ),
        invalid_traces=tuple(
            invalid_capability_invocation_trace_projection_from_entry(invalid_trace)
            for invalid_trace in result.invalid_traces
        ),
    )
```

Add the projection helpers in the same file:

```python
def capability_invocation_trace_projection_from_entry(
    entry: CapabilityInvocationTraceEntry,
) -> CapabilityInvocationTraceProjection:
    return CapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        schema_version=entry.schema_version,
        invocation_id=entry.invocation_id,
        command_name=entry.command_name,
        command_origin=entry.command_origin,
        caller_plugin_id=entry.caller_plugin_id,
        capability_name=entry.capability_name,
        requested_provider_id=entry.requested_provider_id,
        selected_provider_id=entry.selected_provider_id,
        selected_provider_plugin_id=entry.selected_provider_plugin_id,
        selected_capability_name=entry.selected_capability_name,
        selected_risk_class=entry.selected_risk_class,
        invocation_state=entry.invocation_state,
        invocation_reason=entry.invocation_reason,
        provider_error_type=entry.provider_error_type,
        provider_error_reason=entry.provider_error_reason,
        response_error=entry.response_error,
        payload_persisted=entry.payload_persisted,
        response_data_persisted=entry.response_data_persisted,
    )


def invalid_capability_invocation_trace_projection_from_entry(
    entry: InvalidCapabilityInvocationTraceEntry,
) -> InvalidCapabilityInvocationTraceProjection:
    return InvalidCapabilityInvocationTraceProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        error=entry.error,
    )
```

- [ ] **Step 4: Add the service protocol field**

Modify `branespace/surfaces/http/contracts/services.py`:

```python
from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceReader,
)
```

Add to `HttpServices`:

```python
    capability_invocation_trace_reader: CapabilityInvocationTraceReader | None = None
```

Place it near `capability_catalog_reader`.

- [ ] **Step 5: Run the adapter test**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_traces
```

Expected result: the adapter test passes.

- [ ] **Step 6: Commit Task 1**

```bash
git add branespace/surfaces/http/contracts/capability_invocation_traces.py \
  branespace/app/server/capability_invocation_traces.py \
  branespace/surfaces/http/contracts/services.py \
  tests/test_http_capability_invocation_traces.py
git commit -m "Add HTTP trace inspection reader contract"
```

---

## Task 2: HTTP Schemas, Route, ASGI Wiring, And Server Wiring

**Files:**
- Create: `branespace/surfaces/http/schemas/capability_invocation_traces.py`
- Create: `branespace/surfaces/http/routes/capability_invocation_traces.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Modify: `branespace/app/server/main.py`
- Test: `tests/test_http_capability_invocation_traces.py`

- [ ] **Step 1: Add end-to-end HTTP route tests first**

Append to `HttpCapabilityInvocationTraceSurfaceTests`:

```python
    def test_trace_endpoint_returns_typed_trace_response(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_trace_event(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces"
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.json(),
                {
                    "app_home": str(app_home),
                    "database_error": None,
                    "after_sequence": 0,
                    "limit": 50,
                    "returned_count": 1,
                    "invalid_trace_count": 0,
                    "traces": [
                        {
                            "sequence": event.sequence,
                            "event_id": event.id,
                            "actor_id": CALLER_PLUGIN_ID,
                            "source": CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                            "created_at": event.created_at,
                            "schema_version": 1,
                            "invocation_id": "invocation-1",
                            "command_name": "kernel.capability_invocations.invoke",
                            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                            "caller_plugin_id": CALLER_PLUGIN_ID,
                            "capability_name": CAPABILITY_NAME,
                            "requested_provider_id": None,
                            "selected_provider_id": PROVIDER_ID,
                            "selected_provider_plugin_id": PROVIDER_PLUGIN_ID,
                            "selected_capability_name": CAPABILITY_NAME,
                            "selected_risk_class": "low",
                            "invocation_state": "succeeded",
                            "invocation_reason": "provider handler returned a JSON object.",
                            "provider_error_type": None,
                            "provider_error_reason": None,
                            "response_error": None,
                            "payload_persisted": False,
                            "response_data_persisted": False,
                        }
                    ],
                    "invalid_traces": [],
                },
            )
```

Add missing database and query validation tests:

```python
    def test_trace_endpoint_reports_missing_database_without_creating_it(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces"
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["database_error"], "database does not exist.")
            self.assertEqual(response.json()["returned_count"], 0)
            self.assertEqual(response.json()["invalid_trace_count"], 0)
            self.assertEqual(response.json()["traces"], [])
            self.assertEqual(response.json()["invalid_traces"], [])
            self.assertFalse(database_path(app_home).exists())
            self.assertFalse(app_home.exists())

    def test_trace_endpoint_rejects_invalid_pagination_parameters(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            client = TestClient(create_server_app(app_home=app_home))

            self.assertEqual(
                client.get(
                    "/api/v1/capability-invocations/traces",
                    params={"after_sequence": -1},
                ).status_code,
                422,
            )
            self.assertEqual(
                client.get(
                    "/api/v1/capability-invocations/traces",
                    params={"limit": 0},
                ).status_code,
                422,
            )
            self.assertEqual(
                client.get(
                    "/api/v1/capability-invocations/traces",
                    params={"limit": 101},
                ).status_code,
                422,
            )
```

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_traces
```

Expected failure: route returns `404`.

- [ ] **Step 2: Add HTTP response schemas**

Create `branespace/surfaces/http/schemas/capability_invocation_traces.py`:

```python
from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.capability_invocation_traces import (
    CapabilityInvocationTraceListProjection,
    CapabilityInvocationTraceProjection,
    InvalidCapabilityInvocationTraceProjection,
)


class CapabilityInvocationTraceResponse(BaseModel):
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    schema_version: int
    invocation_id: str | None
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str
    invocation_reason: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool
    response_data_persisted: bool

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationTraceProjection,
    ) -> CapabilityInvocationTraceResponse:
        return cls(**projection.__dict__)
```

Add invalid and list responses:

```python
class InvalidCapabilityInvocationTraceResponse(BaseModel):
    sequence: int
    event_id: str
    created_at: str
    error: str

    @classmethod
    def from_projection(
        cls,
        projection: InvalidCapabilityInvocationTraceProjection,
    ) -> InvalidCapabilityInvocationTraceResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            created_at=projection.created_at,
            error=projection.error,
        )


class CapabilityInvocationTraceListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceResponse, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationTraceListProjection,
    ) -> CapabilityInvocationTraceListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            returned_count=projection.returned_count,
            invalid_trace_count=projection.invalid_trace_count,
            traces=tuple(
                CapabilityInvocationTraceResponse.from_projection(trace)
                for trace in projection.traces
            ),
            invalid_traces=tuple(
                InvalidCapabilityInvocationTraceResponse.from_projection(invalid_trace)
                for invalid_trace in projection.invalid_traces
            ),
        )
```

Do not add payload fields or response data fields.

- [ ] **Step 3: Add route**

Create `branespace/surfaces/http/routes/capability_invocation_traces.py`:

```python
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_traces import (
    CapabilityInvocationTraceListResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/traces",
    response_model=CapabilityInvocationTraceListResponse,
)
def get_capability_invocation_traces(
    services: Annotated[HttpServices, Depends(get_http_services)],
    after_sequence: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> CapabilityInvocationTraceListResponse:
    reader = services.capability_invocation_trace_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation trace service was not configured.",
        )
    return CapabilityInvocationTraceListResponse.from_projection(
        reader.list_traces(after_sequence=after_sequence, limit=limit)
    )
```

- [ ] **Step 4: Include route in ASGI app**

Modify `branespace/surfaces/http/application/asgi.py`.

Add import:

```python
from branespace.surfaces.http.routes.capability_invocation_traces import (
    router as capability_invocation_traces_router,
)
```

Include it near capabilities/events:

```python
    app.include_router(capability_invocation_traces_router)
```

- [ ] **Step 5: Wire app/server reader**

Modify `branespace/app/server/main.py`.

Add import:

```python
from branespace.app.server.capability_invocation_traces import (
    AppCapabilityInvocationTraceReader,
)
```

Add service field:

```python
        capability_invocation_trace_reader=AppCapabilityInvocationTraceReader(
            app_home=app_home,
        ),
```

Place it near `capability_catalog_reader`.

- [ ] **Step 6: Run HTTP tests**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_traces
```

Expected result: adapter and route tests pass.

- [ ] **Step 7: Commit Task 2**

```bash
git add branespace/surfaces/http/schemas/capability_invocation_traces.py \
  branespace/surfaces/http/routes/capability_invocation_traces.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_capability_invocation_traces.py
git commit -m "Add capability invocation trace HTTP route"
```

---

## Task 3: Invalid Trace Diagnostics And Inert HTTP Behavior

**Files:**
- Modify: `tests/test_http_capability_invocation_traces.py`

- [ ] **Step 1: Add invalid trace payload HTTP test**

Append:

```python
    def test_trace_endpoint_reports_invalid_trace_payload_without_raw_payload(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_trace_event(
                app_home,
                payload_overrides={"raw_secret": "never-print-this"},
            )

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces"
            )

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["invalid_trace_count"], 1)
        self.assertEqual(body["traces"], [])
        self.assertEqual(
            body["invalid_traces"],
            [
                {
                    "sequence": event.sequence,
                    "event_id": event.id,
                    "created_at": event.created_at,
                    "error": "trace payload fields do not match schema.",
                }
            ],
        )
        self.assertNotIn("never-print-this", repr(body))
        self.assertNotIn("raw_secret", repr(body))
```

This intentionally adds an extra trace payload field through the helper. It must be reported as an invalid trace, not as a route failure.

- [ ] **Step 2: Add malformed row HTTP test**

Add a direct SQLite insert helper:

```python
def insert_malformed_trace_row(app_home: Path) -> tuple[int, str, str]:
    event_id = "malformed-trace-row"
    raw_payload_json = '{"token":"never-print-this"}'
    with closing(connect_database(database_path(app_home))) as connection:
        connection.execute(
            """
            INSERT INTO events (id, event_type, actor_id, source, payload_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                event_id,
                CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                CALLER_PLUGIN_ID,
                CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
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
    return row["sequence"], row["id"], row["created_at"]
```

Append the test:

```python
    def test_trace_endpoint_reports_malformed_trace_row_without_raw_payload(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            sequence, event_id, created_at = insert_malformed_trace_row(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces"
            )

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["returned_count"], 1)
        self.assertEqual(body["invalid_trace_count"], 1)
        self.assertEqual(body["traces"], [])
        self.assertEqual(body["invalid_traces"][0]["sequence"], sequence)
        self.assertEqual(body["invalid_traces"][0]["event_id"], event_id)
        self.assertEqual(body["invalid_traces"][0]["created_at"], created_at)
        self.assertIn("payload must not contain raw secret values", body["invalid_traces"][0]["error"])
        self.assertNotIn("never-print-this", repr(body))
        self.assertNotIn("token", repr(body))
        self.assertNotIn("Traceback", repr(body))
```

- [ ] **Step 3: Add inert read test**

Add a helper to read event ids:

```python
def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())
```

Append:

```python
    def test_trace_endpoint_does_not_append_events(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            append_trace_event(app_home)
            before_event_ids = event_ids(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces"
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(event_ids(app_home), before_event_ids)
```

- [ ] **Step 4: Add unknown query parameter test**

FastAPI ignores unknown query parameters by default. Prove ignored parameters do not add behavior and do not break the read:

```python
    def test_trace_endpoint_ignores_plugin_source_root_query_parameter(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)
            event = append_trace_event(app_home)

            response = TestClient(create_server_app(app_home=app_home)).get(
                "/api/v1/capability-invocations/traces",
                params={"plugin_source_root": "plugins"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["returned_count"], 1)
        self.assertEqual(response.json()["traces"][0]["sequence"], event.sequence)
        self.assertNotIn("plugin_source_root", repr(response.json()))
```

- [ ] **Step 5: Run HTTP tests**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_traces
```

Expected result: all HTTP trace tests pass.

- [ ] **Step 6: Commit Task 3**

```bash
git add tests/test_http_capability_invocation_traces.py
git commit -m "Cover trace HTTP invalid diagnostics"
```

---

## Task 4: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add architecture expectations for new HTTP files**

Extend existing architecture tests only if needed after inspecting them.

The required invariants:

- `branespace/surfaces/http/routes/capability_invocation_traces.py` must not import `branespace.app`, `branespace.data_layer`, or plugins.
- `branespace/surfaces/http/schemas/capability_invocation_traces.py` must not expose raw payload/response/callable/module/source/traceback fields.
- `branespace/app/server/capability_invocation_traces.py` is allowed to import the app-service query and HTTP contract projections because `app/server` is the composition root.
- `HttpServices` may reference the new reader protocol.

If a public output guard already scans all HTTP schema files, add only the missing forbidden tokens:

```python
forbidden_trace_http_output_tokens = {
    "payload_json",
    "response_data_json",
    "handler",
    "handler_name",
    "module_name",
    "source_path",
    "traceback",
}
```

Apply it to:

```text
branespace/surfaces/http/schemas/capability_invocation_traces.py
branespace/surfaces/http/routes/capability_invocation_traces.py
```

- [ ] **Step 2: Add route import boundary regression if missing**

If there is no explicit helper that scans `surfaces/http`, add or extend one so this fails:

```python
from branespace.app.services.capability_invocation_traces import list_capability_invocation_traces
```

inside a `surfaces/http/routes/...` file.

The HTTP route must depend on `HttpServices`, not app services directly.

- [ ] **Step 3: Run architecture tests**

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected result: architecture tests pass.

- [ ] **Step 4: Commit Task 4**

```bash
git add tests/test_architecture.py
git commit -m "Guard capability trace HTTP boundaries"
```

If no changes were needed, do not create an empty commit; record this in the implementation report instead.

---

## Task 5: Final Verification

**Files:**
- All files changed in Tasks 1-4.

- [ ] **Step 1: Run focused tests**

```bash
.venv/bin/python -m unittest \
  tests.test_http_capability_invocation_traces \
  tests.test_capability_invocation_traces \
  tests.test_events \
  tests.test_architecture
```

- [ ] **Step 2: Run full verification**

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

- [ ] **Step 3: Inspect final diff**

```bash
git diff --stat
git diff -- branespace/surfaces/http/contracts/capability_invocation_traces.py
git diff -- branespace/surfaces/http/schemas/capability_invocation_traces.py
git diff -- branespace/surfaces/http/routes/capability_invocation_traces.py
git diff -- branespace/app/server/capability_invocation_traces.py
git diff -- branespace/surfaces/http/contracts/services.py
git diff -- branespace/surfaces/http/application/asgi.py
git diff -- branespace/app/server/main.py
git diff -- tests/test_http_capability_invocation_traces.py
git diff -- tests/test_architecture.py
```

Review specifically for:

- no HTTP mutation;
- no provider invocation;
- no runtime loading added by the route;
- no event append from the route/query;
- no migrations;
- no projection tables;
- no raw payload or response data fields in HTTP schemas;
- no `--plugin-source-root` equivalent behavior;
- `surfaces/http` does not import app/data-layer/plugin code directly.

- [ ] **Step 4: Commit final verification cleanup if needed**

If verification required code or test cleanup, commit it:

```bash
git add -A
git commit -m "Complete capability trace HTTP inspection verification"
```

If no cleanup was needed, do not create an empty commit.

---

## Completion Criteria

- `GET /api/v1/capability-invocations/traces` exists.
- The route returns typed ADR-036 trace inspection data.
- Missing or unreadable DBs are `200 OK` inspection diagnostics.
- Invalid and malformed trace rows are `200 OK` invalid diagnostics.
- The endpoint validates pagination parameters.
- The endpoint does not accept or use plugin source roots.
- The endpoint does not invoke providers, load runtime modules, append events, mutate state, create jobs/runs/moves, add migrations, add projection tables, or add frontend behavior.
- HTTP schemas expose no raw payload, provider response data, handler/module/source/traceback details, or secrets.
- Focused and full verification commands pass.
