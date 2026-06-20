# Mounted Plugin Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-020's first code slice: a process-local mounted plugin runtime that preserves full runtime loading state for future startup while exposing descriptor-only inspection to existing read-only surfaces.

**Architecture:** Add a transport-neutral app-service module under `branespace/app/services/plugin_runtime` that mounts a `PluginRuntimeLoadingResult` into a `MountedPluginRuntime`. The mounted runtime holds process-local handler references privately, exposes `PluginRuntimeInspectionResult` for existing HTTP readers, and provides an explicit idempotent `start()` method that is not wired to ASGI lifespan in this slice. Server composition should create and preserve the mounted runtime while continuing to expose only descriptor-safe inspection through HTTP.

**Tech Stack:** Python dataclasses, existing plugin runtime app services, FastAPI app state only in `app/server` composition, `unittest`, `ruff`.

---

## Files

- Create: `branespace/app/services/plugin_runtime/mount.py`
  - Defines `MountedPluginRuntime`, `mount_plugin_runtime(...)`, and `load_and_mount_plugin_runtime(...)`.
- Modify: `branespace/app/services/plugin_runtime/__init__.py`
  - Exports mounted runtime APIs.
- Modify: `branespace/app/server/main.py`
  - Uses `load_and_mount_plugin_runtime(...)` instead of descriptor-only inspection loading.
  - Attaches the mounted runtime to `app.state.plugin_runtime` for future lifespan wiring.
  - Keeps `create_server_app()` non-starting.
- Modify: `tests/test_plugin_runtime_loading.py`
  - Adds app-service tests for descriptor-only inspection, handler preservation, explicit start, and idempotent start.
- Modify: `tests/test_http_plugins.py`
  - Adds/updates a server composition regression proving `create_server_app()` and read-only GETs do not start lifecycle handlers.
- Modify: `tests/test_architecture.py`
  - Adds `mount.py` to the explicit package-layout allowlist for `app/services/plugin_runtime`.

## Non-Goals

- No ASGI lifespan wiring.
- No automatic lifecycle delivery during `create_server_app()`.
- No delivery from HTTP GET handlers.
- No HTTP schema changes for delivery diagnostics.
- No durable runtime, provider, lifecycle, hook, or generation tables.
- No provider routing or invocation.
- No settings writes, permission grants, plugin-defined HTTP routes, frontend, background workers, event consumers, or first system-level plugin.

---

### Task 1: Mounted Runtime App-Service Tests

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write the failing tests**

Add these tests near the existing direct runtime app-service tests:

```python
    def test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[tuple[str, str, str]] = []

        def on_ready(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        loading_result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="startup",
                    hook_plugin_id="ai.branespace.fixture.startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=on_ready,
                ),
            ),
        )

        mounted = mount_plugin_runtime(
            loading_result=loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        inspection = mounted.runtime_inspection
        self.assertEqual(calls, [])
        self.assertEqual(inspection.source_roots, (Path("/fixture/plugins"),))
        self.assertEqual(inspection.app_lifecycle_hook_count, 1)
        self.assertEqual(
            inspection.app_lifecycle_hooks[0].hook_plugin_id,
            "ai.branespace.fixture.startup",
        )
        self.assertFalse(hasattr(inspection.app_lifecycle_hooks[0], "handler"))

        delivery = mounted.start()

        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(
            calls,
            [("ai.branespace.fixture.startup", "startup", APP_LIFECYCLE_READY_SIGNAL)],
        )

    def test_mounted_plugin_runtime_start_is_idempotent(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            mount_plugin_runtime,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        def on_ready(context) -> None:
            calls.append(context.hook_id)

        mounted = mount_plugin_runtime(
            loading_result=PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=ActiveCapabilityRegistry(),
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
                app_lifecycle_hook_handlers=(
                    AppLifecycleHookHandlerReference(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.startup",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                        handler=on_ready,
                    ),
                ),
            ),
            source_roots=(),
        )

        first_delivery = mounted.start()
        second_delivery = mounted.start()

        self.assertIs(first_delivery, second_delivery)
        self.assertTrue(mounted.started)
        self.assertEqual(calls, ["startup"])
        self.assertIs(mounted.app_lifecycle_ready_delivery, first_delivery)
```

- [ ] **Step 2: Run focused tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mounted_plugin_runtime_start_is_idempotent
```

Expected: fail because `mount_plugin_runtime` is not exported.

- [ ] **Step 3: Implement mounted runtime app service**

Create `branespace/app/services/plugin_runtime/mount.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .commands import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    runtime_inspection_from_loading_result,
)
from .dtos import PluginRuntimeInspectionResult
from .lifecycle import AppLifecycleSignalDeliveryResult, deliver_app_lifecycle_ready


@dataclass
class MountedPluginRuntime:
    _loading_result: PluginRuntimeLoadingResult
    _runtime_inspection: PluginRuntimeInspectionResult
    _app_lifecycle_ready_delivery: AppLifecycleSignalDeliveryResult | None = field(
        default=None,
        init=False,
    )

    @property
    def runtime_inspection(self) -> PluginRuntimeInspectionResult:
        return self._runtime_inspection

    @property
    def started(self) -> bool:
        return self._app_lifecycle_ready_delivery is not None

    @property
    def app_lifecycle_ready_delivery(self) -> AppLifecycleSignalDeliveryResult | None:
        return self._app_lifecycle_ready_delivery

    def start(self) -> AppLifecycleSignalDeliveryResult:
        if self._app_lifecycle_ready_delivery is None:
            self._app_lifecycle_ready_delivery = deliver_app_lifecycle_ready(
                self._loading_result,
            )
        return self._app_lifecycle_ready_delivery


def mount_plugin_runtime(
    *,
    loading_result: PluginRuntimeLoadingResult,
    source_roots: Iterable[Path],
) -> MountedPluginRuntime:
    return MountedPluginRuntime(
        _loading_result=loading_result,
        _runtime_inspection=runtime_inspection_from_loading_result(
            loading_result,
            source_roots=source_roots,
        ),
    )


def load_and_mount_plugin_runtime(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
) -> MountedPluginRuntime:
    source_roots = tuple(plugin_source_roots)
    return mount_plugin_runtime(
        loading_result=load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=source_roots,
        ),
        source_roots=source_roots,
    )
```

Update `branespace/app/services/plugin_runtime/__init__.py`:

```python
from branespace.app.services.plugin_runtime.mount import (
    MountedPluginRuntime,
    load_and_mount_plugin_runtime,
    mount_plugin_runtime,
)
```

Add these names to `__all__`.

- [ ] **Step 4: Update architecture guard**

In `tests/test_architecture.py`, extend `allowed_modules_by_package`:

```python
allowed_modules_by_package = {
    Path("app/services/plugin_runtime"): {"lifecycle.py", "mount.py"},
}
```

- [ ] **Step 5: Run focused tests and architecture guard**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mounted_plugin_runtime_start_is_idempotent \
  tests.test_architecture.ArchitectureBoundaryTests.test_app_services_use_explicit_package_layout
```

Expected: pass.

---

### Task 2: Load And Mount Runtime From App Service

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/mount.py`

- [ ] **Step 1: Write failing integration-style app-service test**

Add this test near the existing lifecycle loading tests:

```python
    def test_load_and_mount_plugin_runtime_loads_without_starting_handlers(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            load_and_mount_plugin_runtime,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            register_marker = root / "runtime-register-count.txt"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"REGISTER_MARKER = Path({str(register_marker)!r})",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "def on_ready(context):",
                        "    READY_MARKER.write_text(context.hook_id, encoding='utf-8')",
                        "",
                        "def register(context):",
                        "    count = int(REGISTER_MARKER.read_text(encoding='utf-8')) if REGISTER_MARKER.exists() else 0",
                        "    REGISTER_MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            manifest_path = write_manifest(
                plugin_dir / "plugin.json",
                plugin_id="ai.branespace.fixture.activated",
                entrypoint="activated_runtime:register",
                provides=(),
            )
            initialize_database(app_home)
            with closing(connect_database(database_path(app_home))) as connection:
                lifecycle = SQLitePluginLifecycleStore(connection)
                events = SQLiteEventStore(connection)
                install_enabled(lifecycle, manifest_path)
                append_activation_success(events, manifest_path, load_manifest(manifest_path))

            mounted = load_and_mount_plugin_runtime(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertEqual(register_marker.read_text(encoding="utf-8"), "1")
            self.assertFalse(ready_marker.exists())
            self.assertFalse(mounted.started)
            self.assertEqual(mounted.runtime_inspection.loaded_plugin_count, 1)

            mounted.start()

            self.assertEqual(ready_marker.read_text(encoding="utf-8"), "startup")
```

- [ ] **Step 2: Run focused test and verify RED or GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_load_and_mount_plugin_runtime_loads_without_starting_handlers
```

Expected: pass if Task 1 implementation already covers it; otherwise fail on missing export/import and then fix the export.

- [ ] **Step 3: Run runtime loading module**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: all runtime loading tests pass.

---

### Task 3: Server Composition Preserves Mounted Runtime Without Starting It

**Files:**
- Modify: `branespace/app/server/main.py`
- Modify: `tests/test_http_plugins.py`

- [ ] **Step 1: Write failing server composition regression test**

Add this test near `test_plugin_runtime_endpoint_reports_server_snapshot`:

```python
    def test_create_server_app_mounts_plugin_runtime_without_starting_lifecycle_hooks(
        self,
    ) -> None:
        from fastapi.testclient import TestClient

        from branespace.app.server.main import create_server_app
        from branespace.app.services.plugin_runtime import MountedPluginRuntime

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.loaded"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.loaded"
            register_marker = root / "runtime-register-count.txt"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"REGISTER_MARKER = Path({str(register_marker)!r})",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "def on_ready(context):",
                        "    READY_MARKER.write_text(context.hook_id, encoding='utf-8')",
                        "",
                        "def register(context):",
                        "    count = int(REGISTER_MARKER.read_text(encoding='utf-8')) if REGISTER_MARKER.exists() else 0",
                        "    REGISTER_MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "    context.register_app_lifecycle_hook(",
                        "        hook_id='startup',",
                        "        signal_name='app.lifecycle.ready',",
                        "        handler=on_ready,",
                        "    )",
                        "",
                    ]
                ),
            )
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Loaded Plugin",
                entrypoints={"python": "activated_runtime:register"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Loaded Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            activate_plugin(
                home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=(plugin_source_root,),
            )

            app = create_server_app(
                app_home=app_home,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(runtime_register_count(register_marker), 1)
            self.assertFalse(ready_marker.exists())
            self.assertIsInstance(app.state.plugin_runtime, MountedPluginRuntime)
            self.assertFalse(app.state.plugin_runtime.started)

            response = TestClient(app).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            self.assertFalse(ready_marker.exists())
            self.assertFalse(app.state.plugin_runtime.started)
            self.assertEqual(response.json()["loaded_plugin_count"], 1)
```

- [ ] **Step 2: Run focused test and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_http_plugins.HttpPluginRouteTests.test_create_server_app_mounts_plugin_runtime_without_starting_lifecycle_hooks
```

Expected: fail because `create_server_app()` does not attach `app.state.plugin_runtime`.

- [ ] **Step 3: Update server composition**

Modify `branespace/app/server/main.py` imports:

```python
from branespace.app.services.plugin_runtime import (
    PluginRuntimeInspectionResult,
    PluginRuntimeLoadState,
    load_and_mount_plugin_runtime,
)
```

In `create_server_app(...)`, replace `runtime_inspection = inspect_plugin_runtime_loading(...)` with:

```python
mounted_runtime = load_and_mount_plugin_runtime(
    home=app_home,
    plugin_source_roots=source_roots,
)
runtime_inspection = mounted_runtime.runtime_inspection
```

At the end, replace direct return with:

```python
app = create_asgi_app(services=services)
app.state.plugin_runtime = mounted_runtime
return app
```

- [ ] **Step 4: Run focused server test**

Run the command from Step 2.

Expected: pass.

- [ ] **Step 5: Run HTTP plugin tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins
```

Expected: all HTTP plugin route tests pass.

---

### Task 4: Full Verification And Commit

**Files:**
- Verify all modified files.

- [ ] **Step 1: Inspect diff**

Run:

```bash
git diff --stat
git diff -- branespace/app/services/plugin_runtime/mount.py \
  branespace/app/services/plugin_runtime/__init__.py \
  branespace/app/server/main.py \
  tests/test_plugin_runtime_loading.py \
  tests/test_http_plugins.py \
  tests/test_architecture.py
```

Expected: changes are scoped to mounted runtime composition and tests. No HTTP route schema changes.

- [ ] **Step 2: Run full verification**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff check .
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

```text
OK
All checks passed!
251 files already formatted
```

`git diff --check` should exit 0 with no output.

- [ ] **Step 3: Commit implementation**

Run:

```bash
git add branespace/app/services/plugin_runtime/mount.py \
  branespace/app/services/plugin_runtime/__init__.py \
  branespace/app/server/main.py \
  tests/test_plugin_runtime_loading.py \
  tests/test_http_plugins.py \
  tests/test_architecture.py
git commit -m "Add mounted plugin runtime"
```

Expected: commit succeeds on `codex/app-lifecycle-ready-delivery-adr`.

---

## Self-Review

- ADR-020 coverage: this plan implements the mounted runtime boundary, descriptor-only inspection projection, explicit idempotent `start()`, server preservation of mounted runtime state, and non-starting server construction.
- Deferred ADR-020 items: ASGI lifespan delivery, HTTP delivery diagnostics, runtime generation ids, first system-level plugins, provider routing, event consumers, background workers, surface contributors, settings, permissions, and frontend remain out of scope.
- Boundary check: all mounted runtime logic lives in `app/services/plugin_runtime`; FastAPI-specific preservation stays in `app/server/main.py`; `surfaces/http` remains unchanged.
- TDD check: each production change has a focused failing test before implementation.
