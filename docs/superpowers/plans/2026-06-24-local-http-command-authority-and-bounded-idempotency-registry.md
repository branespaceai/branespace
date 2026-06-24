# Local HTTP Command Authority And Bounded Idempotency Registry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-040's prerequisite primitives for future mutating HTTP commands: host-owned local HTTP command authority and a bounded SQLite idempotency registry.

**Architecture:** The first slice adds no mutating HTTP route and does not enable `local.http` for provider invocation. Authority validation stays as pure app-service code wired by app/server composition, while idempotency is a pure kernel contract plus one SQLite data-layer registry with opportunistic pruning during registry access. The implementation uses deterministic functions and state transitions, not background workers, schedulers, loops, or maintenance daemons.

**Tech Stack:** Python dataclasses/enums/protocols, SQLite forward migration, existing command policy conventions, FastAPI app composition tests without route mutation, `unittest`, ruff.

---

### File Structure

- Modify `branespace/kernel/domain/commands.py`: add `LOCAL_HTTP_COMMAND_ORIGIN = "local.http"` as a trusted composition origin constant only; do not add it to invocation command descriptors.
- Create `branespace/kernel/domain/http_command_authority.py`: pure authority decision DTO and validation helpers with no token storage.
- Create `branespace/app/services/http_command_authority/__init__.py`: export the authority verifier service.
- Create `branespace/app/services/http_command_authority/service.py`: parse `Authorization: Bearer <token>`, compare with `hmac.compare_digest`, and return bounded decisions without exposing token values.
- Modify `branespace/surfaces/http/contracts/services.py`: add a small protocol field for a future authority verifier; keep contracts framework-neutral and adapter-neutral.
- Modify `branespace/app/server/main.py`: generate or accept a host-owned process-local authority token and wire a verifier into `HttpServices`; do not expose the token in routes or status.
- Create `branespace/kernel/domain/command_idempotency.py`: pure idempotency scope, record, state, reservation result, key validation, and canonical request digest contracts.
- Create `branespace/kernel/ports/command_idempotency.py`: registry protocol for reserve/update operations.
- Create `branespace/data_layer/sqlite/migrations/0004_command_idempotency.sql`: bounded operational table for duplicate suppression.
- Create `branespace/data_layer/sqlite/command_idempotency/__init__.py`: package marker and exports.
- Create `branespace/data_layer/sqlite/command_idempotency/store.py`: SQLite registry with atomic reservation, duplicate classification, bounded updates, and opportunistic expiration pruning inside registry access.
- Create `branespace/app/services/command_idempotency/__init__.py`: export internal transport-neutral idempotency operations.
- Create `branespace/app/services/command_idempotency/commands.py`: internal app-service composition around existing-home SQLite access; no HTTP route and no command admission change.
- Modify `tests/test_command_policy.py`: prove the `local.http` constant is valid but still denied unless a descriptor explicitly allows it.
- Create `tests/test_http_command_authority.py`: authority parsing, validation, compare, and server wiring tests.
- Create `tests/test_command_idempotency_domain.py`: pure scope/digest/state validation tests.
- Create `tests/test_command_idempotency_sqlite.py`: migration/store/app-service tests for reservation, conflict, duplicate, completion, pruning, no payload persistence, and missing database behavior.
- Modify `tests/test_database.py`: include migration `0004` and the new table in schema expectations; add direct-write schema guard tests.
- Modify `tests/test_architecture.py`: prove HTTP remains read-only and idempotency cleanup has no background worker/scheduler machinery.

### Task 1: Local HTTP Origin And Authority Verification

**Files:**
- Modify: `branespace/kernel/domain/commands.py`
- Create: `branespace/kernel/domain/http_command_authority.py`
- Create: `branespace/app/services/http_command_authority/__init__.py`
- Create: `branespace/app/services/http_command_authority/service.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/app/server/main.py`
- Modify: `tests/test_command_policy.py`
- Create: `tests/test_http_command_authority.py`

- [ ] **Step 1: Write failing command-origin and authority tests**

Create `tests/test_http_command_authority.py` with:

```python
from __future__ import annotations

import unittest

from branespace.app.services.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    bearer_token_from_authorization_header,
    generate_local_http_command_authority_token,
)
from branespace.app.server.main import create_server_app
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.kernel.domain.http_command_authority import (
    LocalHttpCommandAuthorityValidationError,
)


class LocalHttpCommandAuthorityTests(unittest.TestCase):
    def test_bearer_token_parser_accepts_only_authorization_header(self) -> None:
        self.assertEqual(
            bearer_token_from_authorization_header("Bearer local-secret"),
            "local-secret",
        )
        invalid_headers = (
            None,
            "",
            " ",
            "Basic local-secret",
            "Bearer",
            "Bearer ",
            "Bearer  padded",
            "Bearer padded ",
            "Bearer two words",
            "bearer local-secret",
            "Bearer\tlocal-secret",
        )
        for header in invalid_headers:
            with self.subTest(header=header), self.assertRaises(
                LocalHttpCommandAuthorityValidationError,
            ):
                bearer_token_from_authorization_header(header)

    def test_verifier_allows_only_matching_bearer_token_without_exposing_secret(self) -> None:
        verifier = LocalHttpCommandAuthorityVerifier(
            expected_token="local-secret",
            authority_scope="app_home:/tmp/branespace",
        )

        allowed = verifier.verify(authorization_header="Bearer local-secret")
        denied = verifier.verify(authorization_header="Bearer wrong-secret")

        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.reason, "local HTTP command authority accepted.")
        self.assertEqual(allowed.authority_scope, "app_home:/tmp/branespace")
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.reason, "local HTTP command authority rejected.")
        self.assertIsNone(denied.authority_scope)
        self.assertNotIn("local-secret", repr(verifier))
        self.assertNotIn("wrong-secret", repr(denied))

    def test_generated_authority_token_is_non_empty_and_unpadded(self) -> None:
        token = generate_local_http_command_authority_token()

        self.assertIsInstance(token, str)
        self.assertEqual(token, token.strip())
        self.assertGreaterEqual(len(token), 32)

    def test_server_composes_authority_verifier_without_exposing_mutation_route(self) -> None:
        with self.subTest("server authority verifier"):
            import tempfile
            from pathlib import Path

            with tempfile.TemporaryDirectory() as tmpdir:
                app_home = ensure_home(Path(tmpdir) / ".branespace")
                initialize_database(app_home)
                app = create_server_app(
                    app_home=app_home,
                    local_http_command_authority_token="local-secret",
                )

                verifier = app.state.services.local_http_command_authority_verifier
                decision = verifier.verify(authorization_header="Bearer local-secret")

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.authority_scope, f"app_home:{app_home}")
        route_methods = {
            method
            for route in app.routes
            for method in getattr(route, "methods", set())
        }
        self.assertNotIn("POST", route_methods)
        self.assertNotIn("PUT", route_methods)
        self.assertNotIn("PATCH", route_methods)
        self.assertNotIn("DELETE", route_methods)


if __name__ == "__main__":
    unittest.main()
```

Add this test to `tests/test_command_policy.py`:

```python
    def test_local_http_origin_constant_is_valid_but_not_implicitly_allowed(self) -> None:
        from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN

        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.capability_invocations.invoke",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(
                command_name="kernel.capability_invocations.invoke",
                origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.origin, "local.http")
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_command_authority tests.test_command_policy.CommandPolicyTests.test_local_http_origin_constant_is_valid_but_not_implicitly_allowed
```

Expected: fail because the authority modules and `LOCAL_HTTP_COMMAND_ORIGIN` do not exist.

- [ ] **Step 3: Add local HTTP origin constant**

In `branespace/kernel/domain/commands.py`, add below `LOCAL_CLI_COMMAND_ORIGIN`:

```python
LOCAL_HTTP_COMMAND_ORIGIN = "local.http"
```

- [ ] **Step 4: Add pure authority decision DTO**

Create `branespace/kernel/domain/http_command_authority.py`:

```python
from __future__ import annotations

from dataclasses import dataclass


class LocalHttpCommandAuthorityValidationError(ValueError):
    """Raised when local HTTP authority input violates invariants."""


@dataclass(frozen=True)
class LocalHttpCommandAuthorityDecision:
    allowed: bool
    reason: str
    authority_scope: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.allowed, bool):
            raise LocalHttpCommandAuthorityValidationError("allowed must be a bool.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        if self.authority_scope is not None:
            object.__setattr__(
                self,
                "authority_scope",
                require_non_empty("authority_scope", self.authority_scope),
            )


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise LocalHttpCommandAuthorityValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise LocalHttpCommandAuthorityValidationError(
            f"{field_name} must not be empty or padded."
        )
    return value
```

- [ ] **Step 5: Add authority verifier app service**

Create `branespace/app/services/http_command_authority/service.py`:

```python
from __future__ import annotations

import hmac
import secrets

from branespace.kernel.domain.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
    LocalHttpCommandAuthorityValidationError,
    require_non_empty,
)

AUTHORIZATION_BEARER_PREFIX = "Bearer "
LOCAL_HTTP_COMMAND_AUTHORITY_TOKEN_BYTES = 32


class LocalHttpCommandAuthorityVerifier:
    def __init__(self, *, expected_token: str, authority_scope: str) -> None:
        self._expected_token = require_non_empty("expected_token", expected_token)
        self._authority_scope = require_non_empty("authority_scope", authority_scope)

    @property
    def authority_scope(self) -> str:
        return self._authority_scope

    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision:
        try:
            candidate_token = bearer_token_from_authorization_header(authorization_header)
        except LocalHttpCommandAuthorityValidationError:
            return LocalHttpCommandAuthorityDecision(
                allowed=False,
                reason="local HTTP command authority rejected.",
            )

        if not hmac.compare_digest(candidate_token, self._expected_token):
            return LocalHttpCommandAuthorityDecision(
                allowed=False,
                reason="local HTTP command authority rejected.",
            )

        return LocalHttpCommandAuthorityDecision(
            allowed=True,
            reason="local HTTP command authority accepted.",
            authority_scope=self._authority_scope,
        )


def bearer_token_from_authorization_header(value: str | None) -> str:
    if not isinstance(value, str):
        raise LocalHttpCommandAuthorityValidationError(
            "authorization header must be a string."
        )
    if not value.startswith(AUTHORIZATION_BEARER_PREFIX):
        raise LocalHttpCommandAuthorityValidationError(
            "authorization header must use Bearer scheme."
        )
    token = value.removeprefix(AUTHORIZATION_BEARER_PREFIX)
    if token != token.strip() or not token or any(character.isspace() for character in token):
        raise LocalHttpCommandAuthorityValidationError(
            "bearer token must not be empty, padded, or contain whitespace."
        )
    return token


def generate_local_http_command_authority_token() -> str:
    return secrets.token_urlsafe(LOCAL_HTTP_COMMAND_AUTHORITY_TOKEN_BYTES)
```

Create `branespace/app/services/http_command_authority/__init__.py`:

```python
from __future__ import annotations

from .service import (
    LocalHttpCommandAuthorityVerifier,
    bearer_token_from_authorization_header,
    generate_local_http_command_authority_token,
)

__all__ = [
    "LocalHttpCommandAuthorityVerifier",
    "bearer_token_from_authorization_header",
    "generate_local_http_command_authority_token",
]
```

- [ ] **Step 6: Wire verifier through HTTP service contracts and app/server composition**

In `branespace/surfaces/http/contracts/services.py`, add:

```python
from branespace.kernel.domain.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
```

Add protocol:

```python
class LocalHttpCommandAuthorityVerifier(Protocol):
    @property
    def authority_scope(self) -> str: ...

    def verify(self, *, authorization_header: str | None) -> LocalHttpCommandAuthorityDecision: ...
```

Add field to `HttpServices`:

```python
    local_http_command_authority_verifier: LocalHttpCommandAuthorityVerifier | None = None
```

In `branespace/app/server/main.py`, import:

```python
from branespace.app.services.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
    generate_local_http_command_authority_token,
)
```

Update `create_server_app` signature:

```python
def create_server_app(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[str | Path] = (),
    local_http_command_authority_token: str | None = None,
) -> Any:
```

Create the verifier before `HttpServices(...)`:

```python
    authority_token = (
        generate_local_http_command_authority_token()
        if local_http_command_authority_token is None
        else local_http_command_authority_token
    )
    local_http_command_authority_verifier = LocalHttpCommandAuthorityVerifier(
        expected_token=authority_token,
        authority_scope=f"app_home:{app_home}",
    )
```

Pass it into `HttpServices(...)`:

```python
        local_http_command_authority_verifier=local_http_command_authority_verifier,
```

Do not add a CLI option, status field, route response, or log output for the token.

- [ ] **Step 7: Run focused tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_command_authority tests.test_command_policy.CommandPolicyTests.test_local_http_origin_constant_is_valid_but_not_implicitly_allowed
```

Expected: pass.

- [ ] **Step 8: Commit authority primitive**

Run:

```bash
git add branespace/kernel/domain/commands.py branespace/kernel/domain/http_command_authority.py branespace/app/services/http_command_authority branespace/surfaces/http/contracts/services.py branespace/app/server/main.py tests/test_command_policy.py tests/test_http_command_authority.py
git commit -m "Add local HTTP command authority primitive"
```

Expected: commit succeeds. HTTP still has no mutating routes.

### Task 2: Pure Idempotency Domain Contracts

**Files:**
- Create: `branespace/kernel/domain/command_idempotency.py`
- Create: `branespace/kernel/ports/command_idempotency.py`
- Create: `tests/test_command_idempotency_domain.py`

- [ ] **Step 1: Write failing domain tests**

Create `tests/test_command_idempotency_domain.py`:

```python
from __future__ import annotations

import math
import unittest

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN


class CommandIdempotencyDomainTests(unittest.TestCase):
    def test_scope_requires_non_empty_unpadded_required_fields(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "command_name"):
            CommandIdempotencyScope(
                command_name=" ",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="app_home:/tmp/branespace",
            )
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "authority_scope"):
            CommandIdempotencyScope(
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope=" app_home:/tmp/branespace ",
            )

    def test_optional_scope_fields_must_be_non_empty_when_present(self) -> None:
        with self.assertRaisesRegex(CommandIdempotencyValidationError, "caller_plugin_id"):
            CommandIdempotencyScope(
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                authority_scope="app_home:/tmp/branespace",
                caller_plugin_id="",
            )

    def test_idempotency_key_is_a_bounded_unpadded_string(self) -> None:
        self.assertEqual(validate_idempotency_key("abc-123"), "abc-123")
        for key in ("", " ", " padded ", "a" * 129):
            with self.subTest(key=key), self.assertRaises(CommandIdempotencyValidationError):
                validate_idempotency_key(key)

    def test_request_digest_is_canonical_and_rejects_non_json_payload(self) -> None:
        scope = CommandIdempotencyScope(
            command_name="kernel.capability_invocations.invoke",
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope="app_home:/tmp/branespace",
            caller_plugin_id="ai.branespace.system.caller_probe",
            capability_name="system.provider_probe.observe",
        )

        first = command_idempotency_request_digest(
            scope=scope,
            payload={"b": [2, 1], "a": {"nested": True}},
        )
        second = command_idempotency_request_digest(
            scope=scope,
            payload={"a": {"nested": True}, "b": [2, 1]},
        )

        self.assertEqual(first, second)
        self.assertTrue(first.startswith("sha256:"))
        with self.assertRaises(CommandIdempotencyValidationError):
            command_idempotency_request_digest(scope=scope, payload={"bad": math.nan})

    def test_states_are_exact_operational_values(self) -> None:
        self.assertEqual(CommandIdempotencyRecordState.IN_PROGRESS.value, "in_progress")
        self.assertEqual(CommandIdempotencyRecordState.COMPLETED.value, "completed")
        self.assertEqual(CommandIdempotencyRecordState.FAILED.value, "failed")
        self.assertEqual(CommandIdempotencyReservationState.RESERVED.value, "reserved")
        self.assertEqual(
            CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS.value,
            "duplicate_in_progress",
        )
        self.assertEqual(CommandIdempotencyReservationState.CONFLICT.value, "conflict")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run domain tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_command_idempotency_domain
```

Expected: fail because `branespace.kernel.domain.command_idempotency` does not exist.

- [ ] **Step 3: Add pure idempotency domain module**

Create `branespace/kernel/domain/command_idempotency.py`:

```python
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    to_json_compatible,
)

MAX_IDEMPOTENCY_KEY_LENGTH = 128


class CommandIdempotencyValidationError(ValueError):
    """Raised when command idempotency data violates invariants."""


class CommandIdempotencyRecordState(str, Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class CommandIdempotencyReservationState(str, Enum):
    RESERVED = "reserved"
    DUPLICATE_IN_PROGRESS = "duplicate_in_progress"
    DUPLICATE_COMPLETED = "duplicate_completed"
    DUPLICATE_FAILED = "duplicate_failed"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class CommandIdempotencyScope:
    command_name: str
    command_origin: str
    authority_scope: str
    caller_plugin_id: str | None = None
    capability_name: str | None = None
    requested_provider_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "command_name", require_non_empty("command_name", self.command_name))
        object.__setattr__(
            self,
            "command_origin",
            require_non_empty("command_origin", self.command_origin),
        )
        object.__setattr__(
            self,
            "authority_scope",
            require_non_empty("authority_scope", self.authority_scope),
        )
        for field_name in ("caller_plugin_id", "capability_name", "requested_provider_id"):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, require_non_empty(field_name, value))


@dataclass(frozen=True)
class CommandIdempotencyRecord:
    scope: CommandIdempotencyScope
    idempotency_key: str
    request_digest: str
    state: CommandIdempotencyRecordState
    selected_provider_id: str | None
    invocation_id: str | None
    trace_event_id: str | None
    trace_event_sequence: int | None
    failure_category: str | None
    failure_reason: str | None
    created_at: str
    updated_at: str
    expires_at: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "idempotency_key",
            validate_idempotency_key(self.idempotency_key),
        )
        object.__setattr__(
            self,
            "request_digest",
            validate_digest(self.request_digest),
        )
        if not isinstance(self.state, CommandIdempotencyRecordState):
            object.__setattr__(self, "state", CommandIdempotencyRecordState(self.state))
        for field_name in (
            "selected_provider_id",
            "invocation_id",
            "trace_event_id",
            "failure_category",
            "failure_reason",
        ):
            value = getattr(self, field_name)
            if value is not None:
                object.__setattr__(self, field_name, require_non_empty(field_name, value))
        if self.trace_event_sequence is not None and self.trace_event_sequence < 1:
            raise CommandIdempotencyValidationError("trace_event_sequence must be positive.")
        for field_name in ("created_at", "updated_at", "expires_at"):
            object.__setattr__(self, field_name, require_non_empty(field_name, getattr(self, field_name)))


@dataclass(frozen=True)
class CommandIdempotencyReservationResult:
    state: CommandIdempotencyReservationState
    record: CommandIdempotencyRecord | None
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.state, CommandIdempotencyReservationState):
            object.__setattr__(self, "state", CommandIdempotencyReservationState(self.state))
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))


def command_idempotency_request_digest(
    *,
    scope: CommandIdempotencyScope,
    payload: Mapping[str, Any],
) -> str:
    if not isinstance(scope, CommandIdempotencyScope):
        raise CommandIdempotencyValidationError("scope must be a CommandIdempotencyScope.")
    try:
        compatible_payload = to_json_compatible(payload)
    except JsonValueValidationError as exc:
        raise CommandIdempotencyValidationError(
            f"payload must be JSON-compatible: {exc}"
        ) from exc
    if not isinstance(compatible_payload, dict):
        raise CommandIdempotencyValidationError("payload must be a JSON object.")
    canonical = json.dumps(
        {
            "scope": {
                "command_name": scope.command_name,
                "command_origin": scope.command_origin,
                "authority_scope": scope.authority_scope,
                "caller_plugin_id": scope.caller_plugin_id,
                "capability_name": scope.capability_name,
                "requested_provider_id": scope.requested_provider_id,
            },
            "payload": compatible_payload,
        },
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def validate_idempotency_key(value: str) -> str:
    normalized = require_non_empty("idempotency_key", value)
    if len(normalized) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise CommandIdempotencyValidationError("idempotency_key is too long.")
    return normalized


def validate_digest(value: str) -> str:
    normalized = require_non_empty("request_digest", value)
    if not normalized.startswith("sha256:"):
        raise CommandIdempotencyValidationError("request_digest must start with sha256:.")
    return normalized


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise CommandIdempotencyValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CommandIdempotencyValidationError(
            f"{field_name} must not be empty or padded."
        )
    return value
```

- [ ] **Step 4: Add idempotency registry port**

Create `branespace/kernel/ports/command_idempotency.py`:

```python
from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyScope,
)


class CommandIdempotencyRegistry(Protocol):
    def reserve(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        request_digest: str,
        now: str,
        expires_at: str,
    ) -> CommandIdempotencyReservationResult: ...

    def complete(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        trace_event_id: str | None,
        trace_event_sequence: int | None,
        now: str,
    ) -> CommandIdempotencyRecord: ...

    def fail(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        failure_category: str,
        failure_reason: str,
        now: str,
    ) -> CommandIdempotencyRecord: ...
```

- [ ] **Step 5: Run domain tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_command_idempotency_domain
```

Expected: pass.

- [ ] **Step 6: Commit domain contracts**

Run:

```bash
git add branespace/kernel/domain/command_idempotency.py branespace/kernel/ports/command_idempotency.py tests/test_command_idempotency_domain.py
git commit -m "Add command idempotency domain contracts"
```

Expected: commit succeeds.

### Task 3: SQLite Idempotency Registry With Opportunistic Pruning

**Files:**
- Create: `branespace/data_layer/sqlite/migrations/0004_command_idempotency.sql`
- Create: `branespace/data_layer/sqlite/command_idempotency/__init__.py`
- Create: `branespace/data_layer/sqlite/command_idempotency/store.py`
- Modify: `tests/test_database.py`
- Create: `tests/test_command_idempotency_sqlite.py`

- [ ] **Step 1: Write failing database and registry tests**

In `tests/test_database.py`, update expected schema in `test_initialize_database_creates_kernel_schema` to include `"command_idempotency"` and expected migrations to `["0001", "0002", "0003", "0004"]`. Also update `test_initialize_database_is_idempotent` expected migration count to `4` and versions to `["0001", "0002", "0003", "0004"]`.

Add a direct-write schema test to `tests/test_database.py`:

```python
    def test_command_idempotency_schema_rejects_invalid_direct_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            valid_insert = """
                INSERT INTO command_idempotency (
                    command_name,
                    command_origin,
                    authority_scope,
                    caller_plugin_id,
                    capability_name,
                    requested_provider_id,
                    idempotency_key,
                    request_digest,
                    state,
                    expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """
            with closing(connect_database(database_path(app_home))) as connection:
                invalid_writes = (
                    (
                        "command name must not be padded",
                        (
                            " kernel.capability_invocations.invoke ",
                            "local.http",
                            "app_home:/tmp/branespace",
                            "caller",
                            "capability",
                            "",
                            "key-1",
                            "sha256:" + "a" * 64,
                            "in_progress",
                            "2026-06-25T00:00:00.000Z",
                        ),
                    ),
                    (
                        "state must be supported",
                        (
                            "kernel.capability_invocations.invoke",
                            "local.http",
                            "app_home:/tmp/branespace",
                            "caller",
                            "capability",
                            "",
                            "key-1",
                            "sha256:" + "a" * 64,
                            "unknown",
                            "2026-06-25T00:00:00.000Z",
                        ),
                    ),
                    (
                        "idempotency key must not be blank",
                        (
                            "kernel.capability_invocations.invoke",
                            "local.http",
                            "app_home:/tmp/branespace",
                            "caller",
                            "capability",
                            "",
                            "   ",
                            "sha256:" + "a" * 64,
                            "in_progress",
                            "2026-06-25T00:00:00.000Z",
                        ),
                    ),
                )

                for description, values in invalid_writes:
                    with (
                        self.subTest(description=description),
                        self.assertRaises(sqlite3.IntegrityError),
                    ):
                        connection.execute(valid_insert, values)
```

Create `tests/test_command_idempotency_sqlite.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.commands import LOCAL_HTTP_COMMAND_ORIGIN


class SQLiteCommandIdempotencyRegistryTests(unittest.TestCase):
    def test_reserve_creates_in_progress_record_without_payload_columns(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            digest = command_idempotency_request_digest(scope=scope, payload={"prompt": "hi"})

            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                result = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-25T10:00:00.000Z",
                )
                columns = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA table_info(command_idempotency)"
                    ).fetchall()
                }

        self.assertEqual(result.state, CommandIdempotencyReservationState.RESERVED)
        self.assertIsNotNone(result.record)
        self.assertEqual(result.record.state, CommandIdempotencyRecordState.IN_PROGRESS)
        self.assertNotIn("payload", columns)
        self.assertNotIn("response", columns)
        self.assertNotIn("token", columns)

    def test_duplicate_same_request_is_classified_without_new_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            digest = command_idempotency_request_digest(scope=scope, payload={})
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                first = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-25T10:00:00.000Z",
                )
                second = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    now="2026-06-24T10:00:01.000Z",
                    expires_at="2026-06-25T10:00:01.000Z",
                )
                row_count = connection.execute(
                    "SELECT COUNT(*) FROM command_idempotency"
                ).fetchone()[0]

        self.assertEqual(first.state, CommandIdempotencyReservationState.RESERVED)
        self.assertEqual(second.state, CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS)
        self.assertEqual(row_count, 1)

    def test_same_key_different_request_is_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            first_digest = command_idempotency_request_digest(scope=scope, payload={"value": 1})
            second_digest = command_idempotency_request_digest(scope=scope, payload={"value": 2})
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=first_digest,
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-25T10:00:00.000Z",
                )
                conflict = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=second_digest,
                    now="2026-06-24T10:00:01.000Z",
                    expires_at="2026-06-25T10:00:01.000Z",
                )

        self.assertEqual(conflict.state, CommandIdempotencyReservationState.CONFLICT)
        self.assertEqual(conflict.reason, "idempotency key reused for different request.")

    def test_complete_then_duplicate_returns_bounded_completed_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            digest = command_idempotency_request_digest(scope=scope, payload={})
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-25T10:00:00.000Z",
                )
                completed = registry.complete(
                    scope=scope,
                    idempotency_key="request-1",
                    selected_provider_id="provider.default",
                    invocation_id="invocation-1",
                    trace_event_id="event-1",
                    trace_event_sequence=7,
                    now="2026-06-24T10:00:02.000Z",
                )
                duplicate = registry.reserve(
                    scope=scope,
                    idempotency_key="request-1",
                    request_digest=digest,
                    now="2026-06-24T10:00:03.000Z",
                    expires_at="2026-06-25T10:00:03.000Z",
                )

        self.assertEqual(completed.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(duplicate.state, CommandIdempotencyReservationState.DUPLICATE_COMPLETED)
        self.assertEqual(duplicate.record.invocation_id, "invocation-1")
        self.assertEqual(duplicate.record.trace_event_sequence, 7)

    def test_reserve_prunes_expired_records_opportunistically(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            digest = command_idempotency_request_digest(scope=scope, payload={})
            with closing(connect_database(database_path(app_home))) as connection:
                registry = SQLiteCommandIdempotencyRegistry(connection)
                registry.reserve(
                    scope=scope,
                    idempotency_key="expired",
                    request_digest=digest,
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-24T10:00:01.000Z",
                )
                registry.reserve(
                    scope=scope,
                    idempotency_key="fresh",
                    request_digest=digest,
                    now="2026-06-24T10:00:02.000Z",
                    expires_at="2026-06-25T10:00:02.000Z",
                )
                keys = [
                    row["idempotency_key"]
                    for row in connection.execute(
                        "SELECT idempotency_key FROM command_idempotency ORDER BY idempotency_key"
                    ).fetchall()
                ]

        self.assertEqual(keys, ["fresh"])


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def fixture_scope() -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope="app_home:/tmp/branespace",
        caller_plugin_id="ai.branespace.system.caller_probe",
        capability_name="system.provider_probe.observe",
        requested_provider_id=None,
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_database.DatabaseInitializationTests.test_initialize_database_creates_kernel_schema tests.test_database.DatabaseInitializationTests.test_initialize_database_is_idempotent tests.test_database.DatabaseInitializationTests.test_command_idempotency_schema_rejects_invalid_direct_writes tests.test_command_idempotency_sqlite
```

Expected: fail because migration `0004` and SQLite registry do not exist.

- [ ] **Step 3: Add SQLite migration**

Create `branespace/data_layer/sqlite/migrations/0004_command_idempotency.sql`:

```sql
CREATE TABLE command_idempotency (
    command_name TEXT NOT NULL CHECK (
        length(trim(command_name)) > 0
        AND command_name = trim(command_name)
    ),
    command_origin TEXT NOT NULL CHECK (
        length(trim(command_origin)) > 0
        AND command_origin = trim(command_origin)
    ),
    authority_scope TEXT NOT NULL CHECK (
        length(trim(authority_scope)) > 0
        AND authority_scope = trim(authority_scope)
    ),
    caller_plugin_id TEXT NOT NULL DEFAULT '' CHECK (
        caller_plugin_id = ''
        OR (
            length(trim(caller_plugin_id)) > 0
            AND caller_plugin_id = trim(caller_plugin_id)
        )
    ),
    capability_name TEXT NOT NULL DEFAULT '' CHECK (
        capability_name = ''
        OR (
            length(trim(capability_name)) > 0
            AND capability_name = trim(capability_name)
        )
    ),
    requested_provider_id TEXT NOT NULL DEFAULT '' CHECK (
        requested_provider_id = ''
        OR (
            length(trim(requested_provider_id)) > 0
            AND requested_provider_id = trim(requested_provider_id)
        )
    ),
    idempotency_key TEXT NOT NULL CHECK (
        length(trim(idempotency_key)) > 0
        AND idempotency_key = trim(idempotency_key)
        AND length(idempotency_key) <= 128
    ),
    request_digest TEXT NOT NULL CHECK (
        length(trim(request_digest)) > 0
        AND request_digest = trim(request_digest)
        AND substr(request_digest, 1, 7) = 'sha256:'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('in_progress', 'completed', 'failed')
    ),
    selected_provider_id TEXT NOT NULL DEFAULT '' CHECK (
        selected_provider_id = ''
        OR (
            length(trim(selected_provider_id)) > 0
            AND selected_provider_id = trim(selected_provider_id)
        )
    ),
    invocation_id TEXT NOT NULL DEFAULT '' CHECK (
        invocation_id = ''
        OR (
            length(trim(invocation_id)) > 0
            AND invocation_id = trim(invocation_id)
        )
    ),
    trace_event_id TEXT NOT NULL DEFAULT '' CHECK (
        trace_event_id = ''
        OR (
            length(trim(trace_event_id)) > 0
            AND trace_event_id = trim(trace_event_id)
        )
    ),
    trace_event_sequence INTEGER CHECK (
        trace_event_sequence IS NULL OR trace_event_sequence > 0
    ),
    failure_category TEXT NOT NULL DEFAULT '' CHECK (
        failure_category = ''
        OR (
            length(trim(failure_category)) > 0
            AND failure_category = trim(failure_category)
        )
    ),
    failure_reason TEXT NOT NULL DEFAULT '' CHECK (
        failure_reason = ''
        OR (
            length(trim(failure_reason)) > 0
            AND failure_reason = trim(failure_reason)
        )
    ),
    created_at TEXT NOT NULL CHECK (
        length(trim(created_at)) > 0
        AND created_at = trim(created_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL CHECK (
        length(trim(updated_at)) > 0
        AND updated_at = trim(updated_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    expires_at TEXT NOT NULL CHECK (
        length(trim(expires_at)) > 0
        AND expires_at = trim(expires_at)
    ),
    PRIMARY KEY (
        command_name,
        command_origin,
        authority_scope,
        caller_plugin_id,
        capability_name,
        requested_provider_id,
        idempotency_key
    )
);

CREATE INDEX command_idempotency_expires_at_idx
ON command_idempotency (expires_at);

CREATE INDEX command_idempotency_state_idx
ON command_idempotency (state, updated_at);
```

- [ ] **Step 4: Add SQLite registry implementation**

Create `branespace/data_layer/sqlite/command_idempotency/__init__.py`:

```python
from __future__ import annotations

from .store import SQLiteCommandIdempotencyRegistry

__all__ = ["SQLiteCommandIdempotencyRegistry"]
```

Create `branespace/data_layer/sqlite/command_idempotency/store.py` with the complete implementation:

```python
from __future__ import annotations

import sqlite3

from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    CommandIdempotencyValidationError,
    require_non_empty,
    validate_digest,
    validate_idempotency_key,
)


class SQLiteCommandIdempotencyRegistry:
    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def reserve(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        request_digest: str,
        now: str,
        expires_at: str,
    ) -> CommandIdempotencyReservationResult:
        normalized_key = validate_idempotency_key(idempotency_key)
        normalized_digest = validate_digest(request_digest)
        normalized_now = require_non_empty("now", now)
        normalized_expires_at = require_non_empty("expires_at", expires_at)
        self._prune_expired(now=normalized_now)
        try:
            self._connection.execute(
                """
                INSERT INTO command_idempotency (
                    command_name,
                    command_origin,
                    authority_scope,
                    caller_plugin_id,
                    capability_name,
                    requested_provider_id,
                    idempotency_key,
                    request_digest,
                    state,
                    created_at,
                    updated_at,
                    expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scope.command_name,
                    scope.command_origin,
                    scope.authority_scope,
                    optional_to_db(scope.caller_plugin_id),
                    optional_to_db(scope.capability_name),
                    optional_to_db(scope.requested_provider_id),
                    normalized_key,
                    normalized_digest,
                    CommandIdempotencyRecordState.IN_PROGRESS.value,
                    normalized_now,
                    normalized_now,
                    normalized_expires_at,
                ),
            )
        except sqlite3.IntegrityError:
            existing = self.get(scope=scope, idempotency_key=normalized_key)
            if existing is None:
                raise
            if existing.request_digest != normalized_digest:
                return CommandIdempotencyReservationResult(
                    state=CommandIdempotencyReservationState.CONFLICT,
                    record=existing,
                    reason="idempotency key reused for different request.",
                )
            return CommandIdempotencyReservationResult(
                state=reservation_state_for_record(existing),
                record=existing,
                reason="idempotency key already has matching request.",
            )

        record = self._required_record(scope=scope, idempotency_key=normalized_key)
        return CommandIdempotencyReservationResult(
            state=CommandIdempotencyReservationState.RESERVED,
            record=record,
            reason="idempotency record reserved.",
        )

    def complete(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        selected_provider_id: str | None,
        invocation_id: str | None,
        trace_event_id: str | None,
        trace_event_sequence: int | None,
        now: str,
    ) -> CommandIdempotencyRecord:
        normalized_key = validate_idempotency_key(idempotency_key)
        normalized_now = require_non_empty("now", now)
        self._connection.execute(
            """
            UPDATE command_idempotency
            SET state = ?,
                selected_provider_id = ?,
                invocation_id = ?,
                trace_event_id = ?,
                trace_event_sequence = ?,
                failure_category = '',
                failure_reason = '',
                updated_at = ?
            WHERE command_name = ?
                AND command_origin = ?
                AND authority_scope = ?
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (
                CommandIdempotencyRecordState.COMPLETED.value,
                optional_to_db(selected_provider_id),
                optional_to_db(invocation_id),
                optional_to_db(trace_event_id),
                trace_event_sequence,
                normalized_now,
                scope.command_name,
                scope.command_origin,
                scope.authority_scope,
                optional_to_db(scope.caller_plugin_id),
                optional_to_db(scope.capability_name),
                optional_to_db(scope.requested_provider_id),
                normalized_key,
            ),
        )
        return self._required_record(scope=scope, idempotency_key=normalized_key)

    def fail(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
        failure_category: str,
        failure_reason: str,
        now: str,
    ) -> CommandIdempotencyRecord:
        normalized_key = validate_idempotency_key(idempotency_key)
        normalized_category = require_non_empty("failure_category", failure_category)
        normalized_reason = require_non_empty("failure_reason", failure_reason)
        normalized_now = require_non_empty("now", now)
        self._connection.execute(
            """
            UPDATE command_idempotency
            SET state = ?,
                failure_category = ?,
                failure_reason = ?,
                updated_at = ?
            WHERE command_name = ?
                AND command_origin = ?
                AND authority_scope = ?
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (
                CommandIdempotencyRecordState.FAILED.value,
                normalized_category,
                normalized_reason,
                normalized_now,
                scope.command_name,
                scope.command_origin,
                scope.authority_scope,
                optional_to_db(scope.caller_plugin_id),
                optional_to_db(scope.capability_name),
                optional_to_db(scope.requested_provider_id),
                normalized_key,
            ),
        )
        return self._required_record(scope=scope, idempotency_key=normalized_key)

    def get(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
    ) -> CommandIdempotencyRecord | None:
        normalized_key = validate_idempotency_key(idempotency_key)
        row = self._connection.execute(
            """
            SELECT *
            FROM command_idempotency
            WHERE command_name = ?
                AND command_origin = ?
                AND authority_scope = ?
                AND caller_plugin_id = ?
                AND capability_name = ?
                AND requested_provider_id = ?
                AND idempotency_key = ?
            """,
            (
                scope.command_name,
                scope.command_origin,
                scope.authority_scope,
                optional_to_db(scope.caller_plugin_id),
                optional_to_db(scope.capability_name),
                optional_to_db(scope.requested_provider_id),
                normalized_key,
            ),
        ).fetchone()
        return None if row is None else record_from_row(row)

    def _required_record(
        self,
        *,
        scope: CommandIdempotencyScope,
        idempotency_key: str,
    ) -> CommandIdempotencyRecord:
        record = self.get(scope=scope, idempotency_key=idempotency_key)
        if record is None:
            raise CommandIdempotencyValidationError("idempotency record not found.")
        return record

    def _prune_expired(self, *, now: str) -> None:
        normalized_now = require_non_empty("now", now)
        self._connection.execute(
            "DELETE FROM command_idempotency WHERE expires_at <= ?",
            (normalized_now,),
        )


def reservation_state_for_record(
    record: CommandIdempotencyRecord,
) -> CommandIdempotencyReservationState:
    if record.state is CommandIdempotencyRecordState.IN_PROGRESS:
        return CommandIdempotencyReservationState.DUPLICATE_IN_PROGRESS
    if record.state is CommandIdempotencyRecordState.COMPLETED:
        return CommandIdempotencyReservationState.DUPLICATE_COMPLETED
    return CommandIdempotencyReservationState.DUPLICATE_FAILED


def optional_to_db(value: str | None) -> str:
    return "" if value is None else require_non_empty("optional_value", value)


def db_to_optional(value: str) -> str | None:
    return None if value == "" else value


def record_from_row(row: sqlite3.Row) -> CommandIdempotencyRecord:
    return CommandIdempotencyRecord(
        scope=CommandIdempotencyScope(
            command_name=row["command_name"],
            command_origin=row["command_origin"],
            authority_scope=row["authority_scope"],
            caller_plugin_id=db_to_optional(row["caller_plugin_id"]),
            capability_name=db_to_optional(row["capability_name"]),
            requested_provider_id=db_to_optional(row["requested_provider_id"]),
        ),
        idempotency_key=row["idempotency_key"],
        request_digest=row["request_digest"],
        state=CommandIdempotencyRecordState(row["state"]),
        selected_provider_id=db_to_optional(row["selected_provider_id"]),
        invocation_id=db_to_optional(row["invocation_id"]),
        trace_event_id=db_to_optional(row["trace_event_id"]),
        trace_event_sequence=row["trace_event_sequence"],
        failure_category=db_to_optional(row["failure_category"]),
        failure_reason=db_to_optional(row["failure_reason"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        expires_at=row["expires_at"],
    )
```

- [ ] **Step 5: Run focused SQLite tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_database.DatabaseInitializationTests.test_initialize_database_creates_kernel_schema tests.test_database.DatabaseInitializationTests.test_initialize_database_is_idempotent tests.test_database.DatabaseInitializationTests.test_command_idempotency_schema_rejects_invalid_direct_writes tests.test_command_idempotency_sqlite
```

Expected: pass.

- [ ] **Step 6: Commit SQLite registry**

Run:

```bash
git add branespace/data_layer/sqlite/migrations/0004_command_idempotency.sql branespace/data_layer/sqlite/command_idempotency tests/test_database.py tests/test_command_idempotency_sqlite.py
git commit -m "Add bounded command idempotency registry"
```

Expected: commit succeeds.

### Task 4: Transport-Neutral Idempotency Composition And Missing-Home Guard

**Files:**
- Create: `branespace/app/services/command_idempotency/__init__.py`
- Create: `branespace/app/services/command_idempotency/commands.py`
- Modify: `tests/test_command_idempotency_sqlite.py`

- [ ] **Step 1: Add failing app-service tests**

Append these imports to `tests/test_command_idempotency_sqlite.py`:

```python
from branespace.app.services.command_idempotency import (
    CommandIdempotencyCommandError,
    reserve_command_idempotency,
)
```

Add tests to `SQLiteCommandIdempotencyRegistryTests`:

```python
    def test_app_service_reserve_does_not_create_missing_home_or_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with self.assertRaisesRegex(CommandIdempotencyCommandError, "not initialized"):
                reserve_command_idempotency(
                    home=app_home,
                    scope=fixture_scope(),
                    idempotency_key="request-1",
                    request_digest=command_idempotency_request_digest(
                        scope=fixture_scope(),
                        payload={},
                    ),
                    now="2026-06-24T10:00:00.000Z",
                    expires_at="2026-06-25T10:00:00.000Z",
                )

            self.assertFalse(app_home.exists())

    def test_app_service_reserve_uses_existing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            scope = fixture_scope()
            result = reserve_command_idempotency(
                home=app_home,
                scope=scope,
                idempotency_key="request-1",
                request_digest=command_idempotency_request_digest(scope=scope, payload={}),
                now="2026-06-24T10:00:00.000Z",
                expires_at="2026-06-25T10:00:00.000Z",
            )

        self.assertEqual(result.state, CommandIdempotencyReservationState.RESERVED)
```

- [ ] **Step 2: Run app-service tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_command_idempotency_sqlite.SQLiteCommandIdempotencyRegistryTests.test_app_service_reserve_does_not_create_missing_home_or_database tests.test_command_idempotency_sqlite.SQLiteCommandIdempotencyRegistryTests.test_app_service_reserve_uses_existing_database
```

Expected: fail because the app-service package does not exist.

- [ ] **Step 3: Add idempotency app-service composition**

Create `branespace/app/services/command_idempotency/commands.py`:

```python
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyReservationResult,
    CommandIdempotencyScope,
)


class CommandIdempotencyCommandError(RuntimeError):
    """Raised when command idempotency state cannot be reserved safely."""


def reserve_command_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    request_digest: str,
    now: str,
    expires_at: str,
) -> CommandIdempotencyReservationResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise CommandIdempotencyCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        with closing(connect_existing_database(db_path)) as connection:
            return SQLiteCommandIdempotencyRegistry(connection).reserve(
                scope=scope,
                idempotency_key=idempotency_key,
                request_digest=request_digest,
                now=now,
                expires_at=expires_at,
            )
    except DATABASE_OPERATION_ERRORS as exc:
        raise CommandIdempotencyCommandError(
            f"Command idempotency reservation failed: {exc}"
        ) from exc
```

Create `branespace/app/services/command_idempotency/__init__.py`:

```python
from __future__ import annotations

from .commands import CommandIdempotencyCommandError, reserve_command_idempotency

__all__ = ["CommandIdempotencyCommandError", "reserve_command_idempotency"]
```

- [ ] **Step 4: Run app-service tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_command_idempotency_sqlite.SQLiteCommandIdempotencyRegistryTests.test_app_service_reserve_does_not_create_missing_home_or_database tests.test_command_idempotency_sqlite.SQLiteCommandIdempotencyRegistryTests.test_app_service_reserve_uses_existing_database
```

Expected: pass.

- [ ] **Step 5: Commit app-service composition**

Run:

```bash
git add branespace/app/services/command_idempotency tests/test_command_idempotency_sqlite.py
git commit -m "Add command idempotency app-service guard"
```

Expected: commit succeeds. No HTTP route has been added.

### Task 5: Architecture Guards For No Route, No Worker, No Payload Persistence

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing architecture assertions**

Add tests to `ArchitectureBoundaryTests` in `tests/test_architecture.py`:

```python
    def test_command_idempotency_does_not_add_background_worker_or_scheduler(
        self,
    ) -> None:
        idempotency_paths = tuple(
            path
            for path in python_source_files()
            if "command_idempotency" in path.relative_to(PACKAGE_ROOT).parts
        )
        forbidden_import_roots = (
            "asyncio",
            "threading",
            "multiprocessing",
            "sched",
        )
        forbidden_symbols = (
            "BackgroundTasks",
            "create_task",
            "ensure_future",
            "while True",
            "APScheduler",
            "schedule",
            "daemon",
        )
        offenders = []
        for path in idempotency_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_roots):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_command_idempotency_registry_does_not_persist_payloads_responses_or_tokens(
        self,
    ) -> None:
        migration_path = PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations" / "0004_command_idempotency.sql"
        store_path = PACKAGE_ROOT / "data_layer" / "sqlite" / "command_idempotency" / "store.py"
        text = "\n".join(
            (
                migration_path.read_text(encoding="utf-8"),
                store_path.read_text(encoding="utf-8"),
            )
        )
        forbidden_symbols = (
            "payload_json",
            "response_json",
            "response_data",
            "authority_token",
            "raw_token",
            "secret",
            "handler_name",
            "module_name",
            "traceback",
            "locals",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in text]

        self.assertEqual(offenders, [])
```

Confirm existing `test_http_surface_remains_read_only_until_command_policy_exists` remains unchanged and still scans for `@router.post`, `@router.put`, `@router.patch`, and `@router.delete`.

- [ ] **Step 2: Run architecture tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_http_surface_remains_read_only_until_command_policy_exists tests.test_architecture.ArchitectureBoundaryTests.test_command_idempotency_does_not_add_background_worker_or_scheduler tests.test_architecture.ArchitectureBoundaryTests.test_command_idempotency_registry_does_not_persist_payloads_responses_or_tokens
```

Expected: pass. If the no-payload test flags the word `secret` only because of a comment, remove the comment; do not weaken the guard.

- [ ] **Step 3: Commit architecture guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard local HTTP idempotency architecture"
```

Expected: commit succeeds.

### Task 6: Full Verification

**Files:**
- Verify all changed files.

- [ ] **Step 1: Run full unit tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 2: Run ruff check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run ruff format check**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 4: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 5: Review final diff scope**

Run:

```bash
git diff --stat
git log --oneline -8
```

Expected: changes are limited to ADR-040 authority/idempotency primitives, tests, migration, architecture guards, and this plan. There are no mutating HTTP route decorators and no provider invocation route.

### Scope Guardrails

- Do not add `POST /api/v1/capability-invocations`.
- Do not add any HTTP `POST`, `PUT`, `PATCH`, or `DELETE` route.
- Do not add `local.http` to `kernel.capability_invocations.invoke` allowed origins.
- Do not modify provider invocation execution to use idempotency yet.
- Do not persist raw payloads, provider response data, authority tokens, secrets, handler names, module names, tracebacks, locals, source paths, or permission grant rows in the idempotency registry.
- Do not add background workers, schedulers, long-running loops, maintenance daemons, standalone pruning commands, or timers.
- Do not import SQLite outside `branespace/data_layer`.
- Do not import `branespace.app`, `branespace.bootstrap`, or `branespace.data_layer` from `surfaces/http`.
- Do not import top-level `plugins/` or `plugins.*`.
- Do not change runtime loading, plugin lifecycle, permission grant mutation, settings writes, jobs, runs, moves, frontend code, shell token delivery, sandboxing, signing, or marketplace trust.
