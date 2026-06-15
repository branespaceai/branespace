# Plugin Preflight CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a read-only `branespace plugins preflight` command that explains durable plugin activation eligibility without activating or loading plugins.

**Architecture:** Kernel activation preflight logic remains pure and unchanged. `branespace/app/services/plugins.py` composes durable lifecycle records, explicit source catalog discovery, activation-phase manifest candidates, and the kernel preflight report into CLI-friendly DTOs. `branespace/app/cli/main.py` only parses arguments and prints the report.

**Tech Stack:** Python 3.14, unittest, SQLite confined to `branespace/data_layer`, Ruff.

---

## Scope Guardrails

Implement only read-only diagnostics.

Do not add plugin activation, runtime loading, plugin runtime imports, migration execution, active capability provider registration, permission grants, HTTP mutation endpoints, Web Shell controls, or first-party feature behavior.

## File Structure

- Modify `tests/test_cli.py`
  - Add tests for `plugins preflight` with eligible, skipped, and blocked durable plugins.
  - Verify missing database is reported without initializing home.
  - Verify source catalog errors/conflicts are surfaced.
- Modify `tests/test_architecture.py`
  - Extend CLI import guardrails so preflight composition stays out of CLI.
- Modify `branespace/app/services/plugins.py`
  - Add read-only preflight result dataclasses.
  - Add `preflight_plugins(...)` that composes explicit source discovery, lifecycle records, activation candidates, and the kernel preflight report.
- Modify `branespace/app/cli/main.py`
  - Add `branespace plugins preflight`.
  - Print summary counts, source catalog diagnostics, lifecycle registry availability, and per-plugin eligibility/blocker details.
- Do not modify SQLite schema, kernel preflight logic, HTTP routes, or shell/web.

## Task 1: Failing CLI Tests

- [x] **Step 1: Add failing CLI tests**

Add tests equivalent to:

```python
def test_plugins_preflight_reports_eligible_and_skipped_durable_plugins(self) -> None:
    code, stdout, stderr = self.run_cli([
        "plugins",
        "preflight",
        "--home",
        str(app_home),
        "--plugin-source-root",
        str(plugin_source_root),
    ])
    self.assertEqual(code, 0)
    self.assertIn("Activation preflight: 1 eligible, 0 blocked, 1 skipped", stdout)
    self.assertIn("ai.branespace.fixture.enabled", stdout)
    self.assertIn("  preflight: eligible", stdout)
    self.assertIn("ai.branespace.fixture.installed", stdout)
    self.assertIn("  preflight: skipped", stdout)
```

Also add blocked and missing database tests.

- [x] **Step 2: Run test to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests -v
```

Expected: fail because `plugins preflight` is not a registered command.

## Task 2: App Service And CLI Wiring

- [x] **Step 1: Implement read-only app service**

Add result dataclasses and a `preflight_plugins(...)` function that:

- resolves home;
- discovers explicit source plugins;
- reads lifecycle records using the existing read helper;
- builds activation candidates from source discovery;
- builds the kernel preflight report;
- returns source/lifecycle diagnostics plus records.

- [x] **Step 2: Implement CLI command**

Add `plugins preflight` parser and a handler that prints report data. Keep CLI formatting-only.

- [x] **Step 3: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests tests.test_architecture.ArchitectureBoundaryTests -v
```

Expected: pass.

## Task 3: Full Verification

- [x] **Step 1: Run final verification**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all commands exit 0.
