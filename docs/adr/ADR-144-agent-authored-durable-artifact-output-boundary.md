# ADR-144: Agent-Authored Durable Artifact Output Boundary

Date: 2026-08-26

## Status

Accepted

Accepted on 2026-08-26 after the owner required an ordinary durable Agentic
conversation to create, retain, open, download, and reuse real files rather
than returning instructions for the human to manufacture them.

Amends: ADR-065, ADR-116, ADR-132, ADR-134, ADR-138, ADR-143

Builds on ADR-088, ADR-095, ADR-103, ADR-105, ADR-127, and ADR-136.

Amended by ADR-145 on 2026-08-26. Generated artifacts are now bounded default
next-turn context under a new persistent context-egress scope, with exact
per-turn **Don't use** exclusions instead of positive reuse confirmation.

Amended by ADR-147 on 2026-08-27 to admit bounded regular files from a
Core-owned sequential-turn output workspace as a second artifact-draft source.
The unchanged publication service remains the sole owner of durable artifact
bytes, graph identities, relations, and atomic turn settlement.

Amended by ADR-148 on 2026-08-29 to admit one validated Run-scoped native-image
response as another artifact-draft source. The initial immutable
`image.generate.v1` source remains bounded to 786,432 bytes; current
`image.generate.v2` admits one chunked image of at most 8,388,608 bytes. Image
bytes become durable only through the unchanged Core-owned bounded all-or-none
publication transaction after successful Run settlement. This specialized
source does not widen the generic provider-authored draft limits below or any
computer/workspace output limit.

## Context

Branespace already imports exact local bytes as artifacts and lets a contextual
model consume explicitly selected current-turn artifact versions. Ordinary
durable conversations nevertheless use text-only Agent Run results. When asked
to create a PDF, the selected Agent provider can therefore only return HTML or
instructions telling the user to save and print it.

The trusted-host sequential profile is not the default solution. It grants a
finite but critical computer delegation, requires trusted approval, is
synchronous and non-resumable, and explicitly excludes artifact
materialization. Making every document request a host-computer Run would widen
authority and introduce approval friction even when the Agent can author the
exact bytes without a computer effect.

The architecture admission gate is met:

- the product Shell and durable session worker are concrete consumers, and the
  reported PDF request is a real failed product flow;
- provider output, persistence, canonical artifact truth, conversation
  provenance, and later model use are long-lived cross-boundary choices;
- text instructions, trusted-host computer publication, browser-owned files,
  and a bounded Agent-authored result have materially different authority and
  recovery semantics;
- no existing ADR admits generated output materialization, so this is not an
  honest clarification of ADR-132 or ADR-136;
- the choice is independent of PDF, one model provider, and one HTTP route;
  and
- the Agent plugin, Core artifact/session services, object store, durable graph,
  and Shell presentation owners are known.

## Decision

Branespace admits one **Agent-authored durable artifact output** family for
ordinary, single-Move, conversation-history sessions. It has two exact
profiles:

```text
agent.run.single_move.conversation_artifacts.model_only.v1
agent.run.single_move.conversation_artifacts.contextual.v1
```

The contextual variant retains ADR-136's exact current-turn attachment input.
Both variants retain ADR-138's bounded earlier completed-text selection and one
bound model attempt. Ordinary durable sessions select this family by default:
the contextual variant when the current turn has attachments and the
model-only variant otherwise. The older history profiles remain explicit
compatibility profiles and acquire no artifact-output meaning.

### Agent-Owned Authorship, Core-Owned Publication

The exact bound Agent provider owns the private authoring protocol, content
planning, format-specific byte construction, display-name proposal, media-type
proposal, and user-facing summary. These are pure operation-local
computations. A plugin may construct a PDF, UTF-8 source file, or another
supported format without gaining object-store, database, event, relation,
filesystem, computer, or generic capability access.

The new provider result is a closed value:

```text
agent.run.artifact_provider_result.v1
  schema_version = 1
  output          = one or more non-empty text blocks
  artifacts       = zero to four exact artifact drafts

artifact draft
  display_name    = bounded local display name
  media_type      = bounded parameter-free media type
  content_base64  = canonical padded RFC 4648 exact bytes
```

Each base64 field is at most 1,048,576 ASCII characters, each decoded artifact
is at most 786,432 bytes, and aggregate decoded artifact content is at most
2 MiB. These generic limits remain exact even when ADR-148's distinct native-
image v2 source contributes its one independently validated image. Empty
artifact bytes are valid. The public in-memory response is
`agent.run.artifact_response.v1` and adds the exact Job, Run, and Move
identities without changing any artifact draft. No provider field may name an
artifact id, object id, relation, path, authority, destination, or lifecycle
identity.

Core validates the complete result and decodes all drafts before accepting
Agent Run success. Invalid base64, duplicate or unsafe names, unsupported
metadata, a bound violation, a malformed text result, or a profile mismatch
invalidates the provider result. Core does not salvage text, publish a prefix,
reinterpret a code block, or retry.

For a successfully settled durable turn, Core performs this order:

```text
validate and decode every draft
-> publish each exact byte sequence to local content-addressed storage
-> in one database transaction:
     create one core.artifact and one core.artifact.version per draft
     create the existing artifact/version/content relations
     relate the turn to each generated version in result order
     create the generated message and Agent Run provenance
     append the completed-turn event with bounded artifact metadata
     close the turn projection
```

The new grouping relation is:

```text
core.conversation.turn.generated_artifact_version
  turn     -> core.conversation.turn brane
  artifact -> core.artifact brane
  version  -> core.artifact.version brane
```

Its presence means that the exact version was published from the validated
result of that turn's exact completed Agent Run. It does not claim semantic
truth, format safety, authorship by the leaf model, later contextual use, or
authority.

The completed-turn event retains only ordered artifact/version/content
identities, byte count, display name, and media type. It contains no bytes,
provider payload, prompt, path, secret, or browser URL. The generic artifact
graph remains canonical byte truth; the completed event is canonical
turn-presentation and provenance metadata. Object publication may precede an
uncertain graph commit, in which case unreferenced bytes are not reported as
artifacts.

Cancellation before completion fences all artifact graph publication. A graph
commit with uncertain acknowledgement is `outcome_unknown`; Core never retries
the Agent Run or fabricates a second artifact set. A successful turn is
all-or-none across its generated message, artifact graphs, turn relations,
metadata event, and terminal projection.

### Later Use Is Bounded Default Context

An output artifact is not ambient authority or text history. Under ADR-145 the
trusted Shell places bounded eligible output selectors into the next composer
by default, and the user may exclude an exact version for that turn. Model use
still occurs only through ADR-136's contextual profile, exact accepted
selectors, compatibility checks, and the persistent exact context-egress
authority. No output automatically enters Memory, another conversation,
another Agent, a computer, or another destination.

Browser refresh, navigation, or closure loses only disposable object URLs and
selection UI. Reopening the session reconstructs artifact cards from Core.
The Shell never treats a provider-returned filename, data URL, or Markdown link
as durable artifact truth.

### Authority And Retention

The family adds no external or privileged effect beyond the already authorized
bound model call and local Core publication. Its exact execution profile is
still sealed into Agent/model binding and conversation-history egress
authority, so an old profile grant does not silently authorize the new profile.
Artifact publication is host-owned completion work, not a plugin capability or
an ambient storage grant.

Generated artifacts are independent durable branes. Permanently deleting an
archived conversation removes the conversation, turns, messages, and their
grouping relations under ADR-143, but does not silently delete independently
published artifact/version/content graphs. A future explicit artifact-deletion
operation must own that authority and shared-content behavior.

This decision does not admit arbitrary host paths, filesystem browsing, edits
to user-selected workspace files, computer execution, archive expansion,
format safety claims, malware scanning claims, provider-selected persistence,
streaming artifact deltas, multiple model Moves, or a generic tool protocol.
Those remain separate capabilities and authority decisions.

## Alternatives Considered

### Route Every File Request To Trusted-Host Computer Execution

Rejected because ordinary local artifact publication does not justify ambient
same-user computer authority, a critical approval ceremony, synchronous Run
custody, or filesystem-path semantics.

### Let The Shell Parse Markdown Or Data URLs

Rejected because browser state would become the artifact owner, refresh would
lose custody, and provider text could masquerade as durable local truth.

### Persist Provider Filenames And Bytes Directly

Rejected because a provider result is not canonical artifact truth. Core must
validate bounds, create stable identities, publish exact bytes, record graph
provenance, and settle the turn atomically.

### Add Artifact Fields To Existing Profiles In Place

Rejected because it would silently widen exact provider results, bindings,
grants, conformance claims, and durable completion semantics.

### Continue Returning Human Instructions

Rejected because it fails the concrete product requirement and externalizes
mechanical work that the selected Agent can perform locally.

## Consequences

An ordinary Branespace conversation can now produce real local artifacts,
including a one-page PDF, and retain them across Shell reloads. Users can open,
download, or explicitly reuse an exact output version without copying model
text into another application.

The cost is two new profile identities, one closed provider/public result
family, bounded output decoding, artifact graph publication inside durable turn
completion, one new provenance relation, and Shell content delivery. General
Codex-like computer work remains deliberately separate from this first safe
artifact-authoring slice.
