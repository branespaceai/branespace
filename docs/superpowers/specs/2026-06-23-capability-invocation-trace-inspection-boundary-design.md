# Capability Invocation Trace Inspection Boundary Design

Date: 2026-06-23

## Status

Draft

## ADR

ADR-036: Capability Invocation Trace Inspection Boundary

## Problem

ADR-035 added a metadata-only durable event for eligible local capability
invocations. The event exists in the ledger, but the only current read path is
generic event inspection. That leaves callers depending on raw event payload
shape and makes the new trace contract harder to dogfood.

The next step should expose a typed, read-only inspection boundary for
capability invocation trace events without turning traces into durable
execution records.

## Recommended Option

Use ADR-036 Option B: add a transport-neutral typed app-service query plus a
CLI diagnostic command.

This option is narrow. It reads existing trace events only. It does not invoke
providers, load runtime modules, append events, add migrations, create a
projection table, expose HTTP, or persist payload/response data.

## Goals

- Make `kernel.capability.invocation.traced` events inspectable as typed
  records.
- Preserve the event ledger as truth.
- Keep trace inspection read-only and no-create.
- Avoid plugin runtime loading and provider invocation.
- Hide raw event payloads behind a bounded DTO.
- Report malformed trace events without exposing malformed payload data.
- Provide deterministic CLI output for local diagnostics.

## Non-Goals

- Provider invocation.
- Invocation preflight changes.
- Provider routing changes.
- Permission policy changes.
- Command admission changes.
- Durable invocation tables.
- Projection tables or rebuild semantics.
- Migrations.
- Jobs, runs, moves, workers, leases, retries, cancellation, or idempotency.
- Started/running invocation lifecycle events.
- Raw payload persistence.
- Provider response data persistence.
- Provider-specific schemas.
- HTTP endpoints.
- Frontend work.
- Background workers.
- Real external providers.
- Marketplace trust, signing, sandboxing, or provenance.

## App-Service Shape

Extend the existing trace package:

```text
branespace/app/services/capability_invocation_traces/
```

Add:

```text
queries.py
```

The package responsibilities become:

- `commands.py`: ADR-035 trace append composition.
- `queries.py`: ADR-036 trace inspection read composition.
- `dtos.py`: trace command and inspection result DTOs.

The public query is:

```python
list_capability_invocation_traces(
    *,
    home: Path | None,
    after_sequence: int = 0,
    limit: int = 50,
) -> CapabilityInvocationTraceListResult
```

The query resolves home without initializing it, checks the SQLite database
path without creating it, reads only trace events, parses current schema
version `1`, and returns valid and invalid trace entries.

## Data-Layer Shape

Use a bounded SQLite read helper for events by type and sequence:

```python
read_events_by_type_after(
    path: Path,
    *,
    event_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[Event, ...]
```

This helper belongs in `branespace/data_layer/sqlite/events/store.py`. It uses
read-only SQLite access and does not create the database, WAL files, or
migrations.

The app service should not read all events and filter in memory because `limit`
must apply to trace events, not to arbitrary earlier ledger events.

## DTO Shape

Add DTOs for:

- `CapabilityInvocationTraceListResult`;
- `CapabilityInvocationTraceEntry`;
- `InvalidCapabilityInvocationTraceEntry`.

The list result includes:

- `app_home`;
- `database_error`;
- `after_sequence`;
- `limit`;
- `returned_count`;
- `invalid_trace_count`;
- `traces`;
- `invalid_traces`.

A valid entry includes event metadata plus the ADR-035 payload metadata fields.
It does not expose the raw event payload mapping.

An invalid entry includes only:

- sequence;
- event id;
- created timestamp;
- bounded error string.

Invalid entries must not include raw payload data, decoded payload reprs, or
partial payload fields.

## CLI Shape

Add:

```bash
branespace capability-invocations traces
```

Options:

```bash
--after-sequence <int>
--limit <int>
```

Do not accept `--plugin-source-root`, `--caller-plugin-id`,
`--capability-name`, or `--provider-id` in this slice. Those filters can be
added later after the base typed list is proven.

The command exits:

- `0` for successful inspection, empty results, missing database, unreadable
  database, and invalid trace entries reported as diagnostics;
- non-zero for invalid CLI arguments.

The command prints trace entries as fields, not as raw JSON payloads.

## Error Handling

Argument validation errors raise `ValueError` in the app service and return
non-zero from CLI.

Missing database returns a list result with:

```text
database_error: database missing
returned_count: 0
invalid_trace_count: 0
```

Database read failures return a list result with bounded `database_error`.

Malformed trace payloads produce invalid trace entries. They do not abort the
whole list and do not expose raw payloads.

## Boundaries

Trace inspection must not call:

- `invoke_capability_provider`;
- `invoke_capability_provider_with_trace`;
- provider handlers;
- runtime loading;
- lifecycle startup;
- provider routing;
- permission admission;
- command admission.

Architecture tests should allow data-layer imports only in:

- `capability_invocation_traces/commands.py` for the write path;
- `capability_invocation_traces/queries.py` for the read path.

Trace DTOs and CLI output must remain free of provider handler references,
module names, tracebacks, raw payloads, and response data.

## Testing

Add tests proving:

- missing home/database does not create a database;
- invalid pagination raises validation errors;
- successful invocation produces one inspectable typed trace entry;
- typed trace entries include expected metadata;
- raw caller payload and provider response data are absent;
- provider failure and response-invalid traces do not leak provider-controlled
  secret text;
- `after_sequence` and `limit` bound results correctly;
- malformed trace events produce invalid trace diagnostics without raw payloads;
- inspection does not append events;
- inspection does not invoke providers or load runtime modules;
- CLI prints deterministic output and exits correctly;
- CLI does not accept plugin source roots;
- architecture tests confine read/write storage imports.

## Recommended Implementation Order

1. Add kernel/app-service parsing tests for trace payload inspection.
2. Add bounded data-layer event read by type and sequence.
3. Add trace inspection DTOs and query.
4. Add CLI command and output helper.
5. Add architecture guards.
6. Run focused and full verification.

## CLI Namespace Decision

Use the existing `capability-invocations` CLI group:

```bash
branespace capability-invocations traces
```

This keeps invocation diagnostics in one namespace. A future ADR can add a
top-level `capability-invocation-traces` group if trace inspection grows into a
larger operational surface.
