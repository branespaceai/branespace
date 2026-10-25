# ADR-150: Plugin-Authored Canonical Domain-Record Brane CRUD Boundary

Date: 2026-08-29

## Status

Accepted

Clarified in place on 2026-10-25 for the owner-requested multiline record fix:
summary and semantic projections replace ordinary line breaks and tabs with
ASCII spaces without changing canonical documents. Labels remain strict;
NFC, other control rejection, selector order and byte bounds remain unchanged.

Amended by ADR-175 on 2026-10-17 with owner approval, coordinated with ADR-013:
the selected adapter prepares native relational fields and references from exact
plugin-owned declarations under exclusive maintenance before activation succeeds.
This replaces the no-table rule, not inert discovery or the no-runtime-writer rule.
The same approval extends references to explicitly declared nested exact historical
versions. Optional external database ownership remains governed by ADR-154.

Amended by ADR-175 on 2026-10-16: structured instance-owned record payloads reside
in the selected database, retaining their exact content/version identities.
Physical attachments remain in a file store. Record schema ownership, canonical
events, mutations and explicit external-authority selection remain unchanged.

Amended in place on 2026-10-04 with owner approval, coordinated with
ADR-153/154/159: core-local source identity excludes configuration revision.
Settings history and compare-and-set remain distinct from dataset authority.

Amended by ADR-159 on 2026-09-27 only for its opt-in typed execution context:
a finite same-plugin record service may call existing host-owned record operations
under the exact Engine caller, prepared authority and live grants. Plugins gain
no direct storage writer; existing schemas, CAS, selected source, uncertainty,
and ordinary CRUD paths remain unchanged.

Amended in place on 2026-09-25 with owner approval, coordinated with ADR-154:
trusted read and replacement callers may require an exact expected authority
coordinate. This is a fail-closed equality guard, never authority selection or
a grant. Existing callers and canonical CRUD lifecycle semantics remain exact.

Accepted on 2026-08-29 after the owner required an independently released
plugin to contribute a durable application record that other Branespace
projections can discover, without teaching Core that plugin's domain model or
letting plugin code write shared storage.

Amended in place on 2026-08-30 after the first disposable application-view
rehearsal proved that an optional selected field could be validly absent from a
record while the display projector treated that absence as an invalid record.
The amendment makes optional-selection omission explicit without changing the
schema, authority, or record state machine.

Amended in place on 2026-08-31 after a second record type in the first
application plugin required one exact relationship to another record without
putting domain vocabulary or an opaque identifier convention in Core. The
amendment admits bounded same-manifest record references as immutable
version-to-stable-brane relations. It does not admit cross-type queries,
plugin-owned shared storage, runtime writers, or synchronization.

Amended by ADR-154 on 2026-08-31 to make this Core-owned canonical graph the
unchanged default `core_local` authority while admitting one separately
selected external-authoritative implementation of the same closed state
machine. External mode creates no local record graph, document, lifecycle fact,
current projection, semantic mirror, or synchronization path.

Amended by ADR-158 on 2026-09-04. ADR-150 remains unchanged for `core_local`;
an exact selected plugin-local provider may separately own the same logical
brane state machine in its host-custodied private database through a closed
typed contract, never a generic shared-store writer, mirror, or direct reader.

Amends: ADR-004, ADR-064

Builds on ADR-001, ADR-002, ADR-005, ADR-007, ADR-008, ADR-012, ADR-013,
ADR-016, ADR-040, ADR-065, ADR-117, and ADR-118.

## Context

The manifest can already name brane, relation, event, and projection types,
but those declarations are inert. Runtime registration deliberately exposes no
event appender, brane store, relation store, database, service locator, or HTTP
route. Plugin-owned migrations operate only on one private database and cannot
make a domain object shared canonical truth.

That leaves a real product gap. A first-party CRM plugin is the motivating
consumer: its records must be durable branes that generic Core and Shell
projections can identify, while CRM field names and behavior remain outside
Core. The same boundary must fit another plugin-authored record without an
opaque document store or a domain-specific branch in the kernel.

The admission gate is met. The external feature plugin, shared brane graph,
local application surface, and downstream semantic projection are concrete
consumers. The choice fixes long-lived truth, schema stewardship, mutation
authority, revision semantics, and recovery. Private plugin SQL, raw substrate
write access, Core-owned domain tables, and a closed host record primitive have
materially different tradeoffs. Existing ADRs describe the pieces but do not
admit a safe path that composes them.

## Decision

Branespace admits one closed, plugin-authored **canonical domain-record**
family. A record is a stable plugin-defined semantic brane with immutable
version branes and exact content objects. Core owns the generic persistence and
state machine; the activated declaration owns every domain name, field, schema,
and display or semantic selection.

No plugin runtime handler directly performs or owns a canonical record mutation.
ADR-159's optional `domain.records.service.v1` lets an admitted handler request
only prepared same-plugin operations. The host supplies the Engine actor and
fresh action identity, independently checks the exact current authority and
schema, and executes these existing commands. The SDK exposes neither storage
nor a general capability invoker. Schema validation is host execution of inert
activated data, not execution of plugin code. The plugin owns its tool behavior.

The additive optional `expected_authority` on trusted read/full-replace requests
contains exactly `mode_id`, `settings_revision` (or null without saved settings),
and `scope_digest`. For core-local records, the host compares the selected mode
and complete scope digest; `settings_revision` is configuration history, not
dataset identity. The core-local v1 coordinate retains its revision slot as null:
plugin release, authority declaration, selected mode and record declarations
determine identity. An ordinary settings save therefore preserves that identity.
A mode, release or declaration mismatch refuses
before source access or mutation; callers cannot select a dormant authority.
Core-local replacement performs this check inside the same transaction that
holds settings selection stable through commit. Omission preserves existing
request semantics. Record UUID/revision equality never proves authority equality.

This amends only ADR-004's previously abstract durable-facts allowance by
admitting the closed host operation below, and ADR-064's closed vocabulary by
adding the one inert declaration family below. Every prohibition on ambient
writers, private coupling, declaration-time effects, and undeclared extension
families remains exact.

### Inert Manifest Declaration

`plugin.json` gains one optional top-level family:

```text
domain_record_types
```

It contains at most thirty-two declarations. Each declaration contains only:

```text
record_type_id
stable_brane_type
version_brane_type
has_version_relation_type
version_content_relation_type
created_event_type
replaced_event_type
tombstoned_event_type
record_schema_id
record_schema
display.label_field
display.summary_fields
semantic_fields
record_references[]? {
  field
  target_record_type_id
  relation_type
}
```

`record_type_id` and `record_schema_id` are versioned lowercase dotted
identities. The brane, relation, and event identities are lowercase dotted
names also declared by the same manifest in their existing general families.
The stable and version brane types differ; relation and event roles are
unambiguous; and one activated identity has one declaring plugin and one exact
normalized declaration digest. Across active declarations, no stable or
version brane type, lifecycle event type, or relation type may be reused by a
different `record_type_id` or in a different role.

Each declaration may contain at most sixteen `record_references`. The stable-target
form shown above names one top-level bounded-string field in that declaration, one
`record_type_id` declared by the same exact manifest, and one otherwise-unused
relation type also present in the manifest's `relation_types`. Reference fields
contain canonical host record UUIDs, may be required or optional according to
the record schema, and cannot be display or semantic selectors. A reference may
target its own type. Reference relation identities are unique across the whole
manifest and cannot reuse lifecycle graph roles. Activation resolves the
complete same-manifest type graph; it never infers a target from a field name.

An explicitly declared historical-version reference may instead name bounded
schema paths to a record UUID and positive revision in the same closed object,
including an ordered array member. It also declares the same-manifest target type
and its distinct relation role. Paths are inert schema coordinates, never queries
or executable expressions. The host resolves the exact retained target version,
validates its type, owner and selected authority, and persists native foreign keys
to that version. It never substitutes the target's current revision. Array order
and repeated captures remain explicit source-child identities. Tombstoning the
target preserves retained versions and their inbound historical references;
ordinary stable-target references keep their existing active-target requirement.
A new meaning requires a new immutable record type; old references are not
reinterpreted. This admits no cross-authority foreign key or implicit join.

`record_schema` uses a closed, bounded, host-supported JSON-object-schema
subset. External references, recursive schemas, custom formats, executable
validators, and plugin callbacks are forbidden. It may describe only ordinary
local record data. Raw credentials, authority bearers, executable code,
filesystem paths used as authority, provider overrides, and secret values are
not domain-record fields. Secrets remain references governed by their existing
contracts.

The display and semantic selectors are ordered RFC 6901 JSON Pointers to
schema-declared string leaves. `label_field` is one required non-empty leaf;
`summary_fields` contains at most eight leaves; and `semantic_fields` contains
at most sixteen leaves. An absent optional summary or semantic leaf contributes
no text; present selected leaves retain declaration order, and an absent or
empty value is never substituted for the required label. A selector grants
only deterministic local projection of the selected value. It does not grant
model context, provider egress, indexing, ranking, frontend execution, or
mutation.

The whole declaration is inert during discovery. Activation validates its
shape, references, schema closure, selector targets, ownership, uniqueness, and
digest. Before activation succeeds, the selected trusted adapter must prepare or
verify the exact native record schema under ADR-175's exclusive maintenance.
Activation creates no record, route, provider, handler, permission, or UI, and
executes no plugin-supplied DDL. Changing any identity, schema meaning, selector,
or lifecycle rule requires a new `record_type_id`; a plugin release cannot reinterpret an existing
identity by changing its digest.

This is the first admitted specialized family under ADR-064. It is not a
generic `extension_contracts` field and cannot carry callables, SQL, URLs,
component bytes, arbitrary operation names, or private dispatch payloads.

### Native Relational Fields

Plugin declarations own field meaning; the selected storage adapter owns native
tables, type mappings, identifiers, constraints and maintenance. The host receives
one typed record-fields port on the coherent storage session. Feature code uses
existing CRUD or ADR-159's same-plugin service, with no raw connection, SQL, DDL,
caller-selected table or shared storage writer.

Scalar fields use typed columns specific to the admitted shape. Closed nested
objects and bounded arrays use owned child relations with explicit keys and order.
The bounded initial shapes are strings/enums, exact integers, booleans, objects
and arrays of those values. Required, absent, null and empty values preserve their
declared meaning across engines. Unsupported shapes fail before activation; no
serialized or generic EAV fallback is permitted. Candidate keys, functional
dependencies and relationships require owner review: schema conversion alone is
not proof of 3NF and field names do not imply business uniqueness.

Native version rows have exact keys to record/version branes, canonical lifecycle
events and the retained content encoding. Typed fields and child rows reference
their immutable version; declared record references use database-enforced foreign
keys with the correct target type and owner. Integrity does not replace permission,
selected authority, active-target or declaration checks. New versions do not
rewrite old fields or references.

Create/replace commit content encoding, native fields and children, graph, event,
current projection and idempotency in one selected transaction. Complete ordinary
reads reconstruct fields through the typed port and verify the exact canonical
version and encoding digest. Missing native fields fail even when the retained
encoding exists; JSON is not an ordinary read fallback. Explicit reconstruction
uses exact canonical versions and the retained prepared declaration. Generic
display/semantic projections remain separately rebuildable and have no domain
columns. Historical schema custody survives disablement and uninstall.

### Canonical Record Graph

One active record has this generic shape:

```text
stable plugin-authored brane
  -> declared has-version relation
immutable plugin-authored version brane
  -> declared version-content relation
content-addressed canonical JSON object
immutable plugin-authored version brane
  -> declared record-reference relation
stable target-record brane
```

The has-version relation always uses `record` at position one and `version` at
position two. The version-content relation always uses `version` at position
one and `content` at position two. A declaration selects only their relation
types; it cannot redefine participant roles, positions, or target kinds.
Every present stable-target reference uses the source `version` brane at position
one and the target `target_record` stable brane at position two. The historical
form targets the exact retained version brane and preserves its captured revision
and source-child position. The relation belongs to the
immutable source version, so a later replacement can change a reference without
rewriting historical graph truth.

The content object is the canonical encoding of an envelope containing the
exact `record_schema_id` and schema-valid record value. It is at most 64 KiB of
canonical bytes.
Record identity and revision are host-owned and are not accepted from the
record body. Display selection is at most 4 KiB of UTF-8 in aggregate;
semantic selection is at most 2 KiB in aggregate. Selected projection strings
are NFC, printable, and assembled in declared order without field-name heuristics.
Canonical document strings remain unchanged, including their original whitespace.
For each selected summary or semantic leaf only, replace each CRLF pair with one
ASCII space, then replace each remaining CR, LF or HT with one ASCII space before
the printable-text check. Do not trim or collapse whitespace. Required labels
receive no whitespace normalization. NFC validation remains required; every other
non-printable character is still rejected. Assemble non-empty selected values
in declaration order using LF separators and apply the existing aggregate byte
bounds to the resulting projection. Previously accepted values retain identical
projection bytes. This changes no record schema, declaration identity, canonical
content encoding or independent relevance-facet representation recipe.

Create stores one content object, creates the stable brane and revision-one
version brane, creates both lifecycle relations and every present reference
relation, and appends the declared created fact. Replace stores a new content
object, creates one new immutable version brane and all applicable lifecycle
and reference relations, and appends the declared replaced fact. Tombstone
appends the declared tombstoned fact and changes only
the current lifecycle projection. Existing branes, versions, relations,
objects, and append-only facts remain.

The host supplies event source, actor, record and version identities, positive
revision, declaration digest, content-object identity, causality, and time.
Plugin or caller input cannot choose another declaration, event type, source,
actor, relation role, object identity, revision, or owner. Lifecycle event
payloads contain bounded identity and revision metadata only, never record,
display, or semantic text.

The content-addressed encoding resides in the selected database. One transaction
stores that encoding and the native fields, appends lifecycle and substrate facts,
creates graph rows, records idempotency outcome, advances the domain-record corpus
revision, and updates the current projection. A failed transaction publishes none
of that mutation; physical attachment bytes retain their separate file custody.

Before create or replace commits, every present stable-target reference must
resolve to one active current row of the declared target type under the same
activated plugin release. The target stable brane, current declaration digest, and lifecycle
must match. Failure rejects the mutation and rolls back its idempotency
reservation and graph writes. Tombstoning a target does not rewrite or erase
historical inbound relations; subsequent mutations cannot create a new current
version pointing to that tombstoned target.

### Host-Owned Current Projection

Core maintains one generic rebuildable projection. Every row contains only:

```text
declaring plugin id and record-type identity
stable record-brane id
positive current revision and current version-brane id
current content-object id and declaration digest
lifecycle: active or tombstoned
bounded label, summary, and semantic text
created and changed event timestamps and sequences
```

It contains no domain-specific column, private plugin row id, runtime handler,
provider identity, permission bearer, or executable presentation. The
projection is not canonical truth. Rebuild replays the exact lifecycle and
graph facts, reads only their exact content objects, and validates them against
the exact activation-pinned declaration. Missing or mismatched declarations,
objects, lifecycle or reference graph edges, schemas, revisions, or digests make that record
indeterminate; Core never guesses fields or falls back to raw JSON display.

Create, replace, and tombstone advance one monotonic domain-record corpus
revision. Downstream disposable projections seal that watermark and exact
record revision rather than inferring freshness from timestamps.

### Closed CRUD State Machine

The host exposes exactly four type-scoped operation identities:

```text
domain.record.create
domain.record.query
domain.record.replace
domain.record.tombstone
```

They are host operations over one exact activated declaration, not capabilities
provided by a plugin runtime and not a generic document or capability
dispatcher. A source declaration, activation, or UI selection grants no
operation authority. Every call crosses the existing local command authority,
policy, origin, and permission boundary with the exact declaring plugin,
record-type identity, operation, and actor fixed before record content is read
or changed.

Create and every mutation carry one host-bounded action id. Replay of the same
action and request returns the proven prior result; reuse with different intent
is a conflict. Replace is full replacement, not an implicit patch, and requires
the exact current positive revision. Tombstone also requires the exact current
revision. A conflict performs no partial write. A tombstoned record cannot be
replaced, is absent from ordinary active queries, and has no restore operation
in this decision.

Query reads either one exact identity or one deterministic keyset page for one
exact record type. Exact read may return the one schema-valid record value for
editing. A page contains at most fifty active rows and only their bounded
generic display projection; it never scans or returns another type merely
because its schema looks compatible. Responses are bounded and `no-store`.
Record values, selected text, ids, cursors, request digests, and content digests
stay out of URLs, logs, errors, status, traces, telemetry, and release evidence.

If database commit cannot be proven, the mutation result is `outcome_unknown`.
The caller refetches exact state or the action outcome before deciding what to
do; Core and the Shell do not automatically retry. Disablement, declaration
drift, or lifecycle loss prevents new reads and mutations through this typed
boundary without deleting canonical data or substituting another declaration.

### Explicit Non-Goals

This decision admits no:

- raw event, brane, relation, object, projection, SQL, or transaction writer in
  plugin runtime context;
- plugin-owned shared database, EAV table, arbitrary JSON document API, opaque
  `plugin_id + payload` dispatcher, or plugin-registered HTTP route;
- physical deletion, forensic erasure, restore, record merge, schema migration,
  cross-type result query, implicit join expansion, background worker, or network sync;
- semantic ranking, spatial layout, durable similarity relation, model or
  Agent context, automatic tool exposure, Memory observation, or data egress;
  or
- plugin-supplied frontend code, DOM, menu item, component URL, iframe, or
  executable renderer.

Those require their own concrete consumers and accepted authority boundaries.

## Alternatives Considered

- **Store authoritative records in plugin-private SQLite.** Rejected because
  other plugins would need private schema access and the records would not be
  shared brane truth.
- **Give runtime plugins a generic substrate writer.** Rejected because it
  exposes ambient mutation authority and lets plugin code choose events,
  relations, stores, or transaction scope.
- **Put the first consumer's fields in Core.** Rejected because domain schema,
  naming, and evolution belong to the independently released plugin.
- **Use a generic JSON document store.** Rejected because it loses declared
  semantic identity, schema stewardship, graph provenance, and bounded
  presentation selection.
- **Defer until two record plugins exist.** Rejected because the real consumer
  needs shared truth now, while the security invariant forbids the otherwise
  obvious raw-writer shortcut. The primitive is deliberately limited to one
  closed state machine.

## Consequences

An activated plugin can author a durable domain type without importing Core,
running plugin validation code inside Core, or receiving shared-store authority.
Stable identity, immutable revisions, exact bytes, lifecycle facts, and current
projection remain inspectable and reconstructable through host-owned
mechanisms. A CRM Contact is the first motivating example, not Core vocabulary
or a privileged implementation branch.

Plugins may now normalize application facts into several declared record types
and relationship records. Core still sees only type identities, schema-valid
UUID references, exact relation roles, and the closed record state machine.

The cost is a new closed manifest family, a generic record state machine and
projection, strict schema/version discipline, bounded duplicated display and
semantic text, and temporary unavailability when the exact declaration cannot
be proven. Spatial semantics, interactive presentation, Agent use, schema
migration, restoration, and stronger erasure remain separate work.
