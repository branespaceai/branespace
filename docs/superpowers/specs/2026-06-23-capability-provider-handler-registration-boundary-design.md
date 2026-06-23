# Capability Provider Handler Registration Boundary Design

Date: 2026-06-23

## Status

Draft. Mirrors ADR-031 Option B.

## Goal

Add process-local provider handler registration to plugin runtime loading
without invoking providers.

The implementation should let activated runtime plugins stage a handler for a
provider descriptor they own, validate the handler/descriptor relationship, and
expose only non-callable diagnostics.

## Recommended Option

Implement ADR-031 Option B: process-local provider handler registration.

Do not implement provider invocation, request schemas, response schemas, HTTP
mutation, durable invocation events, jobs/runs/moves, sandboxing, or provider
routing defaults.

## Runtime API Shape

Extend `RuntimeRegistrationContext.provide_capability`:

```python
def provide_capability(
    self,
    *,
    provider_id: str,
    capability_name: str,
    risk_class: RiskClass | str,
    handler: ProviderHandler | None = None,
) -> None:
    ...
```

Add an app-service runtime handler reference:

```python
ProviderHandler = Callable[..., Any]

@dataclass(frozen=True)
class ProviderHandlerReference:
    provider_id: str
    provider_plugin_id: str
    capability_name: str
    handler: ProviderHandler
```

Keep this type under `branespace/app/services/plugin_runtime`, not in
`kernel`.

## Runtime Loading Changes

Add handler staging to:

```text
RuntimeRegistrationContext
RuntimeContribution
PluginRuntimeLoadingResult
publish_runtime_contributions(...)
runtime_inspection_from_loading_result(...)
```

The active capability registry remains descriptor-only. It should not store
handler callables.

Validation rules:

- handler must be callable;
- handler provider plugin id must equal the activated plugin id;
- handler provider id and capability name must match a staged provider
  descriptor from the same plugin;
- duplicate handler references for the same provider id are invalid;
- invalid handler/descriptor relationships fail only the offending plugin with
  `failed_provider_validation`.

Provider descriptors without handlers remain valid.

## Diagnostics

Add non-callable diagnostics:

```text
PluginRuntimeLoadingResult.provider_handlers
PluginRuntimeInspectionResult.provider_handler_count
ActiveProviderInspectionResult.handler_registered
PluginRuntimeLoadResult.provider_handler_ids
PluginRuntimeInspectionProjection.provider_handler_count
ActiveProviderRuntimeProjection.handler_registered
PluginRuntimeLoadProjection.provider_handler_ids
```

Names may be adjusted to fit local conventions, but diagnostics must never
expose callable objects or function names.

`handler_registered` means only that a callable was staged and validated for
the active provider. It is not an invocation readiness guarantee.

## System Probe Update

Update `plugins/system.provider_probe/provider_probe.py`:

```python
def observe_handler(*_args, **_kwargs):
    return {"probe": "system.provider_probe"}


def register(context):
    context.provide_capability(
        provider_id="ai.branespace.system.provider_probe.default",
        capability_name="system.provider_probe.observe",
        risk_class="low",
        handler=observe_handler,
    )
```

Tests must prove runtime loading and inspection do not call `observe_handler`.
The signature is intentionally not a contract.

## ADR-030 Preflight

Do not change ADR-030 preflight states in this implementation.

Invocation preflight remains command-and-admission based. ADR-031 handler
presence diagnostics are available for the future provider invocation ADR, but
this slice does not redefine `ready`.

## CLI And HTTP

No new CLI command is required.

Existing read-only runtime inspection may gain new fields for handler presence.
Existing read-only HTTP runtime inspection may project the same fields.

HTTP must remain read-only. No HTTP route may invoke a provider handler.

## Testing Strategy

Implementation tests should cover:

1. `provide_capability(..., handler=callable)` stages a handler reference.
2. Runtime loading does not invoke staged handlers.
3. Runtime inspection reports handler count and per-provider
   `handler_registered`.
4. HTTP runtime inspection reports only handler presence diagnostics.
5. Handlerless providers remain valid and inspectable.
6. System provider probe registers a handler and remains inert.
7. Source-only and inactive plugins do not register handlers.
8. Handler for undeclared provider fails provider validation.
9. Handler for another plugin's provider id fails provider validation.
10. Handler capability mismatch fails provider validation.
11. Duplicate handler for one provider id fails provider validation.
12. Provider duplicate validation remains unchanged.
13. No events, grants, lifecycle mutations, observations, or handler calls
    occur during runtime load, runtime inspection, HTTP inspection, or
    ADR-030 preflight.
14. Architecture tests keep handler callables out of kernel, data-layer,
    surfaces/http contracts except non-callable projections, event stores,
    mutation commands, and top-level `plugins` imports.

## Deferred Decisions

ADR-031 intentionally defers:

- provider invocation command;
- provider request schema;
- provider response schema;
- handler signature;
- sync versus async execution;
- timeout and cancellation;
- retry and idempotency;
- provider exception mapping;
- durable invocation events;
- jobs/runs/moves placement;
- HTTP authority and CSRF policy;
- plugin trust tiers and sandboxing.
