# ADR-140: Plugin-Owned Cross-Session Semantic Neighborhood And Spatial Projection Boundary

Date: 2026-08-24

## Status

Accepted

Accepted on 2026-08-24 after the owner required the product Shell's spatial conversation to reveal semantically
related durable messages from other Agentic sessions rather than merely rearranging the current transcript.

Amended in place on 2026-08-24. The initially accepted wording represented the provider
score directly as a number in `[0, 1]` and did not close the absent `focus_turn_id`
representation. The existing inert contract-package dialect has neither a generic
number type nor a `null|string` union. The closed provider response therefore carries
integer `score_micros` in `[0, 1_000_000]`; the application projection alone exposes
normalized finite `score`; and optional string `focus_turn_id` is omitted, never null,
when the latest bounded focus is requested. Contract identities, candidate and result
bounds, ordering meaning, ownership, authority, and reciprocal amendments are unchanged.

Amended in place again on 2026-08-24 to make Shell projection freshness explicit.
Durable conversation changes immediately invalidate the previously validated semantic
neighborhood. A failed replacement query may retain that last projection only as visibly
degraded, non-navigable context; it cannot be presented as the current eligible
neighborhood. This clarification changes no durable owner, provider identity, capability
contract, or canonical fact.

Amended in place on 2026-08-26 to add the exact first-party local lexical runtime to ADR-133's closed onboarding
expansion. Its registration-only, stateless, local, no-network provider fits the existing candidate constraints;
no other spatial provider or generic runtime operation inherits eligibility.

Amended by ADR-143 on 2026-08-26. Permanently deleted archived conversations leave candidate construction, advance
the corpus revision, and invalidate disposable projections. Providers gain no deletion authority or storage access.

Amended by ADR-151 on 2026-08-29. ADR-151 admits one separate bounded semantic neighborhood over exact active
ADR-150 domain records. ADR-140's message-only package and projection remain unchanged; no arbitrary brane search,
model context, or plugin frontend authority follows.

Amended in place on 2026-08-31. The prior rule limited accepted-neighbor enrichment
to bounded display metadata and an authorized text preview, so an image-bearing
canonical message had no bounded media representation in the spatial projection.
The new rule permits the trusted Shell to enrich an already-ranked, currently
validated message node with bounded safe-raster thumbnails after an exact canonical
re-read. Candidate selection, provider request and response, ranking, public
semantic-node identity, and image-only semantic discovery remain unchanged.

Amended in place on 2026-09-01. The same exact post-ranking, role-specific turn
re-read may now release to the trusted Shell at most six content-free artifact
descriptors per currently validated message: immutable artifact-version identity,
display name, and media type only. Cross-session `user` attachments remain excluded
because the turn projection cannot prove first appearance; exact `assistant` output
artifacts remain eligible. A source card may aggregate and deduplicate at most six
such descriptors from its eligible message nodes. No artifact bytes, private
artifact or content-object selector, provider input or output, ranking rule, public
semantic-node field, content authority, or durable fact changes.

Amended by ADR-155 on 2026-08-31. The immutable v1 one-shot contract and bounded
recent focus remain live, while additive v2 admits one query-scoped in-memory
provider snapshot over every eligible completed focus message and one
Core-sealed process-local cursor over the still-bounded 256-message candidate
universe. No durable index, ambient subscription, background worker, or
Core-owned ranking algorithm follows.

Amended by ADR-156 on 2026-09-04. ADR-140's bounded v1/v2 message lane remains unchanged; the separate relevance federation may discover exact brane versions
through authority-affine persistent projections without a universal score, Core ranking algorithm, or implicit Agent-context release.

Amended by ADR-157 on 2026-09-04. Existing text-ranked thumbnail enrichment remains unchanged; image-only discovery is admitted only through ADR-156 claims
backed by exact multimodal material, vector-space, custody, and authority rules.

Amends: ADR-088, ADR-133, ADR-134

Builds on ADR-004, ADR-040, ADR-042, ADR-065, ADR-079, ADR-095, ADR-105,
ADR-117, ADR-118, ADR-121, ADR-126, ADR-130, and ADR-137.

## Context

ADR-088 and ADR-134 make conversation messages, turns, content objects, and
session lifecycle durable Core truth. They deliberately keep the browser a
disposable projection and bound ordinary reads to one conversation. The current
spatial Shell can therefore arrange only objects already present in the active
conversation. Two separate sessions about the same subject remain unrelated in
the product even though both contain canonical, object-backed messages.

The product vision requires a spatial conversation in which related durable
objects can become nearby semantic objects. Computing that relationship in the
browser would require broad transcript disclosure, duplicate ranking policy,
and browser-owned semantic state. Reusing a Memory plugin's private recall index
would violate ADR-121's corpus and vector-space ownership. Persisting similarity
as Core graph truth would make one replaceable interpretation canonical.

The architecture admission gate is met:

1. the product Shell and its spatial contribution are concrete consumers;
2. the choice establishes a new content-bearing cross-plugin contract, trust
   boundary, and projection owner;
3. browser ranking, Core-owned semantic relations, Memory reuse, a bounded
   plugin provider, and deferral have materially different tradeoffs;
4. neither ADR-088 nor ADR-134 admits cross-session semantic observation, so a
   clarification or in-place amendment would be dishonest;
5. the decision is independent of one endpoint, renderer, camera library, or
   ranking algorithm; and
6. Core owns canonical identity and bounded selection, the selected provider
   owns ranking semantics, and the Shell owns presentation.

## Decision

Branespace admits one bounded, read-only **cross-session semantic-neighborhood
projection** over canonical completed ADR-134 conversation turns. The current
session remains the one-to-one durable owner of its Agentic view. A neighborhood
result only links the active session's messages to messages in other sessions;
it never merges sessions, appends a relation, changes a turn, supplies model
context, or creates another conversation identity.

The projection is an interpretation, not truth. Its scores, ordering, labels,
coordinates, and visibility may be recomputed or discarded without changing
any brane, relation, event, message object, turn, session, Agent Run, permission,
or preset.

### Closed Contract And First Provider

The inert steward manifest is:

```text
ai.branespace.core.spatial_semantics
```

It declares the closed capability contract:

```text
capability       spatial.semantic_neighborhood.rank
request schema   spatial.semantic_neighborhood.rank.request.v1
response schema  spatial.semantic_neighborhood.rank.response.v1
```

The steward has no runtime entrypoint, ranking algorithm, semantic index,
provider authority, or presentation behavior.

The first executable implementation is the independently versioned first-party
plugin:

```text
plugin and caller  ai.branespace.spatial.local_lexical
provider           ai.branespace.spatial.local_lexical.default
```

That plugin both requires and provides the exact capability. It is a local,
deterministic, no-network, no-external-effect lexical ranking proof at `low`
risk. Its self-call does not establish a generic transcript-reader role or make
another provider eligible. A provider that transmits content, uses a remote
model, shares a corpus, or performs another effect requires a later exact
contract and egress decision; it cannot inherit this provider's risk or
authority.

The provider owns text normalization, feature extraction, similarity, and score
meaning. Core and the Shell must not recreate the algorithm. Provider scores
are fixed-point integers named `score_micros` in the closed interval
`[0, 1_000_000]` and have meaning only inside the exact
provider/runtime-artifact result. They are not universal relevance, truth,
confidence, Memory recall, or a durable relation.

### Canonical Candidate Selection

One transport-neutral application operation selects the canonical input before
calling the exact provider. Only object-backed text messages grouped by a
`completed` ADR-134 turn are eligible. Queued, running, failed, cancelled, or
`outcome_unknown` turns; missing or malformed content; and unsupported content
schemas do not contribute. Archived candidate sessions are excluded.

The focus is the newest at most eight completed turns in the active session,
with at most sixteen messages and 64 KiB of decoded text. Candidate selection
uses at most the newest sixty-four non-archived sessions other than the active
session, at most four newest completed turns per session, at most 128 candidate
turns, at most 256 messages, and 512 KiB of decoded text. Each individual item
is capped at 32 KiB. Selection uses bounded database queries and exact canonical
ids; fetch-all-then-trim, offset scans, arbitrary object reads, failed output,
prior attachments, Memory content, hidden Shell state, and generated summaries
are forbidden.

The request asks for between one and twenty-four neighbors. It may carry one
optional canonical string `focus_turn_id` to select that exact eligible focus
turn. When it is omitted, the host selects the latest bounded focus described
above; the field is never present as null. The sealed provider request carries
only the selected canonical session and message identities, their bounded
decoded text, and the requested limit. It carries no secret,
credential, grant, authority bearer, connection, provider override, raw event,
database row, filesystem path, attachment bytes, model prompt, or mutable Core
object.

### Provider Result Validation And Ordering

The provider response contains only exact source-message identity,
target-session identity, target-message identity, and integer `score_micros`.
The host rejects the entire response when an identity was not in the sealed
request, a target belongs to the active session, the source and target are the
same message, an identity is duplicated inconsistently, `score_micros` is not
an integer in `[0, 1_000_000]`, the shape is malformed, or the result exceeds
the admitted bound. A malformed provider result never becomes a partial
neighborhood.

After validation, the host orders results by:

```text
descending score_micros
ascending target session id
ascending target message id
ascending source message id
```

It then applies the requested cap. This tie-break is deterministic pagination
and presentation input, not semantic evidence.

Only after validation and ordering does the transport-neutral application
projection expose finite normalized `score = score_micros / 1_000_000` in the
closed interval `[0, 1]`. CLI, HTTP, and the Shell receive that normalized
projection; a surface neither accepts nor reconstructs provider fixed-point
values. Normalization does not change ordering or add semantic meaning.

The host may enrich an accepted neighbor with bounded display metadata and an
authorized text preview read from the canonical target message. Provider text,
private projection-row ids, raw vectors, lexical feature sets, embedding ids,
coordinates, arbitrary metadata, diagnostics, or unproved labels are never
returned as public semantic objects. Missing authorization or stale canonical
provenance fails closed without leaking content.

### Trust, Invocation, And Failure

The capability is invoked only through normal active-provider resolution,
ADR-040 local command authority, exact caller/provider validation, and
pre-handler revalidation. Installation, discovery, activation, a source
manifest, or opening the Shell never grants content access. The app service
materializes only the already sealed bounded input for the exact local lexical
provider and invalidates it when the call returns or fails.

The ranking call performs no network request, model invocation, object write,
event append, graph mutation, permission mutation, or external effect. It has
one bounded attempt and no automatic fallback. Provider absence, timeout,
malformed output, content drift, or validation failure returns a sanitized
unavailable projection; it never affects the canonical conversation or invents
placeholder neighbors.

The initial provider is stateless. A later provider may keep its own private,
derived, rebuildable semantic index only under its exact selected projection
and content authority. Such an index remains non-canonical, may not use or
expose Memory-private ids, must identify one coherent algorithm or vector space,
and must be safely deletable and reconstructable from authorized canonical
inputs. This ADR does not admit a Core vector service, background cloud
indexing, ambient content subscription, or mixed-space comparison.

### Application And Surface Boundary

CLI and authority-verified local HTTP/Web Shell consume the same
transport-neutral application operation. HTTP is a bounded `no-store`
projection and cannot expose a generic transcript query or provider bus. A
surface cannot submit arbitrary candidate text, choose another caller, widen
bounds, supply provider results, or perform ranking itself.

The Shell renders only validated canonical neighbors. Selecting a semantic
object navigates or reveals the exact canonical target through existing bounded
session/message reads; it does not copy that message into the current session.
The linear conversation remains the accessible primary view, and a keyboard
and reduced-motion compatible list exposes the same neighbor identities.

### Bounded Message Artifact Presentation Enrichment

Only after a semantic projection is `current` may the trusted Shell resolve artifact
presentation metadata or media for one of its exact message nodes. It must re-read
the exact canonical session, turn, and message through the existing
authority-verified bounded turn operation.
The returned message identity and role must still match the node: a `user` node
may select only that submitted message's ordered input attachments, and an
`assistant` node may select only that generated message's ordered output artifacts.
Prior-turn context, inherited artifacts, ambient conversation files, filesystem
scans, and image-only candidate discovery are not eligible.

Because accepted turn projections retain inherited input selectors without a separate
first-appearance marker, a cross-session `user` node receives no thumbnail and no
artifact descriptor.
A current-session `user` node is eligible only when the Shell's complete session
projection proves that immutable version's first turn appearance. Cross-session
`assistant` output remains eligible because the exact turn's output-artifact relation
proves that message-specific origin.

From that same successfully revalidated turn read, the Shell may retain at most six
unique eligible artifact descriptors for the exact message. Identities whose raster
content is separately admitted under the existing thumbnail budget are retained
first, followed by remaining descriptors in canonical artifact order, so descriptor
capacity cannot silently invalidate an otherwise admissible thumbnail. A descriptor
contains only immutable artifact-version identity, display name, and media type. It
contains no bytes, artifact id, content-object id, filesystem path, provider payload,
bearer material, or private diagnostic. Descriptor identity does not grant
content-read authority. For one data-source card, the Shell may aggregate eligible
message descriptors, retain admitted raster previews first, deduplicate by immutable
version identity, and retain only the first at most six. Generic file tiles remain
disposable presentation; only the separately admitted safe-raster subset may proceed
to an authorized content read and thumbnail decode.

The provider request, provider response, ranking input, validated semantic
projection, and public node schema remain text-and-identity only. The Shell
may read exact artifact content only through the existing authorized local
content operation. Eligible parameter-free media types are exactly AVIF, BMP,
GIF, JPEG, PNG, and WebP. SVG, HTML, PDF, video, audio, unknown or parameterized
types, malformed content, and decode failures produce no thumbnail.

Per message node the first at most six eligible artifacts in canonical order
may appear. One live spatial projection may retain at most twenty-four media
items and 48 MiB of exact encoded content. Resolution performs no more than
four content reads concurrently and no more than two image decodes concurrently.
A source image is rejected when either intrinsic edge exceeds
8192 pixels or total intrinsic area exceeds 33,554,432 pixels; each static
display bitmap is downscaled to at most 512 by 512 pixels. Animated source
timing is not presentation authority; the thumbnail may use one bounded
static frame.

Every asynchronous read and decode is fenced by the exact Shell projection
generation, its `source_watermark`, current freshness, and the node's exact
session/turn/message tuple before work begins and again before presentation.
Any mismatch suppresses the result. Invalidation removes media actions and
artifact descriptors and revokes media browser object URLs before a stale text card
may remain under the existing degraded-state rule. Stale cards are noninteractive.

Thumbnail bytes and decoded bitmaps are disposable local presentation state.
Browser object URLs are ephemeral, never persisted or disclosed, and are
revoked on replacement, projection invalidation, view disposal, or eviction.
Raw filesystem paths, artifact/content ids, provider payloads, bearer material,
and private diagnostics may not enter particle DOM metadata, URLs, logs,
telemetry, or model/provider egress. A current thumbnail may invoke only the
existing exact local artifact-preview interaction; it creates no new content
authority, mutation, ranking evidence, semantic relation, or durable fact.

Any durable turn change or semantic invalidation marks the last validated
Shell projection stale before a replacement query begins. While refreshing,
the Shell may retain those prior objects only with an explicit updating state
and with semantic navigation disabled. If replacement fails, a prior valid
projection may remain visible only with an explicit degraded or stale state and
disabled navigation; when no prior valid projection exists, the semantic
neighborhood is unavailable. Only a newly validated exact-provider result may
restore the current state and eligible targets. A retained stale projection is
never evidence that its targets remain eligible or current.

Spatial coordinates, card pose, camera, orbit target, zoom, interpolation,
selection highlight, and renderer choice are disposable Shell state. One
implementation may use Three.js, CSS3D, WebGPU, or another renderer without
changing this decision. Decorative atmosphere must not masquerade as semantic
objects, and the Shell must not fabricate particles when Core returned no
neighbors. A shared perspective camera or different navigation controls are UI
implementation choices, not canonical state or new architecture identities.

## Alternatives Considered

### Rank Every Session In The Browser

Rejected. It would disclose broad transcript content to a disposable surface,
duplicate provider policy, make bounds unenforceable at the owning boundary,
and produce browser-dependent semantic truth.

### Persist Similarity Relations Or Spatial Coordinates In Core

Rejected. Similarity and layout are replaceable interpretations. Persisting
them as canonical graph facts would confuse one algorithm revision and one
camera state with user-authored meaning.

### Reuse The Memory Plugin's Recall Index

Rejected. Memory owns a private corpus, provider ids, vector-space identity,
and recall semantics. Spatial observation cannot inspect or reinterpret those
private rows and scores.

### Put Ranking In The Kernel

Rejected. Lexical rules, embeddings, clustering, and neighborhood policy are
replaceable feature behavior with a concrete provider consumer, not stable
kernel primitives.

### Show Random Or Decorative Particles Until Semantics Exist

Rejected. Decorative motion is not semantic evidence and would make the
product misrepresent canonical relationships.

### Defer Cross-Session Semantics

Rejected for the admitted bounded slice. The product already has multiple
durable sessions and an explicit spatial surface, so rearranging only the
active transcript fails the concrete product requirement.

## Consequences

Branespace gains an honest, deterministic first cross-session semantic
neighborhood without making one ranking algorithm, vector store, or 3D layout
canonical. Related durable messages can appear as spatial objects and remain
navigable to their exact sessions, while refresh, renderer replacement, and
projection loss leave conversation truth unchanged.

The cost is one inert contract steward, one separately versioned provider, one
bounded content-bearing application operation, exact result validation, and a
clear degraded state when the provider is unavailable. Optional file descriptors
and thumbnails add bounded local artifact re-reads, descriptor aggregation, bitmap
budgeting, and browser-URL lifecycle, but no provider or canonical semantic schema.
Generic semantic search,
arbitrary brane corpora, durable user-authored semantic links, background remote embedding,
clustering, cross-device synchronization, and persisted spatial layouts remain separate decisions.
