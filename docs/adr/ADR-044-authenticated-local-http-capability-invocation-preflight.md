# ADR-044: Authenticated Local HTTP Capability Invocation Preflight

Date: 2026-06-25

## Status

Accepted

Amended by ADR-116: authenticated `local.http` generic capability preflight
reports `command_denied` for `agent.run`, after bearer verification and
syntactic request validation but before home/database access, mounted-runtime
access, routing, grant reads, handler inspection, or storage work. It is not an
agent-run preflight.

## Context

ADR-038 added a read-only HTTP preflight endpoint:

```http
GET /api/v1/capability-invocations/preflight
```

That endpoint intentionally inspects the trusted local CLI subject origin:

```text
local.cli
```

It does not claim that a browser-origin HTTP command is authorized or ready.

ADR-039 through ADR-041 then defined and implemented the local HTTP capability
invocation command boundary. ADR-042 added the trusted Web Shell handoff that
lets one local shell instance receive a process-local command authority token.
ADR-043 added a narrow Web Shell dogfood control that invokes the fixed system
provider probe through:

```http
POST /api/v1/capability-invocations
```

The Web Shell now has a real human-visible command path, but it can learn that
the path is not ready only by attempting the mutating command. That is not the
right long-term shape. A shell should be able to inspect whether the actual
`local.http` command path is currently ready before it asks for a provider
handler call.

The new diagnostic must remain smaller than invocation. It must not accept
payloads, reserve idempotency keys, invoke providers, append trace events,
mutate plugin lifecycle, create grants, write settings, or start runtime work.
It must also not weaken ADR-038 by changing the existing unauthenticated CLI
subject preflight endpoint.

## Definitions

An **authenticated local HTTP capability invocation preflight** is a read-only
HTTP diagnostic that inspects the currently configured local HTTP invocation
path for:

```text
kernel.capability_invocations.invoke from local.http
```

It requires ADR-040/ADR-042 local HTTP command authority before it inspects
local state.

A **local HTTP preflight subject** is the command origin supplied by
app/server composition:

```text
local.http
```

HTTP clients must not supply, override, or spoof this origin.

A **command-readiness diagnostic** is a bounded result that reports command
admission, provider routing, selected-provider permission admission, and
handler registration for a caller/capability/provider tuple. It is not a
provider invocation promise because it does not validate future payload
schemas, reserve idempotency, execute handler code, or guarantee that state
will remain unchanged between preflight and invocation.

A **fixed shell probe readiness check** is the Web Shell's use of this
diagnostic for only the ADR-043 fixed probe identifiers:

```json
{
  "caller_plugin_id": "ai.branespace.system.caller_probe",
  "capability_name": "system.provider_probe.observe",
  "provider_id": "ai.branespace.system.provider_probe.default"
}
```

## Options Considered

### Option A: Keep The Shell On Existing CLI Preflight And POST Failure

The Web Shell could keep rendering the fixed probe button when authority is
present and let the POST command report unavailable, denied, or handler-missing
states.

This is minimal, but it forces a mutating command attempt to answer a
readiness question. It also leaves the shell without a way to inspect the
actual `local.http` command path before invocation.

### Option B: Add An Authenticated Local HTTP Preflight Endpoint

Add a second preflight endpoint for the actual local HTTP command subject. It
requires:

```http
Authorization: Bearer <token>
```

It accepts caller, capability, and optional requested provider identifiers. It
supplies `local.http` from server composition, returns the same bounded
preflight projection shape as ADR-038, and performs no mutation. The Web Shell
uses it only for the fixed system probe readiness check.

This gives the shell a real readiness diagnostic while preserving the command
authority boundary and avoiding generic frontend command controls.

### Option C: Add Unauthenticated Local HTTP Preflight

Expose a `local.http` preflight diagnostic without authority, using the same
trust shape as the existing ADR-038 read-only endpoint.

This is rejected. Once `local.http` is an admitted mutating origin, a readiness
view for that origin has a different trust meaning than the older CLI subject
diagnostic. It should not be available merely because a page or local process
can reach loopback HTTP.

### Option D: Add A Dry-Run Flag To The POST Command

Extend:

```http
POST /api/v1/capability-invocations
```

with a dry-run flag that accepts the normal body but stops before provider
execution.

This is rejected for now. It would make the mutating command route carry two
semantics, force payload/idempotency questions into the readiness check, and
increase the chance that clients treat dry-run as a command-planning API.

## Decision

Use Option B.

Add a distinct authenticated read-only endpoint:

```http
GET /api/v1/capability-invocations/local-http-preflight
```

This endpoint inspects the actual local HTTP invocation subject:

```text
kernel.capability_invocations.invoke from local.http
```

It must require host-issued local HTTP command authority through:

```http
Authorization: Bearer <token>
```

The endpoint must not require, accept, persist, or consume an idempotency key
because it does not reach the protected provider side effect.

The existing endpoint remains unchanged:

```http
GET /api/v1/capability-invocations/preflight
```

It continues to inspect `local.cli` as a read-only diagnostic view and remains
not sufficient for HTTP invocation readiness.

## HTTP Shape

The new endpoint is:

```http
GET /api/v1/capability-invocations/local-http-preflight
```

Required header:

```http
Authorization: Bearer <token>
```

Query parameters:

- `caller_plugin_id`: required non-empty, unpadded string;
- `capability_name`: required non-empty, unpadded string;
- `provider_id`: optional non-empty, unpadded string.

The endpoint must not accept:

- `command_origin`;
- `payload`;
- `payload_json`;
- `idempotency_key`;
- `Idempotency-Key` as meaningful input;
- authority tokens in query parameters, JSON, cookies, or forms;
- plugin source roots;
- runtime controls;
- lifecycle controls;
- permission grant controls;
- trace-writing controls.

Implementation should verify authority before parsing query values deeply or
touching home, SQLite, runtime loading, grants, routing, provider handlers, or
events. Simple framework routing is acceptable, but FastAPI query validation
should not be allowed to turn missing authority plus invalid query input into a
query-shape response before the authority check.

The route returns `200 OK` for successful inspections, including:

- `ready`;
- `handler_missing`;
- `command_denied`;
- `not_routed`;
- `admission_denied`;
- `unavailable`.

The route returns:

- `401` for missing, malformed, or invalid command authority;
- `422` for malformed query identifiers after authority is accepted;
- `503` when the authority verifier or preflight reader service is not
  configured.

Missing or unreadable local databases remain preflight results after authority
is accepted. The endpoint must not initialize a missing home or create an empty
database.

## Response Shape

The response should reuse the existing preflight response projection and schema
from ADR-038. The important distinction is:

```json
{
  "command_name": "kernel.capability_invocations.invoke",
  "command_origin": "local.http"
}
```

The response may include the same bounded provider diagnostics as ADR-038:

- route and admission states;
- selected provider metadata;
- selected risk class;
- permission decision summary;
- handler registration readiness;
- source/runtime error counts.

The response must not include:

- the authority token;
- authority scope;
- idempotency key;
- request digest;
- raw payload;
- provider response data;
- handler callable, function, or module names;
- source paths;
- tracebacks;
- local variables;
- permission grant rows;
- raw event payloads;
- secrets.

## Composition

The HTTP boundary should follow the existing ADR-038 pattern:

```text
app-service query
-> app/server reader adapter
-> surfaces/http contract protocol
-> surfaces/http route
-> surfaces/http response schema
```

Expected placement:

```text
branespace/app/server/capability_invocation_preflights.py
branespace/surfaces/http/routes/capability_invocation_local_http_preflights.py
branespace/surfaces/http/application/asgi.py
branespace/surfaces/http/contracts/services.py
```

The existing `CapabilityInvocationPreflightProjection` and
`CapabilityInvocationPreflightResponse` can be reused. A distinct app/server
reader should supply `LOCAL_HTTP_COMMAND_ORIGIN`; clients must not provide
that origin.

The route should remain thin. It may verify authority, validate bounded query
strings, call the reader, and encode the existing response schema. It must not
import data-layer adapters, plugin runtime loaders, provider handlers,
capability invocation command code, idempotency services, event stores,
permission stores, command policy internals, or top-level plugins.

## Web Shell Consumption

The Web Shell may add one fixed readiness bridge for the ADR-043 probe. That
bridge may call only:

```http
GET /api/v1/capability-invocations/local-http-preflight
```

with the memory-only ADR-042 bearer token and fixed query parameters for the
system caller/provider probe.

The shell must not expose:

- caller id input;
- capability input;
- provider input or dropdown;
- JSON payload editor;
- idempotency key input;
- command origin input;
- permission grant controls;
- plugin lifecycle controls;
- settings mutation;
- command history;
- response replay;
- background retry queues.

The dogfood control may show a compact readiness state such as ready,
unavailable, denied, or handler missing. It may disable the fixed invoke button
when authority is absent, preflight is loading, or preflight is not ready. It
must not try to fix readiness failures through HTTP mutation.

## Security And Privacy Invariants

The implementation must prove:

1. Missing or invalid authority rejects before home/database inspection,
   runtime loading, grant reads, provider routing, provider invocation,
   idempotency reservation, trace append, or event append.
2. The route supplies `local.http`; request input cannot choose command
   origin.
3. The route does not parse or accept a request body.
4. The route does not require or consume `Idempotency-Key`.
5. The route does not invoke provider handlers.
6. The route does not create idempotency rows, trace events, runtime
   observation events, permission grants, settings rows, plugin lifecycle
   events, jobs, runs, or moves.
7. A missing home/database is reported without initializing local storage.
8. The Web Shell uses the route only for the fixed probe readiness check and
   stores authority only in memory.

## Required Guard Updates

Architecture tests must prove:

1. The new route is not counted as a mutating route and no POST/PUT/PATCH/DELETE
   allowlist changes are required.
2. The new route remains thin and does not import mutation, runtime, data-layer,
   provider invocation, idempotency, event store, permission store, or plugin
   modules.
3. Existing unauthenticated CLI-subject preflight remains `local.cli`.
4. The authenticated local HTTP preflight route is the only HTTP route besides
   the POST invocation client that uses the capability invocation authority
   header for capability invocation readiness.
5. Web Shell fixed probe identifiers remain confined to dogfood modules.
6. Web Shell preflight code does not persist authority, idempotency keys,
   readiness results, payloads, or provider responses.

## Verification

The implementation must run at least:

```sh
.venv/bin/python -m unittest \
  tests.test_http_capability_invocation_local_http_preflights \
  tests.test_http_capability_invocation_preflights \
  tests.test_http_capability_invocations \
  tests.test_architecture
npm --prefix shell/web run typecheck
```

Before merge, the broader verification should include:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
git diff --check
```

Manual smoke testing should prepare the provider and caller probe plugins
through CLI, start `branespace serve` with `--shell-url`, open the printed
trusted launch URL, confirm the fixed probe readiness state becomes ready,
click invoke, and confirm the normal ADR-043 trace still records
`command_origin: local.http`.

## Non-Goals

This ADR does not add:

- generic capability invocation UI;
- arbitrary payload editing;
- provider selection UX;
- plugin lifecycle commands over HTTP;
- permission grant commands over HTTP;
- settings mutation;
- token refresh;
- durable browser sessions;
- user accounts;
- CSRF/session cookies;
- streaming provider invocation;
- durable jobs/runs/moves for invocation;
- response persistence or replay;
- new idempotency semantics;
- new command policy origins;
- provider-specific schemas;
- plugin-provided frontend surfaces;
- marketplace trust or signing;
- sandboxing;
- frontend routing beyond the existing Web Shell dogfood panel.
