# ASGI Lifespan Ready Delivery Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wire HTTP server ASGI lifespan startup to call the mounted plugin runtime `start()` exactly once, without starting during app construction or read-only GET requests.

**Architecture:** Add a small transport-neutral startup protocol to `HttpServices` so `surfaces/http` can invoke a composed startup service without importing app-layer runtime types. `create_asgi_app()` runs that service only inside ASGI lifespan startup. `app/server` passes the existing `MountedPluginRuntime` as the startup service, preserving process-local delivery diagnostics on `app.state.plugin_runtime` and leaving HTTP response schemas unchanged.

**Tech Stack:** FastAPI lifespan via `asynccontextmanager`, Python `Protocol`, existing `MountedPluginRuntime`, `unittest`, `ruff`.

---

## Files

- Modify: `branespace/surfaces/http/contracts/services.py`
  - Add a tiny `LifespanStartupService` protocol with `start()`.
  - Add optional `lifespan_startup_service` to `HttpServices`.
- Modify: `branespace/surfaces/http/application/asgi.py`
  - Add ASGI lifespan function that calls `services.lifespan_startup_service.start()` if configured.
  - Preserve app construction as non-starting.
- Modify: `branespace/app/server/main.py`
  - Pass `mounted_runtime` as `lifespan_startup_service`.
- Modify: `tests/test_http_status.py`
  - Add surface-level lifespan tests proving construction and plain GET do not start, while context-managed lifespan starts once.
- Modify: `tests/test_http_plugins.py`
  - Add server-level tests proving lifecycle hook delivery happens once during ASGI lifespan and hook failures do not fail startup by default.

## Non-Goals

- No HTTP response schema changes.
- No durable lifecycle delivery state.
- No provider routing or invocation.
- No plugin-defined HTTP routes.
- No settings writes, permission grants, background workers, event consumers, frontend, or first system-level plugin.
- No retry, replay, cancellation, or async hook support changes.

---

### Task 1: HTTP Surface Lifespan Startup Protocol

**Files:**
- Modify: `tests/test_http_status.py`
- Modify: `branespace/surfaces/http/contracts/services.py`
- Modify: `branespace/surfaces/http/application/asgi.py`

- [ ] **Step 1: Write failing surface-level tests**

Add this helper class near `StaticStatusService` in `tests/test_http_status.py`:

```python
class CountingStartupService:
    def __init__(self) -> None:
        self.count = 0

    def start(self) -> None:
        self.count += 1
```

Add these tests near `test_status_endpoint_returns_kernel_status_projection`:

```python
    def test_asgi_app_construction_and_plain_get_do_not_run_lifespan_startup(
        self,
    ) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = CountingStartupService()

        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
            )
        )

        self.assertEqual(startup.count, 0)

        response = TestClient(app).get("/api/v1/status")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(startup.count, 0)

    def test_asgi_lifespan_startup_runs_once_per_context_manager(self) -> None:
        status = KernelStatus(
            checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
        )
        startup = CountingStartupService()
        app = create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                lifespan_startup_service=startup,
            )
        )

        with TestClient(app) as client:
            self.assertEqual(startup.count, 1)
            first_response = client.get("/api/v1/status")
            second_response = client.get("/api/v1/status")

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)
        self.assertEqual(startup.count, 1)
```

- [ ] **Step 2: Run focused tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_http_status.HttpStatusSurfaceTests.test_asgi_app_construction_and_plain_get_do_not_run_lifespan_startup \
  tests.test_http_status.HttpStatusSurfaceTests.test_asgi_lifespan_startup_runs_once_per_context_manager
```

Expected: fail because `HttpServices` does not accept `lifespan_startup_service`.

- [ ] **Step 3: Add service protocol**

Modify `branespace/surfaces/http/contracts/services.py`:

```python
class LifespanStartupService(Protocol):
    def start(self) -> object: ...


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
    lifespan_startup_service: LifespanStartupService | None = None
    ...
```

Place `lifespan_startup_service` directly after `status_service` so it is visibly part of surface process composition, not a route reader.

- [ ] **Step 4: Add ASGI lifespan wiring**

Modify `branespace/surfaces/http/application/asgi.py`:

```python
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
```

Add:

```python
@asynccontextmanager
async def branespace_lifespan(services: HttpServices) -> AsyncIterator[None]:
    if services.lifespan_startup_service is not None:
        services.lifespan_startup_service.start()
    yield
```

Change app construction:

```python
app = FastAPI(
    title="branespace local node",
    version="0.0.0",
    lifespan=lambda app: branespace_lifespan(services),
)
```

The `app` lambda parameter is intentionally unused; this keeps the lifespan function bound to the transport-neutral services object.

- [ ] **Step 5: Run focused tests and verify GREEN**

Run the command from Step 2.

Expected: both tests pass.

---

### Task 2: Server Lifespan Starts Mounted Runtime Once

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Write failing server lifecycle delivery test**

Add this test near `test_create_server_app_mounts_plugin_runtime_without_starting_lifecycle_hooks`:

```python
    def test_server_lifespan_starts_mounted_plugin_runtime_once(self) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.loaded"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.loaded"
            ready_marker = root / "ready-delivered-count.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "def on_ready(context):",
                        "    if READY_MARKER.exists():",
                        "        count = int(READY_MARKER.read_text(encoding='utf-8'))",
                        "    else:",
                        "        count = 0",
                        "    READY_MARKER.write_text(str(count + 1), encoding='utf-8')",
                        "",
                        "def register(context):",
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

            self.assertFalse(ready_marker.exists())
            self.assertFalse(app.state.plugin_runtime.started)

            with TestClient(app) as client:
                self.assertEqual(ready_marker.read_text(encoding="utf-8"), "1")
                self.assertTrue(app.state.plugin_runtime.started)
                first_response = client.get("/api/v1/plugins/runtime")
                second_response = client.get("/api/v1/plugins/runtime")

            self.assertEqual(first_response.status_code, 200)
            self.assertEqual(second_response.status_code, 200)
            self.assertEqual(ready_marker.read_text(encoding="utf-8"), "1")
            self.assertEqual(
                app.state.plugin_runtime.app_lifecycle_ready_delivery.delivered_count,
                1,
            )
```

- [ ] **Step 2: Run focused test and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_starts_mounted_plugin_runtime_once
```

Expected: fail because `create_server_app()` does not pass `mounted_runtime` as the HTTP lifespan startup service.

- [ ] **Step 3: Pass mounted runtime as startup service**

Modify `branespace/app/server/main.py` in `HttpServices(...)`:

```python
services = HttpServices(
    status_service=local_status_service(...),
    lifespan_startup_service=mounted_runtime,
    ...
)
```

Do not call `mounted_runtime.start()` directly in `create_server_app()`.

- [ ] **Step 4: Run focused test and verify GREEN**

Run the command from Step 2.

Expected: pass.

---

### Task 3: Startup Failure Is Diagnostic, Not Fatal

**Files:**
- Modify: `tests/test_http_plugins.py`

- [ ] **Step 1: Write failing or green regression test**

Add this test near the lifespan delivery test:

```python
    def test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app
        from branespace.app.services.plugin_runtime import AppLifecycleHookDeliveryState

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.failed"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.failed"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def on_ready(context):",
                        "    raise RuntimeError('fixture ready failure')",
                        "",
                        "def register(context):",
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
                name="Failed Plugin",
                entrypoints={"python": "activated_runtime:register"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Failed Plugin",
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

            with TestClient(app) as client:
                response = client.get("/api/v1/plugins/runtime")

            delivery = app.state.plugin_runtime.app_lifecycle_ready_delivery
            self.assertEqual(response.status_code, 200)
            self.assertEqual(delivery.delivered_count, 0)
            self.assertEqual(delivery.failed_count, 1)
            self.assertEqual(delivery.hook_results[0].state, AppLifecycleHookDeliveryState.FAILED)
            self.assertIn("RuntimeError: fixture ready failure", delivery.hook_results[0].detail)
```

- [ ] **Step 2: Run focused test**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_records_lifecycle_hook_failure_without_failing_startup
```

Expected: pass after Task 2. If it fails, fix only the startup-service wiring or dispatcher integration needed for this behavior; do not add HTTP fields.

- [ ] **Step 3: Run HTTP surface tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_status tests.test_http_plugins
```

Expected: all HTTP status and plugin tests pass.

---

### Task 4: Full Verification And Commit

**Files:**
- Verify all modified files.

- [ ] **Step 1: Inspect diff**

Run:

```bash
git diff --stat
git diff -- branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_status.py \
  tests/test_http_plugins.py
```

Expected: changes are scoped to ASGI lifespan startup wiring and tests. No route schema or DTO changes.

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
252 files already formatted
```

`git diff --check` should exit 0 with no output.

- [ ] **Step 3: Commit implementation**

Run:

```bash
git add branespace/surfaces/http/contracts/services.py \
  branespace/surfaces/http/application/asgi.py \
  branespace/app/server/main.py \
  tests/test_http_status.py \
  tests/test_http_plugins.py
git commit -m "Start mounted plugin runtime on ASGI lifespan"
```

Expected: commit succeeds on `codex/asgi-lifespan-ready-delivery`.

---

## Self-Review

- ADR-019 coverage: delivery happens at explicit process startup/lifespan, not runtime loading, not mounting, not app construction, and not GET handlers.
- ADR-020 coverage: mounted runtime `start()` is invoked by ASGI lifespan while descriptor-only inspection remains the HTTP read model.
- Boundary check: `surfaces/http` gets only a generic `LifespanStartupService` protocol and does not import app/runtime/plugin modules.
- Deferred items: no HTTP delivery diagnostics, generation ids, durable lifecycle state, provider routing, background workers, event consumers, settings, permissions, frontend, or first system plugin.
- TDD check: tests are written before production changes for each behavior.
