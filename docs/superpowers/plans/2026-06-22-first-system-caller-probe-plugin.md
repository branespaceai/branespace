# First System Caller Probe Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first repo-local first-party plugin that dogfoods runtime active caller requirement admission without provider invocation, routing, grants, settings, migrations, HTTP mutation, or frontend work.

**Architecture:** The implementation adds a normal source-catalog plugin under `plugins/system.caller_probe/` and proves it travels through source discovery, install, enable, activation preflight, activate, runtime loading, active caller requirement publication, and read-only runtime inspection. Runtime imports remain confined to `branespace.app.services.plugin_runtime`; the plugin runtime module receives the existing `RuntimeRegistrationContext` but contributes nothing. Active caller state remains process-local in `ActiveCapabilityRegistry`.

**Tech Stack:** Python 3.14, unittest, FastAPI TestClient for read-only HTTP inspection, existing branespace plugin lifecycle/runtime app services, SQLite test homes, ruff.

---

## File Structure

- Create `tests/test_system_caller_probe_plugin.py`
  - Owns ADR-026 dogfood tests for the real repo-local caller probe plugin.
  - Mirrors `tests/test_system_provider_probe_plugin.py` style and helpers.
- Create `plugins/system.caller_probe/plugin.json`
  - Normal source-catalog manifest declaring exactly one required capability and no provided capabilities.
- Create `plugins/system.caller_probe/caller_probe.py`
  - Minimal runtime registration module with a no-op `register(context)` function.
- No changes expected in kernel, app-service runtime loading, data-layer, HTTP route code, migrations, frontend, or package exports.

## Constants

Use these exact identities throughout:

```text
Plugin directory: plugins/system.caller_probe/
Plugin id: ai.branespace.system.caller_probe
Plugin name: System Caller Probe
Runtime module: caller_probe
Runtime entrypoint: caller_probe:register
Required capability name: system.provider_probe.observe
Provider probe plugin id: ai.branespace.system.provider_probe
Provider probe provider id: ai.branespace.system.provider_probe.default
```

---

## Task 1: Add Caller Probe Dogfood Tests

**Files:**
- Create: `tests/test_system_caller_probe_plugin.py`

- [ ] **Step 1: Write the failing test file**

Create `tests/test_system_caller_probe_plugin.py` with this complete content:

```python
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.server.main import create_server_app
from branespace.app.services.plugin_runtime import (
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
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import ManifestValidationPhase
from branespace.kernel.services.plugins.activation_preflight import (
    REQUIRED_CAPABILITY_UNAVAILABLE,
)
from branespace.kernel.services.plugins.manifest_loader import load_plugin_manifest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

CALLER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.caller_probe"
CALLER_MANIFEST_PATH = CALLER_PLUGIN_DIR / "plugin.json"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CALLER_RUNTIME_MODULE_NAME = "caller_probe"

PROVIDER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.provider_probe"
PROVIDER_MANIFEST_PATH = PROVIDER_PLUGIN_DIR / "plugin.json"
PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
PROVIDER_RUNTIME_MODULE_NAME = "provider_probe"

REQUIRED_CAPABILITY_NAME = "system.provider_probe.observe"


class SystemCallerProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_caller_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(CALLER_PLUGIN_ID, records_by_id)
        record = records_by_id[CALLER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), CALLER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Caller Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "caller_probe:register"})
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(record.manifest.capabilities.requires, (REQUIRED_CAPABILITY_NAME,))
        self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            CALLER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, CALLER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Caller Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "caller_probe:register"})
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(manifest.capabilities.requires, (REQUIRED_CAPABILITY_NAME,))
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_caller_probe_activation_without_provider_candidate_fails_inertly(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_caller_probe(app_home)

            activation = activate_plugin(
                home=app_home,
                plugin_id=CALLER_PLUGIN_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertFalse(activation.activated)
            self.assertTrue(activation.event_appended)
            self.assertEqual(activation.failure_code, REQUIRED_CAPABILITY_UNAVAILABLE)
            self.assertIn(
                f"required capability unavailable for {CALLER_PLUGIN_ID}: "
                f"{REQUIRED_CAPABILITY_NAME}.",
                activation.failure_detail,
            )
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_activation_with_provider_candidate_remains_inert(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            install_enable_activate_provider_probe(app_home)
            caller_activation = install_enable_activate_caller_probe(app_home)

            self.assertTrue(caller_activation.activated)
            self.assertFalse(caller_activation.already_activated)
            self.assertEqual(caller_activation.failure_code, None)
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_caller_probe_registers_active_requirement_after_explicit_activation(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(provider_result.provider_ids, (PROVIDER_ID,))
            self.assertIs(caller_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(caller_result.provider_ids, ())
            descriptors = runtime_result.active_capabilities.descriptors()
            self.assertEqual(len(descriptors), 1)
            descriptor = descriptors[0]
            self.assertEqual(descriptor.provider_id, PROVIDER_ID)
            self.assertEqual(descriptor.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(descriptor.capability_name, REQUIRED_CAPABILITY_NAME)
            self.assertIs(descriptor.risk_class, RiskClass.LOW)
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (CALLER_PLUGIN_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by_plugin(CALLER_PLUGIN_ID),
                (REQUIRED_CAPABILITY_NAME,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.provided_by_plugin(CALLER_PLUGIN_ID),
                (),
            )
            self.assertEqual(runtime_result.app_lifecycle_hooks, ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)
            self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_http_runtime_inspection_reports_loaded_without_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            provider_result = provider_probe_json_result(body["plugin_results"])
            caller_result = caller_probe_json_result(body["plugin_results"])
            self.assertFalse(body["started"])
            self.assertIsNone(body["app_lifecycle_ready_delivery"])
            self.assertEqual(provider_result["state"], "loaded")
            self.assertEqual(provider_result["provider_ids"], [PROVIDER_ID])
            self.assertEqual(caller_result["state"], "loaded")
            self.assertEqual(caller_result["provider_ids"], [])
            self.assertEqual(body["active_provider_count"], 1)
            self.assertEqual(
                body["active_providers"],
                [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PROVIDER_PLUGIN_ID,
                        "capability_name": REQUIRED_CAPABILITY_NAME,
                        "risk_class": "low",
                    }
                ],
            )
            self.assertEqual(body["app_lifecycle_hook_count"], 0)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_caller_probe_source_only_state_registers_no_active_requirement(self) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_enabled_but_not_activated_registers_no_active_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_caller_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_disabled_after_activation_registers_no_active_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            install_enable_activate_caller_probe(app_home)
            disable_plugin(
                home=app_home,
                plugin_id=CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertIs(caller_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)

    def test_caller_probe_missing_python_runtime_entrypoint_registers_no_requirement(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_probe_source_variant(plugin_source_root)
            write_caller_probe_source_variant(
                plugin_source_root,
                entrypoints={"web": "caller_probe.js"},
                runtime_source="raise AssertionError('caller_probe.py was imported')\n",
            )
            install_enable_activate_provider_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )
            install_enable_activate_caller_probe(
                app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            provider_result = provider_probe_load_result(runtime_result.plugin_results)
            caller_result = caller_probe_load_result(runtime_result.plugin_results)
            self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
            self.assertIs(
                caller_result.state,
                PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            )
            self.assertEqual(caller_result.provider_ids, ())
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(REQUIRED_CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertEqual(
                runtime_result.active_capabilities.required_by(REQUIRED_CAPABILITY_NAME),
                (),
            )
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_caller_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def install_enable_activate_caller_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
):
    install_enable_caller_probe(
        app_home,
        plugin_source_roots=plugin_source_roots,
    )
    return activate_plugin(
        home=app_home,
        plugin_id=CALLER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def install_enable_activate_provider_probe(
    app_home: Path,
    *,
    plugin_source_roots: tuple[Path, ...] = (PLUGIN_SOURCE_ROOT,),
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_provider_probe_source_variant(source_root: Path) -> Path:
    plugin_dir = source_root / "system.provider_probe"
    plugin_dir.mkdir(parents=True)

    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        PROVIDER_MANIFEST_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (plugin_dir / "provider_probe.py").write_text(
        (PROVIDER_PLUGIN_DIR / "provider_probe.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return manifest_path


def write_caller_probe_source_variant(
    source_root: Path,
    *,
    entrypoints: dict[str, str],
    runtime_source: str | None = None,
) -> Path:
    plugin_dir = source_root / "system.caller_probe"
    plugin_dir.mkdir(parents=True)

    manifest_data = json.loads(CALLER_MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_data["entrypoints"] = entrypoints
    manifest_path = plugin_dir / "plugin.json"
    manifest_path.write_text(
        json.dumps(manifest_data, indent=2) + "\n",
        encoding="utf-8",
    )

    runtime_path = plugin_dir / "caller_probe.py"
    runtime_path.write_text(
        runtime_source
        if runtime_source is not None
        else (CALLER_PLUGIN_DIR / "caller_probe.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    return manifest_path


def provider_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == PROVIDER_PLUGIN_ID)


def caller_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == CALLER_PLUGIN_ID)


def provider_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == PROVIDER_PLUGIN_ID)


def caller_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == CALLER_PLUGIN_ID)


def read_runtime_observation_event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            event.event_type
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_system_caller_probe_plugin -v
```

Expected: FAIL because `plugins/system.caller_probe/plugin.json` does not exist yet. The first failing/erroring tests should mention missing source record, missing manifest path, or source plugin not found for `ai.branespace.system.caller_probe`.

- [ ] **Step 3: Commit the RED tests**

Run:

```bash
git add tests/test_system_caller_probe_plugin.py
git commit -m "Add caller probe dogfood tests"
```

---

## Task 2: Add The System Caller Probe Plugin

**Files:**
- Create: `plugins/system.caller_probe/plugin.json`
- Create: `plugins/system.caller_probe/caller_probe.py`
- Test: `tests/test_system_caller_probe_plugin.py`

- [ ] **Step 1: Add the plugin manifest**

Create `plugins/system.caller_probe/plugin.json` with this exact content:

```json
{
  "id": "ai.branespace.system.caller_probe",
  "name": "System Caller Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "caller_probe:register"
  },
  "capabilities": {
    "provides": [],
    "requires": [
      "system.provider_probe.observe"
    ]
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

- [ ] **Step 2: Add the runtime registration module**

Create `plugins/system.caller_probe/caller_probe.py` with this exact content:

```python
from __future__ import annotations


def register(context):
    return None
```

- [ ] **Step 3: Run caller probe tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_system_caller_probe_plugin -v
```

Expected: PASS. Expected count: 10 tests.

- [ ] **Step 4: Run related runtime and provider probe tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_system_provider_probe_plugin tests.test_plugin_runtime_loading tests.test_http_plugins -v
```

Expected: PASS. This verifies the new caller probe does not regress the provider probe, runtime loading diagnostics, or read-only HTTP runtime inspection shape.

- [ ] **Step 5: Run architecture guardrails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS. This verifies top-level `plugins/` remains a source catalog, branespace source does not import `plugins.*`, HTTP remains read-only, and runtime imports remain confined to app-service runtime loading.

- [ ] **Step 6: Check no plugin cache files are staged**

Run:

```bash
git status --short --ignored=matching plugins/system.caller_probe
```

Expected: only tracked/unstaged source files should appear for `plugin.json` and `caller_probe.py`. If an ignored `__pycache__/` appears, leave it ignored and do not stage it.

- [ ] **Step 7: Commit**

Run:

```bash
git add plugins/system.caller_probe/plugin.json \
  plugins/system.caller_probe/caller_probe.py \
  tests/test_system_caller_probe_plugin.py
git commit -m "Add system caller probe plugin"
```

---

## Task 3: Final Verification And Scope Review

**Files:**
- No expected file edits unless verification reveals a focused bug.

- [ ] **Step 1: Run the full test suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 2: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected: both pass.

- [ ] **Step 3: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 4: Verify ADR-026 scope boundaries**

Run:

```bash
rg -n "@router\\.(post|put|patch|delete)" branespace/surfaces/http tests
rg -n "invoke_provider|route_capability|provider routing|execute_provider|PermissionBroker" plugins branespace/app branespace/surfaces/http tests/test_system_caller_probe_plugin.py
rg -n "grant_permission|permission-grants grant|kernel.permission_grants.grant" plugins/system.caller_probe branespace/app/services/plugin_runtime branespace/surfaces/http
rg -n "provide_capability|register_app_lifecycle_hook|record_observation|background|worker" plugins/system.caller_probe
rg -n '"provides": \\[\\]' plugins/system.caller_probe/plugin.json
rg -n '"requires": \\[' plugins/system.caller_probe/plugin.json
find plugins -maxdepth 1 -name "__init__.py" -print
git status --short --ignored=matching plugins/system.caller_probe
```

Expected:

- mutating HTTP decorator matches appear only in architecture test guard strings;
- no provider invocation, routing implementation, or permission broker decision path appears in the caller probe plugin, HTTP surface, or runtime app services;
- no permission grant command path appears in the caller probe plugin, plugin runtime service, or HTTP surface;
- no provider registration, lifecycle hook, runtime observation, background worker, or long-running work appears in the caller probe plugin;
- the manifest contains empty `provides` and one `requires` list;
- `find` prints nothing for top-level `plugins/__init__.py`;
- ignored `__pycache__/` entries, if any, remain unstaged.

- [ ] **Step 5: Inspect branch diff**

Run:

```bash
git diff main...HEAD --stat
git diff --name-status main...HEAD
```

Expected changed files:

```text
docs/adr/ADR-026-first-system-caller-probe-plugin.md
docs/superpowers/specs/2026-06-22-first-system-caller-probe-plugin-design.md
docs/superpowers/plans/2026-06-22-first-system-caller-probe-plugin.md
plugins/system.caller_probe/plugin.json
plugins/system.caller_probe/caller_probe.py
tests/test_system_caller_probe_plugin.py
```

No kernel, app-service, data-layer, HTTP route, migration, shell, or frontend code changes are expected.

---

## Review Checklist

Before merging, verify:

- ADR-026 is accepted and matches the implementation.
- The caller probe is explicitly activated only.
- Source discovery, install, enable, activation, and read-only HTTP inspection do not create grants, ask permission decisions, route capabilities, or invoke providers.
- Runtime loading is the only phase that imports `caller_probe.py`.
- Runtime loading reports the caller probe as loaded with no provider ids.
- Runtime loading records `ai.branespace.system.caller_probe` as an active plugin requiring `system.provider_probe.observe`.
- Active provider descriptors remain limited to provider runtime registrations.
- The caller probe plugin has no branespace internal imports.
- Top-level `plugins/` remains non-package source data.
- No provider routing, invocation, durable active caller table, provider event, settings validation, migration, lifecycle hook, runtime observation, HTTP mutation, or frontend work was added.
