# ADR-012: Federated Semantic Relevance, Spatial Projections, Feedback, and Indexing

Date: 2026-12-09

## Status

Accepted

Consolidates authority-affine federated relevance retrieval (`relevance.query.v1`), ordinal
Reciprocal Rank Fusion, multimodal semantic material and aligned vector spaces, durable
PostgreSQL/Oracle 2-slot host-local projection maintenance and operational recovery, watermarked
256-claim spatial neighborhood pagination, Shell spatial freshness states, and contextual user
feedback facts. Cross-references refer to the consolidated `ADR-001` through `ADR-020` decision
corpus.

## Context

Branespace surfaces semantically related prior conversation messages (`ADR-010`) and domain records
(`ADR-008`) as a navigable 3D spatial neighborhood alongside active work (`ADR-017`). Persisting
similarity scores or layout coordinates as canonical graph relations would confuse replaceable
ranking algorithms with user-authored truth (`ADR-001`), while comparing raw similarity floats
across heterogeneous vector or remote lexical authorities is mathematically unsound. Moreover,
transmitting query text or vectors to external dataset authorities (`ADR-008`) or multimodal
embedding models (`ADR-009`) crosses explicit data-egress boundaries that require scoped consent and
crash-honest background indexing custody.

## Decision

### 1. Derived Projections vs. Canonical Feedback and Query-Custody Facts

Semantic similarity edges, vector embeddings, lexical terms, fused rankings, and 3D coordinates are
**derived, disposable projections**; they never create canonical semantic-edge branes or relations,
never inspect private Memory corpora (`ADR-011`), and never confer authority or enter model/agent
prompt context without separate explicit disclosure grants (`ADR-010`, `ADR-013`). Returned
candidate claims undergo post-retrieval canonical ownership and lifecycle revalidation (providers
must never return unrestricted remote hits for post-hoc host filtering).

Only three narrow metadata/user-intent fact families enter the canonical ledger (`ADR-001`):

1. **Contextual user feedback (`core.feedback.assessment`):** Appends
   `core.feedback.assessment.set` (`source = "kernel.feedback"`, projected in
   `feedback_assessments` and idempotent `feedback_command_receipts`) with **zero** entries in
   `relations` so external-authority targets stay local-only without shadow branes. Commands carry
   `direction` in `{-1, 0, 1}`, ordinal `strength` (`0` iff `direction == 0`, else `1..3`), `kind`
   (initially `"context_usefulness"`), and CAS `expected_revision` (`0..2^53 - 2`). Core stores
   facts without hardcoded score multipliers; providers own reranking (positive feedback never
   overrides eligibility or permission fences), and the Shell hides `direction == -1` with
   `strength == 3` for the active `(conversation, target_version)` view behind a reversible reveal
   control.
2. **Federated query custody (`kernel.relevance.query_operation.v1`):** Appends content-free
   `kernel.relevance.query_operation.recorded` (`source = "kernel.relevance.query"`, projected in
   `relevance_query_operations` with zero relations) tracking `prepared | in_flight | succeeded |
   response_rejected | failed | outcome_unknown` across `readiness | query` operations.
3. **Maintenance and multimodal embedding provenance:** Host-local maintenance jobs
   (`relevance.projection.host_local.v1`) emit `Job` lifecycle facts plus
   `kernel.relevance.projection.{abandoned,automatic_recovery_claimed}` (`source =
   "kernel.relevance.projection_maintenance"`), and multimodal embeddings emit content-free
   `kernel.model.embedding.multimodal.{started,completed,failed,response_invalid}` (`source =
   "kernel.model.embedding"`).

### 2. Authority-Affine Federated Retrieval (`relevance.query.v1`) and Ordinal RRF Fusion

Inert steward `ai.branespace.core.relevance` (`entrypoints: {}`) owns `HIGH`-risk `relevance.query`
(`relevance.query.v1`). Relevance query and maintenance execute under dedicated internal command
origins `internal.relevance.query` and `internal.relevance.projection_maintenance`, remain separated
from CRUD transactions (holding zero database transactions across model or network I/O), and are
excluded from generic CLI/HTTP capability invocation (`ADR-004`).

- **Participation routes, `query_mode`, and egress stop-line:** Source manifests declare routes in
  `not_participating | host_local_projection | authority_local_provider` (inert
  `ai.branespace.core.conversations` declares five `core.message` facets—`message.text` and
  `message.generated_image_1..4`—routed `local -> host_local_projection`). Although the contract
  schema admits `query_mode` in `host_vector | authority_query` on both placements, live `0.1.0`
  query preparation rejects `host_vector` and executes `host_local_projection` strictly via
  `authority_query` inside sealed local projection context. `authority_local_provider` owns its own
  external jobs/checkpoints and scores near its dataset (`disclosure_class` in `query_vector |
  query_content`, `egress_class` in `local_process | local_network | user_owned_remote |
  external_provider`), requiring an active `relevance.query.authority_scope.v1` scoped grant
  committing exact route, authority, disclosure, egress, and connection bindings.
- **Status axes and ordinal fusion:** Routes report provider state (`indexing | ready | degraded |
  unavailable`), coverage (`complete | partial | lagging`), and freshness (`current | stale |
  indeterminate`); an authoritative empty ("no match") result requires `ready + complete + current`
  (never returning empty success on error, lag, or drift). Cross-authority merging
  (`relevance.federation.v1`) uses strictly ordinal Reciprocal Rank Fusion
  (`relevance.federation.ordinal_rrf_k60.v1`, `k = 60`, `<= 64` lanes, `<= 256` merged claims,
  state `complete | partial | unavailable`). Raw provider scores are never compared across spaces;
  in 3D Shell geometry, only claims declaring `score.metric == "cosine_similarity"` drive radial
  distance, while other metrics receive neutral radial distance and retain rank order.

### 3. Multimodal Semantic Material and Aligned Vector Spaces

Semantic facets admit three closed modalities: `text`, `raster_image`, and `raster_region` over
single-frame safe decoded raster formats only (`image/png`, `image/jpeg`, `image/webp`,
`image/gif`, `image/bmp`, `image/avif`; SVG, scripted, multi-frame animated, or remote-fetching
media are forbidden, and OCR/caption text never substitutes for image embeddings). Capability
`model.embed` with contract `model.embed.multimodal.v1` (`HIGH` risk, steward
`ai.branespace.core.models`, distinct from text-only `model.embed.v1` with zero cross-contract grant
substitution; `ADR-009`) seals aligned `text:text` + `text:raster_image`
`model.embed.multimodal.vector_space.v1`. One-shot invocations bind
`model.embed.multimodal.authority_scope.v1` (with up to `16` conjunctive
`prerequisite_authorities`, never substituting another embedding grant as a prerequisite), while
repeatable host-local indexing and query bind `model.embed.multimodal.projection_scope.v1`.

### 4. Shared Immutable Vector Artifacts, 5-Engine Slot Custody, and `ADR-003` Recovery

- **Immutable artifact epochs and PostgreSQL/Oracle 2-slot native serving:** Content-addressed
  vector and lexical artifacts reside in shared epoch tables (`relevance_vector_spaces`,
  `relevance_vector_artifacts`, `relevance_vector_payloads`, `relevance_artifact_terms`,
  `relevance_vector_memberships`, `relevance_base_inheritances`) exposed through read views
  (`relevance_vector_members`, `relevance_message_vectors`, `relevance_record_vectors`,
  `relevance_message_lexical_terms`, `relevance_record_lexical_terms`). **PostgreSQL and Oracle**
  are the **only two engines** implementing **2-slot** native vector serving custody
  (`relevance_native_vector_slots`, `slot IN (0, 1)`, `relevance_native_vector_slot_state`,
  `relevance_native_vector_bindings`, `relevance_native_vector_layouts`,
  `relevance_native_vector_steps`), with Oracle layering `message_embedding_spaces` and
  `message_embedding_slot_upgrades` on top; **SQLite, MySQL, and SQL Server have zero
  `relevance_native_vector_slots` tables and zero native vector index slots** (`ADR-001`).
- **Maintenance lifecycle:** `relevance_host_projection_coordination` (`active |
  promotion_reserved | promoted | invalidated | outcome_unknown`) and
  `relevance_projection_operation_journal` (`reserved | embedding_dispatched | completed | aborted |
  effect_unresolved`) recheck focus archival before dispatch and build shadow generations
  (`building -> ready | abandoned`) while queries serve the last promoted `ready` generation with
  honest `stale` / `lagging` / `indexing` metadata.
- **Three `ADR-003` operational recovery hooks:**
  1. **Affirmative non-entry proof vs. `outcome_unknown`:** Before calling a maintenance child, the
     journal records `embedding_was_dispatched = 1`. Transitioning `embedding_dispatched -> aborted`
     (retaining `embedding_was_dispatched = 1` audit evidence) is permitted **only when child
     non-entry is affirmatively proven** via a retired live child non-entry proof; any fault without
     affirmative non-entry proof **must** enter `effect_unresolved` (`outcome_unknown`) and project
     an `ADR-003` failure (with a narrow receipt-recovery path when grants are later revoked).
  2. **Operator vs. automatic abandonment:** Explicit operator abandonment (`rebuild_index`) retires
     **any** frozen `outcome_unknown` host-local generation (including uncertain external egress)
     via `relevance_host_projection_abandonments` + `kernel.relevance.projection.abandoned`,
     whereas **automatic** recovery (`recover_scheduled_frozen_index`,
     `kernel.relevance.projection.automatic_recovery_claimed`) is restricted to `none |
     local_process` egress with an unchanged embedding target.
  3. **Query availability and archived-focus resolution:** Continuing query failures
     (`query-availability:<sha256>`, published for `response_rejected` and `outcome_unknown`)
     auto-resolve on a subsequent availability-proven `succeeded` query for prior `response_rejected`
     episodes—and for prior `outcome_unknown` episodes **only** when `host_local_read_only` holds
     (`host_local_projection` with `connection_type_id = null` on the identical 8-tuple coordinate;
     external `outcome_unknown` episodes never clear via retry). Archiving a focus conversation
     resolves lingering `outcome_unknown` query episodes at startup reconciliation only for
     connectionless `host_local_projection` `conversation.message_references` (`none |
     local_process` egress) after verifying the archive event, **at least one** completed text
     embedding (`started == completed`), and **zero multimodal embedding events**.

### 5. Watermarked 256-Claim Cursor Pagination, Shell Freshness, Digests, and `0.1.0` Scope

- **Paged neighborhood snapshots and Shell freshness:** Whole-conversation focus evaluates all
  completed eligible turns (`ADR-010`), capping results at `256` claims delivered in POST-body-only
  (`Cache-Control: no-store`) pages of `1..24` (`spatial.semantic_neighborhood.v2` over
  `relevance.query.v1` for messages; HTTP projection `spatial.semantic_record_neighborhood.v2` over
  `spatial.semantic_record_neighborhood.rank.v2`, with `0.1.0` server composition serving domain
  records through `/api/v1/relevance-federations/query`). Process-local
  `SpatialSemanticPageCursorStore` signs non-authorizing `sp2.*` cursors (`300s` TTL, `<= 128`
  snapshots) with an ephemeral 32-byte HMAC secret binding caller, lane, home, focus, conversation
  watermark, candidate watermark, and provider coordinate, returning **HTTP `409`** on **both**
  stale watermarks and expired/evicted cursors. The Shell exposes `unavailable | current |
  refreshing | degraded`, disabling stale-item navigation, revoking media object URLs on
  invalidation, and keeping the linear transcript unconditionally usable (`ADR-017`).
- **Digest canonicalizers and `0.1.0` multi-tenant scope:** Route, request, federation, multimodal
  vector-space, and focus-batch digests use `branespace.canonical_json.v1` (`sha256:`; `ADR-002`);
  scoped maintenance/embedding grants use `scoped_authority_scope_digest` (`sha256:`; `ADR-004`);
  `FeedbackCommand.assessment_id` uses `uuid5(NAMESPACE_URL, "branespace:feedback:v1:" +
  json.dumps(..., ensure_ascii=False))`; and page cursors use ephemeral `sp2.*` HMAC-SHA256. In
  `0.1.0`, although relevance ports accept `PrincipalScope` and contracts carry
  `privacy_scope_digest` and `tenant_scope_digest`, all spatial, federation, and feedback HTTP
  surfaces admit `local.http` / `local.node.operator` personal-node requests only (`managed.http`
  exposes zero relevance routes today), preserving `PrincipalScope`-parameterized ports and
  `authority_local_provider` as clean future multi-principal cloud seams.

## Consequences

Conversations and domain records project into authority-watermarked, multimodal spatial
neighborhoods using ordinal fusion, PostgreSQL/Oracle 2-slot vector serving, and proof-gated
recovery without polluting canonical graph truth or leaking query material across unapproved egress.
