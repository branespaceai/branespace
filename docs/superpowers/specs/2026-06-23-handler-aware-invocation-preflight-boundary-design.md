# Handler-Aware Invocation Preflight Boundary Design

Date: 2026-06-23

## Status

Draft

## ADR

ADR-032: Handler-Aware Invocation Preflight Boundary

## Problem

ADR-030 invocation preflight currently returns `ready` when command admission
allows the reserved invocation command and ADR-029 capability admission returns
`admitted`. ADR-031 added provider handler registration, so that definition is
now incomplete. An admitted selected provider may still have no process-local
handler to execute.

The next design slice should make `ready` mean:

```text
command allowed + route/permission admitted + selected provider has handler
```

It must remain read-only and must not invoke provider code.

## Recommended Option

Use Option B from ADR-032: handler-aware read-only invocation preflight.

Add one state:

```text
handler_missing
```

Use it only when command admission allows, capability admission is `admitted`,
and the selected provider lacks a validated process-local handler.

## Goals

- Preserve ADR-030 command admission as the outer gate.
- Preserve ADR-029 admission semantics as route and selected-provider
  permission only.
- Compose ADR-031 handler diagnostics into invocation preflight readiness.
- Keep provider handler callables process-local and out of DTOs, CLI output,
  HTTP contracts, events, SQL, and logs.
- Avoid duplicate runtime loading while computing admission and handler
  readiness.
- Keep the CLI diagnostic deterministic and script-inspectable.

## Non-Goals

- Provider invocation.
- Provider request or response schemas.
- Provider exception mapping.
- Provider timeout, cancellation, retry, async, or concurrency policy.
- Durable invocation records or events.
- Jobs, runs, or moves.
- HTTP mutation.
- Runtime plugin command APIs.
- Provider routing defaults.
- Permission grant mutation.
- Plugin lifecycle mutation.
- Settings validation or writes.
- Frontend or shell UI.

## Design

### State Model

`CapabilityInvocationPreflightInspectionResult.preflight_state` should support:

- `command_denied`
- `unavailable`
- `not_routed`
- `admission_denied`
- `handler_missing`
- `ready`

Ordering:

```text
command denied
-> command_denied

command allowed + admission unavailable
-> unavailable

command allowed + admission not_routed
-> not_routed

command allowed + admission denied
-> admission_denied

command allowed + admission admitted + selected provider missing handler
-> handler_missing

command allowed + admission admitted + selected provider handler registered
-> ready
```

This ordering matters. Permission denial should not become `handler_missing`.
If a high-risk provider lacks a grant and lacks a handler, the result remains
`admission_denied`. If a grant is later added, the result may then become
`handler_missing`.

### Result Fields

Add sanitized diagnostics to invocation preflight results:

```python
handler_ready: bool | None
selected_provider_handler_registered: bool | None
provider_handler_count: int
```

Extend provider diagnostics with:

```python
handler_registered: bool
```

Meanings:

- `handler_ready`: true only when the selected provider is admitted and has a
  validated handler.
- `selected_provider_handler_registered`: true or false when there is a selected
  provider and handler diagnostics are available; otherwise `None`.
- `provider_handler_count`: count of validated provider handlers in the runtime
  snapshot.
- per-provider `handler_registered`: whether that provider has a validated
  handler.

For `command_denied`, do not resolve home or load runtime. Use:

```text
handler_ready = None
selected_provider_handler_registered = None
provider_handler_count = 0
providers = ()
```

For `unavailable` and `not_routed`, selected-handler fields should be `None`.

For `admission_denied`, selected-handler diagnostics may be present, but
`handler_ready` must be false.

For `handler_missing`, `handler_ready` is false and
`selected_provider_handler_registered` is false.

For `ready`, both are true.

### Runtime Loading Reuse

Do not call `load_plugin_runtime_providers(...)` once for admission and again
for handler readiness. Runtime loading is diagnostic, but it imports activated
runtime modules. Loading twice could duplicate import-time staging effects in
fixtures or future runtimes.

Preferred implementation shape:

1. Refactor the admission app service enough to preserve the runtime loading
   snapshot or sanitized handler diagnostics while computing admission.
2. Return those diagnostics through an internal app-service result or through
   bounded provider diagnostics.
3. Let invocation preflight map those diagnostics into handler readiness.

Admission state must not depend on handler presence. If `CapabilityAdmission*`
DTOs gain `handler_registered`, that field is diagnostic only and must not
alter `admission_state`, `admission_reason`, route state, or permission
decision.

### CLI Output

Update `branespace capability-invocations preflight` output with deterministic
handler diagnostics:

```text
handler_ready: yes|no|unknown
selected_provider_handler_registered: yes|no|unknown
provider_handler_count: <int>
```

Provider rows should include a simple handler flag if provider diagnostics are
already printed.

Do not add `--command-origin`. Command origin remains supplied by trusted CLI
composition as `local.cli`.

### Boundaries

The preflight service may consume sanitized handler diagnostics from
`branespace.app.services.plugin_runtime`, but it must not import or expose:

- `ProviderHandler`
- `ProviderHandlerReference`
- handler callables
- runtime module names
- function names
- function reprs
- top-level `plugins` modules

Architecture tests should guard this.

No HTTP changes are required for ADR-032. Existing HTTP runtime inspection is
read-only and already exposes handler diagnostics from ADR-031. HTTP mutation
remains out of scope.

## Test Plan

Add focused tests in `tests/test_capability_invocation_preflight.py`:

- repo-local provider probe plus caller probe returns `ready` because the
  provider probe registers a handler;
- fixture provider without handler plus caller returns `handler_missing` when
  low-risk admission allows;
- high-risk provider without grant returns `admission_denied`, not
  `handler_missing`;
- after granting high-risk permission, the same provider without handler
  returns `handler_missing`;
- explicit provider disambiguation still works, then applies handler readiness;
- multiple providers without explicit provider remain `not_routed`;
- unknown explicit provider remains `not_routed`;
- command denial still short-circuits before home creation or runtime loading;
- missing database and runtime failures remain `unavailable`;
- preflight does not invoke a handler that raises if called;
- preflight appends no events, changes no lifecycle state, and changes no
  grants;
- preflight does not trigger app lifecycle observations.

Update CLI tests in `tests/test_cli.py` for the new output fields and
`handler_missing` state.

Update architecture tests so invocation preflight cannot import provider
handler callable/reference types or top-level `plugins`.

## Verification

Targeted verification:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_preflight \
  tests.test_cli \
  tests.test_architecture
```

Full verification:

```bash
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

## Implementation Notes

Keep the implementation boring:

- Add fields with defaults where that minimizes test churn for unrelated
  constructors.
- Prefer helper functions that map existing admission/runtime diagnostics over
  new service families.
- Do not introduce enums unless the surrounding code already uses strings for
  these states.
- Preserve existing CLI output order as much as possible, appending handler
  diagnostics near selected provider and provider-count details.
- Keep failures fail-closed and explanatory.

## Review Checklist

- No provider handler invocation.
- No request/response schema design.
- No durable events or tables.
- No jobs/runs/moves.
- No HTTP mutation.
- No command policy expansion.
- No direct imports from top-level `plugins/`.
- No provider handler callable/reference escapes from plugin runtime internals.
