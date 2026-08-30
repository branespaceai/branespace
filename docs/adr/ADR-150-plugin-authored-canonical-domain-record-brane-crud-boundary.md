# ADR-150: Plugin-Authored Canonical Domain-Record Brane CRUD Boundary

Date: 2026-08-29

## Status

Accepted

Accepted on 2026-08-29 after the owner required an independently released
plugin to contribute a durable application record that other Branespace
projections can discover, without teaching Core that plugin's domain model or
letting plugin code write shared storage.

Amended in place on 2026-08-30 after the first disposable application-view
rehearsal proved that an optional selected field could be validly absent from a
record while the display projector treated that absence as an invalid record.
The amendment makes optional-selection omission explicit without changing the
schema, authority, or record state machine.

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

No plugin runtime handler performs or owns a record mutation. Schema validation
is host execution of inert activated data, not execution of plugin code.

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
```

`record_type_id` and `record_schema_id` are versioned lowercase dotted
identities. The brane, relation, and event identities are lowercase dotted
names also declared by the same manifest in their existing general families.
The stable and version brane types differ; relation and event roles are
unambiguous; and one activated identity has one declaring plugin and one exact
normalized declaration digest. Across active declarations, no stable or
version brane type, lifecycle event type, or relation type may be reused by a
different `record_type_id` or in a different role.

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
digest. It creates no record, table, route, provider, handler, permission, or
UI. Changing any identity, schema meaning, selector, or lifecycle rule requires
a new `record_type_id`; a plugin release cannot reinterpret an existing
identity by changing its digest.

This is the first admitted specialized family under ADR-064. It is not a
generic `extension_contracts` field and cannot carry callables, SQL, URLs,
component bytes, arbitrary operation names, or private dispatch payloads.

### Canonical Record Graph

One active record has this generic shape:

```text
stable plugin-authored brane
  -> declared has-version relation
immutable plugin-authored version brane
  -> declared version-content relation
content-addressed canonical JSON object
```

The has-version relation always uses `record` at position one and `version` at
position two. The version-content relation always uses `version` at position
one and `content` at position two. A declaration selects only their relation
types; it cannot redefine participant roles, positions, or target kinds.

The content object is the canonical encoding of an envelope containing the
exact `record_schema_id` and schema-valid record value. It is at most 64 KiB of
canonical bytes.
Record identity and revision are host-owned and are not accepted from the
record body. Display selection is at most 4 KiB of UTF-8 in aggregate;
semantic selection is at most 2 KiB in aggregate. Selected strings are NFC,
printable, and assembled in declared order without field-name heuristics.

Create stores one content object, creates the stable brane and revision-one
version brane, creates both declared relations, and appends the declared
created fact. Replace stores a new content object, creates one new immutable
version brane and both applicable declared relations, and appends the declared
replaced fact. Tombstone appends the declared tombstoned fact and changes only
the current lifecycle projection. Existing branes, versions, relations,
objects, and append-only facts remain.

The host supplies event source, actor, record and version identities, positive
revision, declaration digest, content-object identity, causality, and time.
Plugin or caller input cannot choose another declaration, event type, source,
actor, relation role, object identity, revision, or owner. Lifecycle event
payloads contain bounded identity and revision metadata only, never record,
display, or semantic text.

The object write is content-addressed and inspectable before the database
transaction. One database transaction appends the lifecycle and substrate
facts, creates the graph rows, records idempotency outcome, advances the
domain-record corpus revision, and updates the current projection. An unused
content object after a failed database transaction is an unreferenced local
object, not a fabricated record.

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
objects, graph edges, schemas, revisions, or digests make that record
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
  cross-type query, background worker, or network sync;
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

The cost is a new closed manifest family, a generic record state machine and
projection, strict schema/version discipline, bounded duplicated display and
semantic text, and temporary unavailability when the exact declaration cannot
be proven. Spatial semantics, interactive presentation, Agent use, schema
migration, restoration, and stronger erasure remain separate work.
