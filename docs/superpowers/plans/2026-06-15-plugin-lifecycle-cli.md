# Plugin Lifecycle CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Expose durable plugin enable and disable commands without activating plugins, loading runtime modules, or registering active capability providers.

**Architecture:** The kernel lifecycle service already owns enable/disable state-transition rules and event emission. `branespace/app/services/plugins.py` will compose SQLite stores and kernel services into transport-neutral operations, while `branespace/app/cli/main.py` will format command output only.

**Tech Stack:** Python 3.14, unittest, SQLite confined to `branespace/data_layer`, Ruff.

---

## Scope Guardrails

Implement only durable lifecycle intent.

Do not add plugin activation, runtime loading, plugin imports, migration execution, active capability provider registration, permission grants, HTTP mutation endpoints, Web Shell controls, or first-party feature behavior.

## File Structure

- Modify `tests/test_cli.py`
  - Add CLI tests for `plugins enable` and `plugins disable`.
  - Verify persisted lifecycle state and appended lifecycle events.
  - Verify idempotency and missing-plugin failure behavior.
- Modify `tests/test_architecture.py`
  - Extend CLI import guardrails so enable/disable composition stays out of CLI.
- Modify `branespace/app/services/plugins.py`
  - Add a `PluginLifecycleChangeResult`.
  - Add `enable_plugin(...)` and `disable_plugin(...)` app-service functions.
  - Reuse a small internal helper to compose SQLite lifecycle store, event store, unit of work, and `PluginLifecycleService`.
- Modify `branespace/app/cli/main.py`
  - Add `branespace plugins enable <plugin_id>`.
  - Add `branespace plugins disable <plugin_id>`.
  - Print lifecycle state plus fixed `activated: no` and `runtime_loaded: no`.
- Do not modify SQLite schema, kernel lifecycle rules, HTTP routes, or shell/web.

## Task 1: Failing CLI Tests

- [x] **Step 1: Add failing CLI tests**

Add tests equivalent to:

```python
def test_plugins_enable_persists_enabled_state_and_event(self) -> None:
    code, stdout, stderr = self.run_cli([
        "plugins",
        "enable",
        "ai.branespace.fixture.provider",
        "--home",
        str(app_home),
    ])
    self.assertEqual(code, 0)
    self.assertIn("Enabled plugin: ai.branespace.fixture.provider", stdout)
    self.assertIn("state: enabled", stdout)
    self.assertIn("activated: no", stdout)
    self.assertIn("runtime_loaded: no", stdout)
    records, event_types = lifecycle_records_and_event_types(app_home)
    self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
    self.assertEqual(event_types, ("kernel.plugin.enabled",))
```

Also add disable, idempotent enable, and missing-plugin failure tests.

- [x] **Step 2: Run test to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests -v
```

Expected: fail because `plugins enable` / `plugins disable` are not registered commands.

## Task 2: App Service And CLI Wiring

- [x] **Step 1: Implement minimal app-service composition**

Add a result type and functions shaped like:

```python
@dataclass(frozen=True)
class PluginLifecycleChangeResult:
    plugin_id: str
    name: str
    version: str
    state: str
    enabled: bool
    changed: bool


def enable_plugin(*, home: Path | None, plugin_id: str, actor_id: str | None = None) -> PluginLifecycleChangeResult:
    return change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.ENABLED,
    )
```

Use the existing kernel service methods so state rules and events stay in the kernel.

- [x] **Step 2: Implement minimal CLI commands**

Add parsers and handlers that call the app-service functions. Keep CLI responsible only for output formatting and error-to-exit-code mapping.

- [x] **Step 3: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests -v
```

Expected: pass.

## Task 3: Boundary Guardrails And Full Verification

- [x] **Step 1: Update architecture guardrail test**

Extend the CLI composition guardrail to reject direct imports of lifecycle composition symbols such as `SQLitePluginLifecycleStore`, `SQLiteEventStore`, `SQLiteUnitOfWork`, and `PluginLifecycleService`.

- [x] **Step 2: Run full verification**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all commands exit 0.
