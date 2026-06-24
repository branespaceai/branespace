# Capability Invocation HTTP Command Boundary Design

## Goal

Decide the safe next boundary before capability providers can be invoked from
HTTP.

The immediate goal is not to add a POST route. The goal is to make explicit
what must be true before a browser-origin local HTTP request may attempt the
existing capability invocation command.

## Recommended Option

Use **Option B: define HTTP invocation prerequisites before adding a POST
route**.

The future HTTP invocation path needs its own command origin:

```text
local.http
```

That origin must be supplied only by app/server composition. HTTP clients must
not provide it as a query parameter or request field.

Before HTTP provider invocation exists, branespace should design and implement
a local HTTP command authority and idempotency boundary. This keeps the system
aligned with the existing command policy model without opening an unsafe
browser-callable mutation route.

## Alternatives

### Option A: Keep HTTP Read-Only

This is safest, but the read path now covers the important invocation
diagnostics: traces and preflight readiness. More read-only endpoints are not
the next pressure point.

### Option B: Define HTTP Invocation Prerequisites First

Define local HTTP authority, `local.http` command origin semantics,
idempotency, payload rules, response rules, and trace expectations before any
provider can be called over HTTP.

This is recommended because it moves toward local shell action while preserving
the read-only HTTP safety boundary until the mutation prerequisites exist.

### Option C: Add HTTP Invocation Now

Add `POST /api/v1/capability-invocations` immediately and reuse the traced
local CLI invocation service.

This is not recommended. Without HTTP authority and idempotency, any browser
request path risks becoming a confused-deputy provider execution surface.

### Option D: Build Durable Execution First

Move provider invocation into jobs, runs, moves, workers, leases, retries, and
cancellation before HTTP mutation.

This is too broad for the current phase. Durable execution should not absorb
HTTP authority or idempotency policy.

## Architecture

The future HTTP mutation route, when allowed, should be thin:

```text
HTTP request
-> HTTP schema validation
-> local HTTP command authority validation
-> app/server supplies local.http
-> transport-neutral invocation command
-> HTTP response schema
```

The route must not import concrete data-layer adapters, provider handlers,
runtime loaders, event stores, permission stores, or plugins.

`app/server` remains the composition root for concrete local authority,
configured app home, plugin source roots, and HTTP service wiring.

The app-service invocation command remains responsible for command admission,
payload validation, preflight, envelope preparation, handler lookup, provider
call, and trace recording.

## Required Future Preconditions

### Local HTTP Command Authority

Loopback alone is not enough. CORS alone is not enough. Browser origin headers
alone are not enough.

A future HTTP mutation route must require branespace-recognized local command
authority before doing any deeper work.

The authority mechanism remains a follow-up design choice. It must be issued,
configured, or verified by branespace host composition and unavailable to
arbitrary web pages by default.

### Command Origin

HTTP invocation must use:

```text
local.http
```

The request must not contain command origin. The app/server adapter supplies
the origin.

Adding `local.http` to the invocation command descriptor requires an explicit
implementation slice. Read-only HTTP preflight over `local.cli` does not grant
that authority.

### Idempotency

HTTP provider invocation must require an idempotency key before the provider is
called.

The idempotency boundary must ensure:

- same key and same request does not invoke twice;
- same key and different request is rejected;
- duplicate handling survives the retry pattern it claims to support;
- raw payloads and provider responses are not persisted unless a later ADR
  explicitly designs that storage.

### Payload

The HTTP request payload must be a JSON object following ADR-033 rules.

The route may accept only:

- caller plugin id;
- capability name;
- optional requested provider id;
- JSON-object payload;
- idempotency key;
- authority metadata required by the chosen local HTTP authority mechanism.

The route must not accept selected-provider metadata, invocation ids, risk
class, permission decisions, plugin source roots, runtime controls, lifecycle
controls, trace controls, or command origin.

### Response

The HTTP response may return the invocation diagnostic and validated success
response envelope to the requester.

The response must not expose handler callables, handler names, module names,
source paths, tracebacks, locals, raw secrets, raw event payloads, or permission
grant rows.

Returning provider response data to the requester does not imply persisting it
in event traces.

### Trace

Eligible future HTTP invocation attempts should reuse the metadata-only trace
event contract with:

```text
command_origin: local.http
```

The trace remains metadata-only in the first HTTP invocation slice:

```json
{
  "payload_persisted": false,
  "response_data_persisted": false
}
```

## Non-Goals

This design does not add:

- `POST /api/v1/capability-invocations`;
- `local.http` as an allowed invocation origin;
- HTTP provider invocation;
- frontend shell invocation UI;
- provider-specific schemas;
- real provider integrations;
- jobs, runs, moves, workers, leases, retries, or cancellation;
- payload or response data persistence;
- sandboxing, signing, or marketplace trust.

## Testing Strategy For Follow-Up Implementation

Future implementation tests should prove:

- HTTP requests cannot spoof command origin;
- invalid/missing HTTP authority rejects before home resolution or runtime
  loading;
- missing idempotency key rejects before provider invocation;
- duplicate idempotency keys do not invoke providers twice;
- same key with different request rejects;
- invalid payload rejects before runtime loading;
- missing database does not create home or database;
- successful future HTTP invocation records metadata-only trace with
  `command_origin: local.http`;
- HTTP route code stays free of data-layer, runtime loader, handler, store, and
  plugin imports.

## Recommendation

Proceed with ADR-039 as a design boundary that explicitly defers HTTP provider
invocation.

The next implementation after ADR-039 approval should be a narrow local HTTP
command authority and idempotency primitive, not the invocation POST route
itself.
