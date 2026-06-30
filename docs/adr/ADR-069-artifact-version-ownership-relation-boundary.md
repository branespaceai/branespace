# ADR-069: Artifact Version Ownership Relation Boundary

Date: 2026-06-30

## Status

Proposed

## Context

ADR-065 defined artifacts as materialized content-bearing semantic branes.
ADR-066 accepted `core.artifact` as the first artifact brane type. ADR-067
accepted artifact versions as branes and content references as relations to
object targets. ADR-068 accepted the identity boundary:

```text
artifact identity       = stable material semantic object
artifact version        = durable content-state identity
content object          = exact byte/payload substrate
content reference       = relation from artifact/version to content object
contextual role         = relation/projection such as message, job output, memory source
embedding/search record = derived projection over versioned content
```

The source-only `core.artifacts` manifest currently declares:

```text
brane type:    core.artifact
brane type:    core.artifact.version
relation type: core.artifact.has_content_object
```

Those declarations are inert. They do not create artifacts, versions,
relations, content objects, object writes, HTTP routes, Web Shell behavior,
embeddings, search, migrations, event types, projections, streams, settings,
or runtime providers.

One structural edge remains undefined before any artifact creation behavior can
be responsibly designed: how a stable artifact brane owns or contains its
version branes.

ADR-067 intentionally deferred this relation name. ADR-068 confirmed that a
version is not a replacement for the artifact brane. The graph still needs a
canonical relation that says:

```text
this stable artifact has this durable version identity
```

Without that edge, future artifact creation would be forced to choose a hidden
metadata field, a private convention, or an overly broad creation command.

## Problem Statement

Artifact versions need stable identity, but stable identity alone does not say
which artifact owns a version.

The system must distinguish:

```text
artifact -> version         ownership of a content-state identity
version  -> content object  reference to exact bytes or payload
artifact -> content object  possible direct content reference, not version ownership
```

If artifact-to-version ownership is hidden inside metadata, projections and
other plugins will need private artifact schema knowledge. If the ownership
edge is collapsed into `core.artifact.has_content_object`, the relation would
mean too many things. If current-version semantics are added now, the project
will prematurely choose a mutable or scope-sensitive behavior that ADR-067 and
ADR-068 explicitly deferred.

The project needs one narrow relation contract before any artifact behavior:

- enough to connect artifact and version branes;
- not enough to create artifacts;
- not enough to choose currentness;
- not enough to imply file upload, object writes, MIME, rendering, embedding,
  or search behavior.

## Options Considered

### Option A: Use Metadata On Version Branes

Store the parent artifact id as a future metadata field on each
`core.artifact.version` brane.

This is rejected. It would hide a graph edge inside artifact-specific shape and
make cross-plugin traversal depend on private metadata. A version-to-artifact
edge is a semantic relation and should be visible as such.

### Option B: Reuse `core.artifact.has_content_object`

Let `core.artifact.has_content_object` connect artifacts to versions and
versions to objects.

This is rejected. That relation already means content reference to exact bytes
or payload. Reusing it for ownership would blur artifact/version semantics and
weaken future provenance, embedding, and search projections.

### Option C: Add A Dedicated Artifact-Version Ownership Relation

Reserve a relation contract that connects one `core.artifact` brane to one
`core.artifact.version` brane.

Candidate name:

```text
core.artifact.has_version
```

This is the chosen option.

### Option D: Add Artifact Creation Events Instead

Define event types such as `core.artifact.created` and
`core.artifact.version.created`, and infer ownership from event payloads.

This is rejected for this step. Artifact-specific events may be useful later,
but ownership must be targetable as a relation so projections, memories,
agentic engines, generated apps, embeddings, and search can traverse it without
event-payload coupling.

### Option E: Add Current-Version Semantics Now

Define a relation such as `core.artifact.current_version`.

This is rejected. Currentness is scope-sensitive and remains deferred. A
version ownership edge is not a current-version selection.

## Decision

Use Option C.

branespace reserves this relation contract for a later source-only manifest
implementation:

```text
core.artifact.has_version
```

The relation means:

```text
this stable material artifact has this durable content-state version
```

Expected participants:

```text
role=artifact, target_type=brane, target_id=<core.artifact brane id>
role=version,  target_type=brane, target_id=<core.artifact.version brane id>
```

The relation does not mean:

- the version is current;
- the version supersedes another version;
- the version has content bytes;
- the artifact or version exists in object storage;
- the version is renderable, embeddable, extracted, indexed, uploaded, synced,
  or searchable;
- the artifact was created by a trusted authority;
- a user can mutate, upload, or delete artifact content.

## Boundary Rules

### 1. Ownership Is A Relation

Artifact-to-version ownership is graph truth. It should be represented as a
relation, not as a metadata field, private table convention, manifest
dependency, or projection-only inference.

### 2. Ownership Is Not Currentness

An artifact may have many versions. `core.artifact.has_version` only says that
a version belongs to the artifact. It does not select a current version.

Currentness remains future projection, relation, or policy territory and may
be scoped by user, workspace, conversation, app, run, memory, or shell view.

### 3. Ownership Is Not Content Reference

`core.artifact.has_version` and `core.artifact.has_content_object` are separate
relations:

```text
artifact --has_version--------> version
version  --has_content_object-> object
```

A future implementation may also permit direct artifact-to-object content
references, as ADR-067 allowed, but direct content references must not replace
version ownership.

### 4. Ownership Is Not Supersession

Version ordering, prior-version links, derivation, and supersession remain
future contract territory. `core.artifact.has_version` does not encode order.

### 5. Generic Events Remain Sufficient For This Boundary

The existing generic `kernel.brane.created` and `kernel.relation.created`
events are enough to record brane and relation creation when behavior later
exists. ADR-069 does not add artifact-specific event type contracts.

A future ADR may add artifact lifecycle events if there is a concrete need for
artifact-owned event shapes beyond the generic event ledger.

### 6. Source Declaration Remains Inert

Adding this relation type in a later implementation plan must remain a
source-only manifest declaration unless a separate ADR accepts behavior.

Declaring `core.artifact.has_version` must not create relations, commands,
routes, projections, jobs, object writes, migrations, providers, settings, or
permissions.

## Deferred Contract Names

ADR-069 does not choose names for:

- current-version relation, projection, or policy;
- version supersession;
- version derivation;
- representation branes;
- representation content relations;
- artifact creation events;
- artifact version creation events;
- artifact content reference events;
- artifact creation capability;
- artifact import or upload capability;
- extraction capability;
- embedding capability;
- semantic search capability;
- job/run/move input or output relations;
- agentic engine input or output relations;
- generated app output relation;
- conversation attachment relation;
- memory relation;
- artifact list/detail/preview projections;
- semantic index projections.

## Non-Goals

ADR-069 does not add:

- manifest declarations;
- code changes;
- artifact services;
- artifact creation behavior;
- artifact version creation behavior;
- relation creation behavior;
- current-version semantics;
- artifact-specific event types;
- artifact-specific tables;
- migrations;
- object store changes;
- object writes;
- upload or import behavior;
- MIME handling;
- file names;
- metadata schema;
- extraction;
- chunking;
- previews;
- rendering;
- embeddings;
- vector indexes;
- semantic search;
- model or embedding providers;
- provider routing;
- settings or secrets;
- HTTP routes;
- Web Shell behavior;
- chat behavior;
- memory behavior;
- agent runtime behavior;
- generated app behavior;
- background workers;
- cloud sync.

## Consequences

If accepted, the next implementation plan can remain source-only: add
`core.artifact.has_version` to `plugins/core.artifacts/plugin.json`
`relation_types` and update source catalog and architecture guards.

The resulting artifact source vocabulary would be:

```text
core.artifact
core.artifact.version
core.artifact.has_version
core.artifact.has_content_object
```

That vocabulary still would not create artifact behavior. It would only give
the graph the minimum inert contract shape required before a later artifact
creation boundary:

```text
artifact --has_version--------> version
version  --has_content_object-> object
```

The tradeoff is another small contract step before behavior. That is
deliberate: version ownership is a durable graph edge that should be named
before any command, upload, or persistence service is allowed to create it.
