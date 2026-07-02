# ADR-074: Connection Settings And Secret Vault Boundary

Date: 2026-07-02

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic capability boundary.
ADR-072 accepted provider metadata facets so active provider descriptors do
not absorb capability-specific metadata. ADR-073 accepted a typed,
text-first `model.infer` invocation contract and then proved it with a
deterministic local provider path.

The project still has no official provider SDK calls, no provider
credentials, no provider/model scoped grants, no provider connection
instances, no model picker, no provider defaults, no chat behavior, and no
agentic engine behavior.

That absence is intentional. Real provider implementations need a credential
and connection boundary first. OpenAI, Anthropic, Gemini, Ollama, Brave
Search, Slack, GitHub, enterprise APIs, and future third-party integrations
all need local user-managed configuration. Some are cloud API accounts with
API keys. Some are local runtimes such as Ollama. Some are workspace
integrations such as Slack. Some future enterprise users will need existing
vaults. Many non-enterprise local users will expect a simple API-key setup
flow and may use environment variables or a local dotenv file.

The current substrate has only the early reserved secret boundary:

- `SecretRef` uses compact string form `<namespace>:<name>`;
- settings and event payload validation reject raw secret-shaped values;
- the current `SecretVault` port only checks `has_secret`;
- no secret read, write, update, delete, or vault backend lifecycle exists;
- plugin settings schemas are source-only contract data and do not validate
  arbitrary runtime writes yet.

Provider setup must not become raw plugin settings. A settings row such as:

```text
provider.openai.api_key = "sk-..."
```

would violate ADR-003. A generic settings blob such as:

```text
provider.openai.connection = {...}
```

would also blur lifecycle, provenance, defaults, shared credentials, deletion,
disabled state, and runtime authority.

The project needs a general local connection and vault boundary before adding
official provider plugins.

## Problem Statement

The dangerous shortcut is:

```text
model provider plugin -> private settings -> raw API key -> provider SDK
```

That shape would hide credentials, provider account selection, sharing,
defaults, deletion, auditability, and cross-plugin access inside concrete
provider code.

A second dangerous shortcut is:

```text
connection type -> allowed consumer plugin list -> secret read authority
```

No connection type declaration can foresee every future plugin that might
legitimately need access to a service. For example, an OpenAI billing
dashboard plugin may need OpenAI account access but not `model.infer`.
Access must be policy-mediated, not hard-coded into the connection type.

The required shape is:

```text
provider or integration plugin
-> source-only connection type declaration
-> host-managed local connection instance
-> host-mediated vault backend
-> approved capability invocation or trusted local command
-> lazy secret resolution for a selected connection
```

The project must define:

- what a connection type is;
- what a connection instance is;
- how settings and secret refs are split;
- how local vault namespaces work;
- how connection lifecycle is durably recorded;
- how defaults are represented;
- how disabled and deleted connections behave;
- how runtime plugins may receive secret material;
- how first implementation phases should be ordered.

## Options Considered

### Option A: Connection Contract Substrate

Define source-only connection type declarations, host-managed connection
instances, durable connection lifecycle events, vault namespace abstraction,
metadata-only secret lifecycle events, and host-mediated lazy runtime secret
access.

This is the chosen option. It fits the microkernel/plugin architecture and
generalizes beyond model providers.

### Option B: Settings With Secret Refs

Store connection-like objects as ordinary plugin settings whose secret fields
hold `SecretRef` values.

This is rejected. It preserves the raw-secret guard but loses connection
lifecycle semantics. Shared connections, multiple accounts for one provider,
defaults, disabled state, deletion behavior, connection type validation,
schema drift detection, and onboarding would all become ad hoc settings
behavior.

### Option C: Provider Config First

Implement OpenAI, Anthropic, Gemini, Ollama, and similar provider
configuration directly around `model.infer`.

This is rejected. It would create visible progress but bake provider-specific
assumptions into the wrong layer. It would not generalize to Slack, Brave
Search, GitHub, enterprise vaults, local runtimes, or third-party plugins.

### Option D: Full Enterprise Vault System Now

Design and implement OS credential storage, environment variables, dotenv,
HashiCorp Vault, cloud secret managers, enterprise policy, rotation, leasing,
read audit, and user identity together.

This is rejected. Vault abstraction is necessary, but enterprise vault breadth
is too large for the current architecture slice.

## Decision

Use Option A.

branespace adopts this boundary:

> Connections are host-managed local configuration objects whose shape is
> declared by plugins as inert source contracts. Secrets are stored behind
> host-mediated vault backends and referenced by compact `SecretRef` values.
> Runtime plugins receive secret material only lazily, ephemerally, and in the
> context of an approved operation using a selected usable connection.

This ADR does not add implementation code. It defines the accepted design
direction for connection types, connection instances, local vault namespaces,
secret lifecycle events, runtime secret access, and phased implementation.

## Definitions

A **connection type** is source-only plugin-declared contract data describing
the settings and secret requirements for a class of integration endpoint.

A **connection instance** is host-managed local user state that binds a
connection type to a display name, validated non-secret settings, and direct
secret refs.

A **connection default** is an event-derived pointer from a scope to a
connection instance. The first accepted scope is a global default per
connection type.

A **secret ref** is a compact address:

```text
namespace:name
```

It is not authority.

A **vault namespace** is the first segment of a `SecretRef`. It selects a
host-configured vault backend such as `os`, `env`, or `dotenv`.

## Boundary Rules

### 1. Connection Types Are Source-Only Plugin Contracts

Provider and integration plugins declare their own connection types.

Examples:

```text
ai.branespace.provider.openai.connection.account
ai.branespace.provider.anthropic.connection.account
ai.branespace.provider.gemini.connection.account
ai.branespace.provider.ollama.connection.runtime
ai.branespace.search.brave.connection.account
ai.branespace.channel.slack.connection.workspace
```

Connection type declarations are inert during source discovery. They do not:

- create connection instances;
- write settings;
- write secrets;
- register active providers;
- register handlers;
- grant permissions;
- create defaults;
- expose HTTP routes;
- create Web Shell UI;
- call provider APIs.

The first implementation should allow source-only activated plugins to
declare connection types. A plugin does not need runtime entrypoints merely to
declare inert connection contracts.

### 2. Connection Types Are Closed Explicit Declarations

A connection type declaration must reject unknown declaration fields.

Conceptual declaration fields include:

- canonical plugin-qualified id;
- optional display aliases;
- display name;
- closed non-secret settings schema;
- secret requirements keyed by requirement name;
- descriptive secret requirement `kind`;
- optional advertised roles;
- onboarding hints such as `default_recommended: true`.

The first slice should require closed settings schemas for connection
instances. Unknown settings are rejected. Raw secret-shaped settings are still
rejected even if a plugin mistakenly declares a field such as `api_key`.

Secret requirement `kind` is descriptive metadata for UI, diagnostics, and
audit. It is not authority and does not require inspecting secret value
contents.

Advertised roles are not allowed-consumer lists. They may describe likely
uses, such as `model.infer` or `web.search`, but access remains governed by
host policy, connection ownership, selected/default connection policy, and
capability permission decisions.

### 3. Connection Instances Are Dedicated Local State

Connection instances must not be stored as generic settings rows.

A connection instance has, conceptually:

- host-generated `connection_id`;
- user-editable display name;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- validated non-secret `settings`;
- direct `secret_refs`;
- event-derived lifecycle state.

The first lifecycle states are:

```text
active
disabled
deleted
```

Multiple connection instances of the same type are allowed. Shared connection
instances are allowed. Users may also create separate instances for separate
API keys, budgets, organizations, workspaces, or plugin cost separation.

Missing required secret refs block connection creation. A draft/incomplete
connection state is not accepted by this ADR.

### 4. Connection Type Digests Preserve Provenance

Each connection type declaration should have a stable normalized digest:

```text
sha256:<digest>
```

`kernel.connection.created` and `kernel.connection.updated` events must record
the `connection_type_digest` used for validation. This mirrors the plugin
activation manifest digest discipline.

Runtime use is conservative:

- the current activated declaration must still exist;
- the connection projection must validate against the current declaration
  before secrets resolve;
- digest mismatch is inspectable schema drift, not permission to reinterpret
  old settings silently.

### 5. Connection Defaults Are Separate Events

Default selection must not be a mutable field on a connection instance.

The first supported default is:

```text
global default per connection type
```

Default state is derived from `kernel.connection.default_set`.

If the pointed connection is disabled, deleted, missing, or invalid against
the current activated declaration, default resolution returns unavailable. It
must not silently choose another connection.

### 6. Connection Lifecycle Is Event-First

Accepted successful connection lifecycle events:

```text
kernel.connection.created
kernel.connection.updated
kernel.connection.disabled
kernel.connection.deleted
kernel.connection.default_set
```

Connection create and update events include:

- `connection_id`;
- display name;
- `connection_type_id`;
- `declaring_plugin_id`;
- `connection_type_digest`;
- closed validated settings;
- direct secret refs;
- bounded `origin`.

Connection ids are host-generated and never reused.

Deletion is tombstone deletion. Deleted connections remain in the append-only
ledger for provenance, but they are unavailable for runtime use, default
selection, active lists, and secret resolution.

### 7. Secret Lifecycle Events Are Metadata-Only

Accepted successful secret lifecycle events:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

These events may include:

- `secret_ref`;
- vault namespace;
- owning connection id when generated for a connection;
- requirement name when applicable;
- owning plugin/provider context when applicable;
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
- failed attempts;
- stack traces.

First slice appends success events only. Secret read events are not appended in
the first slice.

### 8. Event Origin Is Bounded Payload Data

Connection and secret lifecycle events must include a small bounded `origin`
object in the event payload.

Conceptual shape:

```text
origin:
  surface: cli | local_http | web_shell | runtime
  command_id: optional bounded id
  authority: trusted_local_command
```

This uses the existing event payload model. ADR-074 does not require an event
store schema change.

The origin object must not contain bearer tokens, shell handoff codes, raw
request bodies, secret values, stack traces, session data, or unbounded
headers/user-agent data.

### 9. Vault Namespaces Are Host-Configured

The compact `SecretRef` form remains:

```text
namespace:name
```

The first namespaces are:

```text
os
env
dotenv
```

`os:` is the default portable namespace. The first writable backend should be
OS-native credential storage. ADR-074 does not choose the concrete adapter
mechanism. A later implementation plan may evaluate platform APIs, platform
commands, a dependency such as `keyring`, or another mechanism.

`env:` is a read-only process environment backend.

`dotenv:` is a read-only fallback backed by a single host-configured dotenv
file. Plugins must not choose arbitrary dotenv file paths.

A connection instance may reference secrets across multiple namespaces.

### 10. Host-Generated Refs Are The Default

When a user supplies a secret value through a trusted local command, the host
should generate a ref by default:

```text
os:<connection_id>.<requirement_name>
```

Advanced users may provide explicit refs, including `env:` and `dotenv:`
refs. Direct `secret_refs` are stored on the connection instance.

Host-generated refs owned exclusively by a connection may be deleted when the
connection is deleted. Explicit/shared refs are not deleted automatically
unless the user explicitly requests it. Read-only `env:` and `dotenv:` refs
are never deleted by branespace.

Updating a secret value overwrites the existing ref in place in the first
slice and appends `kernel.secret.updated`. Secret versioning is deferred.

### 11. Secret Access Is Lazy And Host-Mediated

Runtime plugins must not receive direct vault handles or an eager dictionary
of all connection secrets.

A provider plugin should access secret material lazily through host context,
conceptually:

```text
context.get_secret("api_key")
```

The host maps the requirement name to the selected connection's `SecretRef`,
checks that the connection is usable, checks the runtime context, reads the
vault backend, and returns the secret value ephemerally.

The host must not persist decrypted values in events, traces, settings,
projection rows, logs, or long-lived process caches.

### 12. Connection And Secret Mutation Requires Trusted Local Authority

Connection and secret mutation is trusted local command authority, not generic
plugin authority.

The first implementation should use app-service and CLI command paths.

Local HTTP mutation and Web Shell onboarding may follow only through the
accepted local HTTP command authority and shell handoff model from ADR-040 and
ADR-042. Unauthenticated generic HTTP mutation remains out of scope.

The host may expose a combined onboarding command that accepts connection
settings plus secret values. Internally it stores secrets, appends
metadata-only secret lifecycle events, appends the connection lifecycle event,
sanitizes failures, and performs best-effort cleanup after partial failure.
Raw secret values must never appear in resulting durable events.

### 13. Runtime Access Reuses Capability And Permission Policy

ADR-074 does not introduce a public `connection.secret.read` capability.

The declaring provider plugin may use a user-selected or default connection of
its own type during an approved capability invocation.

Cross-plugin use of another plugin's connection instance requires an explicit
grant or later accepted policy. No plugin may silently enumerate or use all
active connections.

### 14. Disabled Connections Are Hard Runtime Stops

A disabled connection remains inspectable and manageable by trusted local
authority.

A disabled connection must not be usable for:

- runtime secret resolution;
- default connection selection;
- capability-backed provider calls.

If a disabled connection is still pointed to by default events, default
resolution returns unavailable.

## First-Party Connection Type Examples

ADR-074 accepts source-only first-party connection type examples as the next
direction, preferably in separate provider/integration plugin manifests:

```text
plugins/provider.openai/plugin.json
plugins/provider.anthropic/plugin.json
plugins/provider.gemini/plugin.json
plugins/provider.ollama/plugin.json
plugins/search.brave/plugin.json
plugins/channel.slack/plugin.json
```

These manifests may declare connection types now. They must not declare active
runtime provider behavior, runtime entrypoints, or active `model.infer`
providers until provider handlers exist.

`core.models` remains the source contract steward for model inference
capability and model provider metadata facets. It should not own every
provider connection type.

## High-Level Implementation Phases

These phases are guidance. A detailed implementation plan must still split
work into focused, test-driven slices.

### Phase 1: Source-Only Contract Boundary

Add source manifest `connection_types`, validation vocabulary, connection type
digesting, source catalog inclusion, activation digest inclusion, and
inspection-ready contract data.

No runtime provider behavior.

### Phase 2: Durable Local Connection Lifecycle

Add app-service and CLI command paths for connection create, update, disable,
delete, and default-set. Add event-derived projections. Add metadata-only
secret lifecycle events. Use in-memory or fake vault adapters where useful for
tests.

### Phase 3: First Vault Backends

Add writable `os:` using OS-native credential storage. Add read-only `env:`
and host-configured `dotenv:` fallback backends.

### Phase 4: Trusted Local HTTP Mutation

Expose local HTTP connection and secret mutation only through ADR-040 and
ADR-042 authority and bounded idempotency discipline.

### Phase 5: Web Shell Onboarding

Add a local user-friendly connection and API key setup surface in the
temporary Web Shell. It remains authority-gated and replaceable.

### Phase 6: Real Provider Plugins

OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, and other plugins may
consume connections during approved capability invocations. Provider SDK calls
remain a separate implementation plan or ADR slice.

## Non-Goals

ADR-074 does not add:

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

## Consequences

Provider and integration work can proceed without converting secrets into
settings or concrete provider code into kernel behavior.

The kernel will need new abstract connection and vault contracts, but concrete
provider behavior remains in plugins and concrete vault backends remain host
adapters.

Activation and source catalog machinery will likely need to include
`connection_types` in manifest validation and digesting. The implementation
may also need to refine activation so source-only contract plugins can be
activated without runtime entrypoints.

Connection mutation introduces a new durable event family. It must preserve
the same event-ledger discipline as plugin activation, permission grants,
settings, branes, relations, and capability traces.

The project still needs separate future decisions for provider/model scoped
permission grants, provider metadata facet values, provider/model defaults,
real provider SDK calls, durable model invocation events, streaming,
conversation, memory, agents, artifacts, and Web Shell onboarding.

## Companion Spec

The accepted companion design is:

```text
docs/superpowers/specs/2026-07-02-connection-settings-secret-vault-boundary-design.md
```
