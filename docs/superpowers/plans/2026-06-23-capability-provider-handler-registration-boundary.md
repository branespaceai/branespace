# Capability Provider Handler Registration Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-031 Option B: process-local provider handler registration with read-only diagnostics and no provider invocation.

**Architecture:** Extend plugin runtime registration so activated runtime plugins may stage optional callable handler references for provider descriptors they own. Keep callables process-local in `branespace/app/services/plugin_runtime`, expose only boolean/id diagnostics through existing runtime inspection and HTTP projections, and leave ADR-030 invocation preflight states unchanged.

**Tech Stack:** Python dataclasses, existing runtime loading pipeline, existing plugin runtime inspection HTTP projection, unittest, ruff.

---

### Task 1: Runtime Handler Registration Tests

**Files:**
- Modify: `tests/test_plugin_runtime_loading.py`

- [x] **Step 1: Write failing runtime tests**

Add tests proving:

```python
def test_runtime_loading_stages_provider_handler_without_invoking_it(self) -> None:
    result = runtime_result_for_single_activated_plugin(
        runtime_source="\n".join(
            [
                "def handle(*args, **kwargs):",
                "    raise AssertionError('provider handler must not be invoked')",
                "",
                "def register(context):",
                "    context.provide_capability(",
                "        provider_id='fixture.chat.default',",
                "        capability_name='model.chat.infer',",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            ]
        ),
        provides=("model.chat.infer",),
        risk_class="low",
    )

    self.assertEqual(result.provider_handler_count, 1)
    self.assertEqual(
        tuple(handler.provider_id for handler in result.provider_handlers),
        ("fixture.chat.default",),
    )
    self.assertEqual(result.plugin_results[0].provider_handler_ids, ("fixture.chat.default",))
```

Add tests for handlerless providers, undeclared provider handler mismatch, capability mismatch, duplicate handler ids, runtime inspection handler booleans, and handler diagnostics not exposing callable objects.

- [x] **Step 2: Run runtime tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: failures because `provide_capability(..., handler=...)`, `provider_handlers`, `provider_handler_count`, and `provider_handler_ids` do not exist.

### Task 2: Runtime Handler Registration Implementation

**Files:**
- Modify: `branespace/app/services/plugin_runtime/dtos.py`
- Modify: `branespace/app/services/plugin_runtime/commands.py`
- Modify: `branespace/app/services/plugin_runtime/__init__.py`

- [x] **Step 1: Add process-local handler DTOs**

Add under app-service runtime code:

```python
ProviderHandler = Callable[..., Any]

@dataclass(frozen=True)
class ProviderHandlerReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    handler: ProviderHandler
```

Keep handler references out of kernel and out of HTTP contract DTOs.

- [x] **Step 2: Extend runtime load diagnostics**

Add non-callable fields:

```python
PluginRuntimeLoadResult.provider_handler_ids: tuple[str, ...] = ()
ActiveProviderInspectionResult.handler_registered: bool = False
PluginRuntimeInspectionResult.provider_handler_count: int = 0
PluginRuntimeLoadingResult.provider_handlers: tuple[ProviderHandlerReference, ...] = ()
```

- [x] **Step 3: Extend `RuntimeRegistrationContext.provide_capability`**

Add optional `handler` input. It should append the descriptor exactly as before and append a matching `ProviderHandlerReference` only when `handler is not None`.

- [x] **Step 4: Validate handlers during runtime loading**

Implement validation that fails only the offending plugin with `failed_provider_validation` when:

- a handler has no matching staged provider descriptor;
- a handler capability does not match the provider descriptor;
- duplicate handlers target the same provider id.

Non-callable handler values supplied through public context construction should fail entrypoint/runtime validation before publication.

- [x] **Step 5: Run runtime tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading
```

Expected: all runtime loading tests pass.

### Task 3: HTTP Projection And System Probe Tests

**Files:**
- Modify: `tests/test_http_plugins.py`
- Modify: `tests/test_system_provider_probe_plugin.py`
- Modify: `plugins/system.provider_probe/provider_probe.py`

- [x] **Step 1: Write failing HTTP and probe tests**

Update HTTP runtime inspection expectations to include:

```python
"provider_handler_count": 1,
"provider_handler_ids": ["fixture.chat.default"],
"handler_registered": True,
```

Add a system provider probe test proving the repo-local provider registers a handler and runtime inspection reports `handler_registered` true without invoking the handler.

- [x] **Step 2: Run tests to verify RED**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_plugins tests.test_system_provider_probe_plugin
```

Expected: failures because projections and system probe handler registration do not exist.

- [x] **Step 3: Update system provider probe**

Change `plugins/system.provider_probe/provider_probe.py` so `provide_capability(...)` receives a minimal handler:

```python
def observe_handler(*_args, **_kwargs):
    return {"probe": "system.provider_probe"}
```

Do not invoke the handler anywhere in tests or runtime loading.

### Task 4: Projection Implementation

**Files:**
- Modify: `branespace/surfaces/http/contracts/plugins.py`
- Modify: `branespace/app/server/plugin_runtime.py`

- [x] **Step 1: Add non-callable HTTP projection fields**

Add:

```python
PluginRuntimeLoadProjection.provider_handler_ids: tuple[str, ...] = ()
ActiveProviderRuntimeProjection.handler_registered: bool = False
PluginRuntimeInspectionProjection.provider_handler_count: int
```

- [x] **Step 2: Project handler diagnostics**

Map runtime inspection DTOs to HTTP projections. Do not project callable objects, handler names, function reprs, or module paths.

- [x] **Step 3: Run HTTP/probe tests to verify GREEN**

Run:

```bash
.venv/bin/python -m unittest tests.test_http_plugins tests.test_system_provider_probe_plugin
```

Expected: all HTTP and system provider probe tests pass.

### Task 5: ADR Status, Architecture Guards, And Verification

**Files:**
- Modify: `docs/adr/ADR-031-capability-provider-handler-registration-boundary.md`
- Modify: `tests/test_architecture.py`

- [x] **Step 1: Mark ADR accepted**

Change ADR-031 status from:

```text
Proposed
```

to:

```text
Accepted
```

- [x] **Step 2: Add architecture guard**

Add tests preventing provider handler references/callables from entering kernel, data-layer, event stores, mutation command services, or top-level `plugins` imports. Allow HTTP contracts to expose only `handler_registered`, `provider_handler_count`, and `provider_handler_ids`.

- [x] **Step 3: Run targeted verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_runtime_loading tests.test_http_plugins tests.test_system_provider_probe_plugin tests.test_capability_invocation_preflight tests.test_architecture
```

Expected: targeted tests pass and ADR-030 preflight still does not invoke provider handlers.

- [x] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all tests and quality checks pass.

- [x] **Step 5: Commit implementation**

Run:

```bash
git add -A
git commit -m "Add provider handler registration boundary"
```

Expected: commit contains ADR-031 implementation, tests, plan, and accepted ADR status only.
