# Durable Capability Invocation Trace Event Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-035's metadata-only durable capability invocation trace event for eligible trusted local CLI invocations.

**Architecture:** Keep ADR-034's `capability_invocations` package as a data-layer-free invocation query path. Add a separate `capability_invocation_traces` app-service command path that calls ADR-034 exactly once, checks trace eligibility, builds a kernel-owned metadata payload, and appends one fixed event through SQLite only when the event ledger already exists. The CLI switches to the traced wrapper while keeping the underlying invocation diagnostics visible.

**Tech Stack:** Python dataclasses, SQLite event store, existing capability invocation app service, existing plugin runtime fixtures, `argparse`, `json`, `unittest`, `ruff`.

---

## File Structure

- Create `branespace/kernel/domain/capability_invocation_traces.py`
  - Fixed event type/source constants.
  - Traceable invocation states.
  - Pure metadata-only payload builder and validator.
  - No app, data-layer, runtime, HTTP, or plugin imports.
- Modify `branespace/data_layer/sqlite/database/manager.py`
  - Add `connect_existing_database(path)` using SQLite `mode=rw` so trace writes cannot create an empty database.
- Create `branespace/app/services/capability_invocation_traces/__init__.py`
  - Public exports for traced invocation DTO and command.
- Create `branespace/app/services/capability_invocation_traces/dtos.py`
  - Transport-neutral wrapper result for trace diagnostics.
  - No handler callable references or provider runtime objects.
- Create `branespace/app/services/capability_invocation_traces/commands.py`
  - Compose ADR-034 invocation with trace eligibility and fixed event append.
  - The only new app-service file allowed to import SQLite event storage.
- Create `tests/test_capability_invocation_traces.py`
  - Kernel payload contract tests and trace app-service tests.
- Modify `tests/test_database.py`
  - Existing-database connection safety test.
- Modify `branespace/app/cli/main.py`
  - Switch `capability-invocations invoke` to traced invocation command.
  - Print deterministic trace diagnostics.
  - Return non-zero only for invalid CLI input or trace append failure.
- Modify `tests/test_cli.py`
  - CLI trace output and exit behavior tests.
- Modify `tests/test_architecture.py`
  - Guard the new trace package boundary and callable-free public outputs.
- Modify `docs/adr/ADR-035-durable-capability-invocation-trace-event.md`
  - Keep status `Accepted`.
- Modify this plan file as tasks are completed.

---

### Task 1: Kernel Trace Event Contract

**Files:**
- Create: `branespace/kernel/domain/capability_invocation_traces.py`
- Create: `tests/test_capability_invocation_traces.py`

- [x] **Step 1: Write failing kernel payload tests**

Create `tests/test_capability_invocation_traces.py` with this initial content:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_capability_admission_inspection import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    HIGH_CALLER_PLUGIN_ID,
    HIGH_CAPABILITY_NAME,
    HIGH_PROVIDER_ID,
    HIGH_PROVIDER_PLUGIN_ID,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
    event_types,
    initialized_home,
    install_enable_activate_plugin,
    write_caller_fixture,
    write_manifest,
    write_provider_fixture,
)
from tests.test_capability_invocations import (
    FAILING_CALLER_PLUGIN_ID,
    FAILING_CAPABILITY_NAME,
    FAILING_PROVIDER_PLUGIN_ID,
    HOSTILE_RETURN_CALLER_PLUGIN_ID,
    HOSTILE_RETURN_CAPABILITY_NAME,
    HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
    write_caller_fixture_for_capability,
    write_failing_caller_fixture,
    write_failing_provider_fixture,
    write_hostile_return_caller_fixture,
    write_hostile_return_provider_fixture,
)


class CapabilityInvocationTracePayloadTests(unittest.TestCase):
    def test_builds_metadata_only_trace_payload(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="branespace capability-invocations invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            requested_provider_id=None,
            selected_provider_id=PROVIDER_ID,
            selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
            selected_capability_name=CAPABILITY_NAME,
            selected_risk_class="low",
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertEqual(
            CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            "kernel.capability.invocation.traced",
        )
        self.assertEqual(
            CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            "kernel.capabilities.invocation",
        )
        self.assertEqual(payload["schema_version"], CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION)
        self.assertEqual(payload["invocation_id"], "invocation-1")
        self.assertEqual(payload["command_origin"], LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(payload["caller_plugin_id"], CALLER_PLUGIN_ID)
        self.assertEqual(payload["selected_provider_id"], PROVIDER_ID)
        self.assertEqual(payload["selected_provider_plugin_id"], PROVIDER_PLUGIN_ID)
        self.assertEqual(payload["selected_capability_name"], CAPABILITY_NAME)
        self.assertEqual(payload["selected_risk_class"], "low")
        self.assertEqual(payload["invocation_state"], "succeeded")
        self.assertFalse(payload["payload_persisted"])
        self.assertFalse(payload["response_data_persisted"])
        self.assertNotIn("payload", payload)
        self.assertNotIn("response_data", payload)

    def test_allows_missing_invocation_id_before_request_envelope(self) -> None:
        payload = capability_invocation_trace_payload(
            invocation_id=None,
            command_name="branespace capability-invocations invoke",
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
            capability_name=HIGH_CAPABILITY_NAME,
            requested_provider_id=HIGH_PROVIDER_ID,
            selected_provider_id=None,
            selected_provider_plugin_id=None,
            selected_capability_name=None,
            selected_risk_class=None,
            invocation_state="not_routed",
            invocation_reason="no active provider matched the request.",
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

        self.assertIsNone(payload["invocation_id"])
        self.assertIsNone(payload["selected_provider_id"])
        self.assertIsNone(payload["selected_provider_plugin_id"])
        self.assertIsNone(payload["selected_capability_name"])
        self.assertIsNone(payload["selected_risk_class"])

    def test_rejects_untraceable_state_and_non_boolean_persistence_flags(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "invocation_state is not traceable",
        ):
            capability_invocation_trace_payload(
                invocation_id=None,
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=None,
                selected_provider_plugin_id=None,
                selected_capability_name=None,
                selected_risk_class=None,
                invocation_state="payload_invalid",
                invocation_reason="payload must be a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "payload_persisted must be a boolean",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                payload_persisted=1,
            )

    def test_rejects_padded_required_strings_and_json_invalid_values(self) -> None:
        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "caller_plugin_id must not be empty or padded",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=" padded ",
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=PROVIDER_ID,
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

        with self.assertRaisesRegex(
            CapabilityInvocationTraceValidationError,
            "selected_provider_id must be a string or None",
        ):
            capability_invocation_trace_payload(
                invocation_id="invocation-1",
                command_name="branespace capability-invocations invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                requested_provider_id=None,
                selected_provider_id=object(),
                selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                selected_capability_name=CAPABILITY_NAME,
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )
```

- [x] **Step 2: Run kernel payload tests and verify the expected import failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTracePayloadTests
```

Expected: FAIL because `branespace.kernel.domain.capability_invocation_traces` does not exist.

- [x] **Step 3: Implement the kernel trace payload builder**

Create `branespace/kernel/domain/capability_invocation_traces.py`:

```python
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from branespace.kernel.domain.events import (
    EventValidationError,
    require_non_empty,
    validate_payload,
)
from branespace.kernel.domain.json_values import freeze_json_like

CAPABILITY_INVOCATION_TRACED_EVENT_TYPE = "kernel.capability.invocation.traced"
CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE = "kernel.capabilities.invocation"
CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION = 1
TRACEABLE_CAPABILITY_INVOCATION_STATES = frozenset(
    {
        "unavailable",
        "not_routed",
        "admission_denied",
        "handler_missing",
        "provider_failed",
        "response_invalid",
        "succeeded",
    }
)


class CapabilityInvocationTraceValidationError(ValueError):
    """Raised when a capability invocation trace payload is invalid."""


def capability_invocation_trace_payload(
    *,
    invocation_id: str | None,
    command_name: str,
    command_origin: str,
    caller_plugin_id: str,
    capability_name: str,
    requested_provider_id: str | None,
    selected_provider_id: str | None,
    selected_provider_plugin_id: str | None,
    selected_capability_name: str | None,
    selected_risk_class: str | None,
    invocation_state: str,
    invocation_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    payload_persisted: bool = False,
    response_data_persisted: bool = False,
) -> Mapping[str, Any]:
    state = _required_text("invocation_state", invocation_state)
    if state not in TRACEABLE_CAPABILITY_INVOCATION_STATES:
        raise CapabilityInvocationTraceValidationError(
            f"invocation_state is not traceable: {state}"
        )

    payload = {
        "schema_version": CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
        "invocation_id": _optional_text("invocation_id", invocation_id),
        "command_name": _required_text("command_name", command_name),
        "command_origin": _required_text("command_origin", command_origin),
        "caller_plugin_id": _required_text("caller_plugin_id", caller_plugin_id),
        "capability_name": _required_text("capability_name", capability_name),
        "requested_provider_id": _optional_text(
            "requested_provider_id",
            requested_provider_id,
        ),
        "selected_provider_id": _optional_text(
            "selected_provider_id",
            selected_provider_id,
        ),
        "selected_provider_plugin_id": _optional_text(
            "selected_provider_plugin_id",
            selected_provider_plugin_id,
        ),
        "selected_capability_name": _optional_text(
            "selected_capability_name",
            selected_capability_name,
        ),
        "selected_risk_class": _optional_text("selected_risk_class", selected_risk_class),
        "invocation_state": state,
        "invocation_reason": _required_text("invocation_reason", invocation_reason),
        "provider_error_type": _optional_text("provider_error_type", provider_error_type),
        "provider_error_reason": _optional_text(
            "provider_error_reason",
            provider_error_reason,
        ),
        "response_error": _optional_text("response_error", response_error),
        "payload_persisted": _required_boolean("payload_persisted", payload_persisted),
        "response_data_persisted": _required_boolean(
            "response_data_persisted",
            response_data_persisted,
        ),
    }
    try:
        validate_payload(payload)
    except EventValidationError as exc:
        raise CapabilityInvocationTraceValidationError(str(exc)) from exc
    return freeze_json_like(payload)


def _required_text(field_name: str, value: str) -> str:
    try:
        return require_non_empty(field_name, value)
    except EventValidationError as exc:
        raise CapabilityInvocationTraceValidationError(str(exc)) from exc


def _optional_text(field_name: str, value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CapabilityInvocationTraceValidationError(
            f"{field_name} must be a string or None."
        )
    return _required_text(field_name, value)


def _required_boolean(field_name: str, value: bool) -> bool:
    if isinstance(value, bool):
        return value
    raise CapabilityInvocationTraceValidationError(f"{field_name} must be a boolean.")
```

- [x] **Step 4: Run kernel payload tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTracePayloadTests
```

Expected: PASS.

---

### Task 2: Trace Composition Service And Existing-Database Write Safety

**Files:**
- Modify: `branespace/data_layer/sqlite/database/manager.py`
- Modify: `tests/test_database.py`
- Create: `branespace/app/services/capability_invocation_traces/__init__.py`
- Create: `branespace/app/services/capability_invocation_traces/dtos.py`
- Create: `branespace/app/services/capability_invocation_traces/commands.py`
- Modify: `tests/test_capability_invocation_traces.py`

- [x] **Step 1: Write failing data-layer existing-database safety test**

Modify the import block in `tests/test_database.py` to include `connect_existing_database`:

```python
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_BUSY_TIMEOUT_MS,
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    Migration,
    MigrationError,
    applied_migrations,
    connect_database,
    connect_existing_database,
    database_path,
    initialize_database,
    load_migrations,
    run_migrations,
)
```

Add this test to `DatabaseInitializationTests` after `test_database_connection_sets_busy_timeout`:

```python
    def test_connect_existing_database_does_not_create_missing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "missing.sqlite3"

            with self.assertRaises(sqlite3.Error):
                connect_existing_database(db_path)

            self.assertFalse(db_path.exists())
```

- [x] **Step 2: Run the data-layer test and verify the expected import failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_database.DatabaseInitializationTests.test_connect_existing_database_does_not_create_missing_database
```

Expected: FAIL because `connect_existing_database` does not exist.

- [x] **Step 3: Implement existing-database connection helper**

Add this function to `branespace/data_layer/sqlite/database/manager.py` immediately after `connect_database`:

```python
def connect_existing_database(path: Path) -> sqlite3.Connection:
    database_file = path.expanduser().resolve()
    connection = sqlite3.connect(
        f"file:{database_file}?mode=rw",
        uri=True,
        isolation_level=None,
        timeout=DATABASE_BUSY_TIMEOUT_MS / 1000,
    )
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout = {DATABASE_BUSY_TIMEOUT_MS}")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection
```

- [x] **Step 4: Run the data-layer test and verify it passes**

Run:

```bash
.venv/bin/python -m unittest tests.test_database.DatabaseInitializationTests.test_connect_existing_database_does_not_create_missing_database
```

Expected: PASS.

- [x] **Step 5: Append failing trace app-service tests**

Append these tests and helpers to `tests/test_capability_invocation_traces.py`:

```python
from branespace.app.services.capability_invocation_traces import (
    TRACE_FAILED_REASON,
    TRACE_FAILED_STATE,
    TRACE_RECORDED_REASON,
    TRACE_RECORDED_STATE,
    TRACE_SKIPPED_REASON,
    TRACE_SKIPPED_STATE,
    CapabilityProviderTracedInvocationResult,
    invoke_capability_provider_with_trace,
)
```

Place the import with the other top-level imports, then add this class after `CapabilityInvocationTracePayloadTests`:

```python
class CapabilityInvocationTraceServiceTests(unittest.TestCase):
    def test_successful_invocation_records_metadata_only_trace_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_event_types = event_types(app_home)

            result = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={"user_payload": "not persisted"},
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertIsInstance(result, CapabilityProviderTracedInvocationResult)
            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(result.trace_reason, TRACE_RECORDED_REASON)
            self.assertIsNotNone(result.trace_event_id)
            self.assertIsNotNone(result.trace_event_sequence)

            events = read_events(app_home)
            self.assertEqual(len(events), len(before_event_types) + 1)
            trace_event = events[-1]
            request = result.invocation_result.request_envelope
            self.assertEqual(trace_event.event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
            self.assertEqual(trace_event.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
            self.assertEqual(trace_event.actor_id, CALLER_PLUGIN_ID)
            self.assertEqual(trace_event.id, result.trace_event_id)
            self.assertEqual(trace_event.sequence, result.trace_event_sequence)
            self.assertEqual(trace_event.payload["invocation_id"], request.invocation_id)
            self.assertEqual(trace_event.payload["caller_plugin_id"], CALLER_PLUGIN_ID)
            self.assertEqual(trace_event.payload["capability_name"], CAPABILITY_NAME)
            self.assertEqual(trace_event.payload["selected_provider_id"], PROVIDER_ID)
            self.assertEqual(
                trace_event.payload["selected_provider_plugin_id"],
                PROVIDER_PLUGIN_ID,
            )
            self.assertEqual(trace_event.payload["selected_capability_name"], CAPABILITY_NAME)
            self.assertEqual(trace_event.payload["selected_risk_class"], "low")
            self.assertEqual(trace_event.payload["invocation_state"], "succeeded")
            self.assertFalse(trace_event.payload["payload_persisted"])
            self.assertFalse(trace_event.payload["response_data_persisted"])
            self.assertNotIn("payload", trace_event.payload)
            self.assertNotIn("response_data", trace_event.payload)
            self.assertNotIn("user_payload", str(trace_event.payload))
            self.assertNotIn("system.provider_probe", str(trace_event.payload.get("response_data")))

    def test_provider_failure_trace_excludes_provider_exception_message(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_failing_provider_fixture(plugin_source_root)
            write_failing_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID, plugin_source_root)

            result = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
                capability_name=FAILING_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.payload["invocation_state"], "provider_failed")
            self.assertEqual(trace_event.payload["provider_error_type"], "RuntimeError")
            self.assertEqual(
                trace_event.payload["provider_error_reason"],
                "provider handler raised an exception.",
            )
            self.assertNotIn("secret-token-123", str(trace_event.payload))

    def test_hostile_response_invalid_trace_excludes_provider_controlled_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_hostile_return_provider_fixture(plugin_source_root)
            write_hostile_return_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(
                app_home,
                HOSTILE_RETURN_CALLER_PLUGIN_ID,
                plugin_source_root,
            )

            result = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
                capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "response_invalid")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.payload["invocation_state"], "response_invalid")
            self.assertNotIn("secret-token-123", str(trace_event.payload))

    def test_short_circuit_results_are_not_trace_eligible(self) -> None:
        cases = (
            {
                "name": "command denied",
                "home_preparer": lambda root: root / ".branespace",
                "caller_plugin_id": " padded.caller ",
                "capability_name": " padded.capability ",
                "command_origin": "local.http",
                "payload": object(),
                "provider_id": " padded.provider ",
                "expected_state": "command_denied",
            },
            {
                "name": "payload invalid",
                "home_preparer": lambda root: root / ".branespace",
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "payload": [],
                "provider_id": None,
                "expected_state": "payload_invalid",
            },
            {
                "name": "missing database",
                "home_preparer": lambda root: ensure_home(root / ".branespace"),
                "caller_plugin_id": CALLER_PLUGIN_ID,
                "capability_name": CAPABILITY_NAME,
                "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
                "payload": {},
                "provider_id": None,
                "expected_state": "unavailable",
            },
        )
        for case in cases:
            with self.subTest(case=case["name"]), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home = case["home_preparer"](root)

                result = invoke_capability_provider_with_trace(
                    home=app_home,
                    caller_plugin_id=case["caller_plugin_id"],
                    capability_name=case["capability_name"],
                    command_origin=case["command_origin"],
                    payload=case["payload"],
                    provider_id=case["provider_id"],
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

                self.assertEqual(result.invocation_result.invocation_state, case["expected_state"])
                self.assertEqual(result.trace_state, TRACE_SKIPPED_STATE)
                self.assertEqual(result.trace_reason, TRACE_SKIPPED_REASON)
                self.assertIsNone(result.trace_event_id)
                self.assertIsNone(result.trace_event_sequence)
                if result.invocation_result.app_home is None:
                    self.assertFalse(app_home.exists())
                else:
                    self.assertFalse(database_path(app_home).exists())

    def test_unavailable_runtime_failure_with_existing_ledger_is_traced(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            broken_provider_plugin_id = "ai.branespace.fixture.trace_broken_runtime_provider"
            broken_caller_plugin_id = "ai.branespace.fixture.trace_broken_runtime_caller"
            broken_capability_name = "fixture.trace_broken_runtime.invoke"
            write_manifest(
                plugin_source_root / "broken_runtime_provider" / "plugin.json",
                plugin_id=broken_provider_plugin_id,
                provides=(broken_capability_name,),
                entrypoints={"python": "missing_runtime:register"},
            )
            write_caller_fixture_for_capability(
                plugin_source_root,
                plugin_dir_name="broken_runtime_caller",
                plugin_id=broken_caller_plugin_id,
                capability_name=broken_capability_name,
            )
            install_enable_activate_plugin(app_home, broken_provider_plugin_id, plugin_source_root)
            install_enable_activate_plugin(app_home, broken_caller_plugin_id, plugin_source_root)

            result = invoke_capability_provider_with_trace(
                home=app_home,
                caller_plugin_id=broken_caller_plugin_id,
                capability_name=broken_capability_name,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload={},
                plugin_source_roots=(plugin_source_root,),
            )

            trace_event = read_events(app_home)[-1]
            self.assertEqual(result.invocation_result.invocation_state, "unavailable")
            self.assertEqual(result.trace_state, TRACE_RECORDED_STATE)
            self.assertEqual(trace_event.event_type, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
            self.assertEqual(trace_event.payload["invocation_state"], "unavailable")

    def test_trace_append_failure_does_not_reinvoke_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            invocation_call_count = 0

            def fake_invoke_capability_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                nonlocal invocation_call_count
                invocation_call_count += 1
                return CapabilityProviderInvocationResult(
                    app_home=app_home,
                    command_name="branespace capability-invocations invoke",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    command_allowed=True,
                    command_reason="command origin allowed.",
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    requested_provider_id=None,
                    invocation_state="succeeded",
                    invocation_reason="provider handler returned a JSON object.",
                    preparation=None,
                    request_envelope=SimpleNamespace(
                        invocation_id="invocation-1",
                        selected_provider_id=PROVIDER_ID,
                        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
                        selected_capability_name=CAPABILITY_NAME,
                        selected_risk_class="low",
                    ),
                    response_envelope=None,
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                )

            with (
                patch(
                    "branespace.app.services.capability_invocation_traces.commands."
                    "invoke_capability_provider",
                    side_effect=fake_invoke_capability_provider,
                ),
                patch(
                    "branespace.app.services.capability_invocation_traces.commands."
                    "SQLiteEventStore",
                ) as store_class,
            ):
                store_class.return_value.append.side_effect = RuntimeError(
                    "database /tmp/secret.sqlite3 failed"
                )
                result = invoke_capability_provider_with_trace(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload={},
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertEqual(invocation_call_count, 1)
            self.assertEqual(result.invocation_result.invocation_state, "succeeded")
            self.assertEqual(result.trace_state, TRACE_FAILED_STATE)
            self.assertEqual(result.trace_reason, TRACE_FAILED_REASON)
            self.assertIsNone(result.trace_event_id)
            self.assertIsNone(result.trace_event_sequence)


def read_events(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).list_events()
```

- [x] **Step 6: Run trace service tests and verify the expected import failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTraceServiceTests
```

Expected: FAIL because `branespace.app.services.capability_invocation_traces` does not exist.

- [x] **Step 7: Implement trace DTO exports**

Create `branespace/app/services/capability_invocation_traces/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.capability_invocations import CapabilityProviderInvocationResult

TRACE_RECORDED_STATE = "recorded"
TRACE_SKIPPED_STATE = "skipped"
TRACE_FAILED_STATE = "failed"
TRACE_RECORDED_REASON = "trace event recorded."
TRACE_SKIPPED_REASON = "invocation was not trace-eligible."
TRACE_FAILED_REASON = "trace event could not be recorded."


@dataclass(frozen=True)
class CapabilityProviderTracedInvocationResult:
    invocation_result: CapabilityProviderInvocationResult
    trace_state: str
    trace_reason: str
    trace_event_id: str | None
    trace_event_sequence: int | None
```

Create `branespace/app/services/capability_invocation_traces/__init__.py`:

```python
from __future__ import annotations

from .commands import invoke_capability_provider_with_trace
from .dtos import (
    TRACE_FAILED_REASON,
    TRACE_FAILED_STATE,
    TRACE_RECORDED_REASON,
    TRACE_RECORDED_STATE,
    TRACE_SKIPPED_REASON,
    TRACE_SKIPPED_STATE,
    CapabilityProviderTracedInvocationResult,
)

__all__ = [
    "TRACE_FAILED_REASON",
    "TRACE_FAILED_STATE",
    "TRACE_RECORDED_REASON",
    "TRACE_RECORDED_STATE",
    "TRACE_SKIPPED_REASON",
    "TRACE_SKIPPED_STATE",
    "CapabilityProviderTracedInvocationResult",
    "invoke_capability_provider_with_trace",
]
```

- [x] **Step 8: Implement trace composition command**

Create `branespace/app/services/capability_invocation_traces/commands.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.capability_invocations import (
    CapabilityProviderInvocationResult,
    invoke_capability_provider,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)

from .dtos import (
    TRACE_FAILED_REASON,
    TRACE_FAILED_STATE,
    TRACE_RECORDED_REASON,
    TRACE_RECORDED_STATE,
    TRACE_SKIPPED_REASON,
    TRACE_SKIPPED_STATE,
    CapabilityProviderTracedInvocationResult,
)

UNTRACEABLE_INVOCATION_STATES = frozenset({"command_denied", "payload_invalid"})


def invoke_capability_provider_with_trace(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityProviderTracedInvocationResult:
    invocation_result = invoke_capability_provider(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=command_origin,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
    )

    if not is_trace_eligible(invocation_result):
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_SKIPPED_STATE,
            trace_reason=TRACE_SKIPPED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    try:
        trace_event = record_trace_event(invocation_result)
    except Exception:
        return CapabilityProviderTracedInvocationResult(
            invocation_result=invocation_result,
            trace_state=TRACE_FAILED_STATE,
            trace_reason=TRACE_FAILED_REASON,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    return CapabilityProviderTracedInvocationResult(
        invocation_result=invocation_result,
        trace_state=TRACE_RECORDED_STATE,
        trace_reason=TRACE_RECORDED_REASON,
        trace_event_id=trace_event.id,
        trace_event_sequence=trace_event.sequence,
    )


def is_trace_eligible(result: CapabilityProviderInvocationResult) -> bool:
    if not result.command_allowed:
        return False
    if result.invocation_state in UNTRACEABLE_INVOCATION_STATES:
        return False
    if result.app_home is None:
        return False
    return database_path(result.app_home).is_file()


def record_trace_event(result: CapabilityProviderInvocationResult):
    if result.app_home is None:
        raise ValueError("app_home is required to record a trace event.")

    connection = connect_existing_database(database_path(result.app_home))
    try:
        return SQLiteEventStore(connection).append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=result.caller_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=trace_payload_from_result(result),
        )
    finally:
        connection.close()


def trace_payload_from_result(
    result: CapabilityProviderInvocationResult,
) -> dict[str, Any]:
    request = result.request_envelope
    return dict(
        capability_invocation_trace_payload(
            invocation_id=getattr(request, "invocation_id", None),
            command_name=result.command_name,
            command_origin=result.command_origin,
            caller_plugin_id=result.caller_plugin_id,
            capability_name=result.capability_name,
            requested_provider_id=result.requested_provider_id,
            selected_provider_id=getattr(request, "selected_provider_id", None),
            selected_provider_plugin_id=getattr(
                request,
                "selected_provider_plugin_id",
                None,
            ),
            selected_capability_name=getattr(
                request,
                "selected_capability_name",
                None,
            ),
            selected_risk_class=getattr(request, "selected_risk_class", None),
            invocation_state=result.invocation_state,
            invocation_reason=result.invocation_reason,
            provider_error_type=result.provider_error_type,
            provider_error_reason=result.provider_error_reason,
            response_error=result.response_error,
        )
    )
```

- [x] **Step 9: Run trace service tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces tests.test_database.DatabaseInitializationTests.test_connect_existing_database_does_not_create_missing_database
```

Expected: PASS.

---

### Task 3: CLI Trace Diagnostics

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [x] **Step 1: Write failing CLI trace output tests**

Modify imports in `tests/test_cli.py`:

```python
from branespace.app.services.capability_invocation_traces import (
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
```

Update `test_capability_invocations_invoke_reports_success_response` with these assertions after the existing response assertion:

```python
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("trace_reason: trace event recorded.", stdout)
            self.assertRegex(stdout, r"trace_event_id: [0-9a-f-]{36}")
            self.assertIn("trace_event_sequence: ", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types[-1], CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
```

Update `test_capability_invocations_invoke_rejects_non_object_json_before_home_creation` with these assertions before `self.assertFalse(app_home.exists())`:

```python
            self.assertIn("trace_state: skipped", stdout)
            self.assertIn("trace_reason: invocation was not trace-eligible.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)
```

Add this test after `test_capability_invocations_invoke_rejects_non_object_json_before_home_creation`:

```python
    def test_capability_invocations_invoke_returns_nonzero_for_trace_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            traced_result = CapabilityProviderTracedInvocationResult(
                invocation_result=CapabilityProviderInvocationResult(
                    app_home=app_home,
                    command_name="branespace capability-invocations invoke",
                    command_origin="local.cli",
                    command_allowed=True,
                    command_reason="command origin allowed.",
                    caller_plugin_id="ai.branespace.system.caller_probe",
                    capability_name="system.provider_probe.observe",
                    requested_provider_id=None,
                    invocation_state="provider_failed",
                    invocation_reason="provider handler raised an exception.",
                    preparation=None,
                    request_envelope=None,
                    response_envelope=None,
                    provider_error_type="RuntimeError",
                    provider_error_reason="provider handler raised an exception.",
                    response_error=None,
                ),
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
            )

            with patch(
                "branespace.app.cli.main.invoke_capability_provider_with_trace",
                return_value=traced_result,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "capability-invocations",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        "ai.branespace.system.caller_probe",
                        "--capability-name",
                        "system.provider_probe.observe",
                        "--payload-json",
                        "{}",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: provider_failed", stdout)
            self.assertIn("reason: provider handler raised an exception.", stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("trace_reason: trace event could not be recorded.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)
```

- [x] **Step 2: Run CLI tests and verify failure before implementation**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_reports_success_response tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_rejects_non_object_json_before_home_creation tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_returns_nonzero_for_trace_failure
```

Expected: FAIL because CLI still calls `invoke_capability_provider` and does not print trace diagnostics.

- [x] **Step 3: Switch CLI invocation command to traced wrapper**

Modify the imports in `branespace/app/cli/main.py`:

```python
from branespace.app.services.capability_invocation_traces import (
    TRACE_FAILED_STATE,
    CapabilityProviderTracedInvocationResult,
    invoke_capability_provider_with_trace,
)
from branespace.app.services.capability_invocations import CapabilityProviderInvocationResult
```

Replace the body of `run_capability_invocations_invoke` with:

```python
def run_capability_invocations_invoke(args: argparse.Namespace) -> int:
    try:
        payload = json.loads(args.payload_json)
    except json.JSONDecodeError:
        print("payload_json must be valid JSON.", file=sys.stderr)
        return 1

    try:
        result = invoke_capability_provider_with_trace(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=payload,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_provider_traced_invocation_result(result)
    if result.trace_state == TRACE_FAILED_STATE:
        return 1
    return 0
```

Add this printer before `print_capability_provider_invocation_result`:

```python
def print_capability_provider_traced_invocation_result(
    result: CapabilityProviderTracedInvocationResult,
) -> None:
    print_capability_provider_invocation_result(result.invocation_result)
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")
```

- [x] **Step 4: Run CLI trace tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_reports_success_response tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_rejects_non_object_json_before_home_creation tests.test_cli.BranespaceCliTests.test_capability_invocations_invoke_returns_nonzero_for_trace_failure
```

Expected: PASS.

---

### Task 4: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [x] **Step 1: Write failing architecture guard for trace package**

Add this test after `test_capability_invocations_do_not_import_http_sql_or_mutation_paths`:

```python
    def test_capability_invocation_traces_confine_storage_and_mutation_imports(
        self,
    ) -> None:
        trace_paths = tuple(
            sorted(
                (PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces").rglob(
                    "*.py"
                )
            )
        )
        allowed_data_layer_imports = {
            "branespace.data_layer.sqlite.database.manager",
            "branespace.data_layer.sqlite.events.store",
        }
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.kernel.ports.events",
            "branespace.kernel.ports.permissions",
            "branespace.kernel.services.events",
            "branespace.kernel.services.permissions.grants",
            "branespace.kernel.services.runtime",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "EventAppender",
            "EventBus",
            "EventPublisher",
            "InMemoryEventBus",
            "PermissionGrantService",
            "PermissionGrantStore",
            "PublishingEventAppender",
            "PublishingTransactionManager",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "SQLiteRuntimeStore",
            "RuntimeService",
            "activate_plugin",
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "install_plugin",
            "record_plugin_runtime_observation",
        )
        offenders = []

        for path in trace_paths:
            for reference in import_references(path):
                if reference.module_name.startswith("branespace.data_layer"):
                    if (
                        path.name != "commands.py"
                        or reference.module_name not in allowed_data_layer_imports
                    ):
                        offenders.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports "
                            f"{reference.module_name} on line {reference.lineno}"
                        )
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

Update `test_capability_invocation_public_outputs_do_not_expose_handler_callables` so `public_output_paths` includes the new trace DTO:

```python
        public_output_paths = (
            PACKAGE_ROOT / "app" / "services" / "capability_invocations" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces" / "dtos.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
```

- [x] **Step 2: Run architecture tests and verify the guard passes or shows actionable offenders**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_capability_invocation_traces_confine_storage_and_mutation_imports tests.test_architecture.ArchitectureBoundaryTests.test_capability_invocation_public_outputs_do_not_expose_handler_callables
```

Expected: PASS after Task 2 and Task 3 implementations. If this fails, change the trace service imports or symbol names so only `commands.py` imports `branespace.data_layer.sqlite.database.manager` and `branespace.data_layer.sqlite.events.store`.

---

### Task 5: Integrated Verification And Commit

**Files:**
- Modify: `docs/adr/ADR-035-durable-capability-invocation-trace-event.md`
- Modify: `docs/superpowers/plans/2026-06-23-durable-capability-invocation-trace-event.md`

- [x] **Step 1: Confirm ADR status is accepted**

Run:

```bash
sed -n '1,12p' docs/adr/ADR-035-durable-capability-invocation-trace-event.md
```

Expected output includes:

```text
## Status

Accepted
```

- [x] **Step 2: Run focused regression suite**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces tests.test_capability_invocations tests.test_cli tests.test_architecture tests.test_database
```

Expected: PASS.

- [x] **Step 3: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

```text
OK
All checks passed!
would reformat: no files
```

For `git diff --check`, expected: no output and exit code 0.

- [x] **Step 4: Review changed files**

Run:

```bash
git status --short
git diff --stat
git diff -- docs/adr/ADR-035-durable-capability-invocation-trace-event.md branespace/kernel/domain/capability_invocation_traces.py branespace/app/services/capability_invocation_traces/commands.py branespace/app/cli/main.py tests/test_capability_invocation_traces.py tests/test_architecture.py
```

Expected:

- ADR-035 status is `Accepted`.
- Trace payload contains metadata only.
- Trace service invokes ADR-034 exactly once.
- `connect_existing_database` prevents missing-database trace creation.
- CLI prints trace fields after invocation diagnostics.
- No handler callable references enter DTOs or CLI output.

- [x] **Step 5: Commit implementation**

Run:

```bash
git add -A
git commit -m "Add durable capability invocation trace event"
```

Expected: commit succeeds.

---

## Self-Review

Spec coverage: The plan covers the fixed trace event, metadata-only payload, trace eligibility, missing-database no-create behavior, trace failure visibility, no provider reinvocation, CLI diagnostics, and boundary guards.

Placeholder scan: clean.

Type consistency: The trace DTO uses `CapabilityProviderTracedInvocationResult`; the command is `invoke_capability_provider_with_trace`; trace states are `recorded`, `skipped`, and `failed`; the event constants match ADR-035.
