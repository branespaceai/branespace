# Capability Request Admission Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add read-only capability request admission inspection that composes explicit route selection with selected-provider permission policy without invoking providers.

**Architecture:** Keep routing and permission policy separate. Add a selected-provider permission entrypoint in the kernel broker, then compose runtime loading, route policy, grant reads, and broker admission in a transport-neutral app-service query. Expose only a CLI diagnostic; HTTP, provider callables, invocation, jobs/runs/moves, migrations, and grant mutation remain out of scope.

**Tech Stack:** Python 3.14, dataclasses, existing `unittest` suite, existing SQLite read-only grant store, existing CLI `argparse` patterns, Ruff.

---

## File Structure

- Modify `docs/adr/ADR-029-capability-request-admission-boundary.md`
  - Status is already accepted by user review.
- Modify `docs/superpowers/specs/2026-06-23-capability-request-admission-boundary-design.md`
  - Status is already approved by user review.
- Modify `branespace/kernel/services/permissions/broker.py`
  - Add selected-provider permission policy without changing existing `decide(...)` behavior.
- Create `branespace/app/services/capability_admissions/__init__.py`
  - Export admission DTOs and inspection query.
- Create `branespace/app/services/capability_admissions/dtos.py`
  - Own transport-neutral admission inspection DTOs.
- Create `branespace/app/services/capability_admissions/queries.py`
  - Compose runtime loading, route policy, durable grant reads, and selected-provider broker policy.
- Modify `branespace/app/cli/main.py`
  - Add `capability-admissions inspect` and deterministic key/value output.
- Modify `tests/test_permission_broker.py`
  - Add selected-provider broker policy tests and existing-behavior guard tests.
- Create `tests/test_capability_admission_inspection.py`
  - Add app-service tests for admitted, denied, not-routed, unavailable, and inert behavior.
- Modify `tests/test_cli.py`
  - Add CLI inspection tests.
- Modify `tests/test_architecture.py`
  - Add static boundary guard for admission inspection imports.

Do not modify `branespace/surfaces`, `branespace/app/server`, `branespace/data_layer` schema/migrations, top-level `plugins/`, provider probe manifests, caller probe manifests, or frontend/shell code.

---

### Task 1: Selected-Provider Permission Policy

**Files:**
- Modify: `branespace/kernel/services/permissions/broker.py`
- Modify: `tests/test_permission_broker.py`

- [ ] **Step 1: Write failing selected-provider broker tests**

Add these imports to `tests/test_permission_broker.py` if missing:

```python
from branespace.kernel.domain.permissions import (
    PermissionDecision,
    PermissionGrant,
    PermissionRequest,
    PermissionValidationError,
    RiskClass,
)
```

Add these tests inside `PermissionBrokerTests`:

```python
    def test_decide_for_provider_allows_low_risk_selected_provider(self) -> None:
        registry = capability_registry(
            "filesystem.read",
            caller_requires=("filesystem.read",),
        )
        provider = registry.descriptor_for("filesystem.read")
        broker = PermissionBroker(active_capabilities=registry)

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            provider,
        )

        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "declared low-risk capability allowed.")

    def test_decide_for_provider_uses_explicit_provider_when_capability_is_ambiguous(
        self,
    ) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(plugin_id="core.provider_a"),
                ActivePluginDescriptor(plugin_id="core.provider_b"),
                ActivePluginDescriptor(
                    plugin_id="core.chat",
                    required_capabilities=("filesystem.read",),
                ),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="core.provider_a.filesystem.read",
                    provider_plugin_id="core.provider_a",
                    capability_name="filesystem.read",
                    risk_class=RiskClass.LOW,
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="core.provider_b.filesystem.read",
                    provider_plugin_id="core.provider_b",
                    capability_name="filesystem.read",
                    risk_class=RiskClass.LOW,
                ),
            ),
        )
        broker = PermissionBroker(active_capabilities=registry)
        provider = registry.descriptors_for("filesystem.read")[1]

        implicit = broker.decide(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            )
        )
        explicit = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            provider,
        )

        self.assertFalse(implicit.allowed)
        self.assertEqual(implicit.reason, "capability has multiple registered providers.")
        self.assertTrue(explicit.allowed)
        self.assertEqual(explicit.reason, "declared low-risk capability allowed.")

    def test_decide_for_provider_denies_mismatched_selected_provider(self) -> None:
        registry = capability_registry(
            "filesystem.read",
            caller_requires=("filesystem.write",),
        )
        broker = PermissionBroker(active_capabilities=registry)
        provider = registry.descriptor_for("filesystem.read")

        decision = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            ),
            provider,
        )

        self.assertFalse(decision.allowed)
        self.assertEqual(
            decision.reason,
            "selected provider does not provide requested capability.",
        )

    def test_decide_for_provider_requires_grant_for_selected_high_risk_provider(
        self,
    ) -> None:
        registry = capability_registry(
            "filesystem.write",
            risk_class=RiskClass.HIGH,
            caller_requires=("filesystem.write",),
        )
        provider = registry.descriptor_for("filesystem.write")

        denied = PermissionBroker(active_capabilities=registry).decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            ),
            provider,
        )
        allowed = PermissionBroker(
            active_capabilities=registry,
            grants=(
                PermissionGrant(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.write",
                    risk_class=RiskClass.HIGH,
                ),
            ),
        ).decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
            ),
            provider,
        )

        self.assertFalse(denied.allowed)
        self.assertEqual(denied.reason, "risk class high requires an explicit grant.")
        self.assertTrue(allowed.allowed)
        self.assertEqual(allowed.reason, "explicit grant matched.")

    def test_decide_for_provider_denies_unknown_and_undeclared_callers(self) -> None:
        registry = capability_registry(
            "filesystem.read",
            caller_requires=(),
        )
        provider = registry.descriptor_for("filesystem.read")
        broker = PermissionBroker(active_capabilities=registry)

        missing = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="missing.plugin",
                capability_name="filesystem.read",
            ),
            provider,
        )
        undeclared = broker.decide_for_provider(
            PermissionRequest(
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
            ),
            provider,
        )

        self.assertFalse(missing.allowed)
        self.assertEqual(missing.reason, "caller plugin is not registered.")
        self.assertFalse(undeclared.allowed)
        self.assertEqual(
            undeclared.reason,
            "caller plugin did not declare required capability.",
        )

    def test_decide_for_provider_rejects_malformed_provider_argument(self) -> None:
        broker = PermissionBroker(active_capabilities=capability_registry("filesystem.read"))

        with self.assertRaisesRegex(
            PermissionValidationError,
            "provider must be an ActiveCapabilityProviderDescriptor.",
        ):
            broker.decide_for_provider(
                PermissionRequest(
                    caller_plugin_id="core.chat",
                    capability_name="filesystem.read",
                ),
                "not a provider",  # type: ignore[arg-type]
            )
```

- [ ] **Step 2: Run broker tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_broker
```

Expected: fail because `PermissionBroker` has no `decide_for_provider`.

- [ ] **Step 3: Implement selected-provider policy**

Update `branespace/kernel/services/permissions/broker.py`:

```python
from branespace.kernel.domain.permissions import (
    PermissionDecision,
    PermissionGrant,
    PermissionRequest,
    PermissionValidationError,
    RiskClass,
)
```

Replace the body of `PermissionBroker.decide(...)` and add the two new methods:

```python
    def decide(self, request: PermissionRequest) -> PermissionDecision:
        try:
            descriptor = self._active_capabilities.descriptor_for(request.capability_name)
        except CapabilityNotFoundError:
            return deny(request, "capability has no registered provider.")
        except CapabilityAmbiguityError:
            return deny(request, "capability has multiple registered providers.")

        return self._decide_against_descriptor(request, descriptor)

    def decide_for_provider(
        self,
        request: PermissionRequest,
        provider: ActiveCapabilityProviderDescriptor,
    ) -> PermissionDecision:
        if not isinstance(provider, ActiveCapabilityProviderDescriptor):
            raise PermissionValidationError(
                "provider must be an ActiveCapabilityProviderDescriptor."
            )
        if provider.capability_name != request.capability_name:
            return deny(request, "selected provider does not provide requested capability.")
        return self._decide_against_descriptor(request, provider)

    def _decide_against_descriptor(
        self,
        request: PermissionRequest,
        descriptor: ActiveCapabilityProviderDescriptor,
    ) -> PermissionDecision:
        if not self._active_capabilities.has_plugin(request.caller_plugin_id):
            return deny(request, "caller plugin is not registered.")

        if not self._active_capabilities.plugin_requires(
            request.caller_plugin_id,
            request.capability_name,
        ):
            return deny(request, "caller plugin did not declare required capability.")

        if matching_grant(request, descriptor) in self._grants:
            return allow(request, "explicit grant matched.")

        if descriptor.risk_class is RiskClass.LOW:
            return allow(request, "declared low-risk capability allowed.")

        return deny(
            request,
            f"risk class {descriptor.risk_class.value} requires an explicit grant.",
        )
```

Remove the duplicated caller/grant/risk logic from the old `decide(...)` body after the new helper is added.

- [ ] **Step 4: Run broker tests and verify pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_permission_broker
```

Expected: all permission broker tests pass.

- [ ] **Step 5: Lint touched files**

Run:

```bash
.venv/bin/python -m ruff check branespace/kernel/services/permissions/broker.py tests/test_permission_broker.py
.venv/bin/python -m ruff format --check branespace/kernel/services/permissions/broker.py tests/test_permission_broker.py
```

Expected: both commands pass.

- [ ] **Step 6: Commit kernel selected-provider policy**

Run:

```bash
git add branespace/kernel/services/permissions/broker.py tests/test_permission_broker.py
git commit -m "Add selected provider permission admission"
```

---

### Task 2: Admission App-Service Query

**Files:**
- Create: `branespace/app/services/capability_admissions/__init__.py`
- Create: `branespace/app/services/capability_admissions/dtos.py`
- Create: `branespace/app/services/capability_admissions/queries.py`
- Create: `tests/test_capability_admission_inspection.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_capability_admission_inspection.py`. Keep all fixture helpers local to this file; do not import helper functions from other test modules. Start with these constants and imports:

```python
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.capability_admissions import inspect_capability_admission
from branespace.app.services.permissions.commands import grant_permission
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
from branespace.kernel.domain.capability_routing import CapabilityRouteValidationError
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import PermissionValidationError

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CALLER_PLUGIN_ID = "ai.branespace.system.caller_probe"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
HIGH_CALLER_PLUGIN_ID = "ai.branespace.fixture.high_caller"
BROKEN_RUNTIME_PLUGIN_ID = "ai.branespace.fixture.broken_runtime"
HIGH_CAPABILITY_NAME = "fixture.high.observe"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"

RUNTIME_PROBE_PLUGIN_ID = "ai.branespace.system.runtime_probe"
RUNTIME_OBSERVATION_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
EXPECTED_PROVIDER_DIAGNOSTIC_LIMIT = 50
```

Add these initial test methods:

```python
class CapabilityAdmissionInspectionTests(unittest.TestCase):
    def test_invalid_caller_plugin_id_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                PermissionValidationError,
                "caller_plugin_id must not be empty or padded.",
            ):
                inspect_capability_admission(
                    home=app_home,
                    caller_plugin_id=" padded ",
                    capability_name=CAPABILITY_NAME,
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_invalid_provider_id_rejects_before_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                CapabilityRouteValidationError,
                "provider_id must not be empty or padded.",
            ):
                inspect_capability_admission(
                    home=app_home,
                    caller_plugin_id=CALLER_PLUGIN_ID,
                    capability_name=CAPABILITY_NAME,
                    provider_id=" padded ",
                    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
                )

            self.assertFalse(app_home.exists())

    def test_missing_database_reports_unavailable_without_creating_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.app_home, app_home.resolve())
            self.assertEqual(result.database_error, "database missing")
            self.assertIsNone(result.grant_read_error)
            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNone(result.admission_reason)
            self.assertIsNone(result.route_state)
            self.assertIsNone(result.permission_allowed)
            self.assertEqual(result.provider_count, 0)
            self.assertEqual(result.provider_omitted_count, 0)
            self.assertEqual(result.providers, ())
            self.assertFalse(database_path(result.app_home).exists())

    def test_provider_and_caller_active_admits_low_risk_capability(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "admitted")
            self.assertEqual(result.admission_reason, "declared low-risk capability allowed.")
            self.assertEqual(result.route_state, "selected")
            self.assertEqual(result.route_reason, "exactly one provider matched capability.")
            self.assertEqual(result.selected_provider_id, PROVIDER_ID)
            self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
            self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
            self.assertEqual(result.selected_risk_class, "low")
            self.assertTrue(result.permission_allowed)
            self.assertEqual(result.permission_reason, "declared low-risk capability allowed.")
            self.assertTrue(result.caller_active)
            self.assertTrue(result.caller_declares_capability)

    def test_multiple_providers_without_explicit_provider_are_not_routed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertTrue(result.admission_available)
            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "ambiguous")
            self.assertEqual(
                result.admission_reason,
                "route ambiguous (capability has multiple active providers.)",
            )
            self.assertIsNone(result.permission_allowed)
            self.assertEqual(result.provider_count, 2)
            self.assertIsNone(result.selected_provider_id)

    def test_explicit_provider_id_disambiguates_and_uses_selected_provider_policy(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
            write_provider_fixture(
                plugin_source_root,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                SECOND_HIGH_PROVIDER_ID,
            )
            write_caller_fixture(plugin_source_root)
            install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
            install_enable_activate_plugin(
                app_home,
                SECOND_HIGH_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            install_enable_activate_plugin(app_home, HIGH_CALLER_PLUGIN_ID, plugin_source_root)

            denied = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            grant_permission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            admitted = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=HIGH_CALLER_PLUGIN_ID,
                capability_name=HIGH_CAPABILITY_NAME,
                provider_id=SECOND_HIGH_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(denied.admission_state, "denied")
            self.assertFalse(denied.permission_allowed)
            self.assertEqual(denied.selected_provider_id, SECOND_HIGH_PROVIDER_ID)
            self.assertEqual(
                denied.permission_reason,
                "risk class high requires an explicit grant.",
            )
            self.assertEqual(admitted.admission_state, "admitted")
            self.assertTrue(admitted.permission_allowed)
            self.assertEqual(admitted.permission_reason, "explicit grant matched.")
```

Also add tests for invalid provider, capability mismatch, source discovery error, source conflict, runtime import failure, grant read failure, event/lifecycle inertness, runtime observation inertness, and provider cap:

```python
    def test_unknown_provider_id_is_not_routed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                provider_id="ai.branespace.missing.default",
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(result.admission_state, "not_routed")
            self.assertEqual(result.route_state, "invalid_provider")
            self.assertIsNone(result.permission_allowed)

    def test_source_discovery_error_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            plugin_source_root = root / "plugins"
            write_malformed_manifest(plugin_source_root / "broken" / "plugin.json")

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertEqual(result.source_error_count, 1)
            self.assertEqual(result.source_conflict_count, 0)
            self.assertIsNone(result.route_state)

    def test_grant_read_failure_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                connection.execute("DROP TABLE permission_grants")

            result = inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertFalse(result.admission_available)
            self.assertEqual(result.admission_state, "unavailable")
            self.assertIsNotNone(result.grant_read_error)
            self.assertIsNone(result.permission_allowed)

    def test_admission_inspection_appends_no_events_and_changes_no_lifecycle_state(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(Path(tmpdir))
            install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
            install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID)
            before_events = event_types(app_home)
            before_lifecycle = lifecycle_states(app_home)

            inspect_capability_admission(
                home=app_home,
                caller_plugin_id=CALLER_PLUGIN_ID,
                capability_name=CAPABILITY_NAME,
                plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
            )

            self.assertEqual(event_types(app_home), before_events)
            self.assertEqual(lifecycle_states(app_home), before_lifecycle)
```

Define local helper functions with these exact names and behavior: `initialized_home` creates an ensured home and runs `initialize_database`; `install_enable_activate_plugin` calls `install_plugin`, `enable_plugin`, and `activate_plugin` with `LOCAL_CLI_COMMAND_ORIGIN`; `write_provider_fixture` writes a plugin manifest and runtime module that calls `context.provide_capability`; `write_caller_fixture` writes a plugin manifest that requires `HIGH_CAPABILITY_NAME`; `write_broken_runtime_fixture` writes a plugin with an entrypoint that raises during import or registration; `write_malformed_manifest` writes invalid manifest JSON shape; `write_manifest` writes a complete `plugin.json`; `event_types` reads event types with `SQLiteEventStore`; and `lifecycle_states` reads lifecycle states with `SQLitePluginLifecycleStore`. Do not import these helpers from another test module.

- [ ] **Step 2: Run app-service tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_admission_inspection
```

Expected: fail because `branespace.app.services.capability_admissions` does not exist.

- [ ] **Step 3: Create admission DTOs**

Create `branespace/app/services/capability_admissions/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CapabilityAdmissionProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityAdmissionInspectionResult:
    app_home: Path
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    admission_available: bool
    admission_state: str
    admission_reason: str | None
    route_state: str | None
    route_reason: str | None
    provider_count: int
    provider_omitted_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    providers: tuple[CapabilityAdmissionProviderResult, ...]
```

- [ ] **Step 4: Create admission query implementation**

Create `branespace/app/services/capability_admissions/queries.py` with this structure:

```python
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.plugin_runtime import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.permissions.store import (
    PermissionGrantReadError,
    read_permission_grants,
)
from branespace.kernel.domain.capability_routing import (
    CapabilityRouteProvider,
    CapabilityRouteRequest,
    CapabilityRouteState,
)
from branespace.kernel.domain.permissions import PermissionRequest
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy
from branespace.kernel.services.permissions.broker import PermissionBroker

from .dtos import CapabilityAdmissionInspectionResult, CapabilityAdmissionProviderResult

PROVIDER_DIAGNOSTIC_LIMIT = 50


@dataclass(frozen=True)
class RuntimeFailureDiagnostics:
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int

    @staticmethod
    def none() -> RuntimeFailureDiagnostics:
        return RuntimeFailureDiagnostics(
            failed_import_count=0,
            failed_entrypoint_count=0,
            failed_provider_validation_count=0,
        )

    @property
    def has_failures(self) -> bool:
        return (
            self.failed_import_count
            + self.failed_entrypoint_count
            + self.failed_provider_validation_count
        ) > 0
```

Add `inspect_capability_admission(...)`:

```python
def inspect_capability_admission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityAdmissionInspectionResult:
    permission_request = PermissionRequest(
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
    )
    route_request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )

    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return unavailable_result(
            app_home=app_home,
            permission_request=permission_request,
            route_request=route_request,
            database_error="database missing",
            grant_read_error=None,
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
            caller_active=False,
            caller_declares_capability=False,
        )

    runtime_result = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)
    active_capabilities = runtime_result.active_capabilities
    caller_active = active_capabilities.has_plugin(caller_plugin_id)
    caller_declares_capability = active_capabilities.plugin_requires(
        caller_plugin_id,
        capability_name,
    )

    if (
        runtime_result.source_error_count > 0
        or runtime_result.source_conflict_count > 0
        or runtime_result.lifecycle_error is not None
        or runtime_result.activation_error is not None
        or runtime_failures.has_failures
    ):
        return unavailable_result(
            app_home=app_home,
            permission_request=permission_request,
            route_request=route_request,
            database_error=None,
            grant_read_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    try:
        grants = tuple(record.to_grant() for record in read_permission_grants(db_path))
    except PermissionGrantReadError as exc:
        return unavailable_result(
            app_home=app_home,
            permission_request=permission_request,
            route_request=route_request,
            database_error=None,
            grant_read_error=str(exc),
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    route_decision = CapabilityRoutePolicy(active_capabilities).decide(route_request)
    providers = provider_results(route_decision.providers)
    selected = route_decision.selected_provider

    if route_decision.state is not CapabilityRouteState.SELECTED or selected is None:
        return routed_result(
            app_home=app_home,
            permission_request=permission_request,
            route_request=route_request,
            admission_state="not_routed",
            admission_reason=route_admission_reason(route_decision.state.value, route_decision.reason),
            route_state=route_decision.state.value,
            route_reason=route_decision.reason,
            provider_count=route_decision.provider_count,
            providers=providers,
            selected_provider=None,
            permission_allowed=None,
            permission_reason=None,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
            caller_active=caller_active,
            caller_declares_capability=caller_declares_capability,
        )

    selected_descriptor = active_descriptor_from_route_provider(selected)
    permission_decision = PermissionBroker(
        active_capabilities=active_capabilities,
        grants=grants,
    ).decide_for_provider(permission_request, selected_descriptor)
    admission_state = "admitted" if permission_decision.allowed else "denied"

    return routed_result(
        app_home=app_home,
        permission_request=permission_request,
        route_request=route_request,
        admission_state=admission_state,
        admission_reason=permission_decision.reason,
        route_state=route_decision.state.value,
        route_reason=route_decision.reason,
        provider_count=route_decision.provider_count,
        providers=providers,
        selected_provider=selected,
        permission_allowed=permission_decision.allowed,
        permission_reason=permission_decision.reason,
        runtime_failures=runtime_failures,
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
    )
```

Add helpers:

```python
def runtime_failure_diagnostics(
    plugin_results: Iterable[PluginRuntimeLoadResult],
) -> RuntimeFailureDiagnostics:
    results = tuple(plugin_results)
    return RuntimeFailureDiagnostics(
        failed_import_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_runtime_results(
            results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
    )


def count_runtime_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def provider_results(
    providers: tuple[CapabilityRouteProvider, ...],
) -> tuple[CapabilityAdmissionProviderResult, ...]:
    return tuple(
        CapabilityAdmissionProviderResult(
            provider_id=provider.provider_id,
            provider_plugin_id=provider.provider_plugin_id,
            capability_name=provider.capability_name,
            risk_class=provider.risk_class,
        )
        for provider in providers[:PROVIDER_DIAGNOSTIC_LIMIT]
    )


def active_descriptor_from_route_provider(
    provider: CapabilityRouteProvider,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
    )


def route_admission_reason(route_state: str, route_reason: str) -> str:
    return f"route {route_state} ({route_reason})"
```

Add `routed_result(...)` and `unavailable_result(...)`:

```python
def routed_result(
    *,
    app_home: Path,
    permission_request: PermissionRequest,
    route_request: CapabilityRouteRequest,
    admission_state: str,
    admission_reason: str,
    route_state: str,
    route_reason: str,
    provider_count: int,
    providers: tuple[CapabilityAdmissionProviderResult, ...],
    selected_provider: CapabilityRouteProvider | None,
    permission_allowed: bool | None,
    permission_reason: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
    caller_active: bool,
    caller_declares_capability: bool,
) -> CapabilityAdmissionInspectionResult:
    return CapabilityAdmissionInspectionResult(
        app_home=app_home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        requested_provider_id=route_request.provider_id,
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        admission_available=True,
        admission_state=admission_state,
        admission_reason=admission_reason,
        route_state=route_state,
        route_reason=route_reason,
        provider_count=provider_count,
        provider_omitted_count=max(provider_count - len(providers), 0),
        selected_provider_id=None if selected_provider is None else selected_provider.provider_id,
        selected_provider_plugin_id=(
            None if selected_provider is None else selected_provider.provider_plugin_id
        ),
        selected_capability_name=(
            None if selected_provider is None else selected_provider.capability_name
        ),
        selected_risk_class=None if selected_provider is None else selected_provider.risk_class,
        permission_allowed=permission_allowed,
        permission_reason=permission_reason,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        providers=providers,
    )


def unavailable_result(
    *,
    app_home: Path,
    permission_request: PermissionRequest,
    route_request: CapabilityRouteRequest,
    database_error: str | None,
    grant_read_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
    caller_active: bool,
    caller_declares_capability: bool,
) -> CapabilityAdmissionInspectionResult:
    return CapabilityAdmissionInspectionResult(
        app_home=app_home,
        caller_plugin_id=permission_request.caller_plugin_id,
        capability_name=permission_request.capability_name,
        requested_provider_id=route_request.provider_id,
        database_error=database_error,
        grant_read_error=grant_read_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=runtime_failures.failed_provider_validation_count,
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        admission_available=False,
        admission_state="unavailable",
        admission_reason=None,
        route_state=None,
        route_reason=None,
        provider_count=0,
        provider_omitted_count=0,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        permission_allowed=None,
        permission_reason=None,
        caller_active=caller_active,
        caller_declares_capability=caller_declares_capability,
        providers=(),
    )
```

- [ ] **Step 5: Export the app-service package**

Create `branespace/app/services/capability_admissions/__init__.py`:

```python
from branespace.app.services.capability_admissions.dtos import (
    CapabilityAdmissionInspectionResult,
    CapabilityAdmissionProviderResult,
)
from branespace.app.services.capability_admissions.queries import (
    inspect_capability_admission,
)

__all__ = [
    "CapabilityAdmissionInspectionResult",
    "CapabilityAdmissionProviderResult",
    "inspect_capability_admission",
]
```

- [ ] **Step 6: Run app-service tests and verify pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_admission_inspection
```

Expected: admission inspection tests pass.

- [ ] **Step 7: Run focused app-service lint**

Run:

```bash
.venv/bin/python -m ruff check branespace/app/services/capability_admissions tests/test_capability_admission_inspection.py
.venv/bin/python -m ruff format --check branespace/app/services/capability_admissions tests/test_capability_admission_inspection.py
```

Expected: both commands pass.

- [ ] **Step 8: Commit admission app service**

Run:

```bash
git add branespace/app/services/capability_admissions tests/test_capability_admission_inspection.py
git commit -m "Add capability admission inspection query"
```

---

### Task 3: CLI Admission Inspection

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add these test methods near the existing `permission-decisions` and `capability-routes` CLI tests in `tests/test_cli.py`:

```python
    def test_capability_admissions_inspect_reports_admitted_probe_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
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
                    "capability-admissions",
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
            self.assertIn("Capability admission: admitted", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn("route_state: selected", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_omitted_count: 0", stdout)

    def test_capability_admissions_inspect_reports_missing_database_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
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
            self.assertIn("Capability admission: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_admissions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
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

- [ ] **Step 2: Run CLI tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: fail because the `capability-admissions` parser does not exist.

- [ ] **Step 3: Add CLI imports**

Update imports in `branespace/app/cli/main.py`:

```python
from branespace.app.services.capability_admissions import (
    CapabilityAdmissionInspectionResult,
    inspect_capability_admission,
)
```

- [ ] **Step 4: Add parser and runner**

Add a parser group after `capability-routes` or immediately before it:

```python
    capability_admissions_parser = subcommands.add_parser(
        "capability-admissions",
        help="Inspect read-only capability request admission.",
    )
    capability_admission_subcommands = capability_admissions_parser.add_subparsers(
        dest="capability_admissions_command",
        required=True,
    )
    capability_admissions_inspect_parser = capability_admission_subcommands.add_parser(
        "inspect",
        help="Inspect whether a caller request would be admitted.",
    )
    add_home_argument(capability_admissions_inspect_parser)
    add_plugin_source_roots_argument(capability_admissions_inspect_parser)
    capability_admissions_inspect_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting the capability.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--capability-name",
        required=True,
        help="Capability name to inspect.",
    )
    capability_admissions_inspect_parser.add_argument(
        "--provider-id",
        default=None,
        help="Optional active provider id to inspect.",
    )
    capability_admissions_inspect_parser.set_defaults(
        func=run_capability_admissions_inspect
    )
```

Add the runner near `run_capability_routes_inspect`:

```python
def run_capability_admissions_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_admission(
            home=args.home,
            caller_plugin_id=args.caller_plugin_id,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_admission_inspection_result(result)
    return 0
```

- [ ] **Step 5: Add CLI output functions**

Add output helpers near the permission decision and capability route print functions:

```python
def print_capability_admission_inspection_result(
    result: CapabilityAdmissionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability admission: {result.admission_state}")
    if result.admission_available:
        print(f"reason: {result.admission_reason}")
    else:
        print(f"reason: {capability_admission_unavailable_reason(result)}")

    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"route_state: {result.route_state or 'none'}")
    print(f"route_reason: {result.route_reason or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_omitted_count: {result.provider_omitted_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  id: {provider.provider_id}")
            print(f"    plugin_id: {provider.provider_plugin_id}")
            print(f"    capability: {provider.capability_name}")
            print(f"    risk_class: {provider.risk_class}")
    else:
        print("providers: none")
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
    print(f"grant_read_error: {result.grant_read_error or 'none'}")
```

Add unavailable reason helper:

```python
def capability_admission_unavailable_reason(
    result: CapabilityAdmissionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.source_error_count > 0 or result.source_conflict_count > 0:
        return (
            "source discovery unavailable "
            f"(source_error_count={result.source_error_count}, "
            f"source_conflict_count={result.source_conflict_count})"
        )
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
    if result.grant_read_error is not None:
        return f"permission grants unavailable ({result.grant_read_error})"
    return "admission unavailable"
```

- [ ] **Step 6: Run CLI tests and verify pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: CLI tests pass.

- [ ] **Step 7: Run focused CLI lint**

Run:

```bash
.venv/bin/python -m ruff check branespace/app/cli/main.py tests/test_cli.py
.venv/bin/python -m ruff format --check branespace/app/cli/main.py tests/test_cli.py
```

Expected: both commands pass.

- [ ] **Step 8: Commit CLI admission inspection**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add capability admission inspection CLI"
```

---

### Task 4: Boundary Regression Tests

**Files:**
- Modify: `tests/test_architecture.py`
- Test: `tests/test_capability_admission_inspection.py`

- [ ] **Step 1: Add architecture guard**

Add an architecture test near the ADR-028 capability route guard:

```python
    def test_capability_admission_inspection_does_not_import_invocation_or_mutation_paths(
        self,
    ) -> None:
        admission_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "capability_admissions").rglob("*.py"))
        ) + (
            PACKAGE_ROOT / "kernel" / "services" / "permissions" / "broker.py",
        )
        forbidden_import_roots = (
            "branespace.kernel.domain.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.permissions.commands",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.plugins",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "LOCAL_CLI_COMMAND_ORIGIN",
            "CommandAdmission",
            "CommandPolicy",
            "CommandRequest",
            "CommandDecision",
            "CommandDescriptor",
            "append_event",
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin",
            "enable_plugin",
            "install_plugin",
            "disable_plugin",
            "grant_permission",
            "invoke_provider",
            "ProviderInvocation",
            "ProviderHandler",
        )
        offenders = []

        for path in admission_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run boundary tests and verify pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_capability_admission_inspection
```

Expected: tests pass.

- [ ] **Step 3: Run boundary lint**

Run:

```bash
.venv/bin/python -m ruff check tests/test_architecture.py tests/test_capability_admission_inspection.py
.venv/bin/python -m ruff format --check tests/test_architecture.py tests/test_capability_admission_inspection.py
```

Expected: both commands pass.

- [ ] **Step 4: Commit boundary tests**

Run:

```bash
git add tests/test_architecture.py tests/test_capability_admission_inspection.py
git commit -m "Harden capability admission inspection boundaries"
```

---

### Task 5: Full Verification

**Files:**
- Review all files changed by Tasks 1-4.

- [ ] **Step 1: Run full tests**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass.

- [ ] **Step 2: Run full Ruff check**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: all checks pass.

- [ ] **Step 3: Run full Ruff format check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

- [ ] **Step 4: Run diff hygiene**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 5: Inspect final branch state**

Run:

```bash
git status --short --branch
git log --oneline -12
```

Expected: worktree clean on the ADR-029 implementation branch, with commits for:

```text
Add selected provider permission admission
Add capability admission inspection query
Add capability admission inspection CLI
Harden capability admission inspection boundaries
```

Do not merge to `main` in this task. Ask for review or merge direction after verification passes.
