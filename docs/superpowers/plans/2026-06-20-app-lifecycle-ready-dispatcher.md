# App Lifecycle Ready Dispatcher Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first ADR-019 implementation slice: process-local handler references and an explicit `app.lifecycle.ready` dispatcher that is diagnostic, non-durable, and never triggered by runtime loading or read-only inspection.

**Architecture:** Runtime loading remains a collector/validator: it may stage lifecycle hook descriptors and optional process-local handler references, but it must not deliver lifecycle signals. A new transport-neutral dispatcher under `branespace/app/services/plugin_runtime` delivers `app.lifecycle.ready` only when composition code explicitly calls it, sorts delivery deterministically, isolates hook failures, and returns process-local diagnostics. This slice intentionally does not wire ASGI lifespan startup and does not expose handler references or delivery diagnostics through HTTP.

**Tech Stack:** Python dataclasses, process-local callables, `unittest`, existing runtime fixture helpers, existing `ruff` and full `unittest` verification.

---

## Files

- Create: `branespace/app/services/plugin_runtime/lifecycle.py`
  - Owns process-local lifecycle delivery types and the explicit `deliver_app_lifecycle_ready(...)` dispatcher.
- Modify: `branespace/app/services/plugin_runtime/commands.py`
  - Adds optional handler references to `RuntimeRegistrationContext`.
  - Carries handler references through loaded, provider-validation-eligible runtime contributions.
  - Keeps `runtime_inspection_from_loading_result(...)` descriptor-only.
- Modify: `branespace/app/services/plugin_runtime/__init__.py`
  - Exports lifecycle delivery types and `deliver_app_lifecycle_ready(...)`.
- Modify: `tests/test_plugin_runtime_loading.py`
  - Adds failing tests first for handler staging, loading without delivery, eligible handler publication, deterministic delivery, skipped descriptor-only hooks, and failure isolation.

## Non-Goals For This Slice

- No ASGI lifespan wiring.
- No delivery from `create_server_app()`.
- No delivery from HTTP route handlers, runtime inspection, plugin list, or status reads.
- No durable lifecycle/event/provider/hook tables.
- No provider routing or provider invocation.
- No background worker, retry, replay, cancellation thread, or process-kill model.
- No plugin-defined HTTP routes or frontend work.
- No callable references in HTTP-facing inspection DTOs.

---

### Task 1: Add Handler Reference Staging Tests

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write the failing tests**

Add these tests near the existing `RuntimeRegistrationContext` lifecycle hook tests:

```python
    def test_registration_context_collects_app_lifecycle_hook_handler_references(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        def on_ready(context) -> None:
            self.assertEqual(context.signal_name, APP_LIFECYCLE_READY_SIGNAL)

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        context.register_app_lifecycle_hook(
            hook_id="startup",
            signal_name=APP_LIFECYCLE_READY_SIGNAL,
            handler=on_ready,
        )

        self.assertEqual(len(context.app_lifecycle_hook_descriptors), 1)
        self.assertEqual(len(context.app_lifecycle_hook_handlers), 1)
        handler_ref = context.app_lifecycle_hook_handlers[0]
        self.assertEqual(handler_ref.hook_id, "startup")
        self.assertEqual(handler_ref.hook_plugin_id, "ai.branespace.fixture.startup")
        self.assertEqual(handler_ref.signal_name, APP_LIFECYCLE_READY_SIGNAL)
        self.assertIs(handler_ref.handler, on_ready)

    def test_registration_context_rejects_non_callable_app_lifecycle_hook_handler(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            RuntimeRegistrationContext,
        )

        context = RuntimeRegistrationContext(plugin_id="ai.branespace.fixture.startup")

        with self.assertRaises(TypeError):
            context.register_app_lifecycle_hook(
                hook_id="startup",
                signal_name=APP_LIFECYCLE_READY_SIGNAL,
                handler="not-callable",
            )

        self.assertEqual(context.app_lifecycle_hook_descriptors, ())
        self.assertEqual(context.app_lifecycle_hook_handlers, ())
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_collects_app_lifecycle_hook_handler_references \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_registration_context_rejects_non_callable_app_lifecycle_hook_handler
```

Expected: fail because `register_app_lifecycle_hook(...)` does not accept `handler` and `app_lifecycle_hook_handlers` does not exist.

- [ ] **Step 3: Add the minimal lifecycle reference type and context storage**

Create `branespace/app/services/plugin_runtime/lifecycle.py` with the delivery-neutral handler reference type:

```python
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .dtos import validate_app_lifecycle_signal, require_non_empty


@dataclass(frozen=True)
class AppLifecycleSignalContext:
    hook_id: str
    hook_plugin_id: str
    signal_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )


AppLifecycleHookHandler = Callable[[AppLifecycleSignalContext], Any]


@dataclass(frozen=True)
class AppLifecycleHookHandlerReference:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    handler: AppLifecycleHookHandler

    def __post_init__(self) -> None:
        object.__setattr__(self, "hook_id", require_non_empty("hook_id", self.hook_id))
        object.__setattr__(
            self,
            "hook_plugin_id",
            require_non_empty("hook_plugin_id", self.hook_plugin_id),
        )
        object.__setattr__(
            self,
            "signal_name",
            validate_app_lifecycle_signal(self.signal_name),
        )
        if not callable(self.handler):
            raise TypeError("app lifecycle hook handler must be callable.")
```

Modify `commands.py`:

```python
from .lifecycle import AppLifecycleHookHandler, AppLifecycleHookHandlerReference
```

Add a private list, a public tuple property, and an optional `handler` argument:

```python
    _app_lifecycle_hook_handlers: list[AppLifecycleHookHandlerReference] = field(
        default_factory=list,
        init=False,
    )

    @property
    def app_lifecycle_hook_handlers(self) -> tuple[AppLifecycleHookHandlerReference, ...]:
        return tuple(self._app_lifecycle_hook_handlers)

    def register_app_lifecycle_hook(
        self,
        *,
        hook_id: str,
        signal_name: str,
        handler: AppLifecycleHookHandler | None = None,
    ) -> None:
        if any(
            descriptor.hook_id == hook_id for descriptor in self._app_lifecycle_hook_descriptors
        ):
            raise ValueError("app lifecycle hook id is already registered.")
        descriptor = AppLifecycleHookDescriptor(
            hook_id=hook_id,
            hook_plugin_id=self.plugin_id,
            signal_name=signal_name,
        )
        handler_ref = None
        if handler is not None:
            handler_ref = AppLifecycleHookHandlerReference(
                hook_id=descriptor.hook_id,
                hook_plugin_id=descriptor.hook_plugin_id,
                signal_name=descriptor.signal_name,
                handler=handler,
            )
        self._app_lifecycle_hook_descriptors.append(descriptor)
        if handler_ref is not None:
            self._app_lifecycle_hook_handlers.append(handler_ref)
```

Update `__init__.py` exports:

```python
from branespace.app.services.plugin_runtime.lifecycle import (
    AppLifecycleHookHandlerReference,
    AppLifecycleSignalContext,
)
```

Add both names to `__all__`.

- [ ] **Step 4: Run the focused tests and verify GREEN**

Run the same focused command from Step 2.

Expected: both tests pass.

---

### Task 2: Carry Handler References Through Runtime Loading Without Delivery

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`

- [ ] **Step 1: Write the failing tests**

Add these tests after `test_runtime_loading_imports_only_currently_activated_plugin_runtime`:

```python
    def test_runtime_loading_collects_lifecycle_handlers_without_delivering_them(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
            deliver_app_lifecycle_ready,
            load_plugin_runtime_providers,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            plugin_root = root / "plugins"
            plugin_dir = plugin_root / "activated"
            ready_marker = root / "ready-delivered.txt"
            write_runtime_module(
                plugin_dir,
                "activated_runtime",
                "\n".join(
                    [
                        "from pathlib import Path",
                        f"READY_MARKER = Path({str(ready_marker)!r})",
                        "",
                        "def on_ready(context):",
                        "    READY_MARKER.write_text(",
                        "        f'{context.hook_plugin_id}:{context.hook_id}:{context.signal_name}',",
                        "        encoding='utf-8',",
                        "    )",
                        "",
                        "def register(context):",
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

            result = load_plugin_runtime_providers(
                home=app_home,
                plugin_source_roots=(plugin_root,),
            )

            self.assertFalse(ready_marker.exists())
            self.assertEqual(result.plugin_results[0].state, PluginRuntimeLoadState.LOADED)
            self.assertEqual(len(result.app_lifecycle_hooks), 1)
            self.assertEqual(len(result.app_lifecycle_hook_handlers), 1)

            delivery = deliver_app_lifecycle_ready(result)

            self.assertEqual(delivery.delivered_count, 1)
            self.assertEqual(
                ready_marker.read_text(encoding="utf-8"),
                "ai.branespace.fixture.activated:startup:app.lifecycle.ready",
            )

    def test_runtime_loading_excludes_lifecycle_handlers_from_provider_validation_failures(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            PluginRuntimeLoadState,
        )

        result = runtime_result_for_single_activated_plugin(
            runtime_source="\n".join(
                [
                    "def on_ready(context):",
                    "    raise AssertionError('failed plugins must not be delivered')",
                    "",
                    "def register(context):",
                    "    context.register_app_lifecycle_hook(",
                    "        hook_id='startup',",
                    f"        signal_name={APP_LIFECYCLE_READY_SIGNAL!r},",
                    "        handler=on_ready,",
                    "    )",
                    "    context.provide_capability(",
                    "        provider_id='fixture.bad.default',",
                    "        capability_name='undeclared.capability',",
                    "        risk_class='low',",
                    "    )",
                    "",
                ]
            ),
            provides=("model.chat.infer",),
        )

        self.assertEqual(
            result.plugin_results[0].state,
            PluginRuntimeLoadState.FAILED_PROVIDER_VALIDATION,
        )
        self.assertEqual(result.app_lifecycle_hooks, ())
        self.assertEqual(result.app_lifecycle_hook_handlers, ())
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_collects_lifecycle_handlers_without_delivering_them \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_loading_excludes_lifecycle_handlers_from_provider_validation_failures
```

Expected: fail because `deliver_app_lifecycle_ready` is missing and `PluginRuntimeLoadingResult` does not carry handler references.

- [ ] **Step 3: Carry handler references through eligible runtime contributions**

Modify `RuntimeContribution`:

```python
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...]
```

Modify `PluginRuntimeLoadingResult`:

```python
    app_lifecycle_hook_handlers: tuple[AppLifecycleHookHandlerReference, ...] = ()
```

Update `load_runtime_contribution(...)` return type and all return tuples to include handler references. Successful return uses `context.app_lifecycle_hook_handlers`; failure and skipped returns use `()`.

Update `load_plugin_runtime_providers(...)` to unpack and pass handler references into `RuntimeContribution`.

Update `publish_runtime_contributions(...)` to return handler references next to descriptors:

```python
    app_lifecycle_hook_handlers = tuple(
        handler
        for contribution in eligible_contributions
        for handler in contribution.app_lifecycle_hook_handlers
    )
```

The returned tuple should become:

```python
tuple[
    list[PluginRuntimeLoadResult],
    ActiveCapabilityRegistry,
    tuple[AppLifecycleHookDescriptor, ...],
    tuple[AppLifecycleHookHandlerReference, ...],
]
```

On provider validation failure, return only hooks and handlers from eligible contributions.

Set `app_lifecycle_hook_handlers=app_lifecycle_hook_handlers` in `PluginRuntimeLoadingResult(...)`.

- [ ] **Step 4: Add a temporary minimal dispatcher to satisfy explicit delivery**

Extend `lifecycle.py` with a minimal dispatcher and diagnostics:

```python
from enum import StrEnum

from .dtos import APP_LIFECYCLE_READY_SIGNAL, AppLifecycleHookDescriptor


class AppLifecycleHookDeliveryState(StrEnum):
    DELIVERED = "delivered"
    SKIPPED_NO_HANDLER = "skipped_no_handler"
    FAILED = "failed"


@dataclass(frozen=True)
class AppLifecycleHookDeliveryResult:
    hook_id: str
    hook_plugin_id: str
    signal_name: str
    state: AppLifecycleHookDeliveryState
    detail: str


@dataclass(frozen=True)
class AppLifecycleSignalDeliveryResult:
    signal_name: str
    hook_results: tuple[AppLifecycleHookDeliveryResult, ...]

    @property
    def delivered_count(self) -> int:
        return sum(
            1 for result in self.hook_results
            if result.state is AppLifecycleHookDeliveryState.DELIVERED
        )

    @property
    def skipped_count(self) -> int:
        return sum(
            1 for result in self.hook_results
            if result.state is AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER
        )

    @property
    def failed_count(self) -> int:
        return sum(
            1 for result in self.hook_results
            if result.state is AppLifecycleHookDeliveryState.FAILED
        )


def deliver_app_lifecycle_ready(loading_result) -> AppLifecycleSignalDeliveryResult:
    return deliver_app_lifecycle_signal(
        signal_name=APP_LIFECYCLE_READY_SIGNAL,
        descriptors=loading_result.app_lifecycle_hooks,
        handlers=loading_result.app_lifecycle_hook_handlers,
    )
```

Add `deliver_app_lifecycle_signal(...)` in Task 3; for this task it may be implemented completely now if faster.

Update `__init__.py` to export:

```python
AppLifecycleHookDeliveryResult
AppLifecycleHookDeliveryState
AppLifecycleSignalDeliveryResult
deliver_app_lifecycle_ready
```

- [ ] **Step 5: Run the focused tests and verify GREEN**

Run the focused command from Step 2.

Expected: both tests pass and the marker file is written only after `deliver_app_lifecycle_ready(result)`.

---

### Task 3: Implement Deterministic, Isolated Dispatcher Diagnostics

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`
- Modify: `branespace/app/services/plugin_runtime/lifecycle.py`

- [ ] **Step 1: Write the failing dispatcher behavior tests**

Add these tests near the other direct app-service tests:

```python
    def test_deliver_app_lifecycle_ready_sorts_hooks_and_reports_skipped_descriptors(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDeliveryState,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[tuple[str, str, str]] = []

        def second(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        def first(context) -> None:
            calls.append((context.hook_plugin_id, context.hook_id, context.signal_name))

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="zeta",
                    hook_plugin_id="ai.branespace.fixture.z",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="beta",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="alpha",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="zeta",
                    hook_plugin_id="ai.branespace.fixture.z",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=second,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="alpha",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=first,
                ),
            ),
        )

        delivery = deliver_app_lifecycle_ready(result)

        self.assertEqual(
            calls,
            [
                (
                    "ai.branespace.fixture.a",
                    "alpha",
                    "app.lifecycle.ready",
                ),
                (
                    "ai.branespace.fixture.z",
                    "zeta",
                    "app.lifecycle.ready",
                ),
            ],
        )
        self.assertEqual(delivery.delivered_count, 2)
        self.assertEqual(delivery.skipped_count, 1)
        self.assertEqual(delivery.failed_count, 0)
        self.assertEqual(
            [
                (item.hook_plugin_id, item.hook_id, item.state)
                for item in delivery.hook_results
            ],
            [
                (
                    "ai.branespace.fixture.a",
                    "alpha",
                    AppLifecycleHookDeliveryState.DELIVERED,
                ),
                (
                    "ai.branespace.fixture.b",
                    "beta",
                    AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER,
                ),
                (
                    "ai.branespace.fixture.z",
                    "zeta",
                    AppLifecycleHookDeliveryState.DELIVERED,
                ),
            ],
        )

    def test_deliver_app_lifecycle_ready_isolates_handler_failures(self) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDeliveryState,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            deliver_app_lifecycle_ready,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        calls: list[str] = []

        def failing(context) -> None:
            calls.append(context.hook_id)
            raise RuntimeError("boom " + ("x" * 500))

        def succeeding(context) -> None:
            calls.append(context.hook_id)

        result = PluginRuntimeLoadingResult(
            plugin_results=(),
            active_capabilities=ActiveCapabilityRegistry(),
            app_lifecycle_hooks=(
                AppLifecycleHookDescriptor(
                    hook_id="fails",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
                AppLifecycleHookDescriptor(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                ),
            ),
            app_lifecycle_hook_handlers=(
                AppLifecycleHookHandlerReference(
                    hook_id="fails",
                    hook_plugin_id="ai.branespace.fixture.a",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=failing,
                ),
                AppLifecycleHookHandlerReference(
                    hook_id="succeeds",
                    hook_plugin_id="ai.branespace.fixture.b",
                    signal_name=APP_LIFECYCLE_READY_SIGNAL,
                    handler=succeeding,
                ),
            ),
        )

        delivery = deliver_app_lifecycle_ready(result)

        self.assertEqual(calls, ["fails", "succeeds"])
        self.assertEqual(delivery.delivered_count, 1)
        self.assertEqual(delivery.failed_count, 1)
        failed = delivery.hook_results[0]
        self.assertEqual(failed.state, AppLifecycleHookDeliveryState.FAILED)
        self.assertIn("RuntimeError: boom", failed.detail)
        self.assertLessEqual(len(failed.detail), 240)
        self.assertEqual(
            delivery.hook_results[1].state,
            AppLifecycleHookDeliveryState.DELIVERED,
        )
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_deliver_app_lifecycle_ready_sorts_hooks_and_reports_skipped_descriptors \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_deliver_app_lifecycle_ready_isolates_handler_failures
```

Expected: fail until full dispatcher behavior exists.

- [ ] **Step 3: Complete dispatcher implementation**

Implement in `lifecycle.py`:

```python
import inspect
from collections.abc import Iterable


def deliver_app_lifecycle_signal(
    *,
    signal_name: str,
    descriptors: Iterable[AppLifecycleHookDescriptor],
    handlers: Iterable[AppLifecycleHookHandlerReference],
) -> AppLifecycleSignalDeliveryResult:
    signal_name = validate_app_lifecycle_signal(signal_name)
    descriptors = tuple(
        sorted(
            (
                descriptor
                for descriptor in descriptors
                if descriptor.signal_name == signal_name
            ),
            key=lambda descriptor: (descriptor.hook_plugin_id, descriptor.hook_id),
        )
    )
    handlers_by_key = {
        lifecycle_hook_key(handler.hook_plugin_id, handler.hook_id, handler.signal_name): handler
        for handler in handlers
        if handler.signal_name == signal_name
    }
    results: list[AppLifecycleHookDeliveryResult] = []
    for descriptor in descriptors:
        key = lifecycle_hook_key(
            descriptor.hook_plugin_id,
            descriptor.hook_id,
            descriptor.signal_name,
        )
        handler_ref = handlers_by_key.get(key)
        if handler_ref is None:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.SKIPPED_NO_HANDLER,
                    "no process-local handler registered",
                )
            )
            continue
        if inspect.iscoroutinefunction(handler_ref.handler):
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    "async lifecycle hook handlers are not supported by this dispatcher",
                )
            )
            continue
        try:
            returned = handler_ref.handler(
                AppLifecycleSignalContext(
                    hook_id=descriptor.hook_id,
                    hook_plugin_id=descriptor.hook_plugin_id,
                    signal_name=descriptor.signal_name,
                )
            )
            if inspect.isawaitable(returned):
                close = getattr(returned, "close", None)
                if callable(close):
                    close()
                results.append(
                    delivery_result(
                        descriptor,
                        AppLifecycleHookDeliveryState.FAILED,
                        "async lifecycle hook handlers are not supported by this dispatcher",
                    )
                )
            else:
                results.append(
                    delivery_result(
                        descriptor,
                        AppLifecycleHookDeliveryState.DELIVERED,
                        "delivered",
                    )
                )
        except Exception as exc:
            results.append(
                delivery_result(
                    descriptor,
                    AppLifecycleHookDeliveryState.FAILED,
                    bounded_exception_detail(exc),
                )
            )
    return AppLifecycleSignalDeliveryResult(
        signal_name=signal_name,
        hook_results=tuple(results),
    )


def lifecycle_hook_key(
    hook_plugin_id: str,
    hook_id: str,
    signal_name: str,
) -> tuple[str, str, str]:
    return (
        require_non_empty("hook_plugin_id", hook_plugin_id),
        require_non_empty("hook_id", hook_id),
        validate_app_lifecycle_signal(signal_name),
    )


def delivery_result(
    descriptor: AppLifecycleHookDescriptor,
    state: AppLifecycleHookDeliveryState,
    detail: str,
) -> AppLifecycleHookDeliveryResult:
    return AppLifecycleHookDeliveryResult(
        hook_id=descriptor.hook_id,
        hook_plugin_id=descriptor.hook_plugin_id,
        signal_name=descriptor.signal_name,
        state=state,
        detail=bounded_detail(detail),
    )


def bounded_exception_detail(exc: Exception) -> str:
    return bounded_detail(f"{type(exc).__name__}: {exc}")


def bounded_detail(detail: str, *, limit: int = 240) -> str:
    if len(detail) <= limit:
        return detail
    return detail[: limit - 3] + "..."
```

- [ ] **Step 4: Run focused dispatcher tests and verify GREEN**

Run the focused command from Step 2.

Expected: both tests pass.

---

### Task 4: Verify Existing Runtime Inspection Remains Descriptor-Only

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`

- [ ] **Step 1: Write the failing regression test if needed**

If Task 2 or Task 3 accidentally leaks handlers into inspection, add this test near `test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers`:

```python
    def test_runtime_inspection_from_loading_result_does_not_expose_lifecycle_handlers(
        self,
    ) -> None:
        from branespace.app.services.plugin_runtime import (
            APP_LIFECYCLE_READY_SIGNAL,
            AppLifecycleHookDescriptor,
            AppLifecycleHookHandlerReference,
            PluginRuntimeLoadingResult,
            runtime_inspection_from_loading_result,
        )
        from branespace.kernel.services.capabilities.registry import ActiveCapabilityRegistry

        def on_ready(context) -> None:
            raise AssertionError("inspection must not deliver lifecycle hooks")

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

        inspection = runtime_inspection_from_loading_result(
            loading_result,
            source_roots=(Path("/fixture/plugins"),),
        )

        self.assertEqual(inspection.app_lifecycle_hook_count, 1)
        self.assertEqual(
            inspection.app_lifecycle_hooks[0].hook_plugin_id,
            "ai.branespace.fixture.startup",
        )
        self.assertFalse(hasattr(inspection.app_lifecycle_hooks[0], "handler"))
```

- [ ] **Step 2: Run the focused inspection tests**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_summarizes_diagnostics_and_providers \
  tests.test_plugin_runtime_loading.PluginRuntimeLoadingTests.test_runtime_inspection_from_loading_result_does_not_expose_lifecycle_handlers
```

Expected: pass after the dispatcher implementation.

- [ ] **Step 3: Run the whole runtime loading test module**

Run:

```bash
/Users/ivansivak/dev/projects/branespace/.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: all runtime loading tests pass.

---

### Task 5: Final Verification And Implementation Commit

**Files:**
- Verify all modified files.

- [ ] **Step 1: Inspect changed files**

Run:

```bash
git diff -- branespace/app/services/plugin_runtime/lifecycle.py \
  branespace/app/services/plugin_runtime/commands.py \
  branespace/app/services/plugin_runtime/__init__.py \
  tests/test_plugin_runtime_loading.py
```

Expected: changes are scoped to app-service runtime loading/delivery and tests.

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
would reformat no files
```

`git diff --check` should produce no output and exit 0.

- [ ] **Step 3: Commit implementation**

Run:

```bash
git add branespace/app/services/plugin_runtime/lifecycle.py \
  branespace/app/services/plugin_runtime/commands.py \
  branespace/app/services/plugin_runtime/__init__.py \
  tests/test_plugin_runtime_loading.py
git commit -m "Add app lifecycle ready dispatcher"
```

Expected: commit succeeds on `codex/app-lifecycle-ready-delivery-adr`.

---

## Self-Review

- ADR-019 coverage: this plan implements handler references, explicit process-local delivery, deterministic ordering, failure isolation, diagnostic results, and non-delivery during runtime loading/inspection.
- ADR-019 deferred items: ASGI lifespan wiring, runtime generation ids, HTTP diagnostic fields, durable events, background workers, retries, provider routing, settings, permissions, and frontend are intentionally excluded.
- Entropy check: all production changes stay inside `branespace/app/services/plugin_runtime`; no kernel, data-layer, HTTP, server, or plugin source-catalog behavior is broadened.
- TDD check: every production behavior begins with a failing `unittest` command before implementation.
