# Mounted Runtime Startup Diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose process-local mounted runtime startup diagnostics through the existing runtime inspection read model.

**Architecture:** Runtime loading inspection stays a descriptor-only snapshot. `MountedPluginRuntime` becomes the dynamic process-local inspection source for startup state by projecting whether `app.lifecycle.ready` has been delivered and the per-hook delivery result. The existing HTTP `/api/v1/plugins/runtime` endpoint remains read-only and mirrors the transport-neutral projection; it does not trigger startup, persist state, invoke providers, or add new plugin authority.

**Tech Stack:** Python dataclasses, FastAPI/Pydantic response schemas, `unittest`, ruff.

---

### File Structure

- Modify `branespace/app/services/plugin_runtime/dtos.py`: add transport-neutral lifecycle delivery inspection DTOs and append startup diagnostic fields to `PluginRuntimeInspectionResult`.
- Modify `branespace/app/services/plugin_runtime/mount.py`: make `MountedPluginRuntime.runtime_inspection` return a dynamic projection with startup delivery diagnostics.
- Modify `branespace/app/services/plugin_runtime/__init__.py`: export the new DTO classes.
- Modify `branespace/app/server/plugin_runtime.py`: have `AppPluginRuntimeInspectionReader` read from `MountedPluginRuntime` rather than a stale construction-time snapshot, and project lifecycle delivery diagnostics to surface-neutral contracts.
- Modify `branespace/app/server/main.py`: pass the mounted runtime into `AppPluginRuntimeInspectionReader`.
- Modify `branespace/surfaces/http/contracts/plugins.py`: add lifecycle delivery projection dataclasses and fields to `PluginRuntimeInspectionProjection`.
- Modify `branespace/surfaces/http/schemas/plugins.py`: add Pydantic response models and fields for startup diagnostics.
- Modify `tests/test_plugin_runtime_loading.py`: assert the app-service mounted runtime projection changes from not-started to started after `start()`.
- Modify `tests/test_http_plugins.py`: assert `/api/v1/plugins/runtime` exposes not-started diagnostics before ASGI lifespan startup and started diagnostics after lifespan startup, including failure details.

### Task 1: App-Service Mounted Runtime Inspection

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/mount.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [ ] **Step 1: Write the failing app-service test**

Add assertions to the existing mounted runtime lifecycle test around `tests/test_plugin_runtime_loading.py:2235`:

```python
self.assertFalse(mounted.runtime_inspection.started)
self.assertIsNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)

delivery = mounted.start()

self.assertTrue(mounted.runtime_inspection.started)
self.assertIs(mounted.app_lifecycle_ready_delivery, delivery)
self.assertIsNotNone(mounted.runtime_inspection.app_lifecycle_ready_delivery)
self.assertEqual(
    mounted.runtime_inspection.app_lifecycle_ready_delivery.delivered_count,
    1,
)
self.assertEqual(
    mounted.runtime_inspection.app_lifecycle_ready_delivery.hook_results[0].state,
    "delivered",
)
```

- [ ] **Step 2: Run the focused test to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_load_and_mount_plugin_runtime_loads_without_starting_handlers
```

Expected: fail because `PluginRuntimeInspectionResult` has no `started` or `app_lifecycle_ready_delivery` field.

- [ ] **Step 3: Add DTOs and dynamic mounted projection**

In `branespace/app/services/plugin_runtime/dtos.py`, add:

```python
@dataclass(frozen=True)
class AppLifecycleHookDeliveryInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryInspectionResult:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryInspectionResult, ...]
```

Append these fields to `PluginRuntimeInspectionResult`:

```python
started: bool = False
app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryInspectionResult | None = None
```

In `branespace/app/services/plugin_runtime/mount.py`, import `replace` and the new DTOs, then update the property:

```python
@property
def runtime_inspection(self) -> PluginRuntimeInspectionResult:
    return replace(
        self._runtime_inspection,
        started=self.started,
        app_lifecycle_ready_delivery=lifecycle_signal_delivery_inspection_result(
            self._app_lifecycle_ready_delivery,
        ),
    )
```

Add helper functions:

```python
def lifecycle_signal_delivery_inspection_result(
    delivery: AppLifecycleSignalDeliveryResult | None,
) -> AppLifecycleSignalDeliveryInspectionResult | None:
    if delivery is None:
        return None
    return AppLifecycleSignalDeliveryInspectionResult(
        signal_name=delivery.signal_name,
        delivered_count=delivery.delivered_count,
        skipped_count=delivery.skipped_count,
        failed_count=delivery.failed_count,
        hook_results=tuple(
            AppLifecycleHookDeliveryInspectionResult(
                hook_id=result.hook_id,
                hook_plugin_id=result.hook_plugin_id,
                signal_name=result.signal_name,
                state=result.state.value,
                detail=result.detail,
            )
            for result in delivery.hook_results
        ),
    )
```

Export the new DTOs from `branespace/app/services/plugin_runtime/__init__.py`.

- [ ] **Step 4: Run the focused test to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_load_and_mount_plugin_runtime_loads_without_starting_handlers
```

Expected: pass.

### Task 2: Surface-Neutral and HTTP Projection

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `branespace/app/server/plugin_runtime.py`
- Modify: `branespace/app/server/main.py`
- Modify: `branespace/surfaces/http/contracts/plugins.py`
- Modify: `branespace/surfaces/http/schemas/plugins.py`

- [ ] **Step 1: Write failing HTTP projection assertions**

In `test_plugin_runtime_endpoint_reports_server_snapshot`, add these expected fields to the response:

```python
"started": False,
"app_lifecycle_ready_delivery": None,
```

In `test_server_lifespan_starts_mounted_plugin_runtime_once`, assert the response obtained inside `with TestClient(app)` includes:

```python
self.assertTrue(first_response.json()["started"])
self.assertEqual(
    first_response.json()["app_lifecycle_ready_delivery"],
    {
        "signal_name": "app.lifecycle.ready",
        "delivered_count": 1,
        "skipped_count": 0,
        "failed_count": 0,
        "hook_results": [
            {
                "hook_id": "startup",
                "hook_plugin_id": plugin_id,
                "signal_name": "app.lifecycle.ready",
                "state": "delivered",
                "detail": "delivered",
            }
        ],
    },
)
```

In `test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup`, assert the HTTP response includes `started == True`, `failed_count == 1`, and the first hook result has state `failed` with the bounded exception detail.

- [ ] **Step 2: Run focused HTTP tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_plugin_runtime_endpoint_reports_server_snapshot tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_starts_mounted_plugin_runtime_once tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup
```

Expected: fail because the HTTP contract/schema does not include startup diagnostics and the reader still holds a stale runtime snapshot.

- [ ] **Step 3: Add surface-neutral projection classes and reader mapping**

In `branespace/surfaces/http/contracts/plugins.py`, add:

```python
@dataclass(frozen=True)
class AppLifecycleHookDeliveryRuntimeProjection:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: str
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryRuntimeProjection:
    signal_name: str
    delivered_count: int
    skipped_count: int
    failed_count: int
    hook_results: tuple[AppLifecycleHookDeliveryRuntimeProjection, ...]
```

Append these fields to `PluginRuntimeInspectionProjection`:

```python
started: bool
app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryRuntimeProjection | None
```

In `branespace/app/server/plugin_runtime.py`, make `AppPluginRuntimeInspectionReader` accept `mounted_runtime: MountedPluginRuntime` and call `self._mounted_runtime.runtime_inspection` inside `inspect_runtime()`. Add helper mapping for `app_lifecycle_ready_delivery` and hook results.

In `branespace/app/server/main.py`, construct the reader with:

```python
plugin_runtime_inspection_reader=AppPluginRuntimeInspectionReader(
    mounted_runtime=mounted_runtime,
),
```

- [ ] **Step 4: Add HTTP response models**

In `branespace/surfaces/http/schemas/plugins.py`, add Pydantic response models for lifecycle hook delivery and signal delivery. Add `started` and `app_lifecycle_ready_delivery` to `PluginRuntimeInspectionResponse.from_projection()`.

- [ ] **Step 5: Run focused HTTP tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_plugin_runtime_endpoint_reports_server_snapshot tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_starts_mounted_plugin_runtime_once tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup
```

Expected: pass.

### Task 3: Full Verification and Commit

**Files:**
- Verify all modified files.
- Commit the plan and implementation as separate commits if the plan was not already committed before implementation.

- [ ] **Step 1: Run full unit tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 2: Run ruff check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run ruff format check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 4: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 5: Review diff for scope**

Run:

```bash
git diff --stat
git diff -- docs/superpowers/plans/2026-06-21-mounted-runtime-startup-diagnostics.md branespace/app/services/plugin_runtime/dtos.py branespace/app/services/plugin_runtime/mount.py branespace/app/services/plugin_runtime/__init__.py branespace/app/server/plugin_runtime.py branespace/app/server/main.py branespace/surfaces/http/contracts/plugins.py branespace/surfaces/http/schemas/plugins.py tests/test_plugin_runtime_loading.py tests/test_http_plugins.py
```

Expected: changes are limited to the planned diagnostics projection and tests.

- [ ] **Step 6: Commit**

Run:

```bash
git add docs/superpowers/plans/2026-06-21-mounted-runtime-startup-diagnostics.md branespace/app/services/plugin_runtime/dtos.py branespace/app/services/plugin_runtime/mount.py branespace/app/services/plugin_runtime/__init__.py branespace/app/server/plugin_runtime.py branespace/app/server/main.py branespace/surfaces/http/contracts/plugins.py branespace/surfaces/http/schemas/plugins.py tests/test_plugin_runtime_loading.py tests/test_http_plugins.py
git commit -m "Expose mounted runtime startup diagnostics"
```

Expected: one implementation commit after the plan commit.

### Scope Guardrails

- Do not add durable lifecycle delivery tables or `runtime_loaded` state.
- Do not invoke active providers or add provider routing.
- Do not trigger lifecycle delivery from read-only inspection.
- Do not add plugin-defined HTTP routes or mutation endpoints.
- Do not grant permissions, validate settings, start background supervisors, or add frontend behavior.
- Do not import plugin runtime modules outside `branespace/app/services/plugin_runtime`.
