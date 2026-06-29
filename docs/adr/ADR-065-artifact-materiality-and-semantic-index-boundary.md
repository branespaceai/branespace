# ADR-065: Artifact Materiality And Semantic Index Boundary

Date: 2026-06-29

## Status

Proposed for review

## Context

ADR-063 established that plugins compose through the brane-space membrane
rather than feature ownership. ADR-064 defined the vocabulary boundary for
plugin contract declarations. The next candidate core plugin boundary is
`core.artifacts`.

Artifacts are more foundational than ordinary "attachments." In branespace, an
artifact should mean materialized content in the semantic space: files,
attachments, images, documents, generated outputs, message bodies when treated
as durable content, model outputs, agentic engine job inputs and generated
outputs, app outputs, multimodal captures, and future physical-world records.
Artifacts are the material side of the brane graph.

The blueprint already points in this direction:

- a brane may have embeddings;
- files and generated artifacts are branes;
- large binary artifacts should not live in SQLite;
- the object store is content-addressed byte storage;
- embeddings and vector indexes are derived projections, never truth;
- model/provider/runtime selection must remain separate and plugin-oriented.

The current codebase has a local content-addressed object store abstraction. It
does not have artifact contracts, artifact branes, artifact persistence, object
metadata beyond object id and size, embedding generation, vector indexes,
semantic search, model providers, chunkers, or artifact rendering.

This ADR defines the semantic boundary before adding `core.artifacts` or any
embedding behavior.

## Problem Statement

If artifacts are treated as "files attached to chat," the architecture will
collapse into a chat-centered product. If artifacts are treated as raw object
store entries, the architecture will lose semantics, provenance, relations,
versions, and searchability. If embeddings are treated as artifact truth, the
system will become model- and index-dependent in a way that is hard to replay,
replace, or audit.

The project needs a boundary that keeps these concepts separate:

```text
artifact truth     = durable branes/events/relations/content references
object storage     = byte or payload substrate
embedding records  = derived semantic projections over artifact content
semantic search    = query over derived indexes
embedding models   = model-agnostic capability providers
```

This boundary must keep room for all provider classes:

- local open-source models running on the user's own hardware;
- local model servers or runtimes;
- user-owned remote devices;
- cloud model providers;
- future first-party or third-party provider plugins.

No artifact contract may assume OpenAI, Ollama, a vector database, a cloud
provider, local-only execution, or one embedding model family.

## Options Considered

### Option A: File Attachment Boundary

Define artifacts as file attachments or object-store records.

This is rejected. It is too narrow. Messages, generated outputs, images,
documents, agentic job inputs and outputs, app outputs, physical-world
captures, and other materialized content should all fit the artifact
vocabulary. Object storage is necessary, but it is not semantic truth.

### Option B: Artifact Plus Embedding Implementation

Add artifact contracts and immediately design embedding generation, chunking,
vector indexes, and semantic search.

This is rejected for this step. Embeddings are central, but implementing or
fully specifying them now would pull in provider routing, model capability
contracts, chunking policy, vector storage, privacy, permissions, migrations,
and query surfaces before the artifact boundary itself is stable.

### Option C: Artifact Materiality Boundary With Semantic Index Reserved

Define artifacts as materialized content-bearing branes and reserve embeddings
as derived semantic index projections. Keep provider-agnostic embedding
generation explicit, but do not add implementation or manifest declarations.

This is the chosen option.

### Option D: Embedding-First Semantic Space Boundary

Start with the embeddings abstraction and defer artifact semantics.

This is rejected. Embeddings need durable source identity, versioning,
provenance, privacy scope, and content references. Those belong to artifact
truth first.

## Decision

Use Option C.

branespace adopts this artifact boundary:

> An artifact is a materialized content-bearing semantic object in the brane
> space. Artifact truth is durable facts and relations. Bytes, payloads,
> previews, embeddings, vector rows, summaries, and search results are
> substrates or projections, not the artifact truth itself.

This boundary has six rules.

### 1. Artifacts Are Materialized Semantic Branes

An artifact may represent:

- a file;
- an image;
- an audio or video asset;
- a document;
- an attachment;
- a message body promoted or represented as durable material content;
- a generated model output;
- an agentic engine job input or generated output;
- a generated app or app output;
- a tool result;
- a physical-world capture or sensor record;
- a future multimodal object.

This list is illustrative, not closed. The important property is materialized
content with identity, provenance, relations, lifecycle, and semantic
addressability.

Agentic jobs, runs, and moves may consume artifacts as inputs and produce
artifacts as outputs. The artifact is the material input or output; the job,
run, or move remains the execution/control brane. Artifact contracts must keep
that distinction clear.

### 2. Artifact Truth Is Not Object Storage

The object store holds bytes or payloads by content address. It does not define
the semantic meaning of the artifact.

An artifact may reference one or more objects, but the artifact's truth lives
in branes, events, relations, content references, provenance, and version
facts. The same object bytes may be referenced by multiple artifact branes or
versions. A single artifact may also have multiple representations or derived
objects over time.

### 3. Artifact Versions Are Durable Facts

Artifacts should be designed with versioning in mind. A generated image,
edited document, transformed attachment, or extracted text representation may
produce new artifact versions rather than silently rewriting prior truth.

ADR-065 does not define the version schema. It reserves the rule that versions
should be durable and inspectable when artifact behavior is later implemented.

### 4. Embeddings Are Derived Semantic Index Projections

Artifacts should be embedding-addressable by design, but embeddings are not
artifact truth.

A future embedding record should carry enough provenance to be replayed,
invalidated, compared, or replaced:

- source artifact id or version id;
- source content digest or object id;
- chunk identity and chunking method;
- embedding capability/provider identity;
- model identity and dimensions;
- model/runtime/provider class where relevant;
- creation time;
- privacy or scope metadata;
- index identity when stored in a vector index.

The exact schema is out of scope for ADR-065. The rule is that embeddings and
vector indexes are derived projections over durable artifact facts.

### 5. Embedding Providers Are Model-Agnostic Capability Providers

Embedding generation must be provider-agnostic, like model inference.

Future embedding providers may be:

- local open-source models running directly on the user's hardware;
- local model runtimes or servers;
- user-owned remote hardware;
- cloud providers;
- first-party plugins;
- third-party plugins.

The artifact plugin must not hard-code provider selection, model identity, or
embedding runtime. A future embedding capability, whether named `model.embed`,
`embedding.generate`, or something else accepted later, must be routed through
capability and policy boundaries.

Provider choice is a branespace policy/routing concern, not private artifact
state.

### 6. Semantic Search Is A Query Over Derived Indexes

Semantic search should query indexes derived from artifact facts. It must not
scrape private plugin state or treat vector rows as canonical truth.

Search results should eventually be explainable by provenance: which artifact
or version matched, which representation or chunk was embedded, which provider
and model produced the embedding, and which index answered the query.

ADR-065 does not implement semantic search.

## Candidate Contract Vocabulary

ADR-065 does not add manifest declarations yet. It reserves possible future
contract names for later review:

- brane type candidates such as `core.artifact`;
- relation candidates such as artifact versioning, derivation, reference, or
  representation relations, including relations that mark artifacts as inputs
  to or outputs from jobs, runs, and moves;
- event candidates for artifact creation, version creation, representation
  extraction, and semantic indexing lifecycle;
- projection candidates for artifact lists, artifact previews, and semantic
  index status;
- capability candidates for artifact creation, representation extraction,
  embedding generation, and semantic search.

These names are illustrative. A later implementation ADR must choose exact
lowercase dotted identifiers and prove they fit ADR-064.

## Non-Goals

ADR-065 does not add:

- a `core.artifacts` manifest;
- manifest schema fields;
- artifact brane types;
- artifact event or relation types;
- artifact persistence;
- artifact version schema;
- object store changes;
- MIME handling;
- file uploads;
- content extraction;
- chunking;
- embedding generation;
- embedding records;
- vector indexes;
- semantic search;
- embedding provider plugins;
- model provider plugins;
- provider routing expansion;
- settings or secrets;
- migrations;
- HTTP routes;
- Web Shell UX;
- artifact rendering;
- chat attachments;
- memory;
- agents;
- generated app behavior;
- background workers;
- cloud sync.

## Consequences

This ADR makes `core.artifacts` safer to design next. It prevents artifacts
from becoming chat attachments, raw object-store entries, or embedding rows.

The immediate next step should be a companion design spec. If accepted, a later
plan may add the smallest source-only artifact manifest declaration and guard
tests. That implementation should still avoid artifact persistence, embeddings,
search, runtime entrypoints, HTTP, Web Shell behavior, migrations, and provider
routing unless separate ADRs accept those boundaries.

The main tradeoff is that semantic search remains deferred even though it is a
central product capability. That deferral is intentional: semantic search will
be stronger if it is built over clear artifact truth, provider-agnostic
embedding capabilities, and replaceable derived indexes.
