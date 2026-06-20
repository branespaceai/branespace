# Plugin List Runtime Snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the existing plugin list `runtime_loaded` field reflect the process-local runtime inspection snapshot created during server composition.

**Architecture:** Keep runtime loading owned by `branespace/app/services/plugin_runtime` and app/server composition. The plugin list app service accepts an optional set of runtime-loaded plugin IDs rather than importing the runtime inspection DTO. The HTTP surface remains unchanged: `/api/v1/plugins` uses its existing response schema and does not trigger runtime loading on request.

**Tech Stack:** Python 3.14, dataclasses, FastAPI TestClient, unittest, ruff.

---

## File Structure

- Modify `branespace/app/services/plugins/queries.py`: add an optional `runtime_loaded_plugin_ids` input to `list_plugins()` and set each `PluginListEntry.runtime_loaded` from that set.
- Modify `branespace/app/server/plugin_list.py`: let `AppPluginListReader` receive `runtime_loaded_plugin_ids` and pass them into `list_plugins()`.
- Modify `branespace/app/server/main.py`: derive loaded plugin IDs from the already-created `PluginRuntimeInspectionResult` and pass them to `AppPluginListReader`.
- Modify `tests/test_http_plugins.py`: add an integration test proving `/api/v1/plugins` reports `runtime_loaded=True` for a runtime-loaded plugin and does not reload runtime code per request.

Do not add a new endpoint, durable runtime state, provider table, provider routing, provider invocation, lifecycle hooks, or HTTP mutation.

---

### Task 1: Plugin List Uses Runtime-Loaded Plugin IDs

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `branespace/app/services/plugins/queries.py`
- Modify: `branespace/app/server/plugin_list.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Write the failing HTTP integration test**

Add `test_plugins_endpoint_reports_runtime_loaded_from_server_snapshot` to `HttpPluginSurfaceTests` in `tests/test_http_plugins.py`.

The test must:

- create a temporary app home and plugin source root;
- create one activated plugin with Python entrypoint `activated_runtime:register`;
- declare the plugin provides `model.chat.infer`;
- write runtime code that increments a marker file and stages one provider descriptor;
- install, enable, and activate the plugin using existing app services or lifecycle helpers;
- create the server app with `plugin_source_roots=(plugin_source_root,)`;
- call `GET /api/v1/plugins` twice;
- assert both responses are `200`;
- assert the marker count is `1`, proving server composition loaded once and `/plugins` did not reload runtime code per request;
- assert the plugin entry includes `"runtime_loaded": True`.

- [ ] **Step 2: Run the focused test and verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_plugins_endpoint_reports_runtime_loaded_from_server_snapshot
```

Expected: failure because `/api/v1/plugins` still reports `"runtime_loaded": False`.

- [ ] **Step 3: Implement plugin list app-service support**

In `branespace/app/services/plugins/queries.py`:

- add `runtime_loaded_plugin_ids: Iterable[str] = ()` to `list_plugins()`;
- convert it once to `runtime_loaded_plugin_ids = frozenset(runtime_loaded_plugin_ids)`;
- pass that set to `plugin_list_entry(...)`;
- add `runtime_loaded_plugin_ids: frozenset[str]` to `plugin_list_entry(...)`;
- set `runtime_loaded=plugin_id in runtime_loaded_plugin_ids` on the returned `PluginListEntry`.

Default behavior must remain unchanged when the argument is omitted.

- [ ] **Step 4: Implement server wiring from existing runtime snapshot**

In `branespace/app/server/plugin_list.py`:

- add `runtime_loaded_plugin_ids: Iterable[str] = ()` to `AppPluginListReader.__init__()`;
- store it as a tuple;
- pass it to `list_plugins(...)`.

In `branespace/app/server/main.py`:

- import `PluginRuntimeInspectionResult` and `PluginRuntimeLoadState` from `branespace.app.services.plugin_runtime`;
- add a helper:

```python
def runtime_loaded_plugin_ids(
    runtime_inspection: PluginRuntimeInspectionResult,
) -> tuple[str, ...]:
    return tuple(
        result.plugin_id
        for result in runtime_inspection.plugin_results
        if result.state is PluginRuntimeLoadState.LOADED
    )
```

- pass `runtime_loaded_plugin_ids=runtime_loaded_plugin_ids(runtime_inspection)` into `AppPluginListReader(...)`.

- [ ] **Step 5: Run focused HTTP plugin tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_plugins
```

Expected: all HTTP plugin tests pass.

- [ ] **Step 6: Commit Task 1**

Run:

```bash
git add branespace/app/services/plugins/queries.py branespace/app/server/plugin_list.py branespace/app/server/main.py tests/test_http_plugins.py
git commit -m "Report runtime loaded plugins in plugin list"
```

---

### Task 2: Final Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 2: Run focused plugin/runtime/status tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_plugins tests.test_plugin_runtime_loading tests.test_http_status tests.test_local_status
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
