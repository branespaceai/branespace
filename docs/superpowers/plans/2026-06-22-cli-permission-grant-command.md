# CLI Permission Grant Command Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-024 by adding a command-admitted local CLI path for durable permission grant creation.

**Architecture:** Keep the kernel grant service as the durable use-case service and add a transport-neutral app-service command that composes SQLite stores and ADR-023 command admission. CLI supplies the trusted `local.cli` origin; HTTP remains read-only and must not import command internals.

**Tech Stack:** Python 3.14, dataclasses, argparse, SQLite adapters through `data_layer`, unittest, ruff.

---

## File Structure

Create:

- `branespace/app/services/permissions/commands.py`
  - Transport-neutral permission grant creation command composition.
  - Owns the `kernel.permission_grants.grant` command descriptor and local app-service error type.
- `tests/test_permission_grant_commands.py`
  - App-service command tests proving command admission, initialization checks, persistence, idempotency, and no durable writes on denial.

Modify:

- `branespace/app/services/permissions/dtos.py`
  - Add `PermissionGrantCommandResult`.
- `branespace/app/services/permissions/__init__.py`
  - Keep query/read DTO exports only; do not import permission command internals.
- `branespace/app/cli/main.py`
  - Add `permission-grants grant`.
  - Supply `LOCAL_CLI_COMMAND_ORIGIN`.
  - Import mutation command API directly from
    `branespace.app.services.permissions.commands`.
  - Print deterministic grant command output.
- `tests/test_cli.py`
  - Add CLI tests for grant creation, idempotency, invalid risk class, and missing DB behavior.
- `tests/test_architecture.py`
  - Extend HTTP command-internals guard to include permission grant command internals.

Do not modify:

- SQLite migrations.
- HTTP routes except tests guarding them.
- Permission broker behavior.
- Capability routing or active provider registration.
- Plugin runtime contexts.
- Top-level `plugins/`.
- Frontend or shell code.

---

## Task 1: Permission Grant App-Service Command

**Files:**
- Create: `tests/test_permission_grant_commands.py`
- Create: `branespace/app/services/permissions/commands.py`
- Modify: `branespace/app/services/permissions/dtos.py`
- Modify: `branespace/app/services/permissions/__init__.py`

- [ ] **Step 1: Write failing app-service command tests**

Create `tests/test_permission_grant_commands.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.permissions.commands import (
    PERMISSION_GRANTS_GRANT_COMMAND,
    PermissionGrantCommandError,
    grant_permission,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import (
    PERMISSION_GRANTED_EVENT_TYPE,
    RiskClass,
)

HTTP_ORIGIN = "local.http"


class PermissionGrantCommandTests(unittest.TestCase):
    def test_permission_grant_command_constant_is_defined_in_command_module(self) -> None:
        self.assertEqual(
            PERMISSION_GRANTS_GRANT_COMMAND,
            "kernel.permission_grants.grant",
        )

    def test_grant_denies_http_origin_before_home_resolution_or_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "command kernel.permission_grants.grant is not allowed from origin local.http",
            ):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=HTTP_ORIGIN,
                    actor_id="local-user",
                )

            self.assertFalse(app_home.exists())

    def test_grant_reports_uninitialized_home_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionGrantCommandError,
                "Branespace home is not initialized; run `branespace init` first.",
            ):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="high",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="local-user",
                )

            self.assertFalse(database_path(app_home).exists())

    def test_grant_creates_record_and_event_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            first = grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            second = grant_permission(
                home=app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            self.assertFalse(first.already_granted)
            self.assertTrue(second.already_granted)
            self.assertEqual(first.caller_plugin_id, "core.chat")
            self.assertEqual(first.capability_name, "filesystem.write")
            self.assertEqual(first.risk_class, "high")
            self.assertEqual(first.granted_by, "local-user")
            self.assertEqual(second.granted_at, first.granted_at)
            self.assertEqual(grant_keys(app_home), (("core.chat", "filesystem.write", "high"),))
            self.assertEqual(event_types(app_home), (PERMISSION_GRANTED_EVENT_TYPE,))

    def test_grant_rejects_invalid_risk_class_without_durable_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            with self.assertRaisesRegex(PermissionGrantCommandError, "risk_class"):
                grant_permission(
                    home=app_home,
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class="extreme",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="local-user",
                )

            self.assertEqual(grant_keys(app_home), ())
            self.assertEqual(event_types(app_home), ())


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def grant_keys(app_home: Path) -> tuple[tuple[str, str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (grant.caller_plugin_id, grant.capability_name, grant.risk_class.value)
            for grant in SQLitePermissionGrantStore(connection).list_grants()
        )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_grant_commands
```

Expected: FAIL with `ModuleNotFoundError` or import errors for
`branespace.app.services.permissions.commands`.

- [ ] **Step 3: Add command result DTO**

Modify `branespace/app/services/permissions/dtos.py` by adding this dataclass after
`PermissionGrantResult`:

```python
@dataclass(frozen=True)
class PermissionGrantCommandResult:
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    already_granted: bool
```

- [ ] **Step 4: Implement permission grant command composition**

Create `branespace/app/services/permissions/commands.py`:

```python
from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.permissions import PermissionValidationError, validate_risk_class
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.permissions.grants import PermissionGrantService

from .dtos import PermissionGrantCommandResult


class PermissionGrantCommandError(RuntimeError):
    """Raised when a permission grant command cannot be attempted."""


PERMISSION_GRANTS_GRANT_COMMAND = "kernel.permission_grants.grant"

PERMISSION_GRANT_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PERMISSION_GRANTS_GRANT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)


def require_permission_grant_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
    error_type: type[RuntimeError],
) -> None:
    try:
        PERMISSION_GRANT_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise error_type(str(exc)) from exc


def grant_permission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionGrantCommandResult:
    require_permission_grant_command_allowed(
        PERMISSION_GRANTS_GRANT_COMMAND,
        command_origin,
        actor_id,
        PermissionGrantCommandError,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise PermissionGrantCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        normalized_risk_class = validate_risk_class(risk_class)
        with closing(connect_database(db_path)) as connection:
            grants = SQLitePermissionGrantStore(connection)
            already_granted = (
                grants.get(
                    caller_plugin_id=caller_plugin_id,
                    capability_name=capability_name,
                    risk_class=normalized_risk_class,
                )
                is not None
            )
            record = PermissionGrantService(
                grants=grants,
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

    return PermissionGrantCommandResult(
        caller_plugin_id=record.caller_plugin_id,
        capability_name=record.capability_name,
        risk_class=record.risk_class.value,
        granted_by=record.granted_by,
        granted_at=record.granted_at,
        already_granted=already_granted,
    )
```

- [ ] **Step 5: Keep the package read-only**

Modify `branespace/app/services/permissions/__init__.py`:

```python
from branespace.app.services.permissions.dtos import (
    PermissionGrantListResult,
    PermissionGrantResult,
)
from branespace.app.services.permissions.queries import (
    DEFAULT_PERMISSION_GRANT_LIMIT,
    MAX_PERMISSION_GRANT_LIMIT,
    list_permission_grants,
)

__all__ = [
    "DEFAULT_PERMISSION_GRANT_LIMIT",
    "MAX_PERMISSION_GRANT_LIMIT",
    "PermissionGrantListResult",
    "PermissionGrantResult",
    "list_permission_grants",
]
```

Do not export `PERMISSION_GRANTS_GRANT_COMMAND`, `PermissionGrantCommandError`,
`PermissionGrantCommandResult`, or `grant_permission` from this package. Callers
that perform mutation must import command API directly from
`branespace.app.services.permissions.commands`.

- [ ] **Step 6: Run focused tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_grant_commands
```

Expected: PASS.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/permissions/commands.py \
  branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/__init__.py \
  tests/test_permission_grant_commands.py
git commit -m "Add permission grant command service"
```

---

## Task 2: CLI Permission Grant Command

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add these tests near the existing `permission-grants list` tests in
`tests/test_cli.py`:

```python
    def test_permission_grants_grant_persists_grant_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Granted permission: core.chat", stdout)
            self.assertIn("capability: filesystem.write", stdout)
            self.assertIn("risk_class: high", stdout)
            self.assertIn("granted_by: local-user", stdout)
            self.assertIn("already_granted: no", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, "core.chat")
            self.assertEqual(grants[0].capability_name, "filesystem.write")
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].granted_by, "local-user")
            self.assertEqual(event_types, ("kernel.permission.granted",))

    def test_permission_grants_grant_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            args = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                "core.chat",
                "--capability-name",
                "filesystem.write",
                "--risk-class",
                "high",
            ]

            first_code, first_stdout, first_stderr = self.run_cli(args)
            second_code, second_stdout, second_stderr = self.run_cli(args)

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertIn("Granted permission: core.chat", first_stdout)
            self.assertIn("granted_by: unknown", first_stdout)
            self.assertIn("already_granted: no", first_stdout)
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Permission already granted: core.chat", second_stdout)
            self.assertIn("granted_by: unknown", second_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(event_types, ("kernel.permission.granted",))

    def test_permission_grants_grant_rejects_invalid_risk_class(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "extreme",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("risk_class is not supported", stderr)
            self.assertEqual(permission_grants_and_event_types(app_home), ((), ()))

    def test_permission_grants_grant_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertFalse(app_home.exists())
```

Add this helper near the existing `grant_permission(...)` test helper at the
bottom of `tests/test_cli.py`:

```python
def permission_grants_and_event_types(
    app_home: Path,
) -> tuple[tuple[PermissionGrantRecord, ...], tuple[str, ...]]:
    with closing(connect_database(database_path(app_home))) as connection:
        return (
            SQLitePermissionGrantStore(connection).list_grants(),
            tuple(event.event_type for event in SQLiteEventStore(connection).list_events()),
        )
```

- [ ] **Step 2: Run focused CLI tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_grants_grant_persists_grant_and_event tests.test_cli.BranespaceCliTests.test_permission_grants_grant_is_idempotent tests.test_cli.BranespaceCliTests.test_permission_grants_grant_rejects_invalid_risk_class tests.test_cli.BranespaceCliTests.test_permission_grants_grant_reports_missing_database_without_creating_home
```

Expected: FAIL because `permission-grants grant` is not registered.

- [ ] **Step 3: Import command API into CLI**

Modify the permission imports in `branespace/app/cli/main.py`:

```python
from branespace.app.services.permissions import (
    PermissionGrantListResult,
    PermissionGrantResult,
    list_permission_grants,
)
from branespace.app.services.permissions.commands import (
    PermissionGrantCommandError,
    grant_permission,
)
from branespace.app.services.permissions.dtos import PermissionGrantCommandResult
```

`LOCAL_CLI_COMMAND_ORIGIN` is already imported in the CLI from ADR-023. Keep
using that constant.

- [ ] **Step 4: Register the CLI subcommand**

Modify the permission-grants parser block in `branespace/app/cli/main.py`:

```python
    permission_grants_parser = subcommands.add_parser(
        "permission-grants",
        help="Inspect and manage durable local permission grant state.",
    )
```

Add this parser after the existing `permission_grants_list_parser` setup:

```python
    permission_grants_grant_parser = permission_grant_subcommands.add_parser(
        "grant",
        help="Create a durable local permission grant.",
    )
    add_home_argument(permission_grants_grant_parser)
    permission_grants_grant_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id receiving the grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name covered by the grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--risk-class",
        required=True,
        help="Provider-declared risk class covered by the grant.",
    )
    permission_grants_grant_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id to record as grant creator.",
    )
    permission_grants_grant_parser.set_defaults(func=run_permission_grants_grant)
```

- [ ] **Step 5: Implement CLI command runner and output**

Add these functions near `run_permission_grants_list(...)`:

```python
def run_permission_grants_grant(args: argparse.Namespace) -> int:
    try:
        result = grant_permission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            risk_class=args.risk_class,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except PermissionGrantCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if result.already_granted:
        print(f"Permission already granted: {result.caller_plugin_id}")
    else:
        print(f"Granted permission: {result.caller_plugin_id}")
    print_permission_grant_command_result(result)
    return 0


def print_permission_grant_command_result(result: PermissionGrantCommandResult) -> None:
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at}")
    already_granted = "yes" if result.already_granted else "no"
    print(f"already_granted: {already_granted}")
```

- [ ] **Step 6: Run focused CLI tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_grants_grant_persists_grant_and_event tests.test_cli.BranespaceCliTests.test_permission_grants_grant_is_idempotent tests.test_cli.BranespaceCliTests.test_permission_grants_grant_rejects_invalid_risk_class tests.test_cli.BranespaceCliTests.test_permission_grants_grant_reports_missing_database_without_creating_home
```

Expected: PASS.

- [ ] **Step 7: Run full CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: PASS.

- [ ] **Step 8: Commit**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add CLI permission grant command"
```

---

## Task 3: HTTP Architecture Guardrail

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Extend HTTP command-internals guard**

Modify `test_http_routes_do_not_import_command_policy_internals` in
`tests/test_architecture.py` so `forbidden_prefixes` includes the permission
grant command module:

```python
        forbidden_prefixes = (
            "branespace.kernel.domain.commands",
            "branespace.kernel.services.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.permissions.commands",
        )
```

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: PASS.

- [ ] **Step 3: Commit**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard HTTP routes from permission grant commands"
```

---

## Task 4: Final Verification And Scope Review

**Files:**
- No expected file edits unless verification reveals a focused fix.

- [ ] **Step 1: Run full tests**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 2: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

```text
All checks passed!
```

and no output from `git diff --check`.

- [ ] **Step 3: Review ADR-024 scope**

Run:

```bash
rg "@router\\.(post|put|patch|delete)" branespace/surfaces/http tests -n
rg "execute_command|append_event\\(|context\\.execute|context\\.append" branespace plugins tests -n
rg "provider routing|invoke_provider|route_capability|PermissionGrantService" branespace/app/cli/main.py branespace/surfaces/http -n
git diff main...HEAD --stat
```

Expected:

- Mutating HTTP route matches appear only as architecture-test forbidden strings.
- No generic command execution or plugin event append APIs were added.
- CLI does not compose `PermissionGrantService` or SQLite stores directly.
- HTTP does not import permission grant command internals.
- The diff only contains ADR-024 docs, permission grant app-service command
  composition, CLI wiring, tests, and architecture guardrails.

- [ ] **Step 4: Report completion**

Summarize:

- command-admitted CLI permission grant creation added;
- allowed origin remains only `local.cli`;
- grant creation is registry-only and idempotent;
- HTTP remains read-only;
- no provider routing or invocation was added;
- verification commands and results.
