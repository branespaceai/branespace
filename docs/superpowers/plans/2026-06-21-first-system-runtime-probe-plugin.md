# First System Runtime Probe Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first repo-local first-party runtime plugin, `ai.branespace.system.runtime_probe`, and prove it dogfoods the normal plugin lifecycle before recording one fixed runtime observation.

**Architecture:** The plugin lives only under the top-level `plugins/` source catalog and is loaded only by the existing `branespace.app.services.plugin_runtime` runtime loader after explicit install, enable, and activation. The plugin registers one `app.lifecycle.ready` hook and uses only `AppLifecycleSignalContext.record_observation()`; it adds no providers, migrations, settings schemas, HTTP routes, workers, bootstrap policy, or invocation path.

**Tech Stack:** Python plugin module, JSON plugin manifest, existing app-service plugin lifecycle commands, FastAPI `TestClient` lifespan checks, SQLite event store inspection, `unittest`, ruff.

---

### File Structure

- Create `tests/test_system_runtime_probe_plugin.py`: focused test file using the real repo-local `plugins/` source root and temporary local homes.
- Create `plugins/system.runtime_probe/plugin.json`: repo-local source manifest for the first diagnostic runtime plugin.
- Create `plugins/system.runtime_probe/runtime_probe.py`: plugin-local runtime registration entrypoint and ready hook.
- No changes to kernel, data-layer, HTTP route, runtime loader, activation, lifecycle, or server composition code are expected.
- Existing `tests/test_architecture.py` should remain unchanged and continue to enforce source catalog and runtime import boundaries.

### Task 1: Write All Failing Runtime Probe Tests

**Files:**
- Create: `tests/test_system_runtime_probe_plugin.py`
- Later create: `plugins/system.runtime_probe/plugin.json`
- Later create: `plugins/system.runtime_probe/runtime_probe.py`

- [ ] **Step 1: Write the focused test file**

Create `tests/test_system_runtime_probe_plugin.py`:

```python
from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.server.main import create_server_app
from branespace.app.services.plugin_runtime import (
    PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
    PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.plugins import ManifestValidationPhase
from branespace.kernel.services.plugins.manifest_loader import load_plugin_manifest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.runtime_probe"
MANIFEST_PATH = PLUGIN_DIR / "plugin.json"
PLUGIN_ID = "ai.branespace.system.runtime_probe"


class SystemRuntimeProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_runtime_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop("runtime_probe", None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PLUGIN_ID, records_by_id)
        record = records_by_id[PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Runtime Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "runtime_probe:register"})
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertNotIn("runtime_probe", sys.modules)

    def test_runtime_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PLUGIN_ID)
        self.assertEqual(manifest.name, "System Runtime Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "runtime_probe:register"})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_runtime_probe_records_one_observation_after_explicit_activation_and_lifespan(
        self,
    ) -> None:
        sys.modules.pop("runtime_probe", None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_runtime_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            probe_result = next(
                result for result in runtime_result.plugin_results if result.plugin_id == PLUGIN_ID
            )

            self.assertIs(probe_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(probe_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(len(runtime_result.app_lifecycle_hooks), 1)
            self.assertEqual(runtime_result.app_lifecycle_hooks[0].hook_plugin_id, PLUGIN_ID)
            self.assertEqual(runtime_result.app_lifecycle_hooks[0].hook_id, "ready")
            self.assertEqual(
                runtime_result.app_lifecycle_hooks[0].signal_name,
                "app.lifecycle.ready",
            )

            app_without_lifespan = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response_without_lifespan = TestClient(app_without_lifespan).get(
                "/api/v1/plugins/runtime"
            )

            self.assertEqual(response_without_lifespan.status_code, 200)
            self.assertFalse(app_without_lifespan.state.plugin_runtime.started)
            self.assertIsNone(response_without_lifespan.json()["app_lifecycle_ready_delivery"])
            self.assertEqual(read_runtime_probe_observation_events(app_home), ())

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            events = read_runtime_probe_observation_events(app_home)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["started"])
            self.assertEqual(response.json()["app_lifecycle_ready_delivery"]["delivered_count"], 1)
            self.assertEqual(response.json()["app_lifecycle_ready_delivery"]["failed_count"], 0)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
            self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
            self.assertEqual(events[0].actor_id, PLUGIN_ID)
            self.assertEqual(
                events[0].payload,
                {
                    "plugin_id": PLUGIN_ID,
                    "hook_id": "ready",
                    "signal_name": "app.lifecycle.ready",
                    "kind": "ready",
                    "data": {"probe": "app_lifecycle_ready"},
                },
            )

    def test_runtime_probe_source_only_state_records_no_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)

    def test_runtime_probe_enabled_but_not_activated_state_records_no_observation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            enable_plugin(home=app_home, plugin_id=PLUGIN_ID)

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)

    def test_runtime_probe_disabled_after_activation_records_no_observation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_runtime_probe(app_home)
            disable_plugin(home=app_home, plugin_id=PLUGIN_ID)

            runtime_json = observe_with_lifespan(app_home)

            self.assertEqual(read_runtime_probe_observation_events(app_home), ())
            probe_result = next(
                result
                for result in runtime_json["plugin_results"]
                if result["plugin_id"] == PLUGIN_ID
            )
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_hook_count"], 0)
            self.assertEqual(runtime_json["app_lifecycle_ready_delivery"]["delivered_count"], 0)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_runtime_probe(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    enable_plugin(home=app_home, plugin_id=PLUGIN_ID)
    activate_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )


def observe_with_lifespan(app_home: Path) -> dict:
    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    with TestClient(app) as client:
        response = client.get("/api/v1/plugins/runtime")
    return response.json()


def read_runtime_probe_observation_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_system_runtime_probe_plugin
```

Expected: the suite fails because `plugins/system.runtime_probe/plugin.json` does not exist and `ai.branespace.system.runtime_probe` cannot be source-discovered, installed, enabled, activated, or runtime-loaded.

### Task 2: Add The Minimal Runtime Probe Plugin

**Files:**
- Create: `plugins/system.runtime_probe/plugin.json`
- Create: `plugins/system.runtime_probe/runtime_probe.py`
- Test: `tests/test_system_runtime_probe_plugin.py`

- [ ] **Step 1: Add the plugin manifest**

Create `plugins/system.runtime_probe/plugin.json`:

```json
{
  "id": "ai.branespace.system.runtime_probe",
  "name": "System Runtime Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "runtime_probe:register"
  },
  "capabilities": {
    "provides": [],
    "requires": []
  },
  "brane_types": [],
  "relation_types": [],
  "event_types": [],
  "projections": [],
  "streams": [],
  "migrations": [],
  "settings_schema": {}
}
```

- [ ] **Step 2: Add the plugin runtime module**

Create `plugins/system.runtime_probe/runtime_probe.py`:

```python
from __future__ import annotations


def on_ready(context):
    context.record_observation(
        kind="ready",
        data={"probe": "app_lifecycle_ready"},
    )


def register(context):
    context.register_app_lifecycle_hook(
        hook_id="ready",
        signal_name="app.lifecycle.ready",
        handler=on_ready,
    )
```

- [ ] **Step 3: Run focused tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_system_runtime_probe_plugin
```

Expected: all tests in `tests.test_system_runtime_probe_plugin` pass.

### Task 3: Verification And Commit

**Files:**
- Verify all changed files.
- Commit implementation.

- [ ] **Step 1: Run architecture tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass, proving `plugins/` remains a source catalog and runtime loading remains confined.

- [ ] **Step 2: Run plugin/runtime focused regression suites**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_source_catalog tests.test_plugin_activation tests.test_plugin_runtime_loading tests.test_http_plugins
```

Expected: all selected plugin/runtime tests pass.

- [ ] **Step 3: Run full unit test suite**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 4: Run ruff check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 5: Run ruff format check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 6: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 7: Review final diff scope**

Run:

```bash
git diff --stat
git diff -- docs/adr/ADR-022-first-system-runtime-probe-plugin.md docs/superpowers/plans/2026-06-21-first-system-runtime-probe-plugin.md plugins/system.runtime_probe/plugin.json plugins/system.runtime_probe/runtime_probe.py tests/test_system_runtime_probe_plugin.py
```

Expected: implementation changes are limited to the accepted ADR status, this plan, the new runtime probe plugin, and focused tests.

- [ ] **Step 8: Commit the implementation**

Run:

```bash
git add docs/superpowers/plans/2026-06-21-first-system-runtime-probe-plugin.md plugins/system.runtime_probe/plugin.json plugins/system.runtime_probe/runtime_probe.py tests/test_system_runtime_probe_plugin.py
git commit -m "Add system runtime probe plugin"
```

Expected: one implementation commit after the accepted ADR and plan commits.

### Scope Guardrails

- Do not modify `plugins/core.settings`.
- Do not add `plugins/__init__.py`.
- Do not import `plugins` or `plugins.*` from branespace source.
- Do not add automatic install, enable, activate, bootstrap, or first-party policy.
- Do not add active capability providers.
- Do not add provider routing or invocation.
- Do not add plugin migrations or plugin-owned storage.
- Do not add settings schemas, settings validators, or settings writes.
- Do not add HTTP routes or mutating HTTP endpoints.
- Do not add jobs, runs, moves, event consumers, subscriptions, workers, frontend code, model providers, chat, memory, embeddings, channels, devices, or robotics.
