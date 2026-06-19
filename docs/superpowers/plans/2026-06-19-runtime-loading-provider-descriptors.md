# Runtime Loading Provider Descriptors Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first runtime-loading boundary that imports activated local plugin runtime fixtures, stages provider descriptors, validates them against activated contracts, and publishes an in-memory `ActiveCapabilityRegistry`.

**Architecture:** Runtime imports live only in `branespace.app.services.plugin_runtime`. The kernel continues to own active provider descriptor primitives and registry rules, while activated contracts remain the authority input. The first implementation is process-local and diagnostic-only: no routing, invocation, durable runtime-loaded state, provider tables, HTTP mutation, settings validation, projection runners, streams, real model/provider plugins, or sandboxing.

**Tech Stack:** Python 3.14, dataclasses, StrEnum, importlib in app services only, unittest, existing SQLite test fixtures.

---

## File Structure

- Modify `docs/adr/ADR-016-runtime-loading-produces-active-provider-descriptors.md`: mark the reviewed ADR accepted.
- Create `branespace/app/services/plugin_runtime/__init__.py`: export the transport-neutral runtime loading API.
- Create `branespace/app/services/plugin_runtime/dtos.py`: pure runtime loading DTOs and state enum with no `branespace.*` imports.
- Create `branespace/app/services/plugin_runtime/commands.py`: process-local runtime loading result dataclass, narrow provider registration context, activated plugin candidate collection, app-layer import mechanics, descriptor staging, activated-contract validation, and in-memory registry publication.
- Create `tests/test_plugin_runtime_loading.py`: runtime-loading behavior tests with temporary source plugins and runtime modules.
- Modify `tests/test_architecture.py`: guard that kernel/data/surfaces/source/activation/activated-contract paths do not import runtime loading or plugin runtime modules.

---

### Task 1: Accept ADR-016

**Files:**
- Modify: `docs/adr/ADR-016-runtime-loading-produces-active-provider-descriptors.md`

- [ ] **Step 1: Confirm ADR status is accepted**

Verify the status block reads:

```markdown
## Status

Accepted
```

- [ ] **Step 2: Run focused doc checks**

Run:

```bash
.venv/bin/python -m unittest tests.test_project_metadata
git diff --check
```

Expected:

- metadata tests pass;
- `git diff --check` prints no output.

- [ ] **Step 3: Commit Task 1**

Run:

```bash
git add docs/adr/ADR-016-runtime-loading-produces-active-provider-descriptors.md
git commit -m "Accept runtime loading provider descriptor boundary"
```

---

### Task 2: Runtime Loading DTOs And Registration Context

**Files:**
- Create: `branespace/app/services/plugin_runtime/__init__.py`
- Create: `branespace/app/services/plugin_runtime/dtos.py`
- Create: `branespace/app/services/plugin_runtime/commands.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write failing DTO and context tests**

Create `tests/test_plugin_runtime_loading.py` with these initial tests:

```python
from __future__ import annotations

import unittest

from branespace.kernel.domain.permissions import RiskClass


class PluginRuntimeLoadingTests(unittest.TestCase):
    def test_registration_context_collects_provider_descriptors_for_one_plugin(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        context.provide_capability(
            provider_id="openai.gpt_4o.chat",
            capability_name="model.chat.infer",
            risk_class="medium",
        )

        self.assertEqual(len(context.provider_descriptors), 1)
        descriptor = context.provider_descriptors[0]
        self.assertEqual(descriptor.provider_id, "openai.gpt_4o.chat")
        self.assertEqual(descriptor.provider_plugin_id, "ai.branespace.models.openai")
        self.assertEqual(descriptor.capability_name, "model.chat.infer")
        self.assertIs(descriptor.risk_class, RiskClass.MEDIUM)

    def test_registration_context_does_not_allow_plugin_id_override(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(TypeError):
            context.provide_capability(
                provider_id="openai.embeddings.default",
                provider_plugin_id="other.plugin",
                capability_name="embedding.create",
                risk_class=RiskClass.LOW,
            )

        context.provide_capability(
            provider_id="openai.embeddings.default",
            capability_name="embedding.create",
            risk_class=RiskClass.LOW,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )

    def test_runtime_loading_result_defaults_to_empty_registry(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult

        result = PluginRuntimeLoadingResult.empty()

        self.assertEqual(result.plugin_results, ())
        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())

    def test_registration_context_plugin_id_is_immutable(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.models.openai")

        with self.assertRaises(AttributeError):
            context.plugin_id = "other.plugin"

        context.provide_capability(
            provider_id="openai.responses.default",
            capability_name="model.responses.create",
            risk_class=RiskClass.MEDIUM,
        )

        self.assertEqual(
            context.provider_descriptors[0].provider_plugin_id,
            "ai.branespace.models.openai",
        )
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: import failure because `branespace.app.services.plugin_runtime` does not exist.

- [ ] **Step 3: Implement pure DTOs**

Create `branespace/app/services/plugin_runtime/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class PluginRuntimeLoadState(StrEnum):
    LOADED = "loaded"
    SKIPPED_NOT_ACTIVATED = "skipped_not_activated"
    SKIPPED_NO_RUNTIME_ENTRYPOINT = "skipped_no_runtime_entrypoint"
    FAILED_IMPORT = "failed_import"
    FAILED_ENTRYPOINT = "failed_entrypoint"
    FAILED_PROVIDER_VALIDATION = "failed_provider_validation"


@dataclass(frozen=True)
class PluginRuntimeLoadResult:
    plugin_id: str
    state: PluginRuntimeLoadState
    detail: str
    provider_ids: tuple[str, ...] = ()
```

- [ ] **Step 4: Implement command-layer runtime loading result and registration context**

Create `branespace/app/services/plugin_runtime/commands.py`:

```python
from __future__ import annotations

from dataclasses import dataclass, field

from branespace.app.services.plugin_runtime.dtos import PluginRuntimeLoadResult
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)


@dataclass(frozen=True)
class RuntimeRegistrationContext:
    plugin_id: str
    _provider_descriptors: list[ActiveCapabilityProviderDescriptor] = field(
        default_factory=list,
        init=False,
    )

    @property
    def provider_descriptors(self) -> tuple[ActiveCapabilityProviderDescriptor, ...]:
        return tuple(self._provider_descriptors)

    def provide_capability(
        self,
        *,
        provider_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
    ) -> None:
        self._provider_descriptors.append(
            ActiveCapabilityProviderDescriptor(
                provider_id=provider_id,
                provider_plugin_id=self.plugin_id,
                capability_name=capability_name,
                risk_class=risk_class,
            )
        )


@dataclass(frozen=True)
class PluginRuntimeLoadingResult:
    plugin_results: tuple[PluginRuntimeLoadResult, ...]
    active_capabilities: ActiveCapabilityRegistry
    source_error_count: int = 0
    source_conflict_count: int = 0
    lifecycle_error: str | None = None
    activation_error: str | None = None

    @classmethod
    def empty(cls) -> PluginRuntimeLoadingResult:
        return cls(plugin_results=(), active_capabilities=ActiveCapabilityRegistry())
```

- [ ] **Step 5: Implement package exports**

Create `branespace/app/services/plugin_runtime/__init__.py`:

```python
from branespace.app.services.plugin_runtime.commands import (
    PluginRuntimeLoadingResult,
    RuntimeRegistrationContext,
)
from branespace.app.services.plugin_runtime.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)

__all__ = [
    "PluginRuntimeLoadingResult",
    "PluginRuntimeLoadResult",
    "PluginRuntimeLoadState",
    "RuntimeRegistrationContext",
]
```

- [ ] **Step 6: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: 4 tests pass.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Add plugin runtime loading descriptors"
```

---

### Task 3: Activated Runtime Candidate Collection Without Imports

**Files:**
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Add failing tests for inert candidate selection**

Append these tests and helpers to `tests/test_plugin_runtime_loading.py`. Reuse helpers from this task in later tasks.

```python
import tempfile
from contextlib import closing
from json import dumps, loads
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
    PluginManifest,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
```

Add these test methods inside `PluginRuntimeLoadingTests`:

```python
    def test_runtime_loading_skips_source_plugin_that_is_not_activated(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            initialize_database(app_home)
            write_runtime_module(
                plugin_root / "source-only",
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            write_manifest(
                plugin_root / "source-only" / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(
            [(item.plugin_id, item.state) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                )
            ],
        )

    def test_runtime_loading_reports_database_diagnostics_without_importing(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_root = root / "plugins"
            write_runtime_module(
                plugin_root / "source",
                "missing_db_runtime",
                "raise AssertionError('runtime imported without database')\n",
            )
            write_manifest(
                plugin_root / "source" / "plugin.json",
                plugin_id="ai.branespace.fixture.source",
                entrypoint="missing_db_runtime:register",
                provides=("model.chat.infer",),
            )

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertFalse(app_home.exists())
        self.assertEqual(result.lifecycle_error, "database missing")
        self.assertEqual(result.activation_error, "database missing")
        self.assertEqual(
            [(item.plugin_id, item.state) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.source",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                )
            ],
        )
```

Add these helper functions at module level:

```python
def write_runtime_module(plugin_dir: Path, module_name: str, source: str) -> Path:
    plugin_dir.mkdir(parents=True, exist_ok=True)
    module_path = plugin_dir / f"{module_name}.py"
    module_path.write_text(source, encoding="utf-8")
    return module_path


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": plugin_id,
                "version": "0.1.0",
                "type": "feature",
                "entrypoints": {"python": entrypoint},
                "capabilities": {
                    "provides": [
                        {"name": capability_name, "risk_class": risk_class}
                        for capability_name in provides
                    ],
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
    return path


def load_manifest(path: Path) -> PluginManifest:
    return PluginManifest.from_mapping(loads(path.read_text(encoding="utf-8")))


def install_enabled(lifecycle: SQLitePluginLifecycleStore, manifest_path: Path) -> None:
    manifest = load_manifest(manifest_path)
    lifecycle.install(
        plugin_id=manifest.id,
        name=manifest.name,
        version=manifest.version,
        source_root=str(manifest_path.parent.parent),
        manifest_path=str(manifest_path),
    )
    lifecycle.update_state(plugin_id=manifest.id, state=PluginLifecycleState.ENABLED)


def append_activation_success(
    events: SQLiteEventStore,
    manifest_path: Path,
    manifest: PluginManifest,
) -> None:
    events.append(
        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
        actor_id=None,
        source=PLUGIN_EVENT_SOURCE,
        payload={
            "plugin_id": manifest.id,
            "name": manifest.name,
            "version": manifest.version,
            "manifest_path": str(manifest_path),
            "manifest_digest": manifest_contract_digest(manifest),
        },
    )
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: import failure for `load_plugin_runtime_providers`.

- [ ] **Step 3: Implement inert runtime loading candidate collection**

Modify `branespace/app/services/plugin_runtime/commands.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugin_sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.plugins.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry
from branespace.kernel.services.plugins.activated_contracts import (
    ActivatedPluginManifest,
    currently_activated_plugin_manifests,
)

from .dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)


# Keep RuntimeRegistrationContext and PluginRuntimeLoadingResult from Task 2 in this module.


def load_plugin_runtime_providers(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> PluginRuntimeLoadingResult:
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)
    discovery = discover_source_plugins(source_roots)
    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    activation_candidates = discover_activation_manifest_candidates(discovery)

    if lifecycle_error is None and activation_error is None:
        activated_plugins = currently_activated_plugin_manifests(
            lifecycle_records=lifecycle_records,
            activation_candidates=activation_candidates,
            activation_statuses=activation_statuses,
        )
    else:
        activated_plugins = ()

    activated_by_plugin_id = {
        record.plugin_id: record for record in activated_plugins
    }
    plugin_results: list[PluginRuntimeLoadResult] = []

    for source_record in discovery.records:
        activated = activated_by_plugin_id.get(source_record.manifest.id)
        if activated is None:
            plugin_results.append(
                PluginRuntimeLoadResult(
                    plugin_id=source_record.manifest.id,
                    state=PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    detail="plugin is not currently activated",
                )
            )
            continue

        plugin_results.append(runtime_result_for_activated_without_import(activated))

    return PluginRuntimeLoadingResult(
        plugin_results=tuple(plugin_results),
        active_capabilities=ActiveCapabilityRegistry(),
        source_error_count=len(discovery.errors),
        source_conflict_count=len(discovery.conflicts),
        lifecycle_error=lifecycle_error,
        activation_error=activation_error,
    )


def runtime_result_for_activated_without_import(
    activated: ActivatedPluginManifest,
) -> PluginRuntimeLoadResult:
    if "python" not in activated.manifest.entrypoints:
        return PluginRuntimeLoadResult(
            plugin_id=activated.plugin_id,
            state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
            detail="activated plugin has no python runtime entrypoint",
        )
    return PluginRuntimeLoadResult(
        plugin_id=activated.plugin_id,
        state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        detail="runtime import is not implemented yet",
    )
```

- [ ] **Step 4: Export runtime loading command**

Modify `branespace/app/services/plugin_runtime/__init__.py`:

```python
from branespace.app.services.plugin_runtime.commands import (
    PluginRuntimeLoadingResult,
    RuntimeRegistrationContext,
    load_plugin_runtime_providers,
)
from branespace.app.services.plugin_runtime.dtos import (
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
)

__all__ = [
    "PluginRuntimeLoadingResult",
    "PluginRuntimeLoadResult",
    "PluginRuntimeLoadState",
    "RuntimeRegistrationContext",
    "load_plugin_runtime_providers",
]
```

- [ ] **Step 5: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: tests from Task 2 and the two inert selection tests pass.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Collect activated runtime loading candidates"
```

---

### Task 4: Import Activated Runtime Entrypoints And Collect Descriptors

**Files:**
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Add failing successful-load and failure tests**

Add these tests inside `PluginRuntimeLoadingTests`:

```python
    def test_runtime_loading_imports_only_currently_activated_plugin_runtime(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            activated_dir = plugin_root / "activated"
            source_only_dir = plugin_root / "source-only"
            write_runtime_module(
                activated_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def register(context):",
                        "    context.provide_capability(",
                        "        provider_id='fixture.chat.default',",
                        "        capability_name='model.chat.infer',",
                        "        risk_class='low',",
                        "    )",
                        "",
                    ]
                ),
            )
            write_runtime_module(
                source_only_dir,
                "source_only_runtime",
                "raise AssertionError('source-only runtime imported')\n",
            )
            activated_path = write_manifest(
                activated_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=("model.chat.infer",),
            )
            write_manifest(
                source_only_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.source_only",
                entrypoint="source_only_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, activated_path)
                append_activation_success(events, activated_path, load_manifest(activated_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ("fixture.chat.default",))
        self.assertEqual(
            [(item.plugin_id, item.state, item.provider_ids) for item in result.plugin_results],
            [
                (
                    "ai.branespace.fixture.activated",
                    PluginRuntimeLoadState.LOADED,
                    ("fixture.chat.default",),
                ),
                (
                    "ai.branespace.fixture.source_only",
                    PluginRuntimeLoadState.SKIPPED_NOT_ACTIVATED,
                    (),
                ),
            ],
        )

    def test_runtime_loading_reports_import_failure_without_active_provider(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="missing_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_IMPORT)

    def test_runtime_loading_reports_entrypoint_failure_without_active_provider(self) -> None:
        from branespace.app.services.plugin_runtime import (
            PluginRuntimeLoadState,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "broken"
            write_runtime_module(
                plugin_dir,
                "broken_runtime",
                "def register(context):\n    raise RuntimeError('fixture boom')\n",
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.broken",
                entrypoint="broken_runtime:register",
                provides=("model.chat.infer",),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_ENTRYPOINT)
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: activated runtime import test fails because the runtime loading command still returns `skipped_no_runtime_entrypoint`.

- [ ] **Step 3: Implement import and entrypoint execution**

Modify `branespace/app/services/plugin_runtime/commands.py` with these additions:

```python
import importlib
import sys
from contextlib import contextmanager
from types import ModuleType
from typing import Callable

from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActivePluginDescriptor,
    CapabilityRegistrationError,
)
```

Add helpers:

```python
RuntimeEntrypoint = Callable[[RuntimeRegistrationContext], object]


@contextmanager
def plugin_import_path(manifest_path: str):
    plugin_dir = str(Path(manifest_path).parent)
    sys.path.insert(0, plugin_dir)
    try:
        yield
    finally:
        try:
            sys.path.remove(plugin_dir)
        except ValueError:
            pass


def load_entrypoint(entrypoint: str, *, manifest_path: str) -> RuntimeEntrypoint:
    module_name, separator, attribute_name = entrypoint.partition(":")
    if separator != ":" or not module_name or not attribute_name:
        raise RuntimeError("python entrypoint must use module:attribute format")
    previous_module = sys.modules.pop(module_name, None)
    try:
        with plugin_import_path(manifest_path):
            module: ModuleType = importlib.import_module(module_name)
    except Exception:
        if previous_module is not None:
            sys.modules[module_name] = previous_module
        raise
    target = module
    for part in attribute_name.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise RuntimeError("python runtime entrypoint is not callable")
    return target
```

Replace `runtime_result_for_activated_without_import` usage with a function that returns staged providers:

```python
def load_runtime_contribution(
    activated: ActivatedPluginManifest,
) -> tuple[PluginRuntimeLoadResult, ActivePluginDescriptor | None, tuple[ActiveCapabilityProviderDescriptor, ...]]:
    entrypoint = activated.manifest.entrypoints.get("python")
    if entrypoint is None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
                detail="activated plugin has no python runtime entrypoint",
            ),
            None,
            (),
        )

    try:
        runtime_entrypoint = load_entrypoint(entrypoint, manifest_path=activated.manifest_path)
    except Exception as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_IMPORT,
                detail=str(exc),
            ),
            None,
            (),
        )

    context = RuntimeRegistrationContext(plugin_id=activated.plugin_id)
    try:
        runtime_entrypoint(context)
    except Exception as exc:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                detail=str(exc),
            ),
            None,
            (),
        )

    active_plugin = ActivePluginDescriptor(
        plugin_id=activated.plugin_id,
        required_capabilities=activated.manifest.capabilities.requires,
    )
    providers = context.provider_descriptors
    return (
        PluginRuntimeLoadResult(
            plugin_id=activated.plugin_id,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=tuple(sorted(provider.provider_id for provider in providers)),
        ),
        active_plugin,
        providers,
    )
```

In `load_plugin_runtime_providers`, stage results:

```python
    active_plugins: list[ActivePluginDescriptor] = []
    providers: list[ActiveCapabilityProviderDescriptor] = []
```

For activated records, call `load_runtime_contribution`; append non-`None` active plugin and providers. Build the final registry at the end:

```python
    try:
        active_capabilities = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=active_plugins,
            providers=providers,
        )
    except CapabilityRegistrationError as exc:
        active_capabilities = ActiveCapabilityRegistry()
        plugin_results = [
            PluginRuntimeLoadResult(
                plugin_id=result.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION
                if result.state is PluginRuntimeLoadState.LOADED
                else result.state,
                detail=str(exc) if result.state is PluginRuntimeLoadState.LOADED else result.detail,
                provider_ids=(),
            )
            for result in plugin_results
        ]
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: tests pass.

- [ ] **Step 5: Commit Task 4**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Load activated plugin runtime providers"
```

---

### Task 5: Validate Provider Descriptors Against Activated Contracts

**Files:**
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Test: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Add failing validation tests**

Add these tests inside `PluginRuntimeLoadingTests`:

```python
    def test_runtime_loading_rejects_provider_for_undeclared_capability(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.bad.default',",
                    "        capability_name='model.embedding.create',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
        )

        self.assertEqual(result.active_capabilities.providers_for("model.embedding.create"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
        self.assertIn("not declared by activated plugin", result.plugin_results[0].detail)

    def test_runtime_loading_rejects_provider_risk_downgrade(self) -> None:
        from branespace.app.services.plugin_runtime import PluginRuntimeLoadState

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def register(context):",
                    "    context.provide_capability(",
                    "        provider_id='fixture.chat.default',",
                    "        capability_name='model.chat.infer',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
            risk_class="high",
        )

        self.assertEqual(result.active_capabilities.providers_for("model.chat.infer"), ())
        self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION)
        self.assertIn("risk class does not match activated declaration", result.plugin_results[0].detail)

    def test_runtime_loading_registers_active_caller_requirements_from_activation(self) -> None:
        result = runtime_result_for_single_activated_plugin(
            runtime_source="def register(context):\n    return None\n",
            provides=(),
            requires=("model.chat.infer",),
        )

        self.assertTrue(
            result.active_capabilities.plugin_requires(
                "ai.branespace.fixture.activated",
                "model.chat.infer",
            )
        )
        self.assertEqual(
            result.active_capabilities.required_by("model.chat.infer"),
            ("ai.branespace.fixture.activated",),
        )
```

Add helper:

```python
def runtime_result_for_single_activated_plugin(
    *,
    runtime_source: str,
    provides: tuple[str, ...],
    requires: tuple[str, ...] = (),
    risk_class: str = "low",
):
    from branespace.app.services.plugin_runtime import load_plugin_runtime_providers

    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home = ensure_home(root / ".branespace")
        plugin_root = root / "plugins"
        plugin_dir = plugin_root / "activated"
        write_runtime_module(plugin_dir, "activated_runtime", runtime_source)
        manifest_path = write_manifest(
            plugin_dir / "plugin.json",
            plugin_id="ai.branespace.fixture.activated",
            entrypoint="activated_runtime:register",
            provides=provides,
            requires=requires,
            risk_class=risk_class,
        )
        initialize_database(app_home)
        with closing(connect_database(database_path(app_home))) as connection:
            lifecycle = SQLitePluginLifecycleStore(connection)
            events = SQLiteEventStore(connection)
            install_enabled(lifecycle, manifest_path)
            append_activation_success(events, manifest_path, load_manifest(manifest_path))

        return load_plugin_runtime_providers(
            home=app_home,
            plugin_source_roots=(plugin_root,),
        )
```

- [ ] **Step 2: Run tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: undeclared capability and risk mismatch tests fail because the runtime loading command does not validate against activated declarations.

- [ ] **Step 3: Implement activated contract validation**

Add validation helpers to `branespace/app/services/plugin_runtime/commands.py`:

```python
def validate_providers_against_activated_contracts(
    activated: ActivatedPluginManifest,
    providers: tuple[ActiveCapabilityProviderDescriptor, ...],
) -> str | None:
    declared = {
        capability.name: capability.risk_class
        for capability in activated.manifest.capabilities.provides
    }
    for provider in providers:
        if provider.provider_plugin_id != activated.plugin_id:
            return "provider plugin id does not match loaded plugin"
        declared_risk = declared.get(provider.capability_name)
        if declared_risk is None:
            return f"capability {provider.capability_name} is not declared by activated plugin"
        if provider.risk_class is not declared_risk:
            return (
                f"provider {provider.provider_id} risk class does not match "
                "activated declaration"
            )
    return None
```

In `load_runtime_contribution`, after `providers = context.provider_descriptors`, call validation:

```python
    validation_error = validate_providers_against_activated_contracts(activated, providers)
    if validation_error is not None:
        return (
            PluginRuntimeLoadResult(
                plugin_id=activated.plugin_id,
                state=PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
                detail=validation_error,
            ),
            None,
            (),
        )
```

- [ ] **Step 4: Run focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_capability_registry tests.test_permission_broker
```

Expected: all tests pass.

- [ ] **Step 5: Commit Task 5**

Run:

```bash
git add branespace/app/services/plugin_runtime tests/test_plugin_runtime_loading.py
git commit -m "Validate runtime providers against activated contracts"
```

---

### Task 6: Runtime Loading Architecture Guardrails

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add failing guardrail tests**

Add these tests to `ArchitectureBoundaryTests`:

```python
    def test_runtime_loading_imports_are_confined_to_app_plugin_runtime_service(self) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        forbidden_symbols = ("importlib.import_module", "__import__", "runpy", "subprocess")
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix:
                continue
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{relative_path} references runtime loading symbol {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_kernel_data_and_surfaces_do_not_import_plugin_runtime_loader(self) -> None:
        forbidden_prefixes = (
            "branespace.app.services.plugin_runtime",
        )
        boundary_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces",
        )
        offenders = []

        for root in boundary_roots:
            for path in root.rglob("*.py"):
                for imported_name in imported_module_names(path):
                    if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                        offenders.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                        )

        self.assertEqual(offenders, [])

    def test_source_activation_and_activated_contract_paths_do_not_runtime_load(self) -> None:
        inert_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
        )
        forbidden_symbols = (
            "load_plugin_runtime_providers",
            "RuntimeRegistrationContext",
            "importlib",
            "__import__",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in inert_paths:
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])
```

- [ ] **Step 2: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: tests pass. If a new guardrail fails because an existing unrelated path legitimately references `subprocess`, remove `subprocess` from `forbidden_symbols` and keep `importlib.import_module`, `__import__`, and the runtime-loader import guard intact.

- [ ] **Step 3: Run runtime loading tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: tests pass.

- [ ] **Step 4: Commit Task 6**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard plugin runtime loading boundary"
```

---

### Task 7: Full Verification

**Files:**
- No planned file changes.

- [ ] **Step 1: Scan runtime boundary references**

Run:

```bash
rg "load_plugin_runtime_providers|RuntimeRegistrationContext|importlib\\.import_module|__import__|runpy|subprocess" branespace/kernel branespace/data_layer branespace/surfaces branespace/app/runtime branespace/app/services/activated_plugin_contracts tests/test_architecture.py
```

Expected:

- no runtime loader references under `kernel`, `data_layer`, `surfaces`, `app/runtime`, or activated-contract services;
- `tests/test_architecture.py` may contain the forbidden symbol strings inside guardrail tests.

- [ ] **Step 2: Run full verification**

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

- [ ] **Step 3: Commit only if verification required file changes**

If verification required no file changes, do not create an empty commit. Report the final verification output instead.

---

## Self-Review

- ADR-016 requires runtime imports only in the application/runtime composition layer. The plan confines import mechanics to `branespace/app/services/plugin_runtime/commands.py` and adds guardrails against imports from kernel, data layer, surfaces, source discovery, activation, and activated-contract paths.
- ADR-016 requires activated contracts as the authority input. The runtime-loading plan uses existing source discovery, lifecycle records, activation statuses, activation candidates, and `currently_activated_plugin_manifests`.
- ADR-016 requires provider descriptors to come from loaded runtime contribution, not manifests. The plan calls a runtime entrypoint with `RuntimeRegistrationContext` and validates returned descriptors against activated declarations.
- ADR-016 keeps active providers process-local. The plan adds no SQLite tables, migrations, durable runtime events, status caches, materialized views, or HTTP endpoints.
- ADR-016 excludes routing and invocation. The plan adds no provider selection, model calls, function/tool calls, MCP execution, permission prompts, settings writes, projection runners, stream subscriptions, frontend, or shell work.
- The first implementation uses temporary test plugin runtime modules only. No real OpenAI, Gemini, MCP, image generation, GitHub, LAN database, browser, code interpreter, chat, or external-service plugin is added.
