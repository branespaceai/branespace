# ADR-036: Capability Invocation Trace Inspection Boundary

Date: 2026-06-23

## Status

Proposed

## Context

ADR-034 added the first trusted local capability provider invocation path.
ADR-035 then added one metadata-only durable trace event for eligible local
invocation results:

```text
kernel.capability.invocation.traced
```

The trace event gives branespace a durable local fact that an invocation
completed, failed provider execution, failed response validation, or ended in a
bounded pre-invocation state. However, the only general way to inspect that
fact is still the raw event ledger. That is useful for debugging, but it leaves
the newly defined event contract without a typed read boundary.

The next slice should make invocation trace events inspectable without treating
them as durable execution records.

That question remains separate from:

- provider invocation;
- durable jobs, runs, moves, workers, leases, retries, or idempotency;
- started/running invocation lifecycle events;
- durable invocation projection tables;
- raw payload or response persistence;
- HTTP mutation;
- HTTP read APIs;
- provider-specific schemas;
- plugin runtime command APIs;
- sandboxing, signing, marketplace trust, or provenance enforcement.

## Definitions

A **capability invocation trace inspection** is a read-only typed view over
existing `kernel.capability.invocation.traced` events.

A **valid trace entry** is a trace event whose payload conforms to the current
schema version understood by branespace.

An **invalid trace entry** is a trace event with the correct event type but a
payload that cannot be parsed as the current trace schema. Invalid entries are
ledger diagnostics. Inspection must report them without exposing raw payloads.

## Options Considered

### Option A: Keep Using Generic Event Inspection

Do not add a trace-specific read boundary. Users can inspect trace events by
listing generic events and filtering manually.

This keeps the app surface smaller, but it does not dogfood the trace event as
a stable contract. It also encourages CLI users and future surfaces to depend
on raw event payload shape instead of a typed result.

### Option B: Add Read-Only Typed App-Service And CLI Trace Inspection

Add a transport-neutral app-service query that reads only existing trace events
from the event ledger, parses schema-versioned trace payloads into DTOs, and
exposes a CLI diagnostic command.

This makes the ADR-035 event contract observable while remaining read-only. It
does not load runtime plugins, invoke providers, create projections, mutate
state, or define durable execution semantics.

### Option C: Add A Durable Trace Projection Table

Create a query-optimized table over trace events.

This may become useful, but it is premature. A projection table would require a
migration, projection rebuild semantics, ordering and backfill rules, schema
evolution policy, and consistency decisions. The event contract should be read
directly first.

### Option D: Add HTTP Trace Inspection

Expose invocation traces through a read-only HTTP endpoint.

This is probably useful later, but it would create a browser-facing API
contract before the CLI/app-service read model is proven. HTTP mutation remains
out of scope, and even read-only HTTP should wait until the typed result shape
settles.

## Decision

Use Option B.

Add a read-only capability invocation trace inspection boundary.

The app-service query belongs in the existing trace service package:

```text
branespace/app/services/capability_invocation_traces/queries.py
```

The existing package already owns the ADR-035 trace concept. `commands.py`
remains the narrow trace write path. `queries.py` becomes the narrow trace read
path.

The first public query is:

```python
list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
) -> CapabilityInvocationTraceListResult
```

The query reads only existing event ledger rows of type:

```text
kernel.capability.invocation.traced
```

It must not invoke providers, load plugin runtime modules, deliver lifecycle
signals, record runtime observations, append events, mutate plugin lifecycle,
mutate permission grants, create jobs/runs/moves, or create a home/database.

## Query Semantics

The query resolves the local home path without initializing it, derives the
SQLite database path, and returns a deterministic unavailable result when the
database is missing or unreadable.

Pagination is ledger-sequence based:

- `after_sequence` defaults to `0`;
- `after_sequence` must be a non-negative integer;
- `limit` defaults to `50`;
- `limit` must be between `1` and `100`;
- results are ordered by ascending event sequence.

The query should use a bounded data-layer read helper rather than loading all
events and filtering in memory. If the data-layer does not already provide a
typed-and-bounded event read, add one under `branespace/data_layer/sqlite`
without adding migrations.

The list result includes:

- resolved app home;
- `database_error`;
- `after_sequence`;
- `limit`;
- `returned_count`;
- `invalid_trace_count`;
- valid trace entries;
- invalid trace entry diagnostics.

Database read errors are inspection results, not crashes, unless the caller
provided invalid arguments. Invalid argument errors raise `ValueError` and CLI
commands return non-zero.

## Trace Entry Shape

The inspection result must expose typed metadata fields, not raw payloads.

A valid trace entry includes:

- event sequence;
- event id;
- actor id;
- event source;
- created timestamp;
- schema version;
- invocation id;
- command name;
- command origin;
- caller plugin id;
- capability name;
- requested provider id;
- selected provider id;
- selected provider plugin id;
- selected capability name;
- selected risk class;
- invocation state;
- invocation reason;
- provider error type;
- provider error reason;
- response error;
- `payload_persisted`;
- `response_data_persisted`.

The inspection layer must not expose or reconstruct:

- raw caller payload;
- provider response data;
- handler callables;
- handler names;
- module names;
- source paths;
- tracebacks;
- locals;
- provider exception messages;
- raw secrets.

The first implementation supports schema version `1`. Unknown schema versions
are invalid trace entries for this slice.

## Invalid Trace Entries

An invalid trace entry should not abort the entire inspection result.

For each invalid trace event, return only bounded diagnostics:

- sequence;
- event id;
- created timestamp;
- error string from host validation.

Do not include the malformed payload, partial payload fields, raw JSON, or
decoded payload repr. This keeps manual database corruption or future schema
drift inspectable without widening the data exposure surface.

## CLI Shape

Add a read-only CLI diagnostic under the existing invocation group:

```bash
branespace capability-invocations traces
```

Optional pagination:

```bash
branespace capability-invocations traces --after-sequence 10 --limit 20
```

The CLI prints deterministic, script-inspectable output:

```text
Branespace home: /path/to/home
Capability invocation traces: 1
database_error: none
after_sequence: 0
limit: 50
invalid_trace_count: 0
traces:
  - sequence: 4
    event_id: ...
    actor_id: ai.branespace.system.caller_probe
    source: kernel.capabilities.invocation
    created_at: ...
    schema_version: 1
    invocation_id: ...
    command_name: kernel.capability_invocations.invoke
    command_origin: local.cli
    caller_plugin_id: ai.branespace.system.caller_probe
    capability: system.provider_probe.observe
    requested_provider_id: none
    selected_provider_id: ai.branespace.system.provider_probe.default
    selected_provider_plugin_id: ai.branespace.system.provider_probe
    selected_capability: system.provider_probe.observe
    selected_risk_class: low
    invocation_state: succeeded
    invocation_reason: provider handler returned a JSON object.
    provider_error_type: none
    provider_error_reason: none
    response_error: none
    payload_persisted: no
    response_data_persisted: no
invalid_traces: none
```

Missing or unreadable database is a successful inspection result and exits `0`.
Invalid CLI arguments exit non-zero. Trace inspection does not accept plugin
source roots because it must not load plugin runtime state.

## Relationship To Generic Event Inspection

Generic event inspection remains available and unchanged.

Trace inspection is not a replacement for event ledger diagnostics. It is a
typed view over one event contract. It should not become a generic event query
framework, payload filter language, or projection engine.

## Relationship To Invocation And Execution

Trace inspection is not provider invocation and not durable execution.

It must not call:

- `invoke_capability_provider`;
- `invoke_capability_provider_with_trace`;
- provider handlers;
- runtime loading;
- lifecycle startup;
- provider routing;
- permission admission;
- command admission.

It reads historical event facts only.

## Relationship To HTTP

This ADR does not add HTTP routes.

A future ADR may expose the same typed trace inspection over read-only HTTP
after the CLI/app-service result shape is proven. Mutating HTTP remains out of
scope until command policy, browser authority, idempotency, CSRF, and response
semantics are designed.

## Boundaries

This ADR does not add:

- provider invocation;
- invocation preflight changes;
- provider routing changes;
- permission policy changes;
- command admission changes;
- durable invocation tables;
- projection tables;
- migrations;
- jobs, runs, moves, workers, leases, retries, or idempotency;
- started/running lifecycle events;
- raw payload persistence;
- provider response persistence;
- provider-specific schemas;
- HTTP endpoints;
- frontend work;
- background workers;
- real external providers;
- sandboxing, signing, marketplace trust, or provenance enforcement.

Architecture tests should make the trace package boundary explicit:

- `commands.py` may own the narrow trace append path from ADR-035;
- `queries.py` may own the narrow trace read path from ADR-036;
- no other trace package module may import data-layer code;
- trace DTOs and CLI output must remain callable-free and payload-free.

## Testing Requirements

The implementation should prove:

1. Missing or uninitialized home does not create a database and returns an
   empty trace list with `database_error`.
2. Invalid `after_sequence` and `limit` values raise validation errors.
3. A successful local invocation followed by trace inspection returns exactly
   one typed trace entry for the trace event.
4. The typed entry includes event metadata, caller metadata, selected provider
   metadata, final invocation state/reason, bounded error fields, and false
   persisted-data flags.
5. Trace inspection output does not include raw caller payload or provider
   response data.
6. Provider failure traces expose only bounded provider error type/reason and
   do not include provider exception messages or secrets.
7. Response-invalid traces do not include hostile provider-controlled response
   data or exception text.
8. `after_sequence` excludes earlier trace events by ledger sequence.
9. `limit` bounds the returned trace entries.
10. Invalid trace event payloads are reported through invalid trace diagnostics
    without exposing raw payloads.
11. Trace inspection does not append events.
12. Trace inspection does not invoke providers.
13. Trace inspection does not load runtime modules, deliver lifecycle signals,
    or record runtime observations.
14. The CLI command prints deterministic output and exits `0` for empty,
    missing-database, valid, and invalid-trace inspection results.
15. The CLI command exits non-zero for invalid pagination arguments.
16. The CLI command does not accept plugin source roots.
17. HTTP routes remain unchanged and read-only.
18. Architecture tests confine trace read storage imports to the trace query
    module and trace write storage imports to the trace command module.

## Consequences

branespace gains a typed read boundary for the first durable capability
invocation trace event.

The event ledger remains the source of truth. The typed inspection query gives
future projections, UI diagnostics, and HTTP read surfaces a stable shape to
build from later, while deliberately avoiding durable execution semantics.

Future ADRs can still decide whether to add:

- trace projection tables;
- HTTP trace inspection;
- started/running/completed invocation lifecycle events;
- durable jobs/runs/moves execution;
- payload or response persistence under explicit policy;
- provider-specific schemas;
- sandboxing and provenance for untrusted providers.
