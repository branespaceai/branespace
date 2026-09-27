# ADR-155: Query-Scoped Whole-Conversation Semantic Snapshot And Cursor Pagination Boundary

Date: 2026-08-31

## Status

Accepted

Accepted on 2026-08-31 after the owner required semantic particles to reflect
the complete eligible conversation rather than a newest-turn window and to
remain progressively reachable beyond one twenty-four-result response without
making an unbounded browser query, persistent semantic index, or Core-owned
ranking algorithm.

Amended by ADR-156 on 2026-09-04, updated on 2026-09-10: the active message
surface uses provider-owned indexed retrieval over the entire retained focus
and candidate corpus. The former lexical provider snapshot is retired before
publication. A bounded 256-result presentation snapshot and opaque cursor pages
remain; that presentation bound no longer truncates the candidate corpus before
ranking. Cursors validate focus, corpus, feedback, generation and current authority.

Clarified by ADR-156's owner-approved 2026-09-27 amendment: explicitly declared
cosine scores may support a disposable presentation visibility filter while
preserving each lane's original order. Legacy scores remain unqualified; the
amendment permits neither cross-lane normalization nor browser ranking.

Amended by ADR-157 on 2026-09-04. Existing v2 provider snapshots remain
text-only; image-only discovery is admitted only through ADR-156 relevance
claims backed by the separate exact multimodal material and authority boundary.

Amends: ADR-004, ADR-140, ADR-151, ADR-154

Builds on ADR-040, ADR-117, ADR-118, ADR-134, and ADR-143.

## Context

ADR-140 v1 ranks at most sixteen focus messages from the newest eight completed
turns and returns at most twenty-four cross-session message neighbors. ADR-151
reuses that focus window and the same result bound for declared domain records.
The Shell can progressively reveal only what those one-shot provider calls
returned. Increasing a Shell display constant therefore cannot recover an
earlier conversation topic or another valid result that Core never requested.

Sending an unlimited transcript in one provider payload would remove useful
resource and disclosure bounds. Ranking in the Shell would make browser state
semantic authority. A durable plugin-private index would add migration,
rebuild, deletion, uninstall, and recovery semantics before measured pressure
requires them, while a local index of ADR-154 external-authoritative records
would contradict its no-mirror boundary.

The admission gate is met. The active spatial conversation, both existing
semantic lanes, and the trusted Shell pagination surface are concrete
consumers. The choice adds additive content-bearing provider contracts,
operation-scoped custody, an ephemeral state machine, and opaque cursor
freshness semantics. Whole-payload scanning, a Core summary, Memory reuse,
browser ranking, persistent indexing, and a query-scoped provider snapshot have
materially different ownership, privacy, and recovery costs. The decision is
independent of one ranking algorithm, endpoint, renderer, or plugin release.

## Decision

Branespace admits two additive v2 semantic-ranking contracts. Each uses one
query-scoped provider-owned in-memory snapshot to consider every eligible
completed text message in the active conversation and return one bounded,
provider-authored diversified ranking. Core retains each validated ranking only
in a bounded process-local page snapshot and exposes it through opaque cursor
pages.

The v1 message and record contracts, schemas, projections, focus window,
ordering, and one-shot behavior remain immutable and live for their existing
callers. A v2 failure never silently falls back to v1 or to a newest-turn
focus.

### Additive Contracts And Separate Lanes

The existing capability names gain exact additive contract coordinates:

```text
message lane
  capability       spatial.semantic_neighborhood.rank
  contract         spatial.semantic_neighborhood.rank.v2
  request schema   spatial.semantic_neighborhood.rank.request.v2
  response schema  spatial.semantic_neighborhood.rank.response.v2
  public projection spatial.semantic_neighborhood.v2

record lane
  capability       spatial.semantic_record_neighborhood.rank
  contract         spatial.semantic_record_neighborhood.rank.v2
  request schema   spatial.semantic_record_neighborhood.rank.request.v2
  response schema  spatial.semantic_record_neighborhood.rank.response.v2
  public projection spatial.semantic_record_neighborhood.v2
```

The steward remains `ai.branespace.core.spatial_semantics`. Stewardship adds no
provider preference, transcript access, algorithm, snapshot storage, cursor
authority, or presentation behavior. A provider is eligible for one lane only
when its exact activated runtime and ADR-118 sidecar claim that lane's v2
contract. Implementing either v1 contract or the other v2 lane grants no
eligibility.

The lanes remain semantically independent. Their scores and ranks cannot be
normalized or globally compared. The Shell may interleave only their ordinal
positions while retaining the originating lane and exact target kind.

### Complete Focus Through Bounded Streaming

For v2 whole-conversation focus, Core enumerates every eligible object-backed
text message from every completed ADR-134 turn in the exact active session.
Queued, running, failed, cancelled, and `outcome_unknown` turns; malformed or
unsupported content; attachments, artifacts, Memory, hidden Shell state, and
archived sessions remain excluded. Each message retains ADR-140's 32-KiB item
bound.

Enumeration is deterministic and keyset-based. Core sends at most sixteen
messages and 64 KiB of decoded text in one accumulation batch. It neither
fetches the whole transcript before trimming nor imposes a newest-turn,
message-count, or whole-focus byte cutoff across batches. A finite conversation
may require many bounded batches. Every eligible message must be acknowledged
exactly once before the snapshot can become ready; deadline, capacity, content,
or runtime failure makes the result unavailable rather than silently omitting
an old or oversized remainder.

Core owns canonical eligibility, order, item bounds, batch construction,
completeness, and the exact focus watermark. The provider owns normalization,
feature extraction, streaming aggregation, topic representation,
diversification, and score meaning. The provider may maintain a bounded lossy
topic sketch, but Core and the Shell do not inspect or reproduce it. A returned
edge must still name one exact eligible source message whose contribution gives
the result canonical lineage; an opaque topic or generated summary cannot
become the public source node.

### Provider Snapshot State Machine

Each lane owns a distinct provider snapshot with this state machine:

```text
open -> accumulating -> ready -> closed
  |          |            |
  +----------+------------+-> expired
```

Core opens it only after sealing the exact caller, provider, plugin release,
runtime artifact, contract, focus session, focus watermark, operation nonce,
limits, and deadline. The provider returns one bounded opaque snapshot pin. The
pin is non-authorizing, supplied only to the same exact provider generation,
and never persisted, hashed, logged, exposed to the Shell, or placed in a
public cursor.

`accumulating` accepts only the next host-authored canonical batch. Before a
later ordinal advances the snapshot, repeating that exact current ordinal and
digest is idempotent. An older ordinal, skip, reordering, divergent replay, or
a foreign pin invalidates the whole snapshot; the provider does not retain an
unbounded acknowledgement ledger merely to replay arbitrary historical
batches. `ready` is possible only after Core proves enumeration complete and
supplies one current candidate snapshot. The provider then returns its complete
ordered accepted result set from that candidate universe. Core closes the
provider snapshot immediately after successful validation and page-snapshot
publication. Explicit close, idle expiry, capacity eviction, runtime
replacement, operation-scope loss, or watermark drift makes the pin unusable.

Provider snapshot state is memory-only, bounded, and disposable. It contains
no durable table, file, object, event, brane, relation, Job, checkpoint,
migration, startup task, background worker, ambient subscription, remote call,
or model invocation. Restart may lose all progress and requires a new query.
There is no secure process-memory erasure claim; close and expiry remove
application reachability and require the provider to release its retained
state.

### Existing Bounded Candidate Universes

Whole-conversation focus does not widen target discovery. The message lane
retains ADR-140's at-most-256-message candidate universe from the newest
sixty-four eligible other sessions. The record lane retains ADR-151 and
ADR-154's fairly merged at-most-256-record current universe and exact composite
authority watermark. Candidate text, documents, authority snapshots, and
provider-private features remain inside the one operation.

No v2 provider may enumerate Core storage, query another plugin database,
retain a domain-record mirror, inspect Memory state, or choose candidates. A
remote-authoritative record is re-read only through ADR-154's exact authority
path. Operation-scoped in-memory ranking state is not a remote-record cache or
search index and is discarded when the provider snapshot closes.

### Diversified Rank And Validation

The v2 provider response assigns every accepted target one unique contiguous
positive `rank`, one exact eligible source-message identity, and finite integer
`score_micros` in `[0, 1_000_000]`. Rank is the provider-authored diversified
order. `score_micros` remains provider-local relevance evidence and is not
Core sorting authority, universal confidence, relationship strength, or a
cross-lane comparison value.

This differs deliberately from v1's host-side descending-score ordering. Core
must preserve v2 rank and must not reconstruct cosine similarity, MMR, topic
weights, or another diversification rule. Exact algorithm and tie policy belong
to the immutable provider release, not this ADR.

Core rejects the entire result for an unknown source, unknown or duplicate
target, foreign target kind, inconsistent record revision, missing or duplicate
rank, rank gap, invalid score, excessive result, malformed shape, or any
identity not present in the sealed focus and candidate snapshots. Immediately
before public release it revalidates every target against the same canonical
message or exact domain-record authority used to construct the snapshot.

### Process-Local Page Snapshot And Opaque Cursor

After validation Core may retain only the bounded public ranking needed for
paging: exact public target and source identities, record revision where
applicable, validated display projection, provider-local score, and rank. It
retains no focus or candidate text, raw record, provider pin, feature, vector,
topic sketch, content-object identity, connection, secret, or authority bearer.
The process-local page snapshot contains at most the admitted 256 targets and
is never canonical truth.

The first page and every continuation request choose `page_size` from one
through twenty-four. Core returns at most that many consecutive ranked items
and one optional opaque continuation cursor. The cursor is a non-authorizing
locator into the bounded same-process snapshot; it exposes no provider cursor
or pin and is accepted only through an authority-verified `no-store` POST body,
never a URL.

The sealed cursor binds the exact lane, caller, provider and plugin release,
runtime artifact, v2 contract and digest, focus session and watermark,
candidate or composite authority watermark, page-snapshot identity, next
ordinal, expiry, and page-size bound. Repeating one current cursor returns the
same page. A malformed, foreign, expired, evicted, exhausted, replay-divergent,
wrong-lane, wrong-runtime, or watermark-stale cursor fails closed without
provider invocation, fallback, offset scan, or fabricated continuation.

Before each page Core revalidates the exact provider route, focus freshness,
candidate watermark, and page targets. Any drift invalidates the remaining
snapshot. Process restart or page-snapshot loss expires the cursor; a caller
starts a fresh query rather than resuming from unproved state.

### Freshness, Deletion, And Surfaces

A focus change invalidates an accumulating or ready provider snapshot. Candidate
changes need not restart focus accumulation, but Core seals the current
candidate watermark before ranking; any later candidate change invalidates the
page snapshot. Prior v1 or v2 cards may remain visible only under ADR-140's
explicit stale, degraded, noninteractive rule.

ADR-143 remains unchanged. Permanent conversation deletion advances the
conversation corpus revision, invalidates every matching provider and page
snapshot, and makes deleted identities ineligible for revalidation. Core may
issue the ordinary content-free close operation, but it discloses no deletion
reason or deleted content and gives the provider no deletion authority or
notification contract. Because v2 retains no durable provider index, there is
no private deletion or rebuild queue.

The trusted Shell may request the first page and successive cursors, accumulate
validated current targets, and expose a bounded **Load more** interaction. It
must not call the behavior infinite, imply that more results exist after the
cursor is exhausted, compare lane scores, rank in the browser, or fabricate a
particle. Layout, masonry columns, reveal count, scroll position, card size,
media fit, and animation remain disposable presentation choices.

The projection remains read-only semantic context. No result enters model or
Agent context, creates a relation, mutates a record, authorizes navigation,
performs an effect, or turns spatial proximity into canonical truth. A remote
or model-backed v2 provider still requires a later exact content-egress,
connection, authority, cost, and failure decision.

## Alternatives Considered

- **Increase the v1 focus or result constants.** Rejected because another fixed
  window merely moves the same semantic cutoff and still cannot page.
- **Send the entire transcript in one payload.** Rejected because payload,
  memory, latency, and disclosure cease to be bounded at the provider boundary.
- **Persist a plugin-private semantic index now.** Rejected because no measured
  need justifies migrations, rebuild, cleanup, uninstall, and deletion state;
  it would also be invalid for ADR-154 remote records.
- **Summarize or rank in Core or the Shell.** Rejected because semantic policy
  belongs to the selected provider and browser state is not truth.
- **Reuse Memory recall.** Rejected because ADR-121 owns a separate private
  corpus, vector-space identity, authority, and purpose.
- **Expose a provider cursor directly.** Rejected because it leaks private
  state, weakens route and watermark fencing, and couples the surface to one
  runtime.

## Consequences

Every eligible completed text message can influence one spatial query without
an arbitrary recent-turn cutoff, while each transfer, provider snapshot,
candidate universe, retained page snapshot, and response page remains bounded.
The provider may diversify results across conversation topics, and the Shell
can reveal every accepted result from the current 256-target universe without
cross-lane score normalization.

The cost is two additive v2 contracts, provider snapshot lifecycle logic,
bounded process-local custody, exact cursor fencing, and restart-visible cursor
expiry. Very long conversations may require many local accumulation batches
and may fail unavailable under deadline or capacity pressure rather than return
a partial semantic claim. Durable semantic indexes, target universes larger
than 256, image-only semantic discovery, cross-device paging, remote ranking,
and persistent query resume remain separate future decisions.
