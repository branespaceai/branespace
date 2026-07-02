# Durable Local Connection Lifecycle Boundary Design

Date: 2026-07-02

## Status

Draft for review. Companion to proposed ADR-075.

## Target ADR

ADR-075: Durable Local Connection Lifecycle Boundary

## Goal

Define ADR-074 Phase 2:

```text
durable local connection instances
without real secret value storage
without runtime secret resolution
without provider SDK behavior
```

The design answers one question:

```text
How can branespace let users create and manage provider or integration
connections now, while keeping credentials, provider behavior, HTTP mutation,
and Web Shell onboarding out of this slice?
```

The answer is:

```text
connection type     = activated source-only plugin contract
connection instance = host-managed durable local metadata
secret ref          = stored address, not resolved authority
event ledger        = canonical lifecycle truth
projection tables   = current-state read models
vault backend       = deferred
runtime access      = deferred
```

## Current State

The repository currently has:

- accepted ADR-074 connection and vault boundary;
- source-only manifest `connection_types`;
- closed connection type settings schema validation;
- secret-like field guards for connection type schemas;
- stable connection type digests;
- activated contract inspection for connection type declarations;
- first-party inert connection type examples for OpenAI, Anthropic, Gemini,
  Ollama, Brave Search, and Slack;
- compact `SecretRef` parsing with `namespace:name`;
- recursive guards that reject raw secret-shaped durable values;
- minimal `SecretVault.has_secret`;
- event-backed plugin lifecycle and activation;
- event-backed permission grant lifecycle;
- trusted CLI command policy patterns.

The repository does not have:

- connection instances;
- connection defaults;
- connection lifecycle events;
- connection projection tables;
- connection CLI commands;
- secret write/update/delete operations;
- OS credential storage;
- environment or dotenv secret backends;
- runtime secret reads;
- provider SDK calls;
- Web Shell onboarding;
- HTTP connection mutation.

## Design Recommendation

Implement durable connection metadata before vault behavior.

The implementation should add a small connection lifecycle stack that mirrors
the existing discipline for plugin lifecycle and permission grants:

```text
kernel domain validation
-> kernel service lifecycle rules
-> event append
-> compact SQLite projection
-> app-service command composition
-> CLI command surface
```

The event ledger remains canonical. Projection tables exist for efficient
current-state inspection and command validation.

Do not implement real secret value writes or reads in this slice. Direct
`secret_refs` are validated as addresses and persisted as connection metadata.

## Scope

In scope:

- host-generated connection ids;
- connection create/update/disable/delete/default-set;
- connection list and inspect read commands;
- global default per connection type;
- activated connection type lookup;
- closed settings validation against the activated declaration;
- direct secret-ref map validation;
- connection type digest recording on create/update;
- bounded event origin;
- lifecycle events;
- SQLite current-state projections;
- architecture guards that prevent vault/provider/runtime overreach.

Out of scope:

- real `os:`, `env:`, or `dotenv:` backend behavior;
- decrypted secret values;
- runtime `context.get_secret`;
- provider runtime handlers;
- provider SDK calls;
- HTTP mutation;
- Web Shell onboarding;
- connection branes;
- model/provider scoped grants;
- secret read events.

## Core Concepts

### Connection Instance

A connection instance is local, host-managed metadata.

It has:

- `connection_id`;
- `display_name`;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- `settings`;
- `secret_refs`;
- `status`;
- create/update timestamps in the projection;
- lifecycle truth in the event ledger.

The first statuses are:

```text
active
disabled
deleted
```

### Connection Default

A default is a separate pointer from a scope to a connection.

The first scope is:

```text
global default per connection type
```

Default state is not stored on the connection row.

### Secret Ref Map

Connection instances store direct secret refs keyed by requirement name:

```json
{
  "api_key": "os:conn_abc123.api_key"
}
```

The host validates the map against the connection type declaration:

- required refs must be present;
- unknown refs are rejected;
- each value must parse as a `SecretRef`;
- refs are not resolved in Phase 2.

### Origin

Lifecycle event payloads include bounded origin:

```json
{
  "surface": "cli",
  "authority": "trusted_local_command"
}
```

Optional `command_id` may be present when a trusted command layer supplies a
bounded id. Origin must never contain bearer tokens, shell handoff codes, raw
requests, secret values, stack traces, or unbounded headers.

## Event Contract

Event source:

```text
kernel.connections
```

Event types:

```text
kernel.connection.created
kernel.connection.updated
kernel.connection.disabled
kernel.connection.deleted
kernel.connection.default_set
```

Create/update payload:

```json
{
  "connection_id": "conn_...",
  "display_name": "OpenAI personal",
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "declaring_plugin_id": "ai.branespace.provider.openai",
  "connection_type_digest": "sha256:...",
  "settings": {
    "organization_id": "org_..."
  },
  "secret_refs": {
    "api_key": "os:conn_....api_key"
  },
  "origin": {
    "surface": "cli",
    "authority": "trusted_local_command"
  }
}
```

Disable/delete payload:

```json
{
  "connection_id": "conn_...",
  "origin": {
    "surface": "cli",
    "authority": "trusted_local_command"
  }
}
```

Default-set payload:

```json
{
  "connection_type_id": "ai.branespace.provider.openai.connection.account",
  "connection_id": "conn_...",
  "origin": {
    "surface": "cli",
    "authority": "trusted_local_command"
  }
}
```

All payloads remain JSON objects and are still subject to the existing raw
secret guard.

## Component Design

### Kernel Domain

Create:

```text
branespace/kernel/domain/connections.py
```

Responsibilities:

- event constants;
- `ConnectionStatus`;
- `ConnectionRecord`;
- `ConnectionDefaultRecord`;
- `ConnectionOrigin`;
- connection id validation;
- origin validation;
- secret-ref map validation;
- lifecycle event payload parsing;
- status transition validation helpers.

The module must not import SQLite, app services, plugin source discovery,
runtime loading, provider SDKs, or vault backends.

### Kernel Port

Create:

```text
branespace/kernel/ports/connections.py
```

Protocol responsibilities:

- create projection row;
- update projection row;
- set status;
- get by id;
- list records;
- set global default;
- get global default;

This is a projection port. It is not the source of truth.

### Kernel Service

Create:

```text
branespace/kernel/services/connections/service.py
```

Responsibilities:

- write projection updates and append events in one transaction;
- reject invalid lifecycle transitions;
- return no-op results for already-disabled and already-deleted commands;
- keep create/update/delete/default-set behavior independent of source
  discovery and schema validation.

The service receives already-validated connection type metadata from the
app-service layer.

### SQLite Data Layer

Create:

```text
branespace/data_layer/sqlite/connections/store.py
branespace/data_layer/sqlite/connections/__init__.py
branespace/data_layer/sqlite/migrations/0006_connections.sql
```

Conceptual table shape:

```text
connections
  connection_id primary key
  display_name
  connection_type_id
  declaring_plugin_id
  connection_type_digest
  status
  settings_json
  secret_refs_json
  created_at
  updated_at
  disabled_at
  deleted_at

connection_defaults
  connection_type_id primary key
  connection_id
  set_at
```

The store serializes settings and secret refs as canonical JSON. It must never
store secret values.

### App Service

Create:

```text
branespace/app/services/connections/commands.py
branespace/app/services/connections/queries.py
branespace/app/services/connections/dtos.py
branespace/app/services/connections/__init__.py
```

Responsibilities:

- enforce trusted local command policy;
- resolve home and database path;
- discover source plugin manifests from explicit roots;
- load activation candidates;
- inspect durable plugin lifecycle;
- confirm connection type owner is installed, enabled, and activated;
- find the activated connection type declaration;
- validate settings against the declaration;
- validate secret refs against secret requirements;
- call the kernel connection service;
- return CLI-ready DTOs.

Schema validation may start with the closed JSON schema subset already
accepted for connection type settings. If full JSON Schema support is not
available, the implementation must document and test the supported subset
rather than accepting arbitrary schemas silently.

### CLI

Add:

```text
branespace connections create
branespace connections update
branespace connections disable
branespace connections delete
branespace connections default-set
branespace connections list
branespace connections inspect
```

Command shape should prefer explicit JSON flags for settings and refs:

```text
--settings-json '{"organization_id":"org_..."}'
--secret-refs-json '{"api_key":"os:conn_x.api_key"}'
```

The CLI must not accept raw secret values in Phase 2.

## Data Flow

### Create

1. Parse CLI JSON.
2. Enforce local CLI command authority.
3. Load source connection type declarations.
4. Load durable plugin lifecycle and activation status.
5. Find one activated declaration matching `connection_type_id`.
6. Validate declaring plugin lifecycle.
7. Validate settings and secret refs.
8. Generate a connection id.
9. Call kernel service.
10. In one transaction, insert projection row and append
    `kernel.connection.created`.
11. Return the generated id and current metadata.

### Update

1. Load existing connection.
2. Reject deleted connections.
3. Load the current activated declaration for the connection type.
4. Revalidate full replacement settings and refs.
5. Update projection row and append `kernel.connection.updated`.

Disabled connections may be updated.

### Disable

1. Load existing connection.
2. Return already-disabled if disabled.
3. Return already-deleted if deleted.
4. Set status to disabled and append `kernel.connection.disabled`.

### Delete

1. Load existing connection.
2. Return already-deleted if deleted.
3. Set status to deleted and append `kernel.connection.deleted`.

Secret ref cleanup is out of scope because no writable vault backend exists in
Phase 2.

### Default Set

1. Load connection.
2. Require active status.
3. Require matching `connection_type_id`.
4. Set global default projection and append `kernel.connection.default_set`.

### Default Resolve

1. Load default pointer.
2. Load pointed connection.
3. Return unavailable if missing, disabled, deleted, or declaration-invalid.
4. Return the active connection metadata otherwise.

## Error Handling

The app-service layer should raise bounded command errors for local CLI use.

Error messages may mention:

- connection ids;
- connection type ids;
- requirement names;
- schema field names;
- lifecycle states.

Error messages must not include:

- secret values;
- raw command bodies;
- bearer tokens;
- shell handoff codes;
- stack traces;
- raw environment values;
- dotenv file contents.

Prefer:

```text
missing required secret ref: api_key
```

over:

```text
missing or invalid secret ref os:...
```

## Testing Plan

Tests should be added before implementation in each slice.

Domain tests:

- valid and invalid connection ids;
- status parsing;
- origin validation;
- secret-ref map validation;
- lifecycle event payload validation;
- raw secret-shaped payload rejection.

Kernel service tests:

- create appends event and writes projection;
- update replaces settings and refs;
- update rejects deleted;
- disable active appends one event;
- disable disabled returns no-op;
- delete active tombstones;
- delete deleted returns no-op;
- default-set requires active matching connection type.

SQLite tests:

- migration creates tables and indexes;
- settings/ref JSON round trip;
- status timestamp behavior;
- default pointer round trip;
- deleted connections remain inspectable.

App-service tests:

- creation requires activated declaration;
- creation rejects missing owner lifecycle state;
- creation records declaration digest;
- closed settings validation rejects unknown fields;
- secret-like settings rejected;
- missing required ref rejected;
- unknown ref rejected;
- disabled connection update allowed;
- deleted connection update rejected.

CLI tests:

- create prints generated connection id;
- list shows current metadata without secret values;
- inspect shows settings and refs only;
- default-set reports selected connection id;
- invalid settings JSON exits non-zero.

Architecture tests:

- connection lifecycle code does not import provider SDK modules;
- connection lifecycle code does not import runtime plugin loaders;
- connection lifecycle code does not import concrete vault backends;
- no HTTP mutation route is added;
- raw secret values remain rejected from events and settings.

## Acceptance Criteria

The implementation is complete when:

- a source-only activated provider plugin can own a connection type;
- a trusted CLI command can create a connection instance for that type using
  settings and direct secret refs;
- the generated connection id is returned;
- the connection can be listed and inspected;
- the connection can be updated, disabled, tombstone-deleted, and set as a
  global default;
- lifecycle events are visible in the event ledger;
- projection tables contain no secret values;
- disabled/deleted connections are not usable as defaults;
- no HTTP mutation, Web Shell onboarding, provider SDK call, or vault backend
  behavior exists.

## Open Follow-On Work

Phase 3 should add the first vault backends:

- writable `os:` backend;
- read-only `env:` backend;
- read-only host-configured `dotenv:` backend.

Later phases should add:

- trusted local HTTP mutation through accepted authority;
- Web Shell onboarding;
- runtime `context.get_secret`;
- provider/model scoped permission policy;
- real provider plugins.

## Non-Goals

This design does not add:

- raw secret storage;
- credential encryption;
- OS keychain adapter choice;
- dotenv path configuration;
- runtime secret access;
- provider-specific settings classes;
- provider SDK dependencies;
- model inference provider behavior;
- web search provider behavior;
- Slack integration behavior;
- HTTP routes;
- Web Shell UI;
- connection branes;
- chat, memory, agents, artifacts, or 3D shell behavior.
