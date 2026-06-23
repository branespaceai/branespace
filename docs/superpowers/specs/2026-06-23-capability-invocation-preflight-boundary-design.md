# Capability Invocation Preflight Boundary Design

Date: 2026-06-23

## Status

Draft. Mirrors ADR-030 Option B.

## Goal

Add the final read-only diagnostic gate before provider invocation: a
command-aware preflight that reports whether a future local capability
invocation attempt would pass command admission and ADR-029 capability
admission.

This design must not invoke providers, register provider callables, add request
or response schemas, create durable invocation records, expose HTTP, or schedule
jobs/runs/moves.

## Recommended Option

Implement ADR-030 Option B: command-aware read-only invocation preflight.

The preflight should evaluate a trusted command descriptor for the future
invocation mutation, then delegate to the existing ADR-029 capability admission
query only if command admission allows.

## Why This Slice

ADR-029 can already answer:

```text
route selected? -> permission admitted?
```

That is necessary but not sufficient for provider invocation. Invocation is a
mutation and must be admitted as a command before operational work begins.

ADR-030 proves the outer command gate without adding the operational work:

```text
command admitted? -> capability admitted? -> ready diagnostic
```

## App-Service Shape

Add a new transport-neutral app-service package in a future implementation:

```text
branespace/app/services/capability_invocation_preflights/
  __init__.py
  dtos.py
  queries.py
```

Primary query:

```python
inspect_capability_invocation_preflight(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    command_origin: str,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
) -> CapabilityInvocationPreflightInspectionResult
```

`command_origin` is accepted at the app-service boundary because trusted
composition code must supply it. It must not come from the CLI request payload
or future browser/plugin payloads.

## Command Descriptor

Reserve this future command name:

```text
kernel.capability_invocations.invoke
```

First descriptor:

```text
allowed_origins:
  - local.cli
```

The preflight query should build a `CommandRequest` from trusted composition
input and evaluate it with `CommandPolicy`.

If command admission denies, preflight returns `command_denied` immediately.
It must not resolve home, check the database, load runtime providers, read
grants, route, or inspect capability admission.

## Result DTO

The preflight result should include:

- `app_home: Path | None`
- `command_name: str`
- `command_origin: str`
- `command_allowed: bool`
- `command_reason: str`
- `caller_plugin_id: str`
- `capability_name: str`
- `requested_provider_id: str | None`
- `preflight_state: str`
- `preflight_reason: str`
- `admission_state: str | None`
- `admission_reason: str | None`
- `database_error: str | None`
- `grant_read_error: str | None`
- `runtime_lifecycle_error: str | None`
- `runtime_activation_error: str | None`
- `runtime_failed_import_count: int`
- `runtime_failed_entrypoint_count: int`
- `runtime_failed_provider_validation_count: int`
- `source_error_count: int`
- `source_conflict_count: int`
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
- `providers: tuple[CapabilityInvocationPreflightProviderResult, ...]`

Provider result:

```python
CapabilityInvocationPreflightProviderResult(
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    risk_class: str,
)
```

Provider diagnostics should preserve the same cap and omitted-count shape as
ADR-028 and ADR-029.

For `command_denied`, `app_home` may be `None` because the query should not
resolve home after command denial.

## State Mapping

Map command and admission outcomes as follows:

```text
CommandPolicy denies
-> preflight_state = command_denied

CommandPolicy allows + admission unavailable
-> preflight_state = unavailable

CommandPolicy allows + admission not_routed
-> preflight_state = not_routed

CommandPolicy allows + admission denied
-> preflight_state = admission_denied

CommandPolicy allows + admission admitted
-> preflight_state = ready
```

`ready` is only a diagnostic snapshot. It is not a durable grant, capability
handle, route default, idempotency token, or execution reservation. A future
invocation command must recompute all gates.

## CLI Shape

Add a read-only CLI group:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --plugin-source-root plugins
```

Optional provider id:

```bash
branespace capability-invocations preflight \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --provider-id ai.branespace.system.provider_probe.default \
  --plugin-source-root plugins
```

The CLI supplies:

```text
command_origin = local.cli
```

It must not expose:

```text
--command-origin
```

Output should be deterministic key/value text and include command, preflight,
admission, route, selected provider, permission, caller, source, runtime, and
grant-read diagnostics.

Inspection states should exit 0:

- `ready`
- `command_denied`
- `not_routed`
- `admission_denied`
- `unavailable`

Invalid input should exit non-zero.

## Error Handling

Validation errors for caller plugin id, capability name, provider id, or command
origin should raise the existing domain validation errors and be reported by
CLI as invalid input.

Syntactically valid but disallowed command origins should return
`command_denied`.

Command denial is not an exception at the query boundary. It is an inspection
state.

Unavailable database, source, runtime, or grant-read state should be inherited
from ADR-029 admission diagnostics.

## Boundary Rules

The implementation must not add or import:

- provider invocation;
- provider callable registration;
- provider handler references;
- provider request schemas;
- provider response schemas;
- durable invocation events;
- event appenders;
- jobs, runs, or moves;
- HTTP endpoints;
- HTTP mutation;
- plugin runtime command APIs;
- grant mutation commands;
- plugin lifecycle mutation commands;
- data-layer migrations;
- frontend or shell code;
- top-level `plugins` as a Python package.

The preflight app-service may import:

- command domain and policy primitives;
- ADR-029 capability admission app-service query and DTOs;
- bootstrap home path types only as needed for result values;
- standard library dataclasses and pathlib.

It should not import data-layer stores directly if ADR-029 result reuse is
sufficient.

## Testing Strategy

Future implementation tests should cover:

1. App-service command-denied state with a syntactically valid but disallowed
   trusted origin.
2. Command-denied short-circuit that does not create home, check the database,
   load runtime, read grants, route, or inspect admission.
3. Missing database after command allow reports `unavailable` without creating
   a database.
4. Provider probe plus caller probe reports `ready`.
5. Multiple providers without explicit provider id reports `not_routed`.
6. Explicit provider id disambiguates route.
7. Selected high-risk provider reports `admission_denied` without grant and
   `ready` with grant.
8. Unknown explicit provider id reports `not_routed`.
9. Capability mismatch reports `not_routed`.
10. Source discovery errors and conflicts report `unavailable`.
11. Runtime import, entrypoint, or provider validation failures report
    `unavailable`.
12. Grant read failure reports `unavailable`.
13. Preflight appends no events.
14. Preflight mutates no plugin lifecycle state.
15. Preflight creates, updates, or revokes no grants.
16. Preflight triggers no lifecycle ready delivery or runtime observations.
17. CLI command has no `--command-origin` option.
18. CLI prints deterministic ready, command_denied, not_routed,
    admission_denied, unavailable, and invalid-input outcomes.
19. Architecture tests prevent imports of HTTP, top-level plugins, provider
    invocation paths, event stores, lifecycle mutation stores, grant mutation
    commands, and plugin lifecycle mutation commands.

## Open Decisions Deferred

ADR-030 intentionally defers:

- provider callable registration API;
- provider handler identity;
- request/response schemas;
- sync versus async invocation;
- timeout and cancellation;
- provider exception mapping;
- durable invocation events;
- jobs/runs/moves placement;
- idempotency and retry semantics;
- HTTP authority and CSRF policy;
- plugin trust tiers and sandboxing.

These should be addressed by the first actual provider invocation ADR.
