# ADR-039: Capability Invocation HTTP Command Boundary

Date: 2026-06-24

## Status

Accepted

## Context

ADR-023 introduced command admission as the outer gate for local-node
mutations. ADR-030 reserved the future capability invocation command:

```text
kernel.capability_invocations.invoke
```

The first accepted origin for that command is:

```text
local.cli
```

ADR-033 through ADR-035 then added a process-local request envelope, first
trusted local CLI provider invocation, and metadata-only durable trace events.
ADR-036 through ADR-038 made invocation traces and invocation preflight
diagnostics inspectable through CLI and read-only HTTP views.

The local HTTP surface can now answer:

```text
What happened for completed invocation traces?
Would the trusted local CLI invocation path be ready now?
```

It still cannot invoke providers. That is deliberate. A provider invocation is
a mutation because provider code may read local state, spend money, access a
network, create branes or objects, operate devices, or produce durable events.
Allowing a browser-origin request to trigger that path without a local HTTP
authority model would create a confused-deputy boundary.

The next pressure is not merely adding:

```http
POST /api/v1/capability-invocations
```

The next pressure is deciding what must be true before any HTTP request may
attempt the already-proven local invocation command.

That decision is still separate from:

- frontend shell invocation UI;
- provider-specific schemas;
- real external model/tool/device providers;
- durable jobs, runs, moves, workers, leases, retries, or cancellation;
- async or streaming provider execution;
- marketplace trust, signing, sandboxing, or provenance enforcement;
- raw payload or provider response persistence;
- general HTTP settings writes or plugin lifecycle mutation over HTTP.

## Definitions

A **capability invocation HTTP command boundary** is the future mutation
boundary that may let a local HTTP client request a capability provider
invocation through branespace-owned command composition.

A **local HTTP command origin** is a trusted origin supplied by app/server
composition:

```text
local.http
```

HTTP clients must not supply, override, or spoof this origin. It is distinct
from `local.cli`, and allowing `local.cli` preflight inspection over HTTP does
not authorize HTTP mutation.

A **local HTTP command authority** is branespace-owned proof that a request is
allowed to attempt a local HTTP mutation. Loopback networking, CORS, and the
fact that a request came from a browser are not sufficient command authority.

A **capability invocation idempotency key** is caller-supplied request metadata
for a future HTTP invocation command. It prevents accidental duplicate provider
calls from browser retries, double-clicks, network retries, refreshes, or
client crashes. It is not a permission grant, not a bearer token, and not a
route lease.

An **HTTP invocation attempt** is the future command attempt that would combine:

- local HTTP command authority;
- command admission for `kernel.capability_invocations.invoke` from
  `local.http`;
- caller payload validation;
- handler-aware invocation preflight;
- request-envelope preparation;
- provider handler invocation;
- metadata-only trace recording.

## Options Considered

### Option A: Keep HTTP Read-Only For Now

Do not design HTTP invocation yet. Continue adding read-only HTTP inspection
endpoints or CLI-only invocation refinements.

This is safe, but the current read path is now complete enough for capability
invocation diagnostics. More read-only slices have diminishing value until the
project decides how local HTTP mutation authority works.

### Option B: Define HTTP Invocation Prerequisites Before Adding A POST Route

Define the next boundary as a prerequisite design for local HTTP invocation
authority, `local.http` command origin semantics, idempotency, payload
handling, response handling, and trace expectations.

This option does not add the provider invocation HTTP endpoint yet. It says
that a future endpoint may exist only after the authority and idempotency
requirements are satisfied by a later implementation plan.

This keeps the project moving toward local shell actions without turning a
read-only HTTP surface into an unsafe command surface.

### Option C: Add A First Synchronous HTTP Invocation Endpoint Now

Add:

```http
POST /api/v1/capability-invocations
```

Reuse the existing local CLI traced invocation path, supply `local.http`, and
return the invocation result directly to the HTTP client.

This is too much for the current boundary. Without a concrete local HTTP
authority and idempotency model, the route would be easy to call accidentally
or maliciously from a browser context. It would also force payload, duplicate
request, trace, and response semantics into one implementation slice.

### Option D: Add Durable Jobs/Runs/Moves Invocation Before HTTP Mutation

Move provider invocation into durable jobs, runs, moves, workers, leases,
retries, and cancellation before adding HTTP mutation.

Durable execution is directionally important, but premature here. The project
should first define whether a local HTTP request is authorized to attempt a
command and how duplicate requests are handled. Durable execution should build
on that foundation rather than absorb it.

## Decision

Use Option B.

Do not add HTTP provider invocation yet.

Before `POST /api/v1/capability-invocations` can exist, branespace must define
and implement a narrow local HTTP command authority and idempotency boundary.

The future HTTP invocation command must not be treated as equivalent to the
trusted local CLI command. It needs its own origin:

```text
local.http
```

That origin may be supplied only by app/server composition. HTTP request
payloads and query parameters must never choose command origin.

The existing read-only HTTP preflight endpoint remains a view of the trusted
local CLI subject origin. It does not become HTTP invocation readiness.

## Required Future HTTP Invocation Preconditions

A future implementation of HTTP provider invocation must satisfy all of these
preconditions before invoking a provider handler.

### Local HTTP Command Authority

The request must carry branespace-recognized local command authority. The
authority model must be explicit and testable.

The ADR does not choose the concrete authority mechanism yet, but it rules out
these as sufficient by themselves:

- loopback address checks alone;
- CORS configuration alone;
- browser origin headers alone;
- a request field named `command_origin`;
- a static token in source code;
- a plugin-supplied token;
- a provider-supplied token.

The authority must be issued, configured, or verified by branespace host
composition. It must be unavailable to arbitrary web pages by default.

### Command Admission

The invocation service must evaluate:

```text
kernel.capability_invocations.invoke from local.http
```

through command admission before resolving home, reading payload deeply,
loading runtime modules, routing providers, reading grants, invoking handlers,
or appending trace events.

Adding `local.http` as an allowed origin for this command requires an explicit
implementation slice. It must not happen as a side effect of read-only HTTP
inspection.

### Idempotency

HTTP capability invocation must require an idempotency key before provider
execution.

The idempotency boundary must ensure:

- a retry with the same key and the same request does not invoke the provider
  a second time;
- a retry with the same key and a different request is rejected;
- idempotency state is durable enough to survive the HTTP client retry pattern
  it claims to protect;
- idempotency state does not persist raw payloads or provider response data
  unless a later ADR explicitly designs that storage;
- idempotency failures are visible to the HTTP caller without hiding whether a
  provider may already have been called.

The idempotency key is scoped at minimum by:

- command name;
- command origin;
- caller plugin id;
- capability name;
- requested provider id;
- host app home or local node identity.

The first design may use a digest of the validated request metadata and payload
for duplicate detection. If it persists such a digest, the digest must not be
treated as raw payload persistence.

### Payload Handling

The HTTP request payload must be a JSON object and must follow ADR-033 JSON
object rules.

The future endpoint must not accept:

- command origin;
- selected provider metadata;
- invocation id;
- route state;
- handler readiness;
- risk class;
- permission decision;
- plugin source roots;
- runtime controls;
- lifecycle controls;
- trace-writing controls.

The endpoint may accept only ordinary invocation selectors and caller payload:

- caller plugin id;
- capability name;
- optional requested provider id;
- JSON-object payload;
- idempotency key;
- local HTTP authority metadata required by the chosen authority mechanism.

### Response Handling

The future HTTP response may return the transport-neutral invocation diagnostic
result and success response envelope to the requesting HTTP client.

The response must still avoid exposing:

- handler callables;
- handler names;
- module names;
- source paths;
- tracebacks;
- locals;
- raw secrets;
- raw event payloads;
- permission grant rows.

Provider response `data` may be returned to the requester only as the
validated ADR-033 response envelope for that invocation attempt. Returning data
to the HTTP caller does not imply persisting it in traces or events.

### Trace Semantics

Eligible HTTP invocation attempts should use the existing metadata-only trace
event contract unless a later ADR changes the trace schema.

Trace payloads must record:

```text
command_origin: local.http
```

when the HTTP invocation path is used.

The trace must remain metadata-only in the first HTTP invocation slice:

```json
{
  "payload_persisted": false,
  "response_data_persisted": false
}
```

HTTP invocation must not append a trace for attempts that fail before the
existing trace eligibility boundary, such as command denial, invalid payload,
or missing database cases.

### Route Placement

When it exists, the HTTP mutation route must be thin:

```text
decode HTTP request
-> validate HTTP schema
-> validate local HTTP command authority
-> supply local.http from app/server composition
-> call one transport-neutral app-service command
-> encode response
```

The route must not import data-layer adapters, plugin runtime loaders,
provider handlers, event stores, permission stores, or plugin modules.

`app/server` remains the composition root that wires concrete local authority,
app home, plugin source roots, and command adapters into HTTP services.

## Non-Goals

This ADR does not add:

- `POST /api/v1/capability-invocations`;
- `local.http` as an allowed command origin;
- HTTP provider invocation;
- HTTP settings writes;
- HTTP plugin lifecycle mutation;
- a browser shell invocation UI;
- provider-specific schemas;
- real external providers;
- durable jobs/runs/moves execution;
- async, streaming, timeout, cancellation, retry, or lease policy;
- sandboxing, signing, or marketplace trust;
- payload or response data persistence.

## Consequences

The project stays honest about the difference between a useful read-only HTTP
diagnostic and an authorized HTTP mutation.

The next implementation work should not be the provider invocation POST route.
It should first design and implement the smallest local HTTP command authority
and idempotency primitive needed to make such a route safe.

This preserves the existing architecture rule that HTTP remains read-only until
an explicit command policy and HTTP authority boundary replaces the blanket
read-only guard with stricter route-level mutation tests.

## Testing Requirements For Future Implementation

When a later ADR implements the prerequisite authority and idempotency
boundary, tests should prove:

1. HTTP requests cannot choose or spoof `command_origin`.
2. `local.http` remains denied for invocation until an explicit descriptor
   allows it.
3. Missing or invalid local HTTP command authority rejects before home
   resolution, runtime loading, grant reads, provider routing, or event append.
4. Missing idempotency key rejects before provider invocation.
5. Same idempotency key and same request does not invoke a provider twice.
6. Same idempotency key and different request is rejected.
7. Invalid payload rejects before runtime loading and provider invocation.
8. Missing database does not create a home or database.
9. Successful HTTP invocation, when later allowed, records metadata-only trace
   with `command_origin: local.http`.
10. HTTP route code remains free of data-layer, runtime loader, provider
    handler, event store, permission store, and plugin imports.
11. Architecture tests replace any blanket read-only route guard only with
    narrower command-admitted mutation route guards.

## Open Follow-Up

The next ADR should choose the concrete local HTTP command authority and
idempotency storage mechanism.

Likely candidates are:

- a host-issued local command authority token scoped to the running local node;
- a durable idempotency registry keyed by command name, origin, caller,
  capability, requested provider, and idempotency key;
- a metadata-only event or small SQLite table for idempotency state.

That follow-up should remain narrower than provider invocation itself.
