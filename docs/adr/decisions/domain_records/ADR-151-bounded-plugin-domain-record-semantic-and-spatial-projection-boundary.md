# ADR-151: Bounded Plugin Domain-Record Semantic And Spatial Projection Boundary

Date: 2026-08-29

## Status

Accepted

Amended by ADR-153 on 2026-09-25 only for separately authorized v3 contextual
views of exact current semantic subjects. The generic particle-only rendering
rule does not prohibit an eligible installed view in the host-owned container.
Rank refresh invalidates ranking evidence, not an independently bound open
editor; current source authority, revision and lifecycle checks still apply.
Relevance publication itself grants no executable presentation or mutation.

Accepted on 2026-08-29 after the owner required plugin-defined domain-record
branes to appear as semantically relevant spatial context beside an ordinary
conversation without adding domain names or fields to Core or the Shell.

Amended by ADR-154 on 2026-08-31 to admit bounded in-memory candidate snapshots
from independently authoritative record stores without a local mirror. Core
validates and fairly merges authority-local recency lists before ranking, and
the prior single local corpus integer becomes an exact composite authority
watermark rather than a fabricated global sequence.

Amended by ADR-155 on 2026-08-31. The immutable v1 recent-focus and one-shot
result contract remains live, while additive v2 may stream every eligible
completed focus message through a query-scoped in-memory provider snapshot and
page one validated diversified ranking over the unchanged bounded 256-record
candidate universe. No persistent record index, cross-authority score, or
browser ranking follows.

Amended by ADR-156 on 2026-09-04. The existing bounded record lane remains
unchanged, while the separate relevance federation may query persistent
authority-affine projections over declared facets. Its results carry exact
authority, version, coverage, freshness, and evidence rather than extending
the v1/v2 candidate universe or normalizing unrelated scores.

Amends: ADR-140

Builds on ADR-004, ADR-006, ADR-023, ADR-040, ADR-064, ADR-117, ADR-118,
ADR-130, ADR-149, and ADR-150.

## Context

ADR-140 admits one bounded semantic neighborhood over completed conversation
messages. Its candidates, provider contract, response, and navigation are exact
to session, turn, and message identities. It explicitly leaves arbitrary brane
corpora to another decision.

ADR-150 admits activated plugin-authored `domain_record_types` and one canonical
stable/version-brane CRUD substrate. A declaration owns its record schema and
bounded `display.label_field`, `display.summary_fields`, and `semantic_fields`
selectors. It does not make records semantic candidates, disclose them to a
ranker, authorize model context, or give the browser canonical selection
authority.

The admission gate is met. Independently declared plugin domain records, the
generic record substrate, a local semantic provider, and the spatial Shell are
concrete consumers. The choice adds a content-bearing
cross-plugin contract and bounded private-data release. Reusing the message
contract, browser ranking, persistent relations, domain-specific branches, and
an exact declared-record projection have materially different consequences.
The decision is independent of one record schema, plugin, endpoint, renderer,
or ranking algorithm.

## Decision

Branespace admits one additive, read-only **plugin domain-record semantic
neighborhood** from the current conversation to active ADR-150 records. It is
generic only across exact activated `domain_record_types` declarations. It is
not an arbitrary brane query, event search, object browser, Memory index, or
plugin-database reader.

The operation uses these identities:

```text
capability          spatial.semantic_record_neighborhood.rank
contract            spatial.semantic_record_neighborhood.rank.v1
request schema      spatial.semantic_record_neighborhood.rank.request.v1
response schema     spatial.semantic_record_neighborhood.rank.response.v1
public projection   spatial.semantic_record_neighborhood.v1
target kind         domain_record
```

`ai.branespace.core.spatial_semantics` stewards the exact ADR-117 package.
Stewardship adds no domain vocabulary, provider preference, record access, or
presentation authority. An eligible provider declares this exact reference and
publishes its ADR-118 sidecar. Implementing ADR-140's message-only capability
does not establish eligibility. The first provider is a new immutable release
of the local, deterministic, no-network lexical plugin; no existing release is
reinterpreted.

### Public Query And Canonical Input

The dedicated authority-verified local query accepts only:

```text
focus_session_id
focus_turn_id?       omitted, never null, when latest focus is requested
max_neighbors        integer from 1 through 24
```

The client cannot supply query text, candidates, record-type filters, caller,
provider, scores, or field selectors. One transport-neutral application
operation constructs all input before provider invocation.

Focus selection reuses ADR-140: the newest at most eight completed turns,
sixteen object-backed text messages, 32-KiB individual and 64-KiB aggregate
text bounds. It excludes incomplete turns, malformed content, attachments,
artifacts, Memory, hidden Shell state, and failed output.

Record candidates come only from exact current ADR-150 projections whose
declaration is installed, enabled, activated, and valid. Each candidate joins
one active stable brane to its positive revision, current version brane,
immutable content object, declaring plugin, activated manifest, declaration,
update event, and lifecycle. Tombstoned, missing, malformed, stale, undeclared,
or foreign-type records are excluded.

The host selects at most the newest 256 eligible records globally by descending
update-event sequence, ascending record-type id, and ascending record id.
Overflow sets `truncated`; the host never fetches an unbounded corpus and trims
it in the Shell. It validates current content against the activated declaration
and evaluates only ADR-150's inert bounded `semantic_fields`. The declaration,
not Core or the Shell, determines selected fields and deterministic ranking-text
assembly. Semantic text is at most 2 KiB per record and 512 KiB in aggregate.
There is no fallback to field-name heuristics, whole-record serialization,
schema order, display fields, or browser text.

The sealed provider request contains two disjoint bounded item arrays. A focus
item contains only its canonical `source_message_id` and selected bounded
`text`. A record item contains only:

```text
record_type_id
record_id
revision
text                 the declared semantic-field assembly
```

The host-only operation seal additionally retains declaring plugin, activated
manifest digest, stable and version brane types and ids, content-object
identity, source event, update sequence, declaration identity, provider runtime
artifact, and both source watermarks. The provider receives no bearer, secret,
connection, database row, raw record, selector, object handle, model prompt,
provider override, or mutable Core value.

### Provider Result And Public Projection

The provider returns at most twenty-four edges with exactly:

```text
source_message_id
target_record_type_id
target_record_id
target_revision
score_micros             integer in [0, 1_000_000]
```

The host rejects the whole response for an unknown, duplicate, inconsistent,
stale, malformed, or excessive edge. It never accepts provider-authored display
text or a partial valid subset.

Immediately before release, the host rematerializes and proves every selected
record's sealed active lifecycle, declaration and manifest, revision, version
brane, content object, and source event. Any drift invalidates the whole result
rather than joining an old score to new content. The host orders edges by
descending score, ascending record-type id, ascending record id, and ascending
focus-message id, then applies the requested cap.

Only after validation does the host evaluate the declaration's separate bounded
`display.label_field` and `display.summary_fields`. The no-store projection
carries exact provider identity, focus ids, conversation and domain-record
watermarks, `truncated`, and:

```text
record: record_type_id, record_id, revision, version_brane_id,
        label, summary, updated_at, source_event_sequence
edge:   source_brane_id, target record_type_id, record_id and revision,
        kind=semantic_similarity, finite normalized score, rank
```

Label is at most 160 Unicode scalar values and summary at most 512. They are
host-derived only from validated display selectors, not semantic text or
provider output. Semantic text, content-object identity or digest, raw record,
field paths, vectors, coordinates, and diagnostics are never public semantic
objects. Provider score is replaceable ranking evidence, not truth, confidence,
relationship strength, or a durable relation.

### Freshness, Authority, And Failure

The operation uses normal local command authority, exact active-provider and
contract intersection, handler readiness, and pre-handler revalidation. It is
read-only, `no-store`, has one bounded attempt, performs no network or model
request, and appends no event, relation, permission, or record mutation.
Discovery, installation, activation, page load, or spatial visibility grants
nothing.

The snapshot binds focus and domain-record corpus watermarks, every selected
record declaration and activated manifest, and the provider runtime artifact.
A focus change, record create/replace/tombstone, declaration replacement,
lifecycle loss, content drift, or provider-route change invalidates it before
refresh. An older projection may remain visible while refreshing only as
explicitly stale and non-interactive. Failure may retain it only as degraded
and non-interactive. Absence, timeout, drift, or invalid output returns
unavailable without fabricated records, browser ranking, provider substitution,
or automatic retry.

A remote or model-backed ranker requires a later exact content-egress,
connection, authority, and uncertain-effect decision; it cannot inherit the
local provider's risk. The first operation performs no startup, background, or
cross-device indexing.

The projection never supplies model or Agent context. Selecting, opening,
hovering, or spatially placing a record neither attaches it to a conversation
nor authorizes transmission to a model, Memory, search provider, or another
plugin. A later record-to-Agent path needs its own exact selection, disclosure,
egress, provenance, and authority contract.

### Generic Shell Projection

The trusted Shell may render only validated current targets as generic semantic
particles and an equivalent keyboard-accessible list. It consumes only target
kind, record-type id, record identity and revision, label, summary, score, and
rank; it contains no plugin, record-type, or field-name branch. A generic color
or icon derived from presentation-neutral identity is decoration, not domain
meaning.

Particle selection may emit one typed activation intent carrying only target
kind, record-type id, record id, and revision. That intent is not a CRUD command,
provider invocation, capability grant, or authority to read absent fields.
Layout, coordinates, card pose, animation, camera, highlight, and open state are
disposable Shell state. The Shell cannot fabricate a target, infer a relation
from a shared type, or persist a score or coordinate as graph truth.

ADR-006 and ADR-149 remain exact. This decision admits no plugin-supplied DOM,
frontend bytes, same-realm code, menu registration, dynamic URL, generic
transport, or opaque `plugin_id + payload` dispatch. Declarative interactive
record presentations and CRUD intents require a separate accepted boundary;
ADR-151 supplies only the typed semantic target they may consume.

ADR-153's v3 contextual profile supplies that separate executable boundary.
It binds an independently authorized view to one exact subject; refresh never
silently retargets the view or replaces a dirty draft. The historical v1/v2
semantic projection and their stale/non-interactive result rules remain exact.

## Alternatives Considered

- **Widen ADR-140's message schema in place.** Rejected because domain
  declaration, revision, content, freshness, and target semantics differ.
- **Add a specific domain branch to Core or the Shell.** Rejected because
  domain meaning and semantic fields belong to the activated declaration.
- **Rank all records in the browser.** Rejected because it broadens disclosure,
  duplicates semantics, and evades host bounds and freshness.
- **Persist similarity relations or coordinates.** Rejected because relevance
  and layout are replaceable projections, not canonical record truth.
- **Automatically add related records to Agent context.** Rejected because
  local presentation is not purpose or model-egress authority.

## Consequences

Any conforming activated domain-record declaration can participate in one
bounded, revision-checked spatial neighborhood without Core or the Shell knowing
its domain fields. No plugin-defined record type becomes a reserved type or
hard-coded branch. Fields outside the declaration's bounded semantic and display
selectors stay outside ranking and presentation, and spatial proximity never
becomes model context.

The cost is one exact semantic contract and application projection, dual
watermark invalidation, an updated local provider release, and deterministic
candidate truncation. Arbitrary branes, generic search, remote ranking,
persisted layout, executable plugin UI, declarative CRUD presentation, and
record-to-Agent context remain separate decisions.
