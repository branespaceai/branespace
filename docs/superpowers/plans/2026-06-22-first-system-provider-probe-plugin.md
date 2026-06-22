# First System Provider Probe Plugin Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first repo-local first-party plugin that dogfoods runtime active provider descriptor admission without provider invocation, routing, grants, settings, migrations, HTTP mutation, or frontend work.

**Final review correction:** ADR-025 final branch review added two
provider-probe-specific negative dogfood tests after the original implementation
plan was written. The embedded initial test-file snippet below is therefore
historical and incomplete: the final test file also covers a provider-probe
source variant with no Python runtime entrypoint and a provider-probe source
variant whose manifest-declared capability does not match the runtime provider
descriptor. The expected provider-probe test count is now 10 tests.

**Architecture:** The implementation adds a normal source-catalog plugin under `plugins/system.provider_probe/` and proves it travels through source discovery, install, enable, activate, runtime loading, validation, and read-only runtime inspection. Runtime imports remain confined to `branespace.app.services.plugin_runtime`; the plugin runtime module receives only the existing `RuntimeRegistrationContext` and contributes one active provider descriptor. Active provider state remains process-local and inspectable only through existing runtime inspection.

**Tech Stack:** Python 3.14, unittest, FastAPI TestClient for read-only HTTP inspection, existing branespace plugin lifecycle/runtime app services, SQLite test homes, ruff.

---

## File Structure

- Create `tests/test_system_provider_probe_plugin.py`
  - Owns ADR-025 dogfood tests for the real repo-local provider probe plugin.
  - Mirrors `tests/test_system_runtime_probe_plugin.py` style and helpers.
- Create `plugins/system.provider_probe/plugin.json`
  - Normal source-catalog manifest declaring exactly one low-risk provided capability.
- Create `plugins/system.provider_probe/provider_probe.py`
  - Minimal runtime registration module that calls `context.provide_capability(...)`.
- No changes expected in kernel, app-service runtime loading, data-layer, HTTP route code, migrations, frontend, or package exports.

## Constants

Use these exact identities throughout:

```text
Plugin directory: plugins/system.provider_probe/
Plugin id: ai.branespace.system.provider_probe
Plugin name: System Provider Probe
Runtime module: provider_probe
Runtime entrypoint: provider_probe:register
Capability name: system.provider_probe.observe
Provider id: ai.branespace.system.provider_probe.default
Risk class: low
```

---

## Task 1: Add Provider Probe Dogfood Tests

**Files:**
- Create: `tests/test_system_provider_probe_plugin.py`

- [ ] **Step 1: Write the initial failing test file**

Create the initial RED version of `tests/test_system_provider_probe_plugin.py`
from the historical snippet below. The final accepted branch extends this file
with the two ADR-025-specific negative dogfood tests described in the final
review correction above; do not treat this embedded snippet as the final
complete test file.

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
from branespace.kernel.services.plugins.manifest_loader import load_plugin_manifest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.provider_probe"
MANIFEST_PATH = PLUGIN_DIR / "plugin.json"
PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CAPABILITY_NAME = "system.provider_probe.observe"
RUNTIME_MODULE_NAME = "provider_probe"


class SystemProviderProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_provider_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PLUGIN_ID, records_by_id)
        record = records_by_id[PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Provider Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(record.manifest.entrypoints, {"python": "provider_probe:register"})
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertEqual(len(record.manifest.capabilities.provides), 1)
        provided = record.manifest.capabilities.provides[0]
        self.assertEqual(provided.name, CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.LOW)
        self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PLUGIN_ID)
        self.assertEqual(manifest.name, "System Provider Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "provider_probe:register"})
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.LOW)
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_provider_probe_registers_one_active_provider_after_explicit_activation(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            probe_result = provider_probe_load_result(runtime_result.plugin_results)
            self.assertIs(probe_result.state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(probe_result.provider_ids, (PROVIDER_ID,))
            self.assertEqual(runtime_result.app_lifecycle_hooks, ())
            descriptors = runtime_result.active_capabilities.descriptors()
            self.assertEqual(len(descriptors), 1)
            descriptor = descriptors[0]
            self.assertEqual(descriptor.provider_id, PROVIDER_ID)
            self.assertEqual(descriptor.provider_plugin_id, PLUGIN_ID)
            self.assertEqual(descriptor.capability_name, CAPABILITY_NAME)
            self.assertIs(descriptor.risk_class, RiskClass.LOW)
            self.assertEqual(
                runtime_result.active_capabilities.providers_for(CAPABILITY_NAME),
                (PROVIDER_ID,),
            )
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_activation_without_runtime_loading_does_not_import_runtime(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            install_enable_activate_provider_probe(app_home)

            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_provider_probe_http_runtime_inspection_reports_provider_without_start_work(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            body = response.json()
            probe_result = provider_probe_json_result(body["plugin_results"])
            self.assertFalse(body["started"])
            self.assertIsNone(body["app_lifecycle_ready_delivery"])
            self.assertEqual(probe_result["state"], "loaded")
            self.assertEqual(probe_result["provider_ids"], [PROVIDER_ID])
            self.assertEqual(body["active_provider_count"], 1)
            self.assertEqual(
                body["active_providers"],
                [
                    {
                        "provider_id": PROVIDER_ID,
                        "provider_plugin_id": PLUGIN_ID,
                        "capability_name": CAPABILITY_NAME,
                        "risk_class": "low",
                    }
                ],
            )
            self.assertEqual(body["app_lifecycle_hook_count"], 0)
            self.assertEqual(read_runtime_observation_event_types(app_home), ())

    def test_provider_probe_source_only_state_registers_no_provider(self) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_enabled_but_not_activated_state_registers_no_provider(
        self,
    ) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)

    def test_provider_probe_disabled_after_activation_registers_no_provider(self) -> None:
        sys.modules.pop(RUNTIME_MODULE_NAME, None)
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_provider_probe(app_home)
            disable_plugin(
                home=app_home,
                plugin_id=PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            runtime_json = inspect_without_lifespan(app_home)

            probe_result = provider_probe_json_result(runtime_json["plugin_results"])
            self.assertEqual(probe_result["state"], "skipped_not_activated")
            self.assertEqual(probe_result["provider_ids"], [])
            self.assertEqual(runtime_json["loaded_plugin_count"], 0)
            self.assertEqual(runtime_json["active_provider_count"], 0)
            self.assertEqual(runtime_json["active_providers"], [])
            self.assertEqual(read_runtime_observation_event_types(app_home), ())
            self.assertNotIn(RUNTIME_MODULE_NAME, sys.modules)


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_provider_probe(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=PLUGIN_ID,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def inspect_without_lifespan(app_home: Path) -> dict:
    app = create_server_app(
        app_home=app_home,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    response = TestClient(app).get("/api/v1/plugins/runtime")
    return response.json()


def provider_probe_load_result(plugin_results):
    return next(result for result in plugin_results if result.plugin_id == PLUGIN_ID)


def provider_probe_json_result(plugin_results):
    return next(result for result in plugin_results if result["plugin_id"] == PLUGIN_ID)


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
.venv/bin/python -m unittest tests.test_system_provider_probe_plugin -v
```

Expected: FAIL because `plugins/system.provider_probe/plugin.json` does not exist yet. The first failing/erroring tests should mention missing source record or missing manifest path for `ai.branespace.system.provider_probe`.

---

## Task 2: Add The System Provider Probe Plugin

**Files:**
- Create: `plugins/system.provider_probe/plugin.json`
- Create: `plugins/system.provider_probe/provider_probe.py`
- Test: `tests/test_system_provider_probe_plugin.py`

- [ ] **Step 1: Add the plugin manifest**

Create `plugins/system.provider_probe/plugin.json` with this exact content:

```json
{
  "id": "ai.branespace.system.provider_probe",
  "name": "System Provider Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "provider_probe:register"
  },
  "capabilities": {
    "provides": [
      {
        "name": "system.provider_probe.observe",
        "risk_class": "low"
      }
    ],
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

- [ ] **Step 2: Add the runtime registration module**

Create `plugins/system.provider_probe/provider_probe.py` with this exact content:

```python
from __future__ import annotations


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.provider_probe.default",
        capability_name="system.provider_probe.observe",
        risk_class="low",
    )
```

- [ ] **Step 3: Run provider probe tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_system_provider_probe_plugin -v
```

Expected: PASS. Expected count: 10 tests after adding the two
ADR-025-specific negative provider-probe source-variant tests.

- [ ] **Step 4: Run related runtime and HTTP runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_http_plugins tests.test_system_runtime_probe_plugin -v
```

Expected: PASS. This verifies existing runtime provider validation, HTTP runtime inspection shape, and the existing lifecycle runtime probe still work after adding a second repo-local runtime plugin.

- [ ] **Step 5: Run architecture guardrails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS. This verifies top-level `plugins/` remains a source catalog, branespace source does not import `plugins.*`, HTTP remains read-only, and runtime imports remain confined to app-service runtime loading.

- [ ] **Step 6: Check no plugin cache files are staged**

Run:

```bash
git status --short --ignored=matching plugins/system.provider_probe
```

Expected: only tracked/unstaged source files should appear for `plugin.json` and `provider_probe.py`. If an ignored `__pycache__/` appears, leave it ignored and do not stage it.

- [ ] **Step 7: Commit**

Run:

```bash
git add plugins/system.provider_probe/plugin.json \
  plugins/system.provider_probe/provider_probe.py \
  tests/test_system_provider_probe_plugin.py
git commit -m "Add system provider probe plugin"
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

- [ ] **Step 4: Verify ADR-025 scope boundaries**

Run:

```bash
rg -n "@router\\.(post|put|patch|delete)" branespace/surfaces/http tests
rg -n "invoke_provider|route_capability|provider routing|execute_provider|PermissionBroker" plugins branespace/app branespace/surfaces/http tests/test_system_provider_probe_plugin.py
rg -n "grant_permission|permission-grants grant|kernel.permission_grants.grant" plugins/system.provider_probe branespace/app/services/plugin_runtime branespace/surfaces/http
rg -n "register_app_lifecycle_hook|record_observation|background|worker" plugins/system.provider_probe
rg -n '"settings_schema": \{\}' plugins/system.provider_probe/plugin.json
find plugins -maxdepth 1 -name "__init__.py" -print
git status --short --ignored=matching plugins/system.provider_probe
```

Expected:

- mutating HTTP decorator matches appear only in architecture test guard strings;
- no provider invocation or routing implementation appears in the provider probe plugin, HTTP surface, or runtime app services;
- no permission grant command path appears in the provider probe plugin, plugin runtime service, or HTTP surface;
- no lifecycle hook, runtime observation, background worker, or long-running work appears in the provider probe plugin;
- the manifest contains exactly the required empty `settings_schema` field;
- `find` prints nothing for top-level `plugins/__init__.py`;
- ignored `__pycache__/` entries, if any, remain unstaged.

- [ ] **Step 5: Inspect branch diff**

Run:

```bash
git diff main...HEAD --stat
git diff main...HEAD -- plugins/system.provider_probe tests/test_system_provider_probe_plugin.py docs/adr/ADR-025-first-system-provider-probe-plugin.md docs/superpowers/specs/2026-06-22-first-system-provider-probe-plugin-design.md docs/superpowers/plans/2026-06-22-first-system-provider-probe-plugin.md
```

Expected changed files:

```text
docs/adr/ADR-025-first-system-provider-probe-plugin.md
docs/superpowers/specs/2026-06-22-first-system-provider-probe-plugin-design.md
docs/superpowers/plans/2026-06-22-first-system-provider-probe-plugin.md
plugins/system.provider_probe/plugin.json
plugins/system.provider_probe/provider_probe.py
tests/test_system_provider_probe_plugin.py
```

No kernel, app-service, data-layer, HTTP route, migration, shell, or frontend code changes are expected.

---

## Review Checklist

Before merging, verify:

- ADR-025 is accepted and matches the implementation.
- The provider probe is explicitly activated only.
- Source discovery, install, enable, activation, and read-only HTTP inspection do not create grants or invoke providers.
- Runtime loading is the only phase that imports `provider_probe.py`.
- Runtime inspection reports exactly the expected active provider descriptor.
- The provider probe plugin has no branespace internal imports.
- Top-level `plugins/` remains non-package source data.
- No provider routing, invocation, durable provider table, provider event, settings validation, migration, lifecycle hook, runtime observation, or HTTP mutation was added.
