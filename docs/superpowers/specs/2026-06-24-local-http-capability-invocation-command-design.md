# Local HTTP Capability Invocation Command Design

## Goal

Add the first intentionally admitted mutating local HTTP command:

```http
POST /api/v1/capability-invocations
```

The command should use ADR-040 local HTTP authority and bounded idempotency to
invoke one capability provider synchronously without opening a general HTTP
mutation surface.

## Recommended Option

Use **Option B: one synchronous local HTTP invocation endpoint**.

This is the smallest useful step after ADR-040. It proves that local HTTP
authority, command admission, preflight, envelope preparation, idempotency,
provider invocation, trace recording, and idempotency finalization can compose
without building a full command bus or durable job runtime.

## Alternatives

### Option A: Service-Only Command Composition

This would add the internal app-service command but no route. It is safe, but
it avoids the actual HTTP boundary ADR-039 and ADR-040 prepared.

### Option B: One Synchronous HTTP Invocation Endpoint

This is recommended. Add exactly one mutating route guarded by authority and
idempotency. Keep it synchronous, narrow, and metadata-bounded.

### Option C: Durable Job/Run Invocation

This is directionally important later, but too broad now. It would combine
authority, idempotency, job runtime, retries, cancellation, leases, and
provider execution in one slice.

## Architecture

The route should be thin:

```text
HTTP route
-> read authority and idempotency headers
-> verify local HTTP authority
-> parse and validate request body
-> call app-service command
-> encode response
```

The route must not import data-layer adapters, plugin runtime loaders,
provider handlers, event stores, permission stores, command policy internals,
or top-level plugins.

The app-service command should own the command workflow:

```text
command admission for local.http
-> payload validation
-> handler-aware preflight and envelope preparation
-> idempotency scope and request digest
-> idempotency reservation
-> prepared provider invocation
-> metadata-only trace recording
-> idempotency complete/fail update
-> bounded result DTO
```

The existing invocation code currently prepares and invokes in one call. The
implementation should introduce a small prepared-invocation helper so
idempotency can reserve after envelope preparation but before the provider
handler call.

## Authority

The request must carry:

```http
Authorization: Bearer <token>
```

The token is generated or supplied by `app/server` when the local HTTP app is
created. It is host-issued local command authority, not user authentication.
It must not be persisted, logged, returned by status, accepted from payloads,
accepted from query parameters, accepted from cookies by themselves, generated
by plugins, or supplied by providers.

Trusted shell token handoff remains out of scope. Tests may inject a
deterministic token through `create_server_app(...)`.

Missing or invalid authority rejects before command admission, home/database
access, runtime loading, grants, routing, provider invocation, idempotency
reservation, or trace append.

## Request

The body may contain only:

```json
{
  "caller_plugin_id": "ai.branespace.example.caller",
  "capability_name": "example.capability.invoke",
  "provider_id": "optional.provider.id",
  "payload": {}
}
```

`payload` must be a JSON object. `provider_id` is optional.

The idempotency key is a required header:

```http
Idempotency-Key: <key>
```

The body must not accept command origin, idempotency key, authority token,
selected provider metadata, invocation id, risk class, permission decision,
route state, handler readiness, plugin source roots, runtime controls,
lifecycle controls, or trace controls.

## Idempotency

Reserve idempotency only after command admission, payload validation, preflight,
and envelope preparation have succeeded.

Do not create idempotency records for:

- invalid authority;
- command denial;
- invalid payload;
- missing idempotency key;
- missing database;
- unavailable preflight;
- permission denial;
- missing route; or
- handler-not-ready preflight.

Reserve immediately before provider handler invocation.

Duplicate handling:

- `reserved`: invoke provider once;
- `duplicate_in_progress`: return duplicate diagnostics without invoking;
- `duplicate_completed`: return bounded completed metadata without replaying
  response data;
- `duplicate_failed`: return bounded failed metadata without invoking;
- `conflict`: return idempotency conflict without invoking.

## Trace And Response

First attempts use existing metadata-only trace semantics. HTTP traces must
record `command_origin: local.http`.

The first successful attempt may return the validated provider response
envelope to the caller. Duplicates must not replay response data because
response data is not persisted.

Responses must not expose authority tokens, raw event payloads, permission
grant rows, handler callables, handler names, module names, source paths,
tracebacks, locals, or raw secrets.

Recommended status mapping:

- `401`: missing or invalid authority;
- `400` or `422`: malformed headers or request schema;
- `409`: idempotency conflict;
- `202`: duplicate in progress;
- `200`: completed command diagnostics, including provider failure states in
  the body;
- `503`: command service missing.

## Boundaries

The implementation must keep ownership clear:

- `kernel`: command/domain contracts only.
- `data_layer`: SQLite/idempotency persistence only.
- `app/services`: transport-neutral local HTTP invocation command composition.
- `app/server`: concrete app home/source root/authority wiring.
- `surfaces/http/contracts`: framework-neutral command protocol/projections.
- `surfaces/http/schemas`: request/response models.
- `surfaces/http/routes`: thin route adapter.

Top-level `plugins/` remains a source catalog and must not be imported.

## Non-Goals

Do not add shell token handoff, browser UI, durable jobs/runs/moves, workers,
streaming, cancellation, response persistence, response replay, provider-
specific schemas, real external providers, HTTP settings writes, HTTP plugin
lifecycle mutation, general HTTP command bus, OAuth, sessions, user accounts,
cloud identity, sandboxing, signing, or marketplace trust.

## Testing Requirements

Tests should prove:

- missing/invalid authority rejects before command/app-service side effects;
- HTTP cannot supply or spoof `command_origin`;
- missing/invalid idempotency key rejects before provider invocation;
- invalid payload rejects before runtime loading/provider invocation;
- missing database does not create home/database/idempotency rows;
- ready first attempt reserves idempotency, invokes provider once, traces
  metadata only, and completes/fails idempotency;
- duplicate same key/digest does not invoke provider twice;
- same key/different digest returns conflict;
- completed duplicate returns metadata only, not response replay;
- trace event for HTTP invocation uses `command_origin: local.http`;
- route code remains thin and free of data-layer/runtime/provider imports;
- the only mutating HTTP route admitted by architecture tests is
  `POST /api/v1/capability-invocations`.
