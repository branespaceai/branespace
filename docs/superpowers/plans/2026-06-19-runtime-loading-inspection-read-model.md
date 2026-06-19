# Runtime Loading Inspection Read Model Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a transport-neutral app-service read model for inspecting explicit runtime loading diagnostics and active provider descriptors.

**Architecture:** Keep ADR-017 Option B narrow. Do not add a generic contribution-facet framework. The only implemented runtime contribution remains active capability provider descriptors from ADR-016. The new read model derives counts and provider rows from `PluginRuntimeLoadingResult` and `ActiveCapabilityRegistry` without durable runtime-loaded state, provider routing, invocation, HTTP endpoints, lifecycle hooks, event consumers, surface contributors, or background workers.

**Tech Stack:** Python 3.14, dataclasses, existing app-service DTO pattern, unittest, ruff.

---

## File Structure

- Modify `branespace/kernel/services/capabilities/registry.py`: add a read-only `descriptors()` method that returns all active provider descriptors sorted deterministically. This is a registry inspection API, not routing.
- Modify `branespace/app/services/plugin_runtime/dtos.py`: add `ActiveProviderInspectionResult` and `PluginRuntimeInspectionResult` DTOs.
- Modify `branespace/app/services/plugin_runtime/commands.py`: add pure mapping from `PluginRuntimeLoadingResult` to `PluginRuntimeInspectionResult`, plus an explicit `inspect_plugin_runtime_loading()` app-service helper that invokes the existing loader and maps the result.
- Modify `branespace/app/services/plugin_runtime/__init__.py`: export the inspection DTOs and helpers.
- Modify `tests/test_capability_registry.py`: cover deterministic registry-wide descriptor inspection.
- Modify `tests/test_plugin_runtime_loading.py`: cover the pure inspection mapper and explicit load-and-inspect helper.

This plan intentionally does not touch `branespace/surfaces/http`, `branespace/app/server`, migrations, plugin manifests, plugin lifecycle state, runtime hooks, or frontend/shell code.

---

### Task 1: Registry-Wide Active Provider Descriptor Inspection

**Files:**
- Modify: `tests/test_capability_registry.py`
- Modify: `branespace/kernel/services/capabilities/registry.py`

- [ ] **Step 1: Write the failing registry inspection test**

Add this test inside `ActiveCapabilityRegistryTests`, immediately after `test_descriptors_for_returns_provider_descriptors_sorted_by_provider_id`:

```python
    def test_descriptors_returns_all_provider_descriptors_sorted_deterministically(self) -> None:
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=[
                active_plugin("core.models.openai"),
                active_plugin("core.embeddings.local"),
                active_plugin("core.browser"),
            ],
            providers=[
                active_provider(
                    "openai.chat.strong",
                    provider_plugin_id="core.models.openai",
                    capability_name="model.chat.infer",
                    risk_class=RiskClass.MEDIUM,
                ),
                active_provider(
                    "browser.default",
                    provider_plugin_id="core.browser",
                    capability_name="browser.navigate",
                    risk_class=RiskClass.HIGH,
                ),
                active_provider(
                    "local.embedding",
                    provider_plugin_id="core.embeddings.local",
                    capability_name="embedding.create",
                ),
            ],
        )

        descriptors = registry.descriptors()

        self.assertEqual(
            [
                (
                    descriptor.capability_name,
                    descriptor.provider_id,
                    descriptor.provider_plugin_id,
                    descriptor.risk_class.value,
                )
                for descriptor in descriptors
            ],
            [
                (
                    "browser.navigate",
                    "browser.default",
                    "core.browser",
                    "high",
                ),
                (
                    "embedding.create",
                    "local.embedding",
                    "core.embeddings.local",
                    "low",
                ),
                (
                    "model.chat.infer",
                    "openai.chat.strong",
                    "core.models.openai",
                    "medium",
                ),
            ],
        )
```

- [ ] **Step 2: Run the focused test and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_registry.ActiveCapabilityRegistryTests.test_descriptors_returns_all_provider_descriptors_sorted_deterministically
```

Expected: `AttributeError: 'ActiveCapabilityRegistry' object has no attribute 'descriptors'`.

- [ ] **Step 3: Implement the registry inspection method**

In `branespace/kernel/services/capabilities/registry.py`, add this method to `ActiveCapabilityRegistry` after `descriptors_for` and before `descriptor_for`:

```python
    def descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(
            sorted(
                (
                    descriptor
                    for descriptors in self._descriptors_by_capability.values()
                    for descriptor in descriptors
                ),
                key=lambda descriptor: (
                    descriptor.capability_name,
                    descriptor.provider_id,
                    descriptor.provider_plugin_id,
                ),
            )
        )
```

- [ ] **Step 4: Run focused registry tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_registry
```

Expected: all `tests.test_capability_registry` tests pass.

- [ ] **Step 5: Commit Task 1**

Run:

```bash
git add branespace/kernel/services/capabilities/registry.py tests/test_capability_registry.py
git commit -m "Expose active provider descriptors for inspection"
```

---

### Task 2: Runtime Loading Inspection DTOs And Pure Mapper

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`

- [ ] **Step 1: Write the failing pure mapper test**

Add this test inside `PluginRuntimeLoadingTests`, immediately after `test_runtime_loading_result_defaults_to_empty_registry`:

```python
    def test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadResult,
            PluginRuntimeLoadingResult,
            PluginRuntimeLoadState,
            runtime_inspection_from_loading_result,
        )
        from branespace.kernel.services.capabilities.registry import (
            ActiveCapabilityProviderDescriptor,
            ActiveCapabilityRegistry,
            ActivePluginDescriptor,
        )

        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(
                ActivePluginDescriptor(plugin_id="ai.branespace.fixture.models"),
                ActivePluginDescriptor(plugin_id="ai.branespace.fixture.browser"),
            ),
            providers=(
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.browser.default",
                    provider_plugin_id="ai.branespace.fixture.browser",
                    capability_name="browser.navigate",
                    risk_class="high",
                ),
                ActiveCapabilityProviderDescriptor(
                    provider_id="fixture.chat.default",
                    provider_plugin_id="ai.branespace.fixture.models",
                    capability_name="model.chat.infer",
                    risk_class="medium",
                ),
            ),
        )
        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.models",
                    state=PluginRuntimeLoadState.LOADED,
                    detail="runtime loaded",
                    provider_ids=("fixture.chat.default",),
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.source_only",
                    state=PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    detail="plugin is not currently activated",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.web_only",
                    state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                    detail="activated plugin has no python runtime entrypoint",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.import_error",
                    state=PluginRuntimeLoadState.FAILED_IMPORT,
                    detail="import failed",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.entrypoint_error",
                    state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                    detail="entrypoint failed",
                ),
                PluginRuntimeLoadResult(
                    plugin_id="ai.branespace.fixture.validation_error",
                    state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                    detail="provider invalid",
                ),
            ),
            active_capabilities=active_capabilities,
            source_error_count=1,
            source_conflict_count=2,
            lifecycle_error="lifecycle unavailable",
            activation_error="activation unavailable",
        )

        inspection = runtime_inspection_from_loading_result(
            loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        self.assertEqual(inspection.source_roots, (Path("/fixture/plugins"),))
        self.assertEqual(inspection.source_error_count, 1)
        self.assertEqual(inspection.source_conflict_count, 2)
        self.assertEqual(inspection.lifecycle_error, "lifecycle unavailable")
        self.assertEqual(inspection.activation_error, "activation unavailable")
        self.assertEqual(inspection.plugin_results, loading_result.plugin_results)
        self.assertEqual(inspection.loaded_plugin_count, 1)
        self.assertEqual(inspection.skipped_not_activated_count, 1)
        self.assertEqual(inspection.skipped_no_runtime_entrypoint_count, 1)
        self.assertEqual(inspection.failed_import_count, 1)
        self.assertEqual(inspection.failed_entrypoint_count, 1)
        self.assertEqual(inspection.failed_provider_validation_count, 1)
        self.assertEqual(inspection.active_provider_count, 2)
        self.assertEqual(
            [
                (
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    provider.risk_class,
                )
                for provider in inspection.active_providers
            ],
            [
                (
                    "fixture.browser.default",
                    "ai.branespace.fixture.browser",
                    "browser.navigate",
                    "high",
                ),
                (
                    "fixture.chat.default",
                    "ai.branespace.fixture.models",
                    "model.chat.infer",
                    "medium",
                ),
            ],
        )
```

- [ ] **Step 2: Run the focused test and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers
```

Expected: import failure for `runtime_inspection_from_loading_result`.

- [ ] **Step 3: Add inspection DTOs**

In `branespace/app/services/plugin_runtime/dtos.py`, add these dataclasses after `PluginRuntimeLoadResult`:

```python

@dataclass(frozen=True)
class ActiveProviderInspectionResult:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    risk_class: str


@dataclass(frozen=True)
class PluginRuntimeInspectionResult:
    source_roots: tuple[Path, ...]
    source_error_count: int
    source_conflict_count: int
    lifecycle_error: str | None
    activation_error: str | None
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    loaded_plugin_count: int
    skipped_not_activated_count: int
    skipped_no_runtime_entrypoint_count: int
    failed_import_count: int
    failed_entrypoint_count: int
    failed_provider_validation_count: int
    active_provider_count: int
    active_providers: tuple[ActiveProviderInspectionResult, ...]
```

Also add this import at the top of `dtos.py`:

```python
from pathlib import Path
```

- [ ] **Step 4: Add the pure mapper**

In `branespace/app/services/plugin_runtime/commands.py`, extend the DTO imports:

```python
from .dtos import (
    ActiveProviderInspectionResult,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)
```

Then add these functions immediately after `PluginRuntimeLoadingResult.empty`:

```python

def runtime_inspection_from_loading_result(
    result: PluginRuntimeLoadingResult,
    *,
    source_roots: Iterable[Path],
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(source_roots)
    return PluginRuntimeInspectionResult(
        source_roots=source_roots,
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        lifecycle_error=result.lifecycle_error,
        activation_error=result.activation_error,
        plugin_results=result.plugin_results,
        loaded_plugin_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.LOADED,
        ),
        skipped_not_activated_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
        ),
        skipped_no_runtime_entrypoint_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        ),
        failed_import_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.FAILED_IMPORT,
        ),
        failed_entrypoint_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.FAILED_ENTRYPOINT,
        ),
        failed_provider_validation_count=count_plugin_results(
            result.plugin_results,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        ),
        active_provider_count=len(result.active_capabilities.descriptors()),
        active_providers=tuple(
            active_provider_inspection_result(descriptor)
            for descriptor in result.active_capabilities.descriptors()
        ),
    )


def count_plugin_results(
    plugin_results: Iterable[PluginRuntimeLoadResult],
    state: PluginRuntimeLoadState,
) -> int:
    return sum(1 for result in plugin_results if result.state is state)


def active_provider_inspection_result(
    descriptor: ActiveCapabilityProviderDescriptor,
) -> ActiveProviderInspectionResult:
    return ActiveProviderInspectionResult(
        provider_id=descriptor.provider_id,
        provider_plugin_id=descriptor.provider_plugin_id,
        capability_name=descriptor.capability_name,
        risk_class=descriptor.risk_class.value,
    )
```

- [ ] **Step 5: Export the pure mapper and DTOs**

Modify `branespace/app/services/plugin_runtime/__init__.py`:

```python
from branespace.app.services.plugin_runtime.commands import (
    PluginRuntimeLoadingResult,
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
    runtime_inspection_from_loading_result,
)
from branespace.app.services.plugin_runtime.dtos import (
    ActiveProviderInspectionResult,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)

__all__ = [
    "ActiveProviderInspectionResult",
    "PluginRuntimeInspectionResult",
    "PluginRuntimeLoadingResult",
    "PluginRuntimeLoadResult",
    "PluginRuntimeLoadState",
    "RuntimeRegistrationContext",
    "load_plugin_runtime_providers",
    "runtime_inspection_from_loading_result",
]
```

- [ ] **Step 6: Run focused runtime loading tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers
```

Expected: the focused test passes.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Add plugin runtime loading inspection DTOs"
```

---

### Task 3: Explicit Load-And-Inspect App-Service Helper

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [ ] **Step 1: Write the failing load-and-inspect test**

Add this test inside `PluginRuntimeLoadingTests`, near the other successful runtime loading tests:

```python
    def test_inspect_plugin_runtime_loading_loads_and_reports_active_providers(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            inspect_plugin_runtime_loading,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            runtime_source = "\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='medium',",
                    "    )",
                    "",
                ]
            )
            write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
                risk_class="medium",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            inspection = inspect_plugin_runtime_loading(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(inspection.source_roots, (plugin_root,))
        self.assertEqual(inspection.source_error_count, 0)
        self.assertEqual(inspection.source_conflict_count, 0)
        self.assertIsNone(inspection.lifecycle_error)
        self.assertIsNone(inspection.activation_error)
        self.assertEqual(inspection.loaded_plugin_count, 1)
        self.assertEqual(inspection.skipped_not_activated_count, 1)
        self.assertEqual(inspection.active_provider_count, 1)
        self.assertEqual(
            [(result.plugin_id, result.state) for result in inspection.plugin_results],
            [
                (
                    "ai.branespace.fixture.activated",
                    PluginRuntimeLoadState.LOADED,
                ),
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                ),
            ],
        )
        self.assertEqual(
            [
                (
                    provider.provider_id,
                    provider.provider_plugin_id,
                    provider.capability_name,
                    provider.risk_class,
                )
                for provider in inspection.active_providers
            ],
            [
                (
                    "fixture.chat.default",
                    "ai.branespace.fixture.activated",
                    "model.chat.infer",
                    "medium",
                )
            ],
        )
```

- [ ] **Step 2: Run the focused test and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_inspect_plugin_runtime_loading_loads_and_reports_active_providers
```

Expected: import failure for `inspect_plugin_runtime_loading`.

- [ ] **Step 3: Implement the explicit inspection helper**

In `branespace/app/services/plugin_runtime/commands.py`, add this function immediately before `load_plugin_runtime_providers`:

```python

def inspect_plugin_runtime_loading(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> PluginRuntimeInspectionResult:
    source_roots = tuple(plugin_source_roots)
    return runtime_inspection_from_loading_result(
        load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
    )
```

- [ ] **Step 4: Export the helper**

Modify `branespace/app/services/plugin_runtime/__init__.py`:

```python
from branespace.app.services.plugin_runtime.commands import (
    PluginRuntimeLoadingResult,
    RuntimeRegistrationContext,
    inspect_plugin_runtime_loading,
    load_plugin_runtime_providers,
    runtime_inspection_from_loading_result,
)
from branespace.app.services.plugin_runtime.dtos import (
    ActiveProviderInspectionResult,
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)

__all__ = [
    "ActiveProviderInspectionResult",
    "PluginRuntimeInspectionResult",
    "PluginRuntimeLoadingResult",
    "PluginRuntimeLoadResult",
    "PluginRuntimeLoadState",
    "RuntimeRegistrationContext",
    "inspect_plugin_runtime_loading",
    "load_plugin_runtime_providers",
    "runtime_inspection_from_loading_result",
]
```

- [ ] **Step 5: Run focused runtime loading tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: all plugin runtime loading tests pass.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Expose plugin runtime loading inspection"
```

---

### Task 4: Boundary And Full Verification

**Files:**
- No planned file changes.

- [ ] **Step 1: Run architecture guardrails**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: architecture tests pass. In particular, there are still no imports of `branespace.app.services.plugin_runtime` from `kernel`, `data_layer`, or `surfaces`, and runtime import mechanics remain confined to `branespace/app/services/plugin_runtime`.

- [ ] **Step 2: Run focused app-service suites**

Run:

```bash
.venv/bin/python -m unittest tests.test_capability_registry tests.test_plugin_runtime_loading tests.test_permission_broker
```

Expected: all focused tests pass.

- [ ] **Step 3: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

- all unittest tests pass;
- ruff check reports `All checks passed!`;
- ruff format reports all files already formatted;
- `git diff --check` prints no output.

- [ ] **Step 4: Commit only if verification required file changes**

If verification required no file changes, do not create an empty commit.

---

## Self-Review

- ADR-017 Option B is respected without creating a generic contribution-facet framework. The code planned here only inspects active provider descriptors, the one implemented runtime contribution kind from ADR-016.
- No HTTP endpoint is added. Future HTTP inspection can consume this app-service read model later through the existing app/server and `surfaces/http` projection pattern.
- No durable `runtime_loaded` state, provider table, runtime attempt event, materialized projection, lifecycle JSON cache, or migration is added.
- Runtime loading remains explicit. Status, source discovery, activation preflight, activation, and activated-contract queries still do not import runtime modules or populate active providers.
- No provider routing, invocation, permission prompt, permission grant mutation, settings validation, lifecycle hook, event consumer, projection runner, stream handler, surface contributor, background worker, frontend, or shell behavior is added.
