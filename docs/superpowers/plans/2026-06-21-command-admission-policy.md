# Command Admission Policy Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-023 by adding a small command admission policy boundary and gating existing CLI plugin lifecycle mutations through `local.cli`.

**Architecture:** Kernel owns pure command policy primitives and deterministic decisions. Transport-neutral plugin application commands enforce admission before any durable mutation, while CLI supplies the trusted `local.cli` origin. HTTP remains read-only and no generic command dispatcher, durable command ledger, provider invocation, settings writes, or plugin command executor is added.

**Tech Stack:** Python 3.14, dataclasses, unittest, existing branespace kernel/app/data-layer boundaries, ruff.

---

## File Structure

Create:

- `branespace/kernel/domain/commands.py`
  - Pure domain objects and validation for command descriptors, command requests, command decisions, and the `LOCAL_CLI_COMMAND_ORIGIN` constant.
- `branespace/kernel/services/commands/__init__.py`
  - Public exports for the command policy service package.
- `branespace/kernel/services/commands/policy.py`
  - Deterministic deny-by-default command policy service.
- `tests/test_command_policy.py`
  - Unit tests for descriptor validation, unknown command denial, origin denial, and allow decisions.
- `tests/test_plugin_command_admission.py`
  - App-service tests proving plugin lifecycle commands deny disallowed origins before durable mutation.

Modify:

- `branespace/app/services/plugins/commands.py`
  - Add plugin lifecycle command names and command admission checks.
  - Require `command_origin` on mutating plugin app-service commands.
- `branespace/app/services/plugins/__init__.py`
  - Export plugin command name constants if useful for tests and future surfaces.
- `branespace/app/cli/main.py`
  - Pass `LOCAL_CLI_COMMAND_ORIGIN` to plugin install, enable, disable, and activate operations.
- Tests that call plugin application commands directly:
  - `tests/test_http_status.py`
  - `tests/test_http_plugins.py`
  - `tests/test_local_status.py`
  - `tests/test_system_runtime_probe_plugin.py`
- `tests/test_architecture.py`
  - Add a guard that HTTP routes do not import command policy internals while HTTP remains read-only.

Do not modify:

- SQLite migrations.
- HTTP route methods.
- Runtime loading semantics.
- Permission broker behavior.
- Plugin runtime contexts.
- Frontend/shell code.

---

## Task 1: Kernel Command Policy Primitives

**Files:**
- Create: `tests/test_command_policy.py`
- Create: `branespace/kernel/domain/commands.py`
- Create: `branespace/kernel/services/commands/__init__.py`
- Create: `branespace/kernel/services/commands/policy.py`

- [ ] **Step 1: Write failing command policy tests**

Create `tests/test_command_policy.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import (
    CommandPolicy,
    CommandPolicyConfigurationError,
    CommandPolicyDenied,
)


class CommandPolicyTests(unittest.TestCase):
    def test_descriptor_requires_name_and_allowed_origin(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "command_name"):
            CommandDescriptor(name=" ", allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,))
        with self.assertRaisesRegex(CommandValidationError, "allowed_origin"):
            CommandDescriptor(name="kernel.plugins.install", allowed_origins=(" ",))
        with self.assertRaisesRegex(CommandValidationError, "allowed_origins"):
            CommandDescriptor(name="kernel.plugins.install", allowed_origins=())

    def test_descriptor_rejects_duplicate_origins(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "duplicate"):
            CommandDescriptor(
                name="kernel.plugins.install",
                allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_CLI_COMMAND_ORIGIN),
            )

    def test_request_requires_command_name_and_origin(self) -> None:
        with self.assertRaisesRegex(CommandValidationError, "command_name"):
            CommandRequest(command_name="", origin=LOCAL_CLI_COMMAND_ORIGIN)
        with self.assertRaisesRegex(CommandValidationError, "origin"):
            CommandRequest(command_name="kernel.plugins.install", origin=None)
        with self.assertRaisesRegex(CommandValidationError, "origin"):
            CommandRequest(command_name="kernel.plugins.install", origin=" local.cli ")

    def test_policy_denies_unknown_command(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(command_name="kernel.plugins.activate", origin=LOCAL_CLI_COMMAND_ORIGIN)
        )

        self.assertEqual(
            decision,
            CommandDecision(
                command_name="kernel.plugins.activate",
                origin=LOCAL_CLI_COMMAND_ORIGIN,
                allowed=False,
                reason="unknown command: kernel.plugins.activate.",
            ),
        )

    def test_policy_denies_disallowed_origin(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(command_name="kernel.plugins.install", origin="local.http")
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(decision.command_name, "kernel.plugins.install")
        self.assertEqual(decision.origin, "local.http")
        self.assertEqual(
            decision.reason,
            "command kernel.plugins.install is not allowed from origin local.http.",
        )

    def test_policy_allows_listed_origin(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        decision = policy.decide(
            CommandRequest(
                command_name="kernel.plugins.install",
                origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "command origin allowed.")

    def test_require_allowed_raises_for_denied_command(self) -> None:
        policy = CommandPolicy(
            descriptors=(
                CommandDescriptor(
                    name="kernel.plugins.install",
                    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
                ),
            )
        )

        with self.assertRaisesRegex(
            CommandPolicyDenied,
            "command kernel.plugins.install is not allowed from origin local.http",
        ):
            policy.require_allowed(
                CommandRequest(command_name="kernel.plugins.install", origin="local.http")
            )

    def test_policy_rejects_duplicate_descriptors(self) -> None:
        descriptor = CommandDescriptor(
            name="kernel.plugins.install",
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        )

        with self.assertRaisesRegex(CommandPolicyConfigurationError, "duplicate command"):
            CommandPolicy(descriptors=(descriptor, descriptor))
```

- [ ] **Step 2: Run the focused tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_command_policy
```

Expected: FAIL with `ModuleNotFoundError` or import errors for `branespace.kernel.domain.commands`.

- [ ] **Step 3: Implement command domain objects**

Create `branespace/kernel/domain/commands.py`:

```python
from __future__ import annotations

from dataclasses import dataclass

LOCAL_CLI_COMMAND_ORIGIN = "local.cli"


class CommandValidationError(ValueError):
    """Raised when command policy input violates domain invariants."""


@dataclass(frozen=True)
class CommandDescriptor:
    name: str
    allowed_origins: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", require_non_empty("command_name", self.name))
        origins = tuple(
            require_non_empty("allowed_origin", origin) for origin in self.allowed_origins
        )
        if not origins:
            raise CommandValidationError("allowed_origins must not be empty.")
        if len(origins) != len(set(origins)):
            raise CommandValidationError("allowed_origins must not contain duplicates.")
        object.__setattr__(self, "allowed_origins", tuple(sorted(origins)))


@dataclass(frozen=True)
class CommandRequest:
    command_name: str
    origin: str | None
    actor_id: str | None = None
    caller_plugin_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(self, "origin", require_non_empty("origin", self.origin))
        if self.actor_id is not None:
            object.__setattr__(self, "actor_id", require_non_empty("actor_id", self.actor_id))
        if self.caller_plugin_id is not None:
            object.__setattr__(
                self,
                "caller_plugin_id",
                require_non_empty("caller_plugin_id", self.caller_plugin_id),
            )


@dataclass(frozen=True)
class CommandDecision:
    command_name: str
    origin: str
    allowed: bool
    reason: str

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "command_name",
            require_non_empty("command_name", self.command_name),
        )
        object.__setattr__(self, "origin", require_non_empty("origin", self.origin))
        if not isinstance(self.allowed, bool):
            raise CommandValidationError("allowed must be a bool.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise CommandValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CommandValidationError(f"{field_name} must not be empty or padded.")
    return value
```

- [ ] **Step 4: Implement command policy service**

Create `branespace/kernel/services/commands/policy.py`:

```python
from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.commands import (
    CommandDecision,
    CommandDescriptor,
    CommandRequest,
)


class CommandPolicyConfigurationError(ValueError):
    """Raised when command descriptors cannot form a safe policy."""


class CommandPolicyDenied(PermissionError):
    """Raised when a command admission request is denied."""


class CommandPolicy:
    def __init__(self, *, descriptors: Iterable[CommandDescriptor]) -> None:
        descriptors_by_name: dict[str, CommandDescriptor] = {}
        for descriptor in descriptors:
            if descriptor.name in descriptors_by_name:
                raise CommandPolicyConfigurationError(
                    f"duplicate command descriptor: {descriptor.name}."
                )
            descriptors_by_name[descriptor.name] = descriptor
        self._descriptors_by_name = descriptors_by_name

    def decide(self, request: CommandRequest) -> CommandDecision:
        descriptor = self._descriptors_by_name.get(request.command_name)
        if descriptor is None:
            return CommandDecision(
                command_name=request.command_name,
                origin=request.origin,
                allowed=False,
                reason=f"unknown command: {request.command_name}.",
            )
        if request.origin not in descriptor.allowed_origins:
            return CommandDecision(
                command_name=request.command_name,
                origin=request.origin,
                allowed=False,
                reason=(
                    f"command {request.command_name} is not allowed "
                    f"from origin {request.origin}."
                ),
            )
        return CommandDecision(
            command_name=request.command_name,
            origin=request.origin,
            allowed=True,
            reason="command origin allowed.",
        )

    def require_allowed(self, request: CommandRequest) -> CommandDecision:
        decision = self.decide(request)
        if not decision.allowed:
            raise CommandPolicyDenied(decision.reason)
        return decision
```

Create `branespace/kernel/services/commands/__init__.py`:

```python
from __future__ import annotations

from branespace.kernel.services.commands.policy import (
    CommandPolicy,
    CommandPolicyConfigurationError,
    CommandPolicyDenied,
)

__all__ = [
    "CommandPolicy",
    "CommandPolicyConfigurationError",
    "CommandPolicyDenied",
]
```

- [ ] **Step 5: Run focused tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_command_policy
```

Expected: PASS.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/kernel/domain/commands.py \
  branespace/kernel/services/commands/__init__.py \
  branespace/kernel/services/commands/policy.py \
  tests/test_command_policy.py
git commit -m "Add command admission policy primitives"
```

---

## Task 2: Gate Plugin Lifecycle Application Commands

**Files:**
- Create: `tests/test_plugin_command_admission.py`
- Modify: `branespace/app/services/plugins/commands.py`
- Modify: `branespace/app/services/plugins/__init__.py`

- [ ] **Step 1: Write failing app-service admission tests**

Create `tests/test_plugin_command_admission.py`:

```python
from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.plugins.commands import (
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.plugins import PluginLifecycleState


class PluginCommandAdmissionTests(unittest.TestCase):
    def test_install_denies_disallowed_origin_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugin-sources"
            write_manifest(
                source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            with self.assertRaisesRegex(
                PluginInstallError,
                "command kernel.plugins.install is not allowed from origin local.http",
            ):
                install_plugin(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.provider",
                    plugin_source_roots=(source_root,),
                    command_origin="local.http",
                )

            self.assertEqual(lifecycle_records_and_event_types(app_home), ((), ()))

    def test_enable_denies_disallowed_origin_before_state_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            install_lifecycle_record(app_home, plugin_id="ai.branespace.fixture.provider")

            with self.assertRaisesRegex(
                PluginLifecycleChangeError,
                "command kernel.plugins.enable is not allowed from origin local.http",
            ):
                enable_plugin(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.provider",
                    command_origin="local.http",
                )

            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(event_types, ())

    def test_disable_denies_disallowed_origin_before_state_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
            )

            with self.assertRaisesRegex(
                PluginLifecycleChangeError,
                "command kernel.plugins.disable is not allowed from origin local.http",
            ):
                disable_plugin(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.provider",
                    command_origin="local.http",
                )

            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
            self.assertEqual(event_types, ())

    def test_activate_denies_disallowed_origin_before_migration_or_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugin-sources"
            manifest_path = source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                migrations=("migrations/0001_init.sql",),
            )
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            migration_path.parent.mkdir(parents=True, exist_ok=True)
            migration_path.write_text(
                "CREATE TABLE fixture_state (id TEXT PRIMARY KEY);\n",
                encoding="utf-8",
            )
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(source_root),
                manifest_path=str(manifest_path),
            )

            with self.assertRaisesRegex(
                PluginActivationCommandError,
                "command kernel.plugins.activate is not allowed from origin local.http",
            ):
                activate_plugin(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.provider",
                    plugin_source_roots=(source_root,),
                    command_origin="local.http",
                )

            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(event_types, ())
            self.assertFalse(
                plugin_database_path(app_home, "ai.branespace.fixture.provider").exists()
            )


def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    name: str = "Fixture Provider",
    version: str = "0.1.0",
    migrations: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": plugin_id,
                "name": name,
                "version": version,
                "type": "provider",
                "capabilities": {"provides": [], "requires": []},
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": list(migrations),
                "settings_schema": {},
                "entrypoints": {},
            }
        ),
        encoding="utf-8",
    )


def install_lifecycle_record(
    app_home: Path,
    *,
    plugin_id: str,
    name: str = "Fixture Provider",
    version: str = "0.1.0",
    state: PluginLifecycleState = PluginLifecycleState.INSTALLED,
    source_root: str = "/fixture/plugins",
    manifest_path: str = "/fixture/plugins/fixture.provider/plugin.json",
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=plugin_id,
            name=name,
            version=version,
            source_root=source_root,
            manifest_path=manifest_path,
        )
        if state is PluginLifecycleState.ENABLED:
            store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.ENABLED)
        elif state is PluginLifecycleState.DISABLED:
            store.update_state(plugin_id=plugin_id, state=PluginLifecycleState.DISABLED)


def lifecycle_records_and_event_types(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        lifecycle = SQLitePluginLifecycleStore(connection)
        events = SQLiteEventStore(connection)
        return (
            lifecycle.list_records(),
            tuple(event.event_type for event in events.list_events()),
        )
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_command_admission
```

Expected: FAIL because plugin app-service command functions do not accept `command_origin`.

- [ ] **Step 3: Add plugin command descriptors and admission helper**

Modify `branespace/app/services/plugins/commands.py`.

Add imports near the existing kernel imports:

```python
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
```

Add constants after the app-service error classes:

```python
PLUGIN_INSTALL_COMMAND = "kernel.plugins.install"
PLUGIN_ENABLE_COMMAND = "kernel.plugins.enable"
PLUGIN_DISABLE_COMMAND = "kernel.plugins.disable"
PLUGIN_ACTIVATE_COMMAND = "kernel.plugins.activate"

PLUGIN_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=PLUGIN_INSTALL_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=PLUGIN_ENABLE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=PLUGIN_DISABLE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=PLUGIN_ACTIVATE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)
```

Add this helper after `PluginActivationMigrationPlan`:

```python
def require_plugin_command_allowed(
    *,
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
    error_type: type[RuntimeError],
) -> None:
    try:
        PLUGIN_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise error_type(str(exc)) from exc
```

- [ ] **Step 4: Require command origin in plugin app-service functions**

Modify `install_plugin(...)` signature and add the admission check before `resolve_home(...)`:

```python
def install_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
) -> PluginInstallResult:
    require_plugin_command_allowed(
        command_name=PLUGIN_INSTALL_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
        error_type=PluginInstallError,
    )
    app_home = resolve_home(home)
```

Modify `enable_plugin(...)`:

```python
def enable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> PluginLifecycleChangeResult:
    require_plugin_command_allowed(
        command_name=PLUGIN_ENABLE_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
        error_type=PluginLifecycleChangeError,
    )
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.ENABLED,
    )
```

Modify `disable_plugin(...)`:

```python
def disable_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> PluginLifecycleChangeResult:
    require_plugin_command_allowed(
        command_name=PLUGIN_DISABLE_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
        error_type=PluginLifecycleChangeError,
    )
    return _change_plugin_lifecycle_state(
        home=home,
        plugin_id=plugin_id,
        actor_id=actor_id,
        target_state=PluginLifecycleState.DISABLED,
    )
```

Modify `activate_plugin(...)` signature and add the admission check before `resolve_home(...)`:

```python
def activate_plugin(
    *,
    home: Path | None,
    plugin_id: str,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
) -> PluginActivationCommandResult:
    require_plugin_command_allowed(
        command_name=PLUGIN_ACTIVATE_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
        error_type=PluginActivationCommandError,
    )
    app_home = resolve_home(home)
```

- [ ] **Step 5: Export command names**

Modify `branespace/app/services/plugins/__init__.py` imports from `commands.py`:

```python
from branespace.app.services.plugins.commands import (
    PLUGIN_ACTIVATE_COMMAND,
    PLUGIN_DISABLE_COMMAND,
    PLUGIN_ENABLE_COMMAND,
    PLUGIN_INSTALL_COMMAND,
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
)
```

Add the constants to `__all__`:

```python
    "PLUGIN_ACTIVATE_COMMAND",
    "PLUGIN_DISABLE_COMMAND",
    "PLUGIN_ENABLE_COMMAND",
    "PLUGIN_INSTALL_COMMAND",
```

- [ ] **Step 6: Run focused admission tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_command_admission
```

Expected: PASS.

- [ ] **Step 7: Commit**

Run:

```bash
git add branespace/app/services/plugins/commands.py \
  branespace/app/services/plugins/__init__.py \
  tests/test_plugin_command_admission.py
git commit -m "Gate plugin lifecycle commands by command origin"
```

---

## Task 3: Wire CLI Origin And Update Direct Test Call Sites

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_http_status.py`
- Modify: `tests/test_http_plugins.py`
- Modify: `tests/test_local_status.py`
- Modify: `tests/test_system_runtime_probe_plugin.py`

- [ ] **Step 1: Import the CLI command origin**

Modify `branespace/app/cli/main.py` imports:

```python
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
```

- [ ] **Step 2: Pass trusted `local.cli` from CLI plugin commands**

Modify `run_plugins_install(...)`:

```python
        result = install_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
```

Modify `run_plugins_activate(...)`:

```python
        result = activate_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
```

Modify `run_plugins_enable(...)`:

```python
        result = enable_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
```

Modify `run_plugins_disable(...)`:

```python
        result = disable_plugin(
            home=args.home,
            plugin_id=args.plugin_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
```

- [ ] **Step 3: Update direct app-service test call sites**

Find direct app-service call sites:

```bash
rg "install_plugin\\(|enable_plugin\\(|disable_plugin\\(|activate_plugin\\(" tests branespace -n
```

For tests that call app-service plugin commands directly as setup or assertions, add:

```python
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
```

and pass:

```python
command_origin=LOCAL_CLI_COMMAND_ORIGIN,
```

Known files to update:

```text
tests/test_http_status.py
tests/test_http_plugins.py
tests/test_local_status.py
tests/test_system_runtime_probe_plugin.py
```

Do not modify kernel service tests such as `tests/test_plugin_lifecycle_service.py` or
`tests/test_plugin_lifecycle_sqlite.py`; those exercise lower-level services and stores, not
the transport-neutral app-service command boundary.

- [ ] **Step 4: Run focused CLI and runtime-probe tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli tests.test_system_runtime_probe_plugin
```

Expected: PASS.

- [ ] **Step 5: Run HTTP/status tests that use app-service setup**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_status tests.test_http_plugins tests.test_local_status
```

Expected: PASS.

- [ ] **Step 6: Commit**

Run:

```bash
git add branespace/app/cli/main.py \
  tests/test_http_status.py \
  tests/test_http_plugins.py \
  tests/test_local_status.py \
  tests/test_system_runtime_probe_plugin.py
git commit -m "Supply CLI command origin to plugin commands"
```

---

## Task 4: Add Architecture Guardrails

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add an architecture test for command policy bypasses**

Add this test near `test_http_surface_remains_read_only_until_command_policy_exists`:

```python
    def test_http_routes_do_not_import_command_policy_internals(self) -> None:
        forbidden_prefixes = (
            "branespace.kernel.domain.commands",
            "branespace.kernel.services.commands",
            "branespace.app.services.plugins.commands",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])
```

This protects the current read-only HTTP surface from directly importing command policy or
app-service command internals. Future mutating HTTP work should expose surface contracts and
app/server composition rather than route-level policy shortcuts.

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
git commit -m "Guard HTTP routes from command policy bypasses"
```

---

## Task 5: Final Verification And Review

**Files:**
- No new files unless verification reveals a missed import or format issue.

- [ ] **Step 1: Run full backend tests**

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
259 files already formatted
```

`git diff --check` should produce no output.

- [ ] **Step 3: Review command policy scope**

Run:

```bash
git diff main...HEAD --stat
rg "@router\\.(post|put|patch|delete)" branespace/surfaces/http tests -n
rg "execute_command|append_event\\(|context\\.execute|context\\.append" branespace plugins tests -n
```

Expected:

- The diff only contains command policy primitives, plugin app-service gating, CLI/call-site origin plumbing, tests, and the plan.
- No HTTP mutating route decorators exist.
- No generic plugin command executor or generic plugin event appender was added.

- [ ] **Step 4: Report completion**

Summarize:

- command policy primitives added;
- plugin lifecycle app-service commands now require trusted `local.cli` origin;
- CLI supplies `local.cli`;
- disallowed origins deny before durable writes;
- HTTP remains read-only;
- verification commands and results.
