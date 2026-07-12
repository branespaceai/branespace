# ADR-076: First Vault Backends And Combined Onboarding Boundary

Date: 2026-07-02

## Status

Accepted

## Context

ADR-071 accepted `model.infer` as a provider-agnostic capability boundary.
ADR-072 accepted provider metadata facets. ADR-073 accepted a typed,
text-first `model.infer` invocation contract. ADR-074 accepted the general
connection and secret-vault boundary:

```text
provider or integration plugin
-> source-only connection type declaration
-> host-managed local connection instance
-> host-mediated vault backend
-> approved capability invocation or trusted local command
-> lazy secret resolution for a selected connection
```

ADR-075 implemented the metadata middle layer. branespace can now persist and
inspect local connection instances, validate them against activated source
connection type declarations, store direct `SecretRef` addresses, set global
defaults, and resolve unusable defaults as unavailable.

The project still has no real secret value write, update, delete, or read
behavior. There is only a compact `SecretRef` address and a minimal
`SecretVault.has_secret` port. There is no writable `os:` backend, no read-only
`env:` backend, no host-configured `dotenv:` backend, no metadata-only secret
lifecycle events, no combined connection onboarding command, no runtime
`context.get_secret`, no HTTP or Web Shell mutation for connection setup, and
no provider SDK behavior.

Real OpenAI, Anthropic, Gemini, Ollama, Brave Search, Slack, and future
integration plugins still cannot exist safely because branespace cannot yet
store user-supplied credential material without violating ADR-003.

## Problem Statement

The dangerous shortcut after ADR-075 is:

```text
connection instance
-> raw API key in settings, argv, logs, or provider adapter
-> provider SDK call
```

That would break the project's core secret discipline and push credential
lifecycle into concrete provider code.

A second dangerous shortcut is:

```text
vault backend
-> runtime plugin get_secret
-> provider call
```

That would mix local secret storage, runtime access authority, selected
connection policy, provider identity, cross-plugin grants, capability
permissions, and provider behavior into one slice.

The project needs the next middle layer:

```text
trusted local command
-> host-mediated vault write/update/delete
-> metadata-only secret lifecycle event
-> durable connection metadata over SecretRef addresses
```

It also needs a real onboarding operation. Users and later Web Shell surfaces
should not have to coordinate secret writes and connection creation through
multiple loosely composed low-level calls.

## Options Considered

### Option A: First Vault Backends With Combined Onboarding

Add real local vault mutation, metadata-only secret lifecycle events, first
backend contracts for `os`, `env`, and `dotenv`, standalone trusted local
secret commands, and a transport-neutral combined connection onboarding command
that stores supplied secret values and creates the connection in one
app-service operation.

This is the chosen option.

### Option B: Standalone Secret Commands Only

Add secret store, update, and delete commands but require users and future
surfaces to compose secret writes and connection creation manually.

This is rejected. It would make Web Shell onboarding harder and more fragile
later because the shell would have to coordinate partial failures across
multiple lower-level operations.

### Option C: Web Shell Onboarding Now

Add vault backends and the Web Shell setup UI together.

This is rejected. It mixes platform credential behavior, app-service mutation,
HTTP authority, shell handoff, and UI in one slice.

### Option D: Runtime Secret Resolution Now

Add runtime `context.get_secret` together with vault writes.

This is rejected. Runtime secret access needs selected/default connection
resolution, capability permission context, plugin identity, connection type
declaration provenance, cross-plugin grants, backend read semantics, no
durable decrypted storage, and provider invocation provenance. Those should be
designed after local secret storage is real.

## Decision

Use Option A.

branespace adopts this boundary:

> The first vault backend slice lets trusted local host commands store, update,
> and delete secret material behind `SecretRef` addresses, records only
> metadata-only success events, and provides a combined app-service onboarding
> command that creates a connection over the resulting refs. Runtime plugins
> still cannot read secret values.

This ADR accepts ADR-074 Phase 3. It does not accept runtime plugin secret
resolution, HTTP mutation, Web Shell onboarding, provider SDK calls, provider
runtime behavior, or secret read audit events.

## Definitions

A **secret ref** remains a compact address:

```text
namespace:name
```

It is not authority and is not a secret value.

A **vault namespace** is the first segment of a `SecretRef`. ADR-076 accepts
these first backend namespaces:

```text
os
env
dotenv
```

A **secret value** is ephemeral credential material supplied to a trusted local
operation. It must not be persisted in events, settings, connection metadata,
SQLite tables, traces, logs, exception messages, or user-visible output.

A **secret lifecycle event** is durable metadata recording a successful host
secret store, update, or delete operation. It never contains the secret value.

A **connection binding** is optional secret lifecycle metadata that records
that a secret ref was created for a connection requirement. It is provenance,
not authority.

A **combined onboarding command** is a transport-neutral app-service operation
that stores supplied secret values, appends metadata-only secret lifecycle
events, creates a connection with the resulting refs, optionally sets the
default, and returns non-secret connection metadata.

## Boundary Rules

### 1. Secret Values Are Ephemeral Inputs Only

Secret values may enter branespace only through trusted local host operations.

They must not be persisted or returned through:

- event payloads;
- SQLite tables;
- settings;
- connection metadata;
- capability traces;
- CLI output;
- logs;
- exception messages;
- architecture diagnostics.

The implementation should prove this through tests and guards.

### 2. Secret Lifecycle Events Are Metadata-Only

Accepted successful secret lifecycle event types are:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

The event source is:

```text
kernel.secrets
```

Payloads may include:

- `secret_ref`;
- namespace;
- optional bounded `connection_binding`;
- bounded `origin`.

Payloads must not include:

- secret values;
- decrypted values;
- bearer tokens;
- OAuth tokens;
- raw environment values;
- raw dotenv values;
- raw HTTP headers;
- dotenv file paths;
- OS credential backend metadata beyond the compact ref;
- failed attempt bodies;
- stack traces;
- provider request payloads.

Failed secret attempts are not evented in this slice.

### 3. Connection Binding Is Provenance, Not Authority

Secret lifecycle payloads may include:

```json
{
  "connection_binding": {
    "connection_id": "conn_0123456789abcdef0123456789abcdef",
    "requirement_name": "api_key"
  }
}
```

This records that the ref was created for a connection requirement.

It does not mean the declaring plugin owns the secret. It does not decide which
plugins may later use the connection. Runtime access remains governed by
selected connection policy, capability permission context, and later accepted
cross-plugin grant rules.

### 4. `os:` Is The Default Writable Namespace

`os:` represents OS-native credential storage behind a stable branespace
namespace:

```text
os:<name>
```

The implementation plan may choose a concrete adapter mechanism after checking
packaging, testability, and platform behavior. The boundary rules are fixed:

- no plaintext fallback for `os:`;
- no SQLite secret-value storage;
- no provider-specific credential format in the kernel;
- clean unavailable errors when OS credential storage is missing;
- fake or in-memory adapters are allowed only in tests.

### 5. `env:` And `dotenv:` Are Read-Only Fallbacks

`env:` checks process environment variables:

```text
env:OPENAI_API_KEY
```

`dotenv:` checks one host-configured dotenv file:

```text
dotenv:OPENAI_API_KEY
```

Both are read-only in ADR-076. Store, update, and delete against these
namespaces must fail with a read-only namespace error.

Plugins must not choose arbitrary dotenv file paths. Durable events, errors,
logs, and diagnostics must not include dotenv paths or dotenv contents.

### 6. Host-Generated Refs Use The Connection Id

When combined onboarding receives a secret value without an explicit ref, the
host generates:

```text
os:<connection_id>.<requirement_name>
```

Generated refs are connection-bound.

Explicit refs are allowed for advanced users, including:

```text
env:OPENAI_API_KEY
dotenv:OPENAI_API_KEY
os:shared.openai.team
```

Explicit refs are not connection-owned unless a later accepted command records
ownership explicitly. ADR-076 must not infer exclusive ownership merely from an
explicit ref value.

### 7. Combined Onboarding Is An App-Service Operation

The combined command accepts:

- `connection_type_id`;
- `display_name`;
- closed non-secret settings;
- secret material keyed by connection type requirement name;
- optional explicit secret refs keyed by requirement name;
- optional `set_default`.

It derives connection refs as follows:

- explicit ref with no value: require `has_secret` true;
- explicit writable ref with value: store or update that ref;
- explicit read-only ref with value: reject;
- secret value without ref: generate `os:<connection_id>.<requirement_name>`;
- missing required secret: reject.

The operation stores supplied secrets through writable backends, appends
metadata-only secret lifecycle events, creates the connection, optionally sets
the default, and returns connection metadata without secret values.

The command belongs in `branespace/app/services`, not in CLI, HTTP, Web Shell,
or provider plugins. CLI may call it now. HTTP and Web Shell may call it later
only after separate ADRs admit those mutation surfaces.

### 8. Standalone Secret Commands Are Trusted Local Operations

ADR-076 also accepts standalone trusted local secret commands for advanced use
and rotation:

```text
secret store
secret update
secret delete
```

They operate on explicit refs. They append metadata-only success events only
after the vault operation succeeds.

They must reject read-only namespaces for mutation.

They must not list all secrets in a vault. Enumeration is out of scope.

### 9. CLI Must Avoid Secret Values In Argv And Output

CLI commands should avoid accepting raw secret values as ordinary command-line
arguments because shell history and process listings can expose argv.

The first CLI shape should prefer stdin or an interactive hidden prompt when
available. A trusted local input file may be considered only if its content is
never persisted or echoed.

CLI output may show connection ids, display names, connection type ids,
generated refs, and event summaries. It must not show secret values,
environment values, dotenv values, OS keychain values, or raw platform error
output.

### 10. Partial Failure Cleanup Is Best-Effort

Vault writes are external side effects and cannot be made perfectly atomic with
SQLite event appends.

The implementation should:

1. validate connection type, settings, requirement names, and command policy
   before writing any secret;
2. write supplied secrets only after validation succeeds;
3. append secret lifecycle events and connection lifecycle events in one SQLite
   transaction after vault writes succeed;
4. delete newly created host-generated refs best-effort if a later vault write
   or database transaction fails;
5. return sanitized errors.

If cleanup fails, the error must not leak secret values. The user may need to
retry cleanup through a standalone secret delete command.

### 11. Connection Delete May Delete Only Owned Generated Writable Refs

Deleting a connection should delete host-generated writable refs that are
owned exclusively by that connection by default.

ADR-076 accepts automatic delete only for refs with the accepted generated
shape:

```text
os:<connection_id>.<requirement_name>
```

Explicit or shared refs must not be deleted automatically.

Read-only `env:` and `dotenv:` refs must never be deleted by branespace.

### 12. Runtime Secret Resolution Is Deferred From This ADR

ADR-076 must not add:

```text
context.get_secret("api_key")
```

It must not add a public `connection.secret.read` capability.

It must not let plugins enumerate active connections or vault refs.

Runtime access was left to a later ADR. ADR-078 subsequently accepted the
operation-scoped runtime secret-resolution boundary without changing this
ADR's onboarding and vault-ownership scope.

## Package Boundary Guidance

Kernel domain may define `SecretRef`, secret lifecycle event constants, and
metadata-only payload validators.

Kernel ports may define abstract vault operations and sanitized error
contracts.

Kernel services may normalize refs and apply abstract secret lifecycle rules
against injected ports. They must not import SQLite, platform credential APIs,
environment readers, dotenv parsers, provider SDKs, or app services.

Bootstrap/app adapters may provide concrete backend adapters for `os`, `env`,
and `dotenv`.

App services may compose trusted local command policy, backend registry,
secret commands, combined onboarding, existing connection type resolution, and
existing connection lifecycle services.

The data layer must not create secret value tables. The existing generic event
ledger may persist metadata-only secret lifecycle events.

HTTP and Web Shell mutation remain out of scope.

## Non-Goals

ADR-076 does not add:

- runtime secret reads;
- `context.get_secret`;
- provider plugin secret access;
- provider SDK calls;
- model provider behavior;
- HTTP mutation routes;
- Web Shell onboarding UI;
- provider/model scoped permission grants;
- secret read audit events;
- enterprise vault backends;
- cloud secret managers;
- secret value versioning;
- automatic secret rotation;
- OAuth flows;
- marketplace behavior;
- chat, memory, agents, artifacts, or 3D shell behavior.

## Consequences

Users can create a configured local connection with real local secret storage
through one trusted command.

Later Web Shell onboarding can call the same app-service operation instead of
inventing its own multi-step secret workflow.

Provider plugins still cannot access secret values until a later runtime
secret access boundary is accepted.

The project gains real local credential handling while preserving the rule
that secrets are not settings and plugins do not own vault handles.

## Companion Spec

The accepted companion design is:

```text
docs/superpowers/specs/2026-07-02-first-vault-backends-and-combined-onboarding-boundary-design.md
```
