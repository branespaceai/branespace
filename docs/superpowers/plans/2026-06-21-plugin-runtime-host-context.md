# Plugin Runtime Host Context Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-021's first narrow plugin runtime host action: lifecycle handlers can record a fixed plugin runtime observation event through delivery-time context.

**Architecture:** `RuntimeRegistrationContext` remains descriptor-only and side-effect-free. `AppLifecycleSignalContext` gains a narrow `record_observation()` method that delegates to an injected recorder protocol; the dispatcher supplies plugin id, hook id, and signal name, while plugin code supplies only `kind` and `data`. App/server composition wires a concrete recorder backed by the existing SQLite event store; HTTP remains read-only and only ASGI lifespan startup can trigger lifecycle delivery.

**Tech Stack:** Python dataclasses/protocols, existing SQLite event ledger, FastAPI TestClient for lifespan checks, `unittest`, ruff.

---

### File Structure

- Modify `docs/adr/ADR-021-plugin-runtime-host-context.md`: already accepted on `main`; no implementation changes expected in this branch.
- Modify `branespace/app/services/plugin_runtime/dtos.py`: add observation event constants and `PluginRuntimeObservationResult`.
- Modify `branespace/app/services/plugin_runtime/lifecycle.py`: add observation recorder protocol, add `record_observation()` to `AppLifecycleSignalContext`, and pass the recorder through lifecycle delivery.
- Modify `branespace/app/services/plugin_runtime/mount.py`: let `MountedPluginRuntime` hold an optional observation recorder and pass it into ready delivery.
- Modify `branespace/app/services/plugin_runtime/commands.py`: add `record_plugin_runtime_observation()` as the concrete transport-neutral app-service command that appends the fixed event.
- Modify `branespace/app/services/plugin_runtime/__init__.py`: export constants, result DTO, recorder protocol, and observation command.
- Modify `branespace/app/server/main.py`: wire the mounted runtime to a concrete observation recorder for HTTP server composition.
- Modify `tests/test_plugin_runtime_loading.py`: add app-service tests for context authority and side-effect boundaries.
- Modify `tests/test_http_plugins.py`: add server/lifespan tests proving observation persistence and read-only HTTP behavior.

### Task 1: Lifecycle Context Authority Surface

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/lifecycle.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [ ] **Step 1: Write failing lifecycle-context tests**

Add these tests near the existing lifecycle dispatcher tests in `tests/test_plugin_runtime_loading.py`:

```python
    def test_lifecycle_context_records_observation_through_injected_recorder(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleSignalContext,
        )

        class RecordingObservationRecorder:
            def __init__(self) -> None:
                self.calls = []

            def record_observation(
                self,
                *,
                plugin_id,
                hook_id,
                signal_name,
                kind,
                data,
            ):
                self.calls.append(
                    {
                        "plugin_id": plugin_id,
                        "hook_id": hook_id,
                        "signal_name": signal_name,
                        "kind": kind,
                        "data": data,
                    }
                )
                return "recorded"

        recorder = RecordingObservationRecorder()
        context = AppLifecycleSignalContext(
            hook_id="startup",
            hook_plugin_id="ai.branespace.fixture.observer",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
            observation_recorder=recorder,
        )

        result = context.record_observation(
            kind="ready",
            data={"detail": "prepared"},
        )

        self.assertEqual(result, "recorded")
        self.assertEqual(
            recorder.calls,
            [
                {
                    "plugin_id": "ai.branespace.fixture.observer",
                    "hook_id": "startup",
                    "signal_name": APP_LIFECYCLE_READY_SIGNAL,
                    "kind": "ready",
                    "data": {"detail": "prepared"},
                }
            ],
        )

    def test_runtime_registration_context_does_not_expose_observation_recording(self) -> None:
        from branespace.app.services.plugin_runtime import RuntimeRegistrationContext

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.observer")

        self.assertFalse(hasattr(context, "record_observation"))
```

- [ ] **Step 2: Run focused tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_lifecycle_context_records_observation_through_injected_recorder tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_registration_context_does_not_expose_observation_recording
```

Expected: the first test fails because `AppLifecycleSignalContext` does not accept `observation_recorder` and has no `record_observation()` method; the registration-context test should already pass.

- [ ] **Step 3: Add DTOs and context method**

In `branespace/app/services/plugin_runtime/dtos.py`, add:

```python
PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE = (
    "kernel.plugin.runtime.observation.recorded"
)
PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE = "kernel.plugins.runtime"


@dataclass(frozen=True)
class PluginRuntimeObservationResult:
    event_id: str
    sequence: int
```

In `branespace/app/services/plugin_runtime/lifecycle.py`, add imports:

```python
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
```

Add a protocol:

```python
class PluginRuntimeObservationRecorder(Protocol):
    def record_observation(
        self,
        *,
        plugin_id: str,
        hook_id: str,
        signal_name: str,
        kind: str,
        data: Mapping[str, Any],
    ) -> Any: ...
```

Update `AppLifecycleSignalContext` with a hidden recorder field and method:

```python
    observation_recorder: PluginRuntimeObservationRecorder | None = field(
        default=None,
        repr=False,
        compare=False,
    )

    def record_observation(
        self,
        *,
        kind: str,
        data: Mapping[str, Any] | None = None,
    ) -> Any:
        if self.observation_recorder is None:
            raise RuntimeError("plugin runtime observation recorder is not configured")
        observation_data = {} if data is None else data
        return self.observation_recorder.record_observation(
            plugin_id=self.hook_plugin_id,
            hook_id=self.hook_id,
            signal_name=self.signal_name,
            kind=kind,
            data=observation_data,
        )
```

Export `PluginRuntimeObservationResult`, `PluginRuntimeObservationRecorder`, and the constants from `branespace/app/services/plugin_runtime/__init__.py`.

- [ ] **Step 4: Run focused tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_lifecycle_context_records_observation_through_injected_recorder tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_registration_context_does_not_expose_observation_recording
```

Expected: pass.

### Task 2: Dispatcher And Mounted Runtime Recorder Injection

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/lifecycle.py`
- Modify: `branespace/app/services/plugin_runtime/mount.py`

- [ ] **Step 1: Write failing dispatcher injection test**

Add this test near `test_mount_plugin_runtime_exposes_descriptor_only_inspection_and_preserves_handlers`:

```python
    def test_mounted_runtime_passes_observation_recorder_to_lifecycle_handlers(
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

        class RecordingObservationRecorder:
            def __init__(self) -> None:
                self.calls = []

            def record_observation(
                self,
                *,
                plugin_id,
                hook_id,
                signal_name,
                kind,
                data,
            ):
                self.calls.append((plugin_id, hook_id, signal_name, kind, data))
                return "recorded"

        recorder = RecordingObservationRecorder()

        def on_ready(context) -> None:
            self.assertEqual(
                context.record_observation(kind="ready"),
                "recorded",
            )

        mounted = mount_plugin_runtime(
            loading_result=PluginRuntimeLoadingResult(
                plugin_results=(),
                active_capabilities=ActiveCapabilityRegistry(),
                app_lifecycle_hooks=(
                    AppLifecycleHookDescriptor(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.observer",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    ),
                ),
                app_lifecycle_hook_handlers=(
                    AppLifecycleHookHandlerReference(
                        hook_id="startup",
                        hook_plugin_id="ai.branespace.fixture.observer",
                        signal_name=APP_LIFECYCLE_READY_SIGNAL,
                        handler=on_ready,
                    ),
                ),
            ),
            source_roots=(),
            observation_recorder=recorder,
        )

        delivery = mounted.start()

        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(
            recorder.calls,
            [
                (
                    "ai.branespace.fixture.observer",
                    "startup",
                    APP_LIFECYCLE_READY_SIGNAL,
                    "ready",
                    {},
                )
            ],
        )
```

- [ ] **Step 2: Run focused test to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mounted_runtime_passes_observation_recorder_to_lifecycle_handlers
```

Expected: fail because `mount_plugin_runtime()` does not accept `observation_recorder` and the dispatcher does not pass it into context.

- [ ] **Step 3: Wire recorder through dispatcher and mounted runtime**

In `branespace/app/services/plugin_runtime/lifecycle.py`, add optional `observation_recorder` parameters to `deliver_app_lifecycle_ready()` and `deliver_app_lifecycle_signal()`, then pass it into `AppLifecycleSignalContext(...)`.

In `branespace/app/services/plugin_runtime/mount.py`, add `_observation_recorder: PluginRuntimeObservationRecorder | None = None` to `MountedPluginRuntime`, pass it into `deliver_app_lifecycle_ready()`, and add optional `observation_recorder` parameters to `mount_plugin_runtime()` and `load_and_mount_plugin_runtime()`.

- [ ] **Step 4: Run focused test to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_mounted_runtime_passes_observation_recorder_to_lifecycle_handlers
```

Expected: pass.

### Task 3: Fixed Observation Event Recorder

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [ ] **Step 1: Write failing observation command tests**

Add tests near the plugin runtime command tests:

```python
    def test_record_plugin_runtime_observation_appends_fixed_event(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            result = record_plugin_runtime_observation(
                home=app_home,
                plugin_id="ai.branespace.fixture.observer",
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                kind="ready",
                data={"detail": "prepared"},
            )

            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()

        self.assertEqual(result.sequence, 1)
        self.assertEqual(result.event_id, events[0].id)
        self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
        self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
        self.assertEqual(events[0].actor_id, "ai.branespace.fixture.observer")
        self.assertEqual(
            events[0].payload,
            {
                "plugin_id": "ai.branespace.fixture.observer",
                "hook_id": "startup",
                "signal_name": APP_LIFECYCLE_READY_SIGNAL,
                "kind": "ready",
                "data": {"detail": "prepared"},
            },
        )

    def test_record_plugin_runtime_observation_rejects_padded_kind(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            record_plugin_runtime_observation,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_database(app_home)

            with self.assertRaises(ValueError):
                record_plugin_runtime_observation(
                    home=app_home,
                    plugin_id="ai.branespace.fixture.observer",
                    hook_id="startup",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    kind=" ready ",
                    data={},
                )

            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(SQLiteEventStore(connection).list_events(), ())
```

- [ ] **Step 2: Run focused command tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_record_plugin_runtime_observation_appends_fixed_event tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_record_plugin_runtime_observation_rejects_padded_kind
```

Expected: fail because `record_plugin_runtime_observation` and constants do not exist.

- [ ] **Step 3: Implement fixed event append command**

In `branespace/app/services/plugin_runtime/commands.py`, import `Mapping`, `closing`, `database_path`, `connect_database`, and `SQLiteEventStore`. Add:

```python
def record_plugin_runtime_observation(
    *,
    home: Path | None,
    plugin_id: str,
    hook_id: str,
    signal_name: str,
    kind: str,
    data: Mapping[str, Any] | None = None,
) -> PluginRuntimeObservationResult:
    app_home = resolve_home(home)
    normalized_plugin_id = require_non_empty("plugin_id", plugin_id)
    normalized_hook_id = require_non_empty("hook_id", hook_id)
    normalized_signal_name = validate_app_lifecycle_signal(signal_name)
    normalized_kind = require_non_empty("kind", kind)
    observation_data = {} if data is None else data
    event_payload = {
        "plugin_id": normalized_plugin_id,
        "hook_id": normalized_hook_id,
        "signal_name": normalized_signal_name,
        "kind": normalized_kind,
        "data": observation_data,
    }
    with closing(connect_database(database_path(app_home))) as connection:
        event = SQLiteEventStore(connection).append(
            event_type=PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
            actor_id=normalized_plugin_id,
            source=PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            payload=event_payload,
        )
    return PluginRuntimeObservationResult(event_id=event.id, sequence=event.sequence)
```

Export `record_plugin_runtime_observation()` from `branespace/app/services/plugin_runtime/__init__.py`.

- [ ] **Step 4: Run focused command tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_record_plugin_runtime_observation_appends_fixed_event tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_record_plugin_runtime_observation_rejects_padded_kind
```

Expected: pass.

### Task 4: Server Lifespan Persistence And HTTP Non-Triggering

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `branespace/app/server/main.py`

- [ ] **Step 1: Write failing server integration tests**

Add a test near `test_server_lifespan_starts_mounted_plugin_runtime_once`:

```python
    def test_server_lifespan_records_plugin_runtime_observation_event(self) -> None:
        from branespace.app.server.main import create_server_app
        from branespace.app.services.plugin_runtime import (
            PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE,
            PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.observer"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.observer"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def on_ready(context):",
                        "    context.record_observation(",
                        "        kind='ready',",
                        "        data={'detail': 'prepared'},",
                        "    )",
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
                name="Observer Plugin",
                entrypoints={"python": "activated_runtime:register"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Observer Plugin",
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

            self.assertEqual(read_plugin_runtime_observation_events(app_home), [])

            with TestClient(app) as client:
                response = client.get("/api/v1/events")

            self.assertEqual(response.status_code, 200)
            events = read_plugin_runtime_observation_events(app_home)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE)
            self.assertEqual(events[0].source, PLUGIN_RUNTIME_OBSERVATION_EVENT_SOURCE)
            self.assertEqual(events[0].actor_id, plugin_id)
            self.assertEqual(
                events[0].payload,
                {
                    "plugin_id": plugin_id,
                    "hook_id": "startup",
                    "signal_name": "app.lifecycle.ready",
                    "kind": "ready",
                    "data": {"detail": "prepared"},
                },
            )

    def test_read_only_plugin_runtime_http_request_does_not_record_observation(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.observer"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.observer"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def on_ready(context):",
                        "    context.record_observation(kind='ready')",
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
                name="Observer Plugin",
                entrypoints={"python": "activated_runtime:register"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Observer Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            activate_plugin(
                home=app_home,
                plugin_id=plugin_id,
                plugin_source_roots=(plugin_source_root,),
            )

            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(plugin_source_root,),
                )
            ).get("/api/v1/plugins/runtime")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(read_plugin_runtime_observation_events(app_home), [])
```

Add helper near the bottom of `tests/test_http_plugins.py`:

```python
def read_plugin_runtime_observation_events(app_home: Path):
    from branespace.app.services.plugin_runtime import (
        PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE,
    )

    with closing(connect_database(database_path(app_home))) as connection:
        return [
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type == PLUGIN_RUNTIME_OBSERVATION_RECORDED_EVENT_TYPE
        ]
```

- [ ] **Step 2: Run focused HTTP tests to verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_records_plugin_runtime_observation_event tests.test_http_plugins.HttpPluginSurfaceTests.test_read_only_plugin_runtime_http_request_does_not_record_observation
```

Expected: fail because server composition does not wire an observation recorder into the mounted runtime.

- [ ] **Step 3: Wire concrete recorder in server composition**

In `branespace/app/server/main.py`, pass an observation recorder when calling `load_and_mount_plugin_runtime()`:

```python
mounted_runtime = load_and_mount_plugin_runtime(
    home=app_home,
    plugin_source_roots=source_roots,
    observation_recorder=PluginRuntimeObservationCommandRecorder(home=app_home),
)
```

Define the small adapter in the same file or a focused `branespace/app/server/plugin_runtime_observations.py` module:

```python
class PluginRuntimeObservationCommandRecorder:
    def __init__(self, *, home: Path) -> None:
        self._home = home

    def record_observation(
        self,
        *,
        plugin_id: str,
        hook_id: str,
        signal_name: str,
        kind: str,
        data: Mapping[str, Any],
    ) -> PluginRuntimeObservationResult:
        return record_plugin_runtime_observation(
            home=self._home,
            plugin_id=plugin_id,
            hook_id=hook_id,
            signal_name=signal_name,
            kind=kind,
            data=data,
        )
```

Prefer a focused module if `main.py` starts to accumulate non-composition logic; otherwise keep this tiny adapter near composition.

- [ ] **Step 4: Run focused HTTP tests to verify GREEN**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_server_lifespan_records_plugin_runtime_observation_event tests.test_http_plugins.HttpPluginSurfaceTests.test_read_only_plugin_runtime_http_request_does_not_record_observation
```

Expected: pass.

### Task 5: Failure Isolation

**Files:**
- Modify: `tests/test_http_plugins.py`

- [ ] **Step 1: Write focused malformed observation test**

Add a test near the lifecycle failure test:

```python
    def test_malformed_plugin_runtime_observation_fails_only_hook_delivery(
        self,
    ) -> None:
        from branespace.app.server.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            initialize_database(app_home)
            plugin_source_root = root / "plugin-sources"
            plugin_dir = plugin_source_root / "fixture.bad_observer"
            manifest_path = plugin_dir / "plugin.json"
            plugin_id = "ai.branespace.fixture.bad_observer"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "def on_ready(context):",
                        "    context.record_observation(kind=' bad ')",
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
                name="Bad Observer Plugin",
                entrypoints={"python": "activated_runtime:register"},
            )
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Bad Observer Plugin",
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

            self.assertEqual(response.status_code, 200)
            self.assertEqual(read_plugin_runtime_observation_events(app_home), [])
            delivery = response.json()["app_lifecycle_ready_delivery"]
            self.assertEqual(delivery["failed_count"], 1)
            self.assertEqual(delivery["hook_results"][0]["state"], "failed")
            self.assertIn("kind must not be empty or padded", delivery["hook_results"][0]["detail"])
```

- [ ] **Step 2: Run focused failure test**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_http_plugins.HttpPluginSurfaceTests.test_malformed_plugin_runtime_observation_fails_only_hook_delivery
```

Expected: pass after Task 3 and Task 4 implementation; if it fails, fix the smallest validation or diagnostic issue without broadening authority.

### Task 6: Verification And Commit

**Files:**
- Verify all changed files.
- Commit the plan and implementation.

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

- [ ] **Step 5: Review diff scope**

Run:

```bash
git diff --stat
git diff -- docs/superpowers/plans/2026-06-21-plugin-runtime-host-context.md branespace/app/services/plugin_runtime/dtos.py branespace/app/services/plugin_runtime/lifecycle.py branespace/app/services/plugin_runtime/mount.py branespace/app/services/plugin_runtime/commands.py branespace/app/services/plugin_runtime/__init__.py branespace/app/server/main.py tests/test_plugin_runtime_loading.py tests/test_http_plugins.py
```

Expected: changes are limited to ADR-021 host-context implementation, tests, and the plan.

- [ ] **Step 6: Commit implementation**

Run:

```bash
git add docs/superpowers/plans/2026-06-21-plugin-runtime-host-context.md branespace/app/services/plugin_runtime/dtos.py branespace/app/services/plugin_runtime/lifecycle.py branespace/app/services/plugin_runtime/mount.py branespace/app/services/plugin_runtime/commands.py branespace/app/services/plugin_runtime/__init__.py branespace/app/server/main.py tests/test_plugin_runtime_loading.py tests/test_http_plugins.py
git commit -m "Add plugin runtime host observation context"
```

Expected: one implementation commit on `codex/plugin-runtime-host-context` after the accepted ADR commit.

### Scope Guardrails

- Do not add a generic event appender to plugin contexts.
- Do not add observation recording to `RuntimeRegistrationContext`.
- Do not let plugin code choose event type, source, actor id, plugin id, hook id, or signal name.
- Do not add a durable runtime-loaded table, lifecycle delivery table, or observation-specific table.
- Do not add provider invocation, routing, settings writes, permission grant mutation, jobs/runs/moves request APIs, plugin event consumers, frontend work, or plugin-defined HTTP routes.
- Do not make read-only HTTP requests start the mounted runtime.
