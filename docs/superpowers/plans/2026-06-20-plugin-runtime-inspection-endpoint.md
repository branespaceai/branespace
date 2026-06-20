# Plugin Runtime Inspection Endpoint Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose the process-local plugin runtime loading inspection snapshot through a read-only HTTP endpoint.

**Architecture:** Runtime loading still happens once in `branespace/app/server/main.py` through `branespace/app/services/plugin_runtime`. The HTTP surface receives only a transport-neutral reader projection over the already-created `PluginRuntimeInspectionResult`; requests to the new endpoint must not import plugin runtime code or refresh the snapshot. The endpoint is diagnostic only and does not add routing, invocation, durable runtime state, provider tables, lifecycle hooks, or plugin-defined routes.

**Tech Stack:** Python 3.14, dataclasses, FastAPI TestClient, Pydantic response schemas, unittest, ruff.

---

## File Structure

- Modify `branespace/surfaces/http/contracts/plugins.py`: add runtime inspection projection dataclasses and a `PluginRuntimeInspectionReader` protocol.
- Modify `branespace/surfaces/http/schemas/plugins.py`: add response schemas that serialize runtime inspection projections.
- Modify `branespace/surfaces/http/contracts/services.py`: add an optional `plugin_runtime_inspection_reader`.
- Modify `branespace/surfaces/http/routes/plugins.py`: add `GET /api/v1/plugins/runtime`.
- Create `branespace/app/server/plugin_runtime.py`: map `PluginRuntimeInspectionResult` into HTTP projection dataclasses.
- Modify `branespace/app/server/main.py`: provide an `AppPluginRuntimeInspectionReader` backed by the existing startup snapshot.
- Modify `tests/test_http_plugins.py`: prove the endpoint reads the server composition snapshot and repeated requests do not reload plugin runtime code.

The current runtime inspection DTO exposes source roots and source diagnostic counts, not full source error/conflict rows. This endpoint must expose those existing fields only. Adding source diagnostic detail to the app-service DTO is out of scope for this plan.

---

### Task 1: Add Runtime Inspection HTTP Projection Contract

**Files:**
- Modify: `branespace/surfaces/http/contracts/plugins.py`
- Modify: `branespace/surfaces/http/contracts/services.py`

- [ ] **Step 1: Add projection dataclasses and reader protocol**

In `branespace/surfaces/http/contracts/plugins.py`, add:

```python
@dataclass(frozen=True)
class PluginRuntimeLoadProjection:
    plugin_id: str
    state: str
    detail: str
    provider_ids: tuple[str, ...]


@dataclass(frozen=True)
class ActiveProviderRuntimeProjection:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class PluginRuntimeInspectionProjection:
    source_roots: tuple[str, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    plugin_results: tuple[PluginRuntimeLoadProjection, ...]
    active_providers: tuple[ActiveProviderRuntimeProjection, ...]


class PluginRuntimeInspectionReader(Protocol):
    def inspect_runtime(self) -> PluginRuntimeInspectionProjection: ...
```

- [ ] **Step 2: Add the optional HTTP service**

In `branespace/surfaces/http/contracts/services.py`, import `PluginRuntimeInspectionReader` and add:

```python
plugin_runtime_inspection_reader: PluginRuntimeInspectionReader | None = None
```

Do not import `branespace.app.services.plugin_runtime` into `branespace/surfaces/http`.

---

### Task 2: Add Failing Runtime Endpoint Test

**Files:**
- Modify: `tests/test_http_plugins.py`

- [ ] **Step 1: Write the failing integration test**

Add `test_plugin_runtime_endpoint_reports_server_snapshot` to `HttpPluginSurfaceTests`.

The test must:

- create a temporary app home and plugin source root;
- write one plugin manifest with Python entrypoint `activated_runtime:register`;
- declare the plugin provides `model.chat.infer`;
- write runtime code that increments a marker file and stages one provider descriptor;
- install, enable, and activate the plugin;
- create the server app with `plugin_source_roots=(plugin_source_root,)`;
- call `GET /api/v1/plugins/runtime` twice;
- assert both responses are `200`;
- assert the marker count is `1`;
- assert the response body contains the runtime inspection snapshot:

```python
{
    "source_roots": [str(plugin_source_root)],
    "source_error_count": 0,
    "source_conflict_count": 0,
    "lifecycle_error": None,
    "activation_error": None,
    "loaded_plugin_count": 1,
    "skipped_not_activated_count": 0,
    "skipped_no_runtime_entrypoint_count": 0,
    "failed_import_count": 0,
    "failed_entrypoint_count": 0,
    "failed_provider_validation_count": 0,
    "active_provider_count": 1,
    "plugin_results": [
        {
            "plugin_id": plugin_id,
            "state": "loaded",
            "detail": "runtime loaded",
            "provider_ids": ["fixture.chat.default"],
        }
    ],
    "active_providers": [
        {
            "provider_id": "fixture.chat.default",
            "provider_plugin_id": plugin_id,
            "capability_name": "model.chat.infer",
            "risk_class": "low",
        }
    ],
}
```

- [ ] **Step 2: Run the focused test and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_plugin_runtime_endpoint_reports_server_snapshot
```

Expected: failure because `/api/v1/plugins/runtime` does not exist yet.

---

### Task 3: Implement Snapshot Projection And Read-Only Route

**Files:**
- Create: `branespace/app/server/plugin_runtime.py`
- Modify: `branespace/app/server/main.py`
- Modify: `branespace/surfaces/http/schemas/plugins.py`
- Modify: `branespace/surfaces/http/routes/plugins.py`

- [ ] **Step 1: Implement app/server projection mapping**

Create `branespace/app/server/plugin_runtime.py` with an `AppPluginRuntimeInspectionReader` that stores a `PluginRuntimeInspectionResult` snapshot and returns a `PluginRuntimeInspectionProjection`.

Map:

- `Path` source roots to `str`;
- runtime load state enum values to strings via `result.state.value`;
- provider IDs exactly as carried by the app-service DTO;
- active provider descriptor fields exactly as carried by the app-service DTO.

- [ ] **Step 2: Wire the snapshot reader during server composition**

In `branespace/app/server/main.py`, import `AppPluginRuntimeInspectionReader` and add:

```python
plugin_runtime_inspection_reader=AppPluginRuntimeInspectionReader(
    runtime_inspection=runtime_inspection,
),
```

to `HttpServices(...)`.

- [ ] **Step 3: Add response schemas**

In `branespace/surfaces/http/schemas/plugins.py`, add Pydantic response models:

- `PluginRuntimeLoadResponse`
- `ActiveProviderRuntimeResponse`
- `PluginRuntimeInspectionResponse`

Each model must have a `from_projection(...)` classmethod matching the existing schema style.

- [ ] **Step 4: Add the read-only route**

In `branespace/surfaces/http/routes/plugins.py`, add:

```python
@router.get("/plugins/runtime", response_model=PluginRuntimeInspectionResponse)
def get_plugin_runtime(
    services: Annotated[HttpServices, Depends(get_http_services)],
) -> PluginRuntimeInspectionResponse:
    reader = services.plugin_runtime_inspection_reader
    if reader is None:
        raise HTTPException(
            status_code=503,
            detail="Plugin runtime inspection service was not configured.",
        )
    return PluginRuntimeInspectionResponse.from_projection(reader.inspect_runtime())
```

Do not call `inspect_plugin_runtime_loading()` from the route or any `branespace/surfaces/http` module.

- [ ] **Step 5: Run focused HTTP plugin tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins
```

Expected: all HTTP plugin tests pass.

- [ ] **Step 6: Commit Tasks 1-3**

Run:

```bash
git add branespace/app/server/main.py branespace/app/server/plugin_runtime.py branespace/surfaces/http/contracts/plugins.py branespace/surfaces/http/contracts/services.py branespace/surfaces/http/routes/plugins.py branespace/surfaces/http/schemas/plugins.py tests/test_http_plugins.py
git commit -m "Expose plugin runtime inspection endpoint"
```

---

### Task 4: Architecture And Final Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run architecture tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 2: Run focused runtime/status/plugin tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins tests.test_plugin_runtime_loading tests.test_http_status tests.test_local_status
```

Expected: all focused tests pass.

- [ ] **Step 3: Run full test suite**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 4: Run quality gates**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all pass.
