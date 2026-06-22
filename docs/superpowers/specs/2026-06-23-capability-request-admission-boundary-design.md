# Capability Request Admission Boundary Design

Date: 2026-06-23

## Status

Approved. Mirrors ADR-029 Option B.

## Goal

Add the last read-only gate before provider invocation: a diagnostic that asks
whether a caller would be admitted to request a capability from the selected
active provider.

The new diagnostic should compose ADR-028 route selection with permission
policy while still refusing to invoke providers, register provider callables,
mutate grants, append events, or expose HTTP.

## Recommendation

Implement ADR-029 Option B: a selected-provider admission boundary exposed
through a transport-neutral app-service query and CLI diagnostic.

Do not add provider callables, request schemas, invocation, durable provider
defaults, HTTP routes, command admission, jobs/runs/moves, or grant mutation in
this slice.

## Why This Is The Next Slice

After ADR-028, branespace can explicitly route a capability request to a
selected active provider. After ADR-027, it can inspect permission decisions,
but the existing broker still performs its own implicit unambiguous-provider
lookup.

Before provider invocation exists, the system needs a joined gate:

```text
route selection
-> selected-provider permission policy
-> admission result
```

This avoids two failure modes:

- invoking a selected provider without policy admission;
- disambiguating a provider in routing, then letting permission policy ignore
  that selection and deny or evaluate a different implicit provider path.

## Design Summary

Add a selected-provider permission policy entrypoint and a read-only admission
inspection query.

The kernel permission boundary should keep existing `PermissionBroker.decide`
behavior intact and add a narrow selected-provider method:

```python
PermissionBroker.decide_for_provider(
    request: PermissionRequest,
    provider: ActiveCapabilityProviderDescriptor,
) -> PermissionDecision
```

The new method should:

1. validate that the provider descriptor provides `request.capability_name`;
2. require the caller plugin to be active;
3. require the active caller to declare the requested capability;
4. allow when a durable grant matches caller, capability, and selected provider
   risk class;
5. allow low-risk selected providers without an explicit grant;
6. deny medium, high, critical, and physical risk classes without a grant.

It must not perform provider routing and must not invoke providers.

## App-Service Query

Add a read-only query in a new app-service package,
`branespace/app/services/capability_admissions/`:

```python
inspect_capability_admission(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityAdmissionInspectionResult
```

The query should:

1. validate caller plugin id, capability name, and optional provider id;
2. resolve the home path without initializing it;
3. report a missing database without creating one;
4. call existing runtime loading for activated plugins using supplied source
   roots;
5. fail unavailable on source errors, source conflicts, lifecycle errors,
   activation errors, import failures, entrypoint failures, or provider
   validation failures;
6. read durable permission grants;
7. call `CapabilityRoutePolicy.decide(...)`;
8. if route state is not `selected`, return `not_routed`;
9. if route state is `selected`, call selected-provider permission policy;
10. return a bounded, script-inspectable result.

The query is not a command and should not pass through command admission.

## Result Shape

The app-service DTO should include:

- `app_home: Path`
- `caller_plugin_id: str`
- `capability_name: str`
- `requested_provider_id: str | None`
- `database_error: str | None`
- `grant_read_error: str | None`
- `runtime_lifecycle_error: str | None`
- `runtime_activation_error: str | None`
- `runtime_failed_import_count: int`
- `runtime_failed_entrypoint_count: int`
- `runtime_failed_provider_validation_count: int`
- `source_error_count: int`
- `source_conflict_count: int`
- `admission_available: bool`
- `admission_state: str`
- `admission_reason: str | None`
- `route_state: str | None`
- `route_reason: str | None`
- `provider_count: int`
- `provider_omitted_count: int`
- `selected_provider_id: str | None`
- `selected_provider_plugin_id: str | None`
- `selected_capability_name: str | None`
- `selected_risk_class: str | None`
- `permission_allowed: bool | None`
- `permission_reason: str | None`
- `caller_active: bool`
- `caller_declares_capability: bool`
- `providers: tuple[CapabilityAdmissionProviderResult, ...]`

Admission states:

- `admitted`
- `denied`
- `not_routed`
- `unavailable`

`admission_available` should be `False` only when `admission_state` is
`unavailable`; otherwise it should be `True`.

Provider diagnostics should be bounded using the same cap shape as route
inspection and should report omitted count.

## CLI Shape

Add:

```bash
branespace capability-admissions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id:

```bash
branespace capability-admissions inspect \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The output should be deterministic key/value text:

```text
Branespace home: /path/to/home
Capability admission: admitted
reason: declared low-risk capability allowed.
caller_plugin_id: ai.branespace.system.caller_probe
capability: system.provider_probe.observe
requested_provider_id: none
route_state: selected
route_reason: exactly one provider matched capability.
provider_count: 1
provider_omitted_count: 0
selected_provider_id: ai.branespace.system.provider_probe.default
selected_provider_plugin_id: ai.branespace.system.provider_probe
selected_capability: system.provider_probe.observe
selected_risk_class: low
permission_allowed: yes
permission_reason: declared low-risk capability allowed.
caller_active: yes
caller_declares_capability: yes
```

For unavailable diagnostics:

```text
Capability admission: unavailable
reason: database unavailable (database missing)
```

For route failures:

```text
Capability admission: not_routed
reason: route ambiguous (capability has multiple active providers.)
```

Inspection states should exit 0. Invalid input should exit non-zero. Missing or
uninitialized home must not create a database.

## Runtime Behavior

The query may call existing runtime loading because active providers and active
caller requirements exist only after runtime loading.

It must not:

- mount or start plugin runtime;
- deliver `app.lifecycle.ready`;
- record runtime observations;
- call lifecycle hook handlers;
- register provider callables;
- invoke providers;
- append events;
- create, update, or revoke permission grants;
- persist admission decisions;
- touch HTTP or shell UI.

## Boundary Tests

Add or extend architecture tests so the admission inspection implementation
does not import:

- `branespace.surfaces.http`;
- top-level `plugins` or `plugins.*`;
- provider invocation modules or symbols, if any appear later;
- command admission or mutation command paths;
- permission grant mutation helpers;
- event appenders or concrete SQLite event stores.

The route and admission diagnostics may import app-service runtime loading and
read-only permission grant access from app services, but kernel permission and
routing policy must remain free of app, data-layer, HTTP, and plugin imports.

## Testing Requirements

Implementation tests should prove:

1. selected-provider broker policy keeps existing `decide(...)` behavior
   unchanged;
2. selected-provider policy denies descriptor/capability mismatch;
3. provider+caller probes produce `admitted` for the low-risk capability;
4. ambiguous routes without provider id produce `not_routed`;
5. explicit provider id disambiguates multi-provider admission;
6. invalid provider id produces `not_routed`;
7. provider id for another capability produces `not_routed`;
8. higher-risk selected providers deny without a grant;
9. higher-risk selected providers admit with a matching grant;
10. inactive caller denies when route is selected;
11. caller lacking a required capability denies when route is selected;
12. missing database reports unavailable without creating a database;
13. source errors and source conflicts report unavailable;
14. runtime failures report unavailable;
15. grant read failure reports unavailable;
16. inspection appends no events;
17. inspection mutates no grants or plugin lifecycle state;
18. inspection triggers no lifecycle ready delivery or runtime observations;
19. CLI prints deterministic `admitted`, `denied`, `not_routed`, and
    `unavailable` results;
20. CLI exits 0 for inspection states and non-zero for invalid input;
21. HTTP remains unchanged.

Use the real repo-local source root `plugins/` for the provider and caller
probe happy path. Use temporary plugin fixtures for multi-provider,
higher-risk, mismatch, and failure cases. Do not add first-party bootstrap
shortcuts.

## Open Implementation Notes

Prefer small explicit modules:

- kernel permission domain updates only if a new request/result type is truly
  needed;
- `PermissionBroker.decide_for_provider(...)` for selected-provider policy;
- `branespace/app/services/capability_admissions/` for DTOs and query
  composition;
- CLI group `capability-admissions inspect`;
- focused tests mirroring ADR-027 and ADR-028 patterns.

Do not add a generic invocation service, provider handler registry, durable
admission table, or reusable workflow engine in this ADR.

## Consequences

ADR-029 creates the explicit admission gate future provider invocation can
reuse:

```text
selected route + selected-provider permission = admitted request
```

It keeps plugin coexistence valid, ambiguity fail-closed, and provider
selection explicit. It also avoids prematurely designing callable providers,
request schemas, durable execution, HTTP, or sandboxing before the admission
boundary is proven.
