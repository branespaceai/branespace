# Permission Promptability Local HTTP Read Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-055 and expose the fixed ADR-054 permission promptability projection through one authority-verified, read-only local HTTP endpoint.

**Architecture:** Reuse `inspect_system_permission_gate_promptability` from `branespace/app/services/permissions/promptability_queries.py`. Adapt the DTO through `app/server/permissions.py` into framework-neutral HTTP projections, then bind a fixed `GET /api/v1/permission-promptability/system-gate` route in `surfaces/http/routes/permissions.py`. Keep the route fixed-subject, authority-verified, read-only, and separate from Web Shell display, prompt persistence, recovery, permission mutation, idempotency, envelopes, traces, and provider invocation.

**Tech Stack:** Python 3.14, FastAPI, Pydantic, dataclasses, existing local HTTP command authority verifier, SQLite-backed app-service reads, `unittest`, `ruff`, existing Web Shell typecheck/build.

---

## File Structure

- Create `tests/test_http_permission_promptability.py`
  - Focused tests for the new app/server reader, HTTP route, authority boundary, fixed subject, no mutation, missing database, grant-read error, and spoofed query parameters.
- Modify `branespace/surfaces/http/contracts/permissions.py`
  - Add `PermissionPromptabilityProjection` and `PermissionPromptabilityReader`.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add `permission_promptability_reader` to `HttpServices`.
- Modify `branespace/surfaces/http/schemas/permissions.py`
  - Add `PermissionPromptabilityResponse`.
- Modify `branespace/app/server/permissions.py`
  - Add `AppPermissionPromptabilityReader` and `permission_promptability_projection_from_result`.
- Modify `branespace/app/server/main.py`
  - Wire `AppPermissionPromptabilityReader` into `HttpServices`.
- Modify `branespace/surfaces/http/routes/permissions.py`
  - Add authority-verified fixed `GET /api/v1/permission-promptability/system-gate`.
- Modify `tests/test_architecture.py`
  - Add ADR-055 accepted-document guard.
  - Allow the fixed HTTP route while keeping all prompt/recovery/promptability mutation and Web Shell controls forbidden.
  - Guard route method, imports, subject controls, and bounded schemas/contracts.
- Create `docs/adr/ADR-055-permission-promptability-local-http-read-boundary.md`
  - Already created before this plan. Architecture tests should guard it.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `plugins/**`
- `shell/web/src/**`

Stop and revise the plan if implementation pressure appears to add Web Shell UI, prompt events, prompt persistence, grant/revoke mutation, idempotency, request envelopes, provider invocation, provider routing changes, database migrations, generic promptability controls, or source-root request controls.

---

### Task 1: Add Failing HTTP Promptability Tests

**Files:**
- Create: `tests/test_http_permission_promptability.py`
- Reference: `tests/test_http_permission_decisions.py`
- Reference: `tests/test_http_capability_invocation_local_http_preflights.py`
- Reference: `tests/test_permission_promptability_inspection.py`

- [ ] **Step 1: Create the HTTP promptability test file**

Create `tests/test_http_permission_promptability.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.server.permissions import AppPermissionPromptabilityReader
from branespace.app.services.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_capability_admission_inspection import (
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_http_capability_invocations import (
    AUTHORIZATION,
    capability_invocation_trace_events,
    command_idempotency_rows,
    create_server_app_with_local_secret,
)
from tests.test_http_status import StaticStatusService
from tests.test_local_http_capability_invocations import assert_no_permission_prompt_events
from tests.test_permission_promptability_inspection import (
    permission_grant_rows,
    plugin_lifecycle_rows,
)

PROMPTABILITY_PATH = "/api/v1/permission-promptability/system-gate"


class HttpPermissionPromptabilitySurfaceTests(unittest.TestCase):
    def test_app_server_permission_promptability_reader_projects_query_result(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

            result = AppPermissionPromptabilityReader(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            ).inspect_system_gate()

        self.assertEqual(result.app_home, str(app_home))
        self.assertEqual(result.source_surface, "local_http")
        self.assertEqual(result.diagnostic_source, "local_http_capability_invocation_preflight")
        self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIsNone(result.requested_provider_id)
        self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(result.selected_provider_plugin_id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(result.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "high")
        self.assertEqual(result.preflight_state, "admission_denied")
        self.assertEqual(result.preflight_reason, HIGH_RISK_REASON)
        self.assertEqual(result.admission_state, "denied")
        self.assertEqual(result.admission_reason, HIGH_RISK_REASON)
        self.assertFalse(result.permission_allowed)
        self.assertEqual(result.permission_reason, HIGH_RISK_REASON)
        self.assertTrue(result.caller_active)
        self.assertTrue(result.caller_declares_capability)
        self.assertFalse(result.handler_ready)
        self.assertEqual(result.effective_grant_state, "absent")
        self.assertEqual(result.promptability, "promptable")
        self.assertEqual(
            result.promptability_reason,
            "permission grant required for selected high-risk provider",
        )
        self.assertEqual(result.missing_subject_facts, ())
        self.assertIsNone(result.database_error)
        self.assertIsNone(result.grant_read_error)

    def test_promptability_endpoint_requires_authority_before_storage_or_query_echo(
        self,
    ) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"

                response = TestClient(
                    create_server_app_with_local_secret(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )
                ).get(
                    PROMPTABILITY_PATH,
                    headers=headers,
                    params={
                        "caller_plugin_id": "spoofed.caller",
                        "capability_name": "spoofed.capability",
                        "payload_json": '{"secret":"must-not-echo"}',
                    },
                )

                self.assertEqual(response.status_code, 401)
                self.assertFalse(app_home.exists())
                self.assertFalse(database_path(app_home).exists())
                self.assertNotIn("spoofed.caller", response.text)
                self.assertNotIn("spoofed.capability", response.text)
                self.assertNotIn("must-not-echo", response.text)

    def test_promptability_endpoint_reports_promptable_before_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["app_home"], str(app_home))
        self.assertEqual(body["source_surface"], "local_http")
        self.assertEqual(body["diagnostic_source"], "local_http_capability_invocation_preflight")
        self.assertEqual(body["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(body["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIsNone(body["requested_provider_id"])
        self.assertEqual(body["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(body["selected_provider_plugin_id"], PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(body["selected_capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["admission_state"], "denied")
        self.assertFalse(body["permission_allowed"])
        self.assertFalse(body["handler_ready"])
        self.assertEqual(body["effective_grant_state"], "absent")
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(
            body["promptability_reason"],
            "permission grant required for selected high-risk provider",
        )
        self.assertEqual(body["missing_subject_facts"], [])
        self.assertIsNone(body["database_error"])
        self.assertIsNone(body["grant_read_error"])

    def test_promptability_endpoint_reports_not_promptable_after_grant(self) -> None:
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

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "permission already admitted")
        self.assertEqual(body["effective_grant_state"], "active")
        self.assertEqual(body["preflight_state"], "ready")
        self.assertEqual(body["admission_state"], "admitted")
        self.assertTrue(body["permission_allowed"])
        self.assertTrue(body["handler_ready"])

    def test_promptability_endpoint_reports_promptable_after_revoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(body["effective_grant_state"], "revoked")
        self.assertEqual(body["preflight_state"], "admission_denied")
        self.assertEqual(body["admission_state"], "denied")
        self.assertFalse(body["permission_allowed"])

    def test_promptability_endpoint_reports_missing_database_without_creating_storage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)
            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["app_home"], str(app_home.resolve()))
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state"], "unavailable")
        self.assertEqual(body["database_error"], "database missing")
        self.assertFalse(app_home.exists())
        self.assertFalse(database_path(app_home).exists())

    def test_promptability_endpoint_reports_grant_read_error_as_not_promptable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")
                connection.commit()
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state"], "unavailable")
        self.assertIsNotNone(body["grant_read_error"])
        self.assertIn("permission_grants", body["grant_read_error"])
        self.assertEqual(event_types(app_home), before_event_types)

    def test_promptability_endpoint_reports_source_only_plugins_as_not_promptable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "selected provider metadata unavailable")
        self.assertEqual(body["effective_grant_state"], "unknown")
        self.assertIn("selected_provider_id", body["missing_subject_facts"])
        self.assertIn("selected_risk_class", body["missing_subject_facts"])
        self.assertFalse(body["caller_active"])
        self.assertFalse(body["caller_declares_capability"])

    def test_promptability_endpoint_reports_missing_services(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        no_verifier = TestClient(app).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            app_with_reader_removed = create_server_app_with_local_secret(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            app_with_reader_removed.state.services = replace(
                app_with_reader_removed.state.services,
                permission_promptability_reader=None,
            )
            no_reader = TestClient(app_with_reader_removed).get(
                PROMPTABILITY_PATH,
                headers=AUTHORIZATION,
            )

        self.assertEqual(no_verifier.status_code, 503)
        self.assertEqual(
            no_verifier.json(),
            {"detail": "Permission promptability service was not configured."},
        )
        self.assertEqual(no_reader.status_code, 503)
        self.assertEqual(
            no_reader.json(),
            {"detail": "Permission promptability service was not configured."},
        )

    def test_promptability_endpoint_ignores_spoofed_subject_and_source_query_parameters(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )

            baseline = client.get(PROMPTABILITY_PATH, headers=AUTHORIZATION)
            spoofed = client.get(
                PROMPTABILITY_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": "ai.branespace.spoofed.caller",
                    "capability_name": "spoofed.capability.invoke",
                    "provider_id": "ai.branespace.spoofed.provider",
                    "payload_json": '{"secret":"payload-secret-123"}',
                    "risk_class": "low",
                    "actor_id": "spoofed-actor",
                    "source_root": "ignored-source-root",
                    "source_roots": "ignored-source-roots",
                    "plugin_source_root": "ignored-plugin-source-root",
                    "plugin_source_roots": "ignored-plugin-source-roots",
                    "idempotency_key": "ignored-idempotency-key",
                },
            )

        self.assertEqual(baseline.status_code, 200)
        self.assertEqual(spoofed.status_code, 200)
        self.assertEqual(spoofed.json(), baseline.json())
        response_text = spoofed.text
        self.assertNotIn("spoofed.caller", response_text)
        self.assertNotIn("spoofed.capability", response_text)
        self.assertNotIn("spoofed.provider", response_text)
        self.assertNotIn("payload-secret-123", response_text)
        self.assertNotIn("spoofed-actor", response_text)
        self.assertNotIn("ignored-source-root", response_text)
        self.assertNotIn("ignored-source-roots", response_text)
        self.assertNotIn("ignored-plugin-source-root", response_text)
        self.assertNotIn("ignored-plugin-source-roots", response_text)
        self.assertNotIn("ignored-idempotency-key", response_text)

    def test_promptability_endpoint_does_not_mutate_or_invoke_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)
            before_event_ids = event_ids(app_home)
            before_idempotency_rows = command_idempotency_rows(app_home)
            before_trace_events = capability_invocation_trace_events(app_home)
            before_grant_rows = permission_grant_rows(app_home)
            before_lifecycle_rows = plugin_lifecycle_rows(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(PROMPTABILITY_PATH, headers=AUTHORIZATION)
            body = response.json()

            self.assertEqual(response.status_code, 200)
            self.assertEqual(body["promptability"], "promptable")
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(event_ids(app_home), before_event_ids)
            self.assertEqual(command_idempotency_rows(app_home), before_idempotency_rows)
            self.assertEqual(capability_invocation_trace_events(app_home), before_trace_events)
            self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
            self.assertEqual(plugin_lifecycle_rows(app_home), before_lifecycle_rows)
            assert_no_permission_prompt_events(self, event_types(app_home))
            self.assertNotIn('"permission_gate": "granted"', repr(body))
            self.assertNotIn('"permission_gate":"granted"', repr(body))
            self.assertNotIn("'permission_gate': 'granted'", repr(body))


def event_ids(app_home: Path) -> tuple[str, ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.id for event in SQLiteEventStore(connection).list_events())


def event_types(app_home: Path) -> tuple[str, ...]:
    if not database_path(app_home).is_file():
        return ()
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new test module and confirm the intended red state**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_promptability
```

Expected result:

```text
ImportError
```

The import should fail because `AppPermissionPromptabilityReader` does not exist yet.

Do not commit after this task. Task 2 makes the projection and schema pieces available.

---

### Task 2: Add Promptability HTTP Projection Contracts And Server Reader

**Files:**
- Modify: `branespace/surfaces/http/contracts/permissions.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/surfaces/http/schemas/permissions.py`
- Modify: `branespace/app/server/permissions.py`
- Modify: `branespace/app/server/main.py`
- Test: `tests/test_http_permission_promptability.py`

- [ ] **Step 1: Add the HTTP projection and reader protocol**

In `branespace/surfaces/http/contracts/permissions.py`, after `PermissionDecisionProjection`, add:

```python

@dataclass(frozen=True)
class PermissionPromptabilityProjection:
    app_home: str | None
    source_surface: str
    diagnostic_source: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    handler_ready: bool | None
    effective_grant_state: str
    promptability: str
    promptability_reason: str
    missing_subject_facts: tuple[str, ...]
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
```

In the same file, after `PermissionDecisionReader`, add:

```python

class PermissionPromptabilityReader(Protocol):
    def inspect_system_gate(self) -> PermissionPromptabilityProjection: ...
```

- [ ] **Step 2: Add the reader slot to `HttpServices`**

In `branespace/surfaces/http/contracts/services.py`, extend the permissions import:

```python
from branespace.surfaces.http.contracts.permissions import (
    PermissionDecisionReader,
    PermissionGrantAuditReader,
    PermissionGrantReader,
    PermissionPromptabilityReader,
)
```

Add this field to `HttpServices` immediately after `permission_decision_reader`:

```python
    permission_promptability_reader: PermissionPromptabilityReader | None = None
```

- [ ] **Step 3: Add the Pydantic response schema**

In `branespace/surfaces/http/schemas/permissions.py`, extend the contracts import with:

```python
    PermissionPromptabilityProjection,
```

After `PermissionDecisionResponse`, add:

```python

class PermissionPromptabilityResponse(BaseModel):
    app_home: str | None
    source_surface: str
    diagnostic_source: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    handler_ready: bool | None
    effective_grant_state: str
    promptability: str
    promptability_reason: str
    missing_subject_facts: tuple[str, ...]
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int

    @classmethod
    def from_projection(
        cls,
        projection: PermissionPromptabilityProjection,
    ) -> PermissionPromptabilityResponse:
        return cls(
            app_home=projection.app_home,
            source_surface=projection.source_surface,
            diagnostic_source=projection.diagnostic_source,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            requested_provider_id=projection.requested_provider_id,
            selected_provider_id=projection.selected_provider_id,
            selected_provider_plugin_id=projection.selected_provider_plugin_id,
            selected_capability_name=projection.selected_capability_name,
            selected_risk_class=projection.selected_risk_class,
            preflight_state=projection.preflight_state,
            preflight_reason=projection.preflight_reason,
            admission_state=projection.admission_state,
            admission_reason=projection.admission_reason,
            permission_allowed=projection.permission_allowed,
            permission_reason=projection.permission_reason,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
            handler_ready=projection.handler_ready,
            effective_grant_state=projection.effective_grant_state,
            promptability=projection.promptability,
            promptability_reason=projection.promptability_reason,
            missing_subject_facts=projection.missing_subject_facts,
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
        )
```

- [ ] **Step 4: Add the app/server reader and projection mapper**

In `branespace/app/server/permissions.py`, extend the service import:

```python
    PermissionPromptabilityInspectionResult,
    inspect_system_permission_gate_promptability,
```

Extend the HTTP contract import:

```python
    PermissionPromptabilityProjection,
```

Add this class after `AppPermissionDecisionReader`:

```python

class AppPermissionPromptabilityReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def inspect_system_gate(self) -> PermissionPromptabilityProjection:
        return permission_promptability_projection_from_result(
            inspect_system_permission_gate_promptability(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Add this mapper after `permission_decision_projection_from_result`:

```python

def permission_promptability_projection_from_result(
    result: PermissionPromptabilityInspectionResult,
) -> PermissionPromptabilityProjection:
    return PermissionPromptabilityProjection(
        app_home=None if result.app_home is None else str(result.app_home),
        source_surface=result.source_surface,
        diagnostic_source=result.diagnostic_source,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        selected_provider_id=result.selected_provider_id,
        selected_provider_plugin_id=result.selected_provider_plugin_id,
        selected_capability_name=result.selected_capability_name,
        selected_risk_class=result.selected_risk_class,
        preflight_state=result.preflight_state,
        preflight_reason=result.preflight_reason,
        admission_state=result.admission_state,
        admission_reason=result.admission_reason,
        permission_allowed=result.permission_allowed,
        permission_reason=result.permission_reason,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
        handler_ready=result.handler_ready,
        effective_grant_state=result.effective_grant_state,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        missing_subject_facts=result.missing_subject_facts,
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
    )
```

- [ ] **Step 5: Wire the reader in server composition**

In `branespace/app/server/main.py`, extend the permissions import:

```python
    AppPermissionPromptabilityReader,
```

Add this field to the `HttpServices(...)` construction immediately after `permission_decision_reader`:

```python
        permission_promptability_reader=AppPermissionPromptabilityReader(
            app_home=app_home,
            plugin_source_roots=source_roots,
        ),
```

- [ ] **Step 6: Run the projection test and confirm the route still fails**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_promptability.HttpPermissionPromptabilitySurfaceTests.test_app_server_permission_promptability_reader_projects_query_result
```

Expected result:

```text
OK
```

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_promptability
```

Expected result:

```text
FAILED
```

The remaining failures should be HTTP `404` or missing route behavior for `GET /api/v1/permission-promptability/system-gate`.

- [ ] **Step 7: Format touched files**

Run:

```sh
.venv/bin/python -m ruff format \
  branespace/surfaces/http/contracts/permissions.py \
  branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/schemas/permissions.py \
  branespace/app/server/permissions.py \
  branespace/app/server/main.py \
  tests/test_http_permission_promptability.py
```

Expected result: command exits `0`.

- [ ] **Step 8: Commit the projection and server reader**

Run:

```sh
git add \
  branespace/surfaces/http/contracts/permissions.py \
  branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/schemas/permissions.py \
  branespace/app/server/permissions.py \
  branespace/app/server/main.py \
  tests/test_http_permission_promptability.py
git commit -m "Add permission promptability HTTP projection"
```

---

### Task 3: Add The Authority-Verified Fixed HTTP Route

**Files:**
- Modify: `branespace/surfaces/http/routes/permissions.py`
- Test: `tests/test_http_permission_promptability.py`

- [ ] **Step 1: Add imports for authority header and response schema**

In `branespace/surfaces/http/routes/permissions.py`, change:

```python
from fastapi import APIRouter, Depends, HTTPException, Query
```

to:

```python
from fastapi import APIRouter, Depends, Header, HTTPException, Query
```

Extend the schema import with:

```python
    PermissionPromptabilityResponse,
```

- [ ] **Step 2: Add the fixed promptability route**

In `branespace/surfaces/http/routes/permissions.py`, add this route after `get_permission_decision` and before `require_unpadded_query_string`:

```python

@router.get(
    "/permission-promptability/system-gate",
    response_model=PermissionPromptabilityResponse,
)
def get_permission_promptability_system_gate(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> PermissionPromptabilityResponse:
    verifier = services.local_http_command_authority_verifier
    reader = services.permission_promptability_reader
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Permission promptability service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Permission promptability service was not configured.",
        )

    return PermissionPromptabilityResponse.from_projection(reader.inspect_system_gate())
```

Do not read `Request`. Do not define query parameters. Do not accept caller, capability, provider, payload, risk class, actor, source root, or idempotency controls.

- [ ] **Step 3: Run the focused HTTP promptability tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_promptability
```

Expected result:

```text
OK
```

- [ ] **Step 4: Run nearby HTTP read-boundary tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_decisions \
  tests.test_http_permission_grants \
  tests.test_http_capability_invocation_local_http_preflights
```

Expected result:

```text
OK
```

The existing `httpx2/_models.py:397` deprecation warning may appear. It is acceptable only if tests pass.

- [ ] **Step 5: Format the route file**

Run:

```sh
.venv/bin/python -m ruff format branespace/surfaces/http/routes/permissions.py
```

Expected result: command exits `0`.

- [ ] **Step 6: Commit the route**

Run:

```sh
git add branespace/surfaces/http/routes/permissions.py tests/test_http_permission_promptability.py
git commit -m "Add permission promptability HTTP read route"
```

---

### Task 4: Add ADR-055 Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_architecture.py`

- [ ] **Step 1: Add the route constant**

Near the existing route constants at the top of `tests/test_architecture.py`, add:

```python
PERMISSION_PROMPTABILITY_ROUTE = "/permission-promptability/system-gate"
```

- [ ] **Step 2: Add the ADR-055 accepted-document guard**

Inside `ArchitectureBoundaryTests`, immediately after `test_permission_promptability_read_projection_boundary_has_accepted_adr`, add:

```python
    def test_permission_promptability_local_http_read_boundary_has_accepted_adr(
        self,
    ) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-055-permission-promptability-local-http-read-boundary.md"
        )

        self.assertTrue(adr_path.exists(), f"{adr_path} must exist")
        source = adr_path.read_text(encoding="utf-8")
        required_snippets = (
            "# ADR-055: Permission Promptability Local HTTP Read Boundary",
            "## Status\n\nAccepted",
            "Use Option B.",
            "GET /api/v1/permission-promptability/system-gate",
            "existing local HTTP command authority verifier",
            "Promptability remains diagnostic only.",
            "does not authorize recovery",
            "No Web Shell promptability display",
            "generic promptability inspection",
            "must not use or require idempotency keys",
            "must not invoke provider handlers",
            "must not append prompt events",
        )

        for snippet in required_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, source)
```

- [ ] **Step 3: Replace the no-HTTP-promptability guard with a fixed-route guard**

Replace `test_http_routes_do_not_expose_permission_promptability_surface` with:

```python
    def test_permission_promptability_http_route_is_fixed_read_only_boundary(
        self,
    ) -> None:
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        permission_route_path = http_routes_root / "permissions.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in sorted(http_routes_root.rglob("*.py"))
        }
        permission_route_source = route_sources["permissions.py"]
        promptability_route_files = tuple(
            relative_path
            for relative_path, source in route_sources.items()
            if PERMISSION_PROMPTABILITY_ROUTE in source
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
            "caller_plugin_id =",
            "capability_name =",
            "provider_id =",
            "payload_json",
            "risk_class",
            "actor_id",
        )

        self.assertEqual(promptability_route_files, ("permissions.py",))
        self.assertEqual(
            route_method_count(
                permission_route_source,
                route_path=PERMISSION_PROMPTABILITY_ROUTE,
                method="get",
            ),
            1,
        )
        for method in MUTATING_HTTP_METHODS:
            self.assertEqual(
                route_method_count(
                    permission_route_source,
                    route_path=PERMISSION_PROMPTABILITY_ROUTE,
                    method=method,
                ),
                0,
            )
        self.assertEqual(
            mutation_route_registration_count(
                permission_route_source,
                route_path=PERMISSION_PROMPTABILITY_ROUTE,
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

- [ ] **Step 4: Allow promptability in HTTP contracts and schemas only for the fixed projection**

In `test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary`, add these paths to `allowed_promptability_paths`:

```python
            PACKAGE_ROOT / "app" / "server" / "permissions.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "permissions.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "services.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "permissions.py",
```

Do not add `branespace/surfaces/http/routes/permissions.py` to this allowlist; the route guard in Step 3 owns that path.

- [ ] **Step 5: Add a Web Shell no-promptability-endpoint guard**

Near `test_web_shell_does_not_expose_permission_prompt_or_recovery_controls`, add:

```python
    def test_web_shell_does_not_reference_permission_promptability_http_boundary(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_symbols = (
            "/api/v1/permission-promptability/system-gate",
            "PermissionPromptability",
            "permissionPromptability",
            "fetchPermissionPromptability",
            "parsePermissionPromptabilityResponse",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in forbidden_symbols
            if symbol in source
        )

        self.assertEqual(offenders, ())
```

- [ ] **Step 6: Run focused architecture tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_local_http_read_boundary_has_accepted_adr \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_http_route_is_fixed_read_only_boundary \
  tests.test_architecture.ArchitectureBoundaryTests.test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_reference_permission_promptability_http_boundary
```

Expected result:

```text
OK
```

- [ ] **Step 7: Run full architecture tests and format**

Run:

```sh
.venv/bin/python -m ruff format tests/test_architecture.py
.venv/bin/python -m unittest tests.test_architecture
```

Expected result:

```text
OK
```

- [ ] **Step 8: Commit architecture guards**

Run:

```sh
git add tests/test_architecture.py
git commit -m "Guard permission promptability HTTP read boundary"
```

---

### Task 5: Focused Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run focused ADR-055 backend tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_permission_promptability \
  tests.test_permission_promptability_inspection \
  tests.test_http_permission_decisions \
  tests.test_http_permission_grants \
  tests.test_http_capability_invocation_local_http_preflights \
  tests.test_architecture
```

Expected result:

```text
OK
```

The known `httpx2/_models.py:397` deprecation warning may appear. It is acceptable only if tests pass.

- [ ] **Step 2: Run backend lint and format checks**

Run:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected result:

```text
All checks passed!
```

and an unchanged-files success for `ruff format --check`.

- [ ] **Step 3: Run whitespace check**

Run:

```sh
git diff --check
```

Expected result: no output.

- [ ] **Step 4: Commit any verification-only fixes**

Only if Steps 1-3 forced small formatting or test-maintenance edits, run:

```sh
git add <exact files changed by verification fixes>
git commit -m "Tighten permission promptability HTTP verification"
```

If no files changed, do not create an empty commit.

---

### Task 6: Full Merge-Readiness Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run the full backend test suite**

Run:

```sh
.venv/bin/python -m unittest
```

Expected result:

```text
OK
```

The known `httpx2/_models.py:397` deprecation warning may appear. It is acceptable only if tests pass.

- [ ] **Step 2: Run backend lint and format checks**

Run:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected result:

```text
All checks passed!
```

and an unchanged-files success for `ruff format --check`.

- [ ] **Step 3: Run Web Shell static checks**

Run:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result: both commands exit `0`.

- [ ] **Step 4: Run final git checks**

Run:

```sh
git diff --check
git status --short --branch
git log --oneline -8
```

Expected result:

```text
git diff --check
```

prints nothing.

`git status --short --branch` should show:

```text
## codex/adr-055-permission-promptability-http-read-boundary
```

with no uncommitted files.

---

## Self-Review Checklist

- Spec coverage:
  - Fixed local HTTP route: Task 3.
  - Authority verification: Tasks 1 and 3.
  - HTTP projection, schema, and composition: Task 2.
  - No Web Shell promptability display: Task 4.
  - No mutation, idempotency, envelopes, traces, prompt events, provider invocation, or lifecycle mutation: Tasks 1, 3, and 4.
  - Missing database, grant-read error, source-only metadata, grant, revoke, and active-grant behavior: Task 1.
  - Fixed-subject and ignored spoofed controls: Tasks 1 and 4.
  - ADR-055 accepted boundary: Task 4.
- Marker scan:
  - No unresolved markers or unfilled steps should remain.
- Type consistency:
  - Reader protocol: `PermissionPromptabilityReader.inspect_system_gate`.
  - App/server reader: `AppPermissionPromptabilityReader.inspect_system_gate`.
  - Projection: `PermissionPromptabilityProjection`.
  - Response: `PermissionPromptabilityResponse`.
  - Route: `GET /api/v1/permission-promptability/system-gate`.
  - `HttpServices` field: `permission_promptability_reader`.
