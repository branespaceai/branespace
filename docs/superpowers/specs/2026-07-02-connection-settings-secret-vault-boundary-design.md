# Connection Settings And Secret Vault Boundary Design

Date: 2026-07-02

## Status

Accepted. Companion to ADR-074.

## Target ADR

ADR-074: Connection Settings And Secret Vault Boundary

## Goal

Define the missing local connection and secret-vault boundary before
branespace implements real provider SDK calls.

The design answers one question:

```text
How can users configure provider and integration access without turning
secrets into settings, provider setup into concrete kernel behavior, or
plugin declarations into runtime authority?
```

The answer is:

```text
connection type     = source-only plugin-declared contract
connection instance = host-managed local user state
secret ref          = address, not authority
vault               = host-mediated backend abstraction
runtime access      = lazy, scoped, capability-policy-aware host context
truth               = durable lifecycle events
```

## Current State

The current repository has:

- `SecretRef` with compact string form `<namespace>:<name>`;
- recursive guards that reject raw secret-shaped values in settings and event
  payloads;
- a minimal `SecretVault` port with `has_secret`;
- settings values and `kernel.setting.set` events;
- source-only plugin manifests and inert source discovery;
- event-backed plugin install, enable, activation, and activation digest
  provenance;
- the `model.infer` capability contract;
- a source-only provider metadata facet schema for `model.infer` providers;
- a deterministic local model-inference proof over generic capability
  invocation.

The current repository does not have:

- secret write, update, delete, or read lifecycle;
- OS-native, environment, dotenv, or enterprise vault backends;
- provider or integration connection instances;
- connection type declarations;
- connection defaults;
- runtime plugin access to secret values;
- official OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, or similar
  provider behavior;
- Web Shell onboarding for API keys or service credentials.

## Design Recommendation

Use a general connection contract substrate.

Do not model provider setup as ordinary plugin settings. Do not implement real
OpenAI, Anthropic, Gemini, Ollama, Brave Search, or Slack calls yet. Do not add
provider-specific classes to the kernel.

Instead, introduce a connection boundary with three separate concepts:

1. source-only `connection_type` declarations owned by provider/integration
   plugins;
2. host-managed local `connection_instance` state derived from durable events;
3. host-mediated vault backends that resolve `SecretRef` values only inside an
   approved runtime context.

This is the next substrate needed by ADR-071 through ADR-073 before real model
provider plugins can safely exist.

## Core Concepts

### Connection Type

A connection type is plugin-declared, source-only contract data.

It describes the shape of a configured integration endpoint, such as:

- an OpenAI account;
- an Anthropic account;
- a Gemini account;
- an Ollama local runtime;
- a Brave Search account;
- a Slack workspace;
- a future GitHub token;
- a future enterprise service endpoint.

A connection type declaration should include:

- a plugin-qualified canonical id;
- optional short display aliases;
- a closed non-secret settings schema;
- secret requirements keyed by requirement name;
- a descriptive secret requirement `kind`;
- optional advertised roles;
- optional onboarding hints such as `default_recommended: true`.

Advertised roles are descriptive and diagnostic. A connection type must not
define the full set of allowed consumer plugins. Access is governed by
connection ownership, selected/default connection policy, and capability/
permission decisions.

Source discovery must treat connection types as inert data. A declaration does
not create connection instances, settings, secrets, default pointers, runtime
providers, handlers, permissions, HTTP routes, Web Shell UI, or provider calls.

### Connection Instance

A connection instance is host-managed local user state.

It should have:

- a host-generated canonical `connection_id`;
- a user-editable display name;
- a `connection_type_id`;
- a `declaring_plugin_id`;
- a `connection_type_digest` recording the declaration used for validation;
- closed validated non-secret `settings`;
- direct `secret_refs` keyed by secret requirement name;
- lifecycle derived from events.

Multiple connection instances for the same connection type are allowed. Shared
connection instances are allowed. Users can also create separate instances for
the same provider when they want different credentials or cost/account
separation.

The lifecycle states are:

```text
active
disabled
deleted
```

Missing required secret refs block connection creation. A draft or incomplete
connection state is deferred.

### Connection Default

A default is a separate domain contract/event, not a mutable field on a
connection instance.

The first supported default scope is:

```text
global default per connection type
```

If the pointed connection is disabled, deleted, missing, or invalid against the
current activated connection type declaration, default resolution returns
unavailable. It must not silently select another connection.

### Secret Ref

`SecretRef` remains compact:

```text
namespace:name
```

`namespace` names the vault backend id. `name` is backend-local and opaque to
plugins.

The first namespaces are:

```text
os
env
dotenv
```

The default generated namespace is `os`.

A connection instance may reference secrets across different vault namespaces.
For example, one connection could reference one `os:` secret and one
`env:` secret if its connection type requires multiple credentials.

The host should generate refs by default. A generated ref should include the
generated connection id:

```text
os:<connection_id>.<requirement_name>
```

Advanced users may provide explicit refs. Explicit/shared refs are not owned by
the connection unless the host has explicit metadata proving exclusive
ownership.

## Connection Type Declaration Shape

This is conceptual vocabulary, not the final manifest schema:

```text
connection_types:
  - id: ai.branespace.provider.openai.connection.account
    display_name: OpenAI
    aliases: [openai]
    settings_schema:
      type: object
      additionalProperties: false
      properties:
        organization_id:
          type: string
        base_url:
          type: string
      required: []
    secret_requirements:
      api_key:
        kind: api_key
        required: true
        display_name: API key
    advertised_roles:
      - model.infer
    default_recommended: true
```

The declaration itself must be closed: unknown declaration fields are rejected.

The settings schema must be explicit and closed for the first slice. Unknown
connection instance settings are rejected. Raw secret-shaped settings remain
rejected even if a plugin mistakenly declares a field such as `api_key`.

Secret requirement `kind` is descriptive metadata for UI, diagnostics, and
audit. It is not authority and does not require the host to inspect secret
value contents in the first slice.

## First-Party Source Examples

ADR-074 should include first-party examples for separate source-only provider
or integration manifests:

```text
plugins/provider.openai/plugin.json
plugins/provider.anthropic/plugin.json
plugins/provider.gemini/plugin.json
plugins/provider.ollama/plugin.json
plugins/search.brave/plugin.json
plugins/channel.slack/plugin.json
```

These examples are source-only connection type declarations. They must not
declare active runtime provider behavior or `model.infer` provider handlers
until those handlers exist.

`core.models` remains the contract steward for model inference capability and
model provider metadata facets. It should not own every provider connection
type.

## Connection Type Digest

Each connection type declaration should have a stable normalized digest:

```text
connection_type_digest = sha256:<digest>
```

Connection create and update events record the digest they validated against.
This mirrors the current plugin activation manifest digest discipline.

Runtime use is conservative:

- the current activated declaration must still exist;
- the connection projection must still validate against the current activated
  declaration before secrets resolve;
- digest mismatch should be inspectable as schema drift instead of silently
  reinterpreting old settings under a changed plugin declaration.

## Lifecycle Events

Connection truth is event-first. Tables and read models are projections.

Successful connection lifecycle events:

```text
kernel.connection.created
kernel.connection.updated
kernel.connection.disabled
kernel.connection.deleted
kernel.connection.default_set
```

Connection create and update events include:

- `connection_id`;
- `display_name`;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- closed validated `settings`;
- direct `secret_refs`;
- bounded `origin`.

Connection ids are host-generated and never reused.

Deletion is tombstone deletion. A deleted connection remains in the append-only
ledger for provenance, but it is unavailable for runtime use, default
selection, active lists, and secret resolution.

Successful secret lifecycle events:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

Secret lifecycle events are metadata-only. They may include:

- the `secret_ref`;
- vault namespace;
- owning connection id when generated for a connection;
- requirement name when applicable;
- owning plugin or provider context when applicable;
- bounded `origin`.

They must not include:

- secret values;
- decrypted data;
- bearer tokens;
- OAuth tokens;
- raw environment values;
- raw dotenv values;
- raw HTTP headers;
- sensitive credential paths;
- failure attempts;
- stack traces.

First slice appends success events only. Failed secret attempts are not
evented. Secret reads do not append events in the first slice.

## Origin Object

Connection and secret lifecycle events must include a small bounded `origin`
object.

Conceptual shape:

```text
origin:
  surface: cli | local_http | web_shell | runtime
  command_id: optional bounded id
  authority: trusted_local_command
```

The origin object uses the existing event payload model. ADR-074 does not
require an event-store schema change.

Origin must not contain authority bearer tokens, shell handoff codes, raw
request bodies, secret values, stack traces, session data, or unbounded user
agent/header data.

## Vault Semantics

Vaults are a host abstraction. `SecretRef` is an address, not authority.

The first writable vault backend should be OS-native credential storage behind
the portable namespace:

```text
os:
```

ADR-074 should defer the concrete OS adapter mechanism. The implementation
plan can decide between a dependency such as `keyring`, platform APIs,
platform command-line tools, or another mechanism after evaluating packaging,
testability, and platform behavior.

Read-only fallback backends:

```text
env:
dotenv:
```

`env:` reads process environment variables. `dotenv:` reads a single
host-configured dotenv file. Plugins must not choose arbitrary dotenv paths.

`env:` and `dotenv:` are lower-assurance local fallbacks, but they are
first-class because many local users will use them.

## Secret Access Semantics

Runtime access is lazy and host-mediated.

Conceptually:

```text
context.get_secret("api_key")
```

The plugin requests a requirement name for the selected connection. The host
resolves the requirement to a `SecretRef`, checks that the connection is active
and usable, checks the runtime context, reads the vault backend, and returns the
secret value ephemerally.

The host must not provide:

- an eager dict of every secret;
- secrets for other active connections by enumeration;
- direct vault backend handles;
- decrypted durable storage;
- decrypted event or trace payloads;
- long-lived decrypted process caches.

## Authority And Access Policy

Connection and secret mutation is trusted local command authority, not generic
plugin authority.

The first implementation should expose an app-service and CLI command path.
Local HTTP mutation and Web Shell onboarding may follow only through the
accepted local HTTP command authority and shell handoff model from ADR-040 and
ADR-042. Unauthenticated generic HTTP mutation is out of scope.

Connection creation requires:

- source declaration present;
- declaring plugin installed;
- declaring plugin enabled;
- declaring plugin activated;
- source-only activation is sufficient;
- closed settings validation succeeds;
- required secret refs are present;
- secret refs parse;
- unknown secret ref keys are rejected.

The implementation may need to adjust activation rules so source-only contract
plugins with no runtime entrypoints can be activated when their purpose is to
declare inert contracts such as connection types. Runtime loading remains a
separate later state.

Secret existence/readiness diagnostics are separate. Missing required refs
block creation.

Runtime use should reuse the existing capability and permission system where
possible. Do not introduce a public `connection.secret.read` capability in the
first slice.

The declaring provider plugin may use a user-selected or default connection of
its own type during an approved capability invocation. Cross-plugin use of
another plugin's connection instance requires an explicit grant or later
accepted policy. No plugin may silently enumerate or use all active
connections.

The host may expose a combined onboarding command that accepts connection
settings plus secret values. Internally it stores secrets, appends metadata-only
secret lifecycle events, appends the connection lifecycle event, sanitizes
failures, and performs best-effort cleanup if a partial failure occurs. Raw
secret values must never appear in the resulting durable events.

## Disabled And Deleted Semantics

A disabled connection remains inspectable and manageable by trusted local
authority. It may be updated, re-enabled in a later accepted command, or
deleted.

A disabled connection must not be usable for:

- runtime secret resolution;
- default connection selection;
- capability-backed provider calls.

A deleted connection is a tombstone. It remains in event history, but it is not
active local state.

## Secret Delete Semantics

Deleting a connection should delete host-generated writable refs that are owned
exclusively by that connection by default. The host appends metadata-only
secret delete events for successful deletes.

Explicit or shared refs are not deleted automatically unless the user
explicitly asks. Read-only `env:` and `dotenv:` refs are never deleted by
branespace.

Updating a secret value overwrites the existing ref in place in the first
slice and appends `kernel.secret.updated`. Secret versioning is deferred.

## High-Level Implementation Phases

ADR-074 should include these phases as guidance, not as detailed
implementation instructions.

### Phase 1: Source-Only Contract Boundary

Add source manifest `connection_types`, validation vocabulary, connection type
digesting, source catalog inclusion, activation digest inclusion, and
inspection-ready contract data. No runtime provider behavior.

### Phase 2: Durable Local Connection Lifecycle

Add app-service and CLI command paths for connection create/update/disable/
delete/default-set. Add event-derived projections. Add metadata-only secret
lifecycle events. Use in-memory or fake vault adapters where useful for tests.

### Phase 3: First Vault Backends

Add writable `os:` using OS-native credential storage and read-only `env:` and
host-configured `dotenv:` fallback backends.

### Phase 4: Trusted Local HTTP Mutation

Expose local HTTP connection/secret mutation only through ADR-040 and ADR-042
authority and bounded idempotency discipline.

### Phase 5: Web Shell Onboarding

Add user-friendly local setup for connection instances and API keys in the
temporary Web Shell. It remains authority-gated and replaceable.

### Phase 6: Real Provider Plugins

OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, and other plugins may
consume connections during approved capability invocations. Provider SDK calls
remain a separate implementation plan or ADR slice.

## Options

### Option A: Connection Contract Substrate

Define source-only connection types, durable connection lifecycle events, vault
abstraction, scoped secret refs, and host-mediated runtime access.

Chosen. It matches the microkernel/plugin model and generalizes beyond model
providers.

### Option B: Settings With Secret Refs

Store connection-like blobs as plugin settings with secret refs.

Rejected. It blurs settings and secrets, weakens lifecycle provenance, and
makes shared/default connection semantics awkward.

### Option C: Provider Config First

Implement OpenAI, Anthropic, Gemini, and Ollama provider configuration directly
around `model.infer`.

Rejected. It bakes provider assumptions into early code and does not generalize
to Slack, Brave Search, GitHub, enterprise vaults, or third-party plugins.

## Non-Goals

This design does not add:

- Python implementation code;
- migrations;
- CLI commands;
- HTTP routes;
- Web Shell UI;
- official provider SDK calls;
- real provider runtime plugins;
- provider metadata facet values;
- provider/model scoped grants;
- model picker behavior;
- connection branes;
- secret read audit events;
- secret value versioning;
- enterprise vault backends;
- cloud sync;
- marketplace;
- chat, memory, agents, artifacts, or 3D shell behavior.

## Architecture Guard Expectations

Future implementation should update architecture guards so that:

- top-level `plugins/` remains a source catalog and not a Python package;
- source discovery reads connection types as inert manifest data only;
- runtime plugins do not receive direct vault handles;
- raw secret values remain rejected from settings and event payloads;
- mutating HTTP routes remain explicitly admitted and authority-gated;
- provider SDK dependencies stay out of the kernel;
- `core.models` does not become the owner of concrete provider connections;
- `connection_types` do not become arbitrary unclosed JSON blobs.
