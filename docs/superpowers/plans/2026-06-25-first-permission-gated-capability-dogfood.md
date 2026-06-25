# First Permission-Gated Capability Dogfood Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-045 by adding a first-party repo-local high-risk diagnostic capability path that stays denied until the existing CLI permission grant command creates an explicit grant.

**Architecture:** Add a separate provider/caller plugin pair under the top-level `plugins/` source catalog. Reuse existing source discovery, lifecycle, runtime loading, route-aware admission, permission grants, CLI invocation, local HTTP invocation, idempotency, and trace systems. Do not add HTTP grant mutation, Web Shell high-risk controls, provider routing changes, settings, secrets, migrations, jobs/runs/moves, or frontend work.

**Tech Stack:** Python, SQLite through existing data-layer adapters, unittest, ruff.

---

## File Structure

- Modify `docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md`
  - Mark the approved ADR as `Accepted` during implementation.
- Create `plugins/system.permission_gate_probe/plugin.json`
  - Declare the high-risk diagnostic provider capability.
- Create `plugins/system.permission_gate_probe/permission_gate_probe.py`
  - Register one harmless provider handler through the existing runtime context.
- Create `plugins/system.permission_gate_probe_caller/plugin.json`
  - Declare the caller requirement for the permission gate capability.
- Create `plugins/system.permission_gate_probe_caller/permission_gate_probe_caller.py`
  - Provide an inert runtime entrypoint so runtime loading follows the normal plugin path.
- Create `tests/test_system_permission_gate_probe_plugin.py`
  - Prove both manifests are discovered as data, activation manifests are minimal, inactive states stay inert, and activated runtime loading registers exactly the high-risk provider handler.
- Modify `tests/test_capability_admission_inspection.py`
  - Prove admission denies before grant and admits after grant for the repo-local plugin pair.
- Modify `tests/test_http_capability_invocation_preflights.py`
  - Prove HTTP preflight reports `admission_denied` before grant and `ready` after grant.
- Modify `tests/test_cli.py`
  - Prove CLI grant and CLI invocation behavior for the repo-local high-risk dogfood path.
- Modify `tests/test_local_http_capability_invocations.py`
  - Prove local HTTP command service denies before grant without idempotency and succeeds after grant.
- Modify `tests/test_http_capability_invocations.py`
  - Prove the authenticated HTTP route denies before grant without idempotency and succeeds after grant.
- Modify `tests/test_architecture.py`
  - Guard package boundaries, direct plugin imports, absence of HTTP grant mutation, and absence of Web Shell high-risk controls.

---

## Task 1: ADR Status And Plugin Catalog Files

**Files:**
- Modify: `docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md`
- Create: `plugins/system.permission_gate_probe/plugin.json`
- Create: `plugins/system.permission_gate_probe/permission_gate_probe.py`
- Create: `plugins/system.permission_gate_probe_caller/plugin.json`
- Create: `plugins/system.permission_gate_probe_caller/permission_gate_probe_caller.py`

- [ ] **Step 1: Mark the ADR accepted**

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

- [ ] **Step 2: Add the provider manifest**

Create `plugins/system.permission_gate_probe/plugin.json`:

```json
{
  "id": "ai.branespace.system.permission_gate_probe",
  "name": "System Permission Gate Probe",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "permission_gate_probe:register"
  },
  "capabilities": {
    "provides": [
      {
        "name": "system.permission_gate_probe.observe",
        "risk_class": "high"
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

- [ ] **Step 3: Add the provider runtime entrypoint**

Create `plugins/system.permission_gate_probe/permission_gate_probe.py`:

```python
from __future__ import annotations


def observe_handler(*_args, **_kwargs):
    return {
        "probe": "system.permission_gate_probe",
        "permission_gate": "granted",
    }


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.permission_gate_probe.default",
        capability_name="system.permission_gate_probe.observe",
        risk_class="high",
        handler=observe_handler,
    )
```

- [ ] **Step 4: Add the caller manifest**

Create `plugins/system.permission_gate_probe_caller/plugin.json`:

```json
{
  "id": "ai.branespace.system.permission_gate_probe_caller",
  "name": "System Permission Gate Probe Caller",
  "version": "0.1.0",
  "type": "system",
  "entrypoints": {
    "python": "permission_gate_probe_caller:register"
  },
  "capabilities": {
    "provides": [],
    "requires": [
      "system.permission_gate_probe.observe"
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

- [ ] **Step 5: Add the caller runtime entrypoint**

Create `plugins/system.permission_gate_probe_caller/permission_gate_probe_caller.py`:

```python
from __future__ import annotations


def register(context):
    return None
```

- [ ] **Step 6: Run manifest syntax checks**

Run:

```sh
.venv/bin/python -m json.tool plugins/system.permission_gate_probe/plugin.json
.venv/bin/python -m json.tool plugins/system.permission_gate_probe_caller/plugin.json
```

Expected: both commands print formatted JSON and exit with code `0`.

---

## Task 2: System Plugin Source And Runtime Tests

**Files:**
- Create: `tests/test_system_permission_gate_probe_plugin.py`

- [ ] **Step 1: Create the system plugin test file**

Create `tests/test_system_permission_gate_probe_plugin.py` with this header and constants:

```python
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.domain.plugins import ManifestValidationPhase
from branespace.kernel.services.plugins.manifest_loader import load_plugin_manifest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"

PROVIDER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.permission_gate_probe"
PROVIDER_MANIFEST_PATH = PROVIDER_PLUGIN_DIR / "plugin.json"
PROVIDER_RUNTIME_MODULE_NAME = "permission_gate_probe"

CALLER_PLUGIN_DIR = PLUGIN_SOURCE_ROOT / "system.permission_gate_probe_caller"
CALLER_MANIFEST_PATH = CALLER_PLUGIN_DIR / "plugin.json"
CALLER_RUNTIME_MODULE_NAME = "permission_gate_probe_caller"
```

- [ ] **Step 2: Add source discovery tests**

Add these methods to `SystemPermissionGateProbePluginTests`:

```python
class SystemPermissionGateProbePluginTests(unittest.TestCase):
    def test_source_catalog_discovers_permission_gate_probe_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(PROVIDER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PERMISSION_GATE_PROVIDER_PLUGIN_ID, records_by_id)
        record = records_by_id[PERMISSION_GATE_PROVIDER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), PROVIDER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Permission Gate Probe")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(
            record.manifest.entrypoints,
            {"python": "permission_gate_probe:register"},
        )
        self.assertEqual(record.manifest.capabilities.requires, ())
        self.assertEqual(len(record.manifest.capabilities.provides), 1)
        provided = record.manifest.capabilities.provides[0]
        self.assertEqual(provided.name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertNotIn(PROVIDER_RUNTIME_MODULE_NAME, sys.modules)

    def test_source_catalog_discovers_permission_gate_caller_without_importing_runtime(
        self,
    ) -> None:
        sys.modules.pop(CALLER_RUNTIME_MODULE_NAME, None)

        discovery = discover_source_plugins((PLUGIN_SOURCE_ROOT,))

        records_by_id = {record.manifest.id: record for record in discovery.records}
        self.assertIn(PERMISSION_GATE_CALLER_PLUGIN_ID, records_by_id)
        record = records_by_id[PERMISSION_GATE_CALLER_PLUGIN_ID]
        self.assertEqual(Path(record.manifest_path), CALLER_MANIFEST_PATH)
        self.assertEqual(record.manifest.name, "System Permission Gate Probe Caller")
        self.assertEqual(record.manifest.type, "system")
        self.assertEqual(
            record.manifest.entrypoints,
            {"python": "permission_gate_probe_caller:register"},
        )
        self.assertEqual(record.manifest.capabilities.provides, ())
        self.assertEqual(
            record.manifest.capabilities.requires,
            (PERMISSION_GATE_CAPABILITY_NAME,),
        )
        self.assertNotIn(CALLER_RUNTIME_MODULE_NAME, sys.modules)
```

- [ ] **Step 3: Add activation manifest tests**

Add:

```python
    def test_permission_gate_probe_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            PROVIDER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Permission Gate Probe")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(manifest.entrypoints, {"python": "permission_gate_probe:register"})
        self.assertEqual(manifest.capabilities.requires, ())
        self.assertEqual(len(manifest.capabilities.provides), 1)
        provided = manifest.capabilities.provides[0]
        self.assertEqual(provided.name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIs(provided.risk_class, RiskClass.HIGH)
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})

    def test_permission_gate_caller_activation_manifest_is_minimal_and_executable(
        self,
    ) -> None:
        manifest = load_plugin_manifest(
            CALLER_MANIFEST_PATH,
            phase=ManifestValidationPhase.ACTIVATION,
        )

        self.assertEqual(manifest.id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(manifest.name, "System Permission Gate Probe Caller")
        self.assertEqual(manifest.version, "0.1.0")
        self.assertEqual(manifest.type, "system")
        self.assertEqual(
            manifest.entrypoints,
            {"python": "permission_gate_probe_caller:register"},
        )
        self.assertEqual(manifest.capabilities.provides, ())
        self.assertEqual(
            manifest.capabilities.requires,
            (PERMISSION_GATE_CAPABILITY_NAME,),
        )
        self.assertEqual(manifest.brane_types, ())
        self.assertEqual(manifest.relation_types, ())
        self.assertEqual(manifest.event_types, ())
        self.assertEqual(manifest.projections, ())
        self.assertEqual(manifest.streams, ())
        self.assertEqual(manifest.migrations, ())
        self.assertEqual(manifest.settings_schema, {})
```

- [ ] **Step 4: Add runtime loading tests**

Add:

```python
    def test_permission_gate_pair_registers_high_risk_provider_after_activation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

        provider_result = next(
            result
            for result in runtime_result.plugin_results
            if result.plugin_id == PERMISSION_GATE_PROVIDER_PLUGIN_ID
        )
        caller_result = next(
            result
            for result in runtime_result.plugin_results
            if result.plugin_id == PERMISSION_GATE_CALLER_PLUGIN_ID
        )
        self.assertIs(provider_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(provider_result.provider_ids, (PERMISSION_GATE_PROVIDER_ID,))
        self.assertEqual(provider_result.provider_handler_ids, (PERMISSION_GATE_PROVIDER_ID,))
        self.assertIs(caller_result.state, PluginRuntimeLoadState.LOADED)
        self.assertEqual(caller_result.provider_ids, ())
        self.assertEqual(runtime_result.provider_handler_count, 1)
        descriptor = runtime_result.active_capabilities.descriptors()[0]
        self.assertEqual(descriptor.provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(descriptor.provider_plugin_id, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        self.assertEqual(descriptor.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertIs(descriptor.risk_class, RiskClass.HIGH)
        self.assertEqual(
            runtime_result.active_capabilities.required_by(PERMISSION_GATE_CAPABILITY_NAME),
            (PERMISSION_GATE_CALLER_PLUGIN_ID,),
        )
```

Add:

```python
    def test_permission_gate_source_only_state_registers_no_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            runtime_result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

        provider_result = next(
            result
            for result in runtime_result.plugin_results
            if result.plugin_id == PERMISSION_GATE_PROVIDER_PLUGIN_ID
        )
        self.assertIs(provider_result.state, PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED)
        self.assertEqual(provider_result.provider_ids, ())
        self.assertEqual(runtime_result.active_capabilities.descriptors(), ())
```

- [ ] **Step 5: Add helpers at the end of the file**

Add:

```python
def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_plugin(app_home: Path, plugin_id: str) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 6: Run the system plugin tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_system_permission_gate_probe_plugin
```

Expected: PASS.

---

## Task 3: Permission Admission And Preflight Dogfood Tests

**Files:**
- Modify: `tests/test_capability_admission_inspection.py`
- Modify: `tests/test_http_capability_invocation_preflights.py`

- [ ] **Step 1: Add repo-local permission gate constants**

Add these constants near the existing provider probe constants in both files:

```python
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"
PERMISSION_GATE_RESPONSE_DATA = {
    "probe": "system.permission_gate_probe",
    "permission_gate": "granted",
}
```

- [ ] **Step 2: Add an admission denied-before-grant and admitted-after-grant test**

Add to `tests/test_capability_admission_inspection.py`:

```python
def test_permission_gate_probe_denies_before_grant_and_admits_after_grant(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

        denied = inspect_capability_admission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        self.assertTrue(denied.admission_available)
        self.assertEqual(denied.route_state, "selected")
        self.assertEqual(denied.admission_state, "denied")
        self.assertEqual(denied.admission_reason, HIGH_RISK_REASON)
        self.assertEqual(denied.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(
            denied.selected_provider_plugin_id,
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
        )
        self.assertEqual(denied.selected_risk_class, "high")
        self.assertFalse(denied.permission_allowed)

        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

        admitted = inspect_capability_admission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        self.assertEqual(admitted.admission_state, "admitted")
        self.assertEqual(admitted.admission_reason, GRANT_MATCHED_REASON)
        self.assertTrue(admitted.permission_allowed)
        self.assertEqual(admitted.permission_reason, GRANT_MATCHED_REASON)
        self.assertEqual(admitted.selected_risk_class, "high")
```

- [ ] **Step 3: Add HTTP preflight denied/ready test**

Add to `tests/test_http_capability_invocation_preflights.py`:

```python
def test_preflight_endpoint_reports_permission_gate_denied_then_ready(self) -> None:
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

        denied = client.get(
            "/api/v1/capability-invocations/preflight",
            params={
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
            },
        )

        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

        ready = client.get(
            "/api/v1/capability-invocations/preflight",
            params={
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
            },
        )

    self.assertEqual(denied.status_code, 200)
    denied_body = denied.json()
    self.assertEqual(denied_body["preflight_state"], "admission_denied")
    self.assertEqual(denied_body["admission_state"], "denied")
    self.assertEqual(denied_body["selected_risk_class"], "high")
    self.assertFalse(denied_body["permission_allowed"])
    self.assertFalse(denied_body["handler_ready"])

    self.assertEqual(ready.status_code, 200)
    ready_body = ready.json()
    self.assertEqual(ready_body["preflight_state"], "ready")
    self.assertEqual(ready_body["admission_state"], "admitted")
    self.assertEqual(ready_body["selected_risk_class"], "high")
    self.assertTrue(ready_body["permission_allowed"])
    self.assertTrue(ready_body["handler_ready"])
```

- [ ] **Step 4: Run focused admission and preflight tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_capability_admission_inspection \
  tests.test_http_capability_invocation_preflights
```

Expected: PASS.

---

## Task 4: CLI Grant And CLI Invocation Dogfood Tests

**Files:**
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add CLI constants**

Add near the existing provider probe constants:

```python
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"
```

- [ ] **Step 2: Add a helper in the CLI test class**

Add this method to the existing CLI test class:

```python
def install_enable_activate_permission_gate_plugins(
    self,
    app_home: Path,
    plugin_source_root: Path,
) -> None:
    self.install_enable_activate(
        app_home,
        PERMISSION_GATE_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    self.install_enable_activate(
        app_home,
        PERMISSION_GATE_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
```

- [ ] **Step 3: Add denied-before-grant CLI invocation test**

Add:

```python
def test_capability_invocations_invoke_reports_permission_gate_denied_before_grant(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.assertEqual(init_stderr, "")
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

        code, stdout, stderr = self.run_cli(
            [
                "capability-invocations",
                "invoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--provider-id",
                PERMISSION_GATE_PROVIDER_ID,
                "--payload-json",
                "{}",
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation: admission_denied", stdout)
        self.assertIn(
            "selected_provider_id: ai.branespace.system.permission_gate_probe.default",
            stdout,
        )
        self.assertIn("selected_risk_class: high", stdout)
        self.assertIn("risk class high requires an explicit grant.", stdout)
        self.assertIn("trace_state: recorded", stdout)
        _, event_types = lifecycle_records_and_event_types(app_home)
        self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)
```

- [ ] **Step 4: Add grant and success CLI invocation test**

Add:

```python
def test_permission_gate_grant_allows_cli_invocation_and_records_trace(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.assertEqual(init_stderr, "")
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

        grant_code, grant_stdout, grant_stderr = self.run_cli(
            [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]
        )
        self.assertEqual(grant_code, 0)
        self.assertEqual(grant_stderr, "")
        self.assertIn("Granted permission", grant_stdout)
        self.assertIn("already_granted: no", grant_stdout)

        invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
            [
                "capability-invocations",
                "invoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--provider-id",
                PERMISSION_GATE_PROVIDER_ID,
                "--payload-json",
                "{}",
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(invoke_code, 0)
        self.assertEqual(invoke_stderr, "")
        self.assertIn("Capability invocation: succeeded", invoke_stdout)
        self.assertIn("selected_risk_class: high", invoke_stdout)
        self.assertIn(
            "selected_provider_id: ai.branespace.system.permission_gate_probe.default",
            invoke_stdout,
        )
        self.assertIn(
            'response_data_json: {"permission_gate":"granted","probe":"system.permission_gate_probe"}',
            invoke_stdout,
        )
        self.assertIn("trace_state: recorded", invoke_stdout)
```

If JSON key ordering in CLI output follows insertion order rather than sorted
order, assert the full response line used by the current CLI JSON formatter
after running the failing test once. Keep both keys asserted in the final test.

- [ ] **Step 5: Add repeated grant idempotency test for the real tuple**

Add:

```python
def test_permission_gate_grant_is_idempotent_for_real_probe_tuple(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.assertEqual(init_stderr, "")
        command = [
            "permission-grants",
            "grant",
            "--home",
            str(app_home),
            "--caller-plugin-id",
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            "--capability-name",
            PERMISSION_GATE_CAPABILITY_NAME,
            "--risk-class",
            "high",
        ]

        first_code, first_stdout, first_stderr = self.run_cli(command)
        second_code, second_stdout, second_stderr = self.run_cli(command)

        self.assertEqual(first_code, 0)
        self.assertEqual(first_stderr, "")
        self.assertIn("already_granted: no", first_stdout)
        self.assertEqual(second_code, 0)
        self.assertEqual(second_stderr, "")
        self.assertIn("already_granted: yes", second_stdout)
        grants, event_types = permission_grants_and_event_types(app_home)
        self.assertEqual(len(grants), 1)
        self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
        self.assertEqual(event_types, ("kernel.permission.granted",))
```

- [ ] **Step 6: Run CLI tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli
```

Expected: PASS.

---

## Task 5: Local HTTP Invocation And HTTP Route Tests

**Files:**
- Modify: `tests/test_local_http_capability_invocations.py`
- Modify: `tests/test_http_capability_invocations.py`

- [ ] **Step 1: Add service-level local HTTP tests**

Add to `tests/test_local_http_capability_invocations.py`:

```python
def test_permission_gate_denied_before_grant_does_not_reserve_idempotency(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

        result = invoke_capability_from_local_http(
            home=app_home,
            authority_scope=f"app_home:{app_home}",
            idempotency_key="permission-gate-1",
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            payload={},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            clock=fixed_clock,
        )

        self.assertEqual(result.result_state, "admission_denied")
        self.assertEqual(result.result_reason, "risk class high requires an explicit grant.")
        self.assertIsNone(result.idempotency_state)
        self.assertIsNone(result.trace_state)
        self.assertEqual(len(command_idempotency_rows(app_home)), 0)
        self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
```

Add the granted success test:

```python
def test_permission_gate_grant_allows_local_http_invocation(self) -> None:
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

        result = invoke_capability_from_local_http(
            home=app_home,
            authority_scope=f"app_home:{app_home}",
            idempotency_key="permission-gate-1",
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            provider_id=PERMISSION_GATE_PROVIDER_ID,
            payload={},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            clock=fixed_clock,
        )

        self.assertEqual(result.result_state, "completed")
        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(result.idempotency_state, "reserved")
        self.assertEqual(result.response_envelope.data["probe"], "system.permission_gate_probe")
        self.assertEqual(result.response_envelope.data["permission_gate"], "granted")
        traces = capability_invocation_trace_events(app_home)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0].payload["command_origin"], "local.http")
        self.assertEqual(traces[0].payload["selected_risk_class"], "high")
        self.assertEqual(len(command_idempotency_rows(app_home)), 1)
```

- [ ] **Step 2: Add HTTP route denied and success tests**

Add to `tests/test_http_capability_invocations.py`:

```python
def test_post_permission_gate_denied_before_grant_does_not_reserve_idempotency(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)

        response = TestClient(
            create_server_app_with_local_secret(
                app_home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )
        ).post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, "Idempotency-Key": "permission-gate-1"},
            json={
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
                "payload": {},
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result_state"], "admission_denied")
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertIsNone(body["idempotency_state"])
        self.assertEqual(len(command_idempotency_rows(app_home)), 0)
        self.assertEqual(len(capability_invocation_trace_events(app_home)), 0)
```

Add:

```python
def test_post_permission_gate_grant_allows_invocation_and_records_high_risk_trace(self) -> None:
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
        ).post(
            "/api/v1/capability-invocations",
            headers={**AUTHORIZATION, "Idempotency-Key": "permission-gate-1"},
            json={
                "caller_plugin_id": PERMISSION_GATE_CALLER_PLUGIN_ID,
                "capability_name": PERMISSION_GATE_CAPABILITY_NAME,
                "provider_id": PERMISSION_GATE_PROVIDER_ID,
                "payload": {},
            },
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["result_state"], "completed")
        self.assertEqual(body["response_envelope"]["data"]["probe"], "system.permission_gate_probe")
        self.assertEqual(body["response_envelope"]["data"]["permission_gate"], "granted")
        self.assertEqual(body["request_envelope"]["selected_risk_class"], "high")
        self.assertEqual(len(command_idempotency_rows(app_home)), 1)
        traces = capability_invocation_trace_events(app_home)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0].payload["command_origin"], "local.http")
        self.assertEqual(traces[0].payload["selected_risk_class"], "high")
```

- [ ] **Step 3: Run local HTTP tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations
```

Expected: PASS.

---

## Task 6: Architecture Guards And Full Verification

**Files:**
- Modify: `tests/test_architecture.py`
- Review: `shell/web/src`
- Review: `branespace/surfaces/http/routes`
- Review: `branespace/app/services/plugin_runtime`

- [ ] **Step 1: Add plugin catalog boundary guards**

Add or extend architecture assertions so these remain true:

```python
def test_plugins_directory_remains_source_catalog_not_package(self) -> None:
    self.assertFalse((PROJECT_ROOT / "plugins" / "__init__.py").exists())


def test_branespace_package_does_not_import_top_level_plugins(self) -> None:
    for path in (PROJECT_ROOT / "branespace").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        self.assertNotIn("import plugins", source)
        self.assertNotIn("from plugins", source)
```

If equivalent guards already exist, extend their allowlists only when the new
plugin files require no allowlist changes. The expected implementation requires
no allowlist addition for importing top-level plugins.

- [ ] **Step 2: Add no HTTP grant mutation guard**

Add an assertion over HTTP route files:

```python
def test_http_routes_do_not_add_permission_grant_mutation(self) -> None:
    route_root = PROJECT_ROOT / "branespace" / "surfaces" / "http" / "routes"
    for path in route_root.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        self.assertNotIn("grant_permission", source)
        self.assertNotIn("permission-grants", source)
        self.assertNotIn("kernel.permission.granted", source)
```

If an existing route legitimately mentions permission grants for a read-only
inspection endpoint, narrow this guard to mutating route modules and assert no
`@router.post`, `@router.put`, `@router.patch`, or `@router.delete` route grants
permission.

- [ ] **Step 3: Add no Web Shell high-risk grant or invocation control guard**

Add an assertion over `shell/web/src`:

```python
def test_web_shell_does_not_expose_permission_gate_probe_controls(self) -> None:
    shell_src = PROJECT_ROOT / "shell" / "web" / "src"
    forbidden = (
        "system.permission_gate_probe.observe",
        "ai.branespace.system.permission_gate_probe",
        "permission-grants",
        "grant_permission",
    )
    for path in shell_src.rglob("*"):
        if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss"}:
            continue
        source = path.read_text(encoding="utf-8")
        for needle in forbidden:
            self.assertNotIn(needle, source)
```

- [ ] **Step 4: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: PASS.

- [ ] **Step 5: Run focused backend verification**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_system_permission_gate_probe_plugin \
  tests.test_capability_admission_inspection \
  tests.test_http_capability_invocation_preflights \
  tests.test_cli \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocations \
  tests.test_architecture
```

Expected: PASS.

- [ ] **Step 6: Run full verification before commit**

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
- shell typecheck passes;
- shell build passes;
- `git diff --check` prints no whitespace errors.

- [ ] **Step 7: Commit implementation**

Run:

```sh
git status --short
git add docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md \
  plugins/system.permission_gate_probe/plugin.json \
  plugins/system.permission_gate_probe/permission_gate_probe.py \
  plugins/system.permission_gate_probe_caller/plugin.json \
  plugins/system.permission_gate_probe_caller/permission_gate_probe_caller.py \
  tests/test_system_permission_gate_probe_plugin.py \
  tests/test_capability_admission_inspection.py \
  tests/test_http_capability_invocation_preflights.py \
  tests/test_cli.py \
  tests/test_local_http_capability_invocations.py \
  tests/test_http_capability_invocations.py \
  tests/test_architecture.py
git commit -m "Add permission-gated capability dogfood"
```

Expected: one implementation commit on the feature branch.

---

## Self-Review Notes

- This plan keeps the existing low-risk `system.provider_probe.observe` contract unchanged.
- This plan adds no HTTP permission grant mutation and no Web Shell high-risk control.
- This plan adds no data-layer schema changes, migrations, settings, secrets, jobs, runs, moves, or provider routing policy.
- This plan uses the existing CLI grant command as the only permission mutation path.
- This plan proves both denied-before-grant and admitted/succeeded-after-grant through CLI and local HTTP paths.
