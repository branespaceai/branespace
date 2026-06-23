# Durable Capability Invocation Trace Event Design

Date: 2026-06-23

## Status

Draft

## ADR

ADR-035: Durable Capability Invocation Trace Event

## Problem

ADR-034 proved the first local capability provider invocation path. A trusted
CLI command can now call a selected process-local provider handler and return a
bounded diagnostic result or a host-owned response envelope.

That result is currently process-local. Once the CLI exits, the local event
ledger has no fact saying that a capability invocation completed. The next
step should make invocation outcomes durably inspectable without adding the
durable execution runtime.

## Recommended Option

Use ADR-035 Option A: append one metadata-only completion trace event for
eligible local invocations.

This event records host-owned invocation metadata and the final invocation
state. It explicitly does not persist raw payloads, provider response data,
handler callables, module/function names, tracebacks, provider exception
messages, or secrets.

## Goals

- Create a durable local event-ledger fact for completed local capability
  invocation attempts.
- Preserve ADR-030/033/034 short-circuit behavior.
- Keep invocation trace storage separate from durable execution.
- Keep the existing ADR-034 invocation query package free of SQL and event
  appender imports.
- Expose trace status through CLI diagnostics.
- Ensure trace failures are visible without invoking the provider again.

## Non-Goals

- Durable invocation tables.
- Jobs, runs, moves, workers, retries, leases, cancellation, timeout policy, or
  idempotency.
- Started/running invocation lifecycle events.
- HTTP invocation or mutation.
- Provider-specific request or response schemas.
- Raw payload persistence.
- Provider response data persistence.
- Generic event append APIs.
- Plugin runtime command APIs.
- Real model, tool, channel, device, or robotics providers.
- Marketplace trust, signing, sandboxing, or provenance.

## Event Contract

The fixed trace event is:

```text
event_type: kernel.capability.invocation.traced
source: kernel.capabilities.invocation
actor_id: caller plugin id when safely available
```

The payload uses `schema_version: 1`.

Fields:

- `schema_version`
- `invocation_id`
- `command_name`
- `command_origin`
- `caller_plugin_id`
- `capability_name`
- `requested_provider_id`
- `selected_provider_id`
- `selected_provider_plugin_id`
- `selected_capability_name`
- `selected_risk_class`
- `invocation_state`
- `invocation_reason`
- `provider_error_type`
- `provider_error_reason`
- `response_error`
- `payload_persisted`
- `response_data_persisted`

`invocation_id` is nullable. It is present only after ADR-033 request-envelope
creation. `not_routed`, `admission_denied`, and missing-database
`unavailable`-style results can stop before an invocation id exists. Selected
provider fields are nullable for the same reason.

`payload_persisted` and `response_data_persisted` are always `false` in this
slice.

## Trace Eligibility

Trace only when the invocation path already has enough initialized local state
to append to the event ledger.

Eligible:

- command admission allowed;
- payload validation completed;
- `app_home` is resolved;
- the SQLite database already exists;
- ADR-034 produced a final invocation state.

Not eligible:

- `command_denied`;
- `payload_invalid`;
- missing-database `unavailable`;
- any path where tracing would create a home/database or force work the
  invocation path already skipped.

`unavailable` states caused by source discovery, runtime loading, or grant-read
problems are traced when an initialized event ledger exists.

## App-Service Shape

Do not turn `branespace/app/services/capability_invocations/queries.py` into a
storage-aware command.

Add a narrow trace composition service:

```text
branespace/app/services/capability_invocation_traces/
```

Responsibilities:

- call the ADR-034 invocation app service;
- decide whether the result is trace-eligible;
- build a metadata-only trace payload;
- append the fixed event through the SQLite event store;
- return a wrapper result containing the original invocation result plus trace
  diagnostics.

The trace service imports data-layer SQLite event storage. The existing
invocation query package should remain data-layer-free.

The fixed trace event contract belongs in:

```text
branespace/kernel/domain/capability_invocation_traces.py
```

That kernel-domain module should define the event type/source constants and a
pure payload validator/builder from primitive values. It must not own provider
execution or import app/data-layer code.

## Trace Result Shape

The transport-neutral traced invocation result should wrap the existing
ADR-034 invocation result and add:

- `trace_state`: `recorded`, `skipped`, or `failed`;
- `trace_reason`;
- `trace_event_id`;
- `trace_event_sequence`.

Reasons:

- `trace event recorded.`
- `invocation was not trace-eligible.`
- `trace event could not be recorded.`

Trace append failures must not call the provider again and must not overwrite
the underlying invocation state.

## CLI Behavior

`branespace capability-invocations invoke` should use the traced invocation
composition path after ADR-035 is implemented.

Add deterministic trace output:

```text
trace_state: recorded
trace_reason: trace event recorded.
trace_event_id: <uuid>
trace_event_sequence: <sequence>
```

For skipped or failed traces, `trace_event_id` and `trace_event_sequence` print
`none`.

The CLI should keep the underlying invocation result visible even if trace
recording fails. It returns non-zero for `trace_state=failed` because the
durable trace guarantee was not met. Existing non-success invocation states
that produce `trace_state=recorded` or `trace_state=skipped` keep the ADR-034
CLI diagnostic behavior.

## Error Handling

- Provider exceptions still map through ADR-034 `provider_failed`.
- Invalid provider response data still maps through ADR-034
  `response_invalid`.
- Trace append failure is separate from provider invocation failure.
- Trace failure must use a generic reason and avoid SQLite exception messages,
  file paths, tracebacks, provider exception messages, raw payloads, and
  response data.

## Testing

Add tests proving:

- successful CLI invocation appends exactly one trace event;
- trace payload includes the expected metadata;
- trace payload excludes raw payload and response data;
- provider failure trace excludes exception messages and secrets;
- hostile response-invalid traces exclude provider-controlled exception text;
- `command_denied`, `payload_invalid`, and missing-database `unavailable`
  preserve short-circuit/no-home/no-database behavior;
- trace append failure does not reinvoke the provider and is visible as
  `trace_state=failed`;
- HTTP read-only inspection still does not invoke or trace;
- architecture guards keep SQL/event appending confined to the dedicated trace
  app-service path.

## Implementation Shape

Use these module boundaries:

- `branespace/kernel/domain/capability_invocation_traces.py` for the fixed
  trace event contract and payload validation/building from primitive values.
- `branespace/app/services/capability_invocation_traces/dtos.py` for traced
  invocation result DTOs.
- `branespace/app/services/capability_invocation_traces/commands.py` for the
  transport-neutral traced invocation composition.

The public command function is:

```python
invoke_capability_provider_with_trace(...)
```

Export it from the package `__init__.py` with the traced invocation result DTO.
