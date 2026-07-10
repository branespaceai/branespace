# ADR-035: Durable Capability Invocation Trace Event

Date: 2026-06-23

## Status

Accepted

Amended by ADR-116: `agent.run` cannot use generic traced invocation. Its
successful outer trace is mandatory and atomic with the canonical Move/model
relation, completed Move/Run/Job states, and their three terminal state-change
events; inability to record it prevents success and enters sanitized failure
closure. A failed outer trace may be absent only in ADR-116's exact degraded
failure shape containing one failure-closure event, all three failed states,
and all three failed state-change events atomically. Generic trace semantics
otherwise remain unchanged, and trace failure never reinvokes a provider.

## Context

ADR-034 added the first local capability provider invocation path. A trusted
local CLI command can now prepare an ADR-033 request envelope, find the selected
process-local provider handler, invoke it synchronously, and return either a
host-owned success response envelope or bounded diagnostic failure state.

That proves the plugin/capability chain, but the invocation result remains
process-local. After the CLI exits, there is no durable fact that an invocation
attempt reached a selected provider, failed response validation, or completed
successfully. This conflicts with the event-ledger direction from ADR-002 if
provider calls become meaningful local actions.

The next boundary should make invocation outcomes durably inspectable without
turning the first local invocation path into the durable execution runtime.

That question is still separate from:

- durable invocation tables;
- jobs, runs, moves, workers, leases, retries, or idempotency;
- started/running invocation lifecycle semantics;
- HTTP mutation;
- provider-specific request or response schemas;
- raw payload or response persistence;
- real external providers;
- sandboxing, signing, marketplace trust, or provenance enforcement.

## Definitions

A **capability invocation trace event** is a fixed event-ledger fact that records
metadata about one completed local capability invocation attempt.

A **traceable invocation result** is an ADR-034 invocation result for which
branespace already has a resolved initialized home and writable event ledger.
Tracing must not create a home or database merely to preserve a diagnostic.

A **metadata-only trace** records host-owned identifiers, selected provider
metadata, final invocation state, and bounded error summaries. It does not
record caller payloads, provider response data, handler callables, module names,
tracebacks, provider exception messages, raw secrets, or plugin runtime object
representations.

## Options Considered

### Option A: Append One Metadata-Only Completion Event

After an ADR-034 invocation result is produced, append a single fixed event when
an initialized event ledger is available. The event records host-owned
metadata, the final invocation state, and bounded error summaries.

This gives durable local auditability while preserving the current synchronous
process-local invocation model. It does not introduce partial invocation
lifecycle, retries, job ownership, or query-optimized storage.

### Option B: Append Started And Completed Events

Append a `started` event before invoking the provider and a `completed` event
afterward.

This models lifecycle more fully, but it creates partial traces and immediately
raises questions about hung calls, crashes between events, cancellation,
timeouts, leases, idempotency, retries, and recovery. Those belong with the
future jobs/runs/moves execution boundary, not the first durable trace slice.

### Option C: Add A Durable Invocation Table

Create an invocation table keyed by invocation id and write one row per
invocation result.

This makes querying easier, but it risks treating the trace as an execution
registry. A table also forces migration design, row lifecycle, indexing, and
projection semantics before the event contract exists. The event ledger should
remain the first durable truth.

### Option D: Persist Payload And Response Data

Persist the caller payload and provider response data with the trace.

This is too broad and risky. Payloads and responses may contain sensitive user
data, secrets, large artifacts, provider-specific structures, or data that later
belongs in branes, object storage, or explicit projections. Metadata-only
tracing should come first.

## Decision

Use Option A.

Add a single metadata-only completion trace event for local capability
invocations.

The fixed event contract is:

```text
event_type: kernel.capability.invocation.traced
source: kernel.capabilities.invocation
actor_id: caller plugin id when safely available
```

The payload schema version starts at `1` and includes:

- `schema_version`;
- `invocation_id`;
- `command_name`;
- `command_origin`;
- `caller_plugin_id`;
- `capability_name`;
- `requested_provider_id`;
- `selected_provider_id`;
- `selected_provider_plugin_id`;
- `selected_capability_name`;
- `selected_risk_class`;
- `invocation_state`;
- `invocation_reason`;
- `provider_error_type`;
- `provider_error_reason`;
- `response_error`;
- `payload_persisted`;
- `response_data_persisted`.

`invocation_id` is a string when an ADR-033 request envelope was created and
`null` when the invocation stopped before request-envelope creation. Selected
provider metadata is `null` when no provider was selected.

The first implementation sets:

```json
{
  "schema_version": 1,
  "payload_persisted": false,
  "response_data_persisted": false
}
```

The payload must not include raw caller payload data, provider response data,
handler callables, handler names, module names, tracebacks, source paths,
locals, provider exception messages, or raw secrets.

## Trace Eligibility

Tracing must preserve ADR-030, ADR-033, and ADR-034 short-circuit semantics.

Do not append a trace event when doing so would require home resolution,
database creation, runtime loading, grant reads, or any other work that the
invocation boundary already avoided.

The first trace attempt is eligible only when:

- command admission allowed the invocation path;
- caller payload validation completed;
- the invocation result has a resolved `app_home`;
- the local SQLite database already exists;
- the invocation service has produced a final ADR-034 invocation state.

This means the first implementation should not trace:

- `command_denied`, because command denial must short-circuit before home
  resolution and payload validation;
- `payload_invalid`, because invalid payloads must not resolve home or load
  runtime modules;
- `unavailable` caused by a missing or unusable database, because tracing must
  not create or repair the event ledger.

If the event ledger exists and invocation ends in `unavailable` for source,
runtime, or grant-read diagnostics, the invocation is trace-eligible. The trace
records only the bounded final state and reason.

## Trace Failure Semantics

Trace recording must never invoke the provider a second time.

If the provider call completed but the trace append fails, branespace cannot
roll back any provider side effects. The result should preserve the original
ADR-034 invocation result and separately report trace failure through a
transport-neutral wrapper with fields such as:

- `trace_state`: `recorded`, `skipped`, or `failed`;
- `trace_reason`;
- `trace_event_id`;
- `trace_event_sequence`.

Trace failure should be visible to the CLI. The CLI should return a non-zero
exit code for `trace_state=failed`, but it must still print the underlying
invocation result so the user can see whether the provider call succeeded or
failed before tracing failed. Existing non-success invocation states that
produce `trace_state=recorded` or `trace_state=skipped` keep the ADR-034 CLI
diagnostic behavior.

## Boundary Placement

Do not add a generic event appender.

The trace recorder should be a narrow app-service composition path:

```text
branespace/app/services/capability_invocation_traces/
```

This service composes:

- the ADR-034 invocation app service;
- a fixed trace event payload builder;
- the SQLite event store through app-service/data-layer composition.

The existing `capability_invocations` query package should remain free of SQL,
HTTP, event appender, permission grant, plugin lifecycle, and jobs/runs/moves
mutation imports unless a later ADR deliberately redraws that boundary.

The fixed trace event contract belongs in a small kernel-domain module:

```text
branespace/kernel/domain/capability_invocation_traces.py
```

That module defines event constants and a pure payload validator/builder
from primitive values. It must not import app services, plugin runtime code, or
data-layer code and must not own concrete provider execution.

## CLI Shape

The existing command remains:

```bash
branespace capability-invocations invoke \
  --caller-plugin-id ai.branespace.system.caller_probe \
  --capability-name system.provider_probe.observe \
  --payload-json '{}' \
  --plugin-source-root plugins
```

After ADR-035, the CLI uses the traced invocation composition path for
eligible invocations.

CLI output adds deterministic trace diagnostics:

```text
trace_state: recorded
trace_reason: trace event recorded.
trace_event_id: <uuid>
trace_event_sequence: <sequence>
```

For skipped traces:

```text
trace_state: skipped
trace_reason: invocation was not trace-eligible.
trace_event_id: none
trace_event_sequence: none
```

For failed traces:

```text
trace_state: failed
trace_reason: trace event could not be recorded.
trace_event_id: none
trace_event_sequence: none
```

The CLI must not print tracebacks, database exception messages, handler
callables, provider exception messages, raw payloads, or response data beyond
the existing ADR-034 explicit response output.

## Boundaries

This ADR does not add:

- a durable invocation table;
- jobs, runs, moves, workers, leases, retries, idempotency, cancellation, or
  timeout policy;
- HTTP invocation or mutation;
- provider-specific schemas;
- failed response envelopes as kernel contracts;
- raw payload persistence;
- response data persistence;
- generic event append APIs;
- plugin runtime command APIs;
- permission grant mutation;
- plugin lifecycle mutation;
- settings writes or validators;
- frontend work;
- real external provider integrations;
- marketplace trust, signing, sandboxing, or provenance enforcement.

## Testing Requirements

The implementation should prove:

1. A successful local CLI invocation appends exactly one
   `kernel.capability.invocation.traced` event after the install/enable/activate
   setup events.
2. The trace event has source `kernel.capabilities.invocation` and actor id set
   to the caller plugin id.
3. The trace payload includes schema version, invocation id, command
   origin/name, caller plugin id, capability name, requested provider id,
   selected provider metadata, final state, final reason, bounded error fields,
   and false `payload_persisted` / `response_data_persisted` flags.
4. The trace payload does not include raw caller payload data or provider
   response data.
5. Provider failure traces do not include provider exception messages,
   tracebacks, handler reprs, source paths, locals, or secrets.
6. Response-invalid traces do not include hostile provider-controlled exception
   messages or response data.
7. `command_denied` and `payload_invalid` preserve no-home/no-runtime
   short-circuit behavior and do not append trace events.
8. Missing-database `unavailable` results do not create a database just to
   trace.
9. Source/runtime/grant-read unavailable states with an existing event ledger
   append bounded trace events.
10. Trace append failure does not invoke the provider again and is visible
    separately from the underlying invocation result.
11. Read-only HTTP inspection does not invoke providers and does not append
    trace events.
12. Architecture tests keep the ADR-034 invocation query package free of
    data-layer, SQL, HTTP, permission grant, plugin lifecycle, jobs/runs/moves,
    and generic event appender imports.
13. Architecture tests allow only the narrow trace app-service composition path
    to import the SQLite event store for the fixed trace event.

## Consequences

branespace gains a durable local fact that a capability invocation completed,
without making provider invocation durable execution.

The event ledger remains the source of truth for meaningful local history. The
trace event can later support projections, UI diagnostics, or job/run/move
correlation, but it does not itself define retries, leases, cancellation,
idempotency, async execution, or provider-specific schemas.

Future ADRs can decide whether to add:

- a projection table over invocation trace events;
- started/running/completed lifecycle events;
- durable jobs/runs/moves execution;
- provider-specific schemas;
- HTTP mutation;
- raw payload or response persistence under explicit policy;
- sandboxing and provenance for untrusted providers.
