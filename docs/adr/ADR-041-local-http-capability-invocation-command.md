# ADR-041: Local HTTP Capability Invocation Command

Date: 2026-06-24

## Status

Accepted

Accepted on 2026-06-24.

Amended by ADR-115: the generic HTTP capability invocation command excludes
`model.infer`; this ADR does not authorize a model or agent HTTP surface.

Amended by ADR-116: `POST /api/v1/capability-invocations` excludes `agent.run`
as well as `model.infer`. After required authority and syntax checks identify
the capability, rejection occurs before home/database access, runtime loading,
handler lookup, grant reads, idempotency reservation, event append, or
lifecycle mutation. ADR-116 adds no agent HTTP surface.

## Context

ADR-039 accepted the shape of a future capability invocation HTTP command
boundary, but deliberately did not add a mutating HTTP route. ADR-040 then
implemented the missing prerequisites:

- a host-owned local HTTP command authority verifier;
- the `local.http` command origin constant;
- a bounded SQLite command idempotency registry; and
- app-service composition for idempotency reservation against an existing local
  home database.

The local HTTP surface can now inspect status, catalogs, permissions, runtime
state, invocation traces, and invocation preflight diagnostics. It still cannot
invoke providers. That has remained correct until now because provider
invocation is a mutation: it may call plugin code, read local state, spend
money, emit durable events, create objects, or later operate devices.

The next boundary is therefore the first intentionally admitted mutating HTTP
command. It must use the primitives from ADR-040 without broadening into a
general HTTP command bus, browser sessions, settings writes, plugin lifecycle
mutation, durable jobs, streaming, or response replay.

## Definitions

A **local HTTP capability invocation command** is an externally submitted local
HTTP request that asks branespace to invoke one capability provider through the
existing command, routing, permission, request-envelope, provider-handler, and
trace contracts.

A **host-issued local command authority token** is the process-local bearer
secret generated or supplied by `app/server` composition and verified through
the ADR-040 local HTTP command authority verifier. It is not user
authentication, not a permission grant, not a session, and not a cloud identity
token.

A **trusted shell token handoff** is any future mechanism by which a trusted
local shell receives that host-issued token. This ADR does not design that
handoff.

A **protected side effect** for this command is the selected provider handler
call. Idempotency must reserve before that handler call and must suppress
duplicate handler calls for the same scoped key and request digest.

## Options Considered

### Option A: Add A Service-Only HTTP Command Composition

Add a transport-neutral application service that performs local HTTP authority,
command admission, idempotency, prepared provider invocation, tracing, and
idempotency finalization, but do not expose it through HTTP yet.

This keeps the HTTP surface read-only, but it dodges the route boundary that
ADR-039 and ADR-040 were created to make safe. The project already has enough
preconditions to test one actual mutating local HTTP route.

### Option B: Add One Synchronous Local HTTP Invocation Endpoint

Add exactly one mutating route:

```http
POST /api/v1/capability-invocations
```

The route requires:

- `Authorization: Bearer <token>`;
- `Idempotency-Key: <key>`;
- caller plugin id;
- capability name;
- optional requested provider id; and
- JSON-object payload.

The route supplies `local.http` from server composition, calls one
transport-neutral application command, and returns bounded invocation
diagnostics plus the first-attempt response envelope when a provider succeeds.

This is the smallest slice that proves ADR-039 and ADR-040 can be used
together without opening general HTTP mutation.

### Option C: Add Durable Job/Run Invocation Before HTTP Provider Calls

Make HTTP invocation create a durable job/run/move rather than synchronously
calling the provider handler.

Durable execution will matter, but it would mix too many concerns into the
first mutating HTTP boundary: authority, command admission, idempotency, job
state, leases, retries, cancellation, timeout policy, provider invocation, and
trace finalization. The synchronous command should land first as a narrow
contract.

## Decision

Use Option B.

Add exactly one synchronous local HTTP mutating command:

```http
POST /api/v1/capability-invocations
```

This generic endpoint must reject `capability_name=model.infer` before provider
invocation and before idempotency reservation. A dedicated model or agent HTTP
surface requires a separate accepted authority, egress, durability, and
provenance boundary.

The endpoint is allowed only because ADR-040 already added host-owned command
authority and bounded idempotency. This ADR does not create a general HTTP
command surface. All other HTTP routes remain read-only unless a later ADR
explicitly admits another command.

The route must be thin:

```text
read authority and idempotency headers
-> verify local HTTP command authority
-> decode and validate request body
-> call one app-service command
-> encode the command result
```

The route must not import data-layer adapters, plugin runtime loaders, provider
handlers, event stores, permission stores, command policy internals, or
top-level plugins.

## Authority Semantics

The request must present the host-issued authority token through:

```http
Authorization: Bearer <token>
```

The token is generated by `app/server` when `create_server_app(...)`
constructs the local HTTP app. The token is wired into `HttpServices` as a
verifier and is not persisted, logged, returned by status, stored in SQLite,
appended to events, accepted from payloads, accepted from query parameters,
accepted from cookies by themselves, or supplied by plugins.

ADR-042 later defines how a trusted local shell receives this process-local
token through a host-owned one-time handoff code. That handoff supersedes the
temporary test-only token injection approach considered during ADR-041.

Missing, malformed, or invalid authority must reject before:

- command admission;
- home or database inspection;
- grant reads;
- runtime loading;
- provider routing;
- provider handler invocation;
- idempotency reservation; or
- event append.

## Request Contract

The HTTP request body may contain only:

```json
{
  "caller_plugin_id": "ai.branespace.example.caller",
  "capability_name": "example.capability.invoke",
  "provider_id": "optional.provider.id",
  "payload": {}
}
```

`provider_id` is optional. `payload` must be a JSON object.

The request body must not accept:

- `command_origin`;
- idempotency key;
- authority token;
- selected provider metadata;
- invocation id;
- route state;
- handler readiness;
- risk class;
- permission decision;
- plugin source roots;
- runtime controls;
- lifecycle controls; or
- trace-writing controls.

The idempotency key is a required HTTP header:

```http
Idempotency-Key: <key>
```

Missing or invalid idempotency key must reject before provider invocation. The
route may validate header shape before calling the app-service command, and the
app-service command must still validate through the kernel idempotency domain
contract before reservation.

## Command Admission

This ADR explicitly admits:

```text
kernel.capability_invocations.invoke from local.http
```

The command origin is supplied by branespace composition only. HTTP clients
must not choose or override it.

The existing read-only HTTP preflight endpoint remains a diagnostic view of
the trusted local CLI subject unless a later ADR changes it. It must not become
the source of HTTP command authority and must not accept provider invocation
controls.

## Idempotency And Invocation Order

The app-service command must preserve this order:

```text
authority accepted by HTTP route
-> command admission for local.http
-> JSON payload validation
-> handler-aware preflight and envelope preparation
-> compute request digest from scoped metadata and payload
-> reserve idempotency record
-> if reserved: invoke selected provider handler once
-> record metadata-only trace when eligible
-> complete or fail idempotency record with bounded metadata
-> return bounded HTTP response
```

Invalid authority, command denial, invalid payload, missing idempotency key,
missing database, unavailable preflight, permission denial, missing route, and
handler-not-ready preflight states must not create idempotency records because
the protected side effect has not been reached.

The idempotency scope must use:

- command name;
- command origin `local.http`;
- authority scope;
- caller plugin id;
- capability name;
- requested provider id when present; and
- idempotency key.

The request digest must use canonical validated request metadata and payload.
It must not persist raw payloads or provider responses.

For duplicate reservations:

- `reserved`: invoke the provider once;
- `duplicate_in_progress`: do not invoke; return in-progress duplicate
  diagnostics;
- `duplicate_completed`: do not invoke; return completed duplicate metadata
  only;
- `duplicate_failed`: do not invoke; return failed duplicate metadata only;
- `conflict`: do not invoke; reject as idempotency conflict.

Completed duplicates must not replay provider response `data`. The first
successful attempt may return the validated response envelope to the caller,
but that response is not persisted in idempotency rows, traces, or events.

## Trace Semantics

Eligible first attempts should continue to use the existing metadata-only
capability invocation trace event contract.

HTTP invocation traces must record:

```text
command_origin: local.http
```

Trace payloads remain metadata-only:

```json
{
  "payload_persisted": false,
  "response_data_persisted": false
}
```

Attempts that fail before the existing trace eligibility boundary must not
append traces. Trace append failure must not cause provider reinvocation.

## Response Contract

The HTTP response is a command diagnostic response, not raw command history.

For an accepted first attempt, it may include:

- command name and origin;
- caller plugin id;
- capability name;
- requested provider id;
- invocation state and reason;
- request envelope metadata;
- trace state and trace event reference;
- idempotency reservation/final state; and
- the validated provider response envelope only for the first successful
  attempt.

It must not include:

- authority token;
- raw request payload outside the response envelope contract;
- raw event payloads;
- permission grant rows;
- handler callables;
- handler names;
- module names;
- source paths;
- tracebacks;
- locals; or
- raw secrets.

Transport status mapping should be narrow:

- `401` for missing or invalid authority;
- `400` or `422` for malformed headers or request schema validation;
- `409` for idempotency key conflict;
- `202` for duplicate in-progress;
- `200` for completed command diagnostics, including provider failure states
  represented in the response body; and
- `503` when the command service is not configured.

## Package Boundaries

The implementation should keep responsibilities separated:

- `kernel` may update command descriptors/domain contracts but must not import
  app, server, HTTP, data-layer, or plugin modules.
- `data_layer` should not change unless a narrow idempotency update primitive
  is missing.
- `app/services` owns the transport-neutral local HTTP invocation command
  composition.
- `app/server` wires app home, source roots, authority scope, and command
  adapters into `HttpServices`.
- `surfaces/http/contracts` defines framework-neutral projections and command
  protocols.
- `surfaces/http/schemas` defines Pydantic request/response models.
- `surfaces/http/routes` contains the only mutating route and remains a thin
  adapter.

Top-level `plugins/` remains a source catalog and must not be imported.

## Non-Goals

This ADR does not add:

- shell token handoff;
- browser UI invocation controls;
- durable jobs, runs, moves, leases, retries, cancellation, or workers;
- streaming or async provider execution;
- response persistence or replay;
- raw payload persistence;
- provider-specific schemas;
- real external provider plugins;
- HTTP settings mutation;
- HTTP plugin lifecycle mutation;
- general HTTP command bus;
- user accounts, cloud identity, OAuth, sessions, or enterprise auth;
- sandboxing, signing, marketplace trust, or plugin review workflows.

## Consequences

The local HTTP surface stops being globally read-only, but only for one
explicitly command-admitted route guarded by host-issued authority and
idempotency.

Architecture tests must replace the blanket "no mutating routes" assertion
with a narrower rule: the only permitted mutating HTTP route is
`POST /api/v1/capability-invocations`, and it must remain thin.

The first synchronous command remains a stepping stone. Later ADRs can move
capability invocation behind durable jobs/runs, add shell token handoff, add
streaming, or add response replay only after those contracts are designed
separately.
