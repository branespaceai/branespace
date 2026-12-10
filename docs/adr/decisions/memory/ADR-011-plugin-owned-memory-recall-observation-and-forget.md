# ADR-011: Plugin-Owned Memory: Recall, Observation, Revectorization, and Logical Forget

Date: 2026-12-09

## Status

Accepted

Consolidates plugin-owned logical Memory corpora inside the selected Core database, pre-inference
Recall, post-terminal structured Observation with active-proposition suppression, shadow-generation
Revectorization, single-home OS file-lock generation pinning, keyset-paginated operator inspection,
CAS-revisioned logical Forget, and native vector-layout recovery. Cross-references refer to the
consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Long-lived personal assistants need durable semantic Memory across conversations without promoting
replaceable extraction, deduplication, ranking, or vector-generation heuristics into a Core brane
ontology. Conversely, giving a Memory plugin its own unmediated SQLite file or generic capability
dispatcher would split backup/restore atomic history across engines (`ADR-001`), leak private
propositions into canonical audit events or unapproved model egress (`ADR-004`, `ADR-009`), and
leave users unable to inspect or withdraw retained propositions safely from the Shell (`ADR-019`).

## Decision

### 1. Logical Corpus Ontology and 5-Engine Selected-Database Custody (Zero Core Memory Branes)

Memory propositions, revisions, embeddings, and forget tombstones are **not** Core `branes` or
`relations`: zero Memory brane types or relation types exist in the canonical graph. Memory
semantics belong to replaceable plugins operating over logical, provider-scoped corpus tables
managed by the selected storage adapter (`ADR-001`):

- **13 shared logical corpus tables across all five SQL engines:** `memory_corpus_scopes`,
  `memory_corpus_generations`, `memory_corpus_active`, `memory_corpus_observations`,
  `memory_corpus_retentions`, `memory_corpus_revisions`, `memory_corpus_items`,
  `memory_corpus_vectors`, `memory_corpus_forget_actions`, `memory_corpus_tombstones`,
  `memory_corpus_rebuilds`, `memory_corpus_write_fences`, and
  `memory_revectorization_job_authorizations`. **SQLite, MySQL, and SQL Server** implement these
  `13` tables only and perform **zero** native vector layout DDL.
- **5 additional native vector-layout tables on PostgreSQL and Oracle (`18` tables total):**
  `memory_native_vector_layouts`, `memory_native_vector_steps`, `memory_initial_vector_layouts`,
  `memory_initial_vector_origins`, and `memory_initial_vector_steps` (plus Oracle view
  `memory_vector_index_metadata`). Only PostgreSQL and Oracle emit native vector-layout DDL journal
  events `kernel.storage.native_vector_layout.{entered,settled}.v1` (`source =
  "kernel.storage.native_vector_layout"`).

Memory plugins own zero separate SQLite files, execute zero raw SQL, and never hold a database
transaction open across model or network I/O. Host workflows inject operation-scoped typed facets
(`MemoryCorpusContext` / `MemoryCorpusTransaction`, `MemoryManagerContext` /
`MemoryManagerTransaction`, and `MemoryRebuildTransaction` under `branespace/plugin_api/memory`)
sealed by `memory.provider_database.transaction.v1` (`read | write | maintenance`) and volatile,
non-persisted `memory.active_generation_pin.v1`. Canonical events record content-free receipts
only: `kernel.memory.operation.{intent_recorded,outcome_recorded}` (`source =
"kernel.memory.operation"`, enforcing `payload_persisted: false` and `response_data_persisted:
false`), `kernel.agent.move.memory_selection.recorded` (`source = "kernel.agent.runtime"`), `Job`
events for `memory.revectorize.v1`, `kernel.model.embedding.*` (`ADR-009`), and PostgreSQL/Oracle
`kernel.storage.native_vector_layout.*` facts.

### 2. Five Stewarded `HIGH`-Risk Contracts, Multiplicity, and Generic Invocation Exclusion

Inert non-activatable steward `ai.branespace.core.memory` (`entrypoints: {}`) owns five
`HIGH`-risk capability contracts (`ADR-002`, `ADR-004`):

1. **`memory.observe` (`memory.observe.v1`):** Post-terminal structured turn evidence (`1..64` text
   blocks, `1..32,768` chars each, `<= 8 MiB` aggregate), settling `disposition` as `retained |
   declined`.
2. **`memory.recall` (`memory.recall.v1`):** Read-only pre-inference retrieval (`0..32` text items,
   `1..8,192` chars each, `<= 1 MiB` aggregate), omitting private `memory_id`, scores, vector
   metadata, and cross-turn causal identifiers. Recalled items are untrusted data (zero ambient
   prompt subscription; empty recall triggers zero downstream disclosure, and `unavailable` is
   never conflated with `empty`).
3. **`memory.revectorize` (`memory.revectorize.v1`):** Shadow-generation rebuild (`outcome` in
   `activated | already_active`).
4. **`memory.items.query` (`memory.items.query.v1`):** Read-only keyset-paginated operator
   inspection (`Cache-Control: no-store`, `limit` `1..50`, optional `search` `1..256` chars,
   optional cursor `1..512` chars; response `0..50` `{memory_id, memory_scope_id, revision,
   retained_sequence, text}` items with integer ceiling `2^53 - 1`, `<= 1 MiB`).
5. **`memory.item.forget` (`memory.item.forget.v1`):** CAS-revisioned logical withdrawal
   (`Cache-Control: no-store`, `action_id` UUID, `memory_id`, `memory_scope_id`,
   `expected_revision` `1..2^53 - 1`), returning `forgotten | already_forgotten | not_found |
   revision_conflict | revectorization_in_progress` with zero auto-retry on `outcome_unknown`.

All five capabilities are **excluded from generic CLI and HTTP capability invocation**. Explicit
operation bindings for `memory.observe` and `memory.recall` admit `0..64` ordered provider
participants (`MEMORY_OPERATION_MAX_PARTICIPANTS = 64`), and `MemoryManagerService` accepts explicit
`provider_plugin_id` targets for sandboxed views even when multiple managers are active (single-provider
ambiguity rejection applies only to sequential Saved Profiles and unspecified-owner routes).

### 3. Causal Recall/Observe Separation, Dual-Subject Flows, and Proposition Suppression

- **Causal non-feedback:** `memory.recall` runs read-only (`mode = "read"`) over the original turn
  goal before model inference. `memory.observe` runs (`mode = "write"`) only after a known terminal
  Run outcome (`completed`, `failed`, or `cancelled`—never `outcome_unknown`; `ADR-013`) over turn
  evidence **excluding** recalled Memory blocks (`causal_exclusion_id`), preventing self-reinforcing
  recall-into-observe loops.
- **Active-proposition suppression:** During atomic retention (`retain_new`), an observing provider
  may submit `1..8` candidate propositions (`revision == 1`), each accompanied by `1..8` bounded
  equivalent wording strings (`1..8,192` chars, including the canonical proposition). Under the
  scope writer lock, the store suppresses candidates matching any active non-tombstoned item in the
  current generation without exposing prior corpus text to the plugin, and settles wholly repeated
  observations atomically as `declined` while preserving historical observations and tombstones.
- **Conjunctive flow and child-model authority:** Recall permission alone never authorizes sending
  recalled private text to a model; the originating operation must hold an active flow-scoped grant
  authorizing the exact Memory-to-agent-to-model/egress recipient (`ADR-004`, `ADR-013`). Any child
  retention inference (`model.infer.structured.v1` or legacy `model.infer.v1`) or `model.embed.v1`
  call inside Memory requires Memory's own independent active model grant (`ADR-009`), and active
  corpus generations pin an exact `model.embed.vector_space.v1` `space_digest`
  (`relevance_vector_spaces` FK; matching dimensions alone never suffices, and plugin uninstall
  preserves stored Memory corpora).

### 4. Shadow-Generation Revectorize, Logical Forget Fences, and Sandboxed Management

- **Shadow-generation rebuild and cutover:** External revectorization requires explicit local-owner
  collection-wide disclosure approval sealed into one-attempt `memory.revectorize.authority_scope.v1`
  and non-bearer `memory.revectorize.job_authorization.v1`
  (`memory_revectorization_job_authorizations`, enforcing at most **one** non-invalidated build per
  `(plugin_id, memory_scope_id)`). `memory.revectorize` revalidates authority per batch, reads
  active non-tombstoned items from `source_generation_pin`, populates shadow
  `target_generation_pin` (`building -> ready`), fences observation writes while
  `memory_corpus_write_fences.phase == "ready"`, and coordinates cutover versus cancellation under
  a shared fence to atomically swing `memory_corpus_active` (`promoted`, with no post-promotion
  rollback) or abandon (`abandoned`) without mutating source vectors.
- **Logical forget vs. active rebuilds and idempotent replay:** While a rebuild is `building` or
  `ready`, `memory.item.forget` returns `revectorization_in_progress` **without** writing a
  `memory_corpus_forget_actions` receipt so the same `action_id` retries cleanly after cutover.
  Once `forgotten`, a `memory_corpus_tombstones` row irreversibly excludes that item from `recall`,
  `items.query`, and future revectorizations without resurrecting or suppressing future distinct
  observations: replaying the **same `(plugin_id, action_id)`** returns its original recorded
  outcome (`forgotten`), whereas a **new** `action_id` targeting an already-tombstoned
  `(memory_id, expected_revision)` returns `already_forgotten`. Forget makes no forensic-erasure
  claim over historical revisions, vector blobs, or backups.
- **Sandboxed manager and host confirmation:** Custom Memory management UIs run as verified
  sandboxed plugin views across bridge versions `2`, `3`, and workspace apps (`ADR-019`, never
  `bundled-trusted` Shell code). Forget requires a **host-owned confirmation dialog** rendering
  `target.text` from the last host-validated `memory.items.query` result (never untrusted iframe
  copy) and retains up to `8` `outcome_unknown` `action_id`s **per view coordinate** for explicit
  idempotent reconciliation.

### 5. OS File-Lock Coordination, `ADR-003` Recovery, Digests, and `0.1.0` Personal Scope

- **Single-home OS file locks:** Cross-process active-generation pinning over one `BRANESPACE_HOME`
  acquires hierarchical OS file locks (`provider-<hex>.lock` before `scope-<hex>.lock`, `60s`
  timeout) under `<app_home>/runs/coordination/memory-active-generation-v2/` across modes
  `provider_shared_scope_shared` (`read`), `provider_shared_scope_exclusive` (`write`/cutover), and
  `provider_exclusive` (`maintenance`). Multi-host sharing of one `BRANESPACE_HOME` is unsupported.
- **Read-only PostgreSQL/Oracle native layout reconciliation (`ADR-003`):** Unsettled PostgreSQL or
  Oracle native vector DDL (`entered.v1` without `settled.v1` across `table | grant | index`)
  projects an `outcome_unknown` operational failure `memory_revectorization:<job_id>` admitting
  `check_memory_native_step` (`operational.recovery.inspect.v1`, `mode = "reconcile"`, CAS
  `acquisition_generation`), which probes shared scope locks non-blockingly, verifies database
  catalog settlement read-only (executing zero DDL and zero embedding calls), and appends
  `settled.v1` when catalog presence is confirmed.
- **Digest canonicalizers and `0.1.0` multi-tenant scope:** Database and generation-pin binding
  seals use `branespace.canonical_json.v1` (`sha256:`; `ADR-002`); Memory operation bindings,
  authority scopes, and revectorization job metadata/authorizations use
  `scoped_authority_scope_digest` (`sha256:`; `ADR-004`); and internal `scope_key`, `action_key`,
  and lock filenames use unprefixed 64-hex `json.dumps` SHA-256. In `0.1.0`, `MemoryCorpusOwner`
  keys solely by `(plugin_id, memory_scope_id)` with zero `PrincipalScope` columns and admits
  `local.cli` / `local.http` personal-operator origins only; multi-tenant cloud-VM Memory isolation
  requires adding `PrincipalScope` corpus partitioning and distributed lock coordination.

## Consequences

Plugins own Memory extraction, retrieval, and deduplication behind narrow typed facets while Core
enforces single-database backup/restore, 13-table (SQLite/MySQL/SQL Server) and 18-table
(PostgreSQL/Oracle) engine parity, causal recall/observe isolation, and host-confirmed logical
withdrawal.
