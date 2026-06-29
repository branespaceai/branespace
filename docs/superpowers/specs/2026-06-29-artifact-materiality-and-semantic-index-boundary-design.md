# Artifact Materiality And Semantic Index Boundary Design

Date: 2026-06-29

## Status

Approved for implementation planning. ADR-065 is accepted as the artifact
materiality and semantic index boundary for this checkpoint.

## Target ADR

ADR-065: Artifact Materiality And Semantic Index Boundary

## Goal

Define what artifacts mean in branespace before adding `core.artifacts` or any
artifact behavior.

The design answers one question:

```text
How can artifacts become the material content layer of the brane space while
keeping object storage, embeddings, model providers, and semantic search
replaceable?
```

The answer is:

```text
artifact truth = durable material brane facts
embeddings     = derived model-agnostic semantic index projections
```

## Current State

The current codebase already has some supporting substrate:

- branes and relations exist as durable primitives;
- the local object store stores bytes by SHA-256 content address;
- status checks include object-store configuration;
- plugin manifest source discovery is inert;
- declared contract catalogs list brane, relation, event, projection, stream,
  settings schema, and capability declarations as data;
- active capability providers are separate from source declarations.

The current codebase does not have:

- `plugins/core.artifacts`;
- artifact brane contracts;
- artifact persistence;
- artifact versions;
- artifact metadata schemas;
- MIME handling;
- upload behavior;
- content extraction;
- chunking;
- embeddings;
- vector indexes;
- semantic search;
- embedding provider plugins.

## Design Recommendation

Use ADR-065 to define the semantic boundary first.

Do not add `core.artifacts` yet. Do not add manifest declarations yet. Do not
add embedding or search behavior. The design should prepare a later source-only
artifact contract slice by making the vocabulary precise.

The core distinction is:

| Concept | Role | Truth? |
| --- | --- | --- |
| artifact brane | semantic identity for material content | yes |
| artifact event | durable fact about artifact lifecycle/content | yes |
| artifact relation | durable semantic edge to sources, versions, owners, contexts | yes |
| object store object | content-addressed bytes/payload | substrate |
| extracted text/preview | derived representation | projection |
| embedding | derived vector representation | projection |
| vector index | search index over embeddings | projection/index |
| semantic search result | query answer over derived indexes | projection |

## Artifact Definition

An artifact is a materialized content-bearing semantic object in the brane
space.

Examples include:

- local files;
- attachments;
- documents;
- images;
- audio and video;
- generated model outputs;
- agentic engine job inputs and generated outputs;
- generated apps or app outputs;
- tool results;
- message bodies when represented as durable material content;
- screenshots;
- physical-world captures;
- multimodal records.

Artifacts are not limited to files. A message can be a conversation event, but
the durable content of a message may also be treated as artifact-like material
when it needs versioning, embedding, rendering, provenance, or relations beyond
transcript display.

Agentic jobs, runs, and moves may consume artifacts as material inputs and
produce artifacts as material outputs. The artifact should not absorb the
execution semantics of the job. The job/run/move remains the execution brane;
the artifact remains the material input or generated result.

## Object Store Boundary

The object store is byte/payload substrate. It answers questions such as:

```text
Do these exact bytes exist locally?
What is their content address?
How large are they?
Can I retrieve the exact bytes by object id?
```

The artifact layer answers different questions:

```text
What material object is this?
Where did it come from?
Which branes does it relate to?
Which version is current in this scope?
Which job, run, move, or tool consumed or produced it?
Which objects or representations belong to it?
What can be embedded, rendered, verified, or searched?
```

The two layers should meet through content references, not through ownership.
The object store must not know artifact semantics. The artifact plugin must not
make raw object existence equivalent to artifact existence.

## Embedding Boundary

Artifacts should be designed so their content can later be embedded, but ADR-065
does not add embeddings.

Future embedding flow should look like:

```text
artifact/version facts
-> extract or choose representation
-> chunk under recorded method
-> request embedding capability through policy/routing
-> store embedding projection/index rows with provenance
-> semantic search queries derived indexes
```

Embedding data must be replaceable because any of these can change:

- source content;
- artifact version;
- extraction method;
- chunking method;
- embedding model;
- provider;
- vector dimensions;
- index implementation;
- privacy scope.

Embedding rows therefore cannot be canonical artifact truth.

## Provider-Agnostic Model Boundary

Embedding generation is a model capability, but not one tied to a single model
vendor or deployment style.

Future providers may include:

- open-source models running directly on the user's hardware;
- local runtimes such as local model servers;
- user-owned remote hardware;
- cloud APIs;
- first-party plugins;
- third-party plugins.

This implies:

- artifact contracts must not hard-code OpenAI, Ollama, local-only, or cloud
  assumptions;
- embedding provider selection must be policy/routing data, not private
  artifact plugin state;
- embedding generation should be represented as a capability contract in a
  later ADR;
- local-first means local by default where possible, but not local-only;
- provider choice should preserve user control and inspectable provenance.

ADR-065 does not choose between future names such as `model.embed`,
`embedding.generate`, or another capability. That decision belongs to a later
model/embedding capability ADR.

## Semantic Search Boundary

Semantic search should be a query layer over derived indexes, not a source of
truth.

Future search results should be explainable:

- matched artifact id or version id;
- matched representation or chunk;
- embedding model/provider;
- index identity;
- score or ranking method;
- provenance back to durable artifact facts.

Search should not depend on private plugin tables that other plugins can only
access by direct call. It should be a branespace projection/query surface over
durable facts and derived indexes.

## Candidate Future Contract Families

ADR-065 does not add these declarations. It only frames likely candidates for a
later source-only `core.artifacts` ADR.

Possible brane type contracts:

- material artifact;
- artifact representation;
- artifact version.

Possible relation type contracts:

- artifact derives from another brane or artifact;
- artifact version supersedes another version;
- artifact has content object;
- artifact has extracted representation;
- artifact belongs to a conversation, run, move, app, memory, or workspace.
- artifact is input to or output from a job, run, move, agentic engine, or tool.

Possible event type contracts:

- artifact created;
- artifact version created;
- artifact representation extracted;
- artifact embedding scheduled;
- artifact embedding completed;
- artifact embedding invalidated.

Possible projection contracts:

- artifact list;
- artifact detail;
- artifact preview;
- artifact semantic index status;
- artifact search result.

Possible capability contracts:

- artifact creation;
- representation extraction;
- embedding generation;
- semantic search.

Exact lowercase dotted names are intentionally deferred.

## Design Options

### Option A: Source-Only Artifact Manifest Next

After ADR-065 acceptance, add `plugins/core.artifacts/plugin.json` with a tiny
set of inert declarations and guard tests.

This is likely the right implementation follow-up, but only after the ADR text
is accepted. The risk is choosing contract names too early.

### Option B: Artifact Vocabulary ADR Only

Accept ADR-065 and defer any source manifest until one more design pass chooses
specific artifact contract names.

This is the safest next step if the artifact vocabulary still feels too broad.
It costs time but avoids premature names.

### Option C: Embedding Capability ADR Next

Proceed from artifact materiality directly into model-agnostic embedding
capability design.

This is important but not recommended immediately. Embedding capability design
depends on provider routing and source artifact/version semantics. It should
follow, not precede, the artifact source boundary.

## Recommended Next Step After Approval

If ADR-065 is accepted as written, the next best implementation step is not
embeddings. It is a source-only `core.artifacts` entry plan that either:

1. adds an inert `core.artifacts` manifest with no runtime entrypoints and only
   the smallest accepted declarations; or
2. deliberately adds no manifest yet and writes a tighter contract-name ADR if
   the names are not ready.

The implementation must stay catalog-only and prove:

- no runtime entrypoint;
- no active providers;
- no migrations;
- no object writes;
- no artifact persistence;
- no embeddings;
- no vector index;
- no semantic search;
- no HTTP routes;
- no Web Shell UX;
- no provider routing;
- no settings or secrets.

## Non-Goals

This design does not add:

- code changes;
- `core.artifacts`;
- manifest declarations;
- artifact brane schema;
- artifact event schema;
- artifact relations;
- artifact persistence;
- artifact versions;
- object-store changes;
- MIME or media handling;
- file upload;
- content extraction;
- chunking;
- embeddings;
- vector search;
- semantic search;
- embedding providers;
- model providers;
- provider routing;
- settings;
- secrets;
- migrations;
- HTTP;
- Web Shell behavior;
- chat integration;
- memory integration;
- agent behavior;
- generated app behavior;
- background workers;
- cloud sync.

## Review Checklist

Before approving ADR-065, verify:

1. Artifact is broad enough to cover files, attachments, messages-as-content,
   generated outputs, agentic job inputs and outputs, app outputs, media, and
   future captures.
2. Object store remains byte/payload substrate, not artifact truth.
3. Embeddings and vector indexes remain derived projections.
4. Provider-agnostic means local open-source hardware, local runtimes,
   user-owned remote hardware, cloud providers, first-party plugins, and
   third-party plugins.
5. No provider, embedding, vector, search, artifact persistence, or runtime
   behavior is added.
6. The next implementation can remain source-only and small.
