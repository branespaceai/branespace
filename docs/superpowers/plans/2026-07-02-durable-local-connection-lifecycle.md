# Durable Local Connection Lifecycle Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-075 by adding metadata-only durable local connection instances, defaults, lifecycle events, projections, app-service commands, and CLI inspection/mutation.

**Architecture:** Connection types remain source-only plugin declarations. Connection instances become host-managed local metadata backed by canonical lifecycle events plus compact SQLite projections. This plan deliberately does not add real vault backends, runtime secret reads, HTTP mutation, Web Shell onboarding, provider SDK calls, or provider runtime behavior.

**Tech Stack:** Python 3.14, dataclasses, StrEnum, SQLite, unittest, existing event store and command policy patterns, ruff.

---

## Scope

This plan implements only ADR-075:

```text
connection domain contract
secret_refs compact map support in durable-value guards
connection lifecycle service
SQLite connection projections
trusted CLI/app-service connection commands
connection list/inspect/default reads
architecture guards
```

This plan does not implement:

```text
real secret value write/read/delete
os/env/dotenv backends
runtime context.get_secret
connection.secret.read capability
HTTP mutation
Web Shell onboarding
provider SDK calls
provider runtime handlers
provider/model scoped grants
connection branes
```

## File Structure

Create:

- `branespace/kernel/domain/connections.py`
  Owns connection event constants, lifecycle states, records, origin, ids, compact secret-ref maps, payload builders, and payload parsing.

- `branespace/kernel/ports/connections.py`
  Defines the current-state projection store protocol used by the kernel service.

- `branespace/kernel/services/connections/__init__.py`
  Exports the connection lifecycle service.

- `branespace/kernel/services/connections/service.py`
  Owns lifecycle transition rules and appends canonical events while updating projections in a transaction.

- `branespace/data_layer/sqlite/connections/__init__.py`
  Package marker for the SQLite connection projection adapter.

- `branespace/data_layer/sqlite/connections/store.py`
  SQLite projection store for `connections` and `connection_defaults`.

- `branespace/data_layer/sqlite/migrations/0006_connections.sql`
  Adds connection projection tables.

- `branespace/app/services/connections/__init__.py`
  Exports app-service connection commands and query DTOs.

- `branespace/app/services/connections/dtos.py`
  Transport-neutral DTOs for connection command/query results.

- `branespace/app/services/connections/contract_resolution.py`
  Resolves activated connection type declarations and validates connection settings against the accepted closed schema subset.

- `branespace/app/services/connections/commands.py`
  Trusted local command composition for create/update/disable/delete/default-set.

- `branespace/app/services/connections/queries.py`
  Transport-neutral list/inspect/default read composition.

- `tests/test_connections_domain.py`
  Domain and durable secret-ref map tests.

- `tests/test_connection_lifecycle_service.py`
  Kernel lifecycle service tests with fakes.

- `tests/test_connections_sqlite.py`
  SQLite migration/store integration tests.

- `tests/test_connection_commands.py`
  App-service command/query tests through real temp homes and source plugins.

Modify:

- `branespace/kernel/domain/secrets.py`
  Teach durable-value guards that a field named `secret_refs` is a compact secret-ref map whose values must parse as `SecretRef`.

- `branespace/app/cli/main.py`
  Add `branespace connections` command group.

- `tests/test_cli.py`
  Add CLI smoke tests for connection create/list/inspect/default-set and invalid JSON.

- `tests/test_architecture.py`
  Add guards for no HTTP mutation, no provider SDK imports, no runtime plugin loader imports, no concrete vault imports, and no source-catalog plugin imports in the connection lifecycle path.

---

### Task 1: Connection Domain And Compact `secret_refs` Guard

**Files:**
- Create: `branespace/kernel/domain/connections.py`
- Modify: `branespace/kernel/domain/secrets.py`
- Create: `tests/test_connections_domain.py`

- [ ] **Step 1: Write failing domain tests**

Create `tests/test_connections_domain.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
    connection_created_payload,
    connection_default_set_payload,
    connection_deleted_payload,
    connection_disabled_payload,
    parse_connection_created_payload,
    parse_connection_default_set_payload,
    parse_connection_deleted_payload,
    parse_connection_disabled_payload,
    validate_connection_id,
    validate_secret_ref_map,
)
from branespace.kernel.domain.events import Event
from branespace.kernel.domain.secrets import SecretValueValidationError, validate_no_raw_secret_values


class ConnectionDomainTests(unittest.TestCase):
    def test_connection_event_constants_are_stable(self) -> None:
        self.assertEqual(CONNECTION_EVENT_SOURCE, "kernel.connections")
        self.assertEqual(CONNECTION_CREATED_EVENT_TYPE, "kernel.connection.created")
        self.assertEqual(CONNECTION_UPDATED_EVENT_TYPE, "kernel.connection.updated")
        self.assertEqual(CONNECTION_DISABLED_EVENT_TYPE, "kernel.connection.disabled")
        self.assertEqual(CONNECTION_DELETED_EVENT_TYPE, "kernel.connection.deleted")
        self.assertEqual(CONNECTION_DEFAULT_SET_EVENT_TYPE, "kernel.connection.default_set")

    def test_connection_id_requires_host_generated_shape(self) -> None:
        value = validate_connection_id("conn_0123456789abcdef0123456789abcdef")

        self.assertEqual(value, "conn_0123456789abcdef0123456789abcdef")
        for invalid in (
            "",
            " conn_0123456789abcdef0123456789abcdef",
            "connection_0123456789abcdef0123456789abcdef",
            "conn_0123456789abcdef0123456789abcdeg",
            "conn_0123",
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ConnectionValidationError):
                validate_connection_id(invalid)

    def test_origin_is_bounded(self) -> None:
        origin = ConnectionOrigin(surface="cli", authority="trusted_local_command")

        self.assertEqual(origin.to_payload(), {"surface": "cli", "authority": "trusted_local_command"})
        for payload in (
            {"surface": "browser", "authority": "trusted_local_command"},
            {"surface": "cli", "authority": "plugin"},
            {"surface": "cli", "authority": "trusted_local_command", "token": "secret"},
            {"surface": "cli", "authority": "trusted_local_command", "command_id": " padded "},
        ):
            with self.subTest(payload=payload), self.assertRaises(ConnectionValidationError):
                ConnectionOrigin.from_payload(payload)

    def test_secret_ref_map_accepts_compact_refs_and_rejects_missing_unknown_or_invalid_refs(
        self,
    ) -> None:
        refs = validate_secret_ref_map(
            {"api_key": "os:openai.personal"},
            required_names=frozenset({"api_key"}),
            allowed_names=frozenset({"api_key"}),
        )

        self.assertEqual(refs, {"api_key": "os:openai.personal"})
        invalid_cases = (
            ({}, "missing required secret ref: api_key"),
            ({"api_key": "not-a-ref"}, "secret ref must use"),
            ({"api_key": "os:openai", "extra": "os:extra"}, "unknown secret ref requirement"),
            ({" api_key": "os:openai"}, "secret ref requirement name must not be empty or padded"),
        )
        for value, message in invalid_cases:
            with self.subTest(value=value), self.assertRaisesRegex(ConnectionValidationError, message):
                validate_secret_ref_map(
                    value,
                    required_names=frozenset({"api_key"}),
                    allowed_names=frozenset({"api_key"}),
                )

    def test_compact_secret_refs_map_is_allowed_in_durable_payloads(self) -> None:
        validate_no_raw_secret_values({"secret_refs": {"api_key": "os:openai.personal"}})

        with self.assertRaises(SecretValueValidationError):
            validate_no_raw_secret_values({"secret_refs": {"api_key": "sk-raw-value"}})

    def test_connection_created_payload_round_trips_and_is_event_safe(self) -> None:
        payload = connection_created_payload(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI personal",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "a" * 64,
            settings={"organization_id": "org_123"},
            secret_refs={"api_key": "os:openai.personal"},
            origin=ConnectionOrigin(surface="cli", authority="trusted_local_command"),
        )
        parsed = parse_connection_created_payload(payload)

        self.assertEqual(parsed["connection_id"], "conn_0123456789abcdef0123456789abcdef")
        self.assertEqual(parsed["secret_refs"], {"api_key": "os:openai.personal"})
        Event(
            sequence=1,
            id="event",
            event_type=CONNECTION_CREATED_EVENT_TYPE,
            actor_id="user",
            source=CONNECTION_EVENT_SOURCE,
            payload=payload,
            created_at="2026-07-02T00:00:00.000Z",
        )

    def test_lifecycle_payloads_round_trip(self) -> None:
        origin = ConnectionOrigin(surface="cli", authority="trusted_local_command")

        self.assertEqual(
            parse_connection_disabled_payload(
                connection_disabled_payload(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_id"],
            "conn_0123456789abcdef0123456789abcdef",
        )
        self.assertEqual(
            parse_connection_deleted_payload(
                connection_deleted_payload(
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_id"],
            "conn_0123456789abcdef0123456789abcdef",
        )
        self.assertEqual(
            parse_connection_default_set_payload(
                connection_default_set_payload(
                    connection_type_id="ai.branespace.provider.openai.connection.account",
                    connection_id="conn_0123456789abcdef0123456789abcdef",
                    origin=origin,
                )
            )["connection_type_id"],
            "ai.branespace.provider.openai.connection.account",
        )

    def test_connection_record_validates_deleted_metadata(self) -> None:
        record = ConnectionRecord(
            connection_id="conn_0123456789abcdef0123456789abcdef",
            display_name="OpenAI personal",
            connection_type_id="ai.branespace.provider.openai.connection.account",
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest="sha256:" + "a" * 64,
            status=ConnectionStatus.ACTIVE,
            settings={},
            secret_refs={"api_key": "os:openai.personal"},
            created_at="2026-07-02T00:00:00.000Z",
            updated_at="2026-07-02T00:00:00.000Z",
        )

        self.assertEqual(record.status, ConnectionStatus.ACTIVE)
        with self.assertRaises(ConnectionValidationError):
            ConnectionRecord(
                connection_id="conn_0123456789abcdef0123456789abcdef",
                display_name="OpenAI personal",
                connection_type_id="ai.branespace.provider.openai.connection.account",
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest="sha256:" + "a" * 64,
                status=ConnectionStatus.DELETED,
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                created_at="2026-07-02T00:00:00.000Z",
                updated_at="2026-07-02T00:00:00.000Z",
                deleted_at=None,
            )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_connections_domain -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.kernel.domain.connections'`.

- [ ] **Step 3: Implement domain values and compact `secret_refs` guard**

Create `branespace/kernel/domain/connections.py` with these public symbols:

```python
CONNECTION_EVENT_SOURCE = "kernel.connections"
CONNECTION_CREATED_EVENT_TYPE = "kernel.connection.created"
CONNECTION_UPDATED_EVENT_TYPE = "kernel.connection.updated"
CONNECTION_DISABLED_EVENT_TYPE = "kernel.connection.disabled"
CONNECTION_DELETED_EVENT_TYPE = "kernel.connection.deleted"
CONNECTION_DEFAULT_SET_EVENT_TYPE = "kernel.connection.default_set"

class ConnectionStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"
    DELETED = "deleted"

class ConnectionValidationError(ValueError): ...

@dataclass(frozen=True)
class ConnectionOrigin:
    surface: str
    authority: str
    command_id: str | None = None

    @classmethod
    def from_payload(cls, value: Any) -> ConnectionOrigin: ...
    def to_payload(self) -> dict[str, str]: ...

@dataclass(frozen=True)
class ConnectionRecord:
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: ConnectionStatus
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None = None
    deleted_at: str | None = None

@dataclass(frozen=True)
class ConnectionDefaultRecord:
    connection_type_id: str
    connection_id: str
    set_at: str
```

Implement:

```python
def validate_connection_id(value: Any) -> str:
    # Require conn_ plus 32 lowercase hex chars.

def new_connection_id() -> str:
    return "conn_" + uuid.uuid4().hex

def validate_connection_type_id(value: Any) -> str:
    # Reuse lowercase dotted identifier shape from plugin domain.

def validate_connection_type_digest(value: Any) -> str:
    # Require sha256: plus 64 lowercase hex chars.

def validate_secret_ref_map(
    value: Any,
    *,
    required_names: frozenset[str] = frozenset(),
    allowed_names: frozenset[str] | None = None,
) -> Mapping[str, str]:
    # Require a JSON object map requirement_name -> compact SecretRef string.
    # Parse each value with SecretRef.parse.
    # Reject missing required names and unknown names.

def connection_created_payload(...) -> Mapping[str, Any]: ...
def connection_updated_payload(...) -> Mapping[str, Any]: ...
def connection_disabled_payload(...) -> Mapping[str, Any]: ...
def connection_deleted_payload(...) -> Mapping[str, Any]: ...
def connection_default_set_payload(...) -> Mapping[str, Any]: ...

def parse_connection_created_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]: ...
def parse_connection_updated_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]: ...
def parse_connection_disabled_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]: ...
def parse_connection_deleted_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]: ...
def parse_connection_default_set_payload(payload: Mapping[str, Any]) -> Mapping[str, Any]: ...
```

Modify `branespace/kernel/domain/secrets.py` inside `validate_no_raw_secret_values` so durable payloads may contain compact direct refs only under a `secret_refs` map:

```python
if isinstance(value, Mapping):
    for nested_key, nested_value in value.items():
        if str(nested_key) == "secret_refs":
            require_secret_ref_mapping(nested_value)
            continue
        if is_secret_key(str(nested_key)):
            require_secret_ref_value(nested_value)
            continue
        validate_no_raw_secret_values(nested_value)
    return
```

Add the helper in `secrets.py`:

```python
def require_secret_ref_mapping(value: Any) -> None:
    if not isinstance(value, Mapping):
        raise SecretValueValidationError("secret_refs must be an object of secret refs.")
    for nested_key, nested_value in value.items():
        if not isinstance(nested_key, str) or nested_key != nested_key.strip() or not nested_key:
            raise SecretValueValidationError("secret_refs keys must be non-empty strings.")
        try:
            SecretRef.parse(nested_value)
        except SecretRefValidationError as exc:
            raise SecretValueValidationError(
                "secret_refs values must reference secrets, not store raw values."
            ) from exc
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connections_domain tests.test_secrets -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add branespace/kernel/domain/connections.py branespace/kernel/domain/secrets.py tests/test_connections_domain.py tests/test_secrets.py
git commit -m "Add connection lifecycle domain contract"
```

### Task 2: Kernel Connection Lifecycle Service

**Files:**
- Create: `branespace/kernel/ports/connections.py`
- Create: `branespace/kernel/services/connections/__init__.py`
- Create: `branespace/kernel/services/connections/service.py`
- Create: `tests/test_connection_lifecycle_service.py`

- [ ] **Step 1: Write failing service tests**

Create `tests/test_connection_lifecycle_service.py`:

```python
from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from branespace.kernel.domain.connections import (
    CONNECTION_CREATED_EVENT_TYPE,
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_DELETED_EVENT_TYPE,
    CONNECTION_DISABLED_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    CONNECTION_UPDATED_EVENT_TYPE,
    ConnectionDefaultRecord,
    ConnectionOrigin,
    ConnectionRecord,
    ConnectionStatus,
    ConnectionValidationError,
)
from branespace.kernel.services.connections.service import ConnectionLifecycleService


class ConnectionLifecycleServiceTests(unittest.TestCase):
    def test_create_persists_projection_and_appends_created_event(self) -> None:
        store = FakeConnectionStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=transactions,
        )

        record = service.create(
            connection_id=CONNECTION_ID,
            display_name="OpenAI personal",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest=DIGEST,
            settings={"organization_id": "org_123"},
            secret_refs={"api_key": "os:openai.personal"},
            origin=ORIGIN,
            actor_id="user",
        )

        self.assertEqual(record.connection_id, CONNECTION_ID)
        self.assertIs(record.status, ConnectionStatus.ACTIVE)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(store.records[CONNECTION_ID], record)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(events.appended[0]["source"], CONNECTION_EVENT_SOURCE)
        self.assertEqual(events.appended[0]["payload"]["connection_id"], CONNECTION_ID)
        self.assertEqual(events.appended[0]["payload"]["secret_refs"], {"api_key": "os:openai.personal"})

    def test_update_replaces_settings_and_refs_and_rejects_deleted(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=FakeTransactionManager(),
        )

        updated = service.update(
            connection_id=CONNECTION_ID,
            display_name="OpenAI team",
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            declaring_plugin_id="ai.branespace.provider.openai",
            connection_type_digest=DIGEST,
            settings={"base_url": "https://api.openai.com/v1"},
            secret_refs={"api_key": "os:openai.team"},
            origin=ORIGIN,
            actor_id="user",
        )
        store.records[CONNECTION_ID] = deleted_record(updated)

        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertEqual(updated.settings, {"base_url": "https://api.openai.com/v1"})
        self.assertEqual(events.appended[-1]["event_type"], CONNECTION_UPDATED_EVENT_TYPE)
        with self.assertRaisesRegex(ConnectionValidationError, "connection is deleted"):
            service.update(
                connection_id=CONNECTION_ID,
                display_name="OpenAI deleted",
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                declaring_plugin_id="ai.branespace.provider.openai",
                connection_type_digest=DIGEST,
                settings={},
                secret_refs={"api_key": "os:openai.deleted"},
                origin=ORIGIN,
                actor_id="user",
            )

    def test_disable_and_delete_are_noop_when_already_in_target_terminal_state(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=FakeTransactionManager(),
        )

        first_disable = service.disable(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")
        second_disable = service.disable(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")
        first_delete = service.delete(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")
        second_delete = service.delete(connection_id=CONNECTION_ID, origin=ORIGIN, actor_id="user")

        self.assertFalse(first_disable.already_disabled)
        self.assertTrue(second_disable.already_disabled)
        self.assertFalse(first_delete.already_deleted)
        self.assertTrue(second_delete.already_deleted)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [CONNECTION_DISABLED_EVENT_TYPE, CONNECTION_DELETED_EVENT_TYPE],
        )

    def test_set_global_default_requires_active_matching_connection(self) -> None:
        store = FakeConnectionStore.with_active_openai()
        events = FakeEventAppender()
        service = ConnectionLifecycleService(
            connections=store,
            events=events,
            transactions=FakeTransactionManager(),
        )

        default = service.set_global_default(
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            connection_id=CONNECTION_ID,
            origin=ORIGIN,
            actor_id="user",
        )

        self.assertEqual(default.connection_id, CONNECTION_ID)
        self.assertEqual(events.appended[-1]["event_type"], CONNECTION_DEFAULT_SET_EVENT_TYPE)
        with self.assertRaisesRegex(ConnectionValidationError, "connection type mismatch"):
            service.set_global_default(
                connection_type_id="ai.branespace.provider.ollama.connection.runtime",
                connection_id=CONNECTION_ID,
                origin=ORIGIN,
                actor_id="user",
            )


CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
DIGEST = "sha256:" + "a" * 64
ORIGIN = ConnectionOrigin(surface="cli", authority="trusted_local_command")


def active_record() -> ConnectionRecord:
    return ConnectionRecord(
        connection_id=CONNECTION_ID,
        display_name="OpenAI personal",
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        declaring_plugin_id="ai.branespace.provider.openai",
        connection_type_digest=DIGEST,
        status=ConnectionStatus.ACTIVE,
        settings={},
        secret_refs={"api_key": "os:openai.personal"},
        created_at="2026-07-02T00:00:00.000Z",
        updated_at="2026-07-02T00:00:00.000Z",
    )


def deleted_record(record: ConnectionRecord) -> ConnectionRecord:
    return ConnectionRecord(
        connection_id=record.connection_id,
        display_name=record.display_name,
        connection_type_id=record.connection_type_id,
        declaring_plugin_id=record.declaring_plugin_id,
        connection_type_digest=record.connection_type_digest,
        status=ConnectionStatus.DELETED,
        settings=record.settings,
        secret_refs=record.secret_refs,
        created_at=record.created_at,
        updated_at="2026-07-02T00:00:02.000Z",
        deleted_at="2026-07-02T00:00:02.000Z",
    )


class FakeConnectionStore:
    def __init__(self) -> None:
        self.records: dict[str, ConnectionRecord] = {}
        self.defaults: dict[str, ConnectionDefaultRecord] = {}
        self.clock = (
            "2026-07-02T00:00:00.000Z",
            "2026-07-02T00:00:01.000Z",
            "2026-07-02T00:00:02.000Z",
            "2026-07-02T00:00:03.000Z",
        )
        self.clock_index = 0

    @classmethod
    def with_active_openai(cls) -> FakeConnectionStore:
        store = cls()
        store.records[CONNECTION_ID] = active_record()
        return store

    def create(self, **kwargs: Any) -> ConnectionRecord:
        record = ConnectionRecord(
            status=ConnectionStatus.ACTIVE,
            created_at=self.next_timestamp(),
            updated_at=self.clock[self.clock_index - 1],
            **kwargs,
        )
        self.records[record.connection_id] = record
        return record

    def update(self, **kwargs: Any) -> ConnectionRecord:
        existing = self.records[kwargs["connection_id"]]
        record = ConnectionRecord(
            status=existing.status,
            created_at=existing.created_at,
            updated_at=self.next_timestamp(),
            disabled_at=existing.disabled_at,
            deleted_at=existing.deleted_at,
            **kwargs,
        )
        self.records[record.connection_id] = record
        return record

    def mark_disabled(self, *, connection_id: str) -> ConnectionRecord:
        existing = self.records[connection_id]
        record = ConnectionRecord(
            connection_id=existing.connection_id,
            display_name=existing.display_name,
            connection_type_id=existing.connection_type_id,
            declaring_plugin_id=existing.declaring_plugin_id,
            connection_type_digest=existing.connection_type_digest,
            status=ConnectionStatus.DISABLED,
            settings=existing.settings,
            secret_refs=existing.secret_refs,
            created_at=existing.created_at,
            updated_at=self.next_timestamp(),
            disabled_at=self.clock[self.clock_index - 1],
            deleted_at=None,
        )
        self.records[connection_id] = record
        return record

    def mark_deleted(self, *, connection_id: str) -> ConnectionRecord:
        existing = self.records[connection_id]
        timestamp = self.next_timestamp()
        record = ConnectionRecord(
            connection_id=existing.connection_id,
            display_name=existing.display_name,
            connection_type_id=existing.connection_type_id,
            declaring_plugin_id=existing.declaring_plugin_id,
            connection_type_digest=existing.connection_type_digest,
            status=ConnectionStatus.DELETED,
            settings=existing.settings,
            secret_refs=existing.secret_refs,
            created_at=existing.created_at,
            updated_at=timestamp,
            disabled_at=existing.disabled_at,
            deleted_at=timestamp,
        )
        self.records[connection_id] = record
        return record

    def get(self, connection_id: str) -> ConnectionRecord | None:
        return self.records.get(connection_id)

    def list_records(self) -> tuple[ConnectionRecord, ...]:
        return tuple(sorted(self.records.values(), key=lambda record: record.connection_id))

    def set_global_default(self, *, connection_type_id: str, connection_id: str) -> ConnectionDefaultRecord:
        record = ConnectionDefaultRecord(
            connection_type_id=connection_type_id,
            connection_id=connection_id,
            set_at=self.next_timestamp(),
        )
        self.defaults[connection_type_id] = record
        return record

    def get_global_default(self, connection_type_id: str) -> ConnectionDefaultRecord | None:
        return self.defaults.get(connection_type_id)

    def next_timestamp(self) -> str:
        value = self.clock[self.clock_index]
        self.clock_index += 1
        return value


class FakeEventAppender:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    def append(self, **kwargs: Any) -> object:
        self.appended.append(kwargs)
        return object()


class FakeTransactionManager:
    def __init__(self) -> None:
        self.calls: list[str] = []

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.calls.append("begin")
        try:
            yield
        except Exception:
            self.calls.append("rollback")
            raise
        self.calls.append("commit")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_lifecycle_service -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.kernel.services.connections'`.

- [ ] **Step 3: Implement port and service**

Create `branespace/kernel/ports/connections.py`:

```python
from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from branespace.kernel.domain.connections import ConnectionDefaultRecord, ConnectionRecord


class ConnectionStore(Protocol):
    def create(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord: ...

    def update(
        self,
        *,
        connection_id: str,
        display_name: str,
        connection_type_id: str,
        declaring_plugin_id: str,
        connection_type_digest: str,
        settings: Mapping[str, Any],
        secret_refs: Mapping[str, str],
    ) -> ConnectionRecord: ...

    def mark_disabled(self, *, connection_id: str) -> ConnectionRecord: ...
    def mark_deleted(self, *, connection_id: str) -> ConnectionRecord: ...
    def get(self, connection_id: str) -> ConnectionRecord | None: ...
    def list_records(self) -> tuple[ConnectionRecord, ...]: ...
    def set_global_default(self, *, connection_type_id: str, connection_id: str) -> ConnectionDefaultRecord: ...
    def get_global_default(self, connection_type_id: str) -> ConnectionDefaultRecord | None: ...
```

Create `branespace/kernel/services/connections/service.py` with result dataclasses:

```python
@dataclass(frozen=True)
class ConnectionDisableResult:
    record: ConnectionRecord | None
    connection_found: bool
    already_disabled: bool
    already_deleted: bool

@dataclass(frozen=True)
class ConnectionDeleteResult:
    record: ConnectionRecord | None
    connection_found: bool
    already_deleted: bool
```

Implement `ConnectionLifecycleService` methods:

```python
create(...)
update(...)
disable(...)
delete(...)
set_global_default(...)
```

Rules:

- Validate all domain values before starting a transaction when possible.
- `create` rejects duplicate connection ids if `store.get(connection_id)` returns a record.
- `update` rejects missing and deleted records.
- `disable` returns no-op for missing, disabled, and deleted records; only active records append `kernel.connection.disabled`.
- `delete` returns no-op for missing and deleted records; active/disabled records append `kernel.connection.deleted`.
- `set_global_default` requires an existing active record with matching connection type.
- Append lifecycle events with source `kernel.connections`.

Create `branespace/kernel/services/connections/__init__.py` exporting:

```python
from .service import ConnectionDeleteResult, ConnectionDisableResult, ConnectionLifecycleService

__all__ = [
    "ConnectionDeleteResult",
    "ConnectionDisableResult",
    "ConnectionLifecycleService",
]
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_lifecycle_service -v
```

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add branespace/kernel/ports/connections.py branespace/kernel/services/connections tests/test_connection_lifecycle_service.py
git commit -m "Add connection lifecycle service"
```

### Task 3: SQLite Connection Projection Store

**Files:**
- Create: `branespace/data_layer/sqlite/connections/__init__.py`
- Create: `branespace/data_layer/sqlite/connections/store.py`
- Create: `branespace/data_layer/sqlite/migrations/0006_connections.sql`
- Create: `tests/test_connections_sqlite.py`

- [ ] **Step 1: Write failing SQLite tests**

Create `tests/test_connections_sqlite.py`:

```python
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.connections.store import (
    SQLiteConnectionStore,
    read_connection_records,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
    load_migrations,
)
from branespace.kernel.domain.connections import ConnectionStatus


class ConnectionSQLiteTests(unittest.TestCase):
    def test_migration_creates_connection_tables(self) -> None:
        migrations = load_migrations()

        self.assertEqual(migrations[-1].version, "0006")
        self.assertEqual(migrations[-1].name, "connections")

    def test_connection_round_trip_and_default_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteConnectionStore(connection)
                record = store.create(
                    connection_id=CONNECTION_ID,
                    display_name="OpenAI personal",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={"organization_id": "org_123"},
                    secret_refs={"api_key": "os:openai.personal"},
                )
                default = store.set_global_default(
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    connection_id=CONNECTION_ID,
                )
                listed = store.list_records()
                read_back = read_connection_records(database_path(app_home))

        self.assertEqual(record.connection_id, CONNECTION_ID)
        self.assertEqual(record.settings, {"organization_id": "org_123"})
        self.assertEqual(record.secret_refs, {"api_key": "os:openai.personal"})
        self.assertEqual(default.connection_id, CONNECTION_ID)
        self.assertEqual(listed, read_back)

    def test_update_disable_and_delete_keep_tombstone_inspectable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLiteConnectionStore(connection)
                store.create(
                    connection_id=CONNECTION_ID,
                    display_name="OpenAI personal",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                )
                updated = store.update(
                    connection_id=CONNECTION_ID,
                    display_name="OpenAI team",
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    declaring_plugin_id="ai.branespace.provider.openai",
                    connection_type_digest=DIGEST,
                    settings={"base_url": "https://api.openai.com/v1"},
                    secret_refs={"api_key": "os:openai.team"},
                )
                disabled = store.mark_disabled(connection_id=CONNECTION_ID)
                deleted = store.mark_deleted(connection_id=CONNECTION_ID)

        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertIs(disabled.status, ConnectionStatus.DISABLED)
        self.assertIsNotNone(disabled.disabled_at)
        self.assertIs(deleted.status, ConnectionStatus.DELETED)
        self.assertIsNotNone(deleted.deleted_at)

    def test_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                invalid_rows = (
                    ("bad id", "bad", "OpenAI", OPENAI_CONNECTION_TYPE_ID, "ai.branespace.provider.openai", DIGEST, "active", "{}", "{}"),
                    ("padded display", CONNECTION_ID, " OpenAI ", OPENAI_CONNECTION_TYPE_ID, "ai.branespace.provider.openai", DIGEST, "active", "{}", "{}"),
                    ("bad status", CONNECTION_ID, "OpenAI", OPENAI_CONNECTION_TYPE_ID, "ai.branespace.provider.openai", DIGEST, "unknown", "{}", "{}"),
                    ("bad settings json", CONNECTION_ID, "OpenAI", OPENAI_CONNECTION_TYPE_ID, "ai.branespace.provider.openai", DIGEST, "active", "[]", "{}"),
                    ("bad refs json", CONNECTION_ID, "OpenAI", OPENAI_CONNECTION_TYPE_ID, "ai.branespace.provider.openai", DIGEST, "active", "{}", "[]"),
                )
                for case in invalid_rows:
                    description, *values = case
                    with self.subTest(description=description), self.assertRaises(sqlite3.IntegrityError):
                        connection.execute(
                            """
                            INSERT INTO connections (
                                connection_id,
                                display_name,
                                connection_type_id,
                                declaring_plugin_id,
                                connection_type_digest,
                                status,
                                settings_json,
                                secret_refs_json
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            values,
                        )


CONNECTION_ID = "conn_0123456789abcdef0123456789abcdef"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"
DIGEST = "sha256:" + "a" * 64


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_connections_sqlite -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.data_layer.sqlite.connections'`.

- [ ] **Step 3: Add migration and store**

Create `branespace/data_layer/sqlite/migrations/0006_connections.sql`:

```sql
CREATE TABLE connections (
    connection_id TEXT NOT NULL PRIMARY KEY CHECK (
        connection_id GLOB 'conn_[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'
    ),
    display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0 AND display_name = trim(display_name)),
    connection_type_id TEXT NOT NULL CHECK (length(trim(connection_type_id)) > 0 AND connection_type_id = trim(connection_type_id)),
    declaring_plugin_id TEXT NOT NULL CHECK (length(trim(declaring_plugin_id)) > 0 AND declaring_plugin_id = trim(declaring_plugin_id)),
    connection_type_digest TEXT NOT NULL CHECK (
        length(connection_type_digest) = 71
        AND substr(connection_type_digest, 1, 7) = 'sha256:'
    ),
    status TEXT NOT NULL CHECK (status IN ('active', 'disabled', 'deleted')),
    settings_json TEXT NOT NULL CHECK (json_valid(settings_json) AND json_type(settings_json) = 'object'),
    secret_refs_json TEXT NOT NULL CHECK (json_valid(secret_refs_json) AND json_type(secret_refs_json) = 'object'),
    created_at TEXT NOT NULL CHECK (length(trim(created_at)) > 0 AND created_at = trim(created_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (length(trim(updated_at)) > 0 AND updated_at = trim(updated_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    disabled_at TEXT CHECK (
        disabled_at IS NULL OR (length(trim(disabled_at)) > 0 AND disabled_at = trim(disabled_at))
    ),
    deleted_at TEXT CHECK (
        deleted_at IS NULL OR (length(trim(deleted_at)) > 0 AND deleted_at = trim(deleted_at))
    )
);

CREATE INDEX connections_type_status_idx
ON connections (connection_type_id, status, updated_at);

CREATE TABLE connection_defaults (
    connection_type_id TEXT NOT NULL PRIMARY KEY CHECK (
        length(trim(connection_type_id)) > 0
        AND connection_type_id = trim(connection_type_id)
    ),
    connection_id TEXT NOT NULL CHECK (
        length(trim(connection_id)) > 0
        AND connection_id = trim(connection_id)
    ) REFERENCES connections(connection_id),
    set_at TEXT NOT NULL CHECK (length(trim(set_at)) > 0 AND set_at = trim(set_at))
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TRIGGER connections_status_insert_check
BEFORE INSERT ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND NEW.disabled_at IS NULL
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;

CREATE TRIGGER connections_status_update_check
BEFORE UPDATE ON connections
WHEN (
    NEW.status = 'active'
    AND (NEW.disabled_at IS NOT NULL OR NEW.deleted_at IS NOT NULL)
) OR (
    NEW.status = 'disabled'
    AND NEW.disabled_at IS NULL
) OR (
    NEW.status = 'deleted'
    AND NEW.deleted_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid connection lifecycle state');
END;
```

Create `branespace/data_layer/sqlite/connections/store.py` with:

```python
class ConnectionReadError(RuntimeError): ...

class SQLiteConnectionStore:
    def __init__(self, connection: sqlite3.Connection) -> None: ...
    def create(...) -> ConnectionRecord: ...
    def update(...) -> ConnectionRecord: ...
    def mark_disabled(...) -> ConnectionRecord: ...
    def mark_deleted(...) -> ConnectionRecord: ...
    def get(self, connection_id: str) -> ConnectionRecord | None: ...
    def list_records(self) -> tuple[ConnectionRecord, ...]: ...
    def set_global_default(...) -> ConnectionDefaultRecord: ...
    def get_global_default(...) -> ConnectionDefaultRecord | None: ...

def read_connection_records(path: Path) -> tuple[ConnectionRecord, ...]: ...
def record_from_row(row: sqlite3.Row) -> ConnectionRecord: ...
def default_from_row(row: sqlite3.Row) -> ConnectionDefaultRecord: ...
```

Use `encode_canonical_json` and `decode_json` from `branespace.data_layer.sqlite.serialization.json_codec`. Validate decoded settings with `validate_json_object` and decoded refs with `validate_secret_ref_map`.

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connections_sqlite -v
```

Expected: PASS.

- [ ] **Step 5: Run migration-sensitive tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_database tests.test_cli -v
```

Expected: PASS. `tests.test_cli` expected migration count assertions should adapt automatically through `load_migrations()`.

- [ ] **Step 6: Commit**

```bash
git add branespace/data_layer/sqlite/connections branespace/data_layer/sqlite/migrations/0006_connections.sql tests/test_connections_sqlite.py
git commit -m "Add connection projection store"
```

### Task 4: App-Service Connection Commands And Contract Resolution

**Files:**
- Create: `branespace/app/services/connections/__init__.py`
- Create: `branespace/app/services/connections/dtos.py`
- Create: `branespace/app/services/connections/contract_resolution.py`
- Create: `branespace/app/services/connections/commands.py`
- Create: `branespace/app/services/connections/queries.py`
- Create: `tests/test_connection_commands.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_connection_commands.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.connections.commands import (
    ConnectionCommandError,
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.connections.queries import (
    get_connection,
    list_connections,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.connections import CONNECTION_CREATED_EVENT_TYPE

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"


class ConnectionCommandTests(unittest.TestCase):
    def test_create_update_disable_delete_and_list_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_source_plugin(app_home, OPENAI_PLUGIN_ID)

            created = create_connection(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={"organization_id": "org_123"},
                secret_refs={"api_key": "os:openai.personal"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )
            updated = update_connection(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                connection_id=created.connection_id,
                display_name="OpenAI team",
                settings={"base_url": "https://api.openai.com/v1"},
                secret_refs={"api_key": "os:openai.team"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )
            disabled = disable_connection(
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )
            deleted = delete_connection(
                home=app_home,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )
            records = list_connections(home=app_home)
            inspected = get_connection(home=app_home, connection_id=created.connection_id)

        self.assertTrue(created.connection_id.startswith("conn_"))
        self.assertEqual(created.event_type, CONNECTION_CREATED_EVENT_TYPE)
        self.assertEqual(created.connection_type_id, OPENAI_CONNECTION_TYPE_ID)
        self.assertTrue(created.connection_type_digest.startswith("sha256:"))
        self.assertEqual(updated.display_name, "OpenAI team")
        self.assertFalse(disabled.already_disabled)
        self.assertFalse(deleted.already_deleted)
        self.assertEqual(len(records.connections), 1)
        self.assertEqual(inspected.connection.connection_id, created.connection_id)
        self.assertEqual(inspected.connection.status, "deleted")

    def test_create_requires_activated_connection_type_declaration(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(ConnectionCommandError, "connection type is not activated"):
                create_connection(
                    home=app_home,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                    connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                    display_name="OpenAI personal",
                    settings={},
                    secret_refs={"api_key": "os:openai.personal"},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="user",
                )

    def test_create_validates_closed_settings_schema_and_secret_refs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_source_plugin(app_home, OPENAI_PLUGIN_ID)

            invalid_cases = (
                (
                    {"unknown": "x"},
                    {"api_key": "os:openai.personal"},
                    "connection settings contains unknown field: unknown",
                ),
                (
                    {"api_key": "raw"},
                    {"api_key": "os:openai.personal"},
                    "connection settings must not contain raw secret values",
                ),
                (
                    {},
                    {},
                    "missing required secret ref: api_key",
                ),
                (
                    {},
                    {"api_key": "os:openai.personal", "extra": "os:extra"},
                    "unknown secret ref requirement: extra",
                ),
            )
            for settings, secret_refs, message in invalid_cases:
                with self.subTest(message=message), self.assertRaisesRegex(ConnectionCommandError, message):
                    create_connection(
                        home=app_home,
                        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                        display_name="OpenAI personal",
                        settings=settings,
                        secret_refs=secret_refs,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        actor_id="user",
                    )

    def test_set_global_default_requires_active_matching_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            activate_source_plugin(app_home, OPENAI_PLUGIN_ID)
            created = create_connection(
                home=app_home,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI personal",
                settings={},
                secret_refs={"api_key": "os:openai.personal"},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )

            result = set_global_default_connection(
                home=app_home,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                connection_id=created.connection_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )

        self.assertEqual(result.connection_id, created.connection_id)


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def activate_source_plugin(app_home: Path, plugin_id: str) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused failing test**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_commands -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.app.services.connections'`.

- [ ] **Step 3: Implement DTOs**

Create `branespace/app/services/connections/dtos.py`:

```python
@dataclass(frozen=True)
class ConnectionRecordResult:
    connection_id: str
    display_name: str
    connection_type_id: str
    declaring_plugin_id: str
    connection_type_digest: str
    status: str
    settings: Mapping[str, Any]
    secret_refs: Mapping[str, str]
    created_at: str
    updated_at: str
    disabled_at: str | None
    deleted_at: str | None

@dataclass(frozen=True)
class ConnectionCommandResult(ConnectionRecordResult):
    event_type: str | None = None
    already_disabled: bool = False
    already_deleted: bool = False

@dataclass(frozen=True)
class ConnectionListResult:
    app_home: Path
    connections: tuple[ConnectionRecordResult, ...]

@dataclass(frozen=True)
class ConnectionInspectResult:
    app_home: Path
    connection: ConnectionRecordResult

@dataclass(frozen=True)
class ConnectionDefaultResult:
    connection_type_id: str
    connection_id: str
    set_at: str
```

- [ ] **Step 4: Implement contract resolution and settings schema subset**

Create `branespace/app/services/connections/contract_resolution.py` with:

```python
class ConnectionContractResolutionError(ValueError): ...

@dataclass(frozen=True)
class ResolvedConnectionType:
    plugin_id: str
    connection_type_id: str
    digest: str
    settings_schema: Mapping[str, Any]
    required_secret_names: frozenset[str]
    allowed_secret_names: frozenset[str]

def resolve_activated_connection_type(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
) -> ResolvedConnectionType: ...

def validate_connection_settings_against_schema(
    *,
    settings: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]: ...
```

Resolution rules:

- Use `discover_source_plugins`.
- Use `discover_activation_manifest_candidates`.
- Use `read_plugin_lifecycle_records`.
- Use `read_events_by_type` for activation success/failure events.
- Use `activation_statuses_from_events`.
- Use `plugin_is_currently_activated`.
- Match exactly one activated manifest connection type id.
- Compute per-connection-type digest with `connection_type_digest`.

Supported schema subset:

- Root schema must be `{"type": "object", "additionalProperties": false}`.
- `properties` is optional and must be an object when present.
- `required` is optional and must be a list of strings when present.
- Unknown settings fields are rejected.
- Missing required settings fields are rejected.
- Supported property types: `string`, `integer`, `number`, `boolean`, `object`.
- Nested object properties use the same closed-object rules.
- Raw secret-shaped settings are rejected via `validate_no_raw_secret_values`.

- [ ] **Step 5: Implement commands and queries**

Create `branespace/app/services/connections/commands.py` with command constants:

```python
CONNECTION_CREATE_COMMAND = "kernel.connections.create"
CONNECTION_UPDATE_COMMAND = "kernel.connections.update"
CONNECTION_DISABLE_COMMAND = "kernel.connections.disable"
CONNECTION_DELETE_COMMAND = "kernel.connections.delete"
CONNECTION_DEFAULT_SET_COMMAND = "kernel.connections.default_set"
```

Use `CommandPolicy` with `LOCAL_CLI_COMMAND_ORIGIN` only.

Implement:

```python
def create_connection(..., settings: Mapping[str, Any], secret_refs: Mapping[str, str], ...) -> ConnectionCommandResult: ...
def update_connection(..., settings: Mapping[str, Any], secret_refs: Mapping[str, str], ...) -> ConnectionCommandResult: ...
def disable_connection(...) -> ConnectionCommandResult: ...
def delete_connection(...) -> ConnectionCommandResult: ...
def set_global_default_connection(...) -> ConnectionDefaultResult: ...
```

Composition rules:

- Resolve home and require initialized database.
- Resolve activated connection type for create/update.
- Validate settings and secret refs in app service before calling the kernel service.
- Generate ids with `new_connection_id()`.
- Use `SQLiteConnectionStore`, `SQLiteEventStore`, and `SQLiteUnitOfWork`.
- Use origin `ConnectionOrigin(surface="cli", authority="trusted_local_command")`.

Create `branespace/app/services/connections/queries.py`:

```python
def list_connections(*, home: Path | None) -> ConnectionListResult: ...
def get_connection(*, home: Path | None, connection_id: str) -> ConnectionInspectResult: ...
```

- [ ] **Step 6: Export app-service symbols**

Create `branespace/app/services/connections/__init__.py` exporting command/query DTOs and functions needed by CLI and tests.

- [ ] **Step 7: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connection_commands -v
```

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add branespace/app/services/connections tests/test_connection_commands.py
git commit -m "Add connection command services"
```

### Task 5: CLI Connection Commands

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add tests to `tests/test_cli.py`:

```python
    def test_connections_create_list_inspect_and_default_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.provider.openai",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.provider.openai",
                    "--home",
                    str(app_home),
                ]
            )
            self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.provider.openai",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )

            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    '{"organization_id":"org_123"}',
                    "--secret-refs-json",
                    '{"api_key":"os:openai.personal"}',
                    "--actor-id",
                    "user",
                ]
            )
            connection_id = next(
                line.removeprefix("connection_id: ")
                for line in create_stdout.splitlines()
                if line.startswith("connection_id: ")
            )
            list_code, list_stdout, list_stderr = self.run_cli(
                ["connections", "list", "--home", str(app_home)]
            )
            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )
            default_code, default_stdout, default_stderr = self.run_cli(
                [
                    "connections",
                    "default-set",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--connection-id",
                    connection_id,
                    "--actor-id",
                    "user",
                ]
            )

        self.assertEqual(create_code, 0)
        self.assertEqual(create_stderr, "")
        self.assertIn("Created connection", create_stdout)
        self.assertTrue(connection_id.startswith("conn_"))
        self.assertEqual(list_code, 0)
        self.assertIn(connection_id, list_stdout)
        self.assertEqual(list_stderr, "")
        self.assertEqual(inspect_code, 0)
        self.assertIn("secret_refs:", inspect_stdout)
        self.assertIn("api_key: os:openai.personal", inspect_stdout)
        self.assertEqual(inspect_stderr, "")
        self.assertEqual(default_code, 0)
        self.assertIn(connection_id, default_stdout)
        self.assertEqual(default_stderr, "")

    def test_connections_create_rejects_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{",
                    "--secret-refs-json",
                    "{}",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("settings-json must be a JSON object", stderr)
```

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_connections_create_list_inspect_and_default_set tests.test_cli.BranespaceCliTests.test_connections_create_rejects_invalid_json -v
```

Expected: FAIL because the `connections` command group does not exist.

- [ ] **Step 3: Add parser commands**

In `branespace/app/cli/main.py`:

- Import connection command/query functions and errors.
- Add `connections` subparser after `plugins` or before permission command groups.
- Add subcommands:
  - `create`
  - `update`
  - `disable`
  - `delete`
  - `default-set`
  - `list`
  - `inspect`
- Add helper:

```python
def parse_json_object_argument(value: str, *, label: str) -> dict[str, object]:
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{label} must be a JSON object.") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return parsed
```

- Add runners:

```python
run_connections_create
run_connections_update
run_connections_disable
run_connections_delete
run_connections_default_set
run_connections_list
run_connections_inspect
```

Output should be line-oriented and boring:

```text
Created connection: OpenAI personal
connection_id: conn_...
connection_type_id: ...
status: active
```

Inspection should print `settings:` and `secret_refs:` maps, never raw secret values.

- [ ] **Step 4: Run focused CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_connections_create_list_inspect_and_default_set tests.test_cli.BranespaceCliTests.test_connections_create_rejects_invalid_json -v
```

Expected: PASS.

- [ ] **Step 5: Run broader CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted CLI connection commands"
```

### Task 6: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Write failing architecture guards**

Add a test class to `tests/test_architecture.py`:

```python
class ConnectionLifecycleArchitectureTests(unittest.TestCase):
    def test_connection_lifecycle_has_no_provider_sdk_or_runtime_loader_imports(self) -> None:
        forbidden_import_roots = (
            "openai",
            "anthropic",
            "google",
            "slack_sdk",
            "ollama",
            "brave",
            "importlib",
            "runpy",
            "subprocess",
        )
        forbidden_branespace_imports = (
            "branespace.app.runtime",
            "branespace.app.server",
            "branespace.surfaces",
            "branespace.data_layer",
        )
        for relative_path in (
            "kernel/domain/connections.py",
            "kernel/ports/connections.py",
            "kernel/services/connections/service.py",
        ):
            path = PACKAGE_ROOT / relative_path
            imported_modules = {reference.module_name for reference in import_references(path)}
            for imported_module in sorted(imported_modules):
                self.assertFalse(
                    imports_forbidden_prefix(imported_module, forbidden_import_roots),
                    f"{relative_path} imports {imported_module}",
                )
                self.assertFalse(
                    imports_forbidden_prefix(imported_module, forbidden_branespace_imports),
                    f"{relative_path} imports {imported_module}",
                )

    def test_connection_app_services_do_not_import_provider_sdks_or_runtime_plugins(self) -> None:
        forbidden = ("openai", "anthropic", "google", "slack_sdk", "ollama", "brave")
        for path in sorted((PACKAGE_ROOT / "app" / "services" / "connections").glob("*.py")):
            for reference in import_references(path):
                self.assertFalse(
                    imports_forbidden_prefix(reference.module_name, forbidden),
                    f"{display_path(path)} imports {reference.module_name}",
                )

    def test_connection_work_does_not_add_http_mutation_routes(self) -> None:
        route_sources = sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").glob("*.py"))
        connection_route_paths: list[str] = []
        for path in route_sources:
            source = path.read_text(encoding="utf-8")
            connection_route_paths.extend(registered_route_paths_containing(source, "connections"))

        self.assertEqual(connection_route_paths, [])
```

- [ ] **Step 2: Run the focused architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ConnectionLifecycleArchitectureTests -v
```

Expected: PASS if the implementation stayed within ADR-075 boundaries. If a guard fails, remove the offending dependency or move responsibility to the correct package.

- [ ] **Step 3: Commit**

```bash
git add tests/test_architecture.py
git commit -m "Guard connection lifecycle boundaries"
```

### Task 7: Final Verification

**Files:**
- No source changes expected unless verification reveals a defect.

- [ ] **Step 1: Run focused connection tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_connections_domain tests.test_connection_lifecycle_service tests.test_connections_sqlite tests.test_connection_commands -v
```

Expected: PASS.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 3: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Expected: PASS.

- [ ] **Step 4: Run formatting and lint checks**

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
```

Expected: both PASS.

- [ ] **Step 5: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 6: Report final state**

Run:

```bash
git status --short --branch
git log --oneline -8
```

Expected: clean `main` branch after all implementation commits.

Report:

- commits created;
- verification commands and results;
- any residual risks, especially schema subset limitations;
- explicit confirmation that no real vault backend, HTTP mutation, Web Shell onboarding, provider SDK call, or runtime secret read was added.
