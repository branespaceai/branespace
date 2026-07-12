# ADR-077: Trusted Local HTTP Connection Onboarding Boundary

Date: 2026-07-03

## Status

Accepted

## Context

ADR-040 accepted local HTTP command authority and a bounded idempotency
registry before any local HTTP mutation could be added. ADR-042 accepted the
local shell authority handoff. ADR-058 and ADR-059 then proved that a fixed,
authority-gated HTTP mutation can exist without becoming a generic browser
permission system.

ADR-074 accepted the general connection and vault boundary. ADR-075 added
durable local connection metadata. ADR-076 added first vault backends,
standalone trusted local secret commands, combined connection onboarding, and
metadata-only secret lifecycle events.

The repository now has a trusted CLI onboarding path. A user can create a
configured local connection and store required secrets without putting raw
credential material into settings, events, SQLite projection rows, traces, or
provider code.

The project still has no local HTTP connection mutation, no local HTTP secret
mutation, no Web Shell onboarding surface, no runtime `context.get_secret`, no
provider plugin secret access, and no official provider SDK behavior.

That next gap matters for the first real product loop. Users should eventually
be able to install branespace, open a local shell, and configure provider or
integration access without dropping to a terminal. The shell should call the
same transport-neutral app-service onboarding operation that CLI already uses.
It must not invent a second secret workflow.

## Problem Statement

The dangerous shortcut is:

```text
browser form
-> unauthenticated local HTTP route
-> raw API key in request logs, validation errors, or settings
-> provider plugin
```

That would violate ADR-003 and ADR-076. Loopback reachability, CORS, browser
origin headers, and a temporary Web Shell are not authority to store secrets or
mutate connection state.

A second shortcut is:

```text
local HTTP route
-> generic command bus
-> arbitrary trusted local command
```

That would erase the narrow local HTTP command discipline. ADR-077 should
admit only the connection and secret mutation commands needed for local
onboarding.

A third shortcut is:

```text
local HTTP onboarding
-> runtime provider secret access
-> OpenAI/Anthropic/Gemini call
```

That mixes user setup with runtime authority. Runtime secret access remains a
separate boundary because it must combine selected usable connections,
provider plugin identity, capability permission context, cross-plugin access,
and secret read semantics.

## Options Considered

### Option A: Keep Connection Setup CLI-Only

Keep all connection and secret mutation behind trusted CLI commands.

This remains safe, but it does not support the expected local onboarding path.
The future Web Shell would either be unable to configure provider access or
would need to invent an unsafe parallel workflow.

### Option B: Trusted Local HTTP Connection And Secret Mutation

Expose a narrow set of authority-gated local HTTP commands over the existing
transport-neutral connection, secret, and onboarding app services. Require
local HTTP command authority. Require idempotency for externally submitted
mutations. Keep routes thin and responses bounded. Do not add Web Shell UI or
runtime secret reads.

This is the chosen option.

### Option C: Web Shell Onboarding Now

Add the local HTTP routes and a browser setup flow in one slice.

This is rejected as the next boundary. It mixes route authority, request
schemas, secret-bearing validation, idempotency, shell state, and UI behavior.
The HTTP mutation boundary should be defined and implemented first.

### Option D: Runtime Secret Resolution Now

Let provider plugins read selected connection secrets once HTTP onboarding
exists.

This is rejected. Runtime access needs separate policy, context, provenance,
and cross-plugin rules. ADR-077 only lets trusted local HTTP store and manage
connection setup data.

### Option E: Generic Local HTTP Admin Command Bus

Expose a generic local command route that accepts a command name and payload.

This is rejected. The project should keep each mutating HTTP command
explicitly admitted, schema-bounded, authority-gated, and guarded by
route-specific tests.

## Decision

Use Option B.

branespace adopts this boundary:

> Local HTTP may mutate connection and secret setup state only through
> explicitly admitted, authority-gated, idempotent command routes that call
> existing transport-neutral app services and never persist or echo raw secret
> values. Web Shell UI and runtime plugin secret access remain separate
> boundaries.

ADR-077 accepts ADR-074 Phase 4. It does not add Web Shell onboarding UI,
runtime `context.get_secret`, provider SDK calls, provider/model scoped
grants, secret read audit events, or a generic HTTP command bus.

## Admitted Route Families

ADR-077 admits only these future local HTTP mutation families:

```http
POST   /api/v1/connections
PUT    /api/v1/connections/{connection_id}
POST   /api/v1/connections/{connection_id}/disable
DELETE /api/v1/connections/{connection_id}
PUT    /api/v1/connection-defaults/global

POST   /api/v1/secrets/store
POST   /api/v1/secrets/update
POST   /api/v1/secrets/delete

POST   /api/v1/connections/onboard
```

The implementation plan may refine exact names if it preserves the same
command set and does not broaden scope. It must not add generic routes such as:

```http
POST /api/v1/commands
POST /api/v1/settings
POST /api/v1/plugins
POST /api/v1/provider-calls
POST /api/v1/connection-secret-read
```

Read-only connection inspection may be designed separately if the Web Shell
needs it. ADR-077 is the mutation boundary.

## Authority

Every admitted route must require:

```http
Authorization: Bearer <local-http-command-authority-token>
Idempotency-Key: <bounded-key>
```

Missing, malformed, or invalid authority must reject before:

- home resolution;
- database access;
- request body parsing;
- secret value validation;
- source plugin discovery;
- activated contract lookup;
- command admission;
- vault access;
- connection mutation;
- event append;
- idempotency reservation; or
- response projection over local state.

The authority token must not be accepted from query strings, JSON request
bodies, form fields, cookies alone, settings, manifests, connection metadata,
or plugin runtime state.

Valid local HTTP authority only permits the request to reach command
admission. It does not grant permission, choose a provider, read a secret, or
bypass validation.

## Command Admission

Local HTTP command origin should be:

```text
local.http
```

The implementation must admit `local.http` only for the explicit connection,
secret, and onboarding commands accepted by ADR-077.

It must not broaden unrelated commands such as:

- generic permission grants;
- plugin lifecycle mutation;
- settings writes;
- capability provider invocation beyond already accepted routes;
- runtime plugin commands;
- artifact creation;
- provider SDK calls.

The HTTP surface should call app/server command projection adapters, which in
turn call existing app-service operations. `surfaces/http` must remain thin.

## Idempotency

Every admitted mutation route requires `Idempotency-Key`.

The idempotency registry is used for duplicate suppression of externally
submitted HTTP setup commands. It is not a command history and not a response
replay store.

Duplicate handling follows ADR-040:

- same scoped key and same request digest does not repeat side effects;
- same scoped key and different request digest rejects as conflict;
- in-progress duplicates return bounded in-progress diagnostics;
- completed duplicates return bounded result metadata.

Secret-bearing routes need one extra rule:

> Idempotency request digests must never include raw secret values,
> deterministic hashes of raw secret values, secret-value lengths, dotenv
> contents, environment values, OS credential values, or platform credential
> output.

For secret-bearing routes, the digest may include only non-secret canonical
metadata and a redacted structural marker that a secret value was supplied for
a named requirement or field.

This means reusing the same idempotency key with a different secret value but
the same non-secret request shape may be treated as a duplicate rather than a
conflict. That is acceptable in the first slice because retaining
secret-derived durable digests is worse than losing exact conflict detection
for a client error. Users and shells must use a fresh idempotency key for each
new intended secret-bearing command.

Idempotency records must not store raw request bodies, secret values, secret
value hashes, provider responses, authority tokens, handoff codes, tracebacks,
local file paths, source roots, handler names, or plugin module names.

## Request Contracts

All admitted routes use strict JSON request bodies except bodyless routes
where explicitly chosen by the implementation plan.

Secret values may appear only in the JSON body fields dedicated to secret
input, such as:

```json
{
  "secret_value": "<ephemeral-secret-material>"
}
```

or:

```json
{
  "secret_values": {
    "api_key": "<ephemeral-secret-material>"
  }
}
```

Secret values must not be accepted in:

- URL path segments;
- query strings;
- headers;
- cookies;
- idempotency keys;
- connection settings;
- secret refs;
- origin objects;
- command names; or
- provider metadata.

HTTP schema validation must sanitize errors. Validation responses must not
echo raw secret input, raw request bodies, dotenv paths, environment values, OS
credential output, stack traces, or platform command stderr.

## Response Contracts

Responses may include bounded non-secret setup metadata:

- connection id;
- display name;
- connection type id;
- declaring plugin id;
- connection status;
- settings after non-secret validation;
- secret requirement names;
- secret ref addresses when useful;
- default-set state;
- lifecycle event summaries;
- idempotency state;
- duplicate state.

Responses must not include:

- secret values;
- decrypted values;
- environment values;
- dotenv values;
- OS credential values;
- raw request bodies;
- raw validation inputs;
- authority tokens;
- handoff codes;
- idempotency request digests;
- platform command stderr;
- stack traces;
- provider payloads or responses.

Full secret refs are compact addresses, not secret values, but responses
should avoid echoing them unless they are useful for local setup. Generated
refs may be returned by onboarding because they are needed for inspectability.

## Event Origin

Connection and secret lifecycle events caused by ADR-077 routes must record
bounded origin payloads:

```json
{
  "surface": "local_http",
  "authority": "trusted_local_command"
}
```

If a future implementation records `command_id`, it must use a host-generated
bounded identifier. It must not store the raw `Idempotency-Key`, authority
token, handoff code, request body, or secret value in event origin.

## Route Semantics

Connection create and update:

- validate activated connection type declarations;
- validate closed non-secret settings;
- validate direct `SecretRef` values;
- do not read or write secret material.

Connection disable, delete, and default-set:

- preserve ADR-075 state machine rules;
- preserve ADR-076 generated secret cleanup behavior for connection delete;
- do not silently choose alternate defaults.

Standalone secret store, update, and delete:

- operate only on explicit refs;
- reject read-only namespaces for mutation;
- append metadata-only secret lifecycle success events;
- never list or enumerate vault contents.

Combined onboarding:

- validates connection type and settings before vault writes;
- derives generated refs as `os:<connection_id>.<requirement_name>`;
- writes supplied secret values through writable vault backends;
- appends metadata-only secret lifecycle events;
- creates the connection;
- optionally sets the global default;
- performs best-effort generated-ref cleanup after partial failure;
- returns generated `connection_id` and non-secret setup metadata.

## HTTP Status Semantics

The implementation may choose exact projections, but should preserve this
shape:

- `200` for successful idempotent updates, deletes, default-set, secret
  update/delete, and duplicate completed metadata;
- `201` for newly created connections or onboarding if no duplicate was used;
- `202` for duplicate in-progress commands;
- `400` for malformed JSON;
- `401` for missing or invalid command authority;
- `404` for missing connection resources where path identity is used;
- `409` for idempotency conflicts or lifecycle conflicts such as deleted
  connections;
- `422` for schema or contract validation failures;
- `503` for unavailable command wiring or unavailable vault backend.

No status response may include secret material.

## Package Boundaries

Use the existing layering:

- `kernel` may define command/domain validation and abstract ports only.
- `data_layer` owns SQL and idempotency registry persistence.
- `app/services` owns transport-neutral connection, secret, onboarding, and
  local HTTP command composition.
- `app/server` owns app-service to HTTP projection adapters and concrete
  service wiring.
- `surfaces/http/contracts` owns framework-neutral command protocols and
  response projections.
- `surfaces/http/schemas` owns strict request/response schemas.
- `surfaces/http/routes` owns FastAPI route binding, authority verification,
  body parsing after authority, and schema mapping.
- `shell/web` remains unchanged by ADR-077.
- top-level `plugins/` remains inert source catalog data.

HTTP routes must not import SQL, event stores, vault adapters, plugin runtime
loaders, provider handlers, top-level plugins, or kernel service internals.

## Architecture Guards

Implementation should update architecture tests to prove:

1. ADR-077 exists before adding local HTTP connection or secret mutation.
2. Only the admitted route families exist for connection and secret mutation.
3. Every admitted route requires local HTTP command authority.
4. Every admitted route requires `Idempotency-Key`.
5. Authority rejects before body parsing and deep local-node work.
6. Secret-bearing validation errors do not echo secret input.
7. Idempotency digests and records do not store secret values or
   secret-derived deterministic hashes.
8. HTTP routes stay thin and do not import data-layer adapters, event stores,
   vault backends, plugin runtime loaders, provider handlers, or top-level
   plugins.
9. No HTTP route reads secret values for runtime/plugin use.
10. Web Shell onboarding UI remains absent until a later ADR.
11. Provider SDK imports and network clients remain absent from the slice.
12. `context.get_secret` remains absent.

## Non-Goals

ADR-077 does not add:

- implementation code;
- HTTP routes yet;
- Web Shell onboarding UI;
- runtime `context.get_secret`;
- plugin access to secret values;
- provider SDK calls;
- OpenAI, Anthropic, Gemini, Ollama, Brave Search, or Slack runtime behavior;
- provider/model scoped grants;
- secret read audit events;
- secret listing or vault enumeration;
- generic settings mutation;
- generic plugin lifecycle mutation;
- generic command bus;
- OAuth flows;
- enterprise vault backends;
- chat, memory, agents, artifacts, or 3D shell behavior.

## Consequences

The Web Shell can later call a designed local HTTP setup API rather than
inventing a secret workflow.

Local HTTP mutation remains narrow. Command authority, command admission,
idempotency, connection lifecycle, secret lifecycle, and runtime provider
access remain separate concepts.

The main new risk is accepting secret material in HTTP request bodies. ADR-077
contains that risk by requiring local command authority before body parsing,
strict body schemas, sanitized validation errors, redacted idempotency digests,
and no durable raw secret persistence.

Historical sequencing note: at acceptance, the next contemplated slice was a
temporary Web Shell onboarding surface and runtime provider secret access was
still deferred. ADR-078 subsequently accepted operation-scoped runtime secret
resolution; that later decision did not add the Web Shell surface.

## Companion Spec

The companion design is:

```text
docs/superpowers/specs/2026-07-03-trusted-local-http-connection-onboarding-boundary-design.md
```
