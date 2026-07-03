# Trusted Local HTTP Connection Onboarding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-077 local HTTP connection, secret, and combined onboarding mutation routes without Web Shell UI, runtime secret reads, provider SDK calls, or a generic command bus.

**Architecture:** Reuse existing transport-neutral connection, secret, onboarding, authority, and idempotency services. Add local-http-specific composition that validates command origin, reserves bounded idempotency records, redacts secret-bearing digest inputs, delegates to existing app services, and projects bounded non-secret results through thin HTTP contracts/routes. Keep runtime provider access and Web Shell onboarding out of scope.

**Tech Stack:** Python, FastAPI, Pydantic, SQLite idempotency registry, existing unittest suite, ruff.

---

## File Structure

Expected new files:

```text
branespace/app/services/local_http_setup/__init__.py
branespace/app/services/local_http_setup/commands.py
branespace/app/services/local_http_setup/dtos.py

branespace/app/services/local_http_connections/__init__.py
branespace/app/services/local_http_connections/commands.py
branespace/app/services/local_http_connections/dtos.py

branespace/app/services/local_http_secrets/__init__.py
branespace/app/services/local_http_secrets/commands.py
branespace/app/services/local_http_secrets/dtos.py

branespace/app/server/connections.py
branespace/app/server/secrets.py

branespace/surfaces/http/contracts/connections.py
branespace/surfaces/http/contracts/secrets.py
branespace/surfaces/http/routes/connections.py
branespace/surfaces/http/routes/secrets.py
branespace/surfaces/http/schemas/connections.py
branespace/surfaces/http/schemas/secrets.py

tests/test_local_http_setup_idempotency.py
tests/test_local_http_connections.py
tests/test_local_http_secrets.py
tests/test_http_connections.py
tests/test_http_secrets.py
```

Expected modified files:

```text
branespace/app/services/connections/commands.py
branespace/app/services/connections/onboarding.py
branespace/app/services/secrets/commands.py
branespace/app/server/main.py
branespace/surfaces/http/application/asgi.py
branespace/surfaces/http/contracts/services.py
tests/test_connection_commands.py
tests/test_connection_onboarding.py
tests/test_secret_commands.py
tests/test_architecture.py
```

Do not modify:

```text
plugins/
shell/web/
branespace/app/services/plugin_runtime/
```

Do not add:

```text
context.get_secret
provider SDK dependencies
generic /api/v1/commands route
secret read route
settings mutation route
plugin lifecycle mutation route
```

---

### Task 1: Admit `local.http` In Setup Commands And Preserve Event Origin

**Files:**
- Modify: `branespace/app/services/connections/commands.py`
- Modify: `branespace/app/services/connections/onboarding.py`
- Modify: `branespace/app/services/secrets/commands.py`
- Test: `tests/test_connection_commands.py`
- Test: `tests/test_connection_onboarding.py`
- Test: `tests/test_secret_commands.py`

- [ ] **Step 1: Write failing connection command origin tests**

Add a test in `tests/test_connection_commands.py` that creates a connection with `LOCAL_HTTP_COMMAND_ORIGIN` and verifies the appended connection event origin:

```python
def test_create_connection_accepts_local_http_and_records_local_http_origin(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        activate_openai_plugin(app_home)

        created = create_connection(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI from HTTP",
            settings={},
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        events = list_events(app_home)

    self.assertEqual(created.event_type, CONNECTION_CREATED_EVENT_TYPE)
    self.assertEqual(events[-1].payload["origin"], {
        "surface": "local_http",
        "authority": "trusted_local_command",
    })
```

Add smaller companion assertions for `update_connection`, `disable_connection`, `delete_connection`, and `set_global_default_connection` in the same file. Reuse existing helpers instead of creating new fixtures.

- [ ] **Step 2: Write failing secret and onboarding origin tests**

In `tests/test_secret_commands.py`, add:

```python
def test_store_secret_accepts_local_http_and_records_local_http_origin(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        vault = RecordingSecretVault()

        result = store_secret(
            home=app_home,
            secret_ref="os:shared.openai.personal",
            secret_value=SecretValue("raw-http-secret"),
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
        )
        events = read_secret_events(app_home)

    self.assertEqual(result.event_type, SECRET_STORED_EVENT_TYPE)
    self.assertEqual(events[-1].payload["origin"], {
        "surface": "local_http",
        "authority": "trusted_local_command",
    })
```

In `tests/test_connection_onboarding.py`, add:

```python
def test_onboard_connection_accepts_local_http_and_records_local_http_origins(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        activate_openai_plugin(app_home)
        vault = RecordingSecretVault()

        result = onboard_connection(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="OpenAI HTTP",
            settings={},
            secret_values={"api_key": RAW_SECRET},
            explicit_secret_refs={},
            set_default=True,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            vault=vault,
        )
        events = read_events_after(app_home, 0)

    self.assertEqual(result.connection_id[:5], "conn_")
    self.assertTrue(all(
        event.payload["origin"]["surface"] == "local_http"
        for event in events
        if event.event_type in {SECRET_STORED_EVENT_TYPE, CONNECTION_CREATED_EVENT_TYPE, CONNECTION_DEFAULT_SET_EVENT_TYPE}
    ))
```

- [ ] **Step 3: Run tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_connection_commands \
  tests.test_connection_onboarding \
  tests.test_secret_commands
```

Expected: failures showing `local.http` is not admitted or event origins still record `cli`.

- [ ] **Step 4: Update command policies**

In `branespace/app/services/connections/commands.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` and define:

```python
CONNECTION_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
```

Use `CONNECTION_COMMAND_ALLOWED_ORIGINS` for all connection command descriptors.

In `branespace/app/services/connections/onboarding.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` and define:

```python
CONNECTION_ONBOARD_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
```

Use that tuple in `CONNECTION_ONBOARD_COMMAND_POLICY`.

In `branespace/app/services/secrets/commands.py`, import `LOCAL_HTTP_COMMAND_ORIGIN` and define:

```python
SECRET_COMMAND_ALLOWED_ORIGINS = (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
```

Use that tuple in `SECRET_COMMAND_POLICY`.

- [ ] **Step 5: Thread command origin into event origin builders**

In `branespace/app/services/connections/commands.py`, replace `_command_origin()` with:

```python
def _command_origin(command_origin: str | None) -> ConnectionOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return ConnectionOrigin(surface=surface, authority="trusted_local_command")
```

Pass `command_origin` into every lifecycle service call that currently calls `_command_origin()`.

In `branespace/app/services/connections/onboarding.py`, replace `_connection_origin()` and `_secret_origin()` with command-origin-aware helpers:

```python
def _connection_origin(command_origin: str | None) -> ConnectionOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return ConnectionOrigin(surface=surface, authority="trusted_local_command")


def _secret_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")
```

Store the normalized origin once near the top of `onboard_connection`:

```python
connection_origin = _connection_origin(command_origin)
secret_origin = _secret_origin(command_origin)
```

Pass those values into snapshot validation, secret event payload building, connection creation, and default-set.

In `branespace/app/services/secrets/commands.py`, replace `_command_origin()` with:

```python
def _command_origin(command_origin: str | None) -> SecretOrigin:
    surface = "local_http" if command_origin == LOCAL_HTTP_COMMAND_ORIGIN else "cli"
    return SecretOrigin(surface=surface, authority="trusted_local_command")
```

Pass `command_origin` into `_append_secret_lifecycle_event`.

- [ ] **Step 6: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_connection_commands \
  tests.test_connection_onboarding \
  tests.test_secret_commands
```

Expected: OK.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/connections/commands.py \
  branespace/app/services/connections/onboarding.py \
  branespace/app/services/secrets/commands.py \
  tests/test_connection_commands.py \
  tests/test_connection_onboarding.py \
  tests/test_secret_commands.py
git commit -m "Admit local HTTP setup command origin"
```

---

### Task 2: Add Redacted Setup Idempotency Helpers

**Files:**
- Create: `branespace/app/services/local_http_setup/__init__.py`
- Create: `branespace/app/services/local_http_setup/commands.py`
- Create: `branespace/app/services/local_http_setup/dtos.py`
- Test: `tests/test_local_http_setup_idempotency.py`

- [ ] **Step 1: Write failing redaction tests**

Create `tests/test_local_http_setup_idempotency.py`:

```python
from __future__ import annotations

import unittest

from branespace.app.services.local_http_setup import (
    redacted_setup_payload,
    setup_request_digest,
)
from branespace.kernel.domain.command_idempotency import CommandIdempotencyScope
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN


class LocalHttpSetupIdempotencyTests(unittest.TestCase):
    def test_redacts_secret_value_fields_before_digesting(self) -> None:
        payload = {
            "secret_ref": "os:shared.openai",
            "secret_value": "sk-live-not-for-output",
        }

        redacted = redacted_setup_payload(payload)

        self.assertEqual(redacted["secret_value"], "<secret-supplied>")
        self.assertNotIn("sk-live-not-for-output", repr(redacted))

    def test_redacts_nested_secret_values_mapping_before_digesting(self) -> None:
        payload = {
            "connection_type_id": "ai.branespace.provider.openai.connection.account",
            "display_name": "OpenAI",
            "settings": {},
            "secret_values": {"api_key": "sk-live-not-for-output"},
            "explicit_secret_refs": {},
            "set_default": True,
        }

        redacted = redacted_setup_payload(payload)

        self.assertEqual(redacted["secret_values"], {"api_key": "<secret-supplied>"})
        self.assertNotIn("sk-live-not-for-output", repr(redacted))

    def test_digest_ignores_secret_material_but_not_non_secret_shape(self) -> None:
        scope = CommandIdempotencyScope(
            command_name="kernel.connections.onboard",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="app_home:/tmp/example",
        )
        first = {
            "connection_type_id": "ai.branespace.provider.openai.connection.account",
            "display_name": "OpenAI",
            "settings": {},
            "secret_values": {"api_key": "sk-first"},
            "explicit_secret_refs": {},
            "set_default": True,
        }
        second = {**first, "secret_values": {"api_key": "sk-second"}}
        third = {**first, "display_name": "OpenAI work"}

        self.assertEqual(
            setup_request_digest(scope=scope, payload=first),
            setup_request_digest(scope=scope, payload=second),
        )
        self.assertNotEqual(
            setup_request_digest(scope=scope, payload=first),
            setup_request_digest(scope=scope, payload=third),
        )
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_setup_idempotency
```

Expected: import failure for `branespace.app.services.local_http_setup`.

- [ ] **Step 3: Implement redacted digest helpers**

Create `branespace/app/services/local_http_setup/__init__.py`:

```python
from branespace.app.services.local_http_setup.commands import (
    IDEMPOTENCY_TTL,
    redacted_setup_payload,
    setup_request_digest,
    timestamp_string,
    utc_now,
)

__all__ = [
    "IDEMPOTENCY_TTL",
    "redacted_setup_payload",
    "setup_request_digest",
    "timestamp_string",
    "utc_now",
]
```

Create `branespace/app/services/local_http_setup/dtos.py`:

```python
"""Local HTTP setup app-service DTO module."""

__all__: list[str] = []
```

Create `branespace/app/services/local_http_setup/commands.py`:

```python
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.json_values import to_json_compatible

IDEMPOTENCY_TTL = timedelta(hours=24)
SECRET_SUPPLIED_MARKER = "<secret-supplied>"
SECRET_VALUE_FIELD = "secret_value"
SECRET_VALUES_FIELD = "secret_values"


def utc_now() -> datetime:
    return datetime.now(UTC)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def redacted_setup_payload(value: Any) -> Any:
    compatible = to_json_compatible(value)
    return _redacted_value(compatible, parent_key=None)


def setup_request_digest(*, scope: CommandIdempotencyScope, payload: Mapping[str, Any]) -> str:
    redacted = redacted_setup_payload(payload)
    if not isinstance(redacted, Mapping):
        raise ValueError("setup payload must be a JSON object.")
    return command_idempotency_request_digest(scope=scope, payload=redacted)


def _redacted_value(value: Any, *, parent_key: str | None) -> Any:
    if parent_key == SECRET_VALUE_FIELD:
        return SECRET_SUPPLIED_MARKER

    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, nested in value.items():
            key_text = str(key)
            if key_text == SECRET_VALUES_FIELD and isinstance(nested, Mapping):
                result[key_text] = {
                    str(requirement_name): SECRET_SUPPLIED_MARKER
                    for requirement_name in sorted(nested)
                }
                continue
            result[key_text] = _redacted_value(nested, parent_key=key_text)
        return result

    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return [_redacted_value(nested, parent_key=parent_key) for nested in value]

    return value
```

- [ ] **Step 4: Run focused test**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_setup_idempotency
```

Expected: OK.

- [ ] **Step 5: Commit**

Run:

```bash
git add branespace/app/services/local_http_setup/__init__.py \
  branespace/app/services/local_http_setup/commands.py \
  branespace/app/services/local_http_setup/dtos.py \
  tests/test_local_http_setup_idempotency.py
git commit -m "Add redacted setup idempotency helpers"
```

---

### Task 3: Compose Local HTTP Connection Commands

**Files:**
- Create: `branespace/app/services/local_http_connections/__init__.py`
- Create: `branespace/app/services/local_http_connections/dtos.py`
- Create: `branespace/app/services/local_http_connections/commands.py`
- Test: `tests/test_local_http_connections.py`

- [ ] **Step 1: Write failing local HTTP connection service tests**

Create `tests/test_local_http_connections.py` with tests for create success, duplicate suppression, conflict on different non-secret shape, and local HTTP origin:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.local_http_connections import create_connection_from_local_http
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN
from tests.test_connection_commands import (
    OPENAI_CONNECTION_TYPE_ID,
    PLUGIN_SOURCE_ROOTS,
    activate_openai_plugin,
    initialized_home,
    read_events_after,
)


class LocalHttpConnectionCommandTests(unittest.TestCase):
    def test_create_connection_reserves_idempotency_and_records_local_http_origin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)
            before = 0

            result = create_connection_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="create-openai-1",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI HTTP",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )
            events = read_events_after(app_home, before)

        self.assertEqual(result.command_origin, LOCAL_HTTP_COMMAND_ORIGIN)
        self.assertEqual(result.result_state, "completed")
        self.assertEqual(result.connection.event_type, "kernel.connection.created")
        self.assertEqual(events[-1].payload["origin"]["surface"], "local_http")

    def test_duplicate_create_does_not_create_second_connection(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            activate_openai_plugin(app_home)

            first = create_connection_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="same-key",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI HTTP",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )
            duplicate = create_connection_from_local_http(
                home=app_home,
                authority_scope=f"app_home:{app_home}",
                idempotency_key="same-key",
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                connection_type_id=OPENAI_CONNECTION_TYPE_ID,
                display_name="OpenAI HTTP",
                settings={},
                secret_refs={"api_key": "env:OPENAI_API_KEY"},
            )

        self.assertEqual(first.result_state, "completed")
        self.assertEqual(duplicate.result_state, "duplicate_completed")
        self.assertIsNone(duplicate.connection)
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_connections
```

Expected: import failure.

- [ ] **Step 3: Add connection DTOs**

Create `branespace/app/services/local_http_connections/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.connections import ConnectionCommandResult, ConnectionDefaultResult


@dataclass(frozen=True)
class LocalHttpConnectionCommandResult:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection: ConnectionCommandResult | None
    default: ConnectionDefaultResult | None = None
```

- [ ] **Step 4: Implement connection command composition**

Create `branespace/app/services/local_http_connections/commands.py`.

Use this structure:

```python
from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from branespace.app.services.command_idempotency import (
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.connections import (
    CONNECTION_CREATE_COMMAND,
    CONNECTION_DEFAULT_SET_COMMAND,
    CONNECTION_DELETE_COMMAND,
    CONNECTION_DISABLE_COMMAND,
    CONNECTION_UPDATE_COMMAND,
    ConnectionCommandError,
    ConnectionCommandResult,
    ConnectionDefaultResult,
    create_connection,
    delete_connection,
    disable_connection,
    set_global_default_connection,
    update_connection,
)
from branespace.app.services.local_http_setup import (
    IDEMPOTENCY_TTL,
    setup_request_digest,
    timestamp_string,
    utc_now,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN

from .dtos import LocalHttpConnectionCommandResult

FAILURE_CATEGORY = "connection_command"

type ConnectionOperation = Callable[[], ConnectionCommandResult | ConnectionDefaultResult]


def create_connection_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    plugin_source_roots: Iterable[Path],
    connection_type_id: str,
    display_name: str,
    settings: Mapping[str, Any],
    secret_refs: Mapping[str, str],
    clock: Callable[[], datetime] = utc_now,
) -> LocalHttpConnectionCommandResult:
    payload = {
        "connection_type_id": connection_type_id,
        "display_name": display_name,
        "settings": settings,
        "secret_refs": secret_refs,
    }
    return _run_idempotent_connection_command(
        home=home,
        authority_scope=authority_scope,
        idempotency_key=idempotency_key,
        command_name=CONNECTION_CREATE_COMMAND,
        payload=payload,
        clock=clock,
        operation=lambda: create_connection(
            home=home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=connection_type_id,
            display_name=display_name,
            settings=settings,
            secret_refs=secret_refs,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        ),
    )
```

Add analogous wrappers:

```python
update_connection_from_local_http(...)
disable_connection_from_local_http(...)
delete_connection_from_local_http(...)
set_global_default_connection_from_local_http(...)
```

Implement shared helpers:

```python
def _scope(*, command_name: str, authority_scope: str) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
    )


def _run_idempotent_connection_command(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    command_name: str,
    payload: Mapping[str, Any],
    clock: Callable[[], datetime],
    operation: ConnectionOperation,
) -> LocalHttpConnectionCommandResult:
    scope = _scope(command_name=command_name, authority_scope=authority_scope)
    request_digest = setup_request_digest(scope=scope, payload=payload)
    now = clock()
    reservation = reserve_command_idempotency(
        home=home,
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=None,
        invocation_id=None,
        now=timestamp_string(now),
        expires_at=timestamp_string(now + IDEMPOTENCY_TTL),
    )
    if reservation.state is not CommandIdempotencyReservationState.RESERVED:
        return _duplicate_result(command_name=command_name, reservation=reservation)

    try:
        result = operation()
    except ConnectionCommandError:
        fail_command_idempotency(
            home=home,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            failure_category=FAILURE_CATEGORY,
            failure_reason="command_failed",
            now=timestamp_string(clock()),
        )
        raise

    final_record = complete_command_idempotency(
        home=home,
        scope=scope,
        idempotency_key=idempotency_key,
        selected_provider_id=None,
        invocation_id=None,
        trace_event_id=None,
        trace_event_sequence=None,
        now=timestamp_string(clock()),
    )
    connection_result = result if isinstance(result, ConnectionCommandResult) else None
    default_result = result if isinstance(result, ConnectionDefaultResult) else None
    return LocalHttpConnectionCommandResult(
        command_name=command_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        result_state="completed",
        result_reason="connection command completed.",
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=final_record.state.value,
        idempotency_failure_category=final_record.failure_category,
        idempotency_failure_reason=final_record.failure_reason,
        connection=connection_result,
        default=default_result,
    )
```

`_duplicate_result` should map conflict to `result_state="idempotency_conflict"` and other duplicate states to the reservation state value. It must not fabricate a connection body from the idempotency row.

- [ ] **Step 5: Export commands**

Create `branespace/app/services/local_http_connections/__init__.py`:

```python
from branespace.app.services.local_http_connections.commands import (
    create_connection_from_local_http,
    delete_connection_from_local_http,
    disable_connection_from_local_http,
    set_global_default_connection_from_local_http,
    update_connection_from_local_http,
)
from branespace.app.services.local_http_connections.dtos import (
    LocalHttpConnectionCommandResult,
)

__all__ = [
    "LocalHttpConnectionCommandResult",
    "create_connection_from_local_http",
    "delete_connection_from_local_http",
    "disable_connection_from_local_http",
    "set_global_default_connection_from_local_http",
    "update_connection_from_local_http",
]
```

- [ ] **Step 6: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_connections
```

Expected: OK.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/local_http_connections tests/test_local_http_connections.py
git commit -m "Compose local HTTP connection commands"
```

---

### Task 4: Compose Local HTTP Secret And Onboarding Commands

**Files:**
- Create: `branespace/app/services/local_http_secrets/__init__.py`
- Create: `branespace/app/services/local_http_secrets/dtos.py`
- Create: `branespace/app/services/local_http_secrets/commands.py`
- Test: `tests/test_local_http_secrets.py`

- [ ] **Step 1: Write failing local HTTP secret tests**

Create `tests/test_local_http_secrets.py` with these test cases:

```python
def test_store_secret_from_local_http_redacts_digest_and_records_local_http_origin(self) -> None:
    ...

def test_duplicate_store_with_different_secret_value_does_not_call_vault_again(self) -> None:
    ...

def test_duplicate_onboarding_with_different_secret_value_does_not_call_vault_again(self) -> None:
    ...

def test_onboarding_conflicts_when_non_secret_shape_changes(self) -> None:
    ...
```

Use `RecordingSecretVault` from `tests/test_connection_onboarding.py` or copy a local test-only vault that records calls as redacted tuples:

```python
class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return False

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", str(secret_ref)))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", str(secret_ref)))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", str(secret_ref)))
```

- [ ] **Step 2: Run test to verify it fails**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_secrets
```

Expected: import failure.

- [ ] **Step 3: Add local HTTP secret DTOs**

Create `branespace/app/services/local_http_secrets/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

from branespace.app.services.connections import ConnectionOnboardingResult
from branespace.app.services.secrets import SecretCommandResult


@dataclass(frozen=True)
class LocalHttpSecretCommandResult:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    secret: SecretCommandResult | None
    onboarding: ConnectionOnboardingResult | None = None
```

- [ ] **Step 4: Implement secret and onboarding local HTTP wrappers**

Create `branespace/app/services/local_http_secrets/commands.py`.

Export functions:

```python
store_secret_from_local_http(...)
update_secret_from_local_http(...)
delete_secret_from_local_http(...)
onboard_connection_from_local_http(...)
```

Use command names:

```python
SECRET_STORE_COMMAND
SECRET_UPDATE_COMMAND
SECRET_DELETE_COMMAND
CONNECTION_ONBOARD_COMMAND
```

All functions should:

1. build a `CommandIdempotencyScope` with `command_origin=LOCAL_HTTP_COMMAND_ORIGIN`;
2. compute `setup_request_digest(...)`;
3. reserve idempotency;
4. return duplicate/conflict metadata without calling the vault;
5. call the existing secret/onboarding app service with `command_origin=LOCAL_HTTP_COMMAND_ORIGIN`;
6. complete idempotency on success;
7. fail idempotency with `failure_category="secret_command"` or `"connection_onboarding"` and `failure_reason="command_failed"` on sanitized command exceptions;
8. re-raise `SecretCommandError` or `ConnectionCommandError` without exposing raw secret material.

The onboarding payload for digesting must include:

```python
{
    "connection_type_id": connection_type_id,
    "display_name": display_name,
    "settings": settings,
    "secret_values": secret_values,
    "explicit_secret_refs": explicit_secret_refs,
    "set_default": set_default,
}
```

The secret store/update payload for digesting must include:

```python
{"secret_ref": secret_ref, "secret_value": secret_value}
```

The `setup_request_digest` helper redacts `secret_value` and `secret_values` before hashing.

- [ ] **Step 5: Export commands**

Create `branespace/app/services/local_http_secrets/__init__.py`:

```python
from branespace.app.services.local_http_secrets.commands import (
    delete_secret_from_local_http,
    onboard_connection_from_local_http,
    store_secret_from_local_http,
    update_secret_from_local_http,
)
from branespace.app.services.local_http_secrets.dtos import LocalHttpSecretCommandResult

__all__ = [
    "LocalHttpSecretCommandResult",
    "delete_secret_from_local_http",
    "onboard_connection_from_local_http",
    "store_secret_from_local_http",
    "update_secret_from_local_http",
]
```

- [ ] **Step 6: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_http_secrets
```

Expected: OK.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/local_http_secrets tests/test_local_http_secrets.py
git commit -m "Compose local HTTP secret onboarding commands"
```

---

### Task 5: Add HTTP Contracts, Schemas, And Server Adapters

**Files:**
- Create: `branespace/surfaces/http/contracts/connections.py`
- Create: `branespace/surfaces/http/contracts/secrets.py`
- Create: `branespace/surfaces/http/schemas/connections.py`
- Create: `branespace/surfaces/http/schemas/secrets.py`
- Create: `branespace/app/server/connections.py`
- Create: `branespace/app/server/secrets.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/app/server/main.py`
- Test: `tests/test_http_connections.py`
- Test: `tests/test_http_secrets.py`

- [ ] **Step 1: Write failing contract/schema tests**

Create minimal tests that instantiate projections and schemas without routes:

```python
def test_connection_response_schema_projects_non_secret_connection_result(self) -> None:
    projection = ConnectionCommandProjection(...)
    response = ConnectionCommandResponse.from_projection(projection)
    self.assertNotIn("raw-secret", response.model_dump_json())
```

```python
def test_secret_store_request_schema_allows_only_secret_value_field(self) -> None:
    request = SecretStoreRequest.model_validate({
        "secret_ref": "os:shared.openai",
        "secret_value": "raw-secret",
    })
    with self.assertRaises(ValidationError):
        SecretStoreRequest.model_validate({
            "secret_ref": "os:shared.openai",
            "secret_value": "raw-secret",
            "extra": True,
        })
    self.assertEqual(request.secret_ref, "os:shared.openai")
```

- [ ] **Step 2: Run schema tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_connections tests.test_http_secrets
```

Expected: import failures.

- [ ] **Step 3: Add connection contracts**

Create `branespace/surfaces/http/contracts/connections.py` with dataclasses:

```python
@dataclass(frozen=True)
class ConnectionRecordProjection:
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
class ConnectionCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection: ConnectionRecordProjection | None
    event_type: str | None
    already_disabled: bool | None
    already_deleted: bool | None


@dataclass(frozen=True)
class ConnectionDefaultCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection_type_id: str | None
    connection_id: str | None
    set_at: str | None
```

Add `ConnectionCommand` protocol with methods matching the route set:

```python
class ConnectionCommand(Protocol):
    def create(...)-> ConnectionCommandProjection: ...
    def update(...)-> ConnectionCommandProjection: ...
    def disable(...)-> ConnectionCommandProjection: ...
    def delete(...)-> ConnectionCommandProjection: ...
    def set_global_default(...)-> ConnectionDefaultCommandProjection: ...
```

- [ ] **Step 4: Add secret contracts**

Create `branespace/surfaces/http/contracts/secrets.py` with:

```python
@dataclass(frozen=True)
class SecretCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    secret_ref: str | None
    namespace: str | None
    event_type: str | None


@dataclass(frozen=True)
class ConnectionOnboardingCommandProjection:
    command_name: str
    command_origin: str
    result_state: str
    result_reason: str
    idempotency_state: str | None
    idempotency_reason: str | None
    idempotency_record_state: str | None
    idempotency_failure_category: str | None
    idempotency_failure_reason: str | None
    connection: ConnectionRecordProjection | None
    event_type: str | None
    secret_event_types: tuple[str, ...]
    default_set: bool | None
```

Add `SecretCommand` protocol:

```python
class SecretCommand(Protocol):
    def store(...)-> SecretCommandProjection: ...
    def update(...)-> SecretCommandProjection: ...
    def delete(...)-> SecretCommandProjection: ...
    def onboard_connection(...)-> ConnectionOnboardingCommandProjection: ...
```

- [ ] **Step 5: Add Pydantic schemas**

Create `branespace/surfaces/http/schemas/connections.py`.

Use `ConfigDict(extra="forbid")` for all request models:

```python
class ConnectionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_type_id: str
    display_name: str
    settings: dict[str, Any]
    secret_refs: dict[str, str]
```

Add:

```python
ConnectionUpdateRequest
ConnectionDefaultSetRequest
ConnectionRecordResponse
ConnectionCommandResponse
ConnectionDefaultCommandResponse
```

Create `branespace/surfaces/http/schemas/secrets.py` with:

```python
class SecretStoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret_ref: str
    secret_value: str


class SecretUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret_ref: str
    secret_value: str


class SecretDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret_ref: str


class ConnectionOnboardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_type_id: str
    display_name: str
    settings: dict[str, Any]
    secret_values: dict[str, str]
    explicit_secret_refs: dict[str, str]
    set_default: bool = False
```

Response schemas must not include raw secret value fields.

- [ ] **Step 6: Add app/server adapters**

Create `branespace/app/server/connections.py` with `AppConnectionCommand` that wraps local HTTP connection services and converts service DTOs into contracts.

Create `branespace/app/server/secrets.py` with `AppSecretCommand` that wraps local HTTP secret/onboarding services and converts service DTOs into contracts.

Do not import FastAPI in these files.

- [ ] **Step 7: Wire service slots**

Modify `branespace/surfaces/http/contracts/services.py`:

```python
from branespace.surfaces.http.contracts.connections import ConnectionCommand
from branespace.surfaces.http.contracts.secrets import SecretCommand
...
connection_command: ConnectionCommand | None = None
secret_command: SecretCommand | None = None
```

Modify `branespace/app/server/main.py` to import and wire:

```python
from branespace.app.server.connections import AppConnectionCommand
from branespace.app.server.secrets import AppSecretCommand
...
connection_command=AppConnectionCommand(app_home=app_home, plugin_source_roots=source_roots),
secret_command=AppSecretCommand(app_home=app_home, plugin_source_roots=source_roots),
```

- [ ] **Step 8: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_connections tests.test_http_secrets
```

Expected: OK for contract/schema/server adapter tests that do not need routes yet.

- [ ] **Step 9: Commit**

Run:

```bash
git add branespace/surfaces/http/contracts/connections.py \
  branespace/surfaces/http/contracts/secrets.py \
  branespace/surfaces/http/schemas/connections.py \
  branespace/surfaces/http/schemas/secrets.py \
  branespace/app/server/connections.py \
  branespace/app/server/secrets.py \
  branespace/surfaces/http/contracts/services.py \
  branespace/app/server/main.py \
  tests/test_http_connections.py \
  tests/test_http_secrets.py
git commit -m "Add local HTTP setup contracts"
```

---

### Task 6: Add Connection HTTP Routes

**Files:**
- Create: `branespace/surfaces/http/routes/connections.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Test: `tests/test_http_connections.py`

- [ ] **Step 1: Write failing route tests**

Add tests to `tests/test_http_connections.py`:

```python
def test_post_connection_requires_authority_before_body_parse(self) -> None:
    app = create_asgi_app(services=HttpServices(status_service=FakeStatusService()))
    client = TestClient(app)

    response = client.post(
        "/api/v1/connections",
        content="{not-json",
        headers={"Idempotency-Key": "create-1"},
    )

    self.assertEqual(response.status_code, 503)
```

Add tests for:

```text
missing/invalid authority -> 401 when verifier is configured
missing Idempotency-Key -> 422 before command call
successful POST /api/v1/connections returns 201
duplicate_completed returns 200
idempotency_conflict returns 409
POST /api/v1/connections/{id}/disable calls disable
DELETE /api/v1/connections/{id} calls delete
PUT /api/v1/connection-defaults/global calls default-set
extra request fields return sanitized 422 without input values
```

Use fake `ConnectionCommand` protocol implementations in the test file. They should record received arguments and return bounded projections.

- [ ] **Step 2: Run route tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_connections
```

Expected: route not found.

- [ ] **Step 3: Implement connection routes**

Create `branespace/surfaces/http/routes/connections.py`.

Follow the existing route style from `capability_invocations.py`, but keep body parsing after authority:

```python
router = APIRouter(prefix="/api/v1", tags=["connections"])


@router.post("/connections", response_model=ConnectionCommandResponse)
async def post_connection(
    request: Request,
    services: Annotated[HttpServices, Depends(get_http_services)],
    authorization: Annotated[str | None, Header(alias="Authorization")] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    authority = require_authority(services, authorization)
    validated_key = require_idempotency_key("Idempotency-Key", idempotency_key)
    body = await parse_json_body(request)
    request_model = validate_connection_create_request(body)
    command = require_connection_command(services)
    projection = command.create(
        authority_scope=authority.authority_scope,
        idempotency_key=validated_key,
        connection_type_id=request_model.connection_type_id,
        display_name=request_model.display_name,
        settings=request_model.settings,
        secret_refs=request_model.secret_refs,
    )
    return connection_json_response(projection)
```

Add analogous handlers for update, disable, delete, and default-set.

Shared helpers:

```python
def require_authority(services: HttpServices, authorization: str | None):
    verifier = services.local_http_command_authority_verifier
    if verifier is None:
        raise HTTPException(status_code=503, detail="Local HTTP command authority was not configured.")
    authority = verifier.verify(authorization_header=authorization)
    if not authority.allowed:
        raise HTTPException(status_code=401, detail=authority.reason)
    if authority.authority_scope is None:
        raise HTTPException(status_code=503, detail="Local HTTP command authority scope was not configured.")
    return authority
```

Use sanitized `ValidationError` mapping that does not echo request values.

- [ ] **Step 4: Register router**

Modify `branespace/surfaces/http/application/asgi.py`:

```python
from branespace.surfaces.http.routes.connections import router as connections_router
...
app.include_router(connections_router)
```

- [ ] **Step 5: Run route tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_connections
```

Expected: OK.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/surfaces/http/routes/connections.py \
  branespace/surfaces/http/application/asgi.py \
  tests/test_http_connections.py
git commit -m "Add local HTTP connection routes"
```

---

### Task 7: Add Secret And Onboarding HTTP Routes

**Files:**
- Create: `branespace/surfaces/http/routes/secrets.py`
- Modify: `branespace/surfaces/http/application/asgi.py`
- Test: `tests/test_http_secrets.py`

- [ ] **Step 1: Write failing secret route tests**

Add tests to `tests/test_http_secrets.py`:

```python
def test_secret_store_requires_authority_before_secret_body_parse(self) -> None:
    app = create_asgi_app(services=HttpServices(status_service=FakeStatusService()))
    client = TestClient(app)

    response = client.post(
        "/api/v1/secrets/store",
        json={"secret_ref": "os:shared.openai", "secret_value": "sk-live-not-for-output"},
        headers={"Idempotency-Key": "secret-store-1"},
    )

    self.assertEqual(response.status_code, 503)
    self.assertNotIn("sk-live-not-for-output", response.text)
```

Add tests for:

```text
missing/invalid authority -> 401 without command call
missing Idempotency-Key -> 422 without command call
POST /api/v1/secrets/store returns metadata only
POST /api/v1/secrets/update returns metadata only
POST /api/v1/secrets/delete returns metadata only
POST /api/v1/connections/onboard returns connection metadata only
secret-bearing validation errors do not echo raw secret values
unknown fields are rejected with sanitized errors
duplicate_completed status maps to 200
idempotency_conflict maps to 409
```

Use fake `SecretCommand` implementations that assert received raw secret values are passed only to the command object and never returned.

- [ ] **Step 2: Run route tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_secrets
```

Expected: route not found.

- [ ] **Step 3: Implement secret routes**

Create `branespace/surfaces/http/routes/secrets.py`.

Expose:

```python
POST /api/v1/secrets/store
POST /api/v1/secrets/update
POST /api/v1/secrets/delete
POST /api/v1/connections/onboard
```

Follow the same authority/idempotency/body-parse order as connection routes.

For Pydantic validation failures, return sanitized errors:

```python
def sanitized_validation_errors(exc: ValidationError) -> list[dict[str, object]]:
    return [
        {
            "type": str(error.get("type", "value_error")),
            "loc": sanitized_error_location(error),
            "msg": "Invalid request body." if "secret" in str(error.get("loc", ())).lower() else str(error.get("msg", "Invalid request body.")),
        }
        for error in exc.errors()
    ]
```

Do not echo `input` from Pydantic errors.

- [ ] **Step 4: Register router**

Modify `branespace/surfaces/http/application/asgi.py`:

```python
from branespace.surfaces.http.routes.secrets import router as secrets_router
...
app.include_router(secrets_router)
```

- [ ] **Step 5: Run route tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_secrets
```

Expected: OK.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/surfaces/http/routes/secrets.py \
  branespace/surfaces/http/application/asgi.py \
  tests/test_http_secrets.py
git commit -m "Add local HTTP secret onboarding routes"
```

---

### Task 8: Add Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Write failing ADR-077 architecture guards**

Add a new `LocalHttpConnectionOnboardingArchitectureTests` class with tests:

```python
class LocalHttpConnectionOnboardingArchitectureTests(unittest.TestCase):
    def test_adr_077_is_accepted_before_routes_exist(self) -> None:
        adr = PROJECT_ROOT / "docs/adr/ADR-077-trusted-local-http-connection-onboarding-boundary.md"
        self.assertIn("Accepted", adr.read_text(encoding="utf-8"))

    def test_no_runtime_secret_reads_or_provider_sdks_were_added(self) -> None:
        offenders = text_symbol_references(PROJECT_ROOT / "branespace", ("context.get_secret",))
        self.assertEqual(offenders, [])

    def test_connection_and_secret_routes_do_not_import_forbidden_layers(self) -> None:
        route_paths = (
            PROJECT_ROOT / "branespace/surfaces/http/routes/connections.py",
            PROJECT_ROOT / "branespace/surfaces/http/routes/secrets.py",
        )
        forbidden = (
            "branespace.data_layer",
            "branespace.bootstrap.adapters.secrets",
            "branespace.app.services.plugin_runtime",
            "plugins.",
        )
        offenders = []
        for path in route_paths:
            text = path.read_text(encoding="utf-8")
            offenders.extend((str(path), item) for item in forbidden if item in text)
        self.assertEqual(offenders, [])
```

Add route inventory tests that permit only:

```text
POST /api/v1/connections
PUT /api/v1/connections/{connection_id}
POST /api/v1/connections/{connection_id}/disable
DELETE /api/v1/connections/{connection_id}
PUT /api/v1/connection-defaults/global
POST /api/v1/secrets/store
POST /api/v1/secrets/update
POST /api/v1/secrets/delete
POST /api/v1/connections/onboard
```

Add no generic route assertions:

```python
for forbidden_path in (
    "/api/v1/commands",
    "/api/v1/provider-calls",
    "/api/v1/connection-secret-read",
):
    self.assertNotIn(forbidden_path, all_route_paths)
```

- [ ] **Step 2: Run architecture tests to verify current failures**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: failures until exact route inventory helpers and import guards are adjusted to the new files.

- [ ] **Step 3: Finalize guards against secret leakage in HTTP schemas**

In `tests/test_architecture.py`, add a guard that schemas/routes do not expose secret value fields in response classes:

```python
def test_secret_value_fields_are_request_only(self) -> None:
    response_schema_paths = (
        PROJECT_ROOT / "branespace/surfaces/http/schemas/connections.py",
        PROJECT_ROOT / "branespace/surfaces/http/schemas/secrets.py",
    )
    offenders = []
    for path in response_schema_paths:
        text = path.read_text(encoding="utf-8")
        for class_block in response_class_blocks(text):
            if "secret_value" in class_block or "secret_values" in class_block:
                offenders.append(str(path))
    self.assertEqual(offenders, [])
```

If there is no existing `response_class_blocks` helper, implement a small local helper in the test file that splits on `\nclass ` and checks classes whose names end in `Response`.

- [ ] **Step 4: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: OK.

- [ ] **Step 5: Commit**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard local HTTP setup boundaries"
```

---

### Task 9: End-To-End HTTP Smoke Tests

**Files:**
- Modify: `tests/test_http_connections.py`
- Modify: `tests/test_http_secrets.py`

- [ ] **Step 1: Add end-to-end route tests with real app services**

In `tests/test_http_connections.py`, add a test that builds `create_server_app(...)` with initialized home and plugin roots, then calls `POST /api/v1/connections` with the real authority verifier.

Use the same testing pattern as existing capability invocation HTTP tests to obtain or inject the authority token. If the current app composition does not expose the token, use `create_asgi_app(...)` with a configured `HttpServices` object and real `AppConnectionCommand`.

Assert:

```python
self.assertEqual(response.status_code, 201)
self.assertEqual(response.json()["connection"]["status"], "active")
self.assertNotIn("raw-secret", response.text)
```

In `tests/test_http_secrets.py`, add a combined onboarding smoke test with a fake vault injected through the app-service adapter if needed. If the server adapter does not accept a test vault, keep this as an app-service-level smoke using `onboard_connection_from_local_http` and route-level tests with fakes; do not weaken production composition just for tests.

- [ ] **Step 2: Run HTTP focused tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_http_connections \
  tests.test_http_secrets \
  tests.test_local_http_connections \
  tests.test_local_http_secrets
```

Expected: OK.

- [ ] **Step 3: Commit**

Run:

```bash
git add tests/test_http_connections.py tests/test_http_secrets.py
git commit -m "Verify local HTTP setup commands"
```

---

### Task 10: Final Verification

**Files:**
- No new files unless verification reveals a defect that must be fixed with TDD.

- [ ] **Step 1: Run focused setup and HTTP suites**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_connection_commands \
  tests.test_connection_onboarding \
  tests.test_secret_commands \
  tests.test_local_http_setup_idempotency \
  tests.test_local_http_connections \
  tests.test_local_http_secrets \
  tests.test_http_connections \
  tests.test_http_secrets \
  tests.test_architecture
```

Expected: OK.

- [ ] **Step 2: Run broader HTTP and command suites**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_http_capability_invocations \
  tests.test_http_permission_recovery \
  tests.test_command_idempotency_domain \
  tests.test_command_idempotency_sqlite \
  tests.test_cli
```

Expected: OK.

- [ ] **Step 3: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests
```

Expected: OK.

- [ ] **Step 4: Run lint and formatting checks**

Run:

```bash
.venv/bin/python -m ruff format --check branespace tests
.venv/bin/python -m ruff check branespace tests
git diff --check
```

Expected: all clean.

- [ ] **Step 5: Inspect final status and log**

Run:

```bash
git status --short --branch
git log --oneline -12
```

Expected: clean on the working branch, with the task commits visible.

- [ ] **Step 6: Request final code review**

Use a final subagent reviewer with this prompt:

```text
Review the ADR-077 implementation. Check authority-before-body parsing, idempotency for every admitted mutation route, redacted secret-bearing digests, bounded response projections, local_http event origin, thin HTTP routes, no Web Shell UI, no runtime context.get_secret, no provider SDK behavior, no generic command bus, and no secret value persistence or echoing. Return APPROVED or concrete blocking findings.
```

- [ ] **Step 7: Fix any final review findings with TDD**

For each finding:

1. add or adjust a failing regression test;
2. run it and verify it fails for the expected reason;
3. implement the minimal fix;
4. run the regression and focused suite;
5. commit the fix.

- [ ] **Step 8: Final report**

Report:

```text
commits created
focused tests run
full suite result
ruff result
git status
final reviewer status
```

Do not claim completion without fresh verification output from this task.
