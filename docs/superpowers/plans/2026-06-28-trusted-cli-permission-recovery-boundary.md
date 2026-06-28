# Trusted CLI Permission Recovery Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-057 and implement one fixed trusted CLI recovery command that grants the system permission gate dogfood capability only when current promptability says it is recoverable.

**Architecture:** Compose the existing fixed promptability query with the existing durable grant command path. Put the recovery command in `app/services/permissions` as transport-neutral application composition, expose it through `branespace permission-prompts recover-system-gate`, and keep all mutation in the existing grant lifecycle. Do not add HTTP recovery, Web Shell recovery, prompt persistence, prompt events, retry, replay, provider invocation, idempotency, envelopes, traces, migrations, or generic subject controls.

**Tech Stack:** Python 3.14, dataclasses, existing permission app services, existing CLI parser, SQLite-backed grant lifecycle through `grant_permission`, `unittest`, `ruff`, existing Web Shell typecheck/build.

---

## File Structure

- Created before implementation:
  - `docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md`
  - `docs/superpowers/specs/2026-06-28-trusted-cli-permission-recovery-boundary-design.md`
- Modify `tests/test_architecture.py`
  - Add ADR-057 accepted-document guard.
  - Add recovery service guard.
  - Add CLI fixed-subject argument guard.
  - Keep HTTP and Web Shell recovery forbidden.
  - Allow promptability references from `recovery_commands.py` only for this ADR.
- Create `tests/test_permission_recovery_commands.py`
  - Service-level recovery tests for before grant, after grant, after revoke, missing database, grant-read error, and non-mutation.
- Modify `tests/test_cli.py`
  - CLI tests for `permission-prompts recover-system-gate`.
  - CLI parser rejection tests for generic recovery controls.
- Modify `branespace/app/services/permissions/dtos.py`
  - Add bounded `PermissionRecoveryCommandResult`.
- Create `branespace/app/services/permissions/recovery_commands.py`
  - Compose promptability inspection and `grant_permission`.
  - Own no SQL, no provider invocation, no trace, no idempotency, and no prompt event append.
- Modify `branespace/app/services/permissions/__init__.py`
  - Export only the recovery DTO, command, and error needed by CLI/tests.
- Modify `branespace/app/cli/main.py`
  - Add `permission-prompts recover-system-gate`.
  - Call the recovery service using `LOCAL_CLI_COMMAND_ORIGIN`.
  - Print bounded output and return non-zero for not-recovered states.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/surfaces/http/**`
- `branespace/app/server/**`
- `plugins/**`
- `shell/web/src/**`

Stop and revise the plan if implementation pressure appears to add HTTP recovery, Web Shell recovery controls, prompt records, recovery records, request replay, idempotency reservation, request envelopes, provider invocation, traces, background workers, settings, secrets, migrations, or generic recovery controls.

---

### Task 1: Add ADR-057 Architecture Guards In Red State

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md`
- Reference: `branespace/app/services/permissions/promptability_queries.py`
- Reference: `branespace/app/services/permissions/commands.py`
- Reference: `branespace/app/cli/main.py`

- [ ] **Step 1: Add the accepted ADR guard**

Add a test named:

```python
def test_trusted_cli_permission_recovery_boundary_has_accepted_adr(self) -> None:
```

Use this body:

```python
adr_path = PROJECT_ROOT / "docs" / "adr" / "ADR-057-trusted-cli-permission-recovery-boundary.md"
source = adr_path.read_text(encoding="utf-8")
required_snippets = (
    "# ADR-057: Trusted CLI Permission Recovery Boundary",
    "## Status\n\nAccepted",
    "Use Option B.",
    "branespace permission-prompts recover-system-gate",
    "Promptability is diagnostic, not authority.",
    "inspect_system_permission_gate_promptability",
    "grant_permission(",
    "no HTTP recovery routes",
    "no Web Shell recovery controls",
    "no retry or replay",
    "no idempotency reservation",
    "no capability invocation traces",
    "no generic recovery",
)
self.assertTrue(adr_path.is_file())
for snippet in required_snippets:
    with self.subTest(snippet=snippet):
        self.assertIn(snippet, source)
```

- [ ] **Step 2: Allow the recovery service to reference promptability**

In `test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary`, add this path to `allowed_promptability_paths`:

```python
PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py",
```

Do not allow promptability references in HTTP, shell, data-layer, kernel, plugin source, or unrelated app services.

- [ ] **Step 3: Add the recovery service guard**

Add a test named:

```python
def test_permission_recovery_command_is_fixed_subject_cli_only(self) -> None:
```

Use this structure:

```python
service_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py"
source = service_path.read_text(encoding="utf-8")
tree = ast.parse(source)
command = find_function_definition(tree, "recover_system_permission_gate_prompt")
self.assertIsNotNone(command)
assert command is not None
parameter_names = tuple(
    argument.arg
    for argument in (
        command.args.posonlyargs + command.args.args + command.args.kwonlyargs
    )
)
self.assertEqual(
    parameter_names,
    ("home", "plugin_source_roots", "command_origin", "actor_id"),
)
command_source = ast.get_source_segment(source, command)
self.assertIsNotNone(command_source)
assert command_source is not None
self.assertLess(
    command_source.index("inspect_system_permission_gate_promptability("),
    command_source.index("grant_permission("),
)
self.assertIn("SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID", source)
self.assertIn("SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME", source)
self.assertIn("RiskClass.HIGH.value", source)
self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", source)
self.assertIn("PermissionRecoveryCommandError", source)
```

Then scan imports and symbols:

```python
forbidden_import_roots = (
    "branespace.app.server",
    "branespace.app.cli",
    "branespace.surfaces",
    "branespace.data_layer",
    "branespace.app.services.capability_invocations",
    "branespace.app.services.local_http_capability_invocations",
    "branespace.app.services.command_idempotency",
    "branespace.app.services.capability_invocation_envelopes",
    "branespace.app.services.capability_invocation_traces",
    "plugins",
)
forbidden_symbols = (
    "connect_database",
    "SQLitePermissionGrantStore",
    "SQLiteEventStore",
    "PermissionGrantService",
    "invoke_capability_provider",
    "invoke_capability_provider_with_trace",
    "invoke_capability_from_local_http",
    "reserve_command_idempotency",
    "complete_command_idempotency",
    "fail_command_idempotency",
    "prepare_capability_invocation_envelope",
    "CapabilityInvocationRequestEnvelope",
    "CapabilityInvocationResponseEnvelope",
    "append_prompt",
    "append_recovery",
    "prompt_event",
    "recovery_event",
    "permission.prompt",
    "permission.recovery",
    "create_job",
    "create_run",
    "create_brane",
    "create_relation",
)
offenders = []
for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
    if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
        offenders.append(
            f"{service_path.relative_to(PACKAGE_ROOT)} imports "
            f"{reference.module_name} on line {reference.lineno}"
        )
offenders.extend(text_symbol_references(service_path, forbidden_symbols))
self.assertEqual(offenders, [])
```

- [ ] **Step 4: Add the CLI parser guard**

Add a test named:

```python
def test_permission_recovery_cli_is_fixed_subject_without_generic_controls(self) -> None:
```

Use AST/source scans to assert:

```python
cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
source = cli_path.read_text(encoding="utf-8")
self.assertIn('"recover-system-gate"', source)
self.assertIn("run_permission_prompts_recover_system_gate", source)
self.assertIn("recover_system_permission_gate_prompt(", source)
self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", source)
```

Extract the parser section between `"recover-system-gate"` and the next top-level parser block and assert it includes only:

```python
allowed_cli_snippets = (
    "add_home_argument(permission_prompts_recover_parser)",
    "add_plugin_source_roots_argument(permission_prompts_recover_parser)",
    '"--actor-id"',
)
for snippet in allowed_cli_snippets:
    self.assertIn(snippet, recover_parser_source)
```

Reject generic controls inside that parser section:

```python
forbidden_cli_args = (
    "--caller-plugin-id",
    "--capability-name",
    "--provider-id",
    "--payload-json",
    "--risk-class",
    "--source-surface",
    "--prompt-id",
    "--request-id",
    "--idempotency-key",
)
self.assertEqual([arg for arg in forbidden_cli_args if arg in recover_parser_source], [])
```

- [ ] **Step 5: Add HTTP and Web Shell no-recovery guards**

Add or extend guards so:

```python
for path in sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")):
    source = path.read_text(encoding="utf-8")
    self.assertNotIn("/permission-recovery", source)
    self.assertNotIn("/permission-prompts", source)
    self.assertNotIn("recover-system-gate", source)
    self.assertNotIn("recover_system_permission_gate_prompt", source)

sources = shell_web_source_map()
for relative_path, source in sorted(sources.items()):
    self.assertNotIn("/api/v1/permission-recovery", source)
    self.assertNotIn("/api/v1/permission-prompts", source)
    self.assertNotIn("recover-system-gate", source)
    self.assertNotIn("recoverPermission", source)
    self.assertNotIn("PermissionRecovery", source)
```

- [ ] **Step 6: Run focused red-state verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_trusted_cli_permission_recovery_boundary_has_accepted_adr tests.test_architecture.ArchitectureBoundaryTests.test_permission_recovery_command_is_fixed_subject_cli_only tests.test_architecture.ArchitectureBoundaryTests.test_permission_recovery_cli_is_fixed_subject_without_generic_controls
```

Expected result: ADR guard passes. Recovery service and CLI guards fail because `recovery_commands.py` and CLI recovery wiring do not exist yet.

- [ ] **Step 7: Commit**

```sh
git add tests/test_architecture.py docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md
git commit -m "Guard trusted CLI permission recovery boundary"
```

---

### Task 2: Add Permission Recovery Service Tests In Red State

**Files:**
- Create: `tests/test_permission_recovery_commands.py`
- Reference: `tests/test_permission_promptability_inspection.py`
- Reference: `tests/test_local_http_capability_invocations.py`
- Reference: `tests/test_capability_admission_inspection.py`

- [ ] **Step 1: Create the service test file**

Create `tests/test_permission_recovery_commands.py` with these imports and helpers:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.permissions import inspect_system_permission_gate_promptability
from branespace.app.services.permissions.recovery_commands import (
    recover_system_permission_gate_prompt,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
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
from tests.test_permission_promptability_inspection import permission_grant_rows
```

Add this setup helper:

```python
def initialized_permission_gate_home(tmpdir: str) -> Path:
    app_home = initialized_home(Path(tmpdir))
    install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
    install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
    return app_home
```

- [ ] **Step 2: Add the before-grant recovery test**

Add:

```python
class PermissionRecoveryCommandTests(unittest.TestCase):
    def test_permission_gate_recovery_before_grant_creates_active_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.promptability, "promptable")
            self.assertEqual(result.effective_grant_state_before, "absent")
            self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "high")
            self.assertEqual(result.grant_status, "active")
            self.assertEqual(result.granted_by, "local-user")
            self.assertFalse(result.already_granted)
            self.assertFalse(result.reactivated)
            rows = permission_grant_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(rows[0]["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(rows[0]["risk_class"], "high")
            self.assertEqual(rows[0]["status"], "active")
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types.count("kernel.permission.granted"), 1)
            self.assertEqual(
                tuple(event for event in after_event_types if event not in before_event_types),
                ("kernel.permission.granted",),
            )
            assert_no_permission_prompt_events(self, after_event_types)
```

- [ ] **Step 3: Add the after-recovery promptability test**

Add:

```python
    def test_permission_gate_recovery_makes_promptability_not_promptable_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)

            recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            result = inspect_system_permission_gate_promptability(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "permission already admitted")
            self.assertEqual(result.effective_grant_state, "active")
            self.assertEqual(result.preflight_state, "ready")
            self.assertEqual(result.admission_state, "admitted")
            self.assertTrue(result.permission_allowed)
```

- [ ] **Step 4: Add revoked-grant recovery test**

Add:

```python
    def test_permission_gate_recovery_after_revoke_reactivates_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="recover-user",
            )

            self.assertEqual(result.recovery_state, "recovered")
            self.assertEqual(result.effective_grant_state_before, "revoked")
            self.assertEqual(result.grant_status, "active")
            self.assertEqual(result.granted_by, "recover-user")
            self.assertTrue(result.reactivated)
            self.assertFalse(result.already_granted)
            rows = permission_grant_rows(app_home)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "active")
            self.assertEqual(rows[0]["revoked_by"], None)
            self.assertEqual(rows[0]["revoked_at"], None)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, event_types(app_home))
```

- [ ] **Step 5: Add non-recoverable no-mutation tests**

Add:

```python
    def test_not_promptable_source_only_state_does_not_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            before_event_types = event_types(app_home)
            before_grants = permission_grant_rows(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.grant_status, None)
            self.assertEqual(result.effective_grant_state_before, "unknown")
            self.assertEqual(event_types(app_home), before_event_types)
            self.assertEqual(permission_grant_rows(app_home), before_grants)
            self.assertEqual(command_idempotency_rows(app_home), ())
            self.assertEqual(capability_invocation_trace_events(app_home), ())
            assert_no_permission_prompt_events(self, event_types(app_home))

    def test_missing_database_does_not_initialize_or_mutate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.effective_grant_state_before, "unavailable")
            self.assertEqual(result.grant_status, None)
            self.assertFalse(database_path(app_home).exists())

    def test_grant_read_error_refuses_recovery_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")
                connection.commit()
            before_event_types = event_types(app_home)

            result = recover_system_permission_gate_prompt(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            self.assertEqual(result.recovery_state, "not_recovered")
            self.assertEqual(result.promptability, "not_promptable")
            self.assertEqual(result.promptability_reason, "diagnostic unavailable")
            self.assertEqual(result.effective_grant_state_before, "unavailable")
            self.assertEqual(result.grant_status, None)
            self.assertEqual(event_types(app_home), before_event_types)
            assert_no_permission_prompt_events(self, event_types(app_home))
```

- [ ] **Step 6: Run red-state verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_recovery_commands
```

Expected result: import failure for `branespace.app.services.permissions.recovery_commands` or missing `recover_system_permission_gate_prompt`.

- [ ] **Step 7: Commit**

```sh
git add tests/test_permission_recovery_commands.py
git commit -m "Test trusted CLI permission recovery service"
```

---

### Task 3: Implement Transport-Neutral Recovery Service

**Files:**
- Modify: `branespace/app/services/permissions/dtos.py`
- Create: `branespace/app/services/permissions/recovery_commands.py`
- Modify: `branespace/app/services/permissions/__init__.py`

- [ ] **Step 1: Add the bounded DTO**

Append this dataclass to `branespace/app/services/permissions/dtos.py`:

```python
@dataclass(frozen=True)
class PermissionRecoveryCommandResult:
    recovery_state: str
    recovery_reason: str
    app_home: Path | None
    caller_plugin_id: str
    capability_name: str
    selected_provider_id: str | None
    selected_risk_class: str | None
    promptability: str
    promptability_reason: str
    effective_grant_state_before: str
    grant_status: str | None
    granted_by: str | None
    granted_at: str | None
    already_granted: bool
    reactivated: bool
    actor_id: str | None
```

- [ ] **Step 2: Create the recovery command service**

Create `branespace/app/services/permissions/recovery_commands.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import RiskClass

from .commands import PermissionGrantCommandError, grant_permission
from .dtos import PermissionPromptabilityInspectionResult, PermissionRecoveryCommandResult
from .promptability_queries import (
    EFFECTIVE_GRANT_ABSENT,
    EFFECTIVE_GRANT_REVOKED,
    PROMPTABLE,
    SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
    SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
    inspect_system_permission_gate_promptability,
)

RECOVERY_RECOVERED = "recovered"
RECOVERY_NOT_RECOVERED = "not_recovered"
RECOVERY_ALLOWED_REASON = "fixed system permission gate promptability recovered"
RECOVERY_NOT_PROMPTABLE_REASON = "permission promptability is not currently recoverable"
RECOVERY_SUBJECT_MISMATCH_REASON = "fixed recovery subject facts did not match"
RECOVERY_COMMAND_ORIGIN_REASON = "permission recovery command is trusted CLI only"


class PermissionRecoveryCommandError(RuntimeError):
    """Raised when permission recovery cannot be attempted safely."""


def recover_system_permission_gate_prompt(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionRecoveryCommandResult:
    if command_origin != LOCAL_CLI_COMMAND_ORIGIN:
        raise PermissionRecoveryCommandError(RECOVERY_COMMAND_ORIGIN_REASON)

    promptability = inspect_system_permission_gate_promptability(
        home=home,
        plugin_source_roots=plugin_source_roots,
    )
    not_recovered = not_recovered_result(promptability, actor_id=actor_id)
    if not recovery_is_allowed(promptability):
        return not_recovered

    try:
        grant = grant_permission(
            home=home,
            caller_plugin_id=SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
            capability_name=SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH.value,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    except PermissionGrantCommandError as exc:
        raise PermissionRecoveryCommandError(str(exc)) from exc

    return PermissionRecoveryCommandResult(
        recovery_state=RECOVERY_RECOVERED,
        recovery_reason=RECOVERY_ALLOWED_REASON,
        app_home=promptability.app_home,
        caller_plugin_id=promptability.caller_plugin_id,
        capability_name=promptability.capability_name,
        selected_provider_id=promptability.selected_provider_id,
        selected_risk_class=promptability.selected_risk_class,
        promptability=promptability.promptability,
        promptability_reason=promptability.promptability_reason,
        effective_grant_state_before=promptability.effective_grant_state,
        grant_status=grant.status,
        granted_by=grant.granted_by,
        granted_at=grant.granted_at,
        already_granted=grant.already_granted,
        reactivated=grant.reactivated,
        actor_id=actor_id,
    )


def recovery_is_allowed(result: PermissionPromptabilityInspectionResult) -> bool:
    return (
        result.promptability == PROMPTABLE
        and result.caller_plugin_id == SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID
        and result.capability_name == SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME
        and result.selected_risk_class == RiskClass.HIGH.value
        and result.effective_grant_state in {EFFECTIVE_GRANT_ABSENT, EFFECTIVE_GRANT_REVOKED}
        and not result.missing_subject_facts
        and result.selected_provider_id is not None
        and result.selected_provider_plugin_id is not None
        and result.selected_capability_name == SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME
        and result.database_error is None
        and result.grant_read_error is None
        and result.runtime_lifecycle_error is None
        and result.runtime_activation_error is None
        and result.runtime_failed_import_count == 0
        and result.runtime_failed_entrypoint_count == 0
        and result.runtime_failed_provider_validation_count == 0
        and result.source_error_count == 0
        and result.source_conflict_count == 0
    )


def not_recovered_result(
    result: PermissionPromptabilityInspectionResult,
    *,
    actor_id: str | None,
) -> PermissionRecoveryCommandResult:
    reason = RECOVERY_NOT_PROMPTABLE_REASON
    if (
        result.promptability == PROMPTABLE
        and (
            result.caller_plugin_id != SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID
            or result.capability_name != SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME
            or result.selected_risk_class != RiskClass.HIGH.value
            or result.missing_subject_facts
        )
    ):
        reason = RECOVERY_SUBJECT_MISMATCH_REASON

    return PermissionRecoveryCommandResult(
        recovery_state=RECOVERY_NOT_RECOVERED,
        recovery_reason=reason,
        app_home=result.app_home,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        selected_provider_id=result.selected_provider_id,
        selected_risk_class=result.selected_risk_class,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        effective_grant_state_before=result.effective_grant_state,
        grant_status=None,
        granted_by=None,
        granted_at=None,
        already_granted=False,
        reactivated=False,
        actor_id=actor_id,
    )
```

- [ ] **Step 3: Export the new service symbols**

Modify `branespace/app/services/permissions/__init__.py`:

```python
from branespace.app.services.permissions.dtos import (
    PermissionRecoveryCommandResult,
)
from branespace.app.services.permissions.recovery_commands import (
    PermissionRecoveryCommandError,
    recover_system_permission_gate_prompt,
)
```

Add these names to `__all__`:

```python
"PermissionRecoveryCommandError",
"PermissionRecoveryCommandResult",
"recover_system_permission_gate_prompt",
```

- [ ] **Step 4: Run focused service tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_recovery_commands
```

Expected result: all tests in `tests.test_permission_recovery_commands` pass.

- [ ] **Step 5: Run architecture tests added in Task 1**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_permission_recovery_command_is_fixed_subject_cli_only tests.test_architecture.ArchitectureBoundaryTests.test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary
```

Expected result: both tests pass after allowing only `recovery_commands.py` to reference promptability.

- [ ] **Step 6: Commit**

```sh
git add branespace/app/services/permissions/dtos.py branespace/app/services/permissions/recovery_commands.py branespace/app/services/permissions/__init__.py
git commit -m "Add trusted CLI permission recovery service"
```

---

### Task 4: Add CLI Recovery Tests In Red State

**Files:**
- Modify: `tests/test_cli.py`
- Reference: existing `permission-prompts inspect-system-gate` tests in `tests/test_cli.py`

- [ ] **Step 1: Add recover-before-grant CLI test**

Add this test near the existing permission promptability CLI tests:

```python
def test_permission_prompts_recover_system_gate_recovers_before_grant(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        self.run_cli(["init", "--home", str(app_home)])
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

        code, stdout, stderr = self.run_cli(
            [
                "permission-prompts",
                "recover-system-gate",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--actor-id",
                "local-user",
            ]
        )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission recovery: recovered", stdout)
        self.assertIn("reason: fixed system permission gate promptability recovered", stdout)
        self.assertIn("promptability: promptable", stdout)
        self.assertIn("effective_grant_state_before: absent", stdout)
        self.assertIn("caller_plugin_id: ai.branespace.system.permission_gate_probe_caller", stdout)
        self.assertIn("capability: system.permission_gate_probe.observe", stdout)
        self.assertIn("selected_risk_class: high", stdout)
        self.assertIn("grant_status: active", stdout)
        self.assertIn("granted_by: local-user", stdout)
        self.assertIn("already_granted: no", stdout)
        self.assertIn("reactivated: no", stdout)
        self.assertNotIn(str(plugin_source_root), stdout)
```

- [ ] **Step 2: Add not-recovered active-grant CLI test**

Add:

```python
def test_permission_prompts_recover_system_gate_refuses_after_grant(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        self.run_cli(["init", "--home", str(app_home)])
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
        self.run_cli(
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

        code, stdout, stderr = self.run_cli(
            [
                "permission-prompts",
                "recover-system-gate",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 1, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission recovery: not_recovered", stdout)
        self.assertIn("promptability: not_promptable", stdout)
        self.assertIn("promptability_reason: permission already admitted", stdout)
        self.assertIn("effective_grant_state_before: active", stdout)
        self.assertIn("grant_status: none", stdout)
        self.assertNotIn(str(plugin_source_root), stdout)
```

- [ ] **Step 3: Add revoked-grant reactivation CLI test**

Add:

```python
def test_permission_prompts_recover_system_gate_reactivates_revoked_grant(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        plugin_source_root = PROJECT_ROOT / "plugins"
        self.run_cli(["init", "--home", str(app_home)])
        self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
        self.run_cli(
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
        self.run_cli(
            [
                "permission-grants",
                "revoke",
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

        code, stdout, stderr = self.run_cli(
            [
                "permission-prompts",
                "recover-system-gate",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission recovery: recovered", stdout)
        self.assertIn("effective_grant_state_before: revoked", stdout)
        self.assertIn("grant_status: active", stdout)
        self.assertIn("reactivated: yes", stdout)
```

- [ ] **Step 4: Add parser rejection test**

Add:

```python
def test_permission_prompts_recover_system_gate_rejects_generic_controls(self) -> None:
    forbidden_args = (
        ("--caller-plugin-id", "ai.branespace.system.permission_gate_probe_caller"),
        ("--capability-name", "system.permission_gate_probe.observe"),
        ("--provider-id", "provider"),
        ("--payload-json", "{}"),
        ("--risk-class", "high"),
        ("--source-surface", "local_http"),
        ("--prompt-id", "prompt-1"),
        ("--request-id", "request-1"),
        ("--idempotency-key", "idem-1"),
    )
    for flag, value in forbidden_args:
        with self.subTest(flag=flag):
            code, stdout, stderr = self.run_cli(
                ["permission-prompts", "recover-system-gate", flag, value]
            )
            self.assertEqual(code, 2, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments", stderr)
```

- [ ] **Step 5: Run red-state CLI tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_recovers_before_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_refuses_after_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_reactivates_revoked_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_rejects_generic_controls
```

Expected result: parser tests fail because `recover-system-gate` is not wired yet.

- [ ] **Step 6: Commit**

```sh
git add tests/test_cli.py
git commit -m "Test trusted CLI permission recovery command"
```

---

### Task 5: Implement CLI Recovery Command

**Files:**
- Modify: `branespace/app/cli/main.py`

- [ ] **Step 1: Import recovery service symbols**

Extend the permissions import block:

```python
from branespace.app.services.permissions import (
    PermissionRecoveryCommandError,
    PermissionRecoveryCommandResult,
    recover_system_permission_gate_prompt,
)
```

If import grouping is clearer in the existing file, keep the current grouping and add these names to it.

- [ ] **Step 2: Add parser wiring**

After the existing `inspect-system-gate` parser, add:

```python
permission_prompts_recover_parser = permission_prompt_subcommands.add_parser(
    "recover-system-gate",
    help="Recover the fixed permission gate dogfood path when promptable.",
    description="Recover the fixed permission gate dogfood path when promptable.",
)
add_home_argument(permission_prompts_recover_parser)
add_plugin_source_roots_argument(permission_prompts_recover_parser)
permission_prompts_recover_parser.add_argument(
    "--actor-id",
    default=None,
    help="Optional local actor id recording who recovered permission.",
)
permission_prompts_recover_parser.set_defaults(
    func=run_permission_prompts_recover_system_gate,
)
```

Do not add caller, capability, provider, payload, risk, source-surface, prompt id, request id, idempotency, retry, replay, or source-root controls beyond `--plugin-source-root`.

- [ ] **Step 3: Add the runner**

Near `run_permission_prompts_inspect_system_gate`, add:

```python
def run_permission_prompts_recover_system_gate(args: argparse.Namespace) -> int:
    try:
        result = recover_system_permission_gate_prompt(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionRecoveryCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_recovery_command_result(result)
    return 0 if result.recovery_state == "recovered" else 1
```

- [ ] **Step 4: Add bounded output formatter**

Near the permission output formatters, add:

```python
def print_permission_recovery_command_result(
    result: PermissionRecoveryCommandResult,
) -> None:
    print(f"Permission recovery: {result.recovery_state}")
    print(f"reason: {result.recovery_reason}")
    print(f"Branespace home: {result.app_home}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"promptability: {result.promptability}")
    print(f"promptability_reason: {result.promptability_reason}")
    print(f"effective_grant_state_before: {result.effective_grant_state_before}")
    print(f"grant_status: {result.grant_status or 'none'}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at or 'none'}")
    print(f"already_granted: {yes_no(result.already_granted)}")
    print(f"reactivated: {yes_no(result.reactivated)}")
    if result.actor_id is not None:
        print(f"actor_id: {result.actor_id}")
```

This output deliberately omits plugin source roots, payloads, headers, idempotency keys, source paths, provider payloads, event JSON, tracebacks, authority tokens, settings, and secrets.

- [ ] **Step 5: Run focused CLI tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_recovers_before_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_refuses_after_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_reactivates_revoked_grant tests.test_cli.BranespaceCliTests.test_permission_prompts_recover_system_gate_rejects_generic_controls
```

Expected result: all four tests pass.

- [ ] **Step 6: Run architecture CLI guard**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_permission_recovery_cli_is_fixed_subject_without_generic_controls
```

Expected result: pass.

- [ ] **Step 7: Commit**

```sh
git add branespace/app/cli/main.py
git commit -m "Add trusted CLI permission recovery command"
```

---

### Task 6: Strengthen Non-Mutation And No-HTTP/Web-Shell Guards

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `branespace/surfaces/http/routes/permissions.py`
- Reference: `shell/web/src/host/PermissionPromptabilityPanel.tsx`

- [ ] **Step 1: Add a recovery no-HTTP route guard**

Add a test named:

```python
def test_permission_recovery_has_no_http_surface(self) -> None:
```

Use:

```python
http_roots = (
    PACKAGE_ROOT / "surfaces" / "http",
    PACKAGE_ROOT / "app" / "server",
)
for root in http_roots:
    for path in sorted(root.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        self.assertNotIn("/permission-recovery", source)
        self.assertNotIn("/permission-prompts", source)
        self.assertNotIn("recover-system-gate", source)
        self.assertNotIn("recover_system_permission_gate_prompt", source)
        self.assertNotIn("PermissionRecoveryCommandResult", source)
```

- [ ] **Step 2: Add a recovery no-Web-Shell guard**

Add a test named:

```python
def test_web_shell_permission_recovery_controls_remain_absent_after_cli_recovery(self) -> None:
```

Use:

```python
sources = shell_web_source_map()
forbidden_symbols = (
    "/api/v1/permission-recovery",
    "/api/v1/permission-prompts",
    "recover-system-gate",
    "recoverPermission",
    "PermissionRecovery",
    "permissionRecovery",
    "Recover permission",
    "Recovery prompt",
    "permission recovery",
)
offenders = tuple(
    f"{relative_path} references {symbol}"
    for relative_path, source in sorted(sources.items())
    for symbol in forbidden_symbols
    if symbol in source
)
self.assertEqual(offenders, ())
```

- [ ] **Step 3: Add an app-service non-mutation guard**

Extend `test_permission_recovery_command_is_fixed_subject_cli_only` or add:

```python
def test_permission_recovery_service_has_no_replay_trace_or_prompt_side_effects(self) -> None:
```

Scan `branespace/app/services/permissions/recovery_commands.py` for:

```python
forbidden_symbols = (
    "invoke_capability_provider",
    "invoke_capability_provider_with_trace",
    "invoke_capability_from_local_http",
    "reserve_command_idempotency",
    "complete_command_idempotency",
    "fail_command_idempotency",
    "prepare_capability_invocation_envelope",
    "CapabilityInvocationRequestEnvelope",
    "CapabilityInvocationResponseEnvelope",
    "SQLiteEventStore",
    "append_event",
    "append_prompt",
    "append_recovery",
    "prompt_event",
    "recovery_event",
    "permission.prompt",
    "permission.recovery",
    "create_job",
    "create_run",
    "create_move",
    "create_brane",
    "create_relation",
)
self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())
```

- [ ] **Step 4: Run focused architecture verification**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected result: architecture tests pass.

- [ ] **Step 5: Commit**

```sh
git add tests/test_architecture.py
git commit -m "Guard permission recovery no-mutation boundaries"
```

---

### Task 7: Full Verification And Merge Readiness

**Files:**
- Verify whole repo. Do not edit unless verification finds a bug.

- [ ] **Step 1: Run full Python tests**

Run:

```sh
.venv/bin/python -m unittest
```

Expected result: all tests pass. Existing HTTP test warning about `httpx2/_models.py:397: DeprecationWarning: Use 'content=<...>' to upload raw bytes/text content.` is not a failure by itself.

- [ ] **Step 2: Run ruff lint**

Run:

```sh
.venv/bin/python -m ruff check .
```

Expected result: pass.

- [ ] **Step 3: Run ruff format check**

Run:

```sh
.venv/bin/python -m ruff format --check .
```

Expected result: pass.

- [ ] **Step 4: Run Web Shell typecheck**

Run:

```sh
npm --prefix shell/web run typecheck
```

Expected result: pass.

- [ ] **Step 5: Run Web Shell build**

Run:

```sh
npm --prefix shell/web run build
```

Expected result: pass.

- [ ] **Step 6: Check whitespace**

Run:

```sh
git diff --check
```

Expected result: no output.

- [ ] **Step 7: Review final diff**

Run:

```sh
git status --short --branch
git log --oneline -6
git diff --stat main...HEAD
```

Expected result: only ADR-057, plan/spec, recovery app-service, CLI, and tests changed.

- [ ] **Step 8: Commit any verification fixes**

If verification requires fixes, make the smallest fix and commit:

```sh
git add <fixed-files>
git commit -m "Fix trusted CLI permission recovery verification"
```

Do not merge until all verification commands above pass.

---

## Self Review

- Spec coverage: ADR accepted, fixed CLI command, promptability gate, durable grant lifecycle delegation, bounded output, no HTTP recovery, no Web Shell recovery, no prompt persistence/events, no replay, no idempotency, no envelopes, no traces, no provider invocation, no migrations, and full verification are all covered by tasks.
- Placeholder scan: no task contains placeholder markers or an unspecified "handle edge cases" instruction.
- Type consistency: `PermissionRecoveryCommandResult`, `PermissionRecoveryCommandError`, and `recover_system_permission_gate_prompt` are named consistently across DTO, service, exports, CLI, tests, and architecture guards.
