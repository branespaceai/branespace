# Capability Invocation Preflight Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-030 Option B: a command-aware, read-only capability invocation preflight boundary.

**Architecture:** Add a thin transport-neutral app-service that validates invocation preflight input, evaluates the reserved future invocation command through `CommandPolicy`, and delegates route/permission admission to ADR-029 only after command admission allows. Add a CLI diagnostic that supplies `LOCAL_CLI_COMMAND_ORIGIN` internally and prints deterministic inspection output.

**Tech Stack:** Python dataclasses, existing command policy primitives, existing ADR-029 capability admission app-service, argparse CLI, unittest, ruff.

---

### Task 1: Preflight App-Service Tests

**Files:**
- Create: `tests/test_capability_invocation_preflight.py`
- Use fixtures from: `tests/test_capability_admission_inspection.py`

- [ ] **Step 1: Write failing service tests**

Add tests that import the not-yet-existing service:

```python
from branespace.app.services.capability_invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    inspect_capability_invocation_preflight,
)
```

Cover these behaviors:

```python
def test_disallowed_origin_is_command_denied_before_home_creation() -> None:
    result = inspect_capability_invocation_preflight(
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        command_origin="local.http",
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
    )
    assert result.command_name == CAPABILITY_INVOCATION_COMMAND
    assert result.command_origin == "local.http"
    assert result.command_allowed is False
    assert result.preflight_state == "command_denied"
    assert result.app_home is None
    assert not app_home.exists()
```

Also cover missing database as `unavailable`, repo-local provider/caller probe as `ready`, ambiguous route as `not_routed`, high-risk selected provider as `admission_denied` before grant and `ready` after grant, invalid input before home creation, and no event/lifecycle/grant/runtime-observation mutation.

- [ ] **Step 2: Run service tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight
```

Expected: import failure for `branespace.app.services.capability_invocation_preflights`.

### Task 2: Preflight App-Service Implementation

**Files:**
- Create: `branespace/app/services/capability_invocation_preflights/__init__.py`
- Create: `branespace/app/services/capability_invocation_preflights/dtos.py`
- Create: `branespace/app/services/capability_invocation_preflights/queries.py`

- [ ] **Step 1: Add DTOs**

Create frozen dataclasses:

```python
@dataclass(frozen=True)
class CapabilityInvocationPreflightProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityInvocationPreflightInspectionResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    providers: tuple[CapabilityInvocationPreflightProviderResult, ...]
```

- [ ] **Step 2: Add query implementation**

Implement:

```python
CAPABILITY_INVOCATION_COMMAND = "kernel.capability_invocations.invoke"

CAPABILITY_INVOCATION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CAPABILITY_INVOCATION_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)
```

Then:

```python
def inspect_capability_invocation_preflight(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityInvocationPreflightInspectionResult:
    permission_request = PermissionRequest(...)
    route_request = CapabilityRouteRequest(...)
    command_decision = CAPABILITY_INVOCATION_COMMAND_POLICY.decide(CommandRequest(...))
    if not command_decision.allowed:
        return command_denied_result(...)
    admission = inspect_capability_admission(...)
    return result_from_admission(command_decision, admission)
```

The denied path must not resolve home or call ADR-029.

- [ ] **Step 3: Run service tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight
```

Expected: all tests pass.

### Task 3: CLI Tests And Implementation

**Files:**
- Modify: `tests/test_cli.py`
- Modify: `branespace/app/cli/main.py`

- [ ] **Step 1: Write failing CLI tests**

Add CLI tests that call:

```bash
branespace capability-invocations preflight \
  --home <tmp> \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Verify ready output includes:

```text
Capability invocation preflight: ready
command_name: kernel.capability_invocations.invoke
command_origin: local.cli
command_allowed: yes
admission_state: admitted
route_state: selected
permission_allowed: yes
```

Add tests for missing database `unavailable`, invalid input non-zero without home creation, and absence of `--command-origin`.

- [ ] **Step 2: Run CLI tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_reports_ready_probe_request tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_reports_missing_database_unavailable tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_rejects_invalid_input tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_does_not_accept_command_origin
```

Expected: argparse rejects unknown `capability-invocations` command or tests fail for missing output.

- [ ] **Step 3: Add CLI parser and printer**

Import:

```python
from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
```

Add `capability-invocations preflight` with `--caller-plugin-id`, `--capability-name`, optional `--provider-id`, `--home`, and repeated `--plugin-source-root`. Do not add `--command-origin`.

Call the query with:

```python
command_origin=LOCAL_CLI_COMMAND_ORIGIN
```

Print deterministic key/value diagnostics using the same field names as the DTO.

- [ ] **Step 4: Run CLI tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_reports_ready_probe_request tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_reports_missing_database_unavailable tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_rejects_invalid_input tests.test_cli.BranespaceCliTests.test_capability_invocations_preflight_does_not_accept_command_origin
```

Expected: all four tests pass.

### Task 4: ADR Status And Architecture Guards

**Files:**
- Modify: `docs/adr/ADR-030-capability-invocation-preflight-boundary.md`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Mark ADR accepted**

Change:

```text
Proposed
```

to:

```text
Accepted
```

- [ ] **Step 2: Add architecture guard**

Add a test for `branespace/app/services/capability_invocation_preflights/**/*.py` that forbids imports or symbol references for HTTP, top-level `plugins`, provider invocation/callable names, event stores, plugin lifecycle mutation commands, permission grant mutation commands, jobs/runs/moves, and data-layer stores.

- [ ] **Step 3: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

### Task 5: Full Verification

**Files:**
- All changed files

- [ ] **Step 1: Run targeted tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_preflight tests.test_cli tests.test_architecture
```

Expected: all targeted tests pass.

- [ ] **Step 2: Run full test and quality suite**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: unittest reports all tests OK; ruff check and format pass; diff check is clean.

- [ ] **Step 3: Commit implementation**

Run:

```bash
git add -A
git commit -m "Add capability invocation preflight boundary"
```

Expected: commit contains only ADR-030 implementation, tests, plan, and accepted ADR status.
