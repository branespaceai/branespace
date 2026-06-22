# Capability Provider Routing Boundary Design

Date: 2026-06-22

## Status

Review draft. Recommends ADR-028 Option B.

## Goal

Make provider selection explicit before provider invocation exists.

The next slice should add a read-only diagnostic that asks which active provider
would satisfy a capability request, if any, without invoking providers,
mutating state, creating permission grants, or changing broker decisions.

## Recommendation

Implement ADR-028 Option B: a deterministic kernel route policy plus a
transport-neutral app-service query and CLI diagnostic.

Do not add durable provider defaults, HTTP routes, invocation, request schemas,
grant mutation, or marketplace trust enforcement in this slice.

## Why This Is The Next Slice

ADR-027 made permission decisions inspectable, but provider selection is still
implicit inside `PermissionBroker` through
`ActiveCapabilityRegistry.descriptor_for(capability_name)`.

That is safe for a diagnostic broker decision, but it is not a sufficient
execution boundary. Before a provider can be invoked, branespace needs an
explicit step that can say:

```text
no provider
selected provider
ambiguous provider set
invalid explicit provider id
provider id exists but for a different capability
```

This keeps future invocation from inheriting hidden first-wins behavior.

## Design Summary

Add a kernel route request and decision model over `ActiveCapabilityRegistry`.

The policy input should be:

```python
CapabilityRouteRequest(
    capability_name: str,
    provider_id: str | None = None,
)
```

The policy output should include:

- route state;
- reason;
- capability name;
- requested provider id, if supplied;
- provider count for the requested capability;
- selected provider descriptor, when selected;
- matching provider descriptors, bounded for diagnostics.

The route states should be:

- `none`
- `selected`
- `ambiguous`
- `invalid_provider`
- `capability_mismatch`

## Routing Rules

The first routing policy should be intentionally boring:

```text
zero providers for capability
-> none

one provider for capability, no explicit provider id
-> selected

multiple providers for capability, no explicit provider id
-> ambiguous

explicit provider id exists and provides requested capability
-> selected

explicit provider id does not exist
-> invalid_provider

explicit provider id exists for another capability
-> capability_mismatch
```

The policy must not select the first provider by source-root order, filesystem
order, runtime load order, activation sequence, install sequence, plugin id
sorting, or provider id sorting.

The policy must not fan out to all matching providers. Fan-out belongs to a
future explicit aggregate or broadcast contract kind, not ordinary capability
routing.

## App-Service Query

Add a read-only query, likely under a new capability-routing service package or
near existing capability app services:

```python
inspect_capability_route(
    *,
    home: Path | None,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityRouteInspectionResult
```

The query should:

1. validate capability name and optional provider id;
2. resolve the home path without initializing it;
3. report a missing database without creating one;
4. call existing runtime loading for activated plugins using supplied source
   roots;
5. pass `runtime_result.active_capabilities` to the kernel route policy;
6. return a bounded inspection DTO.

The query is not a command and should not pass through command admission.

## Result Shape

The app-service DTO should include:

- `app_home: Path`
- `database_error: str | None`
- `runtime_lifecycle_error: str | None`
- `runtime_activation_error: str | None`
- `runtime_failed_import_count: int`
- `runtime_failed_entrypoint_count: int`
- `runtime_failed_provider_validation_count: int`
- `source_error_count: int`
- `source_conflict_count: int`
- `capability_name: str`
- `requested_provider_id: str | None`
- `route_available: bool`
- `route_state: str | None`
- `reason: str | None`
- `provider_count: int`
- `selected_provider_id: str | None`
- `selected_provider_plugin_id: str | None`
- `selected_capability_name: str | None`
- `selected_risk_class: str | None`
- `providers: tuple[CapabilityRouteProviderResult, ...]`

Each provider result should include:

- provider id;
- provider plugin id;
- capability name;
- risk class.

If database or runtime state is unavailable, `route_available` should be
`False` and the query should avoid fabricating a route decision.

## CLI Shape

Add:

```bash
branespace capability-routes inspect \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id:

```bash
branespace capability-routes inspect \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The output should be deterministic key/value text:

```text
Branespace home: /path/to/home
Capability route: selected
capability: system.provider_probe.observe
requested_provider_id: none
reason: exactly one provider matched capability.
provider_count: 1
selected_provider_id: ai.branespace.system.provider_probe.default
selected_provider_plugin_id: ai.branespace.system.provider_probe
selected_capability: system.provider_probe.observe
selected_risk_class: low
```

Route states and expected unavailable diagnostics should exit 0. Invalid input
should exit non-zero.

## Runtime Behavior

The query may call the existing runtime-loading service because active
providers exist only after runtime loading.

It must not:

- mount or start plugin runtime state;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- invoke providers;
- append events;
- read, create, update, or delete permission grants;
- persist provider route decisions.

## Relationship To Permission Decisions

This slice should not change `PermissionBroker`.

ADR-027 can continue to deny ambiguous provider sets because no selected
provider is supplied to broker policy. A later invocation ADR can change the
permission broker input to accept a selected provider descriptor, but ADR-028
should not take that step.

Future invocation pipeline:

```text
route selection
-> permission decision for selected provider
-> provider invocation
-> durable event/job/run/move result
```

## Probe Dogfood Path

The primary dogfood path should use the real repo-local source root:

```text
plugins/
```

and the real first-party provider probe:

```text
ai.branespace.system.provider_probe
```

When installed, enabled, activated, and runtime-loaded, inspecting
`system.provider_probe.observe` should return `selected` with provider id:

```text
ai.branespace.system.provider_probe.default
```

Multiple-provider and mismatch behavior should be tested with temporary plugin
fixtures, not by changing the checked-in probe plugin.

## Boundaries

ADR-028 must not add:

- provider invocation;
- provider callable registration;
- provider request schemas;
- durable provider defaults;
- provider route mutation commands;
- permission broker changes;
- permission grants, prompts, revocation, scopes, or expiration;
- command admission for route inspection;
- generic command dispatch;
- plugin runtime command APIs;
- generic event appending;
- HTTP endpoints;
- HTTP mutation;
- settings writes or validators;
- migrations;
- frontend work;
- background workers;
- jobs, runs, or moves;
- new checked-in provider or caller plugins;
- marketplace signing, sandboxing, or provenance enforcement.

The query must not hand raw stores, database connections, service locators,
provider routers, permission mutators, or direct plugin implementation objects
to plugin runtime code.

## Implementation Units

Expected future implementation files:

- `branespace/kernel/domain/capability_routing.py`
  - Route request, route state, route decision, selected provider DTO.
- `branespace/kernel/services/capabilities/routing.py`
  - Deterministic route policy over `ActiveCapabilityRegistry`.
- `branespace/app/services/capability_routes/queries.py`
  - Transport-neutral route inspection query.
- `branespace/app/services/capability_routes/dtos.py`
  - Inspection result DTOs.
- `branespace/app/services/capability_routes/__init__.py`
  - Public app-service exports.
- `branespace/app/cli/main.py`
  - `capability-routes inspect` command and formatting.
- `tests/test_capability_route_policy.py`
  - Kernel route policy tests.
- `tests/test_capability_route_inspection.py`
  - App-service runtime dogfood and fixture tests.
- `tests/test_cli.py`
  - CLI output and exit behavior.
- `tests/test_architecture.py`
  - Existing boundary protections remain in force.

## Testing Checklist

Implementation should prove:

1. route policy validates capability name and optional provider id;
2. missing home/database does not create a database;
3. no provider returns `none`;
4. provider probe returns `selected`;
5. selected provider includes provider id, plugin id, capability name, and risk
   class;
6. two distinct providers for one capability return `ambiguous`;
7. explicit provider id resolves ambiguity;
8. unknown explicit provider id returns `invalid_provider`;
9. provider id for a different capability returns `capability_mismatch`;
10. duplicate provider ids still fail runtime provider validation;
11. route inspection appends no events;
12. route inspection does not read or mutate permission grants;
13. route inspection does not change plugin lifecycle state;
14. route inspection does not trigger lifecycle delivery or observations;
15. CLI outputs deterministic `selected`, `none`, `ambiguous`,
    `invalid_provider`, `capability_mismatch`, and unavailable states;
16. CLI exits 0 for route states and expected unavailable diagnostics;
17. CLI exits non-zero for invalid input;
18. HTTP remains unchanged and read-only;
19. architecture tests still guard plugin import and runtime boundaries.

## Open Follow-Ups

These should remain out of ADR-028 but are likely next architectural pressure
points:

- selected-provider permission decision input;
- first inert provider invocation contract;
- durable route defaults with explicit scope;
- aggregate/broadcast capability contract kind;
- plugin trust tiers and sandbox runtime strategy;
- marketplace provenance and signing policy.
