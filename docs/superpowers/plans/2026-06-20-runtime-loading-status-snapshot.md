# Runtime Loading Status Snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hold the process-local plugin runtime loading inspection result in app/server composition and report its counts through the existing read-only status checks.

**Architecture:** Runtime loading remains implemented only in `branespace/app/services/plugin_runtime`. `app/server` may call the app-service inspection helper during server composition and pass the resulting DTO into `app/runtime/status`. The HTTP surface remains unchanged and continues to depend only on the existing `StatusReader` protocol.

**Tech Stack:** Python 3.14, dataclasses/DTOs, FastAPI TestClient for HTTP tests, unittest, ruff.

---

## File Structure

- Modify `branespace/app/runtime/status.py`: accept an optional `PluginRuntimeInspectionResult` in `local_status_service`, `local_kernel_status`, and `LocalNodeStatusProbe`; report real runtime-loaded and active-provider counts from that snapshot when present.
- Modify `branespace/app/server/main.py`: call `inspect_plugin_runtime_loading()` once during `create_server_app()` and pass the snapshot to `local_status_service()`.
- Modify `tests/test_local_status.py`: cover pure status projection behavior with an explicit runtime inspection snapshot.
- Modify `tests/test_http_status.py`: cover server composition loading an activated runtime fixture once and reporting the snapshot through `/api/v1/status`.

Do not modify `branespace/surfaces/http`, add a new endpoint, add durable runtime state, add provider routing, or introduce lifecycle hooks.

---

### Task 1: Status Checks Read Optional Runtime Inspection Snapshot

**Files:**
- Modify: `tests/test_local_status.py`
- Modify: `branespace/app/runtime/status.py`

- [ ] **Step 1: Write the failing status projection test**

Add a test to `LocalStatusTests` in `tests/test_local_status.py` that constructs a `PluginRuntimeInspectionResult` with one loaded plugin, one skipped plugin, one provider-validation failure, and two active providers, then passes it to `local_kernel_status(...)`.

The assertions must check:

- `runtime-loaded plugins` detail is `1 loaded, 1 skipped not activated, 0 skipped no runtime entrypoint, 0 failed import, 0 failed entrypoint, 1 failed provider validation`
- `active capability providers` detail is `2 active providers`
- both checks remain `pass`

- [ ] **Step 2: Run the focused test and verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_status.LocalStatusTests.test_status_reports_runtime_loading_snapshot_counts
```

Expected: failure because `local_kernel_status()` does not accept a `runtime_inspection` keyword yet.

- [ ] **Step 3: Implement optional runtime inspection in status composition**

In `branespace/app/runtime/status.py`:

- import `PluginRuntimeInspectionResult`
- add `runtime_inspection: PluginRuntimeInspectionResult | None = None` to `local_status_service()`, `local_kernel_status()`, and `LocalNodeStatusProbe.__init__()`
- store the snapshot on the probe
- change `runtime_loaded_plugins_check()` to accept the optional snapshot
- change `active_capability_providers_check()` to accept the optional snapshot

When no snapshot is present, preserve existing details:

- `0 runtime loaded`
- `0 active providers`

When a snapshot is present, format runtime detail exactly as the test expects and format active providers using `runtime_inspection.active_provider_count`.

- [ ] **Step 4: Run focused local status tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_status
```

Expected: all local status tests pass.

- [ ] **Step 5: Commit Task 1**

Run:

```bash
git add branespace/app/runtime/status.py tests/test_local_status.py
git commit -m "Report runtime inspection in status checks"
```

---

### Task 2: Server Composition Publishes One Runtime Inspection Snapshot

**Files:**
- Modify: `tests/test_http_status.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Write the failing server composition test**

Add a test to `HttpStatusSurfaceTests` in `tests/test_http_status.py` that:

- creates a temporary app home and plugin source root
- writes an activated plugin manifest with a Python entrypoint
- writes a runtime module whose `register(context)` stages one active provider
- installs/enables the plugin lifecycle row and appends a matching activation-success event
- creates the server app with `plugin_source_roots=(plugin_source_root,)`
- calls `GET /api/v1/status`
- asserts the status body includes:
  - `{"name": "runtime-loaded plugins", "state": "pass", "detail": "1 loaded, 0 skipped not activated, 0 skipped no runtime entrypoint, 0 failed import, 0 failed entrypoint, 0 failed provider validation"}`
  - `{"name": "active capability providers", "state": "pass", "detail": "1 active provider"}`

- [ ] **Step 2: Run the focused HTTP test and verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_status.HttpStatusSurfaceTests.test_server_status_endpoint_reports_runtime_loading_snapshot
```

Expected: failure because server status still reports placeholder details.

- [ ] **Step 3: Implement server composition snapshot**

In `branespace/app/server/main.py`:

- import `inspect_plugin_runtime_loading` from `branespace.app.services.plugin_runtime`
- in `create_server_app()`, after `source_roots = tuple(plugin_source_roots)`, call:

```python
runtime_inspection = inspect_plugin_runtime_loading(
    home=app_home,
    plugin_source_roots=source_roots,
)
```

- pass `runtime_inspection=runtime_inspection` into `local_status_service(...)`

Do not pass the snapshot to HTTP services separately and do not expose a new endpoint.

- [ ] **Step 4: Run focused HTTP status tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_status
```

Expected: all HTTP status tests pass.

- [ ] **Step 5: Commit Task 2**

Run:

```bash
git add branespace/app/server/main.py tests/test_http_status.py
git commit -m "Load runtime inspection during server composition"
```

---

### Task 3: Final Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 2: Run focused status/runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_status tests.test_http_status tests.test_plugin_runtime_loading tests.test_capability_registry
```

Expected: all focused tests pass.

- [ ] **Step 3: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 4: Run quality gates**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all pass.
