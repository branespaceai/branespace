# Trusted Local HTTP Connection Onboarding Boundary Design

Date: 2026-07-03

## Status

Proposed. Companion to ADR-077.

## Target ADR

ADR-077: Trusted Local HTTP Connection Onboarding Boundary

## Goal

Define ADR-074 Phase 4:

```text
trusted local HTTP connection mutation
trusted local HTTP secret mutation
trusted local HTTP combined onboarding
without Web Shell UI
without runtime plugin secret reads
without provider SDK behavior
```

The design answers one question:

```text
How can branespace let a trusted local HTTP surface call the existing
connection, secret, and onboarding app services without making loopback HTTP
authority, leaking secret material, or opening a generic mutation API?
```

The answer is:

```text
local HTTP authority -> command admission -> strict route schema
-> redacted idempotency -> existing app-service operation
-> bounded response projection
```

## Current State

The repository currently has:

- local HTTP command authority and shell handoff primitives;
- bounded command idempotency registry;
- one accepted mutating local HTTP capability invocation route;
- one fixed local HTTP permission recovery command;
- source-only connection type declarations;
- durable connection lifecycle commands and projections;
- global default per connection type;
- first vault backends for `os`, `env`, and `dotenv`;
- standalone trusted CLI secret store/update/delete commands;
- combined trusted CLI connection onboarding;
- metadata-only secret lifecycle events;
- guards against runtime `context.get_secret`;
- no provider SDK behavior.

The repository does not have:

- local HTTP connection create/update/disable/delete/default-set routes;
- local HTTP secret store/update/delete routes;
- local HTTP combined onboarding;
- Web Shell onboarding UI;
- runtime provider secret access;
- provider/model scoped grants;
- real model provider calls.

## Design Recommendation

Add a narrow local HTTP mutation boundary over existing setup app services.

The next implementation slice should add only:

1. HTTP contracts, schemas, server adapters, and routes for connection
   lifecycle mutation;
2. HTTP contracts, schemas, server adapters, and routes for standalone secret
   mutation;
3. HTTP contracts, schemas, server adapters, and routes for combined
   connection onboarding;
4. local HTTP command admission for exactly those commands;
5. redacted idempotency request digests for secret-bearing commands;
6. bounded response projections;
7. architecture guards that keep routes thin and prevent runtime/provider/UI
   overreach.

Do not add Web Shell UI in this slice. The temporary Web Shell can call these
routes later through a separate ADR.

Do not add runtime secret reads. A provider plugin still cannot call
`context.get_secret("api_key")`.

## Scope

In scope:

- authority-gated local HTTP connection create;
- authority-gated local HTTP connection update;
- authority-gated local HTTP connection disable;
- authority-gated local HTTP connection tombstone delete;
- authority-gated local HTTP global default-set;
- authority-gated local HTTP secret store;
- authority-gated local HTTP secret update;
- authority-gated local HTTP secret delete;
- authority-gated local HTTP combined onboarding;
- required idempotency for all admitted mutation routes;
- route-specific strict JSON schemas;
- sanitized validation and error responses;
- bounded non-secret response projections;
- command origin `local.http`;
- event origin `surface: local_http`;
- architecture guards.

Out of scope:

- connection read/list HTTP routes unless a separate read boundary admits
  them;
- secret read routes;
- secret listing or vault enumeration;
- Web Shell components or browser clients;
- plugin runtime host context changes;
- `context.get_secret`;
- provider SDK calls;
- provider/model scoped permission grants;
- settings HTTP mutation;
- plugin lifecycle HTTP mutation;
- generic command bus.

## Route Set

The accepted mutation route families are:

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

All require:

```http
Authorization: Bearer <authority-token>
Idempotency-Key: <bounded-idempotency-key>
Accept: application/json
```

Routes with JSON bodies also require:

```http
Content-Type: application/json
```

`DELETE /api/v1/connections/{connection_id}` may use an empty JSON body or no
body, but it still requires authority, idempotency, and `Accept:
application/json`.

## Request Shapes

Connection create:

```json
{
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "display_name": "OpenAI personal",
  "settings": {
    "organization_id": "org_123"
  },
  "secret_refs": {
    "api_key": "env:OPENAI_API_KEY"
  }
}
```

Connection update:

```json
{
  "display_name": "OpenAI work",
  "settings": {
    "organization_id": "org_456"
  },
  "secret_refs": {
    "api_key": "os:shared.openai.work"
  }
}
```

Global default set:

```json
{
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "connection_id": "conn_0123456789abcdef0123456789abcdef"
}
```

Secret store/update:

```json
{
  "secret_ref": "os:shared.openai.personal",
  "secret_value": "<ephemeral-secret-material>"
}
```

Secret delete:

```json
{
  "secret_ref": "os:shared.openai.personal"
}
```

Combined onboarding:

```json
{
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "display_name": "OpenAI personal",
  "settings": {
    "organization_id": "org_123"
  },
  "secret_values": {
    "api_key": "<ephemeral-secret-material>"
  },
  "explicit_secret_refs": {},
  "set_default": true
}
```

Secret values are accepted only in `secret_value` and `secret_values`.

Request schemas must reject unknown fields. They must not accept raw secret
values in settings, secret refs, path parameters, query strings, headers, or
idempotency keys.

## Response Shapes

Connection mutation responses should project existing non-secret connection
metadata:

```json
{
  "connection_id": "conn_0123456789abcdef0123456789abcdef",
  "display_name": "OpenAI personal",
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "declaring_plugin_id": "ai.branespace.provider.openai",
  "status": "active",
  "settings": {
    "organization_id": "org_123"
  },
  "secret_refs": {
    "api_key": "os:conn_0123456789abcdef0123456789abcdef.api_key"
  },
  "event_type": "kernel.connection.created",
  "idempotency_state": "reserved"
}
```

Secret mutation responses should project only metadata:

```json
{
  "secret_ref": "os:shared.openai.personal",
  "namespace": "os",
  "event_type": "kernel.secret.stored",
  "idempotency_state": "reserved"
}
```

Combined onboarding should return the generated connection id and non-secret
connection metadata. It may include generated refs because those are compact
addresses needed for inspection.

Responses must never include secret values, raw request bodies, platform
credential output, authority tokens, handoff codes, idempotency request
digests, stack traces, provider payloads, or provider responses.

## Authority Flow

Every route should follow this order:

```text
receive request
-> validate Authorization header through local HTTP command authority verifier
-> reject unauthorized requests before parsing body
-> validate Idempotency-Key shape
-> parse strict JSON body only after authority succeeds
-> sanitize schema validation errors
-> call app/server projection adapter
-> app-service command admission for local.http
-> idempotency reservation with redacted digest
-> existing connection/secret/onboarding operation
-> bounded response projection
```

The route must not parse or validate secret-bearing JSON before authority
passes.

## Idempotency Design

All admitted commands require `Idempotency-Key`.

For non-secret-bearing routes, the request digest may follow the existing
canonical JSON metadata model.

For secret-bearing routes, the digest input must redact secret values.

Example redacted digest input for combined onboarding:

```json
{
  "route": "connections.onboard",
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "display_name": "OpenAI personal",
  "settings": {
    "organization_id": "org_123"
  },
  "secret_values": {
    "api_key": "<secret-supplied>"
  },
  "explicit_secret_refs": {},
  "set_default": true
}
```

The digest must not include:

- raw secret values;
- hashes of raw secret values;
- secret value lengths;
- environment variable values;
- dotenv contents;
- OS credential values;
- platform command output.

Same idempotency key plus same redacted request shape suppresses duplicate
side effects. Same key plus different non-secret shape conflicts. Same key
plus same non-secret shape but different raw secret value may be treated as a
duplicate; callers must use a fresh key for each new intended secret-bearing
command.

## App-Service Composition

The implementation should prefer existing app services:

- `branespace/app/services/connections/commands.py`
- `branespace/app/services/connections/onboarding.py`
- `branespace/app/services/secrets/commands.py`
- `branespace/app/services/command_idempotency/commands.py`
- `branespace/app/services/http_command_authority/`

HTTP-specific composition may live under app services if needed, for example:

```text
branespace/app/services/local_http_connections/
```

That layer should do HTTP-origin command admission and idempotency composition.
It should not own connection lifecycle rules, secret lifecycle rules, or vault
backend implementations.

## Package Placement

Expected future files:

```text
branespace/app/server/connections.py
branespace/app/server/secrets.py
branespace/surfaces/http/contracts/connections.py
branespace/surfaces/http/contracts/secrets.py
branespace/surfaces/http/routes/connections.py
branespace/surfaces/http/routes/secrets.py
branespace/surfaces/http/schemas/connections.py
branespace/surfaces/http/schemas/secrets.py
```

Optional app-service local HTTP composition files:

```text
branespace/app/services/local_http_connections/
branespace/app/services/local_http_secrets/
```

Do not add files under:

```text
plugins/
shell/web/
branespace/kernel/services/provider*
```

for this boundary.

## Error Handling

Allowed error examples:

```text
missing local HTTP command authority
invalid local HTTP command authority
Idempotency-Key must not be missing, empty, or padded
idempotency key conflicts with another request
connection type is not activated
connection settings do not match schema
missing required secret value or ref: api_key
secret namespace is read-only: env
secret backend is unavailable: os
connection is deleted
default connection is unavailable
```

Disallowed error content:

- raw secret values;
- environment values;
- dotenv contents;
- dotenv paths;
- OS credential output;
- raw request bodies;
- request headers;
- authority tokens;
- handoff codes;
- idempotency request digests;
- platform stderr;
- tracebacks;
- source roots;
- provider payloads.

Validation errors should report field paths and bounded reason codes, not input
values.

## Testing Strategy

Implementation should add focused tests for:

1. missing authority rejects before body parsing, home resolution, database
   access, vault access, or event append;
2. invalid authority has the same short-circuit behavior;
3. authority tokens are not accepted from query strings, bodies, cookies,
   settings, manifests, or plugin metadata;
4. every admitted route requires `Idempotency-Key`;
5. missing or invalid idempotency key rejects before app-service mutation;
6. strict request schemas reject unknown fields;
7. secret values are accepted only in `secret_value` or `secret_values`;
8. validation errors do not echo secret input;
9. secret-bearing idempotency digests are redacted;
10. idempotency rows do not contain secret values or secret-derived hashes;
11. duplicate same-key same-redacted-shape suppresses repeated side effects;
12. same key with different non-secret shape conflicts;
13. connection routes call existing connection app services;
14. secret routes call existing secret app services;
15. onboarding route calls existing combined onboarding app service;
16. responses contain no secret material;
17. secret lifecycle events use `surface: local_http`;
18. connection lifecycle events use `surface: local_http`;
19. generated onboarding refs are returned only as compact refs;
20. connection delete preserves owned generated secret cleanup semantics;
21. architecture guards keep HTTP routes thin;
22. architecture guards prevent Web Shell onboarding, provider SDKs, runtime
    secret reads, and generic command bus routes.

## Options

### Option A: Keep Setup CLI-Only

Safe, but insufficient for local product onboarding.

### Option B: Trusted Local HTTP Setup Mutation

Recommended. It exposes the existing setup operations through narrow
authority-gated HTTP routes while preserving command admission, idempotency,
and secret discipline.

### Option C: Web Shell Onboarding Now

Rejected for this slice. UI should call an already accepted HTTP command
boundary, not define one implicitly.

### Option D: Runtime Secret Access Now

Rejected. Runtime access needs selected connection policy and provider
permission context.

### Option E: Generic Command Bus

Rejected. It is too broad and would weaken route-specific architecture guards.

## Non-Goals

This design does not add:

- HTTP implementation code yet;
- Web Shell onboarding UI;
- browser bridge clients;
- runtime `context.get_secret`;
- provider plugin secret reads;
- provider SDK calls;
- OpenAI, Anthropic, Gemini, Ollama, Brave Search, or Slack behavior;
- provider/model scoped grants;
- secret read audit events;
- secret listing;
- vault enumeration;
- settings HTTP mutation;
- plugin lifecycle HTTP mutation;
- generic command bus;
- OAuth or enterprise vault support;
- chat, memory, agents, artifacts, or 3D shell behavior.

## Recommendation

Proceed with ADR-077 as the next design boundary.

If this boundary is accepted, the implementation plan should be narrow and
test-driven:

```text
contracts/schemas/routes for connection mutation
-> contracts/schemas/routes for secret mutation
-> contracts/schemas/routes for combined onboarding
-> redacted idempotency helper
-> architecture guards
```

After that implementation is accepted, the next design should be temporary Web
Shell onboarding over these routes. Runtime provider secret access should
still wait for a separate ADR.
