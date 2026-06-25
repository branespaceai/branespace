# Authenticated Local HTTP Capability Invocation Preflight Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-044 by adding an authenticated read-only `local.http` capability invocation preflight endpoint and wiring the Web Shell fixed probe to use it before invoking the existing command.

**Architecture:** Reuse the existing command-aware, handler-aware preflight app-service and response projection. Add a distinct app/server reader that supplies `LOCAL_HTTP_COMMAND_ORIGIN`, a thin authenticated HTTP route, and a fixed Web Shell readiness bridge. No kernel, data-layer, plugin catalog, idempotency, provider invocation, permission mutation, settings mutation, or lifecycle mutation changes are expected.

**Tech Stack:** Python, FastAPI, Pydantic, unittest, SolidJS/TypeScript, Vite, ruff.

---

## File Structure

- Modify `docs/adr/ADR-044-authenticated-local-http-capability-invocation-preflight.md`
  - Mark the approved ADR as `Accepted` during implementation.
- Modify `branespace/app/server/capability_invocation_preflights.py`
  - Add an app/server reader that calls the existing app-service preflight with `LOCAL_HTTP_COMMAND_ORIGIN`.
- Modify `branespace/surfaces/http/contracts/services.py`
  - Add an optional `local_http_capability_invocation_preflight_reader` field using the existing `CapabilityInvocationPreflightReader` protocol.
- Create `branespace/surfaces/http/routes/capability_invocation_local_http_preflights.py`
  - Add the authenticated read-only route and manual authority-before-query validation.
- Modify `branespace/surfaces/http/application/asgi.py`
  - Mount the new route.
- Modify `branespace/app/server/main.py`
  - Wire the local HTTP preflight reader into `HttpServices`.
- Create `tests/test_http_capability_invocation_local_http_preflights.py`
  - Cover app/server projection, route authority, local HTTP origin, no mutation, missing database, invalid query, and service-missing behavior.
- Modify `tests/test_http_capability_invocation_preflights.py`
  - Keep existing CLI-subject preflight behavior locked to `local.cli`.
- Modify `tests/test_architecture.py`
  - Add thinness and Web Shell fixed-readiness guards without changing mutating route allowlists.
- Modify `shell/web/src/contracts/capabilityInvocation.ts`
  - Add a bounded preflight readiness contract parser.
- Modify `shell/web/src/bridge/capabilityInvocationClient.ts`
  - Add a fixed `preflightSystemProviderProbe` client using `GET /api/v1/capability-invocations/local-http-preflight`.
- Modify `shell/web/src/host/CapabilityInvocationDogfood.tsx`
  - Fetch readiness when authority is present and disable invocation unless the fixed preflight is ready.
- Modify `shell/web/src/styles/layout.css`
  - Add compact readiness state styling only if existing styles are insufficient.
- Modify `shell/web/README.md`
  - Document the readiness check in the existing manual smoke flow.

---

## Task 1: Backend Local HTTP Preflight Route Tests

**Files:**
- Create: `tests/test_http_capability_invocation_local_http_preflights.py`
- Modify: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Write failing route tests**

Create `tests/test_http_capability_invocation_local_http_preflights.py` with this structure:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.status import KernelStatus, StatusCheck, StatusState
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.contracts.services import HttpServices
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_http_capability_invocations import (
    AUTHORIZATION,
    command_idempotency_rows,
    create_server_app_with_local_secret,
)
from tests.test_http_status import StaticStatusService

LOCAL_HTTP_PREFLIGHT_PATH = "/api/v1/capability-invocations/local-http-preflight"


class HttpLocalHttpCapabilityInvocationPreflightTests(unittest.TestCase):
    def test_local_http_preflight_requires_authority_before_query_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                params={
                    "caller_plugin_id": "",
                    "capability_name": CAPABILITY_NAME,
                    "command_origin": "local.cli",
                },
            )

            self.assertEqual(response.status_code, 401)
            self.assertNotIn("caller_plugin_id", response.text)
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())

    def test_local_http_preflight_reports_ready_with_local_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "provider_id": PROVIDER_ID,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertTrue(body["command_allowed"])
            self.assertEqual(body["preflight_state"], "ready")
            self.assertEqual(body["preflight_reason"], LOW_RISK_REASON)
            self.assertEqual(body["selected_provider_id"], PROVIDER_ID)
            self.assertTrue(body["handler_ready"])
            self.assertNotIn("local-secret", response.text)

    def test_local_http_preflight_rejects_invalid_query_after_authority(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": f" {CALLER_PLUGIN_ID}",
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 422)
            self.assertIn("caller_plugin_id must not be empty or padded", response.text)

    def test_local_http_preflight_ignores_spoofed_command_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers=AUTHORIZATION,
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                    "command_origin": "local.cli",
                    "payload_json": "{}",
                    "idempotency_key": "request-1",
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertNotIn("local.cli", response.text)

    def test_local_http_preflight_does_not_create_idempotency_events_or_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).get(
                LOCAL_HTTP_PREFLIGHT_PATH,
                headers={**AUTHORIZATION, "Idempotency-Key": "ignored"},
                params={
                    "caller_plugin_id": CALLER_PLUGIN_ID,
                    "capability_name": CAPABILITY_NAME,
                },
            )

            self.assertEqual(response.status_code, 200)
            body = response.json()
            self.assertEqual(body["command_origin"], LOCAL_HTTP_COMMAND_ORIGIN)
            self.assertEqual(body["preflight_state"], "unavailable")
            self.assertEqual(body["database_error"], "database missing")
            self.assertFalse(app_home.exists())
            self.assertFalse(database_path(app_home).exists())
            self.assertEqual(command_idempotency_rows(app_home), ())

    def test_local_http_preflight_service_missing_returns_503(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        app = create_asgi_app(services=HttpServices(status_service=StaticStatusService(status)))

        response = TestClient(app).get(
            LOCAL_HTTP_PREFLIGHT_PATH,
            headers=AUTHORIZATION,
            params={
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
            },
        )

        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Lock existing CLI-subject preflight behavior**

In `tests/test_http_capability_invocation_preflights.py`, add one assertion to an existing ready endpoint test:

```python
self.assertEqual(response.json()["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
```

The file already imports `LOCAL_CLI_COMMAND_ORIGIN`; this guards that ADR-038 remains unchanged.

- [ ] **Step 3: Run the focused failing tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_capability_invocation_local_http_preflights \
  tests.test_http_capability_invocation_preflights.HttpCapabilityInvocationPreflightSurfaceTests.test_preflight_endpoint_returns_ready_preflight_response
```

Expected: the new test module fails because the route and service field do not exist yet; the existing CLI preflight test still passes.

---

## Task 2: Backend Reader, Route, And Wiring

**Files:**
- Modify: `branespace/app/server/capability_invocation_preflights.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Create: `branespace/surfaces/http/routes/capability_invocation_local_http_preflights.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Add the local HTTP app/server reader**

In `branespace/app/server/capability_invocation_preflights.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` and add this class after `AppCapabilityInvocationPreflightReader`:

```python
class AppLocalHttpCapabilityInvocationPreflightReader:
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
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                provider_id=provider_id,
                plugin_source_roots=self._plugin_source_roots,
            )
        )
```

Keep `AppCapabilityInvocationPreflightReader` unchanged so it continues to supply `LOCAL_CLI_COMMAND_ORIGIN`.

- [ ] **Step 2: Add the optional service field**

In `branespace/surfaces/http/contracts/services.py`, add this field to `HttpServices` near the existing preflight reader:

```python
    local_http_capability_invocation_preflight_reader: (
        CapabilityInvocationPreflightReader | None
    ) = None
```

If ruff prefers one line, accept the formatter result.

- [ ] **Step 3: Create the authenticated route**

Create `branespace/surfaces/http/routes/capability_invocation_local_http_preflights.py`:

```python
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from branespace.surfaces.http.application.dependencies import get_http_services
from branespace.surfaces.http.contracts.services import HttpServices
from branespace.surfaces.http.schemas.capability_invocation_preflights import (
    CapabilityInvocationPreflightResponse,
)

router = APIRouter(prefix="/api/v1", tags=["capability-invocations"])


@router.get(
    "/capability-invocations/local-http-preflight",
    response_model=CapabilityInvocationPreflightResponse,
)
def get_local_http_capability_invocation_preflight(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> CapabilityInvocationPreflightResponse:
    verifier = services.local_http_command_authority_verifier
    reader = services.local_http_capability_invocation_preflight_reader
    if verifier is None or reader is None:
        raise HTTPException(
            status_code=503,
            detail="Local HTTP capability invocation preflight service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)

    caller_plugin_id = require_query_string(request, "caller_plugin_id")
    capability_name = require_query_string(request, "capability_name")
    provider_id = optional_query_string(request, "provider_id")

    return CapabilityInvocationPreflightResponse.from_projection(
        reader.inspect_preflight(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            provider_id=provider_id,
        )
    )


def require_query_string(request: Request, field_name: str) -> str:
    value = request.query_params.get(field_name)
    if value is None or not value or value != value.strip():
        raise HTTPException(
            status_code=422,
            detail=f"{field_name} must not be empty or padded.",
        )
    return value


def optional_query_string(request: Request, field_name: str) -> str | None:
    value = request.query_params.get(field_name)
    if value is None:
        return None
    return require_query_string(request, field_name)
```

Do not read request bodies, `Idempotency-Key`, query `command_origin`, query payloads, or authority from anywhere except `Authorization`.

- [ ] **Step 4: Mount the route**

In `branespace/surfaces/http/application/asgi.py`, import the new router:

```python
from branespace.surfaces.http.routes.capability_invocation_local_http_preflights import (
    router as capability_invocation_local_http_preflights_router,
)
```

Then include it near the other capability invocation routes:

```python
    app.include_router(capability_invocation_local_http_preflights_router)
```

- [ ] **Step 5: Wire app/server composition**

In `branespace/app/server/main.py`, import the new reader:

```python
from branespace.app.server.capability_invocation_preflights import (
    AppCapabilityInvocationPreflightReader,
    AppLocalHttpCapabilityInvocationPreflightReader,
)
```

Then add this `HttpServices` field near `capability_invocation_preflight_reader`:

```python
        local_http_capability_invocation_preflight_reader=(
            AppLocalHttpCapabilityInvocationPreflightReader(
                app_home=app_home,
                plugin_source_roots=source_roots,
            )
        ),
```

- [ ] **Step 6: Run focused backend tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_http_capability_invocation_local_http_preflights \
  tests.test_http_capability_invocation_preflights \
  tests.test_http_capability_invocations
```

Expected: all tests pass. If route service-missing returns `401` instead of `503`, keep the explicit service-missing `503`; missing verifier or missing reader is a server composition problem, not an auth denial.

---

## Task 3: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Extend read-only route thinness coverage**

In `test_capability_invocation_http_routes_do_not_import_mutation_paths`, include the new route path:

```python
PACKAGE_ROOT
/ "surfaces"
/ "http"
/ "routes"
/ "capability_invocation_local_http_preflights.py"
```

Keep the forbidden import roots and forbidden symbols at least as strict as the existing preflight route. Add these forbidden symbols if absent:

```python
"reserve_command_idempotency",
"complete_command_idempotency",
"fail_command_idempotency",
"Idempotency-Key",
```

Do not add the new route to `test_http_surface_allows_only_explicit_mutating_routes`; it is a GET route and should not change the mutating route allowlist.

- [ ] **Step 2: Add an authority-before-query static guard**

Add a focused test near the HTTP route guards:

```python
    def test_local_http_preflight_route_verifies_authority_before_query_values(
        self,
    ) -> None:
        route_path = (
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "routes"
            / "capability_invocation_local_http_preflights.py"
        )
        source = route_path.read_text(encoding="utf-8")
        verify_index = source.index("verifier.verify")
        query_index = source.index("require_query_string")

        self.assertLess(verify_index, query_index)
        self.assertNotIn("Query(", source)
        self.assertNotIn("Idempotency-Key", source)
        self.assertNotIn("await request.json", source)
```

- [ ] **Step 3: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass and the mutating route allowlist remains unchanged.

---

## Task 4: Web Shell Fixed Probe Readiness

**Files:**
- Modify: `shell/web/src/contracts/capabilityInvocation.ts`
- Modify: `shell/web/src/bridge/capabilityInvocationClient.ts`
- Modify: `shell/web/src/host/CapabilityInvocationDogfood.tsx`
- Modify: `shell/web/src/styles/layout.css`
- Modify: `shell/web/README.md`

- [ ] **Step 1: Add bounded preflight parsing**

In `shell/web/src/contracts/capabilityInvocation.ts`, add:

```ts
export interface CapabilityInvocationPreflightResponse {
  commandName: string;
  commandOrigin: string;
  commandAllowed: boolean;
  commandReason: string;
  callerPluginId: string;
  capabilityName: string;
  requestedProviderId: string | null;
  preflightState: string;
  preflightReason: string;
  selectedProviderId: string | null;
  selectedProviderPluginId: string | null;
  selectedCapabilityName: string | null;
  selectedRiskClass: string | null;
  handlerReady: boolean | null;
}

export function parseCapabilityInvocationPreflightResponse(
  payload: unknown,
): CapabilityInvocationPreflightResponse {
  const record = requireRecord(payload, "capability invocation preflight response");
  return {
    commandName: requireString(record.command_name, "command_name"),
    commandOrigin: requireString(record.command_origin, "command_origin"),
    commandAllowed: requireBoolean(record.command_allowed, "command_allowed"),
    commandReason: requireString(record.command_reason, "command_reason"),
    callerPluginId: requireString(record.caller_plugin_id, "caller_plugin_id"),
    capabilityName: requireString(record.capability_name, "capability_name"),
    requestedProviderId: requireNullableString(
      record.requested_provider_id,
      "requested_provider_id",
    ),
    preflightState: requireString(record.preflight_state, "preflight_state"),
    preflightReason: requireString(record.preflight_reason, "preflight_reason"),
    selectedProviderId: requireNullableString(
      record.selected_provider_id,
      "selected_provider_id",
    ),
    selectedProviderPluginId: requireNullableString(
      record.selected_provider_plugin_id,
      "selected_provider_plugin_id",
    ),
    selectedCapabilityName: requireNullableString(
      record.selected_capability_name,
      "selected_capability_name",
    ),
    selectedRiskClass: requireNullableString(
      record.selected_risk_class,
      "selected_risk_class",
    ),
    handlerReady: requireNullableBoolean(record.handler_ready, "handler_ready"),
  };
}
```

Add helper functions near the existing parser helpers:

```ts
function requireBoolean(value: unknown, fieldName: string): boolean {
  if (typeof value !== "boolean") {
    throw new Error(`${fieldName} must be a boolean.`);
  }
  return value;
}

function requireNullableBoolean(value: unknown, fieldName: string): boolean | null {
  if (value === null || value === undefined) {
    return null;
  }
  return requireBoolean(value, fieldName);
}
```

- [ ] **Step 2: Add the fixed preflight bridge client**

In `shell/web/src/bridge/capabilityInvocationClient.ts`, import the new parser and add:

```ts
export async function preflightSystemProviderProbe(options: {
  authorityToken: string;
  apiBase?: string;
}): Promise<CapabilityInvocationPreflightResponse> {
  const authorityToken = requireUnpaddedHeaderValue(
    options.authorityToken,
    "authority token",
  );
  const query = new URLSearchParams({
    caller_plugin_id: SYSTEM_CALLER_PROBE_PLUGIN_ID,
    capability_name: SYSTEM_PROVIDER_PROBE_CAPABILITY,
    provider_id: SYSTEM_PROVIDER_PROBE_PROVIDER_ID,
  });
  const payload = await fetchJson<unknown>(
    `/api/v1/capability-invocations/local-http-preflight?${query.toString()}`,
    {
      apiBase: options.apiBase,
      headers: {
        Authorization: `Bearer ${authorityToken}`,
      },
    },
  );
  return parseCapabilityInvocationPreflightResponse(payload);
}
```

Also update the import at the top of the file:

```ts
import { fetchJson, postJson } from "./apiClient";
```

In `shell/web/src/bridge/apiClient.ts`, extend `JsonRequestOptions`:

```ts
export interface JsonRequestOptions {
  apiBase?: string;
  signal?: AbortSignal;
  headers?: Record<string, string>;
}
```

Merge caller-supplied headers into `fetchJson`:

```ts
      headers: {
        Accept: "application/json",
        ...options.headers,
      },
```

Keep the string `Authorization` out of `apiClient.ts`; only the fixed capability invocation client should pass that header.

- [ ] **Step 3: Update the dogfood control to fetch readiness**

In `shell/web/src/host/CapabilityInvocationDogfood.tsx`:

- import `createEffect`;
- import `preflightSystemProviderProbe`;
- add `CapabilityInvocationPreflightResponse` to the type import;
- add signals:

```ts
const [preflight, setPreflight] =
  createSignal<CapabilityInvocationPreflightResponse>();
const [preflightError, setPreflightError] = createSignal<string>();
const [preflightLoading, setPreflightLoading] = createSignal(false);
```

Add an effect that runs when authority becomes available:

```ts
createEffect(() => {
  const authorityToken = getCommandAuthorityToken();
  if (!authorityAvailable() || authorityToken === undefined) {
    setPreflight(undefined);
    setPreflightError(undefined);
    setPreflightLoading(false);
    return;
  }

  setPreflightLoading(true);
  setPreflightError(undefined);
  void preflightSystemProviderProbe({ authorityToken })
    .then((response) => {
      setPreflight(response);
    })
    .catch((caught) => {
      setPreflight(undefined);
      setPreflightError(invocationErrorMessage(caught));
    })
    .finally(() => {
      setPreflightLoading(false);
    });
});
```

Add:

```ts
const preflightReady = createMemo(
  () => preflight()?.preflightState === "ready",
);
```

Disable the invoke button with:

```tsx
disabled={!authorityAvailable() || !preflightReady() || preflightLoading() || running()}
```

Render bounded readiness details, for example state and reason. Do not add inputs, dropdowns, JSON editors, command history, retries, or lifecycle repair controls.

- [ ] **Step 4: Update shell docs**

In `shell/web/README.md`, update the trusted launch smoke flow to say that the capability probe first checks authenticated local HTTP readiness, then invokes the fixed probe when ready.

- [ ] **Step 5: Run shell checks**

Run:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected: both commands pass.

---

## Task 5: ADR Acceptance And Final Verification

**Files:**
- Modify: `docs/adr/ADR-044-authenticated-local-http-capability-invocation-preflight.md`

- [ ] **Step 1: Mark ADR-044 accepted after user approval**

Change:

```markdown
## Status

Proposed
```

to:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Run full verification**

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
- Web Shell typecheck passes;
- Web Shell build passes;
- `git diff --check` prints no whitespace errors.

- [ ] **Step 3: Manual smoke**

Use a disposable home. Prepare the provider and caller probes through the CLI, start the backend with a trusted shell URL, start Vite, and open the printed launch URL. Confirm:

- local node status is healthy;
- the capability probe readiness state becomes `ready`;
- the Invoke button is enabled only after readiness;
- clicking Invoke returns `completed`;
- `GET /api/v1/capability-invocations/traces?limit=20` shows one trace with `command_origin: local.http`;
- no extra idempotency rows or events are created by readiness checks alone.

- [ ] **Step 4: Commit**

Run:

```sh
git status --short
git add \
  docs/adr/ADR-044-authenticated-local-http-capability-invocation-preflight.md \
  branespace/app/server/capability_invocation_preflights.py \
  branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/routes/capability_invocation_local_http_preflights.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_capability_invocation_local_http_preflights.py \
  tests/test_http_capability_invocation_preflights.py \
  tests/test_architecture.py \
  shell/web/src/contracts/capabilityInvocation.ts \
  shell/web/src/bridge/capabilityInvocationClient.ts \
  shell/web/src/host/CapabilityInvocationDogfood.tsx \
  shell/web/src/styles/layout.css \
  shell/web/README.md
git commit -m "Add authenticated local HTTP invocation preflight"
```

Expected: one implementation commit after approval. If `layout.css` does not change, omit it from `git add`.

---

## Self-Review

- Spec coverage: ADR-044's authority, `local.http` subject, no payload, no idempotency, no mutation, missing database, Web Shell fixed-readiness, and non-goal constraints map to Tasks 1 through 5.
- Placeholder scan: no task uses placeholder language or asks for tests without concrete test shape.
- Type consistency: the backend reuses `CapabilityInvocationPreflightProjection` and `CapabilityInvocationPreflightResponse`; the shell adds `CapabilityInvocationPreflightResponse` as the browser-side camelCase view of the existing snake_case HTTP response.
- Boundary check: no kernel, data-layer, plugin catalog, command policy, provider invocation, idempotency semantics, or generic frontend command UI changes are planned.
