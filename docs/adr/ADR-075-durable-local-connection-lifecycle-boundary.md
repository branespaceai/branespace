# ADR-075: Durable Local Connection Lifecycle Boundary

Date: 2026-07-02

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic capability boundary.
ADR-072 accepted provider metadata facets so active provider descriptors stay
small. ADR-073 accepted a typed, text-first `model.infer` invocation
contract. ADR-074 accepted the general connection and secret-vault boundary:

```text
provider or integration plugin
-> source-only connection type declaration
-> host-managed local connection instance
-> host-mediated vault backend
-> approved capability invocation or trusted local command
-> lazy secret resolution for a selected connection
```

ADR-074 Phase 1 is now implemented. Source plugin manifests can declare
inert `connection_types`, connection type declarations have stable digests,
activated plugin contracts expose them through read-only inspection, and
first-party source-only examples exist for OpenAI, Anthropic, Gemini, Ollama,
Brave Search, and Slack.

The project still has no connection instances, no connection defaults, no
connection lifecycle commands, no writable vault backend, no environment or
dotenv backend, no runtime secret resolution, no provider SDK calls, no HTTP
connection mutation, no Web Shell onboarding, and no real provider behavior.

The next architecture slice must decide what it means to create a local
connection instance without collapsing into provider settings or prematurely
implementing vault backends.

## Problem Statement

The dangerous shortcut after source-only connection types is:

```text
plugin settings row
-> raw or loosely referenced API key
-> concrete provider adapter
```

That would repeat the problem ADR-074 rejected. It would blur connection
lifecycle, defaults, provenance, schema drift, disabled state, deletion,
sharing, and future access policy.

A second dangerous shortcut is:

```text
connection instance
-> immediate OS keychain integration
-> provider runtime access
```

That would mix three separate concerns:

- durable connection identity and lifecycle;
- platform-specific credential storage behavior;
- runtime authority to resolve secret material.

The project needs the middle layer first: durable local connection metadata.
A connection should be local, inspectable, validated, and evented before it
can resolve a credential.

## Options Considered

### Option A: Durable Connection Metadata First

Add connection instances, lifecycle events, current-state projections, global
defaults, trusted CLI/app-service commands, settings validation against
activated source declarations, direct secret-ref validation, and bounded
origin metadata.

Do not add real secret value writes, real vault reads, runtime
`context.get_secret`, HTTP mutation, Web Shell onboarding, or provider SDK
calls.

This is the chosen option.

### Option B: Event Replay Only

Represent connections only by replaying events on demand, with no current-state
projection tables.

This is rejected for the first implementation. Event truth remains canonical,
but local inspection, list, default lookup, update, disable, and delete flows
need small deterministic read models. The existing plugin lifecycle and
permission grant code already uses this pattern: append durable events and
maintain a compact projection in the same transaction.

### Option C: Connection Lifecycle Plus First Vault Backend

Implement connection instances together with OS-native credential storage,
`env:`, `dotenv:`, and runtime secret reads.

This is rejected as the next slice. It is too broad and would force platform
credential behavior, fallback file behavior, runtime access policy, and
connection provenance to stabilize together.

## Decision

Use Option A.

branespace adopts this boundary:

> A durable local connection instance is host-managed metadata that binds an
> activated source connection type to a display name, validated non-secret
> settings, direct secret refs, lifecycle state, and provenance. It is
> durable and inspectable, but it does not read or write secret values in this
> phase.

This ADR accepts ADR-074 Phase 2 as a metadata-only durable lifecycle slice.
It does not accept real vault backends or runtime secret resolution.

## Definitions

A **connection type** remains source-only plugin-declared contract data.

A **connection instance** is host-managed local user state with:

- host-generated `connection_id`;
- user-editable `display_name`;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- validated non-secret `settings`;
- direct `secret_refs`;
- event-derived lifecycle state.

A **connection default** is an event-derived pointer. The first accepted scope
is:

```text
global default per connection type
```

A **usable connection** is active, not deleted, valid against the current
activated declaration, and not blocked by schema drift.

A **secret ref** remains an address in compact form:

```text
namespace:name
```

It is not authority and is not proof that a readable secret exists.

## Boundary Rules

### 1. Phase 2 Is Metadata-Only

Phase 2 may persist and inspect connection metadata:

- connection ids;
- display names;
- connection type ids;
- declaring plugin ids;
- connection type digests;
- non-secret settings;
- direct secret refs;
- lifecycle state;
- default pointers;
- bounded origin data.

Phase 2 must not persist or return secret values. It must not read `os:`,
`env:`, or `dotenv:` backends. It must not expose runtime secret resolution.

### 2. Connection Creation Requires An Activated Declaration

Creating a connection requires exactly one matching activated connection type
declaration.

The declaring plugin must be installed, enabled, and activated. Source-only
activated plugins are valid connection type owners.

Connection creation validates:

- settings are a JSON object;
- settings satisfy the closed connection type settings schema;
- settings contain no secret-like field names or raw secret-shaped values;
- all required secret refs are present;
- no unknown secret-ref requirement names are present;
- every secret ref parses as `namespace:name`.

Missing required secret refs block creation. Draft or incomplete connection
state remains out of scope.

### 3. Connection Type Digests Are Recorded

Create and update events record the stable digest of the connection type
declaration used for validation:

```text
connection_type_digest
```

Runtime use later remains conservative:

- the current activated declaration must still exist;
- the current connection metadata must validate against it;
- a digest mismatch is inspectable schema drift, not permission to silently
  reinterpret old settings.

### 4. Lifecycle Events Are Canonical

Successful lifecycle event types are:

```text
kernel.connection.created
kernel.connection.updated
kernel.connection.disabled
kernel.connection.deleted
kernel.connection.default_set
```

All connection lifecycle events use source:

```text
kernel.connections
```

Create and update events include a full replacement snapshot:

- `connection_id`;
- `display_name`;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- `settings`;
- `secret_refs`;
- bounded `origin`.

Disable and delete events include:

- `connection_id`;
- bounded `origin`.

Default-set events include:

- `connection_type_id`;
- `connection_id`;
- bounded `origin`.

### 5. Current-State Tables Are Projections

SQLite may store current connection state in projection tables for efficient
inspection and command validation.

Conceptual projection tables:

```text
connections
connection_defaults
```

These tables are not canonical truth. They are maintained in the same
transaction as lifecycle event appends. Their role is equivalent to existing
plugin lifecycle and permission grant projection tables.

### 6. Lifecycle States Are Small

The first connection states are:

```text
active
disabled
deleted
```

Creation produces `active`.

Disabled connections remain inspectable and updateable by trusted local
authority, but are not usable for runtime secret resolution, default
selection, or future provider calls.

Deleted connections are tombstones. They remain inspectable for provenance,
but cannot be updated, disabled, selected as default, used for runtime secret
resolution, or used for provider calls.

### 7. Updates Are Full Snapshots

The update command replaces the connection display name, settings, and direct
secret refs as a full validated snapshot.

Patch semantics are deferred. Full snapshots keep event payloads simple,
audit-friendly, and easy to project.

### 8. Idempotent No-Op Commands Avoid Event Noise

Disabling an already disabled connection returns an already-disabled result
without appending another lifecycle event.

Deleting an already deleted connection returns an already-deleted result
without appending another lifecycle event.

Creation is not idempotent in this ADR because connection ids are
host-generated and never reused. Command idempotency for local HTTP mutation
remains a later surface concern.

### 9. Defaults Are Separate State

Default selection must not be stored as a mutable field on the connection.

The first default scope is global per connection type. Setting a default
requires the connection to exist, be active, and match the requested
connection type.

If a default connection is later disabled, deleted, missing, or invalid
against the current declaration, default resolution returns unavailable. It
does not silently choose another connection.

### 10. Secret Lifecycle Events Remain Metadata-Only

ADR-074 accepted metadata-only secret lifecycle events:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

Phase 2 may reserve validators and test fakes for these event shapes, but it
does not store real secret values and does not implement real vault writes.

If future combined onboarding creates host-generated refs, it may append
secret lifecycle events only after the vault operation succeeds. That belongs
with the first writable vault backend unless a test-only fake is used.

Secret lifecycle events must never include:

- secret values;
- decrypted data;
- bearer tokens;
- OAuth tokens;
- raw environment values;
- raw dotenv values;
- raw HTTP headers;
- sensitive credential paths;
- failed attempt bodies;
- stack traces.

### 11. Origin Is Bounded

Connection lifecycle events include a small bounded `origin` object.

The first accepted origin shape is:

```text
origin:
  surface: cli | local_http | web_shell | runtime
  command_id: optional bounded id
  authority: trusted_local_command
```

Phase 2 command paths use:

```text
surface: cli
authority: trusted_local_command
```

Origin must not include bearer tokens, shell handoff codes, raw request
bodies, secret values, stack traces, session data, or unbounded headers.

### 12. Trusted Local Commands First

Phase 2 exposes app-service and CLI command paths.

Local HTTP mutation and Web Shell onboarding remain out of scope. They may
follow later only through ADR-040 local HTTP command authority and ADR-042
shell authority handoff discipline.

### 13. Provider Runtime Remains Out Of Scope

Connection instances do not register providers, handlers, capabilities,
models, routes, or provider metadata facet values.

Provider plugins may not receive secret material from Phase 2. Runtime
`context.get_secret("api_key")` remains a future ADR/implementation slice
after vault backends exist.

## Component Shape

The implementation should keep the split narrow.

Kernel domain:

```text
branespace/kernel/domain/connections.py
```

Responsibilities:

- connection id validation;
- lifecycle states;
- lifecycle event constants;
- origin validation;
- secret-ref map validation;
- event payload validation;
- default scope vocabulary;
- non-secret settings payload validation.

Kernel ports:

```text
branespace/kernel/ports/connections.py
```

Responsibilities:

- projection store protocol for current connection state;
- global default projection protocol.

Kernel services:

```text
branespace/kernel/services/connections/service.py
```

Responsibilities:

- lifecycle transition rules;
- append events;
- update projections inside transactions;
- no plugin discovery;
- no SQLite imports;
- no vault backend imports.

Data layer:

```text
branespace/data_layer/sqlite/connections/store.py
branespace/data_layer/sqlite/migrations/0006_connections.sql
```

Responsibilities:

- connection projection table;
- default projection table;
- JSON serialization for settings and secret refs;
- no secret value storage.

App services:

```text
branespace/app/services/connections/commands.py
branespace/app/services/connections/queries.py
branespace/app/services/connections/dtos.py
```

Responsibilities:

- trusted local command policy;
- source catalog discovery;
- activation/lifecycle checks;
- activated connection type lookup;
- schema validation against the declaration;
- digest recording;
- CLI-ready DTOs.

CLI:

```text
branespace connections create
branespace connections update
branespace connections disable
branespace connections delete
branespace connections default-set
branespace connections list
branespace connections inspect
```

Read commands are accepted in Phase 2 because mutation without inspection is
poor local UX and difficult to verify.

## Data Flow

Create:

```text
CLI
-> app-service command policy
-> source + lifecycle + activation lookup
-> connection type declaration validation
-> closed settings validation
-> secret-ref map validation
-> host connection id generation
-> kernel connection service
-> projection write + event append in one transaction
-> CLI result
```

Update:

```text
CLI
-> current connection lookup
-> reject deleted
-> current activated declaration validation
-> full replacement settings/ref validation
-> projection update + event append
```

Disable:

```text
CLI
-> current connection lookup
-> no-op if already disabled or deleted
-> projection status update + event append
```

Delete:

```text
CLI
-> current connection lookup
-> no-op if already deleted
-> tombstone projection update + event append
```

Default set:

```text
CLI
-> current connection lookup
-> require active and matching connection type
-> default projection update + event append
```

Default resolve:

```text
query default pointer
-> load pointed connection
-> return unavailable if missing, disabled, deleted, or declaration-invalid
```

## Error Handling

Errors must be plain and local. They should identify the violated contract
without leaking secret material.

Allowed error examples:

```text
connection type is not activated
connection settings do not match schema
missing required secret ref: api_key
unknown secret ref requirement: webhook_secret
connection is deleted
default connection is unavailable
```

Errors should prefer requirement names over echoing full secret refs. A secret
ref is an address, not a secret, but avoiding unnecessary echoing reduces
operator mistakes and future UI leakage.

## Testing Expectations

Implementation should add focused tests for:

- domain connection id, status, origin, and payload validation;
- secret-ref map validation;
- event payload parsing;
- service lifecycle transitions;
- no-op disable/delete behavior;
- default-set and default-unavailable behavior;
- SQLite migration and projection serialization;
- app-service activated declaration lookup;
- connection type digest recording;
- closed settings schema enforcement;
- required and unknown secret-ref validation;
- CLI create/list/inspect/default-set smoke paths;
- architecture guards proving no provider SDKs, vault backends, plugin runtime
  loading, HTTP mutation routes, or raw secret event payloads are introduced.

## Non-Goals

ADR-075 does not add:

- real secret value write/update/delete;
- real `os:` credential backend;
- real `env:` backend;
- real `dotenv:` backend;
- runtime secret reads;
- `context.get_secret`;
- public `connection.secret.read` capability;
- HTTP mutation routes;
- Web Shell onboarding;
- provider SDK calls;
- OpenAI, Anthropic, Gemini, Ollama, Brave Search, or Slack runtime behavior;
- provider/model scoped permission grants;
- model picker behavior;
- provider metadata facet values;
- connection branes;
- secret read audit events;
- enterprise vault backends;
- cloud sync;
- marketplace;
- chat, memory, agents, artifacts, or 3D shell behavior.

## Consequences

Connection lifecycle becomes a first-class local substrate without turning
credentials into settings.

Provider and integration onboarding can later build on durable connection
state instead of inventing provider-specific configuration tables.

The first real vault backend can be implemented as a separate slice with a
clearer contract: it will attach secret value storage behavior to already
defined connection metadata.

The first real provider plugins can later depend on:

```text
activated connection type
-> durable connection instance
-> usable selected/default connection
-> host-mediated secret resolution
-> approved capability invocation
```

without changing the connection lifecycle model.

## Companion Spec

The companion design is:

```text
docs/superpowers/specs/2026-07-02-durable-local-connection-lifecycle-boundary-design.md
```
