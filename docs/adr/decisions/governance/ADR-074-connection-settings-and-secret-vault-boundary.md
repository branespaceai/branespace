# ADR-074: Connection Settings And Secret Vault Boundary

Date: 2026-07-02

## Status

Accepted

Amended by ADR-175 on 2026-10-05 only for native-authenticated pre-Core boot
credential creation and exact owned recovery. That ceremony uses bounded
non-secret bootstrap custody before a database exists, then canonical storage
admission binds its non-secret selection. It does not invent earlier secret
events, create a Connection, expose secret reads or alter ordinary vault upserts.
All other connection/secret mutations retain this ADR's database-backed command,
metadata-event, scope and uncertainty rules.

Amended by ADR-173 on 2026-10-05 for principal/space/node-scoped connection and credential custody; co-location grants no cross-principal secret access.

Amended by ADR-168 on 2026-09-21 to admit an optional, revocable numeric
native-statistics reporting callback on an admitted model invocation context. The
host fixes attribution; the callback grants no connection, effect, ledger-write
or new invocation authority.

Amended by ADR-121 on 2026-07-17 to admit a distinct typed,
provider-owned, content-free model target/options query over validated
non-secret settings for one exact provider-owned connection, without widening
the secret-capable `ProviderInvocationContext`.

Amended by ADR-131 on 2026-08-21 to admit one separate provider-account model
catalog context with secret access bound to one exact provider-owned connection
and one content-free external metadata operation, without widening the
secretless model-options query or ordinary provider invocation context.

Amended in place on 2026-08-29. The previous trusted-local management rule
required either the complete connection-onboarding shape or an explicit secret
reference. It now also admits one exact, ref-free default-credential
inspection/configuration ceremony so a trusted bundled provider manager can
report whether its declared required credential is configured and can create
or rotate it without receiving a connection id, secret reference, vault, or
secret-read authority. The ceremony remains subject to the closed connection
contract, command authority, idempotency, and uncertainty rules below.

Amended in place again on 2026-08-29. After one default-credential mutation is
proven complete, the trusted host may attempt ADR-146's bounded reconciliation
of only its deterministic onboarding-managed standard sequential profile. The
mutation response may report only the typed follow-up state `completed`,
`not_applicable`, or `required`; this state neither changes the proven
credential outcome nor reveals profile identity, provider selection, secret
metadata, or new mutation authority.

Amended by ADR-154 on 2026-08-31 to admit one narrower operation-scoped
external-domain-record context. It resolves only the exact manifest-bound
same-plugin connection and its declared secrets after selected-authority,
runtime, scoped-grant, and currentness admission; it exposes no selector,
arbitrary connection or ref, vault, database handle, provider override, or
generic invoker.

Amended by ADR-159 on 2026-09-06: only the exact-instance normalized-endpoint remote connection context permits a separately selected gateway to use one sealed connection; bearer paths require ADR-160 response admission and recipient trust, with no generic resolver or vault access.

Amended by ADR-160 on 2026-09-06: static connections gain a separate event-derived authorization lifecycle, private OS-vault bundle custody, exact typed/MCP token-release contexts and distinct data-plane policies; bearer recipient trust and raw-plus-normalized admission are mandatory without exposing generic secrets.

## Context

Model providers, search providers, channels, developer services, devices, and
future integrations all need local configuration. Some configuration is
ordinary non-secret data; some is credential material. Treating either as a
private provider setting would hide lifecycle, provenance, sharing, defaults,
disabled state, schema drift, and runtime access policy.

A secret reference is also not authority. Giving a plugin a generic vault
handle or an arbitrary reference reader would bypass the selected connection,
the active provider identity, and the approved operation.

## Decision

Connections are host-managed local configuration objects whose types are
declared by plugins as inert source contracts. Connection instances contain
validated non-secret settings and direct `SecretRef` addresses. Secret values
live only behind host-configured vault adapters.

Connection and secret mutation is performed by trusted local app-service
operations, including one combined onboarding operation. Runtime code may
resolve a selected provider-owned connection and its declared secrets only
through a revocable operation-scoped host context created for an approved
capability invocation. ADR-121's narrower content-free model target/options
query receives no connection or secret authority and is governed separately
below.

The durable shape is:

~~~text
plugin-declared connection type
-> host-managed connection instance
-> host-configured vault reference
-> approved capability invocation
-> operation-scoped connection resolution
-> requirement-name secret resolution
~~~

## Definitions

A **connection type** is inert plugin-authored contract data. It has a
plugin-qualified id, a closed non-secret settings schema, named secret
requirements, a stable digest, and optional descriptive onboarding metadata.
Advertised roles and onboarding hints are not authority.

A **connection instance** is host-managed local state containing:

~~~text
connection_id
display_name
connection_type_id
declaring_plugin_id
connection_type_digest
settings
secret_refs
lifecycle state
~~~

A **connection default** is an event-derived pointer. The accepted scope is
one global default per connection type.

A **secret ref** is a compact address:

~~~text
namespace:name
~~~

It is neither secret material nor permission to read secret material.

## Connection Contracts And Lifecycle

### 1. Connection Types Are Inert Plugin Contracts

Source discovery may validate and inspect connection type declarations, but it
must not create instances, write settings or secrets, register runtime
providers, grant authority, create defaults, or call an integration.

Connection type declarations are closed. Connection settings must satisfy the
activated declaration, reject unknown fields, and reject raw secret-shaped
fields or values even if a declaration attempts to describe them as ordinary
settings. Secret requirement names are explicit and closed.

### 2. Instances Are Dedicated State

Connection instances are not generic settings rows. Multiple instances of one
type and shared explicit refs are allowed. Creation requires exactly one
activated declaration, all required secret refs, no unknown requirement names,
and settings valid under the current closed schema. Incomplete draft
connections are not accepted.

Connection ids are host-generated and never reused. Create and update record
the digest of the declaration used for validation. A missing declaration,
ownership mismatch, validation failure, or digest drift makes a connection
unusable; the host must not reinterpret it silently.

### 3. Lifecycle Is Event-First

Canonical connection events use source `kernel.connections`:

~~~text
kernel.connection.created
kernel.connection.updated
kernel.connection.disabled
kernel.connection.deleted
kernel.connection.default_set
~~~

Create and update carry a complete validated metadata snapshot. Updates are
full replacements, not patches. Disable and delete are idempotent no-ops when
the requested terminal condition already holds.

Current-state connection and default tables are projections maintained with
the event append in one database transaction. They are not canonical truth.

### 4. States And Defaults Fail Closed

The lifecycle states are:

~~~text
active
disabled
deleted
~~~

Disabled connections remain inspectable and manageable but are unusable.
Deleted connections are tombstones and cannot be revived or used.

Default selection is a separate event-derived pointer, never a mutable
connection field. If the pointed connection is missing, disabled, deleted,
invalid, or affected by contract drift, resolution returns unavailable. It
must not silently select another connection.

### 5. Event Origin Is Bounded

Connection and secret lifecycle events contain a small origin object:

~~~text
surface: cli | local_http | web_shell | runtime
authority: trusted_local_command
command_id?: bounded host identifier
~~~

Origin must not contain authority tokens, handoff codes, request bodies,
secret values, stack traces, source roots, session data, or unbounded transport
metadata.

## Vault And Secret Lifecycle

### 6. Secret Values Are Ephemeral

Secret values must not be stored in SQLite, event payloads, settings,
connection projections, traces, logs, exception messages, idempotency records,
or command responses. Raw secret values must never appear in any of those
durable or observable surfaces.

The accepted vault namespaces are:

~~~text
os       writable and readable host credential storage
env      read-only process environment
dotenv   read-only single host-configured dotenv source
~~~

The `os` namespace has no plaintext fallback. Plugins cannot choose arbitrary
dotenv paths. Concrete vault mechanisms are host adapters, not kernel or
provider behavior.

### 7. Secret Events Are Metadata-Only

Successful secret lifecycle events use source `kernel.secrets`:

~~~text
kernel.secret.stored
kernel.secret.updated
kernel.secret.deleted
~~~

They may identify the ref, namespace, bounded origin, and optional connection
id plus requirement-name binding. They never contain the secret value,
decrypted data, environment or dotenv contents, credential paths, backend
diagnostics, headers, failed request bodies, or stack traces. Failed secret
operations and secret reads are not durable events.

Connection binding in a secret event is provenance only. It is not ownership
or runtime authority.

### 8. Generated And Shared Refs Differ

When onboarding receives a secret value without an explicit ref, the host
generates:

~~~text
os:<connection_id>.<requirement_name>
~~~

Only a host-generated writable ref of that exact connection-owned shape may be
deleted automatically with the connection. Explicit refs and shared refs are
not deleted automatically. Read-only `env` and `dotenv` refs are never
deleted by branespace.

## Onboarding And Mutation

### 9. One Transport-Neutral Onboarding Operation

The combined app-service onboarding operation accepts a connection type,
display name, closed non-secret settings, requirement-keyed secret values,
optional explicit refs, and optional global-default selection. It validates
the complete request before vault mutation, writes supplied values through
writable backends, appends metadata-only secret facts, creates the connection,
optionally sets its default, and returns non-secret connection metadata.

An explicit ref without a supplied value must already resolve. A value cannot
be written through a read-only ref. Missing required material fails before
connection creation.

Vault side effects cannot be atomically committed with SQLite. Newly created
host-generated refs are cleaned up best-effort if a later vault write or
database transaction fails. Cleanup failure is sanitized and never causes
secret disclosure.

Standalone trusted local store, update, and delete operations remain available
for explicit refs and rotation. Vault enumeration is not accepted.

### 10. Local Surfaces Preserve The Same Authority

CLI input should use stdin or a hidden prompt rather than ordinary argv for
secret values and must never echo them.

Local HTTP setup mutation is admitted only through explicit commands using the
local command authority and bounded idempotency rules in ADR-040 and the shell
handoff discipline in ADR-042. Authority rejection occurs before body parsing
or deep local-node work. Secret input is confined to dedicated body fields and
is never accepted from paths, queries, headers, cookies, settings, refs, or
idempotency keys.

Secret-bearing idempotency digests contain only non-secret structure. They
must not contain raw values, deterministic secret hashes, value lengths, or
backend content. Responses and validation errors are bounded and redacted.
There is no generic HTTP command bus and no HTTP secret-read operation.

### 10A. Exact Default-Credential Management Is Ref-Free

A trusted local manager may inspect and configure one declared required
credential for the current global default of one exact activated connection
type. The caller supplies only the connection-type id and requirement name.
Inspection validates that exact activated declaration and returns only those
two public contract identities plus a `configured` boolean. It may test whether
the exact resolved ref has a value, but it returns no connection id, secret
ref, namespace, value, length, hash, backend detail, settings, or alternate
connection. This bounded presence result is not a secret-value read, ref
enumeration, or vault inspection surface.

Configuration accepts the replacement value only in the dedicated request
body after trusted command admission. If one usable global default already
exists, the operation may store or rotate only that default's exact declared
requirement through its existing writable ref. Read-only `env` and `dotenv`
refs fail closed. A missing, disabled, deleted, drifted, incomplete, or
otherwise unusable pointed default is never replaced by an inferred alternate.

When no global-default pointer exists, the operation may compose the existing
onboarding ceremony only if the requested requirement is the connection
type's sole required secret and the empty settings object satisfies the exact
activated settings schema. The host creates the ordinary generated `os` ref,
creates the complete connection, and sets it as the global default. Any
additional required credential or non-empty required setting requires the
full explicit onboarding flow instead.

The credential portion of the mutation returns only the public contract
identities, `configured=true`, and whether the bounded operation created or
rotated the credential. Its local HTTP idempotency digest excludes the value
and every value derivative. A completed replay, an in-progress replay, or any
post-vault ambiguity does not repeat the effect and is reported as an uncertain
outcome. Neither Core nor the Shell retries automatically.

Only after that credential effect and its idempotency completion are proven may
the trusted host synchronously attempt the bounded reconciliation of its
deterministic onboarding-managed standard sequential profile. The response may
add only `managed_profile_reconciliation=completed` when that profile changed,
`not_applicable` when no managed-profile change occurred, or `required` when
the follow-up could not complete. `required` leaves the credential command
completed and `configured=true`; it is not an uncertain credential outcome and
does not authorize automatic credential retry. The field contains no preset or
provider identity, selection, secret or ref, diagnostic detail, generic
callback, or authority for the caller or provider plugin to mutate a profile.

This ceremony is not a generic connection editor, arbitrary requirement
resolver, secret-reference API, plugin command dispatcher, provider runtime
context, or authority grant. The configured provider still obtains the secret
only through the separately approved operation-scoped runtime boundary.

## Runtime Resolution

### 11. Runtime Access Is Operation-Scoped

The host creates `ProviderInvocationContext` only for an approved operation,
after command admission, typed payload validation, provider routing,
permission admission, and handler selection succeed. It does not exist during
discovery, activation, import, registration, inspection, preflight, or
onboarding.

The context and every connection/secret callback derived from it are valid
only for that invocation. The host invalidates the shared scope when provider
execution ends. Retained contexts, retained connections, cross-thread use, and
late secret reads fail with fixed sanitized errors.

### 12. Providers Resolve Their Own Default By Type

The accepted runtime selector is the global default for a requested connection
type. The requested type must be activated and declared by the selected
provider plugin. The resolved instance must be active, digest-current,
schema-valid, complete, and owned by that declaring plugin.

A runtime plugin does not receive a generic vault. Runtime plugins must not
receive direct vault handles and cannot request an arbitrary `SecretRef`.
The provider resolves a secret lazily by asking the resolved connection for a
declared requirement name, for example `require_secret("api_key")`. The host
maps that name to the stored ref and returns a redacted `SecretValue` wrapper
ephemerally. Raw reveal is an explicit provider-local act.

Cross-plugin use of another plugin's connection type requires a separately
accepted explicit grant or policy. Connection declarations must not encode
allowed-consumer lists.

### 13. Runtime Facts Remain Secret-Free

Secret reads are not evented. Capability traces and model invocation facts do
not contain secret values, refs used for reads, environment or dotenv data,
credential paths, backend stderr, or provider request bodies. Runtime failures
use coarse reasons such as connection unavailable, requirement missing,
backend unavailable, or value not found.

### 14. Content-Free Model Target And Options Queries Are Secretless

ADR-121 admits a separate typed, provider-owned query for resolving one model
target or returning bounded model options. After the host has selected one
exact active provider and its verified runtime and contract identity, the query
may request the non-secret settings of only that provider's exact declared
connection type and current global default. A provider whose target/options are
static need not request connection settings. When settings are requested, the
connection must satisfy the same active, ownership, digest, schema,
completeness, and lifecycle checks as runtime resolution.

The query receives only a deeply immutable snapshot of validated non-secret
settings for that exact provider-owned connection when requested. It receives
no connection selector, connection id, secret ref or requirement name, secret
value, vault, environment or dotenv access, app-home or source-root path,
database handle, provider override, invocation callback, or authority token.
It cannot select another connection or ask the host to resolve one. A provider
with no usable exact connection cannot obtain connection settings and receives
no ambient fallback; a static query that does not request them remains valid.

The query may perform only bounded, provider-owned, content-free metadata
inspection needed to resolve a target or describe options. It receives no
prompt, Memory text, embedding input, or other semantic content and must not
invoke inference or embedding, pull, install, start, delete, or substitute a
model, mutate provider state, persist a selection, or grant authority. Its
closed sanitized result is inert until a separate host operation validates and
binds it.

This query is not `ProviderInvocationContext`. The latter remains
secret-capable, operation-scoped, and available only after ordinary typed
payload, routing, permission, and handler admission. No generic pre-authority
connection or vault context is admitted.

### 15. Provider-Account Catalog Access Is A Separate Exact Operation

ADR-131 replaces the old blanket deferral only for one provider-account model
catalog operation. The host may create a dedicated
`ProviderAccountCatalogContext` after trusted command admission and exact
active-provider/resolver selection. It is bound to the selected provider
plugin and that provider authority's exact declared connection type, and it
may resolve declared secrets only by requirement name for the lifetime of that
one content-free metadata request.

This does not widen `ModelProviderOptionsContext`, discovery, activation,
preset inspection, or a generic inbound read. The catalog context provides no
arbitrary connection selector, ref reader, vault, provider override, or model
invocation callback. It is invalidated when the resolver completes, and the
closed result is checked for revealed-secret leakage before it leaves the app
service. All remaining pre-authority secret access stays unadmitted.

## Consequences

Connection setup, credential storage, and runtime use remain distinct
authority boundaries while sharing one durable lifecycle. Integrations can
use host-managed local configuration without turning secrets into settings or
giving plugins general vault access. More default scopes, per-invocation
connection selection, cross-plugin connection grants, secret-read audit,
rotation/versioning, OAuth, and enterprise vault backends require separate
decisions.
