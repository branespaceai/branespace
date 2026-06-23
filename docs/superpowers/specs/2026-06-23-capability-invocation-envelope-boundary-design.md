# Capability Invocation Envelope Boundary Design

Date: 2026-06-23

## Status

Draft

## ADR

ADR-033: Capability Invocation Envelope Boundary

## Problem

ADR-032 made capability invocation preflight honest: `ready` now means command
admission allows, route and selected-provider permission admission pass, and
the selected provider has a validated process-local handler. The system still
lacks the generic data contract that a future invocation command would pass to
that handler.

The next slice should define that contract without invoking providers. The
main risk is accidentally treating caller-supplied data as host authority, or
letting arbitrary Python objects cross a plugin boundary.

## Recommended Option

Use Option B from ADR-033: minimal host-owned invocation envelopes.

Define:

- a JSON-object caller payload rule;
- a host-owned request envelope for future invocation;
- a host-owned successful response envelope shape;
- a read-only envelope preparation boundary that creates a request envelope
  only when command admission, payload validation, and ADR-032 preflight all
  pass.

## Goals

- Keep command admission as the outer gate.
- Validate caller payloads as JSON objects before runtime loading when command
  admission allows.
- Preserve ADR-032 preflight states instead of inventing new routing or
  permission rules.
- Keep host authority separate from caller payload.
- Keep provider handler callables process-local and out of all DTOs, CLI
  output, HTTP schemas, events, SQL, and logs.
- Define only generic envelope contracts, not provider-specific schemas.
- Avoid durable storage or event semantics in this slice.

## Non-Goals

- Provider invocation.
- Provider handler lookup beyond ADR-032 handler-ready diagnostics.
- Provider-specific request or response schemas.
- Provider exception mapping or failed response envelopes.
- Timeout, cancellation, retry, async, or concurrency policy.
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

### Preparation State Model

Envelope preparation should return one of these states:

- `command_denied`
- `payload_invalid`
- `unavailable`
- `not_routed`
- `admission_denied`
- `handler_missing`
- `ready`

Ordering:

```text
command denied
-> command_denied

command allowed + payload invalid
-> payload_invalid

command allowed + payload valid + preflight unavailable
-> unavailable

command allowed + payload valid + preflight not_routed
-> not_routed

command allowed + payload valid + preflight admission_denied
-> admission_denied

command allowed + payload valid + preflight handler_missing
-> handler_missing

command allowed + payload valid + preflight ready
-> ready with request envelope
```

Command denial should short-circuit before home resolution, payload validation,
runtime loading, grant reads, routing, permission checks, and handler
diagnostics.

Payload validation should happen after command admission and before runtime
loading. Invalid payloads should not import activated plugin runtime modules.

### JSON Value Contract

Add a pure JSON-value validation contract. It should accept only:

- objects with string keys;
- arrays;
- strings;
- booleans;
- null;
- finite integers and floats.

It should reject:

- top-level non-objects;
- non-string object keys;
- NaN or infinity;
- bytes;
- sets;
- tuples;
- dataclasses;
- callables;
- arbitrary Python objects;
- values requiring custom JSON encoders.

Accepted payloads and response data should be copied or frozen so caller
mutation after preparation cannot mutate the envelope.

### Request Envelope

Add a process-local immutable request envelope. The exact class name can follow
implementation conventions, but the shape should be:

```python
CapabilityInvocationRequestEnvelope(
    invocation_id: str,
    command_name: str,
    command_origin: str,
    caller_plugin_id: str,
    capability_name: str,
    requested_provider_id: str | None,
    selected_provider_id: str,
    selected_provider_plugin_id: str,
    selected_capability_name: str,
    selected_risk_class: str,
    payload: Mapping[str, JsonValue],
)
```

Host fields come from branespace composition and ADR-032 preflight. The caller
supplies only the payload and ordinary selectors: caller plugin id, capability
name, and optional requested provider id. Payload keys must not override host
metadata.

The invocation id is only a process-local correlation id. It is not a durable
record, retry token, idempotency key, grant, or execution lease.

### Response Envelope

Define the success response envelope shape:

```python
CapabilityInvocationResponseEnvelope(
    invocation_id: str,
    provider_id: str,
    provider_plugin_id: str,
    capability_name: str,
    data: Mapping[str, JsonValue],
)
```

`data` must follow the same JSON-object rules as request payloads.

This design does not define failed response envelopes. Future invocation work
must decide how provider exceptions, invalid returns, cancellation, timeouts,
and partial outputs are represented.

### Code Boundaries

Pure envelope contracts and JSON validation can live in `branespace.kernel`
because they are abstract invocation contracts. They must not import app
services, plugin runtime, data-layer, HTTP, or top-level `plugins/`.

Transport-neutral preparation belongs under `branespace.app.services`, likely a
new capability-invocation-envelope service. It may compose command admission,
payload validation, and ADR-032 preflight. It must not invoke providers.

No SQL, migrations, HTTP mutation, frontend work, or plugin runtime command API
is needed for this ADR.

### CLI

No CLI command is required for ADR-033. The existing preflight CLI remains the
user-facing diagnostic. A future CLI invocation command can consume the
envelope preparation boundary internally.

If a diagnostic CLI is added anyway, it must be read-only and must not expose
`--command-origin`.

## Test Plan

Add focused tests for:

- command denial short-circuiting before home resolution, payload validation,
  and runtime loading;
- `payload_invalid` for top-level arrays, strings, numbers, booleans, null,
  non-string keys, NaN, infinity, bytes, sets, tuples, dataclasses, callables,
  and arbitrary objects;
- nested JSON-compatible objects being accepted;
- accepted payloads being copied or frozen against later caller mutation;
- non-ready ADR-032 states producing no request envelope;
- ready preflight producing a request envelope with selected provider metadata
  copied from preflight;
- payload keys being unable to override host metadata;
- success response envelope validation accepting copied JSON-object data;
- success response envelope validation rejecting non-object or non-JSON data;
- envelope preparation not invoking handlers, appending events, changing
  grants, changing plugin lifecycle, or delivering lifecycle observations;
- architecture guards keeping envelope contracts away from plugin runtime
  callables, SQL mutation, HTTP mutation, lifecycle mutation, grant mutation,
  and top-level plugin imports.

## Verification

Targeted verification should include new envelope tests plus existing
preflight and architecture tests:

```bash
.venv/bin/python -m unittest \
  tests.test_capability_invocation_envelopes \
  tests.test_capability_invocation_preflight \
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

- Keep the kernel JSON validation boring and deterministic.
- Prefer copied plain containers or immutable containers over references to
  caller-owned mutable input.
- Do not allow envelope preparation to become a hidden invocation path.
- Do not add durable invocation ids, events, or records in this slice; the
  request envelope's `invocation_id` is process-local correlation only.
- Do not add provider-specific schemas yet; this is the generic host envelope
  only.
