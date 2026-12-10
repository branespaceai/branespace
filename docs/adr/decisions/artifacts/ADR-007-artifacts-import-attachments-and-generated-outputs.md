# ADR-007: Content-Addressed Artifacts, Import, Turn Attachments, and Generated Outputs

Date: 2026-12-09

## Status

Accepted

Consolidates the six-layer content-addressed artifact brane model, physical `ObjectStore` port
separation, trusted local and managed artifact import, verified turn input attachments and just-
in-time model disclosure, atomic turn-generated artifact publication, and deterministic bounded
next-turn conversation artifact context. Cross-references refer to the consolidated `ADR-001`
through `ADR-020` decision corpus.

## Context

Users and agents import documents and media, attach exact file versions to conversation turns,
preview files locally in workspace apps (`ADR-019`), generate files and native images during
Runs (`ADR-013`, `ADR-014`), and carry relevant files across multi-turn conversations (`ADR-010`).
Storing large binaries as SQL BLOBs, embedding filesystem paths or cloud URIs in events, merging
local file preview with external model egress, or publishing partial turn outputs on failure
would corrupt canonical history and break portability across personal desktop nodes, enterprise
cloud VMs, and offloaded compute sandboxes (`ADR-001`, `ADR-015`).

## Decision

### 1. Six-Layer Materiality Model, Canonical Graph, and `ObjectStore` Port

Branespace separates six orthogonal artifact layers stewarded inertly by
`ai.branespace.core.artifacts` (`ADR-002`):

1. **`core.artifact`:** stable semantic identity of a material artifact (with no kernel subtypes
   and no hidden mutable "current version" pointer).
2. **`core.artifact.version`:** durable immutable content-state brane.
3. **`ObjectId`:** exact lowercase 64-hex SHA-256 content-addressed byte identity.
4. **Canonical lineage relations:** `core.artifact.has_version` (`artifact` -> `version`) and
   `core.artifact.has_content_object` (`version` -> `ObjectId`; direct `artifact` -> `ObjectId`
   remains valid only where no version claim is made).
5. **Contextual usage roles:** turn inputs, Run-acquired files (`ADR-014`), turn-generated
   outputs, local app previews (`ADR-019`), and domain-record attachments (`ADR-008`).
6. **Derived semantic projections:** embeddings, chunks, summaries, and spatial thumbnails
   (`ADR-009`, `ADR-012`), which bind exact `(artifact_id, artifact_version_id,
   content_object_id)` lineage without mutating canonical artifacts and remain non-authoritative
   and rebuildable (ordinary artifact imports and writes never synchronously invoke embedding or
   external egress).

Every `core.artifact` commits `ADR-004` private `resource_ownership` (`PrincipalScope`) inside
its creation transaction. Permanently deleting an archived conversation (`ADR-010`) removes
conversation, turn, and message records and turn-attachment grouping relations, **never**
independently owned `core.artifact` or `core.artifact.version` branes or shared `ObjectStore`
bytes.

Kernel ports strictly separate **`ObjectStore`** (`put`, `get`, `inspect`, `exists` keyed solely
by `ObjectId` SHA-256 and `size_bytes`) from **`StructuredContentStore`** (UTF-8 JSON brane
bodies stored transactionally in the selected `ADR-001` SQL database). **Zero filesystem paths,
inodes, bucket URIs, or provider upload handles ever enter `ObjectId`, branes, relations, or
events.** Unreferenced `ObjectStore` bytes carry zero canonical truth until the database
transaction committing their branes, relations, and `resource_ownership` succeeds. Keeping byte
custody behind `ObjectStore` (`LocalObjectStore` on personal nodes, managed service storage on
`ADR-016` servers, and future remote object stores or `ADR-015` remote sandbox output ingestion)
preserves identical kernel truth across local and cloud deployments.

### 2. Bounded Local and Managed Private Artifact Import

`kernel.artifacts.import` (`local.cli`, `local.http`, and separately authorized `ADR-016`
`managed.http`) validates inputs **before** writing bytes:

- content length `0 .. 16,777,216` bytes (**`16 MiB`**);
- `display_name`: `1..255` UTF-8 bytes, NFC-normalized, printable, unpadded, containing no `/` or
  `\` anywhere and never equal to `"."` or `".."`; and
- `media_type`: `3..127` ASCII characters matching parameter-free `type/subtype` (imports
  lowercase and default to `application/octet-stream`; generated outputs reject uppercase with no
  default).

`display_name` and `media_type` are non-canonical operation metadata (never executable trust,
format sniffing, or archive expansion; CLI imports open regular files with `O_NOFOLLOW` and
pre/post `fstat` stability checks). In `0.1.0` local and managed disk custody, `ObjectStore.put`
executes inside the database writer transaction alongside `core.artifact`,
`core.artifact.version`, `has_version`, `has_content_object`, and `ADR-004` `resource_ownership`
to serialize against concurrent deletion (future remote cloud `ObjectStore` backends must stage
uploads outside SQL transactions per `ADR-001` §5.1 using explicit staging and garbage-collection
reconciliation). HTTP imports use a bounded binary metadata-plus-payload envelope without
multipart or base64 bloat, hashing metadata and `content_object_id` rather than raw bytes
(`local.http` reserves and completes process-`authority_scope` idempotency across separate
transactions, whereas `managed.http` commits principal/history-scoped receipts inside the creation
transaction and never auto-uploads local files on context join). Managed private retrieval proves
service, history, membership, `PrincipalScope` ownership, and `artifact -> version -> content`
lineage before bounded byte access (`ObjectId` and conditional headers never bypass checks;
responses set `Cache-Control: no-store`). Duplicate idempotent calls re-verify committed graph and
object state; uncertain database commits surface `outcome_unknown` (`ADR-001`) without automatic
retry. Importing an artifact never attaches it to a turn or grants model, tool, or computer
access.

### 3. Verified Turn Attachments, Local Preview Separation, and Just-in-Time Model Disclosure

Text-only `model.infer.v1` and `agent.run.request.v1` remain immutable; attachment-capable Runs
bind `model.infer.contextual.v1` (and additive `ADR-014` contextual-tool variants, keeping system
instructions separate so untrusted artifact bytes never promote to instructions). Turn
submissions carry **selectors only** (never raw bytes or host paths), bounded to **at most `8`
artifacts, `16 MiB` per artifact, and `16 MiB` aggregate** with non-empty (`> 0` byte) content,
unique positions, and unique `artifact_version_id` values (`bool(attachments) ==
attachment_egress_confirmed` is sealed at acceptance).

Before turn acceptance (`ADR-010`), Core verifies `PrincipalScope` ownership, canonical
`artifact -> version -> content_object` lineage, and exact `ObjectStore` byte size, committing
two-participant `core.conversation.turn.input_artifact_version` `(turn, artifact_version)`
relations and full four-identity attachment metadata on `kernel.conversation.turn.accepted`
(Run-acquired non-empty files via `ADR-014`'s critical computer-acquisition capability record
four-participant `core.conversation.turn.acquired_artifact_version` `(turn, artifact, version,
content)` relations under separate read and model-disclosure approvals, sharing the same
cumulative `8`-artifact / `16 MiB` Run bound and excluded from automatic history discovery).
Presenting or acquiring a conversation file version for local Shell preview (`ADR-019`) keeps its
bytes strictly outside model input unless model-disclosure authority is separately satisfied.

Only after worker claim and fresh database reads of current runtime, binding, leaf-model grant,
scoped context-egress grant, turn state, and artifact ownership (`ADR-001` §5.3, `ADR-004`) does
Core read bounded bytes from `ObjectStore` into transient operation-scoped memory (never passing
`ObjectStore` handles or paths to plugins or persisting bytes in events, traces, or errors).
Providers validate modality support before dispatch: pre-dispatch rejections (unsupported media,
malformed UTF-8, or oversized prompts—including bounded local strict-UTF-8 `text/*` serialization
lanes that reject oversized, binary, or malformed inputs before connection access) return
sanitized `request_rejected` (`ADR-002`) without truncation, whereas post-dispatch failures become
`outcome_unknown` without retry. When a selected model lacks vision (by capability metadata or
explicit pre-generation modality rejection—never validation/auth errors, partial outputs, or
uncertain outcomes), the provider may continue **at most once** on that same bound model,
instructions, and tools (revalidating connection and model revision before re-send) with images
omitted and explicitly noted as missing in model context under `ADR-009`'s measured digest-bound
request while the turn retains its original attachments.

### 4. Atomic Turn-Generated Outputs and Deterministic Next-Turn Context

Agent engines and tools produce output drafts in memory, in a Core-owned sequential turn output
workspace (`ADR-013`), or as validated Run-scoped native images (`ADR-014`) without receiving
`ObjectStore`, database, or arbitrary host-filesystem write handles. Completed turns admit **at
most `4` generated artifacts** with unique valid `display_name` and `media_type` values under a
two-tier size bound:

- **Generic engine and output-workspace drafts:** `0 .. 786,432` bytes (`768 KiB`) per file (with
  canonical padded RFC 4648 base64 `<= 1,048,576` ASCII chars where base64-framed) and `<= 2 MiB`
  aggregate.
- **Validated native-image drafts (`ADR-014` `image.generate.v2`):** `1 .. 8,388,608` bytes
  (`8 MiB`) per image (`768 KiB` for historical `v1`), combinable with generic drafts up to `4`
  total artifacts and a **`16 MiB` aggregate publication ceiling** without widening generic draft
  limits.

Output publication is strictly **all-or-none**: any invalid draft or bound overrun fails the Run
without salvaging partial text, parsing Markdown/data URLs into artifacts, or retrying. Validated
payloads write to `ObjectStore` first and commit in **one** completion transaction creating each
artifact graph and `resource_ownership`, three-participant
`core.conversation.turn.generated_artifact_version` `(turn, artifact, version)` relations, the
assistant message, and metadata-only `kernel.conversation.turn.completed` (fenced on cancellation;
uncertain commits become `outcome_unknown`).

For active conversations, the Web Shell (`ADR-017`) deterministically computes next-turn default
artifact candidates (`conversation.turn.artifact_context_selection.v1`) from completed turns'
eligible `input_artifact_version` and `generated_artifact_version` items: deduplicated by
`artifact_version_id`, admitting unsent newly attached files first and filling remaining `8`-
artifact / `16 MiB` capacity with the newest eligible completed versions (failing closed to zero
prior files if the session projection is incomplete, and exposing disposable per-next-turn
**Don't use** transcript exclusions without mutating history). Core revalidates the submitted
selector tuple at turn acceptance—with zero ambient server-side file discovery—under persistent
conjunctive scoped conversation-context egress grants (`ADR-004`, `ADR-010`; retired
`conversation_artifacts.*.v1` profiles are barred from new runtime registration or binding and
remain reserved strictly for historical readback validation).

## Consequences

Binary and document materiality remains content-addressed, path-free, owner-scoped, and uniform
across all five SQL engines and pluggable `ObjectStore` backends, unifying import, contextual
attachments, local preview isolation, and all-or-none output publication into one cohesive four-
part artifact lifecycle while retiring superseded transitional conversation-artifact profiles.
