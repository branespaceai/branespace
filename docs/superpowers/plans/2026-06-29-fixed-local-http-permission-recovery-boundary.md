# Fixed Local HTTP Permission Recovery Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-058 and implement one fixed local HTTP permission recovery command for the system permission gate dogfood subject.

**Architecture:** Reuse the existing fixed promptability query and durable permission grant lifecycle. Keep the generic grant command CLI-only, add a separate fixed local HTTP recovery command admission path, expose one thin `POST /api/v1/permission-recovery/system-gate` route, and keep Web Shell recovery out of scope.

**Tech Stack:** Python 3.14, dataclasses, FastAPI route layer, existing app-service composition, existing SQLite-backed permission grant lifecycle, `unittest`, `ruff`, existing Web Shell typecheck/build.

---

## Boundary Audit Summary

The pre-plan audit found the architectural pressure points:

- `branespace/app/services/permissions/commands.py` currently admits generic permission grant/revoke commands only from `local.cli`. Preserve this.
- `branespace/app/services/permissions/recovery_commands.py` already owns fixed recovery eligibility rules. Extend it carefully instead of creating a generic recovery subsystem.
- `branespace/surfaces/http/routes/permissions.py` already owns permission HTTP routes and authority verification for promptability. Add the fixed recovery route there.
- `branespace/app/server/permissions.py` already owns permission app-service to HTTP projection adapters. Add the recovery adapter there.
- Existing architecture guards intentionally forbid HTTP recovery. Replace broad forbiddance with a precise allowlist for exactly one `POST /api/v1/permission-recovery/system-gate` route and keep all Web Shell recovery forbidden.

ADR-058 intentionally chooses:

- no `Idempotency-Key`;
- no idempotency reservation;
- no command metadata in the HTTP response;
- no request body binding;
- no Web Shell changes;
- no database migrations;
- no prompt events or recovery events;
- no provider invocation, retry, or replay.

## File Structure

- Created before implementation:
  - `docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md`
  - `docs/superpowers/specs/2026-06-29-fixed-local-http-permission-recovery-boundary-design.md`
- Create:
  - `tests/test_http_permission_recovery.py`
- Modify:
  - `tests/test_architecture.py`
  - `tests/test_permission_recovery_commands.py`
  - `tests/test_http_command_authority.py`
  - `branespace/app/services/permissions/commands.py`
  - `branespace/app/services/permissions/recovery_commands.py`
  - `branespace/app/services/permissions/__init__.py`
  - `branespace/app/server/permissions.py`
  - `branespace/app/server/main.py`
  - `branespace/surfaces/http/contracts/permissions.py`
  - `branespace/surfaces/http/contracts/services.py`
  - `branespace/surfaces/http/schemas/permissions.py`
  - `branespace/surfaces/http/routes/permissions.py`

Do not modify:

- `branespace/kernel/**`, except no changes are expected.
- `branespace/data_layer/**`, except no changes are expected.
- `plugins/**`.
- `shell/web/src/**`.
- migrations.

Stop and revise the plan if implementation pressure appears to add generic permission grant HTTP routes, Web Shell recovery controls, prompt persistence, idempotency reservation, request/recovery events, provider invocation, jobs/runs/branes/relations, settings/secrets, or plugin imports.

---

### Task 1: Add ADR-058 Architecture Guards In Red State

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md`
- Reference: `branespace/app/services/permissions/commands.py`
- Reference: `branespace/app/services/permissions/recovery_commands.py`
- Reference: `branespace/surfaces/http/routes/permissions.py`
- Reference: `branespace/surfaces/http/contracts/services.py`

- [ ] **Step 1: Add an ADR-058 accepted-document guard**

Add this test near the ADR-057 guard:

```python
def test_fixed_local_http_permission_recovery_boundary_has_accepted_adr(self) -> None:
    adr_path = (
        PROJECT_ROOT
        / "docs"
        / "adr"
        / "ADR-058-fixed-local-http-permission-recovery-command-boundary.md"
    )
    source = adr_path.read_text(encoding="utf-8")
    required_snippets = (
        "# ADR-058: Fixed Local HTTP Permission Recovery Command Boundary",
        "## Status\n\nAccepted",
        "Use Option B.",
        "POST /api/v1/permission-recovery/system-gate",
        "no `Idempotency-Key`",
        "no idempotency reservation",
        "no command metadata in the HTTP response",
        "The generic permission grant command remains trusted CLI only.",
        "no denied-request retry or replay",
        "Web Shell exposes no recovery client",
    )
    self.assertTrue(adr_path.is_file())
    for snippet in required_snippets:
        with self.subTest(snippet=snippet):
            self.assertIn(snippet, source)
```

- [ ] **Step 2: Replace broad HTTP recovery forbiddance with a fixed-route allowlist**

In `test_http_routes_do_not_expose_permission_prompt_or_recovery_surface`, stop treating every `/permission-recovery` reference as forbidden. Keep forbidding `/permission-prompts`, `recover-system-gate`, prompt lifecycle symbols, generic recovery symbols, and Web Shell-style recovery names.

Add a new focused test:

```python
def test_permission_recovery_http_route_is_fixed_post_only_without_idempotency_or_body_controls(
    self,
) -> None:
    route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "permissions.py"
    source = route_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    route_paths = tuple(
        route_call_path(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_path(node) is not None
    )
    self.assertEqual(
        route_paths.count("/permission-recovery/system-gate"),
        1,
    )
    recovery_routes = tuple(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_path(node) == "/permission-recovery/system-gate"
    )
    self.assertEqual(len(recovery_routes), 1)
    route_call = recovery_routes[0]
    self.assertTrue(
        isinstance(route_call.func, ast.Attribute)
        and route_call.func.attr == "post",
    )
    function = decorated_function_for_decorator(tree, route_call)
    self.assertIsNotNone(function)
    assert function is not None
    self.assertEqual(function.name, "post_permission_recovery_system_gate")
    parameter_names = tuple(
        argument.arg
        for argument in (
            function.args.posonlyargs + function.args.args + function.args.kwonlyargs
        )
    )
    self.assertEqual(parameter_names, ("services", "authorization"))
    function_source = ast.get_source_segment(source, function)
    self.assertIsNotNone(function_source)
    assert function_source is not None
    self.assertIn("services.local_http_command_authority_verifier", function_source)
    self.assertIn("services.permission_recovery_command", function_source)
    self.assertIn("verifier.verify(authorization_header=authorization)", function_source)
    self.assertNotIn("Request", function_source)
    self.assertNotIn("Idempotency-Key", function_source)
    self.assertNotIn("idempotency", function_source.casefold())
    forbidden_controls = (
        "caller_plugin_id",
        "capability_name",
        "provider_id",
        "payload",
        "risk_class",
        "prompt_id",
        "request_id",
        "source_root",
        "command_origin",
    )
    offenders = [symbol for symbol in forbidden_controls if symbol in function_source]
    self.assertEqual(offenders, [])
```

If the test helper `decorated_function_for_decorator` does not exist, add it near other AST helpers:

```python
def decorated_function_for_decorator(
    tree: ast.AST,
    decorator_call: ast.Call,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    target_position = ast_node_position(decorator_call)
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            if ast_node_position(decorator) == target_position:
                return node
    return None
```

- [ ] **Step 3: Guard generic grant command policy remains CLI-only**

Add or extend a test:

```python
def test_generic_permission_grant_command_policy_remains_cli_only(self) -> None:
    path = PACKAGE_ROOT / "app" / "services" / "permissions" / "commands.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    self.assertIn("PERMISSION_GRANTS_GRANT_COMMAND", source)
    self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", source)
    self.assertNotIn("LOCAL_HTTP_COMMAND_ORIGIN", source)
    self.assertNotIn("local.http", source)
    grant_policy_assignment = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        if any(
            isinstance(target, ast.Name)
            and target.id == "PERMISSION_GRANT_COMMAND_POLICY"
            for target in node.targets
        )
    )
    assignment_source = ast.get_source_segment(source, grant_policy_assignment)
    self.assertIsNotNone(assignment_source)
    assert assignment_source is not None
    self.assertIn("allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,)", assignment_source)
    self.assertNotIn("LOCAL_HTTP_COMMAND_ORIGIN", assignment_source)
```

- [ ] **Step 4: Guard the fixed local HTTP recovery command service shape**

Add a test:

```python
def test_fixed_local_http_permission_recovery_command_is_not_generic_grant(self) -> None:
    path = PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py"
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    command = find_function_definition(
        tree,
        "recover_system_permission_gate_prompt_from_local_http",
    )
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
    self.assertIn("LOCAL_HTTP_COMMAND_ORIGIN", command_source)
    self.assertIn("inspect_system_permission_gate_promptability(", command_source)
    self.assertIn("SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID", command_source)
    self.assertIn("SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME", command_source)
    self.assertIn("RiskClass.HIGH.value", command_source)
    self.assertNotIn("Idempotency-Key", source)
    self.assertNotIn("reserve_command_idempotency", source)
    self.assertNotIn("invoke_capability_provider", source)
    self.assertNotIn("CapabilityInvocationRequestEnvelope", source)
    self.assertNotIn("CapabilityInvocationResponseEnvelope", source)
```

- [ ] **Step 5: Keep Web Shell recovery forbidden**

Keep `test_web_shell_does_not_expose_permission_prompt_or_recovery_controls` strict. Add `/api/v1/permission-recovery/system-gate` to the forbidden Web Shell strings if it is not already covered:

```python
self.assertNotIn("/api/v1/permission-recovery/system-gate", source)
```

- [ ] **Step 6: Run the architecture tests and verify red state**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: failures for missing `recover_system_permission_gate_prompt_from_local_http`, missing `permission_recovery_command`, missing `POST /permission-recovery/system-gate`, and current broad HTTP recovery forbiddance until adjusted.

- [ ] **Step 7: Commit the red architecture guards**

```bash
git add tests/test_architecture.py docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md
git commit -m "Guard fixed local HTTP permission recovery boundary"
```

---

### Task 2: Add Local HTTP Recovery App-Service Tests

**Files:**
- Modify: `tests/test_permission_recovery_commands.py`
- Reference: `branespace/app/services/permissions/recovery_commands.py`
- Reference: `branespace/app/services/permissions/commands.py`

- [ ] **Step 1: Import the local HTTP command origin and future recovery function**

Update imports:

```python
from branespace.app.services.permissions.recovery_commands import (
    PermissionRecoveryCommandError,
    recover_system_permission_gate_prompt,
    recover_system_permission_gate_prompt_from_local_http,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN
```

- [ ] **Step 2: Add service test for promptable state recovery**

Add:

```python
def test_local_http_permission_gate_recovery_before_grant_creates_active_grant(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_permission_gate_home(tmpdir)
        before_event_types = event_types(app_home)

        result = recover_system_permission_gate_prompt_from_local_http(
            home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )

        self.assertEqual(result.recovery_state, "recovered")
        self.assertEqual(result.promptability, "promptable")
        self.assertEqual(result.effective_grant_state_before, "absent")
        self.assertEqual(result.caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(result.capability_name, PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(result.selected_risk_class, "high")
        self.assertEqual(result.selected_provider_id, PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(result.grant_status, "active")
        self.assertIsNone(result.granted_by)
        self.assertIsNone(result.actor_id)
        self.assertFalse(result.already_granted)
        self.assertFalse(result.reactivated)

        grant_rows = permission_grant_rows(app_home)
        self.assertEqual(len(grant_rows), 1)
        self.assertEqual(grant_rows[0]["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(grant_rows[0]["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(grant_rows[0]["risk_class"], "high")
        self.assertEqual(grant_rows[0]["status"], "active")
        self.assertIsNone(grant_rows[0]["granted_by"])
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
        after_event_types = event_types(app_home)
        self.assertEqual(after_event_types[len(before_event_types) :], ("kernel.permission.granted",))
        assert_no_permission_prompt_events(self, after_event_types)
```

- [ ] **Step 3: Add service tests for active and revoked states**

Add:

```python
def test_local_http_permission_gate_recovery_refuses_active_grant_without_mutation(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_permission_gate_home(tmpdir)
        grant_permission(
            home=app_home,
            caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
            capability_name=PERMISSION_GATE_CAPABILITY_NAME,
            risk_class="high",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        before_event_types = event_types(app_home)
        before_grant_rows = permission_grant_rows(app_home)

        result = recover_system_permission_gate_prompt_from_local_http(
            home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )

        self.assertEqual(result.recovery_state, "not_recovered")
        self.assertEqual(result.promptability, "not_promptable")
        self.assertEqual(result.promptability_reason, "permission already admitted")
        self.assertEqual(result.effective_grant_state_before, "active")
        self.assertIsNone(result.grant_status)
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
```

Add:

```python
def test_local_http_permission_gate_recovery_after_revoke_reactivates_grant(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_permission_gate_home(tmpdir)
        grant_and_revoke_permission_gate(app_home)
        before_event_types = event_types(app_home)

        result = recover_system_permission_gate_prompt_from_local_http(
            home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )

        self.assertEqual(result.recovery_state, "recovered")
        self.assertEqual(result.effective_grant_state_before, "revoked")
        self.assertEqual(result.grant_status, "active")
        self.assertTrue(result.reactivated)
        self.assertFalse(result.already_granted)
        grant_rows = permission_grant_rows(app_home)
        self.assertEqual(len(grant_rows), 1)
        self.assertEqual(grant_rows[0]["status"], "active")
        self.assertIsNone(grant_rows[0]["revoked_by"])
        self.assertIsNone(grant_rows[0]["revoked_at"])
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
        self.assertEqual(event_types(app_home)[len(before_event_types) :], ("kernel.permission.granted",))
```

- [ ] **Step 4: Add service tests for non-HTTP origin and unavailable states**

Add:

```python
def test_local_http_permission_gate_recovery_rejects_non_http_origin_without_mutation(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_permission_gate_home(tmpdir)
        before_event_types = event_types(app_home)
        before_grant_rows = permission_grant_rows(app_home)

        with self.assertRaisesRegex(PermissionRecoveryCommandError, "local HTTP only"):
            recover_system_permission_gate_prompt_from_local_http(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(permission_grant_rows(app_home), before_grant_rows)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
```

Add:

```python
def test_local_http_permission_gate_recovery_missing_database_does_not_initialize(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")

        result = recover_system_permission_gate_prompt_from_local_http(
            home=app_home,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )

        self.assertEqual(result.recovery_state, "not_recovered")
        self.assertEqual(result.promptability, "not_promptable")
        self.assertEqual(result.effective_grant_state_before, "unavailable")
        self.assertIsNone(result.grant_status)
        self.assertFalse(database_path(app_home).exists())
```

- [ ] **Step 5: Run service tests and verify red state**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_recovery_commands
```

Expected: import failure for `recover_system_permission_gate_prompt_from_local_http`.

- [ ] **Step 6: Commit the red service tests**

```bash
git add tests/test_permission_recovery_commands.py
git commit -m "Test fixed local HTTP permission recovery service"
```

---

### Task 3: Implement Fixed Local HTTP Recovery Service

**Files:**
- Modify: `branespace/app/services/permissions/commands.py`
- Modify: `branespace/app/services/permissions/recovery_commands.py`
- Modify: `branespace/app/services/permissions/__init__.py`

- [ ] **Step 1: Extract the durable grant lifecycle helper**

In `branespace/app/services/permissions/commands.py`, extract the body of `grant_permission(...)` after command admission into a package-internal helper:

```python
def _grant_permission_through_lifecycle(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    actor_id: str | None,
) -> PermissionGrantCommandResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PermissionGrantCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with closing(connect_database(db_path)) as connection:
            grant_store = SQLitePermissionGrantStore(connection)
            existing = grant_store.get(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
            )
            already_granted = (
                existing is not None and existing.status is PermissionGrantStatus.ACTIVE
            )
            reactivated = existing is not None and existing.status is PermissionGrantStatus.REVOKED
            record = PermissionGrantService(
                grants=grant_store,
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            ).grant(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=normalized_risk_class,
                actor_id=actor_id,
            )
    except PermissionValidationError as exc:
        raise PermissionGrantCommandError(str(exc)) from exc
    except DATABASE_OPERATION_ERRORS as exc:
        raise PermissionGrantCommandError(f"Permission grant command failed: {exc}") from exc

    return PermissionGrantCommandResult(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class.value,
        granted_by=record.granted_by,
        granted_at=record.granted_at,
        status=record.status.value,
        revoked_by=record.revoked_by,
        revoked_at=record.revoked_at,
        already_granted=already_granted,
        reactivated=reactivated,
    )
```

Then make `grant_permission(...)` call it after `require_permission_grant_command_allowed(...)`:

```python
return _grant_permission_through_lifecycle(
    home=home,
    caller_plugin_id=caller_plugin_id,
    capability_name=capability_name,
    risk_class=risk_class,
    actor_id=actor_id,
)
```

Do not add `LOCAL_HTTP_COMMAND_ORIGIN` to this file.

- [ ] **Step 2: Add local HTTP recovery command admission**

In `branespace/app/services/permissions/recovery_commands.py`, update imports:

```python
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .commands import PermissionGrantCommandError, _grant_permission_through_lifecycle
```

Add constants:

```python
PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND = "kernel.permission_recovery.recover_system_gate"
PERMISSION_RECOVERY_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND,
            allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,),
        ),
    )
)
RECOVERY_LOCAL_HTTP_COMMAND_ORIGIN_REASON = "permission recovery command is local HTTP only"
```

Add helper:

```python
def require_permission_recovery_command_allowed(
    *,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        PERMISSION_RECOVERY_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise PermissionRecoveryCommandError(str(exc)) from exc
```

- [ ] **Step 3: Add the fixed local HTTP recovery function**

Add:

```python
def recover_system_permission_gate_prompt_from_local_http(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionRecoveryCommandResult:
    require_permission_recovery_command_allowed(
        command_origin=command_origin,
        actor_id=actor_id,
    )
    return _recover_system_permission_gate_prompt_after_admission(
        home=home,
        plugin_source_roots=plugin_source_roots,
        actor_id=actor_id,
    )
```

- [ ] **Step 4: Refactor CLI recovery to share the post-admission implementation**

Replace the duplicated body in `recover_system_permission_gate_prompt(...)` with:

```python
if command_origin != LOCAL_CLI_COMMAND_ORIGIN:
    raise PermissionRecoveryCommandError(RECOVERY_COMMAND_ORIGIN_REASON)
return _recover_system_permission_gate_prompt_after_admission(
    home=home,
    plugin_source_roots=plugin_source_roots,
    actor_id=actor_id,
)
```

Add the shared helper:

```python
def _recover_system_permission_gate_prompt_after_admission(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    actor_id: str | None,
) -> PermissionRecoveryCommandResult:
    if plugin_source_roots is None:
        plugin_source_roots = ()

    promptability = inspect_system_permission_gate_promptability(
        home=home,
        plugin_source_roots=plugin_source_roots,
    )
    if not recovery_is_allowed(promptability):
        return not_recovered_result(promptability, actor_id=actor_id)

    try:
        grant = _grant_permission_through_lifecycle(
            home=home,
            caller_plugin_id=SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
            capability_name=SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH.value,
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
```

- [ ] **Step 5: Export only the needed local HTTP recovery symbol**

In `branespace/app/services/permissions/__init__.py`, import and export:

```python
recover_system_permission_gate_prompt_from_local_http,
```

- [ ] **Step 6: Run service and grant command tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_recovery_commands tests.test_permission_grant_commands
```

Expected: pass.

- [ ] **Step 7: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: remaining failures only for missing HTTP route/contracts/server wiring.

- [ ] **Step 8: Commit service implementation**

```bash
git add branespace/app/services/permissions/commands.py branespace/app/services/permissions/recovery_commands.py branespace/app/services/permissions/__init__.py tests/test_permission_recovery_commands.py
git commit -m "Add fixed local HTTP permission recovery service"
```

---

### Task 4: Add HTTP Recovery Route Tests In Red State

**Files:**
- Create: `tests/test_http_permission_recovery.py`
- Modify: `tests/test_http_command_authority.py`
- Reference: `tests/test_http_permission_promptability.py`
- Reference: `tests/test_http_capability_invocations.py`

- [ ] **Step 1: Create HTTP recovery test file**

Create `tests/test_http_permission_recovery.py` with imports:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.services.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    PERMISSION_GATE_CALLER_PLUGIN_ID,
    PERMISSION_GATE_CAPABILITY_NAME,
    PERMISSION_GATE_PROVIDER_ID,
    PERMISSION_GATE_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    grant_and_revoke_permission_gate,
    initialized_home,
    install_enable_activate_plugin,
)
from tests.test_http_capability_invocations import (
    AUTHORIZATION,
    IDEMPOTENCY,
    capability_invocation_trace_events,
    command_idempotency_rows,
    create_server_app_with_local_secret,
    permission_gate_request_body,
)
from tests.test_local_http_capability_invocations import (
    assert_no_permission_prompt_events,
    event_types,
)
from tests.test_permission_promptability_inspection import permission_grant_rows

RECOVERY_PATH = "/api/v1/permission-recovery/system-gate"
```

Add helper:

```python
def initialized_permission_gate_home(tmpdir: str) -> Path:
    app_home = initialized_home(Path(tmpdir))
    install_enable_activate_plugin(app_home, PERMISSION_GATE_PROVIDER_PLUGIN_ID)
    install_enable_activate_plugin(app_home, PERMISSION_GATE_CALLER_PLUGIN_ID)
    return app_home
```

- [ ] **Step 2: Add unauthorized-before-storage test**

```python
class HttpPermissionRecoverySurfaceTests(unittest.TestCase):
    def test_recovery_requires_authority_before_storage_or_request_echo(self) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            with self.subTest(headers=headers), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"

                response = TestClient(
                    create_server_app_with_local_secret(
                        app_home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    )
                ).post(
                    RECOVERY_PATH,
                    headers=headers,
                    params={
                        "caller_plugin_id": "spoofed.caller",
                        "capability_name": "spoofed.capability",
                    },
                    json={"payload": {"secret": "must-not-echo"}},
                )

                self.assertEqual(response.status_code, 401)
                self.assertFalse(app_home.exists())
                self.assertFalse(database_path(app_home).exists())
                self.assertNotIn("spoofed.caller", response.text)
                self.assertNotIn("spoofed.capability", response.text)
                self.assertNotIn("must-not-echo", response.text)
```

- [ ] **Step 3: Add promptable recovery route test**

```python
    def test_recovery_endpoint_recovers_before_grant_without_idempotency_or_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(
                RECOVERY_PATH,
                headers={**AUTHORIZATION, **IDEMPOTENCY},
                json={
                    "caller_plugin_id": "spoofed.caller",
                    "payload": {"secret": "must-not-echo"},
                },
            )

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "recovered")
        self.assertEqual(body["promptability"], "promptable")
        self.assertEqual(body["effective_grant_state_before"], "absent")
        self.assertEqual(body["caller_plugin_id"], PERMISSION_GATE_CALLER_PLUGIN_ID)
        self.assertEqual(body["capability_name"], PERMISSION_GATE_CAPABILITY_NAME)
        self.assertEqual(body["selected_provider_id"], PERMISSION_GATE_PROVIDER_ID)
        self.assertEqual(body["selected_risk_class"], "high")
        self.assertEqual(body["grant_status"], "active")
        self.assertIsNone(body["granted_by"])
        self.assertFalse(body["already_granted"])
        self.assertFalse(body["reactivated"])
        self.assertNotIn("app_home", body)
        self.assertNotIn("command_name", body)
        self.assertNotIn("command_origin", body)
        self.assertNotIn("must-not-echo", response.text)
        self.assertNotIn("request-1", response.text)
        self.assertEqual(len(permission_grant_rows(app_home)), 1)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
        after_event_types = event_types(app_home)
        self.assertEqual(after_event_types[len(before_event_types) :], ("kernel.permission.granted",))
        assert_no_permission_prompt_events(self, after_event_types)
```

- [ ] **Step 4: Add active and revoked route tests**

```python
    def test_recovery_endpoint_reports_not_recovered_after_active_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_permission(
                home=app_home,
                caller_plugin_id=PERMISSION_GATE_CALLER_PLUGIN_ID,
                capability_name=PERMISSION_GATE_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before_event_types = event_types(app_home)
            before_grants = permission_grant_rows(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(RECOVERY_PATH, headers=AUTHORIZATION)

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "permission already admitted")
        self.assertEqual(body["effective_grant_state_before"], "active")
        self.assertIsNone(body["grant_status"])
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(permission_grant_rows(app_home), before_grants)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
```

```python
    def test_recovery_endpoint_reactivates_revoked_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            grant_and_revoke_permission_gate(app_home)
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(RECOVERY_PATH, headers=AUTHORIZATION)

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "recovered")
        self.assertEqual(body["effective_grant_state_before"], "revoked")
        self.assertTrue(body["reactivated"])
        self.assertFalse(body["already_granted"])
        grant_rows = permission_grant_rows(app_home)
        self.assertEqual(len(grant_rows), 1)
        self.assertEqual(grant_rows[0]["status"], "active")
        self.assertIsNone(grant_rows[0]["revoked_by"])
        self.assertIsNone(grant_rows[0]["revoked_at"])
        self.assertEqual(event_types(app_home)[len(before_event_types) :], ("kernel.permission.granted",))
```

- [ ] **Step 5: Add unavailable route tests**

```python
    def test_recovery_endpoint_reports_missing_database_without_initializing_storage(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(RECOVERY_PATH, headers=AUTHORIZATION)

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertFalse(app_home.exists())
        self.assertFalse(database_path(app_home).exists())
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["effective_grant_state_before"], "unavailable")
        self.assertIsNone(body["grant_status"])
```

```python
    def test_recovery_endpoint_reports_grant_read_error_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute("DROP TABLE permission_grants")
                connection.commit()
            before_event_types = event_types(app_home)

            response = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            ).post(RECOVERY_PATH, headers=AUTHORIZATION)

            body = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["recovery_state"], "not_recovered")
        self.assertEqual(body["promptability"], "not_promptable")
        self.assertEqual(body["promptability_reason"], "diagnostic unavailable")
        self.assertEqual(body["effective_grant_state_before"], "unavailable")
        self.assertEqual(event_types(app_home), before_event_types)
        self.assertEqual(command_idempotency_rows(app_home), ())
        self.assertEqual(capability_invocation_trace_events(app_home), ())
```

- [ ] **Step 6: Add dogfood loop test**

```python
    def test_recovery_endpoint_enables_resubmitted_permission_gate_invocation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_permission_gate_home(tmpdir)
            client = TestClient(
                create_server_app_with_local_secret(
                    app_home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )
            )

            denied = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, "Idempotency-Key": "denied-attempt"},
                json=permission_gate_request_body(payload={}),
            )
            recovered = client.post(RECOVERY_PATH, headers=AUTHORIZATION)
            admitted = client.post(
                "/api/v1/capability-invocations",
                headers={**AUTHORIZATION, "Idempotency-Key": "admitted-attempt"},
                json=permission_gate_request_body(payload={}),
            )

        self.assertEqual(denied.status_code, 200)
        self.assertEqual(denied.json()["result_state"], "admission_denied")
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["recovery_state"], "recovered")
        self.assertEqual(admitted.status_code, 200)
        self.assertEqual(admitted.json()["result_state"], "completed")
        self.assertEqual(
            admitted.json()["response_envelope"]["data"]["permission_gate"],
            "granted",
        )
```

- [ ] **Step 7: Update mutating-route authority test**

In `tests/test_http_command_authority.py`, update `expected_mutating_routes`:

```python
expected_mutating_routes = {
    "/api/v1/capability-invocations": {"POST"},
    "/api/v1/permission-recovery/system-gate": {"POST"},
    handoff_path: {"POST"},
}
```

- [ ] **Step 8: Run HTTP tests and verify red state**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_permission_recovery tests.test_http_command_authority
```

Expected: route returns 404 and mutating-route authority test fails until implementation wires the route.

- [ ] **Step 9: Commit red HTTP tests**

```bash
git add tests/test_http_permission_recovery.py tests/test_http_command_authority.py
git commit -m "Test fixed local HTTP permission recovery route"
```

---

### Task 5: Implement HTTP Contracts, Schema, Route, And Server Wiring

**Files:**
- Modify: `branespace/surfaces/http/contracts/permissions.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/surfaces/http/schemas/permissions.py`
- Modify: `branespace/app/server/permissions.py`
- Modify: `branespace/app/server/main.py`
- Modify: `branespace/surfaces/http/routes/permissions.py`

- [ ] **Step 1: Add framework-neutral recovery projection and protocol**

In `branespace/surfaces/http/contracts/permissions.py`, add:

```python
@dataclass(frozen=True)
class PermissionRecoveryProjection:
    recovery_state: str
    recovery_reason: str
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
```

Add:

```python
class PermissionRecoveryCommand(Protocol):
    def recover_system_gate(self) -> PermissionRecoveryProjection: ...
```

- [ ] **Step 2: Add HTTP service slot**

In `branespace/surfaces/http/contracts/services.py`, import `PermissionRecoveryCommand` and add to `HttpServices`:

```python
permission_recovery_command: PermissionRecoveryCommand | None = None
```

- [ ] **Step 3: Add response schema**

In `branespace/surfaces/http/schemas/permissions.py`, import `PermissionRecoveryProjection` and add:

```python
class PermissionRecoveryResponse(BaseModel):
    recovery_state: str
    recovery_reason: str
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

    @classmethod
    def from_projection(
        cls,
        projection: PermissionRecoveryProjection,
    ) -> PermissionRecoveryResponse:
        return cls(
            recovery_state=projection.recovery_state,
            recovery_reason=projection.recovery_reason,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            selected_provider_id=projection.selected_provider_id,
            selected_risk_class=projection.selected_risk_class,
            promptability=projection.promptability,
            promptability_reason=projection.promptability_reason,
            effective_grant_state_before=projection.effective_grant_state_before,
            grant_status=projection.grant_status,
            granted_by=projection.granted_by,
            granted_at=projection.granted_at,
            already_granted=projection.already_granted,
            reactivated=projection.reactivated,
        )
```

- [ ] **Step 4: Add app/server adapter**

In `branespace/app/server/permissions.py`, import:

```python
    PermissionRecoveryCommandResult,
    recover_system_permission_gate_prompt_from_local_http,
```

Also import:

```python
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
```

And add:

```python
class AppPermissionRecoveryCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def recover_system_gate(self) -> PermissionRecoveryProjection:
        return permission_recovery_projection_from_result(
            recover_system_permission_gate_prompt_from_local_http(
                home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )
```

Add projection converter:

```python
def permission_recovery_projection_from_result(
    result: PermissionRecoveryCommandResult,
) -> PermissionRecoveryProjection:
    return PermissionRecoveryProjection(
        recovery_state=result.recovery_state,
        recovery_reason=result.recovery_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        selected_provider_id=result.selected_provider_id,
        selected_risk_class=result.selected_risk_class,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        effective_grant_state_before=result.effective_grant_state_before,
        grant_status=result.grant_status,
        granted_by=result.granted_by,
        granted_at=result.granted_at,
        already_granted=result.already_granted,
        reactivated=result.reactivated,
    )
```

Update imports from `branespace.surfaces.http.contracts.permissions` to include `PermissionRecoveryProjection`.

- [ ] **Step 5: Wire server composition**

In `branespace/app/server/main.py`, import `AppPermissionRecoveryCommand` from `branespace.app.server.permissions` and add to `HttpServices`:

```python
permission_recovery_command=AppPermissionRecoveryCommand(
    app_home=app_home,
    plugin_source_roots=source_roots,
),
```

- [ ] **Step 6: Add thin HTTP route**

In `branespace/surfaces/http/routes/permissions.py`, import `PermissionRecoveryResponse` and add:

```python
@router.post(
    "/permission-recovery/system-gate",
    response_model=PermissionRecoveryResponse,
)
def post_permission_recovery_system_gate(
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
) -> PermissionRecoveryResponse:
    verifier = services.local_http_command_authority_verifier
    command = services.permission_recovery_command
    if verifier is None:
        raise HTTPException(
            status_code=503,
            detail="Permission recovery service was not configured.",
        )

    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if command is None:
        raise HTTPException(
            status_code=503,
            detail="Permission recovery service was not configured.",
        )

    return PermissionRecoveryResponse.from_projection(command.recover_system_gate())
```

Do not accept `Request`. Do not read a body. Do not accept `Idempotency-Key`. Do not accept caller/capability/provider/risk/payload arguments.

- [ ] **Step 7: Run HTTP and architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_permission_recovery tests.test_http_command_authority tests.test_architecture
```

Expected: pass.

- [ ] **Step 8: Commit HTTP implementation**

```bash
git add branespace/surfaces/http/contracts/permissions.py branespace/surfaces/http/contracts/services.py branespace/surfaces/http/schemas/permissions.py branespace/app/server/permissions.py branespace/app/server/main.py branespace/surfaces/http/routes/permissions.py tests/test_http_permission_recovery.py tests/test_http_command_authority.py tests/test_architecture.py
git commit -m "Add fixed local HTTP permission recovery route"
```

---

### Task 6: Final Architecture Tightening And Verification

**Files:**
- Modify: `tests/test_architecture.py`
- Reference: `shell/web/src/**`
- Reference: `branespace/surfaces/http/**`
- Reference: `branespace/app/services/permissions/**`

- [ ] **Step 1: Search for forbidden expansion**

Run:

```bash
rg -n "permission-recovery|recover-system-gate|recoverPermission|Idempotency-Key|reserve_command_idempotency|CapabilityInvocationRequestEnvelope|CapabilityInvocationResponseEnvelope|invoke_capability_provider|append_recovery|recovery_event|permission\\.recovery" branespace shell tests docs
```

Expected:

- `permission-recovery/system-gate` appears only in ADR/spec/plan/tests and `surfaces/http/routes/permissions.py`.
- Web Shell has no `permission-recovery`, `recoverPermission`, recovery panel, recovery bridge, or recovery control.
- `Idempotency-Key` appears in ADR/spec/plan/tests for forbidden checks and unrelated capability invocation code, not in recovery route/service implementation.
- Recovery service does not reference invocation providers, envelopes, idempotency reservation, recovery events, jobs, runs, branes, relations, settings, or secrets.

- [ ] **Step 2: Run targeted Python tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_recovery_commands tests.test_http_permission_recovery tests.test_http_permission_promptability tests.test_http_capability_invocations tests.test_permission_grant_commands tests.test_architecture tests.test_http_command_authority
```

Expected: all pass.

- [ ] **Step 3: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

Expected:

- Unit tests pass. The existing `httpx2/_models.py:397` deprecation warning may appear and is not a failure by itself.
- Ruff check passes.
- Ruff format check passes.
- Web Shell typecheck passes.
- Web Shell build passes.
- `git diff --check` is clean.

- [ ] **Step 4: Commit final guard or formatting fixes when verification requires them**

If the final verification required small fixes, commit them:

```bash
git add -A
git commit -m "Tighten fixed local HTTP permission recovery boundary"
```

- [ ] **Step 5: Report final state**

Run:

```bash
git status --short --branch
git log --oneline -12
```

Expected:

- Branch is `codex/adr-058-local-http-permission-recovery-boundary`.
- Worktree is clean.
- Recent commits show ADR-058 design, ADR, plan, guards, service, and route work.
