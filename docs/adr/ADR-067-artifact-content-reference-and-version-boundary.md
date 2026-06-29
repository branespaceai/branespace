# ADR-067: Artifact Content Reference And Version Boundary

Date: 2026-06-29

## Status

Proposed for review

## Context

ADR-065 defined artifacts as materialized content-bearing semantic branes whose
truth lives in durable branes, events, relations, content references,
provenance, and version facts. Object storage, previews, embeddings, vector
rows, summaries, and search results are substrates or projections, not
artifact truth.

ADR-066 accepted the first artifact contract name:

```text
core.artifact
```

The repository now has a source-only `core.artifacts` manifest that declares
only that brane type. It has no relation types, event types, projections,
streams, capabilities, migrations, settings schema, runtime entrypoints, or
behavior.

The next unresolved boundary is how artifact identity should later connect to
content bytes and how artifact versions should be represented.

The current substrate already has the necessary generic primitives:

- object ids are lowercase SHA-256 content addresses;
- the local object store stores and retrieves bytes by object id;
- relations can target objects as well as branes, events, jobs, runs, moves,
  plugins, capabilities, policies, and devices;
- relation creation is durably recorded through events;
- brane and relation source events are append-only.

Those primitives are intentionally generic. ADR-067 decides how artifact
contracts should use them later without adding implementation now.

## Problem Statement

Artifacts need durable content references and version semantics before
embeddings, semantic search, generated outputs, chat attachments, memory, or
agentic jobs can safely depend on them.

If content references are hidden inside artifact metadata, other plugins cannot
inspect or relate to them without private artifact-plugin knowledge. If object
store objects are treated as artifact truth, raw bytes become semantic
objects. If versions are only mutable fields on an artifact, provenance and
embedding replay become fragile. If versions are only events, they lack stable
identity for relations, representations, embeddings, and search results.

The project needs a boundary that preserves these distinctions:

```text
artifact brane       = semantic material object identity
artifact version     = durable version identity for artifact content state
content object       = byte/payload substrate addressed by SHA-256
content reference    = durable relation from artifact/version fact to object
current version      = future projection or scoped policy, not hidden mutation
```

## Options Considered

### Option A: Store Content Object Ids In Artifact Metadata

Add future artifact metadata that contains object ids directly.

This is rejected. Metadata fields would hide content references inside one
plugin-owned shape. Other plugins would need private artifact schema knowledge
to query content references, derive representations, verify provenance, or
build embeddings. It also weakens the brane-space rule that meaningful edges
should be relations.

### Option B: Treat Object Store Objects As Artifacts

Make each stored object equivalent to an artifact or artifact version.

This is rejected. The same bytes may belong to multiple artifacts, versions,
or representations with different provenance and meaning. Raw byte existence
does not answer what the material object is, where it came from, which job
produced it, which user owns it, or how it should be rendered or embedded.

### Option C: Content References As Relations, Versions As Artifact Branes

Represent content references as artifact-owned relation contracts between
artifact/version branes and object targets. Represent artifact versions as
first-class branes, not as mutable fields or events only.

This is the chosen option.

### Option D: Versions As Events Only

Represent each version as an event attached to the artifact brane.

This is rejected as the main model. Events are necessary durable facts, but
version identity must be directly targetable by relations, representations,
embedding provenance, search results, and later supersession rules. Events
alone are weaker for those use cases.

### Option E: Add Artifact Tables Now

Introduce artifact-specific SQLite tables for content references and versions.

This is rejected. The project is not ready for artifact persistence tables or
migrations. The generic brane/relation/event substrate is sufficient for the
next contract decision.

## Decision

Use Option C.

branespace adopts this boundary:

> Artifact content references are durable relations to object-store objects.
> Artifact versions are artifact-owned branes. Events record creation and
> relation facts, but versions have stable brane identity so other plugins can
> relate to, project, embed, supersede, and inspect them without private calls.

ADR-067 reserves these future contract names for review in a later
implementation plan:

```text
core.artifact.version
core.artifact.has_content_object
```

These names are not added to the manifest by ADR-067. They are the preferred
names if the follow-up plan adds the next source-only artifact declarations.

## Boundary Rules

### 1. Content References Are Relations

A future `core.artifact.has_content_object` relation should connect an
artifact or artifact version brane to an object target.

The expected participants are:

```text
role=artifact or version, target_type=brane, target_id=<artifact-or-version-brane-id>
role=content,             target_type=object, target_id=<sha256-object-id>
```

The relation target type `object` already exists in the kernel relation
participant vocabulary. ADR-067 does not change relation storage.

The relation means:

```text
this artifact/version fact references these exact bytes or payload
```

It does not mean:

- the object store owns artifact semantics;
- the object is the artifact;
- the object is current;
- the object is renderable;
- the object is embeddable;
- the object has been extracted, chunked, indexed, verified, or uploaded.

### 2. Versions Are Artifact Branes

A future `core.artifact.version` brane should represent a durable version
identity for an artifact's material content state.

A version brane may later relate to:

- its parent artifact;
- one or more content objects;
- prior or superseded versions;
- generated representations;
- jobs, runs, moves, tools, agentic engines, apps, conversations, or memories
  that consumed or produced it;
- embedding records or semantic index projections.

ADR-067 does not choose relation names for all of those edges. It only chooses
the version-as-brane model.

### 3. The Artifact Brane Remains The Stable Material Object

`core.artifact` remains the semantic material object identity. A version brane
is not a replacement for the artifact brane. It is a versioned content state
that can be related to the stable artifact identity.

The same artifact may have many versions. The same content object may be
referenced by multiple versions or artifacts.

### 4. Current Version Is Deferred

ADR-067 does not define a current-version field, mutable pointer, relation, or
projection.

Currentness is likely scope-sensitive. A user, workspace, app, memory system,
agentic run, generated app, or shell projection may need different views of
what is current. That belongs in a later scoped projection or policy ADR.

No implementation should add a hidden mutable "current" column or setting as
part of this boundary.

### 5. Events Record Facts But Do Not Replace Version Identity

Future artifact events may record artifact creation, version creation, content
reference creation, representation extraction, embedding lifecycle, or
semantic index lifecycle. Those events remain important durable facts.

However, events should not be the only identity for versions. Version branes
make relations, projections, embeddings, and search provenance simpler and
more consistent with the brane-space model.

### 6. No Content Validation Or MIME Semantics Yet

ADR-067 does not decide MIME type, media kind, file name, extension, encoding,
size policy, content verification beyond object-store integrity, extraction,
chunking, preview, rendering, or upload behavior.

Those concerns require separate design.

## Deferred Contract Names

ADR-067 does not choose names for:

- artifact-to-version relation;
- version supersession relation;
- derivation relation;
- representation brane type;
- representation content relation;
- job/run/move input relation;
- job/run/move output relation;
- agentic engine input/output relation;
- generated app relation;
- conversation attachment relation;
- memory relation;
- artifact created event;
- artifact version created event;
- artifact content reference created event;
- artifact creation capability;
- content import capability;
- upload capability;
- extraction capability;
- embedding capability;
- semantic search capability;
- artifact list/detail/preview projections;
- semantic index projections;
- current-version projection or policy.

Those names remain future ADR territory.

## Non-Goals

ADR-067 does not add:

- manifest declarations;
- `core.artifact.version` to `brane_types`;
- `core.artifact.has_content_object` to `relation_types`;
- artifact persistence services;
- artifact-specific tables;
- migrations;
- object store changes;
- object writes;
- file upload;
- MIME handling;
- file names;
- content extraction;
- chunking;
- previews;
- rendering;
- embeddings;
- vector indexes;
- semantic search;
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

The next implementation plan can remain source-only if accepted: add
`core.artifact.version` and `core.artifact.has_content_object` as inert
contract declarations in `plugins/core.artifacts/plugin.json`, plus guard
tests that prove no behavior is created.

The design keeps artifact truth in branes, relations, and events while letting
the object store remain a byte substrate. It also gives future embeddings and
semantic search a stable source identity: an artifact version brane related to
specific content objects.

The tradeoff is that artifact creation remains deferred. The project will have
names for content and version contracts before it has commands that create
them. That is intentional in Milestone 1: source contracts first, behavior
later.
