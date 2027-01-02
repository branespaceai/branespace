# Architecture Decision Register

This file is the authoritative entry point and governance policy for Branespace
architecture decisions. ADR numbers preserve durable domain ownership; they are
not a chronological progress counter, and implementation slices or bugfixes do
not each allocate a new ADR.

## Authority Model

- The durable decision in an `Accepted` ADR is architecture authority until it
  is explicitly amended or superseded.
- A `Proposed` ADR is review material only. It cannot authorize implementation,
  production activation, migration, or external-plugin eligibility.
- The Current Decision Spine below is the sole navigation surface for active
  decisions. Every current `Accepted` ADR appears in that spine; `Proposed`
  ADRs appear in `## Proposed Decisions` until accepted or rejected.
- Implementation sequences, tests, release pins, and acceptance evidence prove
  conformance at a point in time. They do not accept or amend architecture.
- Wire schemas live once in executable Python or JSON Schema contracts, and
  conformance vectors live once under `tests/fixtures/`. Do not create markdown
  companion dumps (`docs/adr/companions/`) or prose-grepping `self.assertIn`
  architecture tests that lock English markdown phrasing.

## Reading Workflow

1. Read this register before opening individual ADRs.
2. Locate the governing Current Decision Spine anchor(s) for the boundary being
   changed.
3. Confirm each target ADR's `Status` (`Accepted`).
4. Read only the task-specific anchors needed for the affected boundary.
5. Treat design specs, rollout plans, audits, and historical release documents
   as point-in-time evidence, never permission to bypass a current invariant.

## Status Vocabulary

Every numbered ADR uses exactly one of these values as the first non-empty line
under `## Status`:

- `Proposed`: under review; no implementation authority.
- `Accepted`: current architecture authority, subject to explicit amendment.
- `Superseded`: retained decision text whose governing meaning was replaced.
- `Rejected`: considered and deliberately not adopted.

Do not invent compound statuses such as `Partially Accepted`, `Implemented`, or
`Accepted Candidate`, and never embed `[Proposal]` rules inside an `Accepted`
ADR. Allowed transitions are `Proposed -> Accepted`, `Proposed -> Rejected`,
and `Accepted -> Superseded`.

## New ADR Admission Gate

Prefer updating an existing domain anchor in place whenever a change refines
that domain's durable boundary. A new numbered ADR (starting at `021`) is
justified only when every answer is concrete:

1. **Concrete pressure:** Does a real consumer or implementation force the
   choice now rather than merely making it imaginable?
2. **Durability:** Does it establish or change long-lived ownership, trust,
   authority, canonical truth, persistence, a cross-boundary contract, a public
   identity, a package boundary, or state-machine semantics?
3. **Alternatives:** Are at least two materially different viable choices,
   including deferral, worth recording with their tradeoffs?
4. **Novelty:** Is the decision genuinely orthogonal to all twenty existing
   domain anchors rather than a clarification or bounded amendment to one?
5. **Stability:** Is the choice independent of one endpoint, fixture, helper
   query count, implementation phase, test matrix, or release gate?
6. **Ownership:** Are the governing anchors, affected contracts, owner, and
   precedence effect known precisely?

If any answer is no or unknown, write a non-authoritative design specification
or implementation plan instead.

## Document Placement And Complexity Budget

Numbered decisions live by domain under `docs/adr/decisions/<domain>/`. Keep
`docs/adr/` free of root-placed ADRs, redirect stubs, companion directories, or
duplicate legacy maps:

| Document | Purpose | Authority |
| --- | --- | --- |
| `docs/adr/decisions/<domain>/ADR-NNN-*.md` | Durable domain architecture choice, invariants, and tradeoffs | According to ADR status |
| `docs/vision/VISION.md` | Enduring product why, north star, and engineering philosophy | Informative; ADRs govern concrete boundaries |
| Design specs, plans, audits, release records | Exploration, sequencing, verification, and historical evidence | Non-authoritative |

- One ADR owns one coherent architectural domain (`~150–320` lines), never per-
  helper SQL snapshot counts, internal class layouts, or JSON vector dumps.
- Rewrite updated sections cleanly in place rather than stacking reverse-
  chronological `Amended on YYYY-MM-DD` patch diaries in `## Status` or here.
- Require a second concrete consumer before generalizing a reusable kernel
  abstraction unless a security invariant makes earlier generalization
  unavoidable.
- Any Core database DDL or schema change requires explicit architect review by
  the repository owner before implementation.

## Current Decision Spine

The `Former IDs` column maps all 89 pre-consolidation ADR numbers (including
frozen `ADR-NNN` strings embedded inside digest-pinned `plugin.json` contracts
or historical docstrings) to their current domain anchor. Exact pre-cutover
files remain preserved in Git at annotated tag `adr-baseline-2026-12-post-0.1.0`
(`d880a9dddc3efe3ed6d01c2a036ba4aafcf2361f`).

| Anchor | Domain | Title & Governed Boundary | Former IDs |
| --- | --- | --- | --- |
| [ADR-001](decisions/substrate/ADR-001-storage-substrate-and-event-ledger.md) | `substrate` | Storage Substrate, Native Setup Admission, Canonical Event Ledger, and Multi-Engine Persistence (`SQLite`, `PostgreSQL`, `MySQL`, `Oracle`, `SQL Server`) | `001, 002, 175` |
| [ADR-002](decisions/substrate/ADR-002-kernel-membrane-contracts-and-runtime-binding.md) | `substrate` | Kernel Interaction Membrane, Capability Contract Packages, and Runtime Binding | `004, 016, 064, 097, 117, 139` |
| [ADR-003](decisions/substrate/ADR-003-operational-failures-statistics-and-notifications.md) | `substrate` | Operational Observability: Failures, Native Statistics, and Notifications | `167, 168, 169` |
| [ADR-004](decisions/governance/ADR-004-principals-policy-construction-and-scoped-authority.md) | `governance` | Principals, Capability Policy Pipeline, Construction Operators, and Scoped Authority | `010, 023, 028, 034, 079, 124, 141, 173` |
| [ADR-005](decisions/governance/ADR-005-settings-connections-secrets-and-oauth.md) | `governance` | Settings, Connections, Secret Vault Custody, and OAuth Lifecycle | `003, 074, 160` |
| [ADR-006](decisions/extensions/ADR-006-plugin-supply-chain-staging-and-activation.md) | `extensions` | Plugin Supply Chain, Registry Compatibility, Acquisition, Bundled Provider Replacement, Setup Eligibility and Managed Instruction-Only Skills | `007, 008, 012, 013, 118, 129, 130, 165, 176` |
| [ADR-007](decisions/artifacts/ADR-007-artifacts-import-attachments-and-generated-outputs.md) | `artifacts` | Content-Addressed Artifacts, Import, Turn Attachments, and Generated Outputs | `065, 132, 136, 144, 145` |
| [ADR-008](decisions/domain_records/ADR-008-domain-records-authority-modes-and-presentations.md) | `domain_records` | Plugin Domain Records, Dataset Authority Modes, and Host Presentations | `150, 151, 152, 154, 158` |
| [ADR-009](decisions/models/ADR-009-model-capabilities-providers-catalogs-and-embeddings.md) | `models` | Model Capabilities, Provider Adapters, Registry-Reviewed Provider Updates, Account Catalogs, Local Model Guidance, and Embedding Targets | `071, 081, 115, 128, 131` |
| [ADR-010](decisions/conversations/ADR-010-conversations-turns-compaction-provenance-and-activity.md) | `conversations` | Conversations, Durable Turns, Context Compaction, Provenance, and Live Activity | `088, 095, 103, 105, 134, 137, 138, 143` |
| [ADR-011](decisions/memory/ADR-011-plugin-owned-memory-recall-observation-and-forget.md) | `memory` | Plugin-Owned Memory: Recall, Observation, Revectorization, and Logical Forget | `120 (Rejected), 121, 149` |
| [ADR-012](decisions/relevance/ADR-012-federated-relevance-spatial-projections-and-indexing.md) | `relevance` | Federated Semantic Relevance, Spatial Projections, Feedback, and Indexing | `140, 155, 156, 157, 161, 166` |
| [ADR-013](decisions/agents/ADR-013-agent-execution-runtime-workers-and-saved-profiles.md) | `agents` | Agent Execution Runtime, Worker Custody, and Unified Saved Profiles | `116, 123, 127, 135, 147` |
| [ADR-014](decisions/agents/ADR-014-agent-tool-broker-mcp-media-and-files.md) | `agents` | Unified Agent Tool Broker: Typed Tools, Remote MCP, Scoped Approvals, Native Media/Search, and Files | `148, 159` |
| [ADR-015](decisions/computer/ADR-015-supervised-computer-execution-and-selection.md) | `computer` | Supervised Computer Execution, Trusted-Host Authority, and Profile Selection | `122, 163` |
| [ADR-016](decisions/surfaces/ADR-016-inbound-surfaces-http-managed-and-channels.md) | `surfaces` | Inbound Network and Messaging Surfaces: Local HTTP, Managed Service, and Channels | `005, 040, 170, 174` |
| [ADR-017](decisions/surfaces/ADR-017-web-shell-topology-proxy-and-browser-binding.md) | `surfaces` | Web Shell Topology, Loopback Proxy, and Browser-Profile Cryptographic Binding *(desktop packaging in `ADR-018`)* | `006, 042, 126, 162` |
| [ADR-018](decisions/surfaces/ADR-018-supervised-runtime-generations-onboarding-and-packaging.md) | `surfaces` | Supervised Runtime Generations, Bundled Catalog and Registry-Reviewed Onboarding Updates, Desktop Package Custody, Windows Desktop Experience and Linux Repository Continuity | `133, 142 (Proposed, retired), 146, 164` |
| [ADR-019](decisions/surfaces/ADR-019-sandboxed-plugin-views-and-workspace-bridge.md) | `surfaces` | Sandboxed Plugin Application Views and Host-Mediated Workspace Bridge | `153` |
| [ADR-020](decisions/agents/ADR-020-profile-routing-schedules-and-response-gates.md) | `agents` | Pre-Execution Profile Routing, Plugin Schedules, and Response Construction Gates | `125, 171, 172` |

## Proposed Decisions

None. Every `Proposed` ADR must be listed here in the same change that creates
it and removed in the same change that accepts or rejects it.

## Baseline Lineage And Maintenance

- **Post-`0.1.0` Gate 1 consolidation (`2026-12-10`):** Collapsed 89 numbered
  ADRs (`87` Accepted, `1` Proposed, `1` Rejected), `LEGACY-MAP.md`, and 10
  normative companions (`52,787` lines across `101` files) into the 20 pure
  `Accepted` domain anchors `ADR-001` through `ADR-020` without changing
  runtime behavior or released `0.1.0` contract digests. Pre-cutover files are
  preserved at annotated tag `adr-baseline-2026-12-post-0.1.0` (commit
  `d880a9dddc3efe3ed6d01c2a036ba4aafcf2361f`); earlier pre-release baselines
  remain at `adr-baseline-2026-07-12` (`86a44c6432199c0c9d1a909e9f02d132ace6ff60`)
  and `docs-baseline-2026-08-13` (`f9bac48b8003e2ecd1d6bd9d368b999471f7fd6b`).
- **Next eligible number:** `021` (allocate only when all six admission-gate
  questions pass).
- **Maintenance checklist:** When accepting, amending, or superseding an ADR,
  update the Current Decision Spine, executable structural invariants, and
  active documentation references in the same change.
