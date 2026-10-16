# ADR-158: Plugin-Local Canonical Domain-Record Authority Boundary

Date: 2026-09-04

## Status

Accepted

Amended by ADR-175 on 2026-10-16: an instance-owned plugin-local dataset uses the
selected instance database with logical plugin isolation, including its vectors
and work records. Separate private SQLite custody is no longer a placement rule.
Selecting remote Core infrastructure does not select an external business-data
authority. Existing record lifecycle, grants and external-mode semantics remain.

Accepted on 2026-09-04 after the owner required an application plugin to offer
an internal local or connection-backed remote database without misclassifying
the local database as Core-owned or granting it remote authority.

Amended by ADR-161 on 2026-09-04. Its persistent authority-local relevance
deferral is replaced by an exact provider-owned durable-work path with a bounded
host-lent plugin-local worker and database-maintenance context.

Amends: ADR-004, ADR-013, ADR-064, ADR-150, ADR-154, ADR-156

Builds on ADR-005, ADR-007, ADR-008, ADR-010, ADR-012, ADR-016, ADR-023, ADR-040,
ADR-065, ADR-074, ADR-079, ADR-117, ADR-118, ADR-121, ADR-151, ADR-152, ADR-153,
ADR-155, and ADR-157.

## Context

ADR-150 makes Core's event, brane, object, relation, and projection store
authoritative for `core_local` records. ADR-154 adds an `external_provider`
whose connection-backed system is canonical truth. ADR-013 permits private
local SQLite but, except for Memory, makes its tables implementation state.

No authority coordinate then describes an application whose own local database
implements canonical records. `core_local` would falsely claim Core ownership;
`external_provider` would invent a connection, secret, network, and remote
egress. ADR-156 names this relevance placement without a representable mode or
connectionless route grammar.

The admission gate is met: one plugin has local and optional remote deployments,
its records participate in generic views, and ADR-156 requires relevance. This
changes truth, persistence, public contract, manifest, permission, failure, and
placement; Core storage, mediation, misclassification, and deferral differ.

## Decision

Branespace admits one additive **plugin-local provider** domain-record
authority. In this mode, one exact same-plugin runtime provider is the sole
logical authority for the selected dataset, while the host retains physical
custody and isolation of that plugin's migration-current private database.

Core owns the universal contract, policy, currentness, trusted surfaces, and
boundary validation, but learns no SQL schema and persists no second record
truth. Physical custody does not make Core the logical owner; plugin SQL gives
no ambient host or cross-plugin storage authority.

### Closed Authority Modes And Selection

ADR-154's existing `domain_record_authority` family gains one mode kind:

```text
domain_record_authority {
  selector_setting
  default_mode
  modes[] {
    id
    kind = core_local | plugin_local_provider | external_provider
    provider_id?          plugin_local_provider or external_provider
    connection_type_id?   external_provider only
  }
}
```

Exactly one mode is local, either `core_local` or `plugin_local_provider`, and
is the default. `core_local` has neither provider nor connection;
`plugin_local_provider` has one same-manifest provider and no connection; and
`external_provider` retains one same-manifest provider and connection type.
Existing declarations with one default `core_local` retain identical meaning.

The mode governs the complete same-manifest record set. A release cannot offer
both Core-local and plugin-local datasets or select per record type. Provider
ids are unique across provider-backed modes. Modes contain no path, SQL,
migration, URL, secret, connection instance, callable, sync, or fallback.

Switching exposes a distinct dataset without copy, mirror, merge, migration,
queue, or deletion. Data remains dormant under its own authority until
reselected; drift fences work and never falls back.

### Exact Plugin-Local Contract And Facade

The exact identities are:

```text
contract steward   ai.branespace.core.domain_records
capability         domain.records.plugin_local_authority
contract           domain.records.plugin_local_authority.v1
request schema     domain.records.plugin_local_authority.request.v1
response schema    domain.records.plugin_local_authority.response.v1
authority scope    domain.records.plugin_local_authority_scope.v1
provider context   domain.records.plugin_local_authority.provider_context.v1
database facet     domain.records.plugin_local_authority.database_transaction.v1
required risk      high
provider class     local_runtime
data egress class  local_process
```

The steward publishes only an inert ADR-117 package. One eligible same-plugin
provider per local mode binds the release, runtime, declarations, contract,
high risk, and `local_process`. Installation, activation, migration, default
selection, or view launch grants no invocation.

External production plugins receive only this additional exact facade leaf:

```text
branespace.plugin_api.contracts.domain_records.plugin_local_authority_v1
```

It exposes closed values and validators, with no database, context, connection,
or invoker. The required deferred record-runtime facade coordinate is
`branespace.plugin_api.runtime.domain_records.plugin_local_authority_v1`.
It and the provider-context and database-facet identities are admitted future
eligibility gates, not exposed or implemented leaves. Until the required record
and relevance runtime contexts land, plugin-local record dispatch and ready
plugin-local authority-local relevance are unavailable, never simulated.

The v1 request uses ADR-154's closed logical operations:

```text
query | read | semantic_snapshot | create | replace | tombstone | inspect_action
```

The inert package declares those future logical request and response shapes as
closed structural supersets. Separate operation-correlated request and response
value types and validators must enforce ADR-154-equivalent bounds, references,
UUIDs, immutable revisions, digests, lifecycle, cursors, corpus revision,
actions, and tombstones before any provider becomes runtime-eligible; they are
not implemented by the contract-only slice. Local custody, scope, evidence, and
failure require separate identity; external-authority v1 is not reused.

### Private Database And Canonical Truth

ADR-013 migrations may evolve only the same plugin's private schema during
activation. They may transform storage representation only while preserving
every logical identity, version, lifecycle, action, and corpus fact. They may
not create, replace, tombstone, import, or move logical record truth. The
managed migration ledger proves schema history, not record history.

For one provider operation, composition supplies the database facet only after
proving mode, plugin, provider, activation, runtime, declarations, migrations,
grant, operation, deadline, and nonce. `query`, `read`, and `semantic_snapshot`
use read mode; create, replace, and tombstone use write mode; nonmutating
`inspect_action` reads behind the same writer-serialization barrier. Bounded
parameterized operations run in one short host transaction, expire with the
handler, and cannot be retained, nested, widened, or cross another call.

The provider database's append-only lifecycle and action facts, brane
identities, content digests, same-authority reference relations, and corpus
revision are canonical for this mode. Every record identity is qualified by
its authority coordinate; a UUID alone never joins datasets. Mutable current
and relevance structures are projections. Its schema need not copy Core
tables, but it must prove the closed logical state machine through the contract.

This bounded amendment is not a generic plugin-data exception. Consumers see
only authority-qualified branes and typed operations through Core; they never
read the schema, share DDL, or receive its facet. Every record and version stays
representable by declared brane, relation, content, and lifecycle identities.

### Locality, Connections, Permission, And Failure

`plugin_local_provider` is same-host and connectionless. Its grant scope binds
release, runtime, `default_without_record` or exact settings revision, mode, provider,
`local_runtime`, `local_process`, database and migration digests, authority and
record declarations, and the complete operation set. It contains no caller,
request, content, path, SQL, credential, URL, connection, grant, deadline, or
nonce. The operation seal separately binds caller, exact request and operation,
scope digest, grant, deadline, and nonce.

The contract authorizes no network or external disclosure. A LAN, loopback
service outside the managed database boundary, cloud database, or any
connection-backed store remains `external_provider`, with ADR-154's
`user_owned_remote` egress, connection, secret, and uncertain-effect rules.
Such a provider is ineligible for plugin-local dispatch.

Core revalidates authority and grant before every operation. Failed reads are
unavailable, never empty. A proven rollback fails; a proven committed action
completes or replays. Any unprovable commit is `outcome_unknown`; only
nonmutating `inspect_action`, serialized against writers, may reconcile it.
Core never blindly redispatches. There is no Core-local or remote fallback.
Missing database, migration, provider, or release yields unavailable.

### Authority-Affine Relevance

ADR-156's `relevance_routes` grammar becomes this exhaustive matrix:

```text
core_local              not_participating | host_local_projection
plugin_local_provider   not_participating | host_local_projection |
                        authority_local_provider
external_provider       not_participating | authority_local_provider
```

An authority-local route requires `connection_type_id` exactly when its
authority is external and forbids it when plugin-local. Core-local cannot use
authority-local; external cannot use host-local. No failure changes the route.

A host-local projection reads bounded canonical facet material only through
the typed record contract. It may retain qualified features, index structures,
watermarks, and provenance, but no record mirror. It is rebuildable and fails
current when the selected authority or corpus revision cannot be proved.

ADR-156's `relevance.query.v1` is amended before its first publication; no
published provider, grant, route, cursor, or result coordinate is reinterpreted.
Its route and scope now seal an exact authority kind and condition connection
presence on that kind:

```text
core_local + host_local_projection
  settings absent or exact revision; connection absent
plugin_local_provider + host_local_projection
  default_without_record or exact settings revision; connection absent
plugin_local_provider + authority_local_provider
  default_without_record or exact settings revision; connection absent
external_provider + authority_local_provider
  exact settings revision; matching connection bound
```

`default_without_record` is an explicit coordinate valid only for the declared
default mode, not an inferred revision. A plugin-local authority-local
route names a distinct same-plugin v1 provider, one query mode,
`local_runtime`, `local_process`, and no connection. External connection and
host-local meanings otherwise remain unchanged.

The required deferred relevance-runtime facade coordinate is
`branespace.plugin_api.runtime.relevance.plugin_local_query_v1`. Its future
`relevance.query.plugin_local.provider_context.v1` contains only
`relevance.query.plugin_local.database_read_transaction.v1`: an exact
same-plugin, operation-scoped, bounded read-only facet with no path, raw
connection, general SQL service, write, network, or retention. These are
admitted eligibility identities, not exposed or implemented leaves. A provider
needing a persistent authority-local index remains unavailable until a separate
admitted durable-work path proves readiness. Query modes remain bounded local
disclosures.

Route and index generations also seal the plugin-local provider, database and
migration state, source release, declarations, corpus revision, relevance
provider, algorithm or vector space, and grants. Record mutation never waits
for indexing. Failed projection work is partial or lagging and recovers through
the typed operation surface, not by opening the database or copying records.

### Security And Lifecycle

The same-user `containment=none` model remains honest. These facades reduce
authority but cannot contain malicious same-user code; conformance forbids
bypassing authority, the database facet, policy, or egress classification.

Disablement, drift, runtime loss, revocation, or switching fences work without
deleting data. Uninstall, backup, restore, export, erasure, and downgrade remain
separate from tombstone or selection.

Private schema persists across releases. Representation-preserving DDL or DML
may evolve it, but migration cannot write logical record lifecycle facts,
reinterpret identities, or move mode data. Failure blocks activation; downgrade
is not automatic recovery.

### Explicit Non-Goals

This decision admits no generic plugin database, raw connection, arbitrary SQL
service, direct cross-plugin table access, Core record mirror, local/remote
sync, dual write, conflict merge, offline remote fallback, background record
mutation, remote provisioning, cross-authority reference or transaction,
physical deletion, forensic erasure, backup, restore, tenancy policy, or
provider-specific schema.

It does not choose tables, an ORM, HNSW, vector database, embedding model,
index algorithm, endpoint, UI, benchmark, deployment, or migration sequence.
It grants no Agent context, presentation, iframe network, model, or score authority.

## Alternatives Considered

- **Keep all local canonical records in Core.** Rejected because it prevents a
  plugin from owning its internal local implementation while offering the same
  application against an optional remote authority.
- **Call the plugin database `external_provider`.** Rejected because it invents
  connection, secret, egress, and distributed-failure semantics.
- **Let plugin code open its database directly.** Rejected because paths, raw
  connections, ambient SQL, and cross-operation handles bypass custody,
  currentness, transaction, and authority mediation.
- **Mirror the plugin database into Core.** Rejected because two durable copies
  would compete for canonical truth and require synchronization and recovery.
- **Defer the mode.** Rejected because accepted relevance grammar already
  claims support for a concrete authority that the manifest and resolver
  cannot represent truthfully.

## Consequences

An application plugin can now offer a genuine internal local database and an
optional connection-backed shared database behind the same generic record and
relevance surfaces. Canonical custody, egress, connections, grants, failures,
and projections stay explicit rather than being inferred from “local.”

The cost is one authority kind, one additive contract, two deferred narrow
contexts, one facade leaf, conditional route grammar, and strict lifecycle,
currentness, and no-fallback validation. The host index stays derived; the
plugin-local record ledger is singular canonical truth for its selected dataset.
