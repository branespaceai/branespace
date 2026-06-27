# Permission Promptability Read Projection Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-054 and implement a fixed, read-only promptability projection for the first permission-gated dogfood path, exposed only through a trusted CLI diagnostic.

**Architecture:** Add a transport-neutral app-service query under `branespace/app/services/permissions` that composes the existing local HTTP preflight diagnostic and permission grant lifecycle read model. Keep the subject fixed to the repo-local permission gate probe caller/capability and keep HTTP/Web Shell promptability out of scope. Preserve event-ledger truth, local HTTP denied non-mutation, trusted CLI denied trace behavior, and plugin source catalog inertness.

**Tech Stack:** Python 3.14, `dataclasses`, existing app-service query modules, SQLite read adapters under `data_layer`, `argparse` CLI, `unittest`, `ruff`, existing Web Shell typecheck/build for merge verification.

---

## File Structure

- Create `docs/adr/ADR-054-permission-promptability-read-projection-boundary.md`
  - Accepted ADR derived from the approved design spec.
  - Defines the fixed promptability read projection and explicitly excludes HTTP, Web Shell, prompt persistence, replay, recovery, and mutation.
- Create `tests/test_permission_promptability_inspection.py`
  - Focused service tests for before-grant promptable, after-grant non-promptable, after-revoke promptable, missing database unavailable, and no mutation/no event append.
- Modify `branespace/app/services/permissions/dtos.py`
  - Add `PermissionPromptabilityInspectionResult`.
- Create `branespace/app/services/permissions/promptability_queries.py`
  - Own fixed subject constants, effective grant state read, promptability classification, and read-only query function.
- Modify `branespace/app/services/permissions/__init__.py`
  - Export the new DTO, constants, and query.
- Modify `tests/test_cli.py`
  - Add CLI tests for fixed promptability inspection output and non-mutation.
- Modify `branespace/app/cli/main.py`
  - Add `permission-prompts inspect-system-gate`.
  - Add bounded output formatting for the promptability DTO.
- Modify `tests/test_architecture.py`
  - Add ADR-054 content guard.
  - Replace ADR-053's broad no-runtime-promptability guard with an allowlist that permits only the ADR-054 app-service and CLI read diagnostic.
  - Keep HTTP and Web Shell promptability/prompt/recovery surfaces forbidden.

Do not modify:

- `branespace/kernel/**` unless a test proves a missing abstract permission value is unavoidable. The expected implementation does not need this.
- `branespace/data_layer/**` except by using existing read functions.
- `branespace/app/server/**`
- `branespace/surfaces/http/**`
- `shell/web/src/**`
- `plugins/**`

Stop and revise the plan if implementation pressure appears to add HTTP routes, Web Shell UI, prompt event tables, prompt persistence, replay, provider routing expansion, grant/revoke mutation, or plugin runtime imports from top-level `plugins/`.

---

### Task 1: Add ADR-054 Boundary Document

**Files:**
- Create: `docs/adr/ADR-054-permission-promptability-read-projection-boundary.md`
- Modify: `tests/test_architecture.py`
- Reference: `docs/superpowers/specs/2026-06-27-permission-promptability-read-projection-boundary-design.md`

- [ ] **Step 1: Add the failing ADR-054 architecture guard**

In `tests/test_architecture.py`, inside `ArchitectureBoundaryTests`, immediately after `test_permission_prompt_recovery_boundary_has_accepted_adr`, add:

```python
    def test_permission_promptability_read_projection_boundary_has_accepted_adr(
        self,
    ) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-054-permission-promptability-read-projection-boundary.md"
        )

        self.assertTrue(adr_path.exists(), f"{adr_path} must exist")
        source = adr_path.read_text(encoding="utf-8")
        required_snippets = (
            "# ADR-054: Permission Promptability Read Projection Boundary",
            "## Status\n\nAccepted",
            "Use Option B.",
            "fixed permission-gated dogfood subject",
            "trusted CLI inspection only",
            "No local HTTP promptability endpoint",
            "No Web Shell promptability display",
            "Promptability is not authority.",
            "`promptable`",
            "`not_promptable`",
            "`active`",
            "`revoked`",
            "`absent`",
            "`unavailable`",
            "`unknown`",
            "must not append prompt events",
            "must not reserve idempotency",
            "must not create request envelopes",
            "must not invoke provider handlers",
        )

        for snippet in required_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, source)
```

- [ ] **Step 2: Run the ADR guard and confirm the intended red state**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_read_projection_boundary_has_accepted_adr
```

Expected result:

```text
FAILED (failures=1)
```

The failure should say the ADR-054 file does not exist.

- [ ] **Step 3: Write the ADR file**

Create `docs/adr/ADR-054-permission-promptability-read-projection-boundary.md` with this content:

```markdown
# ADR-054: Permission Promptability Read Projection Boundary

Date: 2026-06-27

## Status

Accepted

## Context

ADR-045 introduced the first first-party high-risk permission-gated dogfood
path. ADR-046 added durable grant revocation. ADR-047 through ADR-049 made
grant history inspectable. ADR-050 and ADR-051 made the current permission
decision visible through local HTTP and the Web Shell. ADR-052 made fixed
local HTTP preflight diagnostics visible in the Web Shell. ADR-053 then defined
permission prompt and recovery vocabulary without adding prompt behavior,
mutation, persistence, HTTP prompt routes, or browser controls.

After ADR-053, promptability is defined but not computed by a system-owned read
model. The next small step is to add a bounded projection for the fixed
permission-gated dogfood subject before any prompt presentation, recovery
command, HTTP promptability route, Web Shell display, persistence, replay, or
permission mutation is designed.

## Options Considered

### Option A: Keep ADR-053 Conceptual Only

Keep relying on permission decision, grant audit, and preflight diagnostics.
This keeps code unchanged, but leaves promptability as prose and would force a
future UI or recovery design to define classification rules while also
designing presentation or authority.

### Option B: Add A Fixed App-Service And Trusted CLI Read Projection

Add a small transport-neutral app-service query that computes promptability for
the fixed first-party permission gate probe subject. Add a trusted CLI
diagnostic that displays the bounded result. Do not add local HTTP or Web Shell
surfaces.

This is the chosen option. It creates the first executable promptability model
without increasing browser or HTTP authority. It follows the existing cadence
where transport-neutral diagnostics are proven before local HTTP and Web Shell
read boundaries are added.

### Option C: Add A Local HTTP Promptability Endpoint Now

This is premature. Route naming, authority requirements, subject controls, and
future Web Shell presentation should be designed after the app-service
projection shape is proven.

### Option D: Add Web Shell Promptability Display Now

This is rejected for now. Browser promptability display can look like a
permission prompt or recovery flow. It needs a separate presentation boundary
after the read projection and likely after a local HTTP read boundary.

### Option E: Add CLI Recovery Commands Now

This is rejected. Recovery is authority-bearing even if the final grant uses
the existing grant lifecycle command. Promptability should first be observable
without combining read diagnostics and mutation.

## Decision

Use Option B.

Add a read-only promptability inspection query under the existing permissions
application-service area. The query composes existing read paths:

1. local HTTP capability invocation preflight for the fixed permission gate
   probe caller and capability;
2. effective grant lifecycle state for the selected caller, capability, and
   risk class; and
3. conservative promptability classification over bounded facts.

Promptability is not authority. Grant and revoke events remain the durable
source of truth. Admission and preflight remain the source of route-aware
invocation readiness. Promptability is a diagnostic projection over existing
facts.

## Fixed Subject

ADR-054 inspects only the fixed permission-gated dogfood subject:

```text
caller_plugin_id: ai.branespace.system.permission_gate_probe_caller
capability_name: system.permission_gate_probe.observe
requested_provider_id: none
command_origin: local_http
diagnostic_source: local_http_capability_invocation_preflight
```

The implementation must not import top-level `plugins/` or plugin runtime
source files. It must not accept request-selected caller, capability, provider,
source-root, or payload controls that alter the fixed subject.

## Promptability States

The projection returns only:

- `promptable`; or
- `not_promptable`.

It returns `promptable` only when local HTTP preflight is command-allowed,
preflight state is `admission_denied`, admission state is `denied`, permission
is explicitly denied, the caller is active, the caller declares the capability,
selected provider metadata is known, selected risk class is `high`, the
effective grant state is `absent` or `revoked`, and no raw request data is
needed to explain the result.

All other states are `not_promptable`.

## Effective Grant State

The projection includes a bounded effective grant state:

- `active`: a matching active grant exists;
- `revoked`: a matching grant exists but is revoked;
- `absent`: no matching grant exists;
- `unavailable`: grant state could not be read safely; or
- `unknown`: selected risk class or required matching facts are missing.

`active`, `unavailable`, and `unknown` are never promptable.

## Surface Boundary

ADR-054 exposes promptability through trusted CLI inspection only.

No local HTTP promptability endpoint is added. No Web Shell promptability
display is added. No grant, revoke, approve, prompt, recovery, retry, replay,
provider selector, caller/capability selector, source-root control, payload
editor, browser storage, or prompt lifecycle UI is added.

## Non-Mutation Rules

The promptability projection and CLI diagnostic must not grant permission,
revoke permission, approve a request, retry or replay a denied request, invoke
provider handlers, reserve idempotency, create request envelopes, append
capability invocation traces, append prompt events, append permission grant or
revoke events, mutate plugin lifecycle state, activate plugins, mount runtime
state, deliver lifecycle ready signals, mutate settings or secrets, create jobs
or runs, mutate branes or relations, or create database migrations.

Existing trusted CLI denied invocation behavior remains governed by ADR-035.
Existing local HTTP denied invocation behavior remains governed by ADR-045 and
must still deny before idempotency, request envelopes, provider invocation,
trace append, prompt event append, or any other event append.

## Consequences

The system gains a first executable promptability read model while preserving
the no-HTTP and no-Web Shell prompt/recovery boundary from ADR-053.

Future local HTTP and Web Shell promptability displays can build on a proven
DTO shape. Future recovery flows still need separate authority and
user-intent designs.
```

- [ ] **Step 4: Run the ADR guard and confirm it passes**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_read_projection_boundary_has_accepted_adr
```

Expected result:

```text
OK
```

- [ ] **Step 5: Commit the ADR boundary**

Run:

```sh
git add docs/adr/ADR-054-permission-promptability-read-projection-boundary.md tests/test_architecture.py
git commit -m "Add permission promptability read projection ADR"
```

---

### Task 2: Add Failing Promptability Service Tests

**Files:**
- Create: `tests/test_permission_promptability_inspection.py`
- Reference: `tests/test_capability_admission_inspection.py`
- Reference: `tests/test_local_http_capability_invocations.py`

- [ ] **Step 1: Create the focused service test file**

Create `tests/test_permission_promptability_inspection.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.permissions import (
    inspect_system_permission_gate_promptability,
)
from branespace.app.services.permissions.commands import grant_permission
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    HIGH_RISK_REASON,
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_local_http_capability_invocations import (
    assert_no_permission_prompt_events,
    capability_invocation_trace_events,
    command_idempotency_rows,
    event_types,
)


class PermissionPromptabilityInspectionTests(unittest.TestCase):
    def test_permission_gate_before_grant_is_promptable_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.source_surface, "local_http")
            self.assertEqual(
                result.diagnostic_source,
                "local_http_capability_invocation_preflight",
            )
            self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertIsNone(result.requested_provider_id)
            self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
            self.assertEqual(
                result.selected_provider_plugin_id,
                PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(result.selected_capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertEqual(result.preflight_state, "admission_denied")
            self.assertEqual(result.preflight_reason, HIGH_RISK_REASON)
            self.assertEqual(result.admission_state, "denied")
            self.assertEqual(result.admission_reason, HIGH_RISK_REASON)
            self.assertFalse(result.permission_allowed)
            self.assertEqual(result.permission_reason, HIGH_RISK_REASON)
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)
            self.assertFalse(result.handler_ready)
            self.assertEqual(result.effective_grant_state, "absent")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(
                result.promptability_reason,
                "permission grant required for selected high-risk provider",
            )
            self.assertEqual(result.missing_subject_facts, ())
            self.assertIsNone(result.database_error)
            self.assertIsNone(result.grant_read_error)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)

    def test_permission_gate_after_grant_is_not_promptable_active(self) -> None:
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
            before_event_types = event_types(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.effective_grant_state, "active")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.preflight_state, "ready")
            self.assertEqual(result.admission_state, "admitted")
            self.assertTrue(result.permission_allowed)
            self.assertTrue(result.handler_ready)
            self.assertEqual(event_types(app_home), before_event_types)

    def test_permission_gate_after_revoke_is_promptable_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.effective_grant_state, "revoked")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.preflight_state, "admission_denied")
            self.assertEqual(result.admission_state, "denied")
            self.assertFalse(result.permission_allowed)
            self.assertEqual(event_types(app_home), before_event_types)
            assert_no_permission_prompt_events(self, event_types(app_home))

    def test_missing_database_is_not_promptable_without_initializing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "diagnostic unavailable")
            self.assertEqual(result.effective_grant_state, "unavailable")
            self.assertEqual(result.database_error, "database missing")
            self.assertFalse(database_path(app_home).exists())

    def test_source_only_plugins_are_not_promptable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "selected provider metadata unavailable")
            self.assertEqual(result.effective_grant_state, "unknown")
            self.assertIn("selected_provider_id", result.missing_subject_facts)
            self.assertIn("selected_risk_class", result.missing_subject_facts)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and confirm the intended red state**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_promptability_inspection
```

Expected result:

```text
ImportError
```

The import should fail because `inspect_system_permission_gate_promptability` does not exist yet.

Do not commit after this task. Task 3 makes these tests pass.

---

### Task 3: Implement The Promptability App-Service Query

**Files:**
- Modify: `branespace/app/services/permissions/dtos.py`
- Create: `branespace/app/services/permissions/promptability_queries.py`
- Modify: `branespace/app/services/permissions/__init__.py`
- Test: `tests/test_permission_promptability_inspection.py`

- [ ] **Step 1: Add the DTO**

In `branespace/app/services/permissions/dtos.py`, after `PermissionDecisionInspectionResult`, add:

```python

@dataclass(frozen=True)
class PermissionPromptabilityInspectionResult:
    app_home: Path | None
    source_surface: str
    diagnostic_source: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    handler_ready: bool | None
    effective_grant_state: str
    promptability: str
    promptability_reason: str
    missing_subject_facts: tuple[str, ...]
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
```

- [ ] **Step 2: Add the query module**

Create `branespace/app/services/permissions/promptability_queries.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capability_invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.store import (
    PermissionGrantReadError,
    read_permission_grants,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import PermissionGrantStatus, RiskClass

from .dtos import PermissionPromptabilityInspectionResult

SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID = (
    "ai.branespace.system.permission_gate_probe_caller"
)
SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME = "system.permission_gate_probe.observe"
PROMPTABILITY_SOURCE_SURFACE = "local_http"
PROMPTABILITY_DIAGNOSTIC_SOURCE = "local_http_capability_invocation_preflight"
PROMPTABLE = "promptable"
NOT_PROMPTABLE = "not_promptable"
EFFECTIVE_GRANT_ACTIVE = "active"
EFFECTIVE_GRANT_REVOKED = "revoked"
EFFECTIVE_GRANT_ABSENT = "absent"
EFFECTIVE_GRANT_UNAVAILABLE = "unavailable"
EFFECTIVE_GRANT_UNKNOWN = "unknown"
PROMPTABILITY_REQUIRED_REASON = "permission grant required for selected high-risk provider"
PROMPTABILITY_ALREADY_ADMITTED_REASON = "permission already admitted"
PROMPTABILITY_NOT_PERMISSION_DENIED_REASON = "request is not permission-denied"
PROMPTABILITY_SELECTED_METADATA_UNAVAILABLE_REASON = (
    "selected provider metadata unavailable"
)
PROMPTABILITY_EFFECTIVE_GRANT_UNAVAILABLE_REASON = "effective grant state unavailable"
PROMPTABILITY_CALLER_INACTIVE_REASON = "caller is not active"
PROMPTABILITY_CALLER_REQUIREMENT_MISSING_REASON = "caller does not declare capability"
PROMPTABILITY_DIAGNOSTIC_UNAVAILABLE_REASON = "diagnostic unavailable"
PROMPTABILITY_RISK_NOT_HIGH_REASON = "selected risk class is not high"


def inspect_system_permission_gate_promptability(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionPromptabilityInspectionResult:
    preflight = inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
        capability_name=SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        provider_id=None,
        plugin_source_roots=plugin_source_roots,
    )
    effective_grant_state, grant_read_error = effective_grant_state_for_preflight(
        preflight,
    )
    missing_subject_facts = missing_prompt_subject_facts(
        preflight,
        effective_grant_state=effective_grant_state,
    )
    promptability, promptability_reason = classify_promptability(
        preflight,
        effective_grant_state=effective_grant_state,
        missing_subject_facts=missing_subject_facts,
        effective_grant_read_error=grant_read_error,
    )

    return PermissionPromptabilityInspectionResult(
        app_home=preflight.app_home,
        source_surface=PROMPTABILITY_SOURCE_SURFACE,
        diagnostic_source=PROMPTABILITY_DIAGNOSTIC_SOURCE,
        caller_plugin_id=preflight.caller_plugin_id,
        capability_name=preflight.capability_name,
        requested_provider_id=preflight.requested_provider_id,
        selected_provider_id=preflight.selected_provider_id,
        selected_provider_plugin_id=preflight.selected_provider_plugin_id,
        selected_capability_name=preflight.selected_capability_name,
        selected_risk_class=preflight.selected_risk_class,
        preflight_state=preflight.preflight_state,
        preflight_reason=preflight.preflight_reason,
        admission_state=preflight.admission_state,
        admission_reason=preflight.admission_reason,
        permission_allowed=preflight.permission_allowed,
        permission_reason=preflight.permission_reason,
        caller_active=preflight.caller_active,
        caller_declares_capability=preflight.caller_declares_capability,
        handler_ready=preflight.handler_ready,
        effective_grant_state=effective_grant_state,
        promptability=promptability,
        promptability_reason=promptability_reason,
        missing_subject_facts=missing_subject_facts,
        database_error=preflight.database_error,
        grant_read_error=grant_read_error or preflight.grant_read_error,
        runtime_lifecycle_error=preflight.runtime_lifecycle_error,
        runtime_activation_error=preflight.runtime_activation_error,
        runtime_failed_import_count=preflight.runtime_failed_import_count,
        runtime_failed_entrypoint_count=preflight.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            preflight.runtime_failed_provider_validation_count
        ),
        source_error_count=preflight.source_error_count,
        source_conflict_count=preflight.source_conflict_count,
    )


def effective_grant_state_for_preflight(
    preflight: CapabilityInvocationPreflightInspectionResult,
) -> tuple[str, str | None]:
    if preflight.database_error is not None:
        return EFFECTIVE_GRANT_UNAVAILABLE, None
    if preflight.app_home is None or preflight.selected_risk_class is None:
        return EFFECTIVE_GRANT_UNKNOWN, None
    try:
        selected_risk_class = RiskClass(preflight.selected_risk_class)
    except ValueError:
        return EFFECTIVE_GRANT_UNKNOWN, None

    try:
        grant_records = read_permission_grants(
            database_path(preflight.app_home),
            caller_plugin_id=preflight.caller_plugin_id,
            capability_name=preflight.capability_name,
        )
    except PermissionGrantReadError as exc:
        return EFFECTIVE_GRANT_UNAVAILABLE, str(exc)

    matching_records = tuple(
        record for record in grant_records if record.risk_class is selected_risk_class
    )
    if any(record.status is PermissionGrantStatus.ACTIVE for record in matching_records):
        return EFFECTIVE_GRANT_ACTIVE, None
    if any(record.status is PermissionGrantStatus.REVOKED for record in matching_records):
        return EFFECTIVE_GRANT_REVOKED, None
    return EFFECTIVE_GRANT_ABSENT, None


def missing_prompt_subject_facts(
    preflight: CapabilityInvocationPreflightInspectionResult,
    *,
    effective_grant_state: str,
) -> tuple[str, ...]:
    missing: list[str] = []
    if preflight.selected_provider_id is None:
        missing.append("selected_provider_id")
    if preflight.selected_provider_plugin_id is None:
        missing.append("selected_provider_plugin_id")
    if preflight.selected_capability_name is None:
        missing.append("selected_capability_name")
    if preflight.selected_risk_class is None:
        missing.append("selected_risk_class")
    if effective_grant_state in {
        EFFECTIVE_GRANT_UNAVAILABLE,
        EFFECTIVE_GRANT_UNKNOWN,
    }:
        missing.append("effective_grant_state")
    return tuple(missing)


def classify_promptability(
    preflight: CapabilityInvocationPreflightInspectionResult,
    *,
    effective_grant_state: str,
    missing_subject_facts: tuple[str, ...],
    effective_grant_read_error: str | None,
) -> tuple[str, str]:
    if (
        preflight.database_error is not None
        or preflight.runtime_lifecycle_error is not None
        or preflight.runtime_activation_error is not None
        or preflight.runtime_failed_import_count
        + preflight.runtime_failed_entrypoint_count
        + preflight.runtime_failed_provider_validation_count
        > 0
        or effective_grant_read_error is not None
    ):
        return NOT_PROMPTABLE, PROMPTABILITY_DIAGNOSTIC_UNAVAILABLE_REASON
    if any(fact != "effective_grant_state" for fact in missing_subject_facts):
        return NOT_PROMPTABLE, PROMPTABILITY_SELECTED_METADATA_UNAVAILABLE_REASON
    if preflight.caller_active is False:
        return NOT_PROMPTABLE, PROMPTABILITY_CALLER_INACTIVE_REASON
    if preflight.caller_declares_capability is False:
        return NOT_PROMPTABLE, PROMPTABILITY_CALLER_REQUIREMENT_MISSING_REASON
    if effective_grant_state in {EFFECTIVE_GRANT_UNAVAILABLE, EFFECTIVE_GRANT_UNKNOWN}:
        return NOT_PROMPTABLE, PROMPTABILITY_EFFECTIVE_GRANT_UNAVAILABLE_REASON
    if preflight.selected_risk_class != RiskClass.HIGH.value:
        return NOT_PROMPTABLE, PROMPTABILITY_RISK_NOT_HIGH_REASON
    if effective_grant_state == EFFECTIVE_GRANT_ACTIVE:
        return NOT_PROMPTABLE, PROMPTABILITY_ALREADY_ADMITTED_REASON
    if (
        preflight.command_allowed
        and preflight.preflight_state == "admission_denied"
        and preflight.admission_state == "denied"
        and preflight.permission_allowed is False
        and effective_grant_state in {EFFECTIVE_GRANT_ABSENT, EFFECTIVE_GRANT_REVOKED}
    ):
        return PROMPTABLE, PROMPTABILITY_REQUIRED_REASON
    return NOT_PROMPTABLE, PROMPTABILITY_NOT_PERMISSION_DENIED_REASON
```

- [ ] **Step 3: Export the query and DTO**

Modify `branespace/app/services/permissions/__init__.py` to import the new query and constants:

```python
from branespace.app.services.permissions.promptability_queries import (
    NOT_PROMPTABLE,
    PROMPTABILITY_DIAGNOSTIC_SOURCE,
    PROMPTABILITY_SOURCE_SURFACE,
    PROMPTABLE,
    SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
    SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
    inspect_system_permission_gate_promptability,
)
```

Add `PermissionPromptabilityInspectionResult` to the existing import from `dtos.py`.

Add these names to `__all__`:

```python
    "NOT_PROMPTABLE",
    "PROMPTABILITY_DIAGNOSTIC_SOURCE",
    "PROMPTABILITY_SOURCE_SURFACE",
    "PROMPTABLE",
    "PermissionPromptabilityInspectionResult",
    "SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME",
    "SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID",
    "inspect_system_permission_gate_promptability",
```

- [ ] **Step 4: Run the focused service tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_promptability_inspection
```

Expected result:

```text
OK
```

- [ ] **Step 5: Run formatting on touched Python**

Run:

```sh
.venv/bin/python -m ruff format \
  branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/promptability_queries.py \
  branespace/app/services/permissions/__init__.py \
  tests/test_permission_promptability_inspection.py
```

Expected result: files formatted, with no errors.

- [ ] **Step 6: Re-run focused service tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_promptability_inspection
```

Expected result:

```text
OK
```

- [ ] **Step 7: Commit the app-service projection**

Run:

```sh
git add \
  branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/promptability_queries.py \
  branespace/app/services/permissions/__init__.py \
  tests/test_permission_promptability_inspection.py
git commit -m "Add permission promptability inspection query"
```

---

### Task 4: Add Trusted CLI Promptability Inspection

**Files:**
- Modify: `tests/test_cli.py`
- Modify: `branespace/app/cli/main.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

In `tests/test_cli.py`, immediately after `test_permission_decisions_inspect_rejects_invalid_input`, add:

```python
    def test_permission_prompts_inspect_system_gate_reports_promptable_before_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: promptable", stdout)
            self.assertIn(
                "reason: permission grant required for selected high-risk provider",
                stdout,
            )
            self.assertIn(
                "caller_plugin_id: ai.branespace.system.permission_gate_probe_caller",
                stdout,
            )
            self.assertIn("capability: system.permission_gate_probe.observe", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.permission_gate_probe.default",
                stdout,
            )
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("effective_grant_state: absent", stdout)
            self.assertIn("missing_subject_facts: none", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)

    def test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.permission_gate_probe_caller",
                    "--capability-name",
                    "system.permission_gate_probe.observe",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: not_promptable", stdout)
            self.assertIn("reason: permission already admitted", stdout)
            self.assertIn("effective_grant_state: active", stdout)
            self.assertIn("preflight_state: ready", stdout)
```

- [ ] **Step 2: Run the CLI tests and confirm the intended red state**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_promptable_before_grant \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant
```

Expected result:

```text
FAILED
```

The failure should be an argparse error because `permission-prompts` does not exist yet.

- [ ] **Step 3: Import the promptability service in the CLI**

In `branespace/app/cli/main.py`, extend the existing import from `branespace.app.services.permissions` with:

```python
    PermissionPromptabilityInspectionResult,
    inspect_system_permission_gate_promptability,
```

- [ ] **Step 4: Add the parser command**

In `build_parser()`, immediately after the `permission-decisions` parser block, add:

```python
    permission_prompts_parser = subcommands.add_parser(
        "permission-prompts",
        help="Inspect read-only permission promptability diagnostics.",
    )
    permission_prompt_subcommands = permission_prompts_parser.add_subparsers(
        dest="permission_prompts_command",
        required=True,
    )
    permission_prompts_inspect_parser = permission_prompt_subcommands.add_parser(
        "inspect-system-gate",
        help="Inspect promptability for the fixed permission gate dogfood path.",
    )
    add_home_argument(permission_prompts_inspect_parser)
    add_plugin_source_roots_argument(permission_prompts_inspect_parser)
    permission_prompts_inspect_parser.set_defaults(
        func=run_permission_prompts_inspect_system_gate,
    )
```

Do not add caller, capability, provider, payload, grant, revoke, prompt id, event id, idempotency key, request envelope, or recovery arguments.

- [ ] **Step 5: Add the CLI runner and printer**

In `branespace/app/cli/main.py`, add this runner immediately after `run_permission_decisions_inspect`:

```python
def run_permission_prompts_inspect_system_gate(args: argparse.Namespace) -> int:
    result = inspect_system_permission_gate_promptability(
        home=args.home,
        plugin_source_roots=plugin_source_roots_from_args(args),
    )

    print_permission_promptability_inspection_result(result)
    return 0
```

Add this formatter immediately after `print_permission_decision_inspection_result`:

```python
def print_permission_promptability_inspection_result(
    result: PermissionPromptabilityInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Permission promptability: {result.promptability}")
    print(f"reason: {result.promptability_reason}")
    print(f"source_surface: {result.source_surface}")
    print(f"diagnostic_source: {result.diagnostic_source}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"preflight_state: {result.preflight_state}")
    print(f"preflight_reason: {result.preflight_reason}")
    print(f"admission_state: {result.admission_state or 'none'}")
    print(f"admission_reason: {result.admission_reason or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    handler_ready = "none" if result.handler_ready is None else yes_no(result.handler_ready)
    print(f"handler_ready: {handler_ready}")
    print(f"effective_grant_state: {result.effective_grant_state}")
    missing = ", ".join(result.missing_subject_facts) if result.missing_subject_facts else "none"
    print(f"missing_subject_facts: {missing}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"grant_read_error: {result.grant_read_error or 'none'}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
```

- [ ] **Step 6: Run focused CLI tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_promptable_before_grant \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant
```

Expected result:

```text
OK
```

- [ ] **Step 7: Run CLI help smoke check**

Run:

```sh
.venv/bin/python -m branespace permission-prompts inspect-system-gate --help
```

Expected output includes:

```text
Inspect promptability for the fixed permission gate dogfood path.
```

Expected output does not include:

```text
--caller-plugin-id
--capability-name
--provider-id
--payload-json
--risk-class
--actor-id
```

- [ ] **Step 8: Format and re-run focused checks**

Run:

```sh
.venv/bin/python -m ruff format branespace/app/cli/main.py tests/test_cli.py
.venv/bin/python -m unittest \
  tests.test_permission_promptability_inspection \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_promptable_before_grant \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant
```

Expected result:

```text
OK
```

- [ ] **Step 9: Commit the trusted CLI diagnostic**

Run:

```sh
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add CLI promptability inspection"
```

---

### Task 5: Tighten Architecture Guards For ADR-054

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_architecture.py`

- [ ] **Step 1: Update the Python prompt/recovery runtime guard**

In `tests/test_architecture.py`, replace `test_python_runtime_does_not_implement_permission_prompt_or_recovery_boundary` with:

```python
    def test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary(
        self,
    ) -> None:
        source_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "app" / "services",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "runtime",
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "surfaces" / "http" / "application",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas",
        )
        allowed_promptability_paths = {
            PACKAGE_ROOT / "app" / "services" / "permissions" / "__init__.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "promptability_queries.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        }
        forbidden_everywhere_symbols = (
            "permission_recovery",
            "permission_recoveries",
            "prompt_permission",
            "recover_permission",
            "approve_permission",
            "permissionPrompt",
            "permissionPrompts",
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "append_prompt",
            "append_recovery",
            "prompt_event",
            "recovery_event",
            "permission.prompt",
            "permission.recovery",
            "kernel.permission_prompt",
            "kernel.permission.prompt",
            "kernel.permission.recovery",
        )
        promptability_symbols = (
            "permission_prompt",
            "permission_prompts",
            "promptable",
            "promptability",
            "PermissionPromptability",
        )
        offenders = []

        for source_root in source_roots:
            for path in sorted(source_root.rglob("*.py")):
                offenders.extend(text_symbol_references(path, forbidden_everywhere_symbols))
                promptability_refs = text_symbol_references(path, promptability_symbols)
                if path not in allowed_promptability_paths:
                    offenders.extend(promptability_refs)

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Add a no-HTTP-promptability-route guard**

Immediately after `test_http_routes_do_not_expose_permission_prompt_or_recovery_surface`, add:

```python
    def test_http_routes_do_not_expose_permission_promptability_surface(
        self,
    ) -> None:
        route_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")))
        forbidden_symbols = (
            "/permission-promptability",
            "/permission-prompts",
            "permission_promptability",
            "PermissionPromptability",
            "inspect_system_permission_gate_promptability",
            "promptability",
            "promptable",
        )
        offenders = []

        for route_path in route_paths:
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 3: Add app-service non-mutation guard**

Near the permission decision query architecture tests, add:

```python
    def test_permission_promptability_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        query_path = (
            PACKAGE_ROOT
            / "app"
            / "services"
            / "permissions"
            / "promptability_queries.py"
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.local_http_capability_invocations",
            "branespace.app.services.command_idempotency",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces",
            "branespace.kernel.services.permissions.grants",
            "branespace.data_layer.sqlite.command_idempotency",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.plugins",
            "plugins",
        )
        forbidden_symbols = (
            "grant_permission",
            "revoke_permission",
            "invoke_capability_from_local_http",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "prepare_capability_invocation_envelope",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "append_event",
            "SQLiteEventStore",
            "SQLiteCommandIdempotencyRegistry",
            "SQLitePluginLifecycleStore",
            "load_and_mount_plugin_runtime",
            "deliver_lifecycle_ready",
        )
        offenders = []

        for reference in import_references_with_package_context(query_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{query_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(query_path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 4: Add CLI fixed-subject guard**

Near existing CLI architecture tests, add:

```python
    def test_permission_promptability_cli_is_fixed_subject_read_only(
        self,
    ) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        source = cli_path.read_text(encoding="utf-8")
        command_index = source.index('"permission-prompts"')
        next_group_index = source.index('"capability-admissions"', command_index)
        command_block = source[command_index:next_group_index]

        forbidden_command_symbols = (
            "--caller-plugin-id",
            "--capability-name",
            "--provider-id",
            "--payload-json",
            "--risk-class",
            "--actor-id",
            "grant_permission(",
            "revoke_permission(",
            "invoke_capability_provider",
            "invoke_capability_from_local_http",
            "reserve_command_idempotency",
            "Idempotency-Key",
        )

        for symbol in forbidden_command_symbols:
            with self.subTest(symbol=symbol):
                self.assertNotIn(symbol, command_block)

        self.assertIn("inspect_system_permission_gate_promptability", source)
        self.assertIn("run_permission_prompts_inspect_system_gate", source)
```

- [ ] **Step 5: Run focused architecture tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_read_projection_boundary_has_accepted_adr \
  tests.test_architecture.ArchitectureBoundaryTests.test_http_routes_do_not_expose_permission_prompt_or_recovery_surface \
  tests.test_architecture.ArchitectureBoundaryTests.test_http_routes_do_not_expose_permission_promptability_surface \
  tests.test_architecture.ArchitectureBoundaryTests.test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_query_is_read_only_and_transport_neutral \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_promptability_cli_is_fixed_subject_read_only \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls
```

Expected result:

```text
OK
```

- [ ] **Step 6: Run architecture file formatting**

Run:

```sh
.venv/bin/python -m ruff format tests/test_architecture.py
.venv/bin/python -m unittest tests.test_architecture
```

Expected result:

```text
OK
```

- [ ] **Step 7: Commit architecture guards**

Run:

```sh
git add tests/test_architecture.py
git commit -m "Guard permission promptability read boundary"
```

---

### Task 6: Final Verification And Cleanup

**Files:**
- Verify all touched files.
- Do not add new files unless a previous task found a scoped test gap.

- [ ] **Step 1: Run focused ADR-054 verification**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_permission_promptability_inspection \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_promptable_before_grant \
  tests.test_cli.CliTests.test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant \
  tests.test_architecture \
  tests.test_local_http_capability_invocations
```

Expected result:

```text
OK
```

The known `httpx2/_models.py:397` deprecation warning may appear in broader HTTP tests. It is acceptable only if tests pass.

- [ ] **Step 2: Run full Python verification**

Run:

```sh
.venv/bin/python -m unittest
```

Expected result:

```text
OK
```

- [ ] **Step 3: Run lint and format checks**

Run:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected result:

```text
All checks passed!
```

and:

```text
files already formatted
```

- [ ] **Step 4: Run Web Shell checks**

Run:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result: both commands exit `0`.

- [ ] **Step 5: Run whitespace and status checks**

Run:

```sh
git diff --check
git status --short --branch
git log --oneline -8
```

Expected result:

```text
git diff --check
```

prints nothing.

`git status --short --branch` should show the ADR-054 branch with no unstaged files after any final commit.

- [ ] **Step 6: Commit any final verification-only fixes**

Only if Step 1 through Step 5 forced small formatting or test-maintenance edits, run:

```sh
git add <exact files changed by verification fixes>
git commit -m "Tighten permission promptability verification"
```

If no files changed, do not create an empty commit.

---

## Self-Review Checklist

- Spec coverage:
  - Fixed app-service projection: Task 3.
  - Trusted CLI-only exposure: Task 4.
  - ADR-054 documentation: Task 1.
  - No HTTP/Web Shell promptability: Task 5.
  - No mutation, idempotency, envelopes, traces, prompt events, provider invocation: Tasks 2, 3, and 5.
  - Grant states `active`, `revoked`, `absent`, `unavailable`, `unknown`: Tasks 2 and 3.
  - Existing local HTTP denial and trusted CLI trace behavior preserved: Tasks 5 and 6.
- Placeholder scan: no placeholder red flags or hand-wavy test steps.
- Type consistency:
  - Query function: `inspect_system_permission_gate_promptability`.
  - DTO: `PermissionPromptabilityInspectionResult`.
  - CLI command: `permission-prompts inspect-system-gate`.
  - Promptability values: `promptable`, `not_promptable`.
  - Grant states: `active`, `revoked`, `absent`, `unavailable`, `unknown`.
