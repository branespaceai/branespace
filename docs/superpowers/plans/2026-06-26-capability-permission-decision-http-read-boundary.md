# Capability Permission Decision HTTP Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-050 and implement a read-only local HTTP endpoint that exposes the existing ADR-027 capability permission decision inspection result.

**Architecture:** Keep permission policy in the existing ADR-027 app-service query. Add only an app/server projection adapter plus HTTP contracts, schema, route, service wiring, and guard tests. Do not add permission mutation, Web Shell UI, provider routing, provider invocation, idempotency, envelopes, traces, or new plugin source controls.

**Tech Stack:** Python, FastAPI, Pydantic, SQLite-backed local test homes, `unittest`, ruff.

---

## File Structure

- Create `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`
  - Accepted ADR derived from the approved design spec.
- Create `tests/test_http_permission_decisions.py`
  - Focused HTTP/app-server tests for the ADR-050 endpoint and projection.
- Modify `branespace/app/server/permissions.py`
  - Add `AppPermissionDecisionReader` and DTO-to-HTTP projection mapping.
- Modify `branespace/app/server/main.py`
  - Wire the permission decision reader with configured server `plugin_source_roots`.
- Modify `branespace/surfaces/http/contracts/permissions.py`
  - Add framework-neutral `PermissionDecisionProjection` and `PermissionDecisionReader`.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add an optional `permission_decision_reader` service slot.
- Modify `branespace/surfaces/http/schemas/permissions.py`
  - Add `PermissionDecisionResponse`.
- Modify `branespace/surfaces/http/routes/permissions.py`
  - Add `GET /api/v1/permission-decisions/inspect`.
- Modify `tests/test_architecture.py`
  - Add route-method guards and Web Shell non-reference guard for ADR-050.

---

### Task 1: Add ADR-050

**Files:**
- Create: `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`
- Reference: `docs/superpowers/specs/2026-06-26-capability-permission-decision-http-read-boundary-design.md`
- Reference: `docs/adr/ADR-027-capability-permission-decision-inspection.md`
- Reference: `docs/adr/ADR-048-permission-audit-http-read-boundary.md`

- [ ] **Step 1: Write the ADR file**

Create `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md` with this content:

````markdown
# ADR-050: Capability Permission Decision HTTP Read Boundary

Date: 2026-06-26

## Status

Accepted

## Context

ADR-027 added a transport-neutral app-service query and CLI diagnostic for
capability permission decisions:

```text
Would this active caller currently be allowed to request this active capability?
```

That query composes runtime-loaded active provider descriptors, active caller
requirements, active durable permission grants, and `PermissionBroker` without
provider routing or provider invocation.

ADR-029 later added route-aware capability admission inspection. ADR-038 and
ADR-044 then exposed invocation preflight over HTTP, including command
admission, route selection, selected-provider permission admission, and handler
readiness. That preflight endpoint is intentionally invocation-shaped.

There is still no direct local HTTP read boundary for the smaller ADR-027
permission decision result. Local HTTP clients can inspect grants, grant audit
history, invocation traces, and invocation preflight, but cannot directly ask
for the conservative permission broker decision.

This ADR remains separate from:

- permission grant or revoke mutation;
- HTTP permission mutation;
- Web Shell permission decision UI;
- Web Shell grant or revoke controls;
- permission prompts;
- provider routing or invocation;
- command authority changes;
- idempotency;
- request envelopes;
- capability invocation traces;
- plugin source root controls;
- settings, secrets, sandboxing, marketplace trust, and cloud sync.

## Options Considered

### Option A: Keep Permission Decisions CLI/App-Only

Leave ADR-027 available only through the app service and CLI.

This keeps HTTP unchanged, but it makes a proven permission diagnostic less
available than adjacent read models that already have local HTTP boundaries.

### Option B: Add Read-Only HTTP Permission Decision Inspection

Add a typed local HTTP `GET` endpoint over the existing ADR-027 app-service
query.

This follows the established read-boundary pattern: the app-service query
remains transport-neutral, `app/server` adapts it to framework-neutral
projections, and `surfaces/http` owns schemas and inbound route binding.

### Option C: Use Invocation Preflight As The Permission Decision API

Tell local HTTP clients to call capability invocation preflight and read its
permission/admission fields.

This conflates separate boundaries. Invocation preflight includes command
admission, route selection, handler readiness, and invocation-specific states.
Permission decision inspection should stay a smaller ADR-027 diagnostic.

### Option D: Add Web Shell Permission Decision UI Now

Expose the permission decision result in the Web Shell together with HTTP.

This is premature. The current project cadence is transport-neutral query,
HTTP read boundary, then Web Shell read boundary. Browser presentation should
have a separate ADR after this HTTP contract exists.

## Decision

Use Option B.

Add a read-only endpoint:

```text
GET /api/v1/permission-decisions/inspect
```

Required query parameters:

- `caller_plugin_id`;
- `capability_name`.

The endpoint adapts the existing ADR-027 app-service query:

```python
inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult
```

The server composition root supplies configured plugin source roots. HTTP
requests must not accept or use `plugin_source_root`, `plugin_source_roots`,
`source_root`, or `source_roots` as source controls.

The endpoint does not accept `provider_id`. Permission decision inspection
uses ADR-027's conservative broker path, so multiple active providers still
deny as ambiguous. Route-aware selected-provider admission remains ADR-029,
and invocation preflight remains ADR-038/ADR-044.

## HTTP Semantics

The endpoint returns HTTP `200` for valid diagnostic results:

- allowed permission decision;
- denied permission decision;
- unavailable decision, such as a missing database or runtime diagnostic
  unavailability.

Invalid query parameters return HTTP `422`. Missing configured reader services
return HTTP `503`.

The endpoint does not require, verify, mint, echo, or persist command authority
tokens. It does not reserve idempotency keys.

Unexpected query parameters may be ignored by normal FastAPI query binding, but
they must not be reflected in the response or used to alter source roots,
routing, provider selection, grants, runtime loading behavior, or output shape.

## Response Shape

The response mirrors `PermissionDecisionInspectionResult` using the existing
HTTP snake_case style:

- `app_home`;
- `database_error`;
- `runtime_lifecycle_error`;
- `runtime_activation_error`;
- `runtime_failed_import_count`;
- `runtime_failed_entrypoint_count`;
- `runtime_failed_provider_validation_count`;
- `source_error_count`;
- `source_conflict_count`;
- `caller_plugin_id`;
- `capability_name`;
- `decision_available`;
- `allowed`;
- `reason`;
- `provider_status`;
- `provider_count`;
- `provider_id`;
- `provider_plugin_id`;
- `risk_class`;
- `caller_active`;
- `caller_declares_capability`.

The response must not include raw permission grant rows, raw event payloads,
provider request or response payloads, command authority tokens, idempotency
keys, request headers, plugin source roots, runtime module names, handler
names, tracebacks, or secret values.

## Runtime Behavior

The endpoint inherits ADR-027 runtime behavior. The app-service query may load
diagnostic runtime provider descriptors because active providers and caller
requirements are process-local runtime facts.

It must not:

- mount or start plugin runtime state;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke provider handlers;
- append events;
- persist active providers, active callers, or decisions.

## Security And Privacy

The endpoint is read-only but security-sensitive.

It must not grant permissions, revoke permissions, reactivate grants, append
events, reserve idempotency, create request envelopes, invoke provider
handlers, route providers, accept provider payloads, create jobs/runs/moves,
touch settings or secrets, or add Web Shell UI.

Local HTTP remains constrained. Any future HTTP permission mutation requires a
separate ADR.

## Consequences

Local HTTP clients get a direct typed diagnostic for the ADR-027 permission
decision boundary.

The system keeps permission decisions, route-aware admission, and invocation
preflight as separate boundaries.

Web Shell permission decision display remains future work and should be
designed separately.
````

- [ ] **Step 2: Verify the ADR file is visible**

Run:

```bash
rg -n "ADR-050|permission-decisions/inspect|Option B" docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md
```

Expected: matches for the ADR title, endpoint path, and selected option.

- [ ] **Step 3: Commit the ADR**

Run:

```bash
git add docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md
git commit -m "Add permission decision HTTP read boundary ADR"
```

Expected: commit succeeds with only the ADR file staged.

---

### Task 2: Add Failing HTTP Permission Decision Tests

**Files:**
- Create: `tests/test_http_permission_decisions.py`
- Read: `tests/test_permission_decision_inspection.py`
- Read: `tests/test_http_permission_grants.py`
- Read: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Create the failing test module**

Create `tests/test_http_permission_decisions.py` with this content:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.permissions import AppPermissionDecisionReader
from branespace.app.services.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_permission_decision_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    event_types,
    initialized_home,
    install_enable_activate_plugin,
)


class HttpPermissionDecisionSurfaceTests(unittest.TestCase):
    def test_app_server_permission_decision_reader_projects_query_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = AppPermissionDecisionReader(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            ).inspect_decision(
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
            )

        self.assertEqual(result.app_home, str(app_home))
        self.assertIsNone(result.database_error)
        self.assertIsNone(result.runtime_lifecycle_error)
        self.assertIsNone(result.runtime_activation_error)
        self.assertEqual(result.runtime_failed_import_count, 0)
        self.assertEqual(result.runtime_failed_entrypoint_count, 0)
        self.assertEqual(result.runtime_failed_provider_validation_count, 0)
        self.assertEqual(result.source_error_count, 0)
        self.assertEqual(result.source_conflict_count, 0)
        self.assertEqual(result.caller_plugin_id, CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, CAPABILITY_NAME)
        self.assertTrue(result.decision_available)
        self.assertTrue(result.allowed)
        self.assertEqual(result.reason, LOW_RISK_REASON)
        self.assertEqual(result.provider_status, "unambiguous")
        self.assertEqual(result.provider_count, 1)
        self.assertEqual(result.provider_id, PROVIDER_ID)
        self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
        self.assertEqual(result.risk_class, "low")
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)

    def test_permission_decision_endpoint_returns_allowed_low_risk_response(self) -> None:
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
                "/api/v1/permission-decisions/inspect",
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
                "database_error": None,
                "runtime_lifecycle_error": None,
                "runtime_activation_error": None,
                "runtime_failed_import_count": 0,
                "runtime_failed_entrypoint_count": 0,
                "runtime_failed_provider_validation_count": 0,
                "source_error_count": 0,
                "source_conflict_count": 0,
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "decision_available": True,
                "allowed": True,
                "reason": LOW_RISK_REASON,
                "provider_status": "unambiguous",
                "provider_count": 1,
                "provider_id": PROVIDER_ID,
                "provider_plugin_id": PROVIDER_PLUGIN_ID,
                "risk_class": "low",
                "caller_active": True,
                "caller_declares_capability": True,
            },
        )

    def test_permission_decision_endpoint_denies_high_risk_before_grant_then_allows_after_grant(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )
            params = {
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
            }

            denied = client.get("/api/v1/permission-decisions/inspect", params=params)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            allowed = client.get("/api/v1/permission-decisions/inspect", params=params)

        self.assertEqual(denied.status_code, 200)
        denied_body = denied.json()
        self.assertTrue(denied_body["decision_available"])
        self.assertFalse(denied_body["allowed"])
        self.assertEqual(denied_body["reason"], HIGH_RISK_REASON)
        self.assertEqual(denied_body["provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(denied_body["provider_plugin_id"], PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(denied_body["risk_class"], "high")

        self.assertEqual(allowed.status_code, 200)
        allowed_body = allowed.json()
        self.assertTrue(allowed_body["decision_available"])
        self.assertTrue(allowed_body["allowed"])
        self.assertEqual(allowed_body["reason"], GRANT_MATCHED_REASON)
        self.assertEqual(allowed_body["provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(allowed_body["risk_class"], "high")

    def test_permission_decision_endpoint_reports_missing_database_without_creating_it(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/permission-decisions/inspect",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["app_home"], str(app_home.resolve()))
            self.assertFalse(body["decision_available"])
            self.assertIsNone(body["allowed"])
            self.assertIsNone(body["reason"])
            self.assertEqual(body["database_error"], "database missing")
            self.assertEqual(body["provider_status"], "none")
            self.assertEqual(body["provider_count"], 0)
            self.assertIsNone(body["provider_id"])
            self.assertFalse(database_path(app_home).exists())
            self.assertFalse(app_home.exists())

    def test_permission_decision_endpoint_rejects_invalid_query_parameters(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            client = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )
            invalid_params = (
                {"capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": CALLER_PLUGIN_ID},
                {"caller_plugin_id": "", "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": " " + CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": ""},
                {"caller_plugin_id": CALLER_PLUGIN_ID, "capability_name": CAPABILITY_NAME + " "},
            )

            for params in invalid_params:
                with self.subTest(params=params):
                    self.assertEqual(
                        client.get(
                            "/api/v1/permission-decisions/inspect",
                            params=params,
                        ).status_code,
                        422,
                    )

    def test_permission_decision_endpoint_reports_missing_reader_service(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            app.state.services = replace(app.state.services, permission_decision_reader=None)

            response = TestClient(app, raise_server_exceptions=False).get(
                "/api/v1/permission-decisions/inspect",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": "Permission decision service was not configured."},
        )

    def test_permission_decision_endpoint_does_not_mutate_or_invoke_provider(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)
            before_event_ids = event_ids(app_home)
            before_idempotency_rows = command_idempotency_rows(app_home)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/permission-decisions/inspect",
                params={
                    "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                },
            )
            body = response.json()

            self.assertEqual(response.status_code, 200)
            self.assertFalse(body["allowed"])
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(event_ids(app_home), before_event_ids)
            self.assertEqual(command_idempotency_rows(app_home), before_idempotency_rows)
            self.assertNotIn('"permission_gate": "granted"', repr(body))

    def test_permission_decision_endpoint_does_not_trigger_runtime_observations(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                "/api/v1/permission-decisions/inspect",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))

    def test_permission_decision_endpoint_ignores_source_and_provider_query_parameters(
        self,
    ) -> None:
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
                "/api/v1/permission-decisions/inspect",
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": "ai.branespace.ignored.provider",
                    "plugin_source_root": "plugins",
                },
            )
            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(body["allowed"])
        self.assertEqual(body["provider_id"], PROVIDER_ID)
        self.assertNotIn("ai.branespace.ignored.provider", repr(body))
        self.assertNotIn("plugin_source_root", repr(body))
        self.assertNotIn("requested_provider_id", body)
        self.assertEqual(event_ids(app_home), before_event_ids)


def event_ids(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


def command_idempotency_rows(app_home: Path) -> tuple[dict[str, object], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        rows = connection.execute(
            """
            SELECT idempotency_key, state, selected_provider_id, invocation_id
            FROM command_idempotency
            ORDER BY created_at, idempotency_key
            """
        ).fetchall()
    return tuple(dict(row) for row in rows)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify they fail for the missing boundary**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_permission_decisions
```

Expected: fail during import or first test because `AppPermissionDecisionReader` and the HTTP route do not exist yet.

- [ ] **Step 3: Commit the failing tests**

Run:

```bash
git add tests/test_http_permission_decisions.py
git commit -m "Test permission decision HTTP read boundary"
```

Expected: commit succeeds with the new failing test module.

---

### Task 3: Implement The HTTP Read Boundary

**Files:**
- Modify: `branespace/surfaces/http/contracts/permissions.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/app/server/permissions.py`
- Modify: `branespace/app/server/main.py`
- Modify: `branespace/surfaces/http/schemas/permissions.py`
- Modify: `branespace/surfaces/http/routes/permissions.py`
- Test: `tests/test_http_permission_decisions.py`

- [ ] **Step 1: Add HTTP permission decision contracts**

In `branespace/surfaces/http/contracts/permissions.py`, add this dataclass after `PermissionGrantAuditListProjection` and before the protocols:

```python
@dataclass(frozen=True)
class PermissionDecisionProjection:
    app_home: str
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    caller_plugin_id: str
    capability_name: str
    decision_available: bool
    allowed: bool | None
    reason: str | None
    provider_status: str
    provider_count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None
    caller_active: bool
    caller_declares_capability: bool
```

Then add this protocol after `PermissionGrantAuditReader`:

```python
class PermissionDecisionReader(Protocol):
    def inspect_decision(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
    ) -> PermissionDecisionProjection: ...
```

- [ ] **Step 2: Add the service slot**

In `branespace/surfaces/http/contracts/services.py`, extend the permissions import:

```python
from branespace.surfaces.http.contracts.permissions import (
    PermissionDecisionReader,
    PermissionGrantAuditReader,
    PermissionGrantReader,
)
```

Then add this field to `HttpServices` near the existing permission readers:

```python
    permission_decision_reader: PermissionDecisionReader | None = None
```

- [ ] **Step 3: Add the app/server reader and projection mapping**

In `branespace/app/server/permissions.py`, extend the app-service import:

```python
from branespace.app.services.permissions import (
    InvalidPermissionGrantAuditEntry,
    PermissionDecisionInspectionResult,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    inspect_permission_decision,
    list_permission_grant_audit_entries,
    list_permission_grants,
)
```

Extend the HTTP contract import:

```python
from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionDecisionProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)
```

Add this reader after `AppPermissionGrantAuditReader`:

```python
class AppPermissionDecisionReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def inspect_decision(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
    ) -> PermissionDecisionProjection:
        return permission_decision_projection_from_result(
            inspect_permission_decision(
                home=self._app_home,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Add this mapper after `permission_grant_audit_list_projection_from_result`:

```python
def permission_decision_projection_from_result(
    result: PermissionDecisionInspectionResult,
) -> PermissionDecisionProjection:
    return PermissionDecisionProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        runtime_lifecycle_error=result.runtime_lifecycle_error,
        runtime_activation_error=result.runtime_activation_error,
        runtime_failed_import_count=result.runtime_failed_import_count,
        runtime_failed_entrypoint_count=result.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            result.runtime_failed_provider_validation_count
        ),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        decision_available=result.decision_available,
        allowed=result.allowed,
        reason=result.reason,
        provider_status=result.provider_status,
        provider_count=result.provider_count,
        provider_id=result.provider_id,
        provider_plugin_id=result.provider_plugin_id,
        risk_class=result.risk_class,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
    )
```

- [ ] **Step 4: Wire the reader in the server composition root**

In `branespace/app/server/main.py`, extend the permissions import:

```python
from branespace.app.server.permissions import (
    AppPermissionDecisionReader,
    AppPermissionGrantAuditReader,
    AppPermissionGrantReader,
)
```

Then add this argument to the `HttpServices(...)` construction near the existing permission readers:

```python
        permission_decision_reader=AppPermissionDecisionReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
```

- [ ] **Step 5: Add the Pydantic response schema**

In `branespace/surfaces/http/schemas/permissions.py`, extend the contract import:

```python
from branespace.surfaces.http.contracts.permissions import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionDecisionProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
)
```

Add this response class after `PermissionGrantAuditListResponse`:

```python
class PermissionDecisionResponse(BaseModel):
    app_home: str
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    caller_plugin_id: str
    capability_name: str
    decision_available: bool
    allowed: bool | None
    reason: str | None
    provider_status: str
    provider_count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None
    caller_active: bool
    caller_declares_capability: bool

    @classmethod
    def from_projection(
        cls,
        projection: PermissionDecisionProjection,
    ) -> PermissionDecisionResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            runtime_lifecycle_error=projection.runtime_lifecycle_error,
            runtime_activation_error=projection.runtime_activation_error,
            runtime_failed_import_count=projection.runtime_failed_import_count,
            runtime_failed_entrypoint_count=projection.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                projection.runtime_failed_provider_validation_count
            ),
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            decision_available=projection.decision_available,
            allowed=projection.allowed,
            reason=projection.reason,
            provider_status=projection.provider_status,
            provider_count=projection.provider_count,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            risk_class=projection.risk_class,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
        )
```

- [ ] **Step 6: Add the HTTP route**

In `branespace/surfaces/http/routes/permissions.py`, extend the schema import:

```python
from branespace.surfaces.http.schemas.permissions import (
    PermissionDecisionResponse,
    PermissionGrantAuditListResponse,
    PermissionGrantListResponse,
)
```

Add this route after `get_permission_grant_audit` and before helper functions:

```python
@router.get(
    "/permission-decisions/inspect",
    response_model=PermissionDecisionResponse,
)
def get_permission_decision(
    services: Annotated[HttpServices, Depends(get_http_services)],
    caller_plugin_id: Annotated[str, Query(min_length=1)],
    capability_name: Annotated[str, Query(min_length=1)],
) -> PermissionDecisionResponse:
    reader = services.permission_decision_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission decision service was not configured.",
        )
    return PermissionDecisionResponse.from_projection(
        reader.inspect_decision(
            caller_plugin_id=require_unpadded_query_string(
                "caller_plugin_id",
                caller_plugin_id,
            ),
            capability_name=require_unpadded_query_string(
                "capability_name",
                capability_name,
            ),
        )
    )
```

- [ ] **Step 7: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_permission_decisions
```

Expected: all tests in `tests.test_http_permission_decisions` pass.

- [ ] **Step 8: Commit the implementation**

Run:

```bash
git add branespace/app/server/permissions.py branespace/app/server/main.py branespace/surfaces/http/contracts/permissions.py branespace/surfaces/http/contracts/services.py branespace/surfaces/http/schemas/permissions.py branespace/surfaces/http/routes/permissions.py
git commit -m "Add permission decision HTTP read boundary"
```

Expected: commit succeeds with only implementation files staged.

---

### Task 4: Add Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_architecture.py`

- [ ] **Step 1: Generalize route method helpers for the new route**

At the top of `tests/test_architecture.py`, add this constant near `PERMISSION_GRANT_AUDIT_ROUTE`:

```python
PERMISSION_DECISION_ROUTE = "/permission-decisions/inspect"
```

Replace the current audit-specific helper bodies with wrappers around generic helpers:

```python
def permission_audit_route_method_count(source: str, method: str) -> int:
    return route_method_count(
        source,
        route_path=PERMISSION_GRANT_AUDIT_ROUTE,
        method=method,
    )


def permission_audit_mutation_route_registration_count(source: str) -> int:
    return mutation_route_registration_count(
        source,
        route_path=PERMISSION_GRANT_AUDIT_ROUTE,
    )


def permission_audit_route_method_sets(source: str) -> tuple[frozenset[str], ...]:
    return route_method_sets(source, route_path=PERMISSION_GRANT_AUDIT_ROUTE)
```

Add these generic helpers immediately after the audit wrappers:

```python
def route_method_count(source: str, *, route_path: str, method: str) -> int:
    expected_method = method.casefold()
    return sum(
        1
        for methods in route_method_sets(source, route_path=route_path)
        if expected_method in methods
    )


def mutation_route_registration_count(source: str, *, route_path: str) -> int:
    mutating_methods = frozenset(MUTATING_HTTP_METHODS)
    return sum(
        1
        for methods in route_method_sets(source, route_path=route_path)
        if methods & mutating_methods
    )


def route_method_sets(source: str, *, route_path: str) -> tuple[frozenset[str], ...]:
    tree = ast.parse(source)
    return tuple(
        methods
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_path(node) == route_path
        if (methods := router_call_methods(node))
    )
```

Rename the existing `permission_audit_route_path` helper to `route_call_path` and keep its body:

```python
def route_call_path(node: ast.Call) -> str | None:
    if node.args:
        positional_path = literal_string(node.args[0])
        if positional_path is not None:
            return positional_path

    for keyword in node.keywords:
        if keyword.arg == "path":
            return literal_string(keyword.value)

    return None
```

Update `router_call_methods` callers to use `route_call_path` through the generic helper only.

- [ ] **Step 2: Add FastAPI route-pattern tests for the generic helper**

Add this test to `FastApiRouteGuardPatternTests`:

```python
    def test_generic_route_method_count_accepts_distinct_routes(self) -> None:
        source = "\n".join(
            (
                '@router.get("/permission-grants/audit")',
                "def audit() -> None:",
                "    pass",
                '@router.get("/permission-decisions/inspect")',
                "def decision() -> None:",
                "    pass",
                '@router.post("/permission-decisions/inspect")',
                "def decision_post() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            route_method_count(
                source,
                route_path=PERMISSION_GRANT_AUDIT_ROUTE,
                method="get",
            ),
            1,
        )
        self.assertEqual(
            route_method_count(
                source,
                route_path=PERMISSION_DECISION_ROUTE,
                method="get",
            ),
            1,
        )
        self.assertEqual(
            mutation_route_registration_count(
                source,
                route_path=PERMISSION_DECISION_ROUTE,
            ),
            1,
        )
```

- [ ] **Step 3: Add the HTTP route read-only guard**

Add this test near `test_permission_grant_audit_http_route_is_read_only`:

```python
    def test_permission_decision_http_route_is_read_only(
        self,
    ) -> None:
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        permission_route_path = http_routes_root / "permissions.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in sorted(http_routes_root.rglob("*.py"))
        }
        permission_route_source = route_sources["permissions.py"]
        decision_route_files = tuple(
            relative_path
            for relative_path, source in route_sources.items()
            if "/permission-decisions/inspect" in source
        )
        forbidden_permission_route_symbols = (
            "grant_permission(",
            "revoke_permission(",
            "append_event",
            "CommandIdempotencyScope",
            "idempotency_key",
            "PermissionGrantService",
            "SQLitePermissionGrantStore",
            "SQLiteCommandIdempotencyRegistry",
            "load_and_mount_plugin_runtime",
            "load_plugin_runtime",
            "load_plugin_runtime_providers",
            "capability_invocation_envelopes",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "prepare_capability_invocation_envelope",
            "request_envelope",
            "response_envelope",
            "record_plugin_runtime_observation",
            "runtime_inspection",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "Idempotency-Key",
            "plugin_source_roots",
            "plugin_source_root",
            "source_roots",
            "source_root",
            "provider_id",
        )

        self.assertEqual(decision_route_files, ("permissions.py",))
        self.assertEqual(
            route_method_count(
                permission_route_source,
                route_path=PERMISSION_DECISION_ROUTE,
                method="get",
            ),
            1,
        )
        for method in MUTATING_HTTP_METHODS:
            self.assertEqual(
                route_method_count(
                    permission_route_source,
                    route_path=PERMISSION_DECISION_ROUTE,
                    method=method,
                ),
                0,
            )
        self.assertEqual(
            mutation_route_registration_count(
                permission_route_source,
                route_path=PERMISSION_DECISION_ROUTE,
            ),
            0,
        )
        self.assertEqual(
            text_symbol_references(
                permission_route_path,
                forbidden_permission_route_symbols,
            ),
            (),
        )
```

- [ ] **Step 4: Add the Web Shell non-reference guard**

Add this test near the Web Shell permission audit guard tests:

```python
    def test_web_shell_does_not_reference_permission_decision_http_surface_yet(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_symbols = (
            "/api/v1/permission-decisions/inspect",
            "permission-decisions",
            "PermissionDecision",
            "permissionDecision",
            "fetchPermissionDecision",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for symbol in forbidden_symbols
            for relative_path in shell_web_files_containing(sources, symbol)
        )

        self.assertEqual(offenders, ())
```

- [ ] **Step 5: Run architecture tests and fix only guard issues**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: `OK`. If this fails, inspect the failure and adjust only ADR-050 route/helper guard code. Do not weaken existing ADR-048 or ADR-049 guards.

- [ ] **Step 6: Commit the architecture guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard permission decision HTTP read boundary"
```

Expected: commit succeeds with only `tests/test_architecture.py` staged.

---

### Task 5: Run Focused Regression Verification

**Files:**
- Verify: `tests/test_http_permission_decisions.py`
- Verify: `tests/test_permission_decision_inspection.py`
- Verify: `tests/test_http_permission_grants.py`
- Verify: `tests/test_http_capability_invocation_preflights.py`
- Verify: `tests/test_architecture.py`

- [ ] **Step 1: Run focused permission decision tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_decision_inspection tests.test_http_permission_decisions
```

Expected: all tests pass.

- [ ] **Step 2: Run adjacent HTTP read/preflight tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_permission_grants tests.test_http_capability_invocation_preflights
```

Expected: all tests pass.

- [ ] **Step 3: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all tests pass.

- [ ] **Step 4: Run ruff on changed Python files**

Run:

```bash
.venv/bin/python -m ruff check branespace/app/server/permissions.py branespace/app/server/main.py branespace/surfaces/http/contracts/permissions.py branespace/surfaces/http/contracts/services.py branespace/surfaces/http/schemas/permissions.py branespace/surfaces/http/routes/permissions.py tests/test_http_permission_decisions.py tests/test_architecture.py
```

Expected: `All checks passed!`

- [ ] **Step 5: Run formatting check on changed Python files**

Run:

```bash
.venv/bin/python -m ruff format --check branespace/app/server/permissions.py branespace/app/server/main.py branespace/surfaces/http/contracts/permissions.py branespace/surfaces/http/contracts/services.py branespace/surfaces/http/schemas/permissions.py branespace/surfaces/http/routes/permissions.py tests/test_http_permission_decisions.py tests/test_architecture.py
```

Expected: unchanged files are already formatted.

- [ ] **Step 6: Run diff whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 7: Commit verification-only fixes if needed**

If verification required a formatting-only or guard-only fix, commit it:

```bash
git add branespace tests docs
git commit -m "Tighten permission decision HTTP read boundary"
```

Expected: commit exists only if a real fix was made. If no fix was needed, do not create an empty commit.

---

### Task 6: Full Verification And Handoff

**Files:**
- Verify: full repository

- [ ] **Step 1: Run the full Python test suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass. The existing `httpx2/_models.py:397: DeprecationWarning` may appear during HTTP tests and is not a failure.

- [ ] **Step 2: Run full ruff checks**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run full formatting check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: all files are already formatted.

- [ ] **Step 4: Run Web Shell typecheck**

Run:

```bash
npm --prefix shell/web run typecheck
```

Expected: typecheck passes.

- [ ] **Step 5: Run Web Shell build**

Run:

```bash
npm --prefix shell/web run build
```

Expected: build passes. This should remain unchanged because ADR-050 adds no Web Shell code.

- [ ] **Step 6: Run final diff check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 7: Confirm branch state**

Run:

```bash
git status --short --branch
git log --oneline -8
```

Expected: branch is `codex/adr-050-permission-decision-http-read-boundary`; worktree is clean; recent commits show the ADR, tests, implementation, and guards.

- [ ] **Step 8: Report results**

Summarize:

- endpoint added: `GET /api/v1/permission-decisions/inspect`;
- no HTTP mutation or Web Shell UI added;
- focused and full verification results;
- any known warnings, especially the existing `httpx2` deprecation warning if it appears.
