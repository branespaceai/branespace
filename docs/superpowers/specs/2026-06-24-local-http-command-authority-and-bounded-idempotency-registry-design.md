# Local HTTP Command Authority And Bounded Idempotency Registry Design

## Goal

Define the concrete prerequisite boundary for future mutating HTTP commands.

The immediate goal is not to add HTTP provider invocation. The goal is to
decide how a local HTTP request proves command authority and how duplicate
externally submitted HTTP mutations are suppressed without creating an
unbounded command log.

## Recommended Option

Use **Option B: host-owned local bearer authority plus bounded SQLite
idempotency registry**.

The authority primitive gives app/server composition a concrete way to reject
mutating HTTP attempts before home resolution, database access, runtime
loading, routing, grants, provider invocation, lifecycle mutation, or event
append.

The idempotency primitive gives future HTTP command routes an atomic,
short-lived duplicate-suppression mechanism. It applies only to externally
submitted mutating HTTP commands that require idempotency. It does not record
internal plugin work, app lifecycle hooks, streaming chunks, telemetry samples,
projection updates, or every event.

## Alternatives

### Option A: Process-Local Token And Memory Cache

This is small, but it fails the durability requirement for browser retry and
server restart patterns once a caller reacquires valid local HTTP authority. It
also cannot provide SQLite-backed atomic uniqueness for concurrent attempts.

### Option B: Local Bearer Authority And Bounded SQLite Registry

This is recommended. It gives local HTTP mutation a real authority boundary and
durable duplicate suppression while keeping the table operational, bounded,
and prunable.

SQLite is appropriate because this registry is local-node control state with a
short retention window. It is not a high-volume stream store.

### Option C: Event-Ledger-Only Idempotency

This keeps all data in events, but it is the wrong responsibility for the event
ledger. Duplicate suppression needs atomic reservation and pruning; canonical
events should remain durable truth about meaningful facts, not high-churn retry
metadata.

### Option D: Full Browser Session And Command Runtime

A full auth/session/CSRF/command-bus/job-runtime design is too broad for this
phase. Those later systems should build on this smaller boundary, not absorb
it.

## Architecture

The future implementation should add two primitives:

1. **Local HTTP command authority**
   - A high-entropy bearer token generated or supplied by app/server
     composition.
   - Presented only through the canonical non-simple request header
     `Authorization: Bearer <token>`.
   - Never accepted in URLs, query strings, JSON bodies, cookies alone,
     settings values, manifests, provider descriptors, or plugin payloads.
   - Never logged, traced, returned by status endpoints, or persisted in event
     payloads.

2. **Bounded idempotency registry**
   - A SQLite-backed operational table with atomic reservation/update
     operations.
   - Stores scoped key metadata, request digest, state, timestamps, expiration,
     and bounded result references.
   - Does not store raw payloads, provider responses, raw authority tokens,
     secrets, handler metadata, tracebacks, locals, source paths, or permission
     rows.

Package ownership follows the existing architecture:

- `kernel` defines abstract domain values, validation rules, states, and ports.
- `data_layer` owns SQLite schema, migrations, SQL, pruning, reservation, and
  updates.
- `app/services` composes transport-neutral authority/idempotency services.
- `app/server` wires concrete local HTTP authority.
- `surfaces/http` remains thin and does not import SQL, plugin runtime loaders,
  provider handlers, event stores, permission stores, or top-level plugins.

## Authority Semantics

The local HTTP authority token is not identity and not permission. It only
allows a request to reach command admission.

The implementation must reject missing or invalid authority before:

- resolving app home;
- opening SQLite;
- reading grants;
- loading plugin runtime modules;
- routing providers;
- invoking providers;
- mutating lifecycle state;
- appending events.

Loopback, CORS, browser origin headers, cookies, and request fields are not
sufficient authority by themselves.

Shell token delivery is intentionally out of scope. A later shell/server ADR
can decide how a trusted local shell receives authority without exposing it to
arbitrary web pages.

## Idempotency Semantics

The registry applies only to externally submitted mutating HTTP commands that
require idempotency.

It must not be used for:

- read-only HTTP inspection;
- CLI commands;
- internal plugin runtime actions;
- lifecycle hooks;
- stream chunks or model tokens;
- audio/video frames;
- telemetry samples;
- projection updates;
- every event append;
- worker heartbeats.

The scoped uniqueness key is at minimum:

```text
command name
command origin
local node or app-home authority scope
caller plugin id, when present
capability name, when present
requested provider id, when present
idempotency key
```

The request digest is computed from canonical validated request metadata and
payload. It is used only to detect reuse of the same idempotency key for a
different request. It is not raw payload persistence.

The registry should reserve a record atomically immediately before the future
command performs the protected side effect. For capability invocation, that
means immediately before provider handler invocation, after authority, command
admission, payload validation, preflight, and envelope preparation have
succeeded.

Duplicate handling:

- same scoped key and same digest: do not invoke again;
- same scoped key and different digest: reject as idempotency conflict;
- same scoped key while first attempt is in progress: return in-progress
  duplicate diagnostics;
- same scoped key after completion: return bounded final metadata, not raw
  provider data.

Because provider response data is not stored, duplicate handling does not
promise byte-for-byte response replay. It promises duplicate side-effect
suppression.

## Retention

Every record has `expires_at`.

The first default TTL should be short and local-browser-retry-oriented, such as
24 hours. Expired rows may be deleted.

The first implementation must use opportunistic cleanup on registry access. It
must not add a background worker, scheduler, maintenance daemon, long-running
loop, or standalone pruning command. Background work is a separate architecture
topic and should not be introduced here.

This keeps the registry bounded by recent external mutating HTTP command
attempts, not by all plugin activity or streaming data volume.

## Future Route Order

A later HTTP capability invocation route, if approved, should use this order:

```text
decode enough HTTP request data to read authority and bounded schema
-> validate local HTTP command authority
-> app/server supplies local.http
-> run command admission
-> validate idempotency key shape
-> validate caller selectors and JSON-object payload
-> run handler-aware preflight
-> prepare request envelope
-> atomically reserve idempotency record
-> invoke selected provider
-> validate response or map failure
-> append eligible metadata-only trace
-> update idempotency record with bounded metadata
-> encode HTTP response
```

This design does not implement that route.

## Non-Goals

This design does not add:

- mutating HTTP routes;
- `local.http` as an allowed invocation origin;
- HTTP provider invocation;
- shell token delivery;
- browser UI work;
- user accounts, sessions, OAuth, or remote auth;
- provider-specific schemas;
- jobs, runs, moves, workers, leases, retries, cancellation, or streams;
- raw payload persistence;
- provider response persistence or replay;
- generic command bus;
- command attempt event ledger;
- plugin runtime command APIs;
- HTTP settings writes;
- HTTP plugin lifecycle mutation;
- sandboxing, signing, or marketplace trust.

## Testing Strategy For Follow-Up Implementation

Future implementation tests should prove:

- missing or invalid authority rejects before any deep local-node work;
- authority is not accepted from unsafe locations such as query strings,
  bodies, cookies alone, manifests, settings, or provider descriptors;
- valid authority does not bypass command admission;
- `local.http` stays denied for invocation until a later explicit descriptor
  allows it;
- missing or invalid idempotency key rejects before provider invocation;
- invalid payload and non-ready preflight do not create registry rows;
- one ready future command reserves exactly one idempotency record before the
  protected side effect;
- concurrent same-key same-request attempts invoke the provider at most once;
- same-key different-request attempts reject as idempotency conflicts;
- completed duplicates return bounded diagnostics without invoking again;
- expired records are prunable and stop affecting duplicate decisions;
- registry rows never contain payloads, responses, tokens, secrets, handler
  metadata, tracebacks, locals, source paths, or permission rows;
- read-only HTTP inspection creates no authority checks, registry rows, or
  mutations;
- architecture tests preserve package boundaries.

## Recommendation

Proceed with ADR-040 as a prerequisite design.

The next implementation after approval should add only the local HTTP authority
primitive, the bounded idempotency registry, and tests. It should not add the
capability invocation POST route or enable HTTP provider invocation.
