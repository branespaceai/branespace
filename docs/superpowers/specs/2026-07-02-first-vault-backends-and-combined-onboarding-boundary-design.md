# First Vault Backends And Combined Onboarding Boundary Design

Date: 2026-07-02

## Status

Draft for review. Intended companion to ADR-076.

## Target ADR

ADR-076: First Vault Backends And Combined Onboarding Boundary

## Goal

Define ADR-074 Phase 3:

```text
first vault backends
trusted local secret value storage
combined local connection onboarding
without runtime plugin secret resolution
without HTTP or Web Shell mutation
without provider SDK behavior
```

The design answers one question:

```text
How can branespace let users store provider or integration secrets locally
and create a usable connection in one trusted operation, without turning
secret material into settings, events, logs, provider code, or shell-specific
behavior?
```

The answer is:

```text
SecretRef          = compact address, not authority
vault backend      = host adapter selected by namespace
secret lifecycle   = metadata-only durable success events
connection create  = durable metadata over already-stored secret refs
combined onboarding = app-service composition of vault writes + connection create
runtime access     = deferred
HTTP/Web Shell     = deferred surfaces over the same app-service later
```

## Current State

The repository currently has:

- accepted ADR-074 connection and vault boundary;
- accepted ADR-075 durable local connection lifecycle boundary;
- source-only plugin `connection_types`;
- activated connection type contract resolution;
- stable connection type digests;
- durable connection create, update, disable, delete, and default-set events;
- SQLite connection and default projections;
- trusted CLI connection commands;
- safe default resolution in app services;
- compact `SecretRef` parsing with `namespace:name`;
- recursive guards that reject raw secret-shaped durable values;
- a minimal `SecretVault.has_secret` port;
- an empty bootstrap secret vault adapter;
- first-party inert connection type examples for OpenAI, Anthropic, Gemini,
  Ollama, Brave Search, and Slack.

The repository does not have:

- real secret value write, update, or delete operations;
- metadata-only secret lifecycle event validators;
- writable `os:` backend behavior;
- read-only `env:` backend behavior;
- read-only host-configured `dotenv:` backend behavior;
- combined connection onboarding with supplied secret values;
- runtime `context.get_secret`;
- HTTP connection or secret mutation;
- Web Shell onboarding;
- provider SDK calls.

## Design Recommendation

Implement the first vault backend boundary and a combined trusted local
connection onboarding command.

The next slice should add:

1. metadata-only secret lifecycle events;
2. a small host-mediated vault port for write/update/delete/has operations;
3. a writable `os:` namespace backed by OS-native credential storage;
4. read-only `env:` and single host-configured `dotenv:` namespaces;
5. standalone trusted local secret store/update/delete commands for advanced
   use;
6. a combined app-service onboarding command that stores supplied secret values,
   records metadata-only secret lifecycle events, creates a connection with
   the resulting refs, and returns the generated `connection_id`.

The combined command belongs in `branespace/app/services`, not in the CLI,
HTTP surface, Web Shell, or provider plugin. CLI can call it now. HTTP and Web
Shell may call the same app-service operation later only after separate ADRs
admit their mutation surfaces.

Do not implement runtime plugin secret reads in this slice. A provider plugin
still cannot call `context.get_secret("api_key")`. ADR-076 makes local secret
storage real; runtime access remains a separate boundary.

## Scope

In scope:

- event constants and payload validation for:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

- event source:

```text
kernel.secrets
```

- secret lifecycle payloads containing only metadata;
- expanded vault port for write/update/delete/has operations;
- namespace dispatch for `os`, `env`, and `dotenv`;
- writable `os:` backend contract;
- read-only `env:` backend contract;
- read-only host-configured `dotenv:` backend contract;
- trusted local app-service commands for secret store/update/delete;
- trusted local app-service combined connection create with supplied secret
  values;
- CLI command paths for the trusted local operations;
- best-effort cleanup after partial combined-onboarding failure;
- tests and architecture guards that prevent raw secret persistence, provider
  overreach, HTTP mutation, Web Shell mutation, and runtime secret reads.

Out of scope:

- runtime `context.get_secret`;
- plugin access to secret values;
- provider SDK calls;
- real OpenAI, Anthropic, Gemini, Ollama, Brave Search, or Slack behavior;
- public `connection.secret.read` capability;
- HTTP mutation;
- Web Shell onboarding UI;
- provider/model scoped permission grants;
- secret read audit events;
- secret value versioning;
- enterprise vault backends;
- cloud secret managers;
- secret rotation policy;
- credential leasing;
- encrypted SQLite secret storage;
- arbitrary dotenv paths chosen by plugins.

## Core Concepts

### Secret Ref

`SecretRef` remains a compact address:

```text
namespace:name
```

It is not authority and is not a secret value.

ADR-075 tightened the compact grammar. ADR-076 should preserve that discipline:
no path-shaped refs, URL-shaped refs, whitespace, padding, extra colons, or
path separators.

### Vault Namespace

The namespace selects a host-configured backend.

The first accepted namespaces are:

```text
os
env
dotenv
```

Unknown namespaces may still parse as `SecretRef` values, but vault operations
must reject unknown namespaces unless a host backend is registered for them.

### Secret Value

A secret value is ephemeral input to a trusted local operation.

It must not be persisted in:

- event payloads;
- SQLite tables;
- settings;
- connection metadata;
- capability traces;
- CLI output;
- logs;
- exception messages;
- architecture diagnostics.

Implementation should wrap secret material as early as practical in an object
with redacted representation, or otherwise prove through tests that raw values
are never formatted into durable or user-visible outputs.

### Secret Lifecycle Event

Secret lifecycle events are durable metadata that record successful host
secret operations.

They prove that branespace attempted and completed a local vault write,
update, or delete at a given `SecretRef`. They do not prove future readability,
permission to read, or provider runtime authority.

Failed secret attempts are not evented in this slice.

### Combined Onboarding Command

The combined command is an app-service operation for first-time local setup:

```text
validate connection type and settings
generate connection id
generate default os: refs for supplied secret values
write secret values to vault
append metadata-only secret lifecycle events
append connection.created and update connection projection
optionally set default if explicitly requested
return connection_id and non-secret connection metadata
```

This command is transport-neutral. CLI is only the first surface that calls it.
HTTP and Web Shell remain later surfaces.

## Secret Lifecycle Event Contract

Event source:

```text
kernel.secrets
```

Event types:

```text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
```

Store/update payload:

```json
{
  "secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key",
  "namespace": "os",
  "connection_binding": {
    "connection_id": "conn_0123456789abcdef0123456789abcdef",
    "requirement_name": "api_key"
  },
  "origin": {
    "surface": "cli",
    "authority": "trusted_local_command"
  }
}
```

Delete payload:

```json
{
  "secret_ref": "os:conn_0123456789abcdef0123456789abcdef.api_key",
  "namespace": "os",
  "connection_binding": {
    "connection_id": "conn_0123456789abcdef0123456789abcdef",
    "requirement_name": "api_key"
  },
  "origin": {
    "surface": "cli",
    "authority": "trusted_local_command"
  }
}
```

The `connection_binding` object is bounded and optional. It should be present
for host-generated connection-bound refs and may be absent for standalone
advanced secret commands.

`connection_binding` is provenance, not authority. It records that the ref was
created for a connection requirement. It does not mean the declaring plugin
owns the secret, and it does not decide which plugins may later use the
connection. Runtime access remains governed by selected connection policy,
capability permission context, and later accepted cross-plugin grant rules.

The payload must not include:

- secret values;
- decrypted values;
- bearer tokens;
- OAuth tokens;
- raw environment values;
- raw dotenv values;
- raw HTTP headers;
- dotenv file paths;
- OS keychain item metadata beyond the compact ref;
- failed attempt bodies;
- stack traces;
- provider request payloads.

## Vault Port Shape

The kernel should define abstract vault operations, not concrete backend
behavior.

Conceptual operations:

```text
has_secret(secret_ref) -> bool
store_secret(secret_ref, secret_value) -> success
update_secret(secret_ref, secret_value) -> success
delete_secret(secret_ref) -> success
```

Backends may reject unsupported operations. For example, `env:` and `dotenv:`
support existence checks but reject store, update, and delete.

The vault port should report sanitized errors:

```text
secret backend is unavailable
secret namespace is read-only
secret ref is not configured
secret value could not be stored
```

It must not report raw secret values, raw environment values, dotenv file
paths, provider tokens, or platform command stderr if it can contain sensitive
material.

## Backend Semantics

### `os:` Backend

`os:` is the default writable namespace.

It represents OS-native credential storage behind the stable branespace
namespace:

```text
os:<name>
```

The concrete adapter mechanism should be chosen in the implementation plan
after checking packaging, testability, and platform behavior. Acceptable
implementation candidates include a small platform adapter, a platform command
adapter, or a carefully justified dependency.

The design constraints are fixed:

- no plaintext fallback for `os:`;
- no SQLite secret-value storage;
- no provider-specific credential format in the kernel;
- clean unavailable errors when OS credential storage is missing;
- fake/in-memory adapters allowed only in tests.

### `env:` Backend

`env:` is read-only and checks process environment variables:

```text
env:OPENAI_API_KEY
```

In ADR-076 it supports existence/readiness checks, not runtime secret reads.
Store, update, and delete commands against `env:` must fail with a read-only
namespace error.

`env:` should treat missing or empty environment variables as not ready.

### `dotenv:` Backend

`dotenv:` is read-only and backed by one host-configured dotenv file.

Plugins must not choose dotenv file paths. Connection type declarations and
connection instances may reference only compact names:

```text
dotenv:OPENAI_API_KEY
```

The host may configure the dotenv path through process composition, local
trusted CLI configuration, or another later accepted host setting. ADR-076 does
not require durable dotenv path settings.

The backend must never include the dotenv file path or file contents in events,
errors, logs, or diagnostics.

`dotenv:` should treat missing or empty values as not ready.

## Host-Generated Refs

When a combined onboarding command receives a secret value without an explicit
ref, the host generates:

```text
os:<connection_id>.<requirement_name>
```

Example:

```text
os:conn_0123456789abcdef0123456789abcdef.api_key
```

Generated refs are connection-owned.

Explicit refs are allowed for advanced users:

```text
env:OPENAI_API_KEY
dotenv:OPENAI_API_KEY
os:shared.openai.team
```

Explicit refs are not connection-owned unless a later accepted command records
ownership explicitly. ADR-076 should not infer exclusive ownership merely from
an explicit ref value.

## Combined Create Flow

The combined create command should accept:

- `connection_type_id`;
- `display_name`;
- closed non-secret `settings`;
- secret material keyed by connection type requirement name;
- optional explicit secret refs keyed by requirement name;
- optional `set_default` flag.

It should execute conceptually:

```text
resolve activated connection type
validate settings against declaration
validate secret requirement names
generate connection_id
derive secret_refs:
  supplied explicit ref with no value -> require has_secret true
  supplied explicit writable ref with value -> store/update that ref
  supplied explicit read-only ref with value -> reject
  supplied secret value without ref -> generate os:<connection_id>.<requirement>
  missing required secret -> reject
write supplied secret values to writable vault backends
append secret stored/updated events and connection created event in one DB transaction
write connection projection
optionally set default in the same transaction
return connection metadata without secret values
```

The command should not silently create a connection with missing required
secret material. A required secret can be satisfied by either:

- a successfully stored generated or explicit writable ref; or
- an explicit existing ref that currently passes `has_secret`.

The command should not accept raw secret values through durable JSON settings
or connection metadata.

## Standalone Secret Commands

Standalone trusted local secret commands are useful for advanced users and for
secret rotation without changing connection metadata.

Conceptual commands:

```text
secret store
secret update
secret delete
```

They operate on explicit refs and append metadata-only success events after
the vault operation succeeds.

They must reject read-only namespaces for store, update, and delete.

They must not list all secrets in a vault. Enumeration is out of scope.

## CLI Shape

CLI commands should avoid accepting raw secret values as command-line
arguments because shell history and process listings can expose argv.

The first CLI shape should prefer one of:

- stdin;
- an interactive hidden prompt when available;
- a path to a trusted local input file only if the file content is never
  persisted or echoed.

The CLI may accept non-secret settings as JSON arguments because settings are
already validated as non-secret.

CLI output may show:

- connection id;
- display name;
- connection type id;
- generated secret refs;
- event type summaries.

CLI output must not show:

- secret values;
- environment values;
- dotenv values;
- OS keychain values;
- raw platform error output.

## Partial Failure And Cleanup

Vault writes are external side effects and cannot be made perfectly atomic
with SQLite event appends.

The implementation should reduce failure windows by:

1. validating connection type, settings, requirement names, and command policy
   before writing any secret;
2. writing supplied secrets only after validation succeeds;
3. appending secret lifecycle events and connection lifecycle events in one
   SQLite transaction after vault writes succeed;
4. deleting newly created host-generated refs best-effort if a later vault
   write or database transaction fails;
5. returning sanitized errors.

If cleanup fails, the error must not leak secret values. The user may need to
retry cleanup through a standalone secret delete command.

ADR-076 does not require failed secret attempt events.

## Connection Delete Interaction

ADR-074 says deleting a connection should delete host-generated writable refs
that are owned exclusively by that connection by default.

ADR-076 should extend trusted local connection delete behavior only for
host-generated refs with the accepted shape:

```text
os:<connection_id>.<requirement_name>
```

Explicit/shared refs must not be deleted automatically.

Read-only `env:` and `dotenv:` refs must never be deleted by branespace.

If deletion of an owned writable ref fails, the connection delete command
should fail before tombstoning the connection. If the vault delete succeeds but
the later database transaction fails, the command returns an error and the user
can repair the connection by updating or deleting it again. This residual
non-atomicity is acceptable for the first local slice and should be documented
in tests.

## Runtime Access Remains Deferred

ADR-076 must not add:

```text
context.get_secret("api_key")
```

It must not add a public `connection.secret.read` capability.

It must not let plugins enumerate active connections or vault refs.

Runtime secret resolution needs a later ADR because it must combine:

- selected/default usable connection resolution;
- capability permission context;
- plugin identity;
- connection type declaration provenance;
- cross-plugin grants;
- backend read semantics;
- no durable decrypted storage;
- provider invocation provenance.

## Package Boundaries

Kernel domain:

```text
branespace/kernel/domain/secrets.py
```

Responsibilities:

- `SecretRef` validation;
- secret lifecycle event constants;
- metadata-only payload validation;
- connection binding metadata validation;
- no OS calls;
- no environment access;
- no dotenv parsing.

Kernel ports:

```text
branespace/kernel/ports/secrets.py
```

Responsibilities:

- abstract vault operations;
- sanitized error contracts;
- no concrete backend imports.

Kernel services:

```text
branespace/kernel/services/secrets/service.py
```

Responsibilities:

- normalize refs;
- call vault port operations;
- append metadata-only events when composed with an event store;
- no SQLite imports;
- no platform credential imports.

Bootstrap/app adapters:

```text
branespace/bootstrap/adapters/secrets/
```

Responsibilities:

- empty/test adapters;
- OS-native backend adapter;
- environment backend adapter;
- host-configured dotenv backend adapter.

App services:

```text
branespace/app/services/secrets/
branespace/app/services/connections/
```

Responsibilities:

- trusted local command policy;
- backend registry composition;
- standalone secret store/update/delete commands;
- combined connection create with secrets;
- existing activated connection type resolution;
- sanitized DTOs.

Data layer:

No secret value tables are accepted.

The event store may persist metadata-only secret lifecycle events through the
existing generic event ledger.

Surfaces:

CLI may expose trusted local commands.

HTTP and Web Shell mutation remain out of scope.

## Error Handling

Allowed error examples:

```text
secret namespace is read-only: env
secret backend is unavailable: os
missing required secret value or ref: api_key
secret ref is not configured: env:OPENAI_API_KEY
connection settings do not match schema
connection type is not activated
connection onboarding failed; generated secrets were cleaned up
connection onboarding failed; generated secret cleanup requires manual retry
```

Errors should prefer requirement names and namespaces over echoing full refs
when possible. Full refs are addresses, not secret values, but minimizing
unnecessary echoing reduces accidental leakage in terminals and future UI.

Disallowed error content:

- raw secret values;
- raw env values;
- dotenv file contents;
- dotenv file path;
- raw OS credential command stderr;
- provider payloads;
- stack traces.

## Testing Expectations

Implementation should add focused tests for:

- secret lifecycle payload validation;
- rejection of raw secret values in secret lifecycle events;
- `os:` store/update/delete success with a fake writable backend;
- `env:` and `dotenv:` read-only rejection for mutation;
- `env:` and `dotenv:` readiness checks without value exposure;
- unknown namespace rejection for vault operations;
- standalone secret store/update/delete command policy;
- combined create generates `os:<connection_id>.<requirement_name>`;
- combined create appends secret lifecycle events and connection created event;
- combined create never persists secret values;
- combined create rejects missing required secret values/refs;
- combined create accepts existing explicit `env:` and `dotenv:` refs;
- combined create performs best-effort cleanup on partial failure;
- connection delete deletes only owned generated writable refs;
- explicit/shared refs are not auto-deleted;
- CLI does not accept or echo raw secret values through ordinary argv output;
- architecture guards prevent provider SDKs, runtime secret reads, HTTP
  mutation routes, Web Shell mutation, top-level plugin imports, and secret
  value storage tables.

## Options

### Option A: First Vault Backends With Combined Onboarding

Add real local vault mutation plus a transport-neutral combined connection
onboarding command.

This is the recommended option. It matches ADR-074 and ADR-075, gives users a
real setup path, and keeps HTTP/Web Shell/provider behavior out of the slice.

### Option B: Standalone Secret Commands Only

Add secret store/update/delete commands but require users and future surfaces
to compose secret writes and connection creation manually.

This is rejected. It would make Web Shell onboarding harder and more fragile
later, because the shell would have to coordinate partial failures across
multiple lower-level operations.

### Option C: Web Shell Onboarding Now

Add vault backends and the Web Shell setup UI together.

This is rejected. It mixes platform credential behavior, app-service mutation,
HTTP authority, shell handoff, and UI in one slice.

### Option D: Runtime Secret Resolution Now

Add `context.get_secret` together with vault writes.

This is rejected. Runtime secret access needs capability context, selected
connection policy, provider plugin identity, cross-plugin access rules, and
read semantics. Those should be designed after local secret storage is real.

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

The Web Shell can later call the same app-service operation instead of
inventing its own multi-step secret workflow.

Provider plugins still cannot access secret values until a later runtime
secret access boundary is accepted.

The project gains real local credential handling while preserving the
principle that secrets are not settings and plugins do not own vault handles.
