# ADR-154: Provider-Neutral Remote-Authoritative Domain-Record Boundary

Date: 2026-08-31

## Status

Accepted

Amended in place on 2026-11-26 for explicitly retaining saved settings across
verified runtime packaging changes.

Clarified in place on 2026-10-17 with owner approval, coordinated with ADR-175:
plugins may optionally integrate with separately owned external databases of their
choice. One selected instance database governs Branespace-managed state, not an
explicitly selected external record authority. Connection, policy, no-mirror and
uncertain-effect semantics remain unchanged; no generic database facade is added.

Amended in place on 2026-10-04 with owner approval, coordinated with
ADR-150/153/159: core-local settings revisions do not identify a dataset.
External authority coordinates and provider-contract bytes remain unchanged.

Amended by ADR-159 on 2026-09-27 only for its opt-in typed execution context:
a finite same-plugin record service may call existing host-owned record operations
under the exact Engine caller, prepared authority and live grants. Plugins gain
no direct storage writer; existing schemas, CAS, selected source, uncertainty,
and ordinary CRUD paths remain unchanged.

Amended by ADR-153 on 2026-09-25 only for its additive contextual view bridge:
bound-record draft proposals and ephemeral renderer-and-conversation consent
replace the no-iframe-values and per-instance-only rules only on that path.
V1/v2 requests, external authority and connection/secret custody remain exact.

Amended in place on 2026-09-25 with owner approval, coordinated with ADR-150:
trusted reads/replacements may carry an expected authority equality guard.
This adds no authority selector, new grant, external contract revision or retry.

Accepted on 2026-08-31 after the owner approved a remote-authoritative mode
for plugin-authored application records, with local mode remaining the default,
no local mirror or synchronization, and exact connection, egress, mutation,
idempotency, revision, and uncertain-effect boundaries.

Amended by ADR-155 on 2026-08-31. The no-mirror and no-search-index boundary
remains exact. A v2 spatial-record query may retain only bounded
operation-scoped in-memory provider features and a validated process-local
public ranking while its cursor pins the exact composite authority watermark;
it creates no durable local copy of a remote record or provider cursor.

Amended by ADR-156 on 2026-09-04. External record authority remains singular
canonical truth with no host record mirror or synchronization. Its exact
selected authority route may own a private rebuildable relevance projection
and return qualified identities and evidence through the new contract; Core
does not acquire that authority's records, vectors, index, or database.

Amended by ADR-158 on 2026-09-04 to add a distinct
`plugin_local_provider` mode with one same-plugin provider and no connection.
External-authority v1, `user_owned_remote` egress, bound-connection, secret,
provisioning, uncertainty, and no-mirror semantics remain immutable.

Amends: ADR-004, ADR-013, ADR-064, ADR-074, ADR-150, ADR-151, ADR-153

Builds on ADR-005, ADR-007, ADR-008, ADR-010, ADR-012, ADR-016,
ADR-023, ADR-040, ADR-065, ADR-079, ADR-117, ADR-118, ADR-149, and ADR-152.

## Context

ADR-150 intentionally admits only Core-owned canonical domain records. Its
stable and version branes, content objects, lifecycle facts, current projection,
idempotency result, and corpus revision live in the local Core substrate.
ADR-013's plugin-owned database is private local SQLite and explicitly cannot
become shared application truth. Neither boundary lets an application plugin
make a user-selected remote database authoritative without either copying its
records into Core or bypassing the capability and connection membrane.

A real application may instead need one database to be shared by several users.
Treating that database as a synchronized cache would require conflict resolution,
offline semantics, replication recovery, and two competing truths. Giving a
plugin a generic connection, SQL, event, brane, or projection writer would
weaken the small kernel and expose ambient authority. A closed external-authority
provider preserves the generic record surface while keeping the remote system
singularly authoritative.

The admission gate is met. The same application has a working Core-local mode,
an installed sandboxed view, several related record types, and an approved
remote-authoritative deployment need. The decision fixes canonical ownership,
authority switching, runtime registration, remote durability, data egress,
failure recovery, and mixed-authority spatial freshness. Those choices cannot
be hidden in one provider adapter or ordinary plugin settings.

## Decision

Branespace admits one optional, provider-neutral **domain-record authority**
declaration. The selected mode governs every `domain_record_types` declaration
in the same exact plugin release. Local mode remains ADR-150 without semantic
change. An external mode delegates the same closed record state machine to one
exact same-plugin high-risk capability provider and makes that provider's
system the only canonical record store for the selected release.

Core remains the contract, policy, validation, routing, and trusted-surface
host. The external system may use a different engine from Core's selected database;
using it remains optional and explicitly selected. Its declared owner and connection
make data location inspectable, while its credentials remain secret references.
It does not persist a remote record document, display or semantic text,
record lifecycle fact, stable or version brane, content object, current row, or
cursor as local record truth. Metadata-only authority, grant, settings,
connection, action, and sanitized outcome evidence is not a record mirror.

ADR-159's optional `domain.records.service.v1` admits a finite same-plugin
caller of this existing authority route. Preparation seals the selected source,
complete authority fingerprint, type declarations and allowed operations; every
call checks currentness and all conjunctive grants. The Engine remains the
caller and actor, never the record plugin's ambient permissions. Host-generated
action identity, full-document schema validation, revision CAS and uncertain
external outcomes retain their existing owners. Selected remote source access
retains its egress classification even when the plugin also supports local mode.
No mirror, credential disclosure, direct SQL or runtime writer is introduced.

### Closed Authority Declaration And Selection

`plugin.json` gains one optional top-level family:

```text
domain_record_authority {
  selector_setting
  default_mode
  modes[] {
    id
    kind = core_local | external_provider
    provider_id?          external_provider only
    connection_type_id?   external_provider only
  }
}
```

There are at most eight modes. Mode ids are unique bounded lowercase dotted or
underscore identities. Exactly one mode is `core_local`, it contains no
provider or connection field, and it is the `default_mode`. Every external mode
contains exactly one provider id and connection type id owned by the same
manifest. No declaration names a URL, connection instance, secret reference,
credential, table, SQL, schema name, migration, provider setting, runtime
callable, fallback, synchronization strategy, or per-record-type override.

`selector_setting` is an RFC 6901 pointer to one required string property in
the same closed `settings_schema`. Its enum is exactly the declared mode-id set.
When no settings record exists, the default applies; an existing malformed or
drifted setting fails closed. Selection is evaluated only from the current
validated settings projection. It is never accepted from an HTTP request,
iframe, record body, provider result, cursor, or connection setting.

Trusted read and replacement requests may additionally carry
`expected_authority` with exactly `mode_id`, `settings_revision` (or null without
saved settings), and `scope_digest`. Current authority inspection exposes the
existing complete authority-scope digest, or unavailable; absence is not proof
of a match. For external authorities the host compares all fields with the actual
sealed dispatch route before provider entry. Core-local guards compare mode and
complete scope digest under ADR-150; a settings revision alone changes neither
the local dataset nor its access scope. This is only an equality guard on host-selected authority,
never a way to choose a mode, connection or old dataset. Including the complete
scope digest detects connection replacement even when mode and settings revision
are unchanged. Core-local replacement checks selection inside its transaction.
The guard remains host-private for installed views. Omission preserves existing
callers and the public provider-contract bytes remain unchanged.

2026-09-23 clarification: after a version-only contract update, an explicit
settings save may revalidate the saved document against the current release
when the saved manifest digest equals the current manifest contract with only
its version replaced by the saved version. This proves the authority declaration,
selector, schema and governed record set are unchanged. The normal revision
check and dataset-switch ceremony still apply; reads remain unavailable until
the save commits. This is neither automatic configuration migration nor grant
carryover. A changed contract still requires a separately admitted migration;
an old external grant never authorizes the new release.

2026-11-26 amendment to the version-only rule. A person reviewing an exact
new release may also retain the identical settings document when only the
version and runtime artifact inventories changed. Reconstructing the saved
manifest digest from the current contract, the old successful activation and
its verified runtime artifact inventory proves this condition. This covers
changes such as adding a file to a packaged provider. It grants no permission
to use the provider or execute the file. Any other contract difference or
missing proof precludes this renewal. Revision and release checks still apply
at the settings write.

The declaration has one normalized digest. Activation identity also commits
the complete ordered set of same-manifest domain-record declaration digests.
Changing a mode's meaning, provider, connection type, or governed record set
requires a new immutable plugin release. All same-manifest record references
therefore resolve within one authority; local-to-remote and remote-to-local
record references are invalid.

Switching modes exposes a different dataset. No record is copied, reconciled,
merged, deleted, or migrated. Prior local records remain local and become
visible again only after selecting local mode. Remote records remain remote.
The host must disclose this dataset switch and no-sync rule before accepting an
external selection. Mode changes use the current settings revision and fail on
concurrent drift.

### Exact Capability, Runtime, Connection, And Grant

The universal identities are:

```text
contract steward        ai.branespace.core.domain_records
capability              domain.records.external_authority
contract                domain.records.external_authority.v1
authority scope         domain.records.external_authority_scope.v1
required risk           high
```

The steward publishes only the inert ADR-117 contract package. It provides no
storage provider and does not require the optional capability. An external
record plugin declares the capability under `provides`, with the exact contract
reference, and does not require its own provider.

Runtime registration must produce exactly one same-plugin provider descriptor,
one context-accepting handler, one matching contract claim, and one specialized
external-domain-record authority descriptor for each declared external mode.
The descriptor fixes provider id, provider plugin id, data-egress class, and
connection type id. Registration, installation, activation, settings selection,
connection creation, or view launch grants no invocation authority.

Before each external operation, Core seals and immediately revalidates the
exact activated manifest and release, runtime-artifact revision, authority and
record-declaration-set digests, selected settings revision, provider and
contract claim, connection-type digest, current usable default connection
binding, and scoped permission grant. Drift prevents dispatch. There is no
provider substitution or fallback to local mode.

The host derives an exact `domain.records.external_authority_scope.v1` value.
It commits the declaring plugin, provider, user-owned-remote egress class,
connection type and current connection-binding digest, activation and runtime
coordinate, authority declaration, complete record-declaration set, and the
closed operation set. It contains no secret value or reference. Replacing or
updating the connection, provider, release, runtime artifact, settings mode, or
record declaration invalidates the grant rather than silently widening it.

Selecting external mode is a host-owned compare-and-swap ceremony. The host
first proves the exact connection and required-secret presence without reading
or returning a secret. It then identifies the exact provider and record types
and explains remote canonical ownership, record egress, mutation, no sync, and
dataset switching before obtaining the high-risk scoped grant and committing
the setting. Selecting local mode needs no external grant and grants no remote
deletion. Connection configuration is provenance and readiness, not permission.

The provider receives a narrower operation-scoped context than the ordinary
generic invocation context. It exposes immutable selected authority and record
declaration coordinates plus resolution of only the manifest-bound current
connection and its declared secrets by requirement name. It exposes no
connection selector, arbitrary connection id or ref, vault, database handle,
provider override, model or capability invoker, local record store, event or
brane writer, service locator, or HTTP client supplied by Core. The context and
derived secret access expire when the handler returns.

### External Canonical Record Contract

The v1 request is one closed tagged variant:

```text
query | read | semantic_snapshot | create | replace | tombstone | inspect_action
```

Query names one exact record type, a limit from one through fifty, and an
optional bounded opaque cursor. Read names one exact record UUID. Create carries
one host-issued action UUID and one schema-valid canonical document. Replace
adds an exact record UUID and positive expected revision and is full replacement.
Tombstone carries the action, record, and expected revision and remains logical.
`inspect_action` accepts only the exact action and request digest and performs
no mutation. `semantic_snapshot` is read-only, spans only the complete selected
same-manifest record set, and requests at most 257 active records.

Every document remains subject to ADR-150's closed schema, canonical 64-KiB
limit, record-reference rules, and host-derived display and semantic selectors.
Core validates request documents before dispatch and validates every returned
document before release. Query and semantic-snapshot returns are bounded to
4 MiB of canonical record data and may return fewer rows with `truncated`.
Neither provider code nor remote columns can redefine schemas, infer fields,
choose presentation, or return executable values.

An external record has the same logical canonical shape as ADR-150: stable
record-brane UUID, immutable positive revisions with version-brane UUIDs and
canonical content digests, declared reference edges, append-only lifecycle
facts, active or tombstoned current state, created and changed UTC times and
sequences, and one monotonic authority corpus revision. The remote schema need
not copy Core's tables, but the provider must prove those contract identities.
All revisions and sequences are positive JSON-safe integers. Timestamps never
substitute for revision or ordering.

The provider's remote transaction atomically reserves an action and request
digest, validates expected revision and active same-authority references,
writes the immutable version and lifecycle fact, advances current state and the
authority corpus revision, and records the bounded result. The durable action
ledger is part of external canonical recovery, not a Core TTL cache. Reusing an
action with the same digest returns the proven prior result as a replay;
reusing it with another digest is a conflict and changes nothing.

Provider cursors are never sent directly to the client. Core seals the opaque
cursor with the exact authority coordinate, record declaration, and provider
corpus revision. Drift or use with another authority fails closed.

### Mixed-Authority Semantic Snapshot And Freshness

ADR-151 may consume local and external domain records together without storing
a local remote-record projection. Core obtains one bounded current snapshot
from each selected authority, validates its documents and declarations, and
derives display and semantic text in memory. It applies deterministic
round-robin admission across authority ids before ranking because independent
event sequences are not globally comparable. Per-authority recency remains
descending changed sequence then ascending record type and record id.

A single integer cannot prove freshness across independent databases. The
domain-record corpus watermark becomes a canonical SHA-256 digest over the
ordered set of exact authority-coordinate digest and positive corpus-revision
pairs. Local event sequence remains local evidence and is never fabricated for
remote truth. Every ranked target retains its authority coordinate, stable
record and version-brane ids, revision, content digest, and source sequence in
the host-only seal. Revalidation rereads the same authority. One unavailable
authority makes the combined projection unavailable rather than silently
omitting that application's records or presenting an old score as current.

### Failure, Uncertainty, And Surfaces

A failure proven before any remote request is an unavailable or rejected
operation. A read, query, snapshot, or inspect failure is sanitized unavailable.
After a mutation may have been dispatched, timeout, cancellation, exception,
connection loss, or malformed response is `outcome_unknown`; Core never guesses
and never automatically redispatches the mutation.

The exact read-only `inspect_action` may reconcile an unknown outcome. The
provider must serialize it with the same action so `missing` cannot race an
in-flight commit. A proven stored result resolves the action; a still-unprovable
result remains unknown. Provider URLs, statements, headers, secret material,
record content, and private diagnostics never enter errors, logs, traces,
events, idempotency metadata, or public responses.

ADR-150's generic HTTP CRUD shape and ADR-152 host presentations remain the
only trusted human record surface. ADR-153's sandbox bridge remains exactly
query, read, and host-owned `present_*`; it receives no provider, connection,
secret, grant, cursor interior, action id, expected revision, mutation value,
or fetch proxy. View-instance data-release consent remains separate from the
external-authority grant and still ends with that exact frame.

Those bridge restrictions describe the unchanged v1/v2 record path. ADR-153's
v3 contextual path separately admits bound-subject full-document proposals with
trusted review and ephemeral renderer-and-conversation disclosure consent. The
host still owns exact source/connection authority, action identities and final
mutation admission; no frame can select an authority or bypass canonical CRUD.

Remote schema provisioning is not an ADR-013 migration. A connection to an
existing remote service does not prove that its schema, grants, functions, or
contract version exist. Version one admits only an already-provisioned exact
remote schema plus a bounded readiness check. A later automated provisioning
or upgrade operation needs its own explicit external-migration authority,
idempotency, uncertain-effect, rollback, and recovery decision.

### Explicit Non-Goals

This decision admits no local/remote sync, offline write queue, conflict merge,
remote-record cache or search index, cross-authority record reference, generic
database provider, SQL or migration executor, arbitrary provider choice,
background mutation, direct iframe network or CRUD, model or Agent record
context, physical deletion, forensic erasure, backup, restore, tenancy policy,
remote identity management, or claim that a sandbox contains malicious code.

## Alternatives Considered

- **Copy remote records into Core.** Rejected because it creates synchronization,
  two candidate truths, and unresolved conflict and recovery semantics.
- **Use plugin-private local storage as a cache.** Rejected because ADR-013 is
  isolated local implementation state and cannot become shared record truth.
- **Give the plugin a database or generic capability invoker.** Rejected because
  it bypasses exact schemas, provider selection, connection custody, policy,
  idempotency, surface authority, and failure mapping.
- **Select authority per record type.** Rejected because same-manifest references
  and transactions would cross canonical owners without a distributed protocol.
- **Order authorities by timestamp or take the largest corpus revision.** Rejected
  because clocks and independent counters do not form a global revision.
- **Let connection configuration imply consent.** Rejected because a secret ref
  and working endpoint are neither data-egress nor mutation authority.

## Consequences

An application plugin can choose either private local Core truth or one shared
remote authority without putting its domain vocabulary, provider protocol, or
database schema into the kernel. Existing generic CRUD, spatial, presentation,
and sandbox surfaces continue to operate through the selected authority.

The cost is a new inert manifest family, contract steward, high-risk runtime
authority descriptor, exact scoped grant, remote action and lifecycle ledger,
authority-qualified cursors and watermarks, no-sync mode-switch UX, and
temporary unavailability whenever any exact coordinate cannot be proven.
