# ADR-068: Artifact Identity And Materiality Contract Boundary

Date: 2026-06-29

## Status

Accepted

## Context

ADR-063 established that plugins compose through kernel-mediated contracts and
shared brane facts, not through feature ownership. ADR-064 defined current
plugin contract vocabulary. ADR-065 defined artifacts as materialized
content-bearing semantic branes and reserved embeddings as derived semantic
index projections. ADR-066 accepted `core.artifact` as the first artifact brane
type contract. ADR-067 accepted artifact versions as branes and content
references as relations to object targets.

The source-only `core.artifacts` manifest now declares these inert contracts:

```text
core.artifact
core.artifact.version
core.artifact.has_content_object
```

It still has no runtime entrypoints, capabilities, event types, projections,
streams, migrations, settings schema, object writes, HTTP routes, Web Shell
behavior, provider behavior, embeddings, semantic search, or artifact creation
commands.

The next risk is semantic drift before behavior exists. The user clarified that
artifacts are not merely future chat attachments or generated files. They are
the material side of branespace: files, attachments, images, documents,
messages when treated as durable material content, multimodal captures,
agentic engine job inputs, generated outputs, generated app outputs, and other
content-bearing things that should later be versioned, related, embedded, and
searched.

That breadth is necessary, but dangerous if left imprecise. If every future
object is forced into a single artifact feature owner, branespace will lose the
brane-space composition model. If artifacts absorb messages, memories, jobs,
runs, moves, apps, or agentic engine behavior, `core.artifacts` becomes a
platform silo. If embeddings attach to artifact identity without version and
content provenance, semantic search becomes unreplayable and provider-bound.

The project needs one more design boundary before adding durable artifact
records.

## Problem Statement

Artifacts must be broad enough to represent everything material in the
semantic space, but narrow enough not to own every feature that produces,
consumes, renders, remembers, or searches material content.

The boundary must distinguish:

```text
artifact identity       = stable material semantic object
artifact version        = durable content-state identity
content object          = exact byte/payload substrate
content reference       = relation from artifact/version to content object
contextual role         = relation/projection such as message, job output, memory source
embedding/search record = derived projection over versioned content
```

Without this distinction, the next implementation could accidentally choose
the wrong durable shape:

- messages might become artifacts by default and collapse conversation truth;
- job outputs might remain private run state and never become searchable
  material branes;
- memory might own artifact bytes instead of relating to artifact versions;
- generated app outputs might bypass artifact provenance;
- embeddings might be tied to current artifact identity instead of versioned
  content;
- artifact kinds might be encoded as premature brane type names;
- current-version behavior might appear as hidden mutable state.

## Options Considered

### Option A: Artifacts Own All Material Features

Treat `core.artifacts` as the feature owner for every material item: files,
messages, job outputs, memory content, generated app outputs, previews,
rendering, embeddings, and search.

This is rejected. It would make `core.artifacts` a platform silo and recreate
the feature-ownership model rejected by ADR-063.

### Option B: Artifacts Are Content Containers With Metadata

Treat an artifact as a content container with metadata fields for kind,
current object id, MIME type, source, embedding status, and feature-specific
roles.

This is rejected for the next boundary. It is too concrete and would hide
shared semantic edges inside plugin-owned metadata. Relations and projections
are the right substrate for cross-plugin meaning.

### Option C: Stable Material Identity With Contextual Roles

Treat `core.artifact` as stable material identity, `core.artifact.version` as
versioned content-state identity, and `core.artifact.has_content_object` as the
content-substrate relation. Messages, memories, jobs, runs, moves, generated
apps, tools, and shells relate to artifacts and versions through future
contracted relations or projections rather than being absorbed by the artifact
plugin.

This is the chosen option.

### Option D: Defer Identity Semantics Until Artifact Creation

Wait until implementing artifact creation commands and decide identity rules
inside that implementation.

This is rejected. Artifact identity is foundational enough that behavior should
not be the first place the semantics appear.

## Decision

Use Option C.

branespace adopts this identity and materiality rule:

> `core.artifact` is stable material semantic identity. A
> `core.artifact.version` is a durable content-state identity owned by that
> material artifact. `core.artifact.has_content_object` relates an artifact or
> version to exact content bytes or payload. Contextual roles and derived
> semantic indexes remain separate relations, projections, or capabilities.

This boundary has eight rules.

### 1. Artifact Identity Is Stable Material Identity

`core.artifact` answers:

```text
What material thing exists in the brane space?
```

It does not answer:

- which exact bytes are current;
- which version is current in a scope;
- how the content is rendered;
- whether the content is a message, job output, memory source, or generated
  app output;
- whether it has been extracted, chunked, embedded, searched, uploaded, or
  synced.

### 2. Artifact Versions Are Content-State Identity

`core.artifact.version` answers:

```text
Which durable content state of that material thing is this?
```

Versions are branes so they can be related to content objects, prior versions,
representations, jobs, runs, moves, memories, generated apps, embeddings, and
search results without private plugin calls.

ADR-068 does not choose the artifact-to-version relation name.

### 3. Content Objects Are Substrate

An object target answers:

```text
Which exact bytes or payload does this content address name?
```

Object existence is not artifact existence. The same object may be referenced
by multiple artifacts or versions. A future remote or missing object location
does not by itself define artifact semantics.

### 4. Content References Are Relations

`core.artifact.has_content_object` means:

```text
this artifact or version references this exact content object
```

It does not mean the object is current, renderable, embeddable, extracted,
chunked, indexed, verified beyond object-store integrity, uploaded, or synced.

### 5. Contextual Roles Stay Outside Artifact Identity

An artifact may later be related to many contexts:

- message body;
- conversation attachment;
- agentic job input;
- agentic job generated output;
- run or move input/output;
- tool result;
- memory source;
- generated app output;
- document, image, audio, video, or multimodal capture;
- physical-world capture or sensor record.

Those roles should be future relation, event, projection, or capability
contracts. They must not be encoded now as artifact brane subtypes or private
metadata fields.

### 6. Execution Branes Remain Execution Branes

Jobs, runs, moves, tools, agentic engines, and generated apps may consume or
produce artifacts, but they remain their own branes or plugin-owned concepts.

An agentic engine generated file, plan, report, image, trace excerpt, or
application output can become an artifact. The agentic engine itself, its run
state, and its control policy do not become artifact behavior.

### 7. Memory And Embeddings Are Derived Or Related, Not Artifact Truth

Memory systems may later relate to artifact versions, cite artifact content,
or index artifact-derived chunks. They must not own artifact bytes or make
embeddings canonical truth.

Embedding and semantic search projections should attach provenance to the
versioned content they derive from:

- artifact id;
- version id;
- content object or representation id;
- chunking or extraction method;
- embedding capability/provider identity;
- model identity and dimensions;
- provider class such as local hardware, local runtime, user-owned remote
  hardware, or cloud provider;
- index identity and privacy scope.

ADR-068 does not add any embedding or search contracts.

### 8. Currentness Is Deferred

Current version remains undefined.

Currentness may later be global, user-scoped, workspace-scoped,
conversation-scoped, run-scoped, app-scoped, memory-scoped, or shell-projection
scoped. No implementation should add hidden mutable current fields, settings,
or private pointers under this boundary.

## Non-Goals

ADR-068 does not add:

- manifest declarations;
- artifact creation behavior;
- artifact version creation behavior;
- artifact-to-version relation names;
- current-version relation, projection, field, or policy;
- artifact kind taxonomy;
- MIME handling;
- file names;
- upload or import behavior;
- object writes;
- object location behavior;
- content extraction;
- chunking;
- previews;
- rendering;
- embedding capability names;
- embedding generation;
- vector indexes;
- semantic search;
- memory behavior;
- chat behavior;
- agent runtime behavior;
- generated app behavior;
- provider routing;
- settings or secrets;
- migrations;
- HTTP routes;
- Web Shell behavior;
- background workers;
- cloud sync.

## Consequences

The next artifact behavior slice should not start by adding object writes or
HTTP upload. It should first choose the smallest remaining contract needed to
represent durable artifact facts, likely artifact creation and version
ownership semantics, through a separate ADR and plan.

The boundary keeps `core.artifacts` broad enough for all material branes while
preventing it from becoming the owner of chat, memory, agentic engines,
generated apps, model providers, embeddings, or search.

The tradeoff is continued deliberate slowness. branespace now has artifact
contract nouns but no artifact creation command. That is appropriate because
artifact identity will become a long-lived foundation for semantic search,
memory, agentic outputs, generated apps, and future shell projections.
