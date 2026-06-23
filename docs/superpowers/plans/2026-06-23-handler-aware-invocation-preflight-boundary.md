# Handler-Aware Invocation Preflight Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-032 Option B so invocation preflight is read-only and reports `ready` only when command admission, route/permission admission, and selected-provider handler presence all pass.

**Architecture:** Reuse the existing `capability_invocation_preflights` app-service boundary. Carry sanitized handler diagnostics through capability admission results so invocation preflight can avoid duplicate runtime loading; handler callables stay confined to `app/services/plugin_runtime`.

**Tech Stack:** Python dataclasses, existing app-service query functions, existing CLI printer, unittest, ruff.

---

### Task 1: Handler-Aware Preflight Service Tests

**Files:**
- Modify: `tests/test_capability_invocation_preflight.py`

- [ ] **Step 1: Add handlerless low-risk fixture helpers**

Add `write_manifest` to the import list from `tests.test_capability_admission_inspection`:

```python
from tests.test_capability_admission_inspection import (
    BROKEN_RUNTIME_PLUGIN_ID,
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    GRANT_MATCHED_REASON,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    HIGH_RISK_REASON,
    LOW_RISK_REASON,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    RUNTIME_OBSERVATION_EVENT_TYPE,
    RUNTIME_PROBE_PLUGIN_ID,
    SECOND_HIGH_PROVIDER_ID,
    SECOND_HIGH_PROVIDER_PLUGIN_ID,
    event_types,
    grant_keys,
    initialized_home,
    install_enable_activate_plugin,
    lifecycle_states,
    write_broken_runtime_fixture,
    write_caller_fixture,
    write_manifest,
    write_provider_fixture,
)
```

Add these constants near the existing imports and constants:

```python
LOW_HANDLERLESS_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_provider"
LOW_HANDLERLESS_CALLER_PLUGIN_ID = "ai.branespace.fixture.low_handlerless_caller"
LOW_HANDLERLESS_CAPABILITY_NAME = "fixture.low.observe"
LOW_HANDLERLESS_PROVIDER_ID = "ai.branespace.fixture.low_handlerless_provider.default"
RAISING_HANDLER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_provider"
RAISING_HANDLER_CALLER_PLUGIN_ID = "ai.branespace.fixture.raising_handler_caller"
RAISING_HANDLER_CAPABILITY_NAME = "fixture.raising.observe"
RAISING_HANDLER_PROVIDER_ID = "ai.branespace.fixture.raising_handler_provider.default"
```

Add these helper functions above `if __name__ == "__main__":`:

```python
def write_low_risk_handlerless_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "low_handlerless_provider"
    module_name = "low_handlerless_provider"
    write_manifest(
        plugin_dir,
        plugin_id=LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": LOW_HANDLERLESS_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={LOW_HANDLERLESS_PROVIDER_ID!r},",
                f"        capability_name={LOW_HANDLERLESS_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_low_risk_handlerless_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "low_handlerless_caller"
    module_name = "low_handlerless_caller"
    write_manifest(
        plugin_dir,
        plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[LOW_HANDLERLESS_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_raising_handler_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "raising_handler_provider"
    module_name = "raising_handler_provider"
    write_manifest(
        plugin_dir,
        plugin_id=RAISING_HANDLER_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": RAISING_HANDLER_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(*args, **kwargs):",
                "    raise AssertionError('provider handler must not be invoked')",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={RAISING_HANDLER_PROVIDER_ID!r},",
                f"        capability_name={RAISING_HANDLER_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_raising_handler_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "raising_handler_caller"
    module_name = "raising_handler_caller"
    write_manifest(
        plugin_dir,
        plugin_id=RAISING_HANDLER_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[RAISING_HANDLER_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"
```

- [ ] **Step 2: Update the repo-local ready test expectations**

In `test_repo_local_provider_and_caller_probe_are_ready`, add these assertions after the existing selected provider assertions:

```python
self.assertTrue(result.handler_ready)
self.assertTrue(result.selected_provider_handler_registered)
self.assertEqual(result.provider_handler_count, 1)
self.assertEqual(
    [
        (provider.provider_id, provider.handler_registered)
        for provider in result.providers
    ],
    [(PROVIDER_ID, True)],
)
```

- [ ] **Step 3: Add handler-missing low-risk test**

Add this test method to `CapabilityInvocationPreflightTests`:

```python
def test_handlerless_low_risk_selected_provider_is_handler_missing(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_low_risk_handlerless_provider_fixture(plugin_source_root)
        write_low_risk_handlerless_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(
            app_home,
            LOW_HANDLERLESS_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )
        install_enable_activate_plugin(
            app_home,
            LOW_HANDLERLESS_CALLER_PLUGIN_ID,
            plugin_source_root,
        )

        result = inspect_capability_invocation_preflight(
            home=app_home,
            caller_plugin_id=LOW_HANDLERLESS_CALLER_PLUGIN_ID,
            capability_name=LOW_HANDLERLESS_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(plugin_source_root,),
        )

        self.assertEqual(result.preflight_state, "handler_missing")
        self.assertEqual(
            result.preflight_reason,
            "selected provider has no registered handler.",
        )
        self.assertEqual(result.admission_state, "admitted")
        self.assertEqual(result.route_state, "selected")
        self.assertEqual(result.selected_provider_id, LOW_HANDLERLESS_PROVIDER_ID)
        self.assertTrue(result.permission_allowed)
        self.assertFalse(result.handler_ready)
        self.assertFalse(result.selected_provider_handler_registered)
        self.assertEqual(result.provider_handler_count, 0)
        self.assertEqual(
            [
                (provider.provider_id, provider.handler_registered)
                for provider in result.providers
            ],
            [(LOW_HANDLERLESS_PROVIDER_ID, False)],
        )
```

- [ ] **Step 4: Update high-risk grant test for handler readiness ordering**

In `test_high_risk_selected_provider_denies_without_grant_then_ready_after_grant`, keep the `denied` expectations as `admission_denied` and add:

```python
self.assertFalse(denied.handler_ready)
self.assertFalse(denied.selected_provider_handler_registered)
self.assertEqual(denied.provider_handler_count, 0)
```

Then replace the final `ready` expectations after the `grant_permission` call with:

```python
self.assertEqual(ready.preflight_state, "handler_missing")
self.assertEqual(
    ready.preflight_reason,
    "selected provider has no registered handler.",
)
self.assertEqual(ready.admission_state, "admitted")
self.assertEqual(ready.selected_provider_id, HIGH_PROVIDER_ID)
self.assertTrue(ready.permission_allowed)
self.assertFalse(ready.handler_ready)
self.assertFalse(ready.selected_provider_handler_registered)
self.assertEqual(ready.provider_handler_count, 0)
```

- [ ] **Step 5: Add non-invocation proof with raising handler**

Add this test method:

```python
def test_handler_aware_preflight_does_not_invoke_registered_provider_handler(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_raising_handler_provider_fixture(plugin_source_root)
        write_raising_handler_caller_fixture(plugin_source_root)
        install_enable_activate_plugin(
            app_home,
            RAISING_HANDLER_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )
        install_enable_activate_plugin(
            app_home,
            RAISING_HANDLER_CALLER_PLUGIN_ID,
            plugin_source_root,
        )

        result = inspect_capability_invocation_preflight(
            home=app_home,
            caller_plugin_id=RAISING_HANDLER_CALLER_PLUGIN_ID,
            capability_name=RAISING_HANDLER_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(plugin_source_root,),
        )

        self.assertEqual(result.preflight_state, "ready")
        self.assertTrue(result.handler_ready)
        self.assertTrue(result.selected_provider_handler_registered)
        self.assertEqual(result.provider_handler_count, 1)
```

- [ ] **Step 6: Add command-denied and unavailable handler diagnostic assertions**

In `test_disallowed_origin_is_command_denied_before_home_creation`, add:

```python
self.assertIsNone(result.handler_ready)
self.assertIsNone(result.selected_provider_handler_registered)
self.assertEqual(result.provider_handler_count, 0)
```

In `test_missing_database_is_unavailable_after_command_allow_without_creating_database`, add:

```python
self.assertIsNone(result.handler_ready)
self.assertIsNone(result.selected_provider_handler_registered)
self.assertEqual(result.provider_handler_count, 0)
```

- [ ] **Step 7: Run tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight
```

Expected: failures or errors for missing `handler_ready`, `selected_provider_handler_registered`, `provider_handler_count`, `handler_registered`, and missing `handler_missing` state mapping.

### Task 2: Admission And Preflight Service Implementation

**Files:**
- Modify: `branespace/app/services/capability_admissions/dtos.py`
- Modify: `branespace/app/services/capability_admissions/queries.py`
- Modify: `branespace/app/services/capability_invocation_preflights/dtos.py`
- Modify: `branespace/app/services/capability_invocation_preflights/queries.py`

- [ ] **Step 1: Add sanitized handler diagnostics to admission DTOs**

Update `CapabilityAdmissionProviderResult`:

```python
@dataclass(frozen=True)
class CapabilityAdmissionProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False
```

Add these fields to the end of `CapabilityAdmissionInspectionResult`, after
`providers`, so existing non-default dataclass fields keep valid ordering:

```python
    provider_handler_count: int = 0
    selected_provider_handler_registered: bool | None = None
```

- [ ] **Step 2: Carry handler diagnostics through capability admission**

In `inspect_capability_admission`, immediately after the `load_plugin_runtime_providers` call, add:

```python
    handler_provider_ids = {handler.provider_id for handler in runtime_result.provider_handlers}
    provider_handler_count = runtime_result.provider_handler_count
```

Pass `provider_handler_count=0` and `selected_provider_handler_registered=None` from the database-missing `unavailable_result` call that happens before runtime loading.

For every `not_routed_result` and `selected_result` call after runtime loading, pass:

```python
            provider_handler_count=provider_handler_count,
            handler_provider_ids=handler_provider_ids,
```

For every `unavailable_result` call after runtime loading, including the grant-read failure path, pass:

```python
            provider_handler_count=provider_handler_count,
```

- [ ] **Step 3: Update admission result helpers**

Update `selected_result` signature to include:

```python
    provider_handler_count: int,
    handler_provider_ids: set[str],
```

Inside `selected_result`, compute:

```python
    selected_provider_handler_registered = (
        selected_provider.provider_id in handler_provider_ids if selected_provider else None
    )
```

Change provider diagnostics construction to:

```python
    providers = provider_results(route_decision.providers, handler_provider_ids)
```

Set these fields on `CapabilityAdmissionInspectionResult`:

```python
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=selected_provider_handler_registered,
```

Update `not_routed_result` signature to include:

```python
    provider_handler_count: int,
    handler_provider_ids: set[str],
```

Change provider diagnostics construction to:

```python
    providers = provider_results(decision.providers, handler_provider_ids)
```

Set:

```python
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=None,
```

Update `unavailable_result` signature to include:

```python
    provider_handler_count: int = 0,
```

Set:

```python
        provider_handler_count=provider_handler_count,
        selected_provider_handler_registered=None,
```

- [ ] **Step 4: Update admission provider diagnostic helpers**

Replace `provider_results` and `provider_result` with:

```python
def provider_results(
    providers: Iterable[CapabilityRouteProvider],
    handler_provider_ids: set[str],
) -> tuple[CapabilityAdmissionProviderResult, ...]:
    return tuple(
        provider_result(provider, handler_provider_ids)
        for provider in tuple(providers)[:PROVIDER_DIAGNOSTIC_LIMIT]
    )


def provider_result(
    provider: CapabilityRouteProvider,
    handler_provider_ids: set[str],
) -> CapabilityAdmissionProviderResult:
    return CapabilityAdmissionProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.provider_id in handler_provider_ids,
    )
```

- [ ] **Step 5: Add handler diagnostics to invocation preflight DTOs**

Update `CapabilityInvocationPreflightProviderResult`:

```python
@dataclass(frozen=True)
class CapabilityInvocationPreflightProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str
    handler_registered: bool = False
```

Add these fields to the end of `CapabilityInvocationPreflightInspectionResult`,
after `providers`, so existing non-default dataclass fields keep valid ordering:

```python
    provider_handler_count: int = 0
    selected_provider_handler_registered: bool | None = None
    handler_ready: bool | None = None
```

- [ ] **Step 6: Update command-denied preflight result**

In `command_denied_result`, set:

```python
        provider_handler_count=0,
        selected_provider_handler_registered=None,
        handler_ready=None,
```

- [ ] **Step 7: Update preflight result mapping**

In `result_from_admission`, set:

```python
        provider_handler_count=admission.provider_handler_count,
        selected_provider_handler_registered=(
            selected_provider_handler_registered_from_admission(admission)
        ),
        handler_ready=handler_ready_from_admission(admission),
```

Add these helper functions:

```python
def selected_provider_handler_registered_from_admission(
    admission: CapabilityAdmissionInspectionResult,
) -> bool | None:
    if admission.admission_state not in {"admitted", "denied"}:
        return None
    return admission.selected_provider_handler_registered


def handler_ready_from_admission(
    admission: CapabilityAdmissionInspectionResult,
) -> bool | None:
    if admission.admission_state in {"unavailable", "not_routed"}:
        return None
    if admission.admission_state == "denied":
        return False
    if admission.admission_state == "admitted":
        return admission.selected_provider_handler_registered is True
    return None
```

- [ ] **Step 8: Update preflight state and reason mapping**

Replace `preflight_state_from_admission` with:

```python
def preflight_state_from_admission(admission: CapabilityAdmissionInspectionResult) -> str:
    if not admission.admission_available:
        return "unavailable"
    if admission.admission_state == "not_routed":
        return "not_routed"
    if admission.admission_state == "denied":
        return "admission_denied"
    if admission.admission_state == "admitted":
        if admission.selected_provider_handler_registered is True:
            return "ready"
        return "handler_missing"
    return "unavailable"
```

Replace `preflight_reason_from_admission` with:

```python
def preflight_reason_from_admission(admission: CapabilityAdmissionInspectionResult) -> str:
    if admission.admission_state == "admitted" and (
        admission.selected_provider_handler_registered is not True
    ):
        return "selected provider has no registered handler."
    if admission.admission_reason is not None:
        return admission.admission_reason
    if not admission.admission_available:
        return "capability admission unavailable."
    return f"capability admission state {admission.admission_state}."
```

- [ ] **Step 9: Update preflight provider mapping**

Update `provider_result` in `capability_invocation_preflights/queries.py`:

```python
def provider_result(
    provider: CapabilityAdmissionProviderResult,
) -> CapabilityInvocationPreflightProviderResult:
    return CapabilityInvocationPreflightProviderResult(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        handler_registered=provider.handler_registered,
    )
```

- [ ] **Step 10: Run service tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight
```

Expected: all capability invocation preflight tests pass.

### Task 3: CLI Handler Diagnostics

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI expectations for ready output**

In `test_capability_invocations_preflight_reports_ready_probe_request`, add:

```python
self.assertIn("handler_ready: yes", stdout)
self.assertIn("selected_provider_handler_registered: yes", stdout)
self.assertIn("provider_handler_count: 1", stdout)
self.assertIn("    handler_registered: yes", stdout)
```

- [ ] **Step 2: Add handler-missing CLI test**

Add this helper near the other test helper functions:

```python
def write_cli_low_risk_handlerless_fixture(source_root: Path) -> tuple[str, str, str, str]:
    provider_plugin_id = "ai.branespace.fixture.cli_handlerless_provider"
    caller_plugin_id = "ai.branespace.fixture.cli_handlerless_caller"
    capability_name = "fixture.cli_handlerless.observe"
    provider_id = "ai.branespace.fixture.cli_handlerless_provider.default"

    provider_dir = source_root / "cli-handlerless-provider"
    write_manifest(
        provider_dir / "plugin.json",
        plugin_id=provider_plugin_id,
        name="CLI Handlerless Provider",
        provides=(capability_name,),
        entrypoints={"python": "provider_runtime:register"},
    )
    (provider_dir / "provider_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={capability_name!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )

    caller_dir = source_root / "cli-handlerless-caller"
    write_manifest(
        caller_dir / "plugin.json",
        plugin_id=caller_plugin_id,
        name="CLI Handlerless Caller",
        requires=(capability_name,),
        entrypoints={"python": "caller_runtime:register"},
    )
    (caller_dir / "caller_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )

    return provider_plugin_id, caller_plugin_id, capability_name, provider_id
```

Add this test method to the CLI test class:

```python
def test_capability_invocations_preflight_reports_handler_missing(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = root / ".branespace"
        plugin_source_root = root / "plugins"
        provider_plugin_id, caller_plugin_id, capability_name, provider_id = (
            write_cli_low_risk_handlerless_fixture(plugin_source_root)
        )
        init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
        self.assertEqual(init_code, 0, init_stdout + init_stderr)
        self.assertEqual(init_stderr, "")
        self.install_enable_activate(app_home, provider_plugin_id, plugin_source_root)
        self.install_enable_activate(app_home, caller_plugin_id, plugin_source_root)

        code, stdout, stderr = self.run_cli(
            [
                "capability-invocations",
                "preflight",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                caller_plugin_id,
                "--capability-name",
                capability_name,
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation preflight: handler_missing", stdout)
        self.assertIn("reason: selected provider has no registered handler.", stdout)
        self.assertIn(f"selected_provider_id: {provider_id}", stdout)
        self.assertIn("permission_allowed: yes", stdout)
        self.assertIn("handler_ready: no", stdout)
        self.assertIn("selected_provider_handler_registered: no", stdout)
        self.assertIn("provider_handler_count: 0", stdout)
        self.assertIn("    handler_registered: no", stdout)
```

- [ ] **Step 3: Add missing database CLI expectations**

In `test_capability_invocations_preflight_reports_missing_database_unavailable`, add:

```python
self.assertIn("handler_ready: unknown", stdout)
self.assertIn("selected_provider_handler_registered: unknown", stdout)
self.assertIn("provider_handler_count: 0", stdout)
```

- [ ] **Step 4: Run CLI tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: failures for missing handler diagnostic output lines.

- [ ] **Step 5: Add CLI bool-or-unknown formatter**

In `branespace/app/cli/main.py`, near `yes_no`, add:

```python
def yes_no_unknown(value: bool | None) -> str:
    return "unknown" if value is None else yes_no(value)
```

- [ ] **Step 6: Print handler diagnostics in invocation preflight output**

In `print_capability_invocation_preflight_result`, after `permission_reason`, add:

```python
    print(f"handler_ready: {yes_no_unknown(result.handler_ready)}")
    print(
        "selected_provider_handler_registered: "
        f"{yes_no_unknown(result.selected_provider_handler_registered)}"
    )
    print(f"provider_handler_count: {result.provider_handler_count}")
```

Inside the provider loop, after `risk_class`, add:

```python
            print(f"    handler_registered: {yes_no(provider.handler_registered)}")
```

- [ ] **Step 7: Run CLI tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: all CLI tests pass.

### Task 4: Architecture Guard, ADR Status, And Verification

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `docs/adr/ADR-032-handler-aware-invocation-preflight-boundary.md`

- [ ] **Step 1: Strengthen invocation preflight architecture guard**

In `test_capability_invocation_preflight_does_not_import_provider_invocation_or_mutation_paths`, extend `forbidden_symbols` with:

```python
            "ProviderHandlerReference",
            "provider_handlers",
```

Keep `handler_registered`, `provider_handler_count`, and
`selected_provider_handler_registered` allowed because they are sanitized
diagnostics.

- [ ] **Step 2: Mark ADR-032 accepted**

Change:

```text
Proposed
```

to:

```text
Accepted
```

- [ ] **Step 3: Run targeted verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_preflight \
  tests.test_cli \
  tests.test_architecture
```

Expected: targeted tests pass.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all tests and quality checks pass.

- [ ] **Step 5: Commit implementation**

Run:

```bash
git add -A
git commit -m "Add handler-aware invocation preflight"
```

Expected: commit includes ADR-032 accepted status, handler-aware preflight implementation, CLI output, tests, and this completed plan.
