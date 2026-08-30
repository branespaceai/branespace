# ADR-065: Artifact Identity, Materiality, Versions, And Content Relations

Date: 2026-06-29

## Status

Accepted

Amended by ADR-144 on 2026-08-26 to admit one bounded Agent-authored output
publication path into this existing artifact/version/content graph. Exact
bytes and graph relations remain canonical; provider results and Shell state
do not become artifact truth.

Amended by ADR-132 on 2026-08-21 to admit one bounded trusted-local import
operation that creates the existing stable artifact, version, and exact-content
relations using generic brane and relation events. Filename/media-type
operation metadata remains non-canonical, and Agent attachment remains a
separate profile contract.

## Context

Artifacts are the material side of the brane space, not merely files attached
to chat. They may represent documents, images, audio, video, message content,
generated outputs, tool results, agent inputs and outputs, generated
applications, or future multimodal and physical-world captures.

Semantic identity, version identity, exact bytes, contextual role, and derived
search data must remain separate:

```text
artifact identity       = stable material semantic object
artifact version        = durable content-state identity
content object          = exact byte or payload substrate
content reference       = semantic relation to that substrate
contextual role         = relation or projection owned by another contract
embedding/search record = derived projection over versioned content
```

Collapsing these layers would make object storage semantic truth, hide graph
edges in plugin metadata, silently overwrite provenance, or make artifacts the
feature owner of conversations, memory, agents, tools, and applications.

## Decision

An artifact is a persistent, materialized, content-bearing semantic object in
the brane space. Artifact truth is expressed through durable branes, events,
relations, provenance, and content references. Bytes, payloads, previews,
embeddings, vector rows, summaries, and search results are substrate or
derived views, not artifact identity.

### Stable Artifact Identity

`core.artifact` is the brane type for the stable material thing. It answers:

```text
What material semantic object exists?
```

It does not identify current bytes, rendering, file kind, MIME type, extraction
state, embedding status, provider, or contextual role.

Artifact kinds are not prematurely split into kernel subtypes. A conversation
message, memory, job, run, move, tool, agent, or generated app remains its own
brane or plugin-owned concept. Its material content may be represented by or
related to an artifact without transferring feature ownership to
`core.artifacts`.

### Durable Version Identity

`core.artifact.version` is a brane type for one durable content state of an
artifact. Version branes provide stable targets for provenance, content
references, representations, execution inputs and outputs, memory citations,
embeddings, and search results.

`core.artifact.has_version` means:

```text
this stable artifact owns this durable content-state version
```

The relation is graph truth, not a private metadata field. It does not select a
current version, establish order, supersession, derivation, trust, or
renderability. One artifact may own many versions.

Currentness remains undefined because it may be scoped by user, workspace,
conversation, run, application, memory, or shell projection. No hidden mutable
current-version field, setting, or private pointer is authorized by this ADR.

### Exact Content Objects

An object target identifies exact bytes or payload through the object
substrate's lowercase SHA-256 content address. Object existence is not
artifact existence. The same object may be referenced by multiple artifacts,
versions, or representations with different meaning and provenance.

`core.artifact.has_content_object` means:

```text
this artifact or version references this exact content object
```

The material participant is an artifact or version brane and the content
participant is an `object` relation target. The relation does not mean that
the object is current, renderable, extracted, embeddable, indexed, uploaded,
available at every location, or independently trusted.

The canonical versioned shape is:

```text
artifact --core.artifact.has_version----------> version
version  --core.artifact.has_content_object---> object
```

A direct artifact-to-object reference is also semantically valid where no
version-specific claim is intended; it never substitutes for version
ownership when a version exists.

### Events And Contextual Roles

Artifact and relation creation use the generic durable brane and relation
facts unless a future accepted contract proves a need for artifact-specific
events. This ADR declares no artifact event types.

Contextual roles remain separate contracts. Examples include conversation
attachment, message body, memory source, job/run/move input or output, tool
result, generated application output, and physical capture. Those roles must
be represented by explicit relations, events, projections, or capabilities,
not artifact subtype strings or private metadata conventions.

### Semantic Indexes

Embeddings, chunks, vector indexes, summaries, previews, and semantic-search
results are derived projections. They must be replayable or replaceable from
durable artifact, version, content, and provenance facts.

A future semantic index record must identify enough source and production
context to explain its result, including the artifact/version and content or
representation, chunking or extraction method, provider and model identity,
index identity, and applicable privacy scope.

Embedding generation is provider-agnostic capability work. The artifact
contract does not choose a cloud provider, local runtime, model family,
hardware location, or routing policy. Vector storage is not canonical truth.

## Source Contract Steward

The inert source plugin is:

```text
ai.branespace.core.artifacts
```

Its source manifest declares exactly:

```text
brane types:
  core.artifact
  core.artifact.version

relation types:
  core.artifact.has_version
  core.artifact.has_content_object
```

The plugin has no runtime entrypoints, provided or required capabilities,
event types, projections, streams, migrations, or settings. These declarations
are source vocabulary under ADR-064. They do not create artifact behavior,
storage, commands, relations, object writes, uploads, rendering, embeddings,
search, HTTP routes, or UI.

The `core.` names identify first-party semantic stewardship; they do not make
artifacts a concrete kernel feature or grant the steward exclusive control.

## Deferred Behavior

This ADR does not define artifact creation or version-creation commands,
artifact-specific tables, MIME or filename metadata, upload/import, object
location policy, extraction, chunking, previews, rendering, version ordering,
supersession, derivation, deletion, embedding contracts, vector indexes,
semantic search, memory behavior, conversation behavior, agent behavior,
provider routing, settings, secrets, HTTP mutation, or shell UI.

Those behaviors must build on the four accepted identities above and remain in
plugins, projections, adapters, capabilities, and application services rather
than expanding the abstract kernel.

## Consequences

Artifacts have one stable material identity, targetable version identities,
and explicit graph relations to exact content substrate. Other plugins can
consume or produce material content without private imports or surrendering
their own semantics. Derived indexes remain replaceable, and no mutable
currentness or feature silo is hidden in the artifact boundary.
