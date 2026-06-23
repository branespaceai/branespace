# Capability Invocation Preflight HTTP Inspection Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-038's read-only HTTP endpoint for typed capability invocation preflight inspection.

**Architecture:** Reuse the existing transport-neutral `inspect_capability_invocation_preflight` app-service query. Follow the established HTTP pattern: app/server reader adapter -> `surfaces/http` contract protocol -> response schemas -> route. The HTTP route remains read-only and inspects the trusted local CLI subject origin supplied by app/server composition.

**Tech Stack:** FastAPI route/query validation, Pydantic response schemas, Python dataclasses/protocols, existing app-service DTOs, SQLite-backed test fixtures, `unittest`, `ruff`.

---

## File Structure

- Modify `docs/adr/ADR-038-capability-invocation-preflight-http-inspection-boundary.md`
  - Mark status `Accepted`.
- Create `branespace/surfaces/http/contracts/capability_invocation_preflights.py`
  - Projection dataclasses and reader protocol for HTTP preflight inspection.
- Create `branespace/app/server/capability_invocation_preflights.py`
  - App/server adapter that calls `inspect_capability_invocation_preflight`.
  - Supplies `LOCAL_CLI_COMMAND_ORIGIN`.
  - Converts app-service DTOs to HTTP contract projections.
- Create `branespace/surfaces/http/schemas/capability_invocation_preflights.py`
  - Pydantic response models for provider diagnostics and preflight result.
- Create `branespace/surfaces/http/routes/capability_invocation_preflights.py`
  - `GET /api/v1/capability-invocations/preflight`.
  - Uses `HttpServices.capability_invocation_preflight_reader`.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add optional `capability_invocation_preflight_reader`.
- Modify `branespace/surfaces/http/application/asgi.py`
  - Include the new router.
- Modify `branespace/app/server/main.py`
  - Wire `AppCapabilityInvocationPreflightReader`.
- Create `tests/test_http_capability_invocation_preflights.py`
  - HTTP behavior tests for ready/missing DB/validation/state/inert behavior.
- Modify `tests/test_architecture.py`
  - Guard HTTP preflight route and schemas against mutation paths and sensitive output.
- Modify this plan file as tasks are completed.

---

## Task 1: Accept ADR And Add HTTP Contract Projections And App/Server Adapter

**Files:**
- Modify: `docs/adr/ADR-038-capability-invocation-preflight-http-inspection-boundary.md`
- Create: `branespace/surfaces/http/contracts/capability_invocation_preflights.py`
- Create: `branespace/app/server/capability_invocation_preflights.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Test: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Write adapter projection tests first**

Create `tests/test_http_capability_invocation_preflights.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient  # noqa: F401

from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_capability_invocation_preflight import (
    LOW_HANDLERLESS_CALLER_PLUGIN_ID,
    LOW_HANDLERLESS_CAPABILITY_NAME,
    LOW_HANDLERLESS_PROVIDER_ID,
    LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
    RAISING_HANDLER_CALLER_PLUGIN_ID,
    RAISING_HANDLER_CAPABILITY_NAME,
    RAISING_HANDLER_PROVIDER_PLUGIN_ID,
    write_low_risk_handlerless_caller_fixture,
    write_low_risk_handlerless_provider_fixture,
    write_raising_handler_caller_fixture,
    write_raising_handler_provider_fixture,
)
from tests.test_capability_admission_inspection import (
    write_caller_fixture,
    write_provider_fixture,
)


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


class HttpCapabilityInvocationPreflightSurfaceTests(unittest.TestCase):
    def test_app_server_reader_projects_ready_preflight_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = AppCapabilityInvocationPreflightReader(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            ).inspect_preflight(
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
            )

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertTrue(result.command_allowed)
        self.assertEqual(result.command_reason, "command origin allowed.")
        self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, CAPABILITY_NAME)
        self.assertIsNone(result.requested_provider_id)
        self.assertEqual(result.preflight_state, "ready")
        self.assertEqual(result.preflight_reason, LOW_RISK_REASON)
        self.assertEqual(result.admission_state, "admitted")
        self.assertEqual(result.route_state, "selected")
        self.assertEqual(result.selected_provider_id, PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "low")
        self.assertTrue(result.permission_allowed)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)
        self.assertEqual(result.provider_handler_count, 1)
        self.assertTrue(result.selected_provider_handler_registered)
        self.assertTrue(result.handler_ready)
        self.assertEqual(len(result.providers), 1)
        provider = result.providers[0]
        self.assertEqual(provider.provider_id, PROVIDER_ID)
        self.assertEqual(provider.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(provider.capability_name, CAPABILITY_NAME)
        self.assertEqual(provider.risk_class, "low")
        self.assertTrue(provider.handler_registered)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
```

Expected failure: `branespace.app.server.capability_invocation_preflights` is not importable.

- [ ] **Step 2: Mark ADR-038 accepted**

In `docs/adr/ADR-038-capability-invocation-preflight-http-inspection-boundary.md`, ensure:

```markdown
## Status

Accepted
```

- [ ] **Step 3: Add HTTP contract projection dataclasses**

Create `branespace/surfaces/http/contracts/capability_invocation_preflights.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CapabilityInvocationPreflightProviderProjection:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool


@dataclass(frozen=True)
class CapabilityInvocationPreflightProjection:
    app_home: str | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    provider_handler_count: int
    selected_provider_handler_registered: bool | None
    handler_ready: bool | None
    providers: tuple[CapabilityInvocationPreflightProviderProjection, ...]


class CapabilityInvocationPreflightReader(Protocol):
    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection: ...
```

Do not include handler callables, handler ids, module names, source paths, tracebacks, payloads, response data, permission grant rows, or event payloads.

- [ ] **Step 4: Add app/server adapter**

Create `branespace/app/server/capability_invocation_preflights.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    CapabilityInvocationPreflightProviderResult,
    inspect_capability_invocation_preflight,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
)


class AppCapabilityInvocationPreflightReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def inspect_preflight(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None = None,
    ) -> CapabilityInvocationPreflightProjection:
        return capability_invocation_preflight_projection_from_result(
            inspect_capability_invocation_preflight(
                home=self._app_home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Add projection helpers in the same file:

```python
def capability_invocation_preflight_projection_from_result(
    result: CapabilityInvocationPreflightInspectionResult,
) -> CapabilityInvocationPreflightProjection:
    return CapabilityInvocationPreflightProjection(
        app_home=str(result.app_home) if result.app_home is not None else None,
        command_name=result.command_name,
        command_origin=result.command_origin,
        command_allowed=result.command_allowed,
        command_reason=result.command_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        preflight_state=result.preflight_state,
        preflight_reason=result.preflight_reason,
        admission_state=result.admission_state,
        admission_reason=result.admission_reason,
        database_error=result.database_error,
        grant_read_error=result.grant_read_error,
        runtime_lifecycle_error=result.runtime_lifecycle_error,
        runtime_activation_error=result.runtime_activation_error,
        runtime_failed_import_count=result.runtime_failed_import_count,
        runtime_failed_entrypoint_count=result.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            result.runtime_failed_provider_validation_count
        ),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        route_state=result.route_state,
        route_reason=result.route_reason,
        provider_count=result.provider_count,
        provider_omitted_count=result.provider_omitted_count,
        selected_provider_id=result.selected_provider_id,
        selected_provider_plugin_id=result.selected_provider_plugin_id,
        selected_capability_name=result.selected_capability_name,
        selected_risk_class=result.selected_risk_class,
        permission_allowed=result.permission_allowed,
        permission_reason=result.permission_reason,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
        provider_handler_count=result.provider_handler_count,
        selected_provider_handler_registered=(
            result.selected_provider_handler_registered
        ),
        handler_ready=result.handler_ready,
        providers=tuple(
            capability_invocation_preflight_provider_projection(provider)
            for provider in result.providers
        ),
    )


def capability_invocation_preflight_provider_projection(
    provider: CapabilityInvocationPreflightProviderResult,
) -> CapabilityInvocationPreflightProviderProjection:
    return CapabilityInvocationPreflightProviderProjection(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.handler_registered,
    )
```

- [ ] **Step 5: Add service protocol field**

Modify `branespace/surfaces/http/contracts/services.py`:

```python
from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightReader,
)
```

Add to `HttpServices` near the trace reader:

```python
    capability_invocation_preflight_reader: CapabilityInvocationPreflightReader | None = None
```

- [ ] **Step 6: Run adapter tests**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
```

Expected result: the adapter test passes.

- [ ] **Step 7: Commit Task 1**

```bash
git add docs/adr/ADR-038-capability-invocation-preflight-http-inspection-boundary.md \
  branespace/surfaces/http/contracts/capability_invocation_preflights.py \
  branespace/app/server/capability_invocation_preflights.py \
  branespace/surfaces/http/contracts/services.py \
  tests/test_http_capability_invocation_preflights.py
git commit -m "Add HTTP preflight inspection reader contract"
```

---

## Task 2: HTTP Schemas, Route, ASGI Wiring, And Server Wiring

**Files:**
- Create: `branespace/surfaces/http/schemas/capability_invocation_preflights.py`
- Create: `branespace/surfaces/http/routes/capability_invocation_preflights.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Modify: `branespace/app/server/main.py`
- Test: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Add route tests first**

Append to `HttpCapabilityInvocationPreflightSurfaceTests`:

```python
    def test_preflight_endpoint_returns_ready_preflight_response(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "app_home": str(app_home),
                "command_name": "kernel.capability_invocations.invoke",
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "command_allowed": True,
                "command_reason": "command origin allowed.",
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "requested_provider_id": None,
                "preflight_state": "ready",
                "preflight_reason": LOW_RISK_REASON,
                "admission_state": "admitted",
                "admission_reason": LOW_RISK_REASON,
                "database_error": None,
                "grant_read_error": None,
                "runtime_lifecycle_error": None,
                "runtime_activation_error": None,
                "runtime_failed_import_count": 0,
                "runtime_failed_entrypoint_count": 0,
                "runtime_failed_provider_validation_count": 0,
                "source_error_count": 0,
                "source_conflict_count": 0,
                "route_state": "selected",
                "route_reason": "exactly one provider matched capability.",
                "provider_count": 1,
                "provider_omitted_count": 0,
                "selected_provider_id": PROVIDER_ID,
                "selected_provider_plugin_id": PROVIDER_PLUGIN_ID,
                "selected_capability_name": CAPABILITY_NAME,
                "selected_risk_class": "low",
                "permission_allowed": True,
                "permission_reason": LOW_RISK_REASON,
                "caller_active": True,
                "caller_declares_capability": True,
                "provider_handler_count": 1,
                "selected_provider_handler_registered": True,
                "handler_ready": True,
                "providers": [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PROVIDER_PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                        "risk_class": "low",
                        "handler_registered": True,
                    }
                ],
            },
        )
```

Add missing database and validation tests:

```python
    def test_preflight_endpoint_reports_missing_database_without_creating_it(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["app_home"], str(app_home.resolve()))
            self.assertEqual(response.json()["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
            self.assertTrue(response.json()["command_allowed"])
            self.assertEqual(response.json()["preflight_state"], "unavailable")
            self.assertEqual(response.json()["admission_state"], "unavailable")
            self.assertEqual(response.json()["database_error"], "database missing")
            self.assertEqual(response.json()["providers"], [])
            self.assertFalse(database_path(app_home).exists())
            self.assertFalse(app_home.exists())

    def test_preflight_endpoint_rejects_invalid_identifier_parameters(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )

            invalid_requests = (
                {"caller_plugin_id": "", "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": " padded ", "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": ""},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": " padded "},
                {
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": "",
                },
                {
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": " padded ",
                },
            )
            for params in invalid_requests:
                with self.subTest(params=params):
                    response = client.get(
                        "/api/v1/capability-invocations/preflight",
                        params=params,
                    )
                    self.assertEqual(response.status_code, 422)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
```

Expected failure: route returns `404`.

- [ ] **Step 2: Add HTTP response schemas**

Create `branespace/surfaces/http/schemas/capability_invocation_preflights.py`:

```python
from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.capability_invocation_preflights import (
    CapabilityInvocationPreflightProjection,
    CapabilityInvocationPreflightProviderProjection,
)


class CapabilityInvocationPreflightProviderResponse(BaseModel):
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationPreflightProviderProjection,
    ) -> CapabilityInvocationPreflightProviderResponse:
        return cls(
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
            handler_registered=projection.handler_registered,
        )
```

Add the top-level response:

```python
class CapabilityInvocationPreflightResponse(BaseModel):
    app_home: str | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    provider_handler_count: int
    selected_provider_handler_registered: bool | None
    handler_ready: bool | None
    providers: tuple[CapabilityInvocationPreflightProviderResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: CapabilityInvocationPreflightProjection,
    ) -> CapabilityInvocationPreflightResponse:
        return cls(
            app_home=projection.app_home,
            command_name=projection.command_name,
            command_origin=projection.command_origin,
            command_allowed=projection.command_allowed,
            command_reason=projection.command_reason,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            requested_provider_id=projection.requested_provider_id,
            preflight_state=projection.preflight_state,
            preflight_reason=projection.preflight_reason,
            admission_state=projection.admission_state,
            admission_reason=projection.admission_reason,
            database_error=projection.database_error,
            grant_read_error=projection.grant_read_error,
            runtime_lifecycle_error=projection.runtime_lifecycle_error,
            runtime_activation_error=projection.runtime_activation_error,
            runtime_failed_import_count=projection.runtime_failed_import_count,
            runtime_failed_entrypoint_count=projection.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                projection.runtime_failed_provider_validation_count
            ),
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            route_state=projection.route_state,
            route_reason=projection.route_reason,
            provider_count=projection.provider_count,
            provider_omitted_count=projection.provider_omitted_count,
            selected_provider_id=projection.selected_provider_id,
            selected_provider_plugin_id=projection.selected_provider_plugin_id,
            selected_capability_name=projection.selected_capability_name,
            selected_risk_class=projection.selected_risk_class,
            permission_allowed=projection.permission_allowed,
            permission_reason=projection.permission_reason,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
            provider_handler_count=projection.provider_handler_count,
            selected_provider_handler_registered=(
                projection.selected_provider_handler_registered
            ),
            handler_ready=projection.handler_ready,
            providers=tuple(
                CapabilityInvocationPreflightProviderResponse.from_projection(provider)
                for provider in projection.providers
            ),
        )
```

Do not add payload, response data, handler callable, handler id, module, source path, traceback, permission grant row, or event payload fields.

- [ ] **Step 3: Add route**

Create `branespace/surfaces/http/routes/capability_invocation_preflights.py`:

```python
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_preflights import (
    CapabilityInvocationPreflightResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/preflight",
    response_model=CapabilityInvocationPreflightResponse,
)
def get_capability_invocation_preflight(
    services: Annotated[HttpServices, Depends(get_http_services)],
    caller_plugin_id: Annotated[str, Query(min_length=1)],
    capability_name: Annotated[str, Query(min_length=1)],
    provider_id: Annotated[str | None, Query(min_length=1)] = None,
) -> CapabilityInvocationPreflightResponse:
    reader = services.capability_invocation_preflight_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Capability invocation preflight service was not configured.",
        )
    return CapabilityInvocationPreflightResponse.from_projection(
        reader.inspect_preflight(
            caller_plugin_id=require_unpadded_query_string(
                "caller_plugin_id",
                caller_plugin_id,
            ),
            capability_name=require_unpadded_query_string(
                "capability_name",
                capability_name,
            ),
            provider_id=require_optional_unpadded_query_string(
                "provider_id",
                provider_id,
            ),
        )
    )
```

Add validation helpers in the same file:

```python
def require_unpadded_query_string(field_name: str, value: str) -> str:
    if value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def require_optional_unpadded_query_string(
    field_name: str,
    value: str | None,
) -> str | None:
    if value is None:
        return None
    return require_unpadded_query_string(field_name, value)
```

The route must not accept `command_origin`, `payload_json`, or `plugin_source_root`.

- [ ] **Step 4: Include route in ASGI app**

Modify `branespace/surfaces/http/application/asgi.py`.

Add import near the trace router:

```python
from branespace.surfaces.http.routes.capability_invocation_preflights import (
    router as capability_invocation_preflights_router,
)
```

Include it near capability routes:

```python
    app.include_router(capability_invocation_preflights_router)
```

- [ ] **Step 5: Wire app/server reader**

Modify `branespace/app/server/main.py`.

Add import:

```python
from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
)
```

Add service field near the trace reader:

```python
        capability_invocation_preflight_reader=AppCapabilityInvocationPreflightReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
```

- [ ] **Step 6: Run HTTP tests**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
```

Expected result: adapter and basic route tests pass.

- [ ] **Step 7: Commit Task 2**

```bash
git add branespace/surfaces/http/schemas/capability_invocation_preflights.py \
  branespace/surfaces/http/routes/capability_invocation_preflights.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_capability_invocation_preflights.py
git commit -m "Add capability invocation preflight HTTP route"
```

---

## Task 3: Preflight State Coverage And Inert HTTP Behavior

**Files:**
- Modify: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Add handler-missing state HTTP test**

Append:

```python
    def test_preflight_endpoint_reports_handler_missing(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_low_risk_handlerless_provider_fixture(plugin_source_root)
            write_low_risk_handlerless_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": LOW_HANDLERLESS_CALLER_PLUGIN_ID,
                    "capability_name": LOW_HANDLERLESS_CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(body["preflight_state"], "handler_missing")
        self.assertEqual(body["admission_state"], "admitted")
        self.assertEqual(body["selected_provider_id"], LOW_HANDLERLESS_PROVIDER_ID)
        self.assertFalse(body["handler_ready"])
        self.assertFalse(body["selected_provider_handler_registered"])
        self.assertEqual(body["provider_handler_count"], 0)
        self.assertEqual(body["providers"][0]["handler_registered"], False)
```

- [ ] **Step 2: Add not-routed and admission-denied state HTTP tests**

Append:

```python
    def test_preflight_endpoint_reports_not_routed_for_unknown_provider(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": HIGH_CALLER_PLUGIN_ID,
                    "capability_name": HIGH_CAPABILITY_NAME,
                    "provider_id": "ai.branespace.fixture.missing.default",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "not_routed")
        self.assertEqual(body["admission_state"], "not_routed")
        self.assertEqual(body["route_state"], "invalid_provider")
        self.assertIsNone(body["selected_provider_id"])
        self.assertIsNone(body["permission_allowed"])

    def test_preflight_endpoint_reports_admission_denied(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": HIGH_CALLER_PLUGIN_ID,
                    "capability_name": HIGH_CAPABILITY_NAME,
                    "provider_id": HIGH_PROVIDER_ID,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["preflight_reason"], HIGH_RISK_REASON)
        self.assertEqual(body["admission_state"], "denied")
        self.assertEqual(body["selected_provider_id"], HIGH_PROVIDER_ID)
        self.assertFalse(body["permission_allowed"])
        self.assertFalse(body["handler_ready"])
```

- [ ] **Step 3: Add unknown query parameter and no event append tests**

Append:

```python
    def test_preflight_endpoint_ignores_unsupported_query_parameters(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_event_ids = event_ids(app_home)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "command_origin": "local.http",
                    "payload_json": '{"probe": true}',
                    "plugin_source_root": "ignored",
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
            self.assertEqual(body["preflight_state"], "ready")
            self.assertNotIn("local.http", repr(body))
            self.assertNotIn("payload_json", repr(body))
            self.assertNotIn("probe", repr(body))
            self.assertNotIn("plugin_source_root", repr(body))
            self.assertEqual(event_ids(app_home), before_event_ids)
```

- [ ] **Step 4: Add handler non-invocation test**

Append:

```python
    def test_preflight_endpoint_does_not_invoke_provider_handler(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_raising_handler_provider_fixture(plugin_source_root)
            write_raising_handler_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                RAISING_HANDLER_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get(
                "/api/v1/capability-invocations/preflight",
                params={
                    "caller_plugin_id": RAISING_HANDLER_CALLER_PLUGIN_ID,
                    "capability_name": RAISING_HANDLER_CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["preflight_state"], "ready")
        self.assertTrue(response.json()["handler_ready"])
```

The raising handler fixture raises if invoked, so a passing request proves the route and app-service preflight inspect handler presence without calling it.

- [ ] **Step 5: Add runtime observation inertness test**

Append:

```python
    def test_preflight_endpoint_does_not_record_runtime_observations(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)
            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            with TestClient(app) as client:
                before_event_types = event_types(app_home)
                response = client.get(
                    "/api/v1/capability-invocations/preflight",
                    params={
                        "caller_plugin_id": CALLER_PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                    },
                )
                after_event_types = event_types(app_home)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(after_event_types, before_event_types)
        self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, after_event_types[len(before_event_types):])
```

This captures the event ledger after app startup so the assertion covers the endpoint call itself, not server lifespan startup.

- [ ] **Step 6: Run HTTP preflight tests**

```bash
.venv/bin/python -m unittest tests.test_http_capability_invocation_preflights
```

Expected result: all HTTP preflight tests pass.

- [ ] **Step 7: Commit Task 3**

```bash
git add tests/test_http_capability_invocation_preflights.py
git commit -m "Cover preflight HTTP state diagnostics"
```

---

## Task 4: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add route mutation boundary guard**

Extend `test_capability_invocation_trace_http_route_does_not_import_mutation_paths` into a route tuple, or add an adjacent test:

```python
    def test_capability_invocation_http_routes_do_not_import_mutation_paths(
        self,
    ) -> None:
        route_paths = (
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_traces.py",
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "routes"
            / "capability_invocation_preflights.py",
        )
        forbidden_import_roots = (
            "branespace.kernel.ports.events",
            "branespace.kernel.ports.permissions",
            "branespace.kernel.services.events",
            "branespace.kernel.services.permissions.grants",
            "branespace.kernel.services.runtime",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces.commands",
        )
        forbidden_symbols = (
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "grant_permission",
            "invoke_capability_provider",
            "prepare_capability_invocation_envelope",
            "record_plugin_runtime_observation",
        )
        offenders = []

        for route_path in route_paths:
            for reference in import_references(route_path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

If modifying the existing trace-specific test, preserve trace route coverage.

- [ ] **Step 2: Extend public output guard**

In `test_capability_invocation_public_outputs_do_not_expose_handler_callables`, add the preflight HTTP schema/route to the output path tuple and include preflight-specific forbidden tokens:

```python
        trace_public_output_paths = (
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces" / "dtos.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "capability_invocation_traces.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_traces.py",
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "schemas"
            / "capability_invocation_preflights.py",
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "routes"
            / "capability_invocation_preflights.py",
        )
```

Extend `forbidden_public_output_substring_tokens` with:

```python
            "handler_name",
            "handler_ref",
            "module_name",
            "source_path",
            "traceback",
            "payload_json",
            "response_data_json",
            "provider_handler_ids",
```

Keep `handler` exact-only, because `handler_registered` and `handler_ready` are allowed ADR-038 response fields.

- [ ] **Step 3: Add app-service preflight boundary guard if missing**

Add or extend a focused test so `branespace/app/services/capability_invocation_preflights` cannot import HTTP, mutation command paths, event appenders, or provider invocation:

```python
    def test_capability_invocation_preflights_do_not_import_invocation_or_mutation_paths(
        self,
    ) -> None:
        preflight_paths = tuple(
            sorted(
                (PACKAGE_ROOT / "app" / "services" / "capability_invocation_preflights").rglob(
                    "*.py"
                )
            )
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces.commands",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.data_layer.sqlite.events",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "SQLiteEventStore",
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "grant_permission",
            "invoke_capability_provider",
            "prepare_capability_invocation_envelope",
            "record_capability_invocation_trace",
            "record_plugin_runtime_observation",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
        )
        offenders = []

        for path in preflight_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

If an equivalent guard already exists, extend it rather than duplicating it.

- [ ] **Step 4: Run architecture tests**

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected result: architecture tests pass.

- [ ] **Step 5: Commit Task 4**

```bash
git add tests/test_architecture.py
git commit -m "Guard capability preflight HTTP boundaries"
```

If no changes were needed after inspection, do not create an empty commit; report that in the implementation notes.

---

## Task 5: Final Verification

**Files:**
- All files changed in Tasks 1-4.

- [ ] **Step 1: Run focused tests**

```bash
.venv/bin/python -m unittest \
  tests.test_http_capability_invocation_preflights \
  tests.test_capability_invocation_preflight \
  tests.test_http_capability_invocation_traces \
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
git diff -- docs/adr/ADR-038-capability-invocation-preflight-http-inspection-boundary.md
git diff -- branespace/surfaces/http/contracts/capability_invocation_preflights.py
git diff -- branespace/surfaces/http/schemas/capability_invocation_preflights.py
git diff -- branespace/surfaces/http/routes/capability_invocation_preflights.py
git diff -- branespace/app/server/capability_invocation_preflights.py
git diff -- branespace/surfaces/http/contracts/services.py
git diff -- branespace/surfaces/http/application/asgi.py
git diff -- branespace/app/server/main.py
git diff -- tests/test_http_capability_invocation_preflights.py
git diff -- tests/test_architecture.py
```

Review specifically for:

- ADR-038 status is `Accepted`;
- no HTTP mutation;
- no HTTP provider invocation;
- no request-envelope preparation from HTTP;
- no payload transport;
- no event append or trace append from the route;
- no migrations or projection tables;
- no jobs/runs/moves;
- no frontend work;
- no `command_origin`, `payload_json`, or `plugin_source_root` route parameters;
- response reports `command_origin: local.cli`;
- `surfaces/http` does not import app/data-layer/bootstrap/plugin/runtime loader code directly;
- HTTP schemas expose no handler callables, handler names, module names, source paths, tracebacks, payloads, response data, raw event payloads, grant rows, or secrets.

- [ ] **Step 4: Commit final verification cleanup if needed**

If verification required code or test cleanup, commit it:

```bash
git add -A
git commit -m "Complete capability preflight HTTP inspection verification"
```

If no cleanup was needed, do not create an empty commit.

---

## Completion Criteria

- ADR-038 is accepted.
- `GET /api/v1/capability-invocations/preflight` exists.
- The route returns typed ADR-030/ADR-032 preflight inspection data.
- App/server supplies `LOCAL_CLI_COMMAND_ORIGIN`; HTTP clients cannot override it.
- Missing databases are `200 OK` unavailable diagnostics and do not create home/database state.
- Invalid identifiers are rejected before deeper inspection.
- Unknown `command_origin`, `payload_json`, and `plugin_source_root` query parameters have no behavior.
- The endpoint does not invoke providers, prepare request envelopes, append events, mutate lifecycle/grants, deliver lifecycle signals, record runtime observations from the route, create jobs/runs/moves, add migrations, add projections, or add frontend behavior.
- HTTP schemas expose no raw payload, provider response data, handler callable/name/module/source/traceback details, grant rows, raw event payloads, or secrets.
- Focused and full verification commands pass.
