# Capability Invocation Trace Inspection Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-036 by adding a read-only typed inspection boundary for existing `kernel.capability.invocation.traced` events.

**Architecture:** Keep ADR-035's trace append path confined to `branespace/app/services/capability_invocation_traces/commands.py`. Add the symmetric read path in `queries.py`, backed by one bounded read-only SQLite event helper and a pure kernel trace payload parser. CLI inspection reads existing facts only; it does not invoke providers, load runtime modules, create homes/databases, append events, or add HTTP routes.

**Tech Stack:** Python dataclasses, existing SQLite event ledger helpers, existing trace event contract, `argparse`, `unittest`, `ruff`.

---

## File Structure

- Modify `branespace/kernel/domain/capability_invocation_traces.py`
  - Add the exact schema field set for trace payload version `1`.
  - Add a pure parser that validates an event payload as schema version `1` and returns a frozen metadata-only mapping.
- Modify `branespace/data_layer/sqlite/events/store.py`
  - Add `read_events_by_type_after(path, *, event_type, after_sequence, limit)`.
  - Keep it read-only through `connect_readonly_database`.
- Modify `branespace/app/services/capability_invocation_traces/dtos.py`
  - Add trace inspection DTOs.
  - Keep existing traced invocation DTOs unchanged.
- Create `branespace/app/services/capability_invocation_traces/queries.py`
  - Add `list_capability_invocation_traces`.
  - Translate valid trace events into DTO entries.
  - Translate invalid trace events into bounded invalid diagnostics.
- Modify `branespace/app/services/capability_invocation_traces/__init__.py`
  - Export the trace inspection query and DTOs.
- Modify `branespace/app/cli/main.py`
  - Add `branespace capability-invocations traces`.
  - Print deterministic payload-free trace inspection output.
- Modify `tests/test_events.py`
  - Cover the bounded read-only event helper.
- Modify `tests/test_capability_invocation_traces.py`
  - Cover parser, app-service query, invalid trace diagnostics, inert read behavior, and data exposure rules.
- Modify `tests/test_cli.py`
  - Cover CLI trace inspection behavior and pagination argument failures.
- Modify `tests/test_architecture.py`
  - Constrain trace package data-layer imports and query-side forbidden symbols.
- Modify this plan file as implementation tasks are completed.

---

## Task 1: Add Bounded Read Helper And Pure Trace Payload Parser

**Files:**
- `branespace/data_layer/sqlite/events/store.py`
- `branespace/kernel/domain/capability_invocation_traces.py`
- `tests/test_events.py`
- `tests/test_capability_invocation_traces.py`

- [ ] **Step 1: Extend event-store tests first**

Add tests to `EventRepositoryTests` in `tests/test_events.py`:

```python
def test_read_events_by_type_after_filters_sequence_type_and_limit(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        db_path = database_path(app_home)
        with closing(connect_database(db_path)) as connection:
            repository = SQLiteEventStore(connection)
            repository.append(event_type="target", actor_id=None, source="test", payload={"n": 1})
            repository.append(event_type="other", actor_id=None, source="test", payload={"n": 2})
            repository.append(event_type="target", actor_id=None, source="test", payload={"n": 3})
            repository.append(event_type="target", actor_id=None, source="test", payload={"n": 4})

        events = read_events_by_type_after(
            db_path,
            event_type="target",
            after_sequence=1,
            limit=1,
        )

    self.assertEqual([event.payload["n"] for event in events], [3])
```

Add a missing-database test:

```python
def test_read_events_by_type_after_missing_database_raises_without_creating_file(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = Path(tmpdir) / "missing.sqlite3"

        with self.assertRaises(EventReadError):
            read_events_by_type_after(
                db_path,
                event_type="target",
                after_sequence=0,
                limit=1,
            )

        self.assertFalse(db_path.exists())
```

Update imports in `tests/test_events.py`:

```python
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    SQLiteEventStore,
    read_events_by_type,
    read_events_by_type_after,
)
```

Run the focused red test:

```bash
.venv/bin/python -m unittest tests.test_events
```

Expected failure: `read_events_by_type_after` is not importable.

- [ ] **Step 2: Implement the bounded read helper**

In `branespace/data_layer/sqlite/events/store.py`, add:

```python
def read_events_by_type_after(
    path: Path,
    *,
    event_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[Event, ...]:
    normalized_event_type = require_non_empty("event_type", event_type)
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE event_type = ?
                  AND sequence > ?
                ORDER BY sequence
                LIMIT ?
                """,
                (normalized_event_type, after_sequence, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(str(exc)) from exc
    return tuple(event_from_row(row) for row in rows)
```

Keep validation of `after_sequence` and `limit` in the app-service query, not in this storage helper.

Run:

```bash
.venv/bin/python -m unittest tests.test_events
```

- [ ] **Step 3: Add trace parser tests before parser implementation**

Add parser tests to `CapabilityInvocationTracePayloadTests` in `tests/test_capability_invocation_traces.py`:

```python
def test_parse_trace_payload_accepts_exact_schema_version_one_payload(self) -> None:
    payload = capability_invocation_trace_payload(
        invocation_id="invocation-1",
        command_name="kernel.capability_invocations.invoke",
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

    parsed = parse_capability_invocation_trace_payload(payload)

    self.assertEqual(parsed, payload)
    with self.assertRaises(TypeError):
        parsed["capability_name"] = "changed"
```

```python
def test_parse_trace_payload_rejects_schema_drift_without_exposing_payload_values(self) -> None:
    payload = dict(
        capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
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
    )
    payload["raw_secret"] = "never-print-this"

    with self.assertRaises(CapabilityInvocationTraceValidationError) as raised:
        parse_capability_invocation_trace_payload(payload)

    self.assertIn("trace payload fields do not match schema", str(raised.exception))
    self.assertNotIn("never-print-this", str(raised.exception))
    self.assertNotIn("raw_secret", str(raised.exception))
```

```python
def test_parse_trace_payload_rejects_unknown_schema_version_without_echoing_value(self) -> None:
    payload = dict(
        capability_invocation_trace_payload(
            invocation_id="invocation-1",
            command_name="kernel.capability_invocations.invoke",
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
    )
    payload["schema_version"] = 999

    with self.assertRaisesRegex(
        CapabilityInvocationTraceValidationError,
        "unsupported trace schema_version",
    ):
        parse_capability_invocation_trace_payload(payload)
```

Update imports:

```python
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    capability_invocation_trace_payload,
    parse_capability_invocation_trace_payload,
)
```

Run the focused red test:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTracePayloadTests
```

Expected failure: parser is not importable.

- [ ] **Step 4: Implement the pure parser**

In `branespace/kernel/domain/capability_invocation_traces.py`, add a schema field set next to the constants:

```python
CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS = frozenset(
    {
        "schema_version",
        "invocation_id",
        "command_name",
        "command_origin",
        "caller_plugin_id",
        "capability_name",
        "requested_provider_id",
        "selected_provider_id",
        "selected_provider_plugin_id",
        "selected_capability_name",
        "selected_risk_class",
        "invocation_state",
        "invocation_reason",
        "provider_error_type",
        "provider_error_reason",
        "response_error",
        "payload_persisted",
        "response_data_persisted",
    }
)
```

Add the parser:

```python
def parse_capability_invocation_trace_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    if frozenset(payload) != CAPABILITY_INVOCATION_TRACE_PAYLOAD_FIELDS:
        raise CapabilityInvocationTraceValidationError(
            "trace payload fields do not match schema."
        )
    if payload["schema_version"] != CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION:
        raise CapabilityInvocationTraceValidationError("unsupported trace schema_version.")
    return capability_invocation_trace_payload(
        invocation_id=payload["invocation_id"],
        command_name=payload["command_name"],
        command_origin=payload["command_origin"],
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        requested_provider_id=payload["requested_provider_id"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_capability_name=payload["selected_capability_name"],
        selected_risk_class=payload["selected_risk_class"],
        invocation_state=payload["invocation_state"],
        invocation_reason=payload["invocation_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=payload["provider_error_reason"],
        response_error=payload["response_error"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )
```

The parser must not import app, data-layer, runtime, HTTP, or plugins.

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTracePayloadTests
```

---

## Task 2: Add Trace Inspection App-Service Query

**Files:**
- `branespace/app/services/capability_invocation_traces/dtos.py`
- `branespace/app/services/capability_invocation_traces/queries.py`
- `branespace/app/services/capability_invocation_traces/__init__.py`
- `tests/test_capability_invocation_traces.py`

- [ ] **Step 1: Add query tests before implementation**

Extend `tests/test_capability_invocation_traces.py` with a new class:

```python
class CapabilityInvocationTraceInspectionTests(unittest.TestCase):
    def test_missing_database_returns_diagnostic_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = list_capability_invocation_traces(home=app_home)

            self.assertEqual(result.app_home, app_home)
            self.assertIsNotNone(result.database_error)
            self.assertEqual(result.returned_count, 0)
            self.assertEqual(result.invalid_trace_count, 0)
            self.assertEqual(result.traces, ())
            self.assertEqual(result.invalid_traces, ())
            self.assertFalse(database_path(app_home).exists())

    def test_invalid_pagination_arguments_raise_value_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "after_sequence must be non-negative"):
            list_capability_invocation_traces(home=None, after_sequence=-1)
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(home=None, limit=0)
        with self.assertRaisesRegex(ValueError, "limit must be between 1 and 100"):
            list_capability_invocation_traces(home=None, limit=101)
```

Add a success-path inspection test:

```python
def test_successful_invocation_trace_inspection_returns_typed_metadata_only_entry(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
        invocation = invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={"message": "secret payload should stay out"},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        result = list_capability_invocation_traces(home=app_home)

    self.assertEqual(invocation.trace_state, TRACE_RECORDED_STATE)
    self.assertEqual(result.database_error, None)
    self.assertEqual(result.returned_count, 1)
    self.assertEqual(result.invalid_trace_count, 0)
    self.assertEqual(len(result.traces), 1)
    trace = result.traces[0]
    self.assertEqual(trace.sequence, invocation.trace_event_sequence)
    self.assertEqual(trace.event_id, invocation.trace_event_id)
    self.assertEqual(trace.actor_id, CALLER_PLUGIN_ID)
    self.assertEqual(trace.source, CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE)
    self.assertEqual(trace.schema_version, CAPABILITY_INVOCATION_TRACE_SCHEMA_VERSION)
    self.assertEqual(trace.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
    self.assertEqual(trace.caller_plugin_id, CALLER_PLUGIN_ID)
    self.assertEqual(trace.capability_name, CAPABILITY_NAME)
    self.assertEqual(trace.selected_provider_id, PROVIDER_ID)
    self.assertEqual(trace.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
    self.assertEqual(trace.selected_capability_name, CAPABILITY_NAME)
    self.assertEqual(trace.selected_risk_class, "low")
    self.assertEqual(trace.invocation_state, "succeeded")
    self.assertFalse(trace.payload_persisted)
    self.assertFalse(trace.response_data_persisted)
    self.assertNotIn("secret payload should stay out", repr(result))
    self.assertNotIn("provider_probe", trace.command_name)
```

Add tests for failed/hostile provider paths using existing fixture helpers already present in the file:

```python
def test_provider_failure_trace_inspection_keeps_exception_message_out(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        write_failing_provider_fixture()
        write_failing_caller_fixture()
        install_enable_activate_plugin(app_home, FAILING_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, FAILING_CALLER_PLUGIN_ID)
        invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=FAILING_CALLER_PLUGIN_ID,
            capability_name=FAILING_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        result = list_capability_invocation_traces(home=app_home)

    self.assertEqual(result.traces[0].invocation_state, "provider_failed")
    self.assertEqual(result.traces[0].provider_error_type, "RuntimeError")
    self.assertNotIn("provider exploded", repr(result))

def test_response_invalid_trace_inspection_keeps_hostile_response_data_out(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        write_hostile_return_provider_fixture()
        write_hostile_return_caller_fixture()
        install_enable_activate_plugin(app_home, HOSTILE_RETURN_PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, HOSTILE_RETURN_CALLER_PLUGIN_ID)
        invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
            capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        result = list_capability_invocation_traces(home=app_home)

    self.assertEqual(result.traces[0].invocation_state, "response_invalid")
    self.assertNotIn("HOSTILE", repr(result))
```

Add pagination and invalid-diagnostic tests:

```python
def test_trace_inspection_applies_after_sequence_and_limit(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
        install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
        first = invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={"n": 1},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )
        invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={"n": 2},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )
        invoke_capability_provider_with_trace(
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            capability_name=CAPABILITY_NAME,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload={"n": 3},
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        result = list_capability_invocation_traces(
            home=app_home,
            after_sequence=first.trace_event_sequence or 0,
            limit=1,
        )

    self.assertEqual(result.returned_count, 1)
    self.assertEqual(len(result.traces), 1)
    self.assertGreater(result.traces[0].sequence, first.trace_event_sequence or 0)
```

```python
def test_invalid_trace_payload_reports_bounded_diagnostic_without_raw_payload(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        with closing(connect_database(database_path(app_home))) as connection:
            invalid_event = SQLiteEventStore(connection).append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=CALLER_PLUGIN_ID,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload={
                    "schema_version": 1,
                    "raw_secret": "never-print-this",
                },
            )

        result = list_capability_invocation_traces(home=app_home)

    self.assertEqual(result.returned_count, 1)
    self.assertEqual(result.invalid_trace_count, 1)
    self.assertEqual(result.traces, ())
    self.assertEqual(result.invalid_traces[0].sequence, invalid_event.sequence)
    self.assertEqual(result.invalid_traces[0].event_id, invalid_event.id)
    self.assertIn("trace payload fields do not match schema", result.invalid_traces[0].error)
    self.assertNotIn("never-print-this", repr(result))
    self.assertNotIn("raw_secret", repr(result))
```

Add inert-read tests:

```python
def test_trace_inspection_does_not_append_events(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        before_event_types = event_types(app_home)

        list_capability_invocation_traces(home=app_home)

        self.assertEqual(event_types(app_home), before_event_types)
```

Update imports in `tests/test_capability_invocation_traces.py`:

```python
from branespace.app.services.capability_invocation_traces import (
    ...
    list_capability_invocation_traces,
)
```

Run the focused red test:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces.CapabilityInvocationTraceInspectionTests
```

- [ ] **Step 2: Add DTOs**

In `branespace/app/services/capability_invocation_traces/dtos.py`, add:

```python
from pathlib import Path


@dataclass(frozen=True)
class CapabilityInvocationTraceEntry:
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    schema_version: int
    invocation_id: str | None
    command_name: str
    command_origin: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    invocation_state: str
    invocation_reason: str
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    payload_persisted: bool
    response_data_persisted: bool


@dataclass(frozen=True)
class InvalidCapabilityInvocationTraceEntry:
    sequence: int
    event_id: str
    created_at: str
    error: str


@dataclass(frozen=True)
class CapabilityInvocationTraceListResult:
    app_home: Path
    database_error: str | None
    after_sequence: int
    limit: int
    returned_count: int
    invalid_trace_count: int
    traces: tuple[CapabilityInvocationTraceEntry, ...]
    invalid_traces: tuple[InvalidCapabilityInvocationTraceEntry, ...]
```

Do not add raw payload, response data, handler callable, module path, file path, traceback, or provider exception message fields.

- [ ] **Step 3: Implement the query module**

Create `branespace/app/services/capability_invocation_traces/queries.py`:

```python
from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import EventReadError, read_events_by_type_after
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.events import Event

from .dtos import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
)

DEFAULT_TRACE_LIMIT = 50
MAX_TRACE_LIMIT = 100
```

Add the public function:

```python
def list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = DEFAULT_TRACE_LIMIT,
) -> CapabilityInvocationTraceListResult:
    normalized_after_sequence = _validate_after_sequence(after_sequence)
    normalized_limit = _validate_limit(limit)
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return _empty_result(
            app_home=app_home,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            database_error="database does not exist.",
        )
    try:
        events = read_events_by_type_after(
            db_path,
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
        )
    except EventReadError as exc:
        return _empty_result(
            app_home=app_home,
            after_sequence=normalized_after_sequence,
            limit=normalized_limit,
            database_error=str(exc),
        )

    traces: list[CapabilityInvocationTraceEntry] = []
    invalid_traces: list[InvalidCapabilityInvocationTraceEntry] = []
    for event in events:
        try:
            traces.append(_trace_entry_from_event(event))
        except CapabilityInvocationTraceValidationError as exc:
            invalid_traces.append(
                InvalidCapabilityInvocationTraceEntry(
                    sequence=event.sequence,
                    event_id=event.id,
                    created_at=event.created_at,
                    error=str(exc),
                )
            )
    return CapabilityInvocationTraceListResult(
        app_home=app_home,
        database_error=None,
        after_sequence=normalized_after_sequence,
        limit=normalized_limit,
        returned_count=len(events),
        invalid_trace_count=len(invalid_traces),
        traces=tuple(traces),
        invalid_traces=tuple(invalid_traces),
    )
```

Add helpers:

```python
def _trace_entry_from_event(event: Event) -> CapabilityInvocationTraceEntry:
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise CapabilityInvocationTraceValidationError("trace event type did not match schema.")
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise CapabilityInvocationTraceValidationError("trace event source did not match schema.")
    payload = parse_capability_invocation_trace_payload(event.payload)
    return CapabilityInvocationTraceEntry(
        sequence=event.sequence,
        event_id=event.id,
        actor_id=event.actor_id,
        source=event.source,
        created_at=event.created_at,
        schema_version=payload["schema_version"],
        invocation_id=payload["invocation_id"],
        command_name=payload["command_name"],
        command_origin=payload["command_origin"],
        caller_plugin_id=payload["caller_plugin_id"],
        capability_name=payload["capability_name"],
        requested_provider_id=payload["requested_provider_id"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_capability_name=payload["selected_capability_name"],
        selected_risk_class=payload["selected_risk_class"],
        invocation_state=payload["invocation_state"],
        invocation_reason=payload["invocation_reason"],
        provider_error_type=payload["provider_error_type"],
        provider_error_reason=payload["provider_error_reason"],
        response_error=payload["response_error"],
        payload_persisted=payload["payload_persisted"],
        response_data_persisted=payload["response_data_persisted"],
    )


def _empty_result(
    *,
    app_home: Path,
    database_error: str | None,
    after_sequence: int,
    limit: int,
) -> CapabilityInvocationTraceListResult:
    return CapabilityInvocationTraceListResult(
        app_home=app_home,
        database_error=database_error,
        after_sequence=after_sequence,
        limit=limit,
        returned_count=0,
        invalid_trace_count=0,
        traces=(),
        invalid_traces=(),
    )


def _validate_after_sequence(after_sequence: int) -> int:
    if not isinstance(after_sequence, int) or after_sequence < 0:
        raise ValueError("after_sequence must be non-negative.")
    return after_sequence


def _validate_limit(limit: int) -> int:
    if not isinstance(limit, int) or limit < 1 or limit > MAX_TRACE_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_TRACE_LIMIT}.")
    return limit
```

The query module must not import:

- `branespace.app.services.capability_invocations.commands`;
- provider runtime loading modules;
- plugin lifecycle command modules;
- `SQLiteEventStore`;
- `connect_database`;
- `connect_existing_database`.

- [ ] **Step 4: Export query DTOs**

Update `branespace/app/services/capability_invocation_traces/__init__.py`:

```python
from branespace.app.services.capability_invocation_traces.queries import (
    list_capability_invocation_traces,
)
from branespace.app.services.capability_invocation_traces.dtos import (
    CapabilityInvocationTraceEntry,
    CapabilityInvocationTraceListResult,
    InvalidCapabilityInvocationTraceEntry,
    ...
)
```

Add these names to `__all__`.

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_invocation_traces
```

---

## Task 3: Add CLI Trace Inspection Command

**Files:**
- `branespace/app/cli/main.py`
- `tests/test_cli.py`

- [ ] **Step 1: Add CLI tests first**

Add tests to `tests/test_cli.py` near existing capability invocation tests:

```python
def test_capability_invocations_traces_lists_typed_trace_without_payload_data(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate(app_home, PROVIDER_PLUGIN_ID)
        install_enable_activate(app_home, CALLER_PLUGIN_ID)
        invoke_code, invoke_output = run_cli(
            [
                "capability-invocations",
                "invoke",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(PLUGIN_SOURCE_ROOT),
                "--caller-plugin-id",
                CALLER_PLUGIN_ID,
                "--capability-name",
                CAPABILITY_NAME,
                "--payload-json",
                "{\"message\":\"secret payload should not print\"}",
            ]
        )
        self.assertEqual(invoke_code, 0, invoke_output)

        code, output = run_cli(
            [
                "capability-invocations",
                "traces",
                "--home",
                str(app_home),
            ]
        )

    self.assertEqual(code, 0, output)
    self.assertIn("Capability invocation traces: 1", output)
    self.assertIn("database_error: none", output)
    self.assertIn(f"caller_plugin_id: {CALLER_PLUGIN_ID}", output)
    self.assertIn(f"capability: {CAPABILITY_NAME}", output)
    self.assertIn(f"selected_provider_id: {PROVIDER_ID}", output)
    self.assertIn("payload_persisted: no", output)
    self.assertIn("response_data_persisted: no", output)
    self.assertIn("invalid_traces: none", output)
    self.assertNotIn("secret payload should not print", output)
    self.assertNotIn("response_data_json", output)
```

Add missing-db and invalid-argument tests:

```python
def test_capability_invocations_traces_missing_database_exits_zero_without_creating_database(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"

        code, output = run_cli(
            [
                "capability-invocations",
                "traces",
                "--home",
                str(app_home),
            ]
        )

        self.assertEqual(code, 0, output)
        self.assertIn("Capability invocation traces: 0", output)
        self.assertIn("database_error: database does not exist.", output)
        self.assertFalse(database_path(app_home).exists())

def test_capability_invocations_traces_rejects_invalid_limit_and_plugin_source_root(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))

        code, output = run_cli(
            [
                "capability-invocations",
                "traces",
                "--home",
                str(app_home),
                "--limit",
                "0",
            ]
        )
        self.assertEqual(code, 1, output)
        self.assertIn("limit must be between 1 and 100", output)

        code, output = run_cli(
            [
                "capability-invocations",
                "traces",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(PLUGIN_SOURCE_ROOT),
            ]
        )
        self.assertEqual(code, 2, output)
        self.assertIn("unrecognized arguments: --plugin-source-root", output)
```

Add an invalid trace CLI diagnostic test:

```python
def test_capability_invocations_traces_prints_invalid_trace_without_raw_payload(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        with closing(connect_database(database_path(app_home))) as connection:
            SQLiteEventStore(connection).append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                actor_id=CALLER_PLUGIN_ID,
                source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                payload={"schema_version": 1, "raw_secret": "never-print-this"},
            )

        code, output = run_cli(
            [
                "capability-invocations",
                "traces",
                "--home",
                str(app_home),
            ]
        )

    self.assertEqual(code, 0, output)
    self.assertIn("Capability invocation traces: 0", output)
    self.assertIn("invalid_trace_count: 1", output)
    self.assertIn("invalid_traces:", output)
    self.assertIn("error: trace payload fields do not match schema.", output)
    self.assertNotIn("never-print-this", output)
    self.assertNotIn("raw_secret", output)
```

Run the focused red tests:

```bash
.venv/bin/python -m unittest tests.test_cli
```

- [ ] **Step 2: Add parser wiring**

In `branespace/app/cli/main.py`, import query/DTO types:

```python
from branespace.app.services.capability_invocation_traces import (
    CapabilityInvocationTraceListResult,
    ...
    list_capability_invocation_traces,
)
```

Add the subparser after `capability_invocations_invoke_parser`:

```python
capability_invocations_traces_parser = capability_invocation_subcommands.add_parser(
    "traces",
    help="Inspect durable capability invocation trace events.",
)
add_home_argument(capability_invocations_traces_parser)
capability_invocations_traces_parser.add_argument(
    "--after-sequence",
    type=int,
    default=0,
    help="Only include trace events after this ledger sequence.",
)
capability_invocations_traces_parser.add_argument(
    "--limit",
    type=int,
    default=50,
    help="Maximum number of trace events to inspect.",
)
capability_invocations_traces_parser.set_defaults(func=run_capability_invocations_traces)
```

Do not call `add_plugin_source_roots_argument` for this command.

- [ ] **Step 3: Add the CLI runner and printer**

Add:

```python
def run_capability_invocations_traces(args: argparse.Namespace) -> int:
    try:
        result = list_capability_invocation_traces(
            home=args.home,
            after_sequence=args.after_sequence,
            limit=args.limit,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_invocation_trace_list_result(result)
    return 0
```

Add:

```python
def print_capability_invocation_trace_list_result(
    result: CapabilityInvocationTraceListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability invocation traces: {len(result.traces)}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"limit: {result.limit}")
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_trace_count: {result.invalid_trace_count}")
    if result.traces:
        print("traces:")
        for trace in result.traces:
            print(f"  - sequence: {trace.sequence}")
            print(f"    event_id: {trace.event_id}")
            print(f"    actor_id: {trace.actor_id or 'none'}")
            print(f"    source: {trace.source}")
            print(f"    created_at: {trace.created_at}")
            print(f"    schema_version: {trace.schema_version}")
            print(f"    invocation_id: {trace.invocation_id or 'none'}")
            print(f"    command_name: {trace.command_name}")
            print(f"    command_origin: {trace.command_origin}")
            print(f"    caller_plugin_id: {trace.caller_plugin_id}")
            print(f"    capability: {trace.capability_name}")
            print(f"    requested_provider_id: {trace.requested_provider_id or 'none'}")
            print(f"    selected_provider_id: {trace.selected_provider_id or 'none'}")
            print(
                "    selected_provider_plugin_id: "
                f"{trace.selected_provider_plugin_id or 'none'}"
            )
            print(f"    selected_capability: {trace.selected_capability_name or 'none'}")
            print(f"    selected_risk_class: {trace.selected_risk_class or 'none'}")
            print(f"    invocation_state: {trace.invocation_state}")
            print(f"    invocation_reason: {trace.invocation_reason}")
            print(f"    provider_error_type: {trace.provider_error_type or 'none'}")
            print(f"    provider_error_reason: {trace.provider_error_reason or 'none'}")
            print(f"    response_error: {trace.response_error or 'none'}")
            print(f"    payload_persisted: {yes_no(trace.payload_persisted)}")
            print(f"    response_data_persisted: {yes_no(trace.response_data_persisted)}")
    else:
        print("traces: none")
    if result.invalid_traces:
        print("invalid_traces:")
        for invalid_trace in result.invalid_traces:
            print(f"  - sequence: {invalid_trace.sequence}")
            print(f"    event_id: {invalid_trace.event_id}")
            print(f"    created_at: {invalid_trace.created_at}")
            print(f"    error: {invalid_trace.error}")
    else:
        print("invalid_traces: none")
```

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

---

## Task 4: Tighten Architecture Guards

**Files:**
- `tests/test_architecture.py`

- [ ] **Step 1: Extend trace storage import confinement test**

Update `test_capability_invocation_traces_confine_storage_and_mutation_imports` so:

- `commands.py` may import:
  - `branespace.data_layer.sqlite.database.manager`
  - `branespace.data_layer.sqlite.events.store`
- `queries.py` may import:
  - `branespace.data_layer.sqlite.database.manager`
  - `branespace.data_layer.sqlite.events.store`
- no other file in `branespace/app/services/capability_invocation_traces` may import `branespace.data_layer`.

Add explicit query-side forbidden symbol checks:

```python
query_forbidden_symbols = {
    "SQLiteEventStore",
    "connect_database",
    "connect_existing_database",
    "initialize_database",
    "invoke_capability_provider",
    "invoke_capability_provider_with_trace",
    "load_plugin_runtime",
    "load_plugin_runtime_providers",
    "deliver_app_lifecycle_signal",
}
```

Fail if `queries.py` references any of those symbols. This prevents the read boundary from silently becoming an invocation/runtime/mutation path.

- [ ] **Step 2: Keep public output guard covering the expanded DTO file**

Confirm `test_capability_invocation_public_outputs_do_not_expose_handler_callables` still includes:

```python
PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces" / "dtos.py"
```

If the test only checks callables, add forbidden output-token coverage for:

```python
forbidden_public_output_tokens = {
    "payload_json",
    "response_data_json",
    "handler",
    "module_name",
    "source_path",
    "traceback",
}
```

Apply that check to trace DTOs and `branespace/app/cli/main.py`.

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

---

## Task 5: Verification And Commit

**Files:**
- All files changed in Tasks 1-4.

- [ ] **Step 1: Run focused tests**

```bash
.venv/bin/python -m unittest \
  tests.test_events \
  tests.test_capability_invocation_traces \
  tests.test_cli \
  tests.test_architecture
```

- [ ] **Step 2: Run full verification**

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

- [ ] **Step 3: Inspect the final diff**

```bash
git diff --stat
git diff -- docs/adr/ADR-036-capability-invocation-trace-inspection-boundary.md
git diff -- branespace/kernel/domain/capability_invocation_traces.py
git diff -- branespace/data_layer/sqlite/events/store.py
git diff -- branespace/app/services/capability_invocation_traces
git diff -- branespace/app/cli/main.py
git diff -- tests/test_events.py
git diff -- tests/test_capability_invocation_traces.py
git diff -- tests/test_cli.py
git diff -- tests/test_architecture.py
```

Review specifically for:

- no HTTP route additions;
- no migrations;
- no provider invocation imports in `queries.py`;
- no runtime loading imports in `queries.py`;
- no event append APIs in `queries.py`;
- no raw payload/response fields in trace inspection DTOs;
- missing database path does not call `ensure_home` or initialize SQLite.

- [ ] **Step 4: Commit implementation**

```bash
git status --short
git add -A
git commit -m "Add capability invocation trace inspection"
```

---

## Completion Criteria

- `branespace capability-invocations traces` exists and is read-only.
- Missing or unreadable database returns a successful inspection diagnostic and does not create files.
- Trace inspection reads only `kernel.capability.invocation.traced` rows through a bounded data-layer helper.
- Valid trace rows return typed metadata-only DTOs.
- Invalid trace rows return bounded diagnostics without raw payload exposure.
- CLI output does not expose raw caller payloads, provider response data, handler callables, module names, source paths, tracebacks, or provider exception messages.
- Trace query does not invoke providers, route capabilities, load plugin runtime modules, deliver lifecycle signals, append events, mutate plugin lifecycle, mutate grants, create jobs/runs/moves, add migrations, or add HTTP routes.
- Focused and full verification commands pass.
