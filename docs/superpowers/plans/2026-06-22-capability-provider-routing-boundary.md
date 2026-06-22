# Capability Provider Routing Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add read-only capability provider route inspection without provider invocation, durable defaults, permission changes, HTTP routes, or lifecycle delivery.

**Architecture:** Add a small kernel routing policy over `ActiveCapabilityRegistry`, then compose it from a transport-neutral app-service query that uses existing runtime loading diagnostics. Expose the query through a CLI diagnostic only; HTTP remains unchanged.

**Tech Stack:** Python 3.14, dataclasses, `StrEnum`, unittest, existing plugin runtime loading services, existing CLI argparse patterns.

---

## File Structure

- Create `branespace/kernel/domain/capability_routing.py`
  - Owns route request, route state, route provider DTO, route decision, and validation error.
- Create `branespace/kernel/services/capabilities/routing.py`
  - Owns deterministic route selection policy over `ActiveCapabilityRegistry`.
- Modify `branespace/kernel/services/capabilities/__init__.py`
  - Exports route policy symbols if existing style calls for package-level imports.
- Create `branespace/app/services/capability_routes/dtos.py`
  - Owns transport-neutral route inspection DTOs.
- Create `branespace/app/services/capability_routes/queries.py`
  - Owns read-only app-service composition around runtime loading and kernel route policy.
- Create `branespace/app/services/capability_routes/__init__.py`
  - Exports the app-service query and DTOs.
- Modify `branespace/app/cli/main.py`
  - Adds `capability-routes inspect` and deterministic key/value output.
- Create `tests/test_capability_route_policy.py`
  - Kernel route policy tests.
- Create `tests/test_capability_route_inspection.py`
  - App-service dogfood and fixture tests.
- Modify `tests/test_cli.py`
  - CLI inspection tests.
- Modify `tests/test_architecture.py`
  - Static boundary guard that route inspection does not import grants, command policy, HTTP, or plugin implementations.

Do not modify HTTP surface files. Do not change provider probe or caller probe plugin manifests. Do not change `PermissionBroker` in this plan.

---

### Task 1: Kernel Route Policy

**Files:**
- Create: `branespace/kernel/domain/capability_routing.py`
- Create: `branespace/kernel/services/capabilities/routing.py`
- Modify: `branespace/kernel/services/capabilities/__init__.py`
- Test: `tests/test_capability_route_policy.py`

- [ ] **Step 1: Write failing kernel route policy tests**

Create `tests/test_capability_route_policy.py`:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.capability_routing import (
    CapabilityRouteRequest,
    CapabilityRouteState,
    CapabilityRouteValidationError,
)
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy


class CapabilityRoutePolicyTests(unittest.TestCase):
    def test_route_request_validates_capability_name_and_provider_id(self) -> None:
        invalid_requests = (
            {"capability_name": "", "provider_id": None},
            {"capability_name": " model.infer ", "provider_id": None},
            {"capability_name": "model.infer", "provider_id": ""},
            {"capability_name": "model.infer", "provider_id": " provider.default "},
        )

        for kwargs in invalid_requests:
            with self.subTest(kwargs=kwargs), self.assertRaises(
                CapabilityRouteValidationError
            ):
                CapabilityRouteRequest(**kwargs)

    def test_no_provider_returns_none(self) -> None:
        decision = route(active_plugins=[active_plugin("core.chat")]).decide(
            CapabilityRouteRequest(capability_name="model.infer")
        )

        self.assertIs(decision.state, CapabilityRouteState.NONE)
        self.assertEqual(decision.reason, "capability has no active providers.")
        self.assertEqual(decision.capability_name, "model.infer")
        self.assertIsNone(decision.requested_provider_id)
        self.assertEqual(decision.provider_count, 0)
        self.assertIsNone(decision.selected_provider)
        self.assertEqual(decision.providers, ())

    def test_single_provider_without_explicit_provider_id_is_selected(self) -> None:
        decision = route(
            active_plugins=[active_plugin("core.models")],
            providers=[
                active_provider(
                    "core.models.default",
                    provider_plugin_id="core.models",
                    capability_name="model.infer",
                    risk_class=RiskClass.MEDIUM,
                )
            ],
        ).decide(CapabilityRouteRequest(capability_name="model.infer"))

        self.assertIs(decision.state, CapabilityRouteState.SELECTED)
        self.assertEqual(decision.reason, "exactly one provider matched capability.")
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNotNone(decision.selected_provider)
        self.assertEqual(decision.selected_provider.provider_id, "core.models.default")
        self.assertEqual(decision.selected_provider.provider_plugin_id, "core.models")
        self.assertEqual(decision.selected_provider.capability_name, "model.infer")
        self.assertEqual(decision.selected_provider.risk_class, "medium")
        self.assertEqual(
            tuple(provider.provider_id for provider in decision.providers),
            ("core.models.default",),
        )

    def test_multiple_providers_without_explicit_provider_id_are_ambiguous(self) -> None:
        decision = route(
            active_plugins=[active_plugin("core.openai"), active_plugin("core.local")],
            providers=[
                active_provider(
                    "openai.default",
                    provider_plugin_id="core.openai",
                    capability_name="model.infer",
                ),
                active_provider(
                    "local.default",
                    provider_plugin_id="core.local",
                    capability_name="model.infer",
                ),
            ],
        ).decide(CapabilityRouteRequest(capability_name="model.infer"))

        self.assertIs(decision.state, CapabilityRouteState.AMBIGUOUS)
        self.assertEqual(decision.reason, "capability has multiple active providers.")
        self.assertEqual(decision.provider_count, 2)
        self.assertIsNone(decision.selected_provider)
        self.assertEqual(
            tuple(provider.provider_id for provider in decision.providers),
            ("local.default", "openai.default"),
        )

    def test_explicit_provider_id_selects_matching_provider(self) -> None:
        decision = route(
            active_plugins=[active_plugin("core.openai"), active_plugin("core.local")],
            providers=[
                active_provider(
                    "openai.default",
                    provider_plugin_id="core.openai",
                    capability_name="model.infer",
                ),
                active_provider(
                    "local.default",
                    provider_plugin_id="core.local",
                    capability_name="model.infer",
                ),
            ],
        ).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="openai.default",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.SELECTED)
        self.assertEqual(decision.reason, "explicit provider matched capability.")
        self.assertEqual(decision.requested_provider_id, "openai.default")
        self.assertEqual(decision.provider_count, 2)
        self.assertIsNotNone(decision.selected_provider)
        self.assertEqual(decision.selected_provider.provider_id, "openai.default")

    def test_unknown_explicit_provider_id_returns_invalid_provider(self) -> None:
        decision = route(
            active_plugins=[active_plugin("core.openai")],
            providers=[
                active_provider(
                    "openai.default",
                    provider_plugin_id="core.openai",
                    capability_name="model.infer",
                )
            ],
        ).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="missing.default",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.INVALID_PROVIDER)
        self.assertEqual(decision.reason, "requested provider is not active.")
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNone(decision.selected_provider)

    def test_provider_for_different_capability_returns_capability_mismatch(self) -> None:
        decision = route(
            active_plugins=[active_plugin("core.openai"), active_plugin("core.browser")],
            providers=[
                active_provider(
                    "openai.default",
                    provider_plugin_id="core.openai",
                    capability_name="model.infer",
                ),
                active_provider(
                    "browser.default",
                    provider_plugin_id="core.browser",
                    capability_name="browser.navigate",
                    risk_class=RiskClass.HIGH,
                ),
            ],
        ).decide(
            CapabilityRouteRequest(
                capability_name="model.infer",
                provider_id="browser.default",
            )
        )

        self.assertIs(decision.state, CapabilityRouteState.CAPABILITY_MISMATCH)
        self.assertEqual(
            decision.reason,
            "requested provider does not provide requested capability.",
        )
        self.assertEqual(decision.provider_count, 1)
        self.assertIsNone(decision.selected_provider)
        self.assertEqual(
            tuple(provider.provider_id for provider in decision.providers),
            ("openai.default",),
        )


def route(
    *,
    active_plugins: list[ActivePluginDescriptor],
    providers: list[ActiveCapabilityProviderDescriptor] | None = None,
) -> CapabilityRoutePolicy:
    return CapabilityRoutePolicy(
        ActiveCapabilityRegistry.from_descriptors(
            active_plugins=active_plugins,
            providers=providers or [],
        )
    )


def active_plugin(plugin_id: str) -> ActivePluginDescriptor:
    return ActivePluginDescriptor(plugin_id=plugin_id)


def active_provider(
    provider_id: str,
    *,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass = RiskClass.LOW,
) -> ActiveCapabilityProviderDescriptor:
    return ActiveCapabilityProviderDescriptor(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        capability_name=capability_name,
        risk_class=risk_class,
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing kernel route policy tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_route_policy
```

Expected: fail with `ModuleNotFoundError` for `branespace.kernel.domain.capability_routing` or `branespace.kernel.services.capabilities.routing`.

- [ ] **Step 3: Add kernel routing domain DTOs**

Create `branespace/kernel/domain/capability_routing.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class CapabilityRouteValidationError(ValueError):
    """Raised when a capability route request is malformed."""


class CapabilityRouteState(StrEnum):
    NONE = "none"
    SELECTED = "selected"
    AMBIGUOUS = "ambiguous"
    INVALID_PROVIDER = "invalid_provider"
    CAPABILITY_MISMATCH = "capability_mismatch"


@dataclass(frozen=True)
class CapabilityRouteRequest:
    capability_name: str
    provider_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "capability_name",
            require_non_empty("capability_name", self.capability_name),
        )
        if self.provider_id is not None:
            object.__setattr__(
                self,
                "provider_id",
                require_non_empty("provider_id", self.provider_id),
            )


@dataclass(frozen=True)
class CapabilityRouteProvider:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityRouteDecision:
    state: CapabilityRouteState
    reason: str
    capability_name: str
    requested_provider_id: str | None
    provider_count: int
    selected_provider: CapabilityRouteProvider | None
    providers: tuple[CapabilityRouteProvider, ...]


def require_non_empty(field_name: str, value: str) -> str:
    if not isinstance(value, str):
        raise CapabilityRouteValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise CapabilityRouteValidationError(f"{field_name} must not be empty or padded.")
    return value
```

- [ ] **Step 4: Add deterministic kernel route policy**

Create `branespace/kernel/services/capabilities/routing.py`:

```python
from __future__ import annotations

from branespace.kernel.domain.capability_routing import (
    CapabilityRouteDecision,
    CapabilityRouteProvider,
    CapabilityRouteRequest,
    CapabilityRouteState,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)


class CapabilityRoutePolicy:
    def __init__(self, active_capabilities: ActiveCapabilityRegistry) -> None:
        self._active_capabilities = active_capabilities

    def decide(self, request: CapabilityRouteRequest) -> CapabilityRouteDecision:
        matching_descriptors = self._active_capabilities.descriptors_for(
            request.capability_name
        )
        matching_providers = provider_results(matching_descriptors)

        if request.provider_id is not None:
            requested_descriptor = descriptor_by_provider_id(
                self._active_capabilities,
                request.provider_id,
            )
            if requested_descriptor is None:
                return CapabilityRouteDecision(
                    state=CapabilityRouteState.INVALID_PROVIDER,
                    reason="requested provider is not active.",
                    capability_name=request.capability_name,
                    requested_provider_id=request.provider_id,
                    provider_count=len(matching_descriptors),
                    selected_provider=None,
                    providers=matching_providers,
                )
            if requested_descriptor.capability_name != request.capability_name:
                return CapabilityRouteDecision(
                    state=CapabilityRouteState.CAPABILITY_MISMATCH,
                    reason="requested provider does not provide requested capability.",
                    capability_name=request.capability_name,
                    requested_provider_id=request.provider_id,
                    provider_count=len(matching_descriptors),
                    selected_provider=None,
                    providers=matching_providers,
                )
            selected = provider_result(requested_descriptor)
            return CapabilityRouteDecision(
                state=CapabilityRouteState.SELECTED,
                reason="explicit provider matched capability.",
                capability_name=request.capability_name,
                requested_provider_id=request.provider_id,
                provider_count=len(matching_descriptors),
                selected_provider=selected,
                providers=matching_providers,
            )

        if not matching_descriptors:
            return CapabilityRouteDecision(
                state=CapabilityRouteState.NONE,
                reason="capability has no active providers.",
                capability_name=request.capability_name,
                requested_provider_id=None,
                provider_count=0,
                selected_provider=None,
                providers=(),
            )
        if len(matching_descriptors) > 1:
            return CapabilityRouteDecision(
                state=CapabilityRouteState.AMBIGUOUS,
                reason="capability has multiple active providers.",
                capability_name=request.capability_name,
                requested_provider_id=None,
                provider_count=len(matching_descriptors),
                selected_provider=None,
                providers=matching_providers,
            )

        selected = provider_result(matching_descriptors[0])
        return CapabilityRouteDecision(
            state=CapabilityRouteState.SELECTED,
            reason="exactly one provider matched capability.",
            capability_name=request.capability_name,
            requested_provider_id=None,
            provider_count=1,
            selected_provider=selected,
            providers=(selected,),
        )


def descriptor_by_provider_id(
    active_capabilities: ActiveCapabilityRegistry,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor | None:
    for descriptor in active_capabilities.descriptors():
        if descriptor.provider_id == provider_id:
            return descriptor
    return None


def provider_results(
    descriptors: tuple[ActiveCapabilityProviderDescriptor, ...],
) -> tuple[CapabilityRouteProvider, ...]:
    return tuple(provider_result(descriptor) for descriptor in descriptors)


def provider_result(
    descriptor: ActiveCapabilityProviderDescriptor,
) -> CapabilityRouteProvider:
    return CapabilityRouteProvider(
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        capability_name=descriptor.capability_name,
        risk_class=descriptor.risk_class.value,
    )
```

- [ ] **Step 5: Export routing symbols**

Modify `branespace/kernel/services/capabilities/__init__.py` to include:

```python
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy

__all__ = [
    "CapabilityRoutePolicy",
]
```

If this file already exports other symbols, preserve them and append `CapabilityRoutePolicy`.

- [ ] **Step 6: Verify kernel route policy tests pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_route_policy
```

Expected: all tests in `tests.test_capability_route_policy` pass.

- [ ] **Step 7: Commit kernel route policy**

Run:

```bash
git add branespace/kernel/domain/capability_routing.py \
  branespace/kernel/services/capabilities/routing.py \
  branespace/kernel/services/capabilities/__init__.py \
  tests/test_capability_route_policy.py
git commit -m "Add capability route policy"
```

---

### Task 2: App-Service Route Inspection Query

**Files:**
- Create: `branespace/app/services/capability_routes/__init__.py`
- Create: `branespace/app/services/capability_routes/dtos.py`
- Create: `branespace/app/services/capability_routes/queries.py`
- Test: `tests/test_capability_route_inspection.py`

- [ ] **Step 1: Write failing app-service route inspection tests**

Create `tests/test_capability_route_inspection.py` with one test method for each required behavior:

- `test_invalid_capability_name_rejects_before_creating_home`
- `test_invalid_provider_id_rejects_before_creating_home`
- `test_missing_database_reports_unavailable_without_creating_database`
- `test_initialized_home_with_no_active_provider_returns_none`
- `test_provider_probe_active_returns_selected_route`
- `test_two_distinct_providers_return_ambiguous_without_explicit_provider`
- `test_explicit_provider_id_selects_matching_provider`
- `test_unknown_explicit_provider_id_returns_invalid_provider`
- `test_provider_id_for_different_capability_returns_capability_mismatch`
- `test_runtime_import_failure_reports_unavailable_without_route_decision`
- `test_route_inspection_appends_no_events_and_changes_no_lifecycle_state`
- `test_route_inspection_does_not_trigger_runtime_observations`

Reuse the helper structure from `tests/test_permission_decision_inspection.py`, but keep this as a separate test file.

Use these constants at the top of the test file:

```python
PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"

PROVIDER_PLUGIN_ID = "ai.branespace.system.provider_probe"
PROVIDER_ID = "ai.branespace.system.provider_probe.default"
CAPABILITY_NAME = "system.provider_probe.observe"

HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.high_provider"
SECOND_HIGH_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.second_high_provider"
BROWSER_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.browser_provider"
BROKEN_RUNTIME_PLUGIN_ID = "ai.branespace.fixture.broken_runtime"

HIGH_CAPABILITY_NAME = "fixture.high.observe"
BROWSER_CAPABILITY_NAME = "browser.navigate"
HIGH_PROVIDER_ID = "ai.branespace.fixture.high_provider.default"
SECOND_HIGH_PROVIDER_ID = "ai.branespace.fixture.second_high_provider.default"
BROWSER_PROVIDER_ID = "ai.branespace.fixture.browser_provider.default"

RUNTIME_PROBE_PLUGIN_ID = "ai.branespace.system.runtime_probe"
RUNTIME_OBSERVATION_EVENT_TYPE = "kernel.plugin.runtime.observation.recorded"
```

The provider probe selection test must include these exact assertions:

```python
result = inspect_capability_route(
    home=app_home,
    capability_name=CAPABILITY_NAME,
    plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
)

self.assertTrue(result.route_available)
self.assertEqual(result.route_state, "selected")
self.assertEqual(result.reason, "exactly one provider matched capability.")
self.assertEqual(result.provider_count, 1)
self.assertEqual(result.selected_provider_id, PROVIDER_ID)
self.assertEqual(result.selected_provider_plugin_id, PROVIDER_PLUGIN_ID)
self.assertEqual(result.selected_capability_name, CAPABILITY_NAME)
self.assertEqual(result.selected_risk_class, "low")
self.assertEqual([provider.provider_id for provider in result.providers], [PROVIDER_ID])
```

The multiple-provider ambiguity test must include these exact assertions:

```python
self.assertEqual(result.route_state, "ambiguous")
self.assertEqual(result.provider_count, 2)
self.assertIsNone(result.selected_provider_id)
self.assertEqual(
    [provider.provider_id for provider in result.providers],
    [HIGH_PROVIDER_ID, SECOND_HIGH_PROVIDER_ID],
)
```

The explicit disambiguation test must include these exact assertions:

```python
self.assertEqual(result.route_state, "selected")
self.assertEqual(result.reason, "explicit provider matched capability.")
self.assertEqual(result.requested_provider_id, SECOND_HIGH_PROVIDER_ID)
self.assertEqual(result.selected_provider_id, SECOND_HIGH_PROVIDER_ID)
```

The invalid provider and mismatch tests must include these exact assertions:

```python
self.assertEqual(result.route_state, "invalid_provider")
self.assertEqual(result.reason, "requested provider is not active.")

self.assertEqual(result.route_state, "capability_mismatch")
self.assertEqual(
    result.reason,
    "requested provider does not provide requested capability.",
)
```

Add these helper functions:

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
```

Write fixture helpers with `write_text(..., encoding="utf-8")` exactly like `tests/test_permission_decision_inspection.py`.

- [ ] **Step 2: Run failing app-service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_route_inspection
```

Expected: fail with `ModuleNotFoundError` for `branespace.app.services.capability_routes`.

- [ ] **Step 3: Add app-service DTOs**

Create `branespace/app/services/capability_routes/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CapabilityRouteProviderResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class CapabilityRouteInspectionResult:
    app_home: Path
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    capability_name: str
    requested_provider_id: str | None
    route_available: bool
    route_state: str | None
    reason: str | None
    provider_count: int
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    providers: tuple[CapabilityRouteProviderResult, ...]
```

- [ ] **Step 4: Add app-service route inspection query**

Create `branespace/app/services/capability_routes/queries.py`:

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
from branespace.kernel.domain.capability_routing import CapabilityRouteRequest
from branespace.kernel.services.capabilities.routing import CapabilityRoutePolicy

from .dtos import CapabilityRouteInspectionResult, CapabilityRouteProviderResult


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


def inspect_capability_route(
    *,
    home: Path | None,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityRouteInspectionResult:
    request = CapabilityRouteRequest(
        capability_name=capability_name,
        provider_id=provider_id,
    )
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return unavailable_result(
            app_home=app_home,
            request=request,
            database_error="database missing",
            runtime_lifecycle_error=None,
            runtime_activation_error=None,
            runtime_failures=RuntimeFailureDiagnostics.none(),
            source_error_count=0,
            source_conflict_count=0,
        )

    runtime_result = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=plugin_source_roots,
    )
    runtime_failures = runtime_failure_diagnostics(runtime_result.plugin_results)
    if (
        runtime_result.lifecycle_error is not None
        or runtime_result.activation_error is not None
        or runtime_failures.has_failures
    ):
        return unavailable_result(
            app_home=app_home,
            request=request,
            database_error=None,
            runtime_lifecycle_error=runtime_result.lifecycle_error,
            runtime_activation_error=runtime_result.activation_error,
            runtime_failures=runtime_failures,
            source_error_count=runtime_result.source_error_count,
            source_conflict_count=runtime_result.source_conflict_count,
        )

    decision = CapabilityRoutePolicy(runtime_result.active_capabilities).decide(request)
    selected = decision.selected_provider

    return CapabilityRouteInspectionResult(
        app_home=app_home,
        database_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            runtime_failures.failed_provider_validation_count
        ),
        source_error_count=runtime_result.source_error_count,
        source_conflict_count=runtime_result.source_conflict_count,
        capability_name=request.capability_name,
        requested_provider_id=request.provider_id,
        route_available=True,
        route_state=decision.state.value,
        reason=decision.reason,
        provider_count=decision.provider_count,
        selected_provider_id=None if selected is None else selected.provider_id,
        selected_provider_plugin_id=None if selected is None else selected.provider_plugin_id,
        selected_capability_name=None if selected is None else selected.capability_name,
        selected_risk_class=None if selected is None else selected.risk_class,
        providers=tuple(
            CapabilityRouteProviderResult(
                provider_id=provider.provider_id,
                provider_plugin_id=provider.provider_plugin_id,
                capability_name=provider.capability_name,
                risk_class=provider.risk_class,
            )
            for provider in decision.providers
        ),
    )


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


def unavailable_result(
    *,
    app_home: Path,
    request: CapabilityRouteRequest,
    database_error: str | None,
    runtime_lifecycle_error: str | None,
    runtime_activation_error: str | None,
    runtime_failures: RuntimeFailureDiagnostics,
    source_error_count: int,
    source_conflict_count: int,
) -> CapabilityRouteInspectionResult:
    return CapabilityRouteInspectionResult(
        app_home=app_home,
        database_error=database_error,
        runtime_lifecycle_error=runtime_lifecycle_error,
        runtime_activation_error=runtime_activation_error,
        runtime_failed_import_count=runtime_failures.failed_import_count,
        runtime_failed_entrypoint_count=runtime_failures.failed_entrypoint_count,
        runtime_failed_provider_validation_count=(
            runtime_failures.failed_provider_validation_count
        ),
        source_error_count=source_error_count,
        source_conflict_count=source_conflict_count,
        capability_name=request.capability_name,
        requested_provider_id=request.provider_id,
        route_available=False,
        route_state=None,
        reason=None,
        provider_count=0,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_capability_name=None,
        selected_risk_class=None,
        providers=(),
    )
```

- [ ] **Step 5: Export app-service query and DTOs**

Create `branespace/app/services/capability_routes/__init__.py`:

```python
from __future__ import annotations

from branespace.app.services.capability_routes.dtos import (
    CapabilityRouteInspectionResult,
    CapabilityRouteProviderResult,
)
from branespace.app.services.capability_routes.queries import inspect_capability_route

__all__ = [
    "CapabilityRouteInspectionResult",
    "CapabilityRouteProviderResult",
    "inspect_capability_route",
]
```

- [ ] **Step 6: Verify app-service tests pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_route_inspection
```

Expected: all route inspection tests pass.

- [ ] **Step 7: Commit app-service route inspection**

Run:

```bash
git add branespace/app/services/capability_routes tests/test_capability_route_inspection.py
git commit -m "Add capability route inspection query"
```

---

### Task 3: CLI Route Inspection

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

Append tests to `tests/test_cli.py` near the permission decision inspection tests:

```python
def test_capability_routes_inspect_reports_selected_probe_provider(self) -> None:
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

        code, stdout, stderr = self.run_cli(
            [
                "capability-routes",
                "inspect",
                "--home",
                str(app_home),
                "--capability-name",
                "system.provider_probe.observe",
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Capability route: selected", stdout)
        self.assertIn("reason: exactly one provider matched capability.", stdout)
        self.assertIn(
            "selected_provider_id: ai.branespace.system.provider_probe.default",
            stdout,
        )
        self.assertIn("selected_risk_class: low", stdout)


def test_capability_routes_inspect_reports_unavailable_missing_database(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        plugin_source_root = PROJECT_ROOT / "plugins"

        code, stdout, stderr = self.run_cli(
            [
                "capability-routes",
                "inspect",
                "--home",
                str(app_home),
                "--capability-name",
                "system.provider_probe.observe",
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Capability route: unavailable", stdout)
        self.assertIn("reason: database unavailable (database missing)", stdout)
        self.assertFalse(database_path(app_home).exists())


def test_capability_routes_inspect_rejects_invalid_input(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"

        code, stdout, stderr = self.run_cli(
            [
                "capability-routes",
                "inspect",
                "--home",
                str(app_home),
                "--capability-name",
                " padded ",
            ]
        )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("capability_name must not be empty or padded.", stderr)
        self.assertFalse(app_home.exists())
```

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: fail because `capability-routes` parser does not exist.

- [ ] **Step 3: Add CLI parser and imports**

Modify imports in `branespace/app/cli/main.py`:

```python
from branespace.app.services.capability_routes import (
    CapabilityRouteInspectionResult,
    inspect_capability_route,
)
```

Add parser setup in `build_parser()` after `permission-decisions`:

```python
capability_routes_parser = subcommands.add_parser(
    "capability-routes",
    help="Inspect read-only capability provider routes.",
)
capability_route_subcommands = capability_routes_parser.add_subparsers(
    dest="capability_routes_command",
    required=True,
)
capability_routes_inspect_parser = capability_route_subcommands.add_parser(
    "inspect",
    help="Inspect which active provider would satisfy a capability.",
)
add_home_argument(capability_routes_inspect_parser)
add_plugin_source_roots_argument(capability_routes_inspect_parser)
capability_routes_inspect_parser.add_argument(
    "--capability-name",
    required=True,
    help="Capability name to route.",
)
capability_routes_inspect_parser.add_argument(
    "--provider-id",
    default=None,
    help="Optional active provider id to select explicitly.",
)
capability_routes_inspect_parser.set_defaults(func=run_capability_routes_inspect)
```

- [ ] **Step 4: Add CLI command handler and output formatting**

Add to `branespace/app/cli/main.py`:

```python
def run_capability_routes_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_capability_route(
            home=args.home,
            capability_name=args.capability_name,
            provider_id=args.provider_id,
            plugin_source_roots=plugin_source_roots_from_args(args),
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_capability_route_inspection_result(result)
    return 0


def print_capability_route_inspection_result(
    result: CapabilityRouteInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.route_available:
        print("Capability route: unavailable")
        print(f"reason: {capability_route_unavailable_reason(result)}")
    else:
        print(f"Capability route: {result.route_state}")
        print(f"reason: {result.reason}")

    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"provider_count: {result.provider_count}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(
        "selected_provider_plugin_id: "
        f"{result.selected_provider_plugin_id or 'none'}"
    )
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    if result.providers:
        print("providers:")
        for provider in result.providers:
            print(f"  - {provider.provider_id}")
            print(f"    provider_plugin_id: {provider.provider_plugin_id}")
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


def capability_route_unavailable_reason(
    result: CapabilityRouteInspectionResult,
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
    return "route unavailable"
```

- [ ] **Step 5: Verify CLI tests pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli
```

Expected: all CLI tests pass.

- [ ] **Step 6: Commit CLI route inspection**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add capability route inspection CLI"
```

---

### Task 4: Boundary And Regression Tests

**Files:**
- Modify: `tests/test_capability_route_inspection.py`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add app-service boundary regression tests**

In `tests/test_capability_route_inspection.py`, add tests that prove:

```python
def test_route_inspection_appends_no_events_and_changes_no_lifecycle_state(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID)
        before_events = event_types(app_home)
        before_lifecycle = lifecycle_states(app_home)

        inspect_capability_route(
            home=app_home,
            capability_name=CAPABILITY_NAME,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        self.assertEqual(event_types(app_home), before_events)
        self.assertEqual(lifecycle_states(app_home), before_lifecycle)


def test_route_inspection_does_not_trigger_runtime_observations(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(Path(tmpdir))
        install_enable_activate_plugin(app_home, RUNTIME_PROBE_PLUGIN_ID)

        inspect_capability_route(
            home=app_home,
            capability_name=CAPABILITY_NAME,
            plugin_source_roots=(PLUGIN_SOURCE_ROOT,),
        )

        self.assertNotIn(RUNTIME_OBSERVATION_EVENT_TYPE, event_types(app_home))
```

Add a duplicate-provider-id runtime validation test:

```python
def test_duplicate_provider_ids_make_route_unavailable(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = initialized_home(root)
        plugin_source_root = root / "plugins"
        write_provider_fixture(plugin_source_root, HIGH_PROVIDER_PLUGIN_ID, HIGH_PROVIDER_ID)
        write_provider_fixture(
            plugin_source_root,
            SECOND_HIGH_PROVIDER_PLUGIN_ID,
            HIGH_PROVIDER_ID,
        )
        install_enable_activate_plugin(app_home, HIGH_PROVIDER_PLUGIN_ID, plugin_source_root)
        install_enable_activate_plugin(
            app_home,
            SECOND_HIGH_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )

        result = inspect_capability_route(
            home=app_home,
            capability_name=HIGH_CAPABILITY_NAME,
            plugin_source_roots=(plugin_source_root,),
        )

        self.assertFalse(result.route_available)
        self.assertIsNone(result.route_state)
        self.assertEqual(result.runtime_failed_provider_validation_count, 2)
        self.assertEqual(result.provider_count, 0)
        self.assertEqual(result.providers, ())
```

Add a static or monkeypatch-backed test proving route inspection does not read grants. The simplest static guard is in `tests/test_architecture.py` in the next step.

- [ ] **Step 2: Add architecture guard for route inspection boundaries**

Add to `tests/test_architecture.py`:

```python
def test_capability_route_inspection_does_not_import_mutation_or_permission_paths(
    self,
) -> None:
    route_paths = (
        PACKAGE_ROOT / "app" / "services" / "capability_routes" / "__init__.py",
        PACKAGE_ROOT / "app" / "services" / "capability_routes" / "dtos.py",
        PACKAGE_ROOT / "app" / "services" / "capability_routes" / "queries.py",
        PACKAGE_ROOT / "kernel" / "domain" / "capability_routing.py",
        PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "routing.py",
    )
    forbidden_symbols = (
        "PermissionBroker",
        "PermissionGrant",
        "read_permission_grants",
        "grant_permission",
        "LOCAL_CLI_COMMAND_ORIGIN",
        "CommandAdmission",
        "append_event",
        "SQLiteEventStore",
        "SQLitePermissionGrantStore",
        "surfaces.http",
        "plugins.",
    )
    offenders = []

    for path in route_paths:
        offenders.extend(text_symbol_references(path, forbidden_symbols))

    self.assertEqual(offenders, [])
```

- [ ] **Step 3: Run targeted regression tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_route_inspection \
  tests.test_architecture
```

Expected: all targeted tests pass.

- [ ] **Step 4: Commit boundary regression tests**

Run:

```bash
git add tests/test_capability_route_inspection.py tests/test_architecture.py
git commit -m "Harden capability route inspection boundaries"
```

---

### Task 5: Full Verification And Final Review

**Files:**
- No planned source edits unless verification exposes a bug.

- [ ] **Step 1: Run full unit suite**

Run:

```bash
.venv/bin/python -m unittest
```

Expected: all tests pass. The expected count will be greater than the current 507 tests.

- [ ] **Step 2: Run ruff check**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected:

```text
All checks passed!
```

- [ ] **Step 3: Run ruff format check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected:

```text
<N> files already formatted
```

- [ ] **Step 4: Run whitespace diff check**

Run:

```bash
git diff --check
```

Expected: no output and exit code 0.

- [ ] **Step 5: Inspect final branch state**

Run:

```bash
git status --short --branch
git log --oneline -8
```

Expected:

- branch is `codex/capability-provider-routing-boundary-design`;
- worktree is clean;
- latest commits correspond to the ADR-028 implementation tasks.

- [ ] **Step 6: Prepare final implementation summary**

Report:

- route states implemented;
- CLI command added;
- explicit provider id disambiguation behavior;
- verification commands and results;
- confirmation that HTTP, permission broker, permission grants, provider invocation, lifecycle delivery, and marketplace/sandbox work were not added.
