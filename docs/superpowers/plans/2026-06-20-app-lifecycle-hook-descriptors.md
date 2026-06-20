# App Lifecycle Hook Descriptors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add descriptor-only `app_lifecycle_hook` runtime contributions for the reserved `app.lifecycle.ready` signal and expose them through runtime inspection.

**Architecture:** App lifecycle hooks remain process-local runtime contribution descriptors under `branespace/app/services/plugin_runtime`. Runtime loading imports activated plugin code exactly as it does today, lets the registration context stage provider and lifecycle-hook descriptors, validates lifecycle hooks as data, and includes accepted hook descriptors in `PluginRuntimeInspectionResult`. No hook delivery, no durable state, no background work, no provider routing, and no HTTP mutation are added.

**Tech Stack:** Python 3.14, dataclasses, FastAPI TestClient, Pydantic schemas, unittest, ruff.

---

## File Structure

- Modify `branespace/app/services/plugin_runtime/dtos.py`: add `APP_LIFECYCLE_READY_SIGNAL`, `AppLifecycleHookDescriptor`, and `AppLifecycleHookInspectionResult`; add hook fields to `PluginRuntimeInspectionResult`.
- Modify `branespace/app/services/plugin_runtime/commands.py`: let `RuntimeRegistrationContext` stage lifecycle hook descriptors, include hooks in loading results, validate duplicate hook ids within one plugin, and map hooks into inspection DTOs.
- Modify `branespace/app/services/plugin_runtime/__init__.py`: export the new descriptor/inspection types and signal constant.
- Modify `branespace/app/server/plugin_runtime.py`: project hook inspection DTOs to the HTTP projection.
- Modify `branespace/surfaces/http/contracts/plugins.py`: add hook projection dataclass and hook fields to `PluginRuntimeInspectionProjection`.
- Modify `branespace/surfaces/http/schemas/plugins.py`: add hook response schema and hook fields to `PluginRuntimeInspectionResponse`.
- Modify `tests/test_plugin_runtime_loading.py`: add TDD coverage for context registration, invalid signals, inspection summarization, loader capture, duplicate hook ids, and provider-validation exclusion.
- Modify `tests/test_http_plugins.py`: prove `/api/v1/plugins/runtime` exposes app lifecycle hook descriptors without reloading runtime code.
- Modify `tests/test_local_status.py`: update explicit `PluginRuntimeInspectionResult` construction with empty hook fields.

Do not modify plugin manifests, activation preflight, activated contracts, data-layer migrations, provider routing, provider invocation, status health semantics, frontend/shell code, or durable state.

---

### Task 1: Runtime Context Stages Lifecycle Hook Descriptors

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [ ] **Step 1: Write failing context tests**

Add tests to `PluginRuntimeLoadingTests`:

```python
def test_registration_context_collects_app_lifecycle_hook_descriptors(self) -> None:
    from branespace.app.services.plugin_runtime import (
        APP_LIFECYCLE_READY_SIGNAL,
        RuntimeRegistrationContext,
    )

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

    context.register_app_lifecycle_hook(
        hook_id="startup",
        signal_name=APP_LIFECYCLE_READY_SIGNAL,
    )

    self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)
    descriptor = context.app_lifecycle_hook_descriptors[0]
    self.assertEqual(descriptor.hook_id, "startup")
    self.assertEqual(descriptor.hook_plugin_id, "ai.branespace.fixture.startup")
    self.assertEqual(descriptor.signal_name, "app.lifecycle.ready")


def test_registration_context_rejects_unknown_app_lifecycle_signal(self) -> None:
    from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

    context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

    with self.assertRaises(ValueError):
        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name="app.lifecycle.before_start",
        )

    self.assertEqual(context.app_lifecycle_hook_descriptors, ())
```

- [ ] **Step 2: Run context tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_collects_app_lifecycle_hook_descriptors tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_rejects_unknown_app_lifecycle_signal
```

Expected: failure because the context does not expose lifecycle hook registration yet.

- [ ] **Step 3: Implement descriptor DTO and context method**

In `branespace/app/services/plugin_runtime/dtos.py`, add:

```python
APP_LIFECYCLE_READY_SIGNAL = "app.lifecycle.ready"


@dataclass(frozen=True)
class AppLifecycleHookDescriptor:
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise ValueError(f"{field_name} must not be empty or padded.")
    return value


def validate_app_lifecycle_signal(signal_name: str) -> str:
    signal_name = require_non_empty("signal_name", signal_name)
    if signal_name != APP_LIFECYCLE_READY_SIGNAL:
        raise ValueError("app lifecycle signal is not supported.")
    return signal_name
```

In `RuntimeRegistrationContext`:

- add `_app_lifecycle_hook_descriptors: list[AppLifecycleHookDescriptor]`;
- add `app_lifecycle_hook_descriptors` property returning a tuple;
- add `register_app_lifecycle_hook(hook_id: str, signal_name: str)`;
- reject duplicate `hook_id` values within the same context with `ValueError("app lifecycle hook id is already registered.")`.

Export `APP_LIFECYCLE_READY_SIGNAL` and `AppLifecycleHookDescriptor` from `branespace/app/services/plugin_runtime/__init__.py`.

- [ ] **Step 4: Run context tests and verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_collects_app_lifecycle_hook_descriptors tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_rejects_unknown_app_lifecycle_signal
```

Expected: both tests pass.

---

### Task 2: Runtime Inspection Carries Lifecycle Hook Data

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `tests/test_local_status.py`
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`

- [ ] **Step 1: Write failing inspection summarization test**

Extend `test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers` in `tests/test_plugin_runtime_loading.py`:

- import `APP_LIFECYCLE_READY_SIGNAL` and `AppLifecycleHookDescriptor`;
- pass `app_lifecycle_hooks=(AppLifecycleHookDescriptor(...),)` into `PluginRuntimeLoadingResult`;
- assert `inspection.app_lifecycle_hook_count == 1`;
- assert the one inspection hook has `hook_id`, `hook_plugin_id`, and `signal_name`.

- [ ] **Step 2: Run inspection test and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers
```

Expected: failure because runtime loading results and inspection results do not carry lifecycle hooks yet.

- [ ] **Step 3: Implement loading and inspection DTO fields**

In `dtos.py`, add:

```python
@dataclass(frozen=True)
class AppLifecycleHookInspectionResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
```

Add to `PluginRuntimeInspectionResult`:

```python
app_lifecycle_hook_count: int
app_lifecycle_hooks: tuple[AppLifecycleHookInspectionResult, ...]
```

In `commands.py`:

- add `app_lifecycle_hooks: tuple[AppLifecycleHookDescriptor, ...] = ()` to `PluginRuntimeLoadingResult`;
- preserve empty default in `empty()`;
- add `app_lifecycle_hook_inspection_result(...)`;
- set `app_lifecycle_hook_count=len(result.app_lifecycle_hooks)`;
- set `app_lifecycle_hooks=tuple(...)`.

Update the explicit `PluginRuntimeInspectionResult` construction in `tests/test_local_status.py` with:

```python
app_lifecycle_hook_count=0,
app_lifecycle_hooks=(),
```

Export `AppLifecycleHookInspectionResult`.

- [ ] **Step 4: Run inspection and local status tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers tests.test_local_status.LocalStatusTests.test_status_reports_runtime_loading_snapshot_counts
```

Expected: both tests pass.

---

### Task 3: Runtime Loading Publishes Only Hooks From Valid Loaded Plugins

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`

- [ ] **Step 1: Write failing loader test for lifecycle hooks**

Add `test_runtime_loading_collects_app_lifecycle_hook_descriptors_without_delivery` to `PluginRuntimeLoadingTests`.

The test must:

- write one activated plugin runtime entrypoint;
- make the entrypoint increment a marker file and call `context.register_app_lifecycle_hook(hook_id="startup", signal_name="app.lifecycle.ready")`;
- declare no provided capabilities;
- load runtime providers;
- assert runtime marker count is `1`;
- assert plugin result state is `LOADED`;
- assert active capability providers for `model.chat.infer` is empty;
- assert `result.app_lifecycle_hooks` contains one descriptor with hook id `startup`, plugin id, and signal `app.lifecycle.ready`.

- [ ] **Step 2: Write failing provider-validation exclusion test**

Add `test_runtime_loading_excludes_lifecycle_hooks_from_provider_validation_failures`.

The test must:

- create one plugin that stages a lifecycle hook and an undeclared provider;
- activate it;
- load runtime providers;
- assert plugin result state is `FAILED_PROVIDER_VALIDATION`;
- assert `result.app_lifecycle_hooks == ()`.

- [ ] **Step 3: Run loader tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_collects_app_lifecycle_hook_descriptors_without_delivery tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_excludes_lifecycle_hooks_from_provider_validation_failures
```

Expected: failure because lifecycle hook descriptors are not carried out of runtime loading yet.

- [ ] **Step 4: Implement lifecycle hook collection in runtime contributions**

In `RuntimeContribution`, add:

```python
app_lifecycle_hook_descriptors: tuple[AppLifecycleHookDescriptor, ...]
```

Change `load_runtime_contribution(...)` to return that tuple along with provider descriptors.

After `run_runtime_entrypoint(...)`, use `context.app_lifecycle_hook_descriptors` as the hook descriptor tuple.

In `publish_runtime_contributions(...)`:

- keep provider validation behavior unchanged;
- return accepted lifecycle hook descriptors only from `eligible_contributions`;
- include no hook descriptors for plugins failed by provider validation.

Change call sites and `PluginRuntimeLoadingResult(...)` construction to carry `app_lifecycle_hooks`.

- [ ] **Step 5: Run loader tests and verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_collects_app_lifecycle_hook_descriptors_without_delivery tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_excludes_lifecycle_hooks_from_provider_validation_failures
```

Expected: both tests pass.

---

### Task 4: HTTP Runtime Inspection Exposes Lifecycle Hooks

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `branespace/app/server/plugin_runtime.py`
- Modify: `branespace/surfaces/http/contracts/plugins.py`
- Modify: `branespace/surfaces/http/schemas/plugins.py`

- [ ] **Step 1: Write failing HTTP inspection assertion**

Modify `test_plugin_runtime_endpoint_reports_server_snapshot`:

- make the runtime entrypoint also call:

```python
context.register_app_lifecycle_hook(
    hook_id='startup',
    signal_name='app.lifecycle.ready',
)
```

- add expected response fields:

```python
"app_lifecycle_hook_count": 1,
"app_lifecycle_hooks": [
    {
        "hook_id": "startup",
        "hook_plugin_id": plugin_id,
        "signal_name": "app.lifecycle.ready",
    }
],
```

- [ ] **Step 2: Run HTTP runtime endpoint test and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_plugin_runtime_endpoint_reports_server_snapshot
```

Expected: failure because the HTTP projection does not expose hook fields yet.

- [ ] **Step 3: Implement HTTP projection and schema fields**

In `surfaces/http/contracts/plugins.py`, add:

```python
@dataclass(frozen=True)
class AppLifecycleHookRuntimeProjection:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
```

Add to `PluginRuntimeInspectionProjection`:

```python
app_lifecycle_hook_count: int
app_lifecycle_hooks: tuple[AppLifecycleHookRuntimeProjection, ...]
```

In `app/server/plugin_runtime.py`, map inspection hook DTOs into `AppLifecycleHookRuntimeProjection`.

In `surfaces/http/schemas/plugins.py`, add `AppLifecycleHookRuntimeResponse` and response fields on `PluginRuntimeInspectionResponse`.

- [ ] **Step 4: Run HTTP plugin tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins
```

Expected: all HTTP plugin tests pass.

---

### Task 5: Architecture And Final Verification

**Files:**
- Verify only.

- [ ] **Step 1: Run plugin runtime tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: all plugin runtime tests pass.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 3: Run focused runtime/status/plugin tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_http_plugins tests.test_http_status tests.test_local_status
```

Expected: all focused tests pass.

- [ ] **Step 4: Run full test suite**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 5: Run quality gates**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all pass.
