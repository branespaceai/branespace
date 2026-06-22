# Capability Permission Decision Inspection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-027's read-only app-service and CLI diagnostic for inspecting permission broker decisions over current runtime-loaded provider/caller state and durable grants.

**Architecture:** Keep permission decisions as queries, not commands. The transport-neutral app-service composes existing runtime loading, SQLite grant reads, `ActiveCapabilityRegistry`, and `PermissionBroker` into a bounded DTO; CLI only prints that DTO. HTTP, provider routing, provider invocation, command admission, grants mutation, migrations, frontend, and checked-in plugin changes stay out of scope.

**Tech Stack:** Python 3.14, unittest, argparse CLI, SQLite read adapters, existing branespace app-service/runtime-loading modules, ruff.

---

## File Structure

- Create `branespace/app/services/permissions/decision_queries.py`
  - Owns the read-only transport-neutral inspection query.
  - Must not import CLI, HTTP, FastAPI, surfaces, plugin runtime modules directly, or command admission.
- Modify `branespace/app/services/permissions/dtos.py`
  - Adds `PermissionDecisionInspectionResult`.
- Modify `branespace/app/services/permissions/__init__.py`
  - Exports the read-only query and DTO without importing permission grant command internals.
- Modify `branespace/app/cli/main.py`
  - Adds `permission-decisions inspect` and deterministic key/value output.
- Create `tests/test_permission_decision_inspection.py`
  - Owns app-service inspection tests, real probe dogfood tests, and temporary higher-risk fixture tests.
- Modify `tests/test_cli.py`
  - Adds CLI allowed, denied, unavailable, and invalid-input tests.
- Modify `tests/test_architecture.py` only if implementation creates a new bypass risk that needs an explicit guard.

Final hardening added a focused SQLite sidecar-aware read-only helper under
`branespace/data_layer/sqlite/database/manager.py` and routed existing
read adapters through it so diagnostics do not create WAL/SHM sidecars.
No schema changes, migrations, or durable decision tables are expected.

No production changes are expected in:

- `branespace/kernel/services/permissions/broker.py`
- `branespace/kernel/services/capabilities/registry.py`
- `branespace/surfaces/http`
- `plugins/system.provider_probe`
- `plugins/system.caller_probe`
- `shell/`

## Constants

Use these exact identities:

```text
Provider probe plugin id: ai.branespace.system.provider_probe
Provider probe provider id: ai.branespace.system.provider_probe.default
Caller probe plugin id: ai.branespace.system.caller_probe
Probe capability name: system.provider_probe.observe
Allowed low-risk reason: declared low-risk capability allowed.
No-provider reason: capability has no registered provider.
Unknown-caller reason: caller plugin is not registered.
Undeclared-caller reason: caller plugin did not declare required capability.
Ambiguous-provider reason: capability has multiple registered providers.
Grant-matched reason: explicit grant matched.
High-risk reason: risk class high requires an explicit grant.
```

---

## Task 1: App-Service Decision Inspection

**Files:**
- Create: `tests/test_permission_decision_inspection.py`
- Create: `branespace/app/services/permissions/decision_queries.py`
- Modify: `branespace/app/services/permissions/dtos.py`
- Modify: `branespace/app/services/permissions/__init__.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_permission_decision_inspection.py` with tests that use these imports and constants:

```python
from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.permissions.commands import grant_permission
from branespace.app.services.permissions.decision_queries import (
    inspect_permission_decision,
)
from branespace.app.services.plugins.commands import (
    activate_plugin,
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
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import (
    PermissionValidationError,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"
```

The test class must include these tests with the exact behavioral assertions:

```python
class PermissionDecisionInspectionTests(unittest.TestCase):
    def test_invalid_input_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_permission_decision(
                    home=app_home,
                    caller_plugin_id=" padded ",
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertFalse(result.decision_available)
            self.assertIsNone(result.allowed)
            self.assertEqual(result.database_error, "database missing")
            self.assertEqual(result.provider_status, "none")
            self.assertEqual(result.provider_count, 0)
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)
            self.assertFalse(database_path(app_home).exists())

    def test_no_active_provider_denies_with_broker_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "capability has no registered provider.")
            self.assertEqual(result.provider_status, "none")
            self.assertEqual(result.provider_count, 0)

    def test_provider_probe_only_denies_unknown_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "caller plugin is not registered.")
            self.assertEqual(result.provider_status, "unambiguous")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_id, PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.risk_class, "low")
            self.assertFalse(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_provider_and_caller_probes_allow_low_risk_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertTrue(result.allowed)
            self.assertEqual(result.reason, "declared low-risk capability allowed.")
            self.assertEqual(result.provider_status, "unambiguous")
            self.assertEqual(result.provider_count, 1)
            self.assertEqual(result.provider_id, PROVIDER_ID)
            self.assertEqual(result.provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.risk_class, "low")
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)

    def test_active_caller_without_declared_requirement_is_denied(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=PROVIDER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.decision_available)
            self.assertFalse(result.allowed)
            self.assertEqual(
                result.reason,
                "caller plugin did not declare required capability.",
            )
            self.assertTrue(result.caller_active)
            self.assertFalse(result.caller_declares_capability)

    def test_high_risk_fixture_denies_without_grant_and_allows_with_grant(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_provider_fixture(source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, source_root)

            denied = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(source_root,),
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )
            allowed = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(source_root,),
            )

            self.assertFalse(denied.allowed)
            self.assertEqual(denied.reason, "risk class high requires an explicit grant.")
            self.assertEqual(denied.risk_class, "high")
            self.assertTrue(allowed.allowed)
            self.assertEqual(allowed.reason, "explicit grant matched.")

    def test_wrong_risk_grant_does_not_allow_high_risk_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_provider_fixture(source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_caller_fixture(source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, source_root)
            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="low",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(source_root,),
            )

            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "risk class high requires an explicit grant.")

    def test_ambiguous_providers_deny_without_routing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            source_root = root / "plugins"
            write_provider_fixture(source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            write_caller_fixture(source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, source_root)
            install_enable_activate_plugin(app_home, SECOND_HIGH_PROVIDER_PLUGIN_ID, source_root)
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, source_root)

            result = inspect_permission_decision(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(source_root,),
            )

            self.assertFalse(result.allowed)
            self.assertEqual(result.reason, "capability has multiple registered providers.")
            self.assertEqual(result.provider_status, "ambiguous")
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.provider_id)
            self.assertIsNone(result.provider_plugin_id)
            self.assertIsNone(result.risk_class)

    def test_inspection_appends_no_events_or_lifecycle_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_states = lifecycle_states(app_home)

            inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_states)

    def test_inspection_does_not_trigger_runtime_observations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, "ai.branespace.system.runtime_probe")

            inspect_permission_decision(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertNotIn(
                "kernel.plugin.runtime.observation.recorded",
                event_types(app_home),
            )
```

Add these helpers to the same test file:

```python
def initialized_home(root: Path) -> Path:
    app_home = ensure_home(root / ".branespace")
    initialize_database(app_home)
    return app_home


def install_enable_activate_plugin(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path = PLUGIN_SOURCE_ROOT,
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=(plugin_source_root,),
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
        plugin_source_roots=(plugin_source_root,),
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def write_provider_fixture(source_root: Path, plugin_id: str, provider_id: str) -> None:
    module_name = plugin_id.rsplit(".", maxsplit=1)[-1]
    plugin_dir = source_root / module_name
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir / "plugin.json",
        plugin_id=plugin_id,
        name=plugin_id,
        entrypoints={"python": f"{module_name}:register"},
        provides=(
            {
                "name": HIGH_CAPABILITY_NAME,
                "risk_class": "high",
            },
        ),
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "from __future__ import annotations\n\n"
        "def register(context):\n"
        f"    context.provide_capability(provider_id={provider_id!r}, "
        f"capability_name={HIGH_CAPABILITY_NAME!r}, risk_class='high')\n",
        encoding="utf-8",
    )


def write_caller_fixture(source_root: Path) -> None:
    plugin_dir = source_root / "high_caller"
    plugin_dir.mkdir(parents=True)
    write_manifest(
        plugin_dir / "plugin.json",
        plugin_id=HIGH_CALLER_PLUGIN_ID,
        name=HIGH_CALLER_PLUGIN_ID,
        entrypoints={"python": "high_caller:register"},
        requires=(HIGH_CAPABILITY_NAME,),
    )
    (plugin_dir / "high_caller.py").write_text(
        "from __future__ import annotations\n\n"
        "def register(context):\n"
        "    return None\n",
        encoding="utf-8",
    )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    name: str,
    entrypoints: dict[str, str],
    provides: tuple[dict[str, str], ...] = (),
    requires: tuple[str, ...] = (),
) -> None:
    path.write_text(
        json.dumps(
            {
                "id": plugin_id,
                "name": name,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": entrypoints,
                "capabilities": {
                    "provides": list(provides),
                    "requires": list(requires),
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {},
            }
        ),
        encoding="utf-8",
    )


def event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def lifecycle_states(app_home: Path) -> tuple[tuple[str, str], ...]:
    with closing(connect_database(database_path(app_home))) as connection:
        return tuple(
            (record.plugin_id, record.state.value)
            for record in SQLitePluginLifecycleStore(connection).list_records()
        )
```

- [ ] **Step 2: Run app-service tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_decision_inspection -v
```

Expected: FAIL with `ModuleNotFoundError` or import error for `branespace.app.services.permissions.decision_queries`.

- [ ] **Step 3: Add the DTO**

Modify `branespace/app/services/permissions/dtos.py` by adding this dataclass after `PermissionGrantListResult`:

```python
@dataclass(frozen=True)
class PermissionDecisionInspectionResult:
    app_home: Path
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    caller_plugin_id: str
    capability_name: str
    decision_available: bool
    allowed: bool | None
    reason: str | None
    provider_status: str
    provider_count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None
    caller_active: bool
    caller_declares_capability: bool
```

- [ ] **Step 4: Implement read-only decision query**

Create `branespace/app/services/permissions/decision_queries.py` with:

```python
from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.kernel.domain.permissions import (
    PermissionRequest,
    PermissionValidationError,
    require_non_empty,
)
from branespace.kernel.services.permissions.broker import PermissionBroker

from .dtos import PermissionDecisionInspectionResult


def inspect_permission_decision(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    plugin_source_roots: Iterable[Path] = (),
) -> PermissionDecisionInspectionResult:
    normalized_caller_plugin_id = validate_required_text(
        "caller_plugin_id",
        caller_plugin_id,
    )
    normalized_capability_name = validate_required_text(
        "capability_name",
        capability_name,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            database_error="database missing",
        )

    runtime_result = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    provider_diagnostics = provider_fields(
        runtime_result.active_capabilities.descriptors_for(normalized_capability_name)
    )
    caller_active = runtime_result.active_capabilities.has_plugin(normalized_caller_plugin_id)
    caller_declares_capability = runtime_result.active_capabilities.plugin_requires(
        normalized_caller_plugin_id,
        normalized_capability_name,
    )
    if runtime_result.lifecycle_error is not None or runtime_result.activation_error is not None:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
            **provider_diagnostics,
        )

    try:
        with closing(connect_database(db_path)) as connection:
            grants = tuple(
                record.to_grant()
                for record in SQLitePermissionGrantStore(connection).list_grants()
            )
    except DATABASE_OPERATION_ERRORS as exc:
        return unavailable_result(
            app_home=app_home,
            caller_plugin_id=normalized_caller_plugin_id,
            capability_name=normalized_capability_name,
            database_error=str(exc),
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
            **provider_diagnostics,
        )

    request = PermissionRequest(
        caller_plugin_id=normalized_caller_plugin_id,
        capability_name=normalized_capability_name,
    )
    decision = PermissionBroker(
        active_capabilities=runtime_result.active_capabilities,
        grants=grants,
    ).decide(request)
    return PermissionDecisionInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
        caller_plugin_id=normalized_caller_plugin_id,
        capability_name=normalized_capability_name,
        decision_available=True,
        allowed=decision.allowed,
        reason=decision.reason,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        **provider_diagnostics,
    )


def validate_required_text(field_name: str, value: str) -> str:
    try:
        require_non_empty(field_name, value)
    except PermissionValidationError:
        raise
    return value


def provider_fields(descriptors) -> dict[str, object]:
    provider_count = len(descriptors)
    if provider_count == 0:
        return {
            "provider_status": "none",
            "provider_count": 0,
            "provider_id": None,
            "provider_plugin_id": None,
            "risk_class": None,
        }
    if provider_count > 1:
        return {
            "provider_status": "ambiguous",
            "provider_count": provider_count,
            "provider_id": None,
            "provider_plugin_id": None,
            "risk_class": None,
        }
    descriptor = descriptors[0]
    return {
        "provider_status": "unambiguous",
        "provider_count": 1,
        "provider_id": descriptor.provider_id,
        "provider_plugin_id": descriptor.provider_plugin_id,
        "risk_class": descriptor.risk_class.value,
    }


def unavailable_result(
    *,
    app_home: Path,
    caller_plugin_id: str,
    capability_name: str,
    database_error: str | None = None,
    runtime_lifecycle_error: str | None = None,
    runtime_activation_error: str | None = None,
    source_error_count: int = 0,
    source_conflict_count: int = 0,
    provider_status: str = "none",
    provider_count: int = 0,
    provider_id: str | None = None,
    provider_plugin_id: str | None = None,
    risk_class: str | None = None,
    caller_active: bool = False,
    caller_declares_capability: bool = False,
) -> PermissionDecisionInspectionResult:
    return PermissionDecisionInspectionResult(
        app_home=app_home,
        database_error=database_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        decision_available=False,
        allowed=None,
        reason=None,
        provider_status=provider_status,
        provider_count=provider_count,
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        risk_class=risk_class,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
    )
```

- [ ] **Step 5: Export the read-only query without importing commands**

Modify `branespace/app/services/permissions/__init__.py` so it imports and exports:

```python
from branespace.app.services.permissions.decision_queries import (
    inspect_permission_decision,
)
from branespace.app.services.permissions.dtos import (
    PermissionDecisionInspectionResult,
    PermissionGrantListResult,
    PermissionGrantResult,
)
```

and includes `"PermissionDecisionInspectionResult"` and `"inspect_permission_decision"` in `__all__`. Do not import `grant_permission` or `PermissionGrantCommandResult` from the package root.

- [ ] **Step 6: Run app-service tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_decision_inspection -v
```

Expected: PASS. The expected count is 15 tests.

- [ ] **Step 7: Run related permission/runtime tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_broker tests.test_permission_grant_commands tests.test_system_provider_probe_plugin tests.test_system_caller_probe_plugin -v
```

Expected: PASS.

- [ ] **Step 8: Commit Task 1**

Run:

```bash
git add branespace/app/services/permissions/dtos.py \
  branespace/app/services/permissions/__init__.py \
  branespace/app/services/permissions/decision_queries.py \
  tests/test_permission_decision_inspection.py
git commit -m "Add permission decision inspection query"
```

---

## Task 2: CLI Permission Decision Inspection

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add `PROJECT_ROOT = Path(__file__).resolve().parents[1]` near the imports in `tests/test_cli.py`.

Add these tests to `BranespaceCliTests` near the permission grant CLI tests:

```python
    def test_permission_decisions_inspect_reports_allowed_probe_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: allowed", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn(
                "provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("risk_class: low", stdout)
            self.assertIn("caller_active: yes", stdout)
            self.assertIn("caller_declares_capability: yes", stdout)

    def test_permission_decisions_inspect_reports_denied_broker_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: denied", stdout)
            self.assertIn("reason: caller plugin is not registered.", stdout)
            self.assertIn("provider_status: unambiguous", stdout)
            self.assertIn("caller_active: no", stdout)

    def test_permission_decisions_inspect_reports_unavailable_missing_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_permission_decisions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())
```

Add this helper method inside `BranespaceCliTests` before `run_cli`:

```python
    def install_enable_activate(
        self,
        app_home: Path,
        plugin_id: str,
        plugin_source_root: Path,
    ) -> None:
        self.run_cli(
            [
                "plugins",
                "install",
                plugin_id,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )
        self.run_cli(
            [
                "plugins",
                "enable",
                plugin_id,
                "--home",
                str(app_home),
            ]
        )
        self.run_cli(
            [
                "plugins",
                "activate",
                plugin_id,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )
```

- [ ] **Step 2: Run CLI tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_allowed_probe_decision tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_denied_broker_decision tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_unavailable_missing_database tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_rejects_invalid_input -v
```

Expected: FAIL because argparse does not know `permission-decisions`.

- [ ] **Step 3: Add CLI parser and imports**

Modify `branespace/app/cli/main.py` imports:

```python
from branespace.app.services.permissions import (
    PermissionDecisionInspectionResult,
    PermissionGrantListResult,
    PermissionGrantResult,
    inspect_permission_decision,
    list_permission_grants,
)
```

Add a parser group after `permission-grants`:

```python
    permission_decisions_parser = subcommands.add_parser(
        "permission-decisions",
        help="Inspect read-only capability permission decisions.",
    )
    permission_decision_subcommands = permission_decisions_parser.add_subparsers(
        dest="permission_decisions_command",
        required=True,
    )
    permission_decisions_inspect_parser = permission_decision_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller can request an active capability.",
    )
    add_home_argument(permission_decisions_inspect_parser)
    add_plugin_source_roots_argument(permission_decisions_inspect_parser)
    permission_decisions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    permission_decisions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    permission_decisions_inspect_parser.set_defaults(
        func=run_permission_decisions_inspect
    )
```

- [ ] **Step 4: Add CLI runner and formatter**

Add this runner near the permission grant runners:

```python
def run_permission_decisions_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_permission_decision(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_permission_decision_inspection_result(result)
    return 0
```

Add this formatter near `print_permission_grant_command_result`:

```python
def print_permission_decision_inspection_result(
    result: PermissionDecisionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.decision_available:
        print("Permission decision: unavailable")
        print(f"reason: {permission_decision_unavailable_reason(result)}")
    else:
        decision = "allowed" if result.allowed else "denied"
        print(f"Permission decision: {decision}")
        print(f"reason: {result.reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"provider_status: {result.provider_status}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_id: {result.provider_id or 'none'}")
    print(f"provider_plugin_id: {result.provider_plugin_id or 'none'}")
    print(f"risk_class: {result.risk_class or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def permission_decision_unavailable_reason(
    result: PermissionDecisionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "decision unavailable"


def yes_no(value: bool) -> str:
    return "yes" if value else "no"
```

If `yes_no` conflicts with existing helper naming, keep this exact behavior with a more local name such as `format_yes_no`.

- [ ] **Step 5: Run CLI tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_allowed_probe_decision tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_denied_broker_decision tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_reports_unavailable_missing_database tests.test_cli.BranespaceCliTests.test_permission_decisions_inspect_rejects_invalid_input -v
```

Expected: PASS.

- [ ] **Step 6: Run full CLI and permission tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli tests.test_permission_decision_inspection tests.test_permission_grant_commands tests.test_permission_grant_queries -v
```

Expected: PASS.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add permission decision inspection CLI"
```

---

## Task 3: Final Verification And Scope Review

**Files:**
- Modify: `docs/adr/ADR-027-capability-permission-decision-inspection.md`
- Modify: `docs/superpowers/specs/2026-06-22-capability-permission-decision-inspection-design.md`
- No implementation edits expected unless verification reveals a focused bug.

- [ ] **Step 1: Confirm ADR/spec accepted status**

Check:

```bash
sed -n '1,20p' docs/adr/ADR-027-capability-permission-decision-inspection.md
sed -n '1,20p' docs/superpowers/specs/2026-06-22-capability-permission-decision-inspection-design.md
```

Expected:

```text
ADR status: Accepted
Spec status: Approved. Mirrors ADR-027 Option B.
```

- [ ] **Step 2: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 3: Run lint and format checks**

Run:

```bash
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected: both pass.

- [ ] **Step 4: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 5: Verify ADR-027 scope boundaries**

Run:

```bash
rg -n "@router\\.(post|put|patch|delete)" branespace/surfaces/http tests
rg -n "invoke_provider|route_capability|provider routing|execute_provider|PermissionBroker" plugins branespace/surfaces/http tests/test_permission_decision_inspection.py
rg -n "grant_permission\\(" branespace/app/services/permissions/decision_queries.py branespace/surfaces/http
rg -n "CommandPolicy|CommandRequest|LOCAL_CLI_COMMAND_ORIGIN" branespace/app/services/permissions/decision_queries.py
rg -n "record_observation|deliver_app_lifecycle_ready|mount_plugin_runtime|load_and_mount_plugin_runtime|start\\(" branespace/app/services/permissions/decision_queries.py
find plugins -maxdepth 1 -name "__init__.py" -print
git diff --name-status main...HEAD
```

Expected:

- mutating HTTP decorator matches appear only in architecture test guard strings;
- no provider invocation/routing implementation appears in the HTTP surface or plugins;
- `PermissionBroker` appears in the app-service decision query and tests only as policy evaluation, not routing or invocation;
- decision query does not call `grant_permission`;
- decision query does not import command policy or command origins;
- decision query does not mount/start runtime or deliver lifecycle hooks;
- no top-level `plugins/__init__.py`;
- changed implementation files are limited to app services, CLI, tests, and ADR/spec/plan docs.

- [ ] **Step 6: Inspect branch diff**

Run:

```bash
git diff main...HEAD --stat
git diff --name-status main...HEAD
```

Expected: changes are limited to ADR-027 docs, the permission decision
inspection app service, CLI, and tests.

---

## Review Checklist

Before merging, verify:

- ADR-027 is accepted and matches implementation.
- Decision inspection is read-only and does not use command admission.
- Denied broker decisions exit 0 in CLI as successful inspections.
- Missing database/runtime diagnostic states are unavailable results, not fabricated broker denials.
- Invalid input exits non-zero and does not create home/database state.
- Real provider/caller probes prove the low-risk allowed path.
- Temporary fixtures prove grant-required and ambiguous-provider behavior.
- Permission grants are read but never mutated by the inspection query.
- Runtime loading is used only diagnostically and does not start lifecycle delivery.
- HTTP remains unchanged.
- Provider routing and invocation remain absent.
- No checked-in plugin manifests or runtime modules are changed.
- No data-layer migrations or durable decision tables are added.
