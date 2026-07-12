# Architecture Decision Register

This file is the authoritative entry point and governance policy for
branespace architecture decisions. ADR numbers preserve decision history; they
are not a progress counter and do not imply that every implementation slice
needs a new decision.

## Authority Model

- The durable decision in an `Accepted` ADR is architecture authority until
  explicitly amended or superseded. Its implementation sequence, test result,
  production pin, and "next step" narration are evidence from that point in
  time, not a permanent roadmap.
- A `Proposed` ADR is review material only. It cannot authorize implementation,
  production activation, migration, or external-plugin eligibility.
- The Current Decision Spine below is the default navigation surface. It names
  governing anchors, not every accepted supporting decision.
- Task-specific accepted ADRs remain authoritative even when they are not on
  the spine. Reach them from a governing anchor, code ownership, or an explicit
  amendment reference.
- Files under `docs/superpowers/specs/` and `docs/superpowers/plans/` are
  supporting evidence, not architecture authority, unless an Accepted ADR
  explicitly names one exact file as its normative companion.
- Test results, implementation commits, and cross-repository acceptance prove
  conformance only. They do not accept or amend architecture.

## Reading Workflow

1. Read this register before opening individual ADRs.
2. Start from the relevant Current Decision Spine anchor.
3. Read the target ADR's `Status` section.
4. Follow every explicit `Amended by`, `Extended by`, or `Superseded by`
   reference before treating older prose as current.
5. Read only the task-specific supporting ADRs needed for the affected
   boundary. Do not read the corpus as a chronological implementation manual.
6. Treat historical rollout descriptions as evidence of what a slice proved,
   not permission to bypass a later gate.

## Status Vocabulary

Every ADR uses exactly one of these status values as the first non-empty line
under `## Status`:

- `Proposed`: under review; no implementation authority.
- `Accepted`: its durable decision is current architecture authority, subject
  to explicit amendments.
- `Superseded`: retained history whose decision is no longer current.
- `Rejected`: considered and deliberately not adopted.

Implementation state, test results, production eligibility, and external pins
are evidence recorded separately from status. Do not invent compound statuses
such as `Partially Accepted`, `Implemented`, or `Accepted Candidate`.

Allowed transitions are `Proposed -> Accepted`, `Proposed -> Rejected`, and
`Accepted -> Superseded`. An Accepted ADR never moves back to Proposed.

## New ADR Admission Gate

A new ADR is justified only when every answer below is concrete:

1. **Concrete pressure:** Does a real consumer or implementation force the
   decision now rather than merely making it imaginable?
2. **Durability:** Does it establish or change long-lived ownership, trust,
   authority, canonical truth, persistence, cross-boundary contracts, public
   identities, package boundaries, or state-machine semantics?
3. **Alternatives:** Are there at least two materially different viable choices,
   including deferral, whose tradeoffs need a durable record?
4. **Novelty:** Can the change be expressed honestly as a clarification,
   localized amendment, or non-normative builds-on note for an existing ADR?
   If yes, do not allocate a new number merely for linkage.
5. **Stability:** Is the decision known independently of one endpoint, fixture,
   implementation phase, test matrix, provider, or rollout sequence?
6. **Ownership:** Can the author name the affected governing ADRs, stable
   contracts, owner, and supersession/amendment effect precisely?

If any answer is no or unknown, write a design/feasibility specification or an
implementation plan. Do not create an ADR to make uncertainty appear settled.

The following are not ADRs by themselves:

- implementation plans or commit sequences;
- tests, fixtures, smoke paths, dogfood gates, and release pins;
- audit completion or consistency-review evidence;
- CLI, HTTP, or UI exposure of already accepted service semantics;
- field-level schemas, canonical vectors, error-code catalogs, and acceptance
  matrices;
- documentation corrections and terminology fixes; or
- a decision to defer work without choosing a durable boundary.

Any of those may reveal a real architecture decision. The ADR records that
decision, not the surrounding rollout work.

## Document Placement

Use the smallest fitting document:

| Document | Purpose | Authority |
| --- | --- | --- |
| ADR | Durable architecture choice and tradeoffs | According to ADR status |
| Normative companion spec | Exact schemas, algorithms, limits, and vectors named by one ADR | Only through its Accepted ADR |
| Design or feasibility spec | Exploration, alternatives, unresolved questions | Non-authoritative |
| Implementation plan | Ordered code, migration, and verification work | Non-authoritative |
| Audit report | Findings, reconciliation evidence, and follow-up backlog | Non-authoritative |
| Product/architecture overview | Current orientation and north-star constraints | Informative unless another project rule says otherwise |

Non-authoritative supporting-document placement conventions are described in
`docs/superpowers/README.md`. They do not create architecture authority.

Prefer no normative companion. Permit at most one when exact schemas, limits,
or acceptance matrices would obscure the decision. It must be incorporated by
one closed `Normative companion: docs/superpowers/...` line in `Status`, inherit
the ADR's status, introduce no independent architecture decision, and must not
create a companion chain.

## Amendment Semantics

- **Clarification:** explains existing accepted meaning without changing
  behavior. Update the existing ADR with a dated note; do not allocate a new
  ADR.
- **In-place amendment:** corrects one bounded rule but does not independently
  pass the new-ADR admission gate. Update that ADR with a dated note naming the
  old and new rule and the reason; do not disguise a new architecture choice as
  a correction.
- **Cross-ADR amendment:** a new decision changes a bounded part of an accepted
  decision. Both ADRs name the exact changed rule. The newer ADR declares its
  targets on one closed `Amends: ADR-NNN, ADR-NNN` line in `Status`; vague
  statements such as "updates earlier ADRs" are insufficient.
- **Supersession:** replaces the old decision's governing meaning. Mark the old
  ADR `Superseded`, name its replacement, and retain the file unchanged except
  for status/precedence metadata.
- **Builds on:** informative context only. Record it in the newer ADR without a
  reciprocal status note.

Existing `Extended by` notes remain historical metadata. Do not add new ones:
if readers must follow the extension to interpret old policy, it is an
amendment; otherwise it merely builds on the old decision.

Use supersession rather than a growing amendment stack when a reader would
need to disregard a substantial part of the older decision. Proposed
ADRs name their intended amendment targets in the proposal itself. Do not add
reciprocal proposal notes to Accepted ADRs: add reciprocal metadata atomically
when the proposal becomes Accepted, or leave the accepted corpus unchanged
when it becomes Rejected.

## Complexity Budget

- One ADR owns one coherent architecture decision, not one development step.
- Keep the decision, alternatives, boundary, and consequences in the ADR.
  Move field catalogs, digest DAGs, exhaustive algorithms, test vectors, and
  rollout sequences to one named companion or plan.
- A new ADR should normally stay under roughly 300 lines. This is a review
  signal, not a formatting game: an overlong ADR must justify why its detail is
  architectural and cannot move to a companion.
- Crossing 400 lines requires explicit architecture-review justification and a
  deliberate check that mechanical detail has been removed.
- Do not create one independently versioned identity for every nested evidence
  fragment. An identity is independent only when it crosses a boundary,
  receives independent policy/authority, is durably referenced independently,
  evolves independently, or is externally verified independently.
- Do not generalize from one provider family, one fixture, or one operation.
  Require a second concrete consumer when claiming a reusable kernel
  abstraction unless a security invariant makes earlier generalization
  unavoidable.

## Current Decision Spine

The spine is a bounded navigation map. Every ADR named here is Accepted.
Supporting decisions remain available through their references and affected
code, but they are not default reading for unrelated work.

```text
kernel foundations
ADR-001 -> ADR-002 -> ADR-003 -> ADR-004 -> ADR-005

plugin lifecycle, runtime, and inter-plugin contracts
ADR-007 -> ADR-008 -> ADR-012 -> ADR-016 -> ADR-063 -> ADR-064 -> ADR-097
        -> ADR-117 -> ADR-118

capability execution
ADR-028 -> ADR-029 -> ADR-031 -> ADR-033 -> ADR-035

permission and command authority
ADR-009 -> ADR-010 -> ADR-023 -> ADR-046 -> ADR-053

local surfaces
ADR-005 -> ADR-040 -> ADR-042

artifact substrate
ADR-065 -> ADR-067 -> ADR-068 -> ADR-069

connections and secrets
ADR-003 -> ADR-074 -> ADR-075 -> ADR-076 -> ADR-078

model inference
ADR-071 -> ADR-072 -> ADR-073 -> ADR-079 -> ADR-080 -> ADR-081 -> ADR-115

agent runtime
ADR-115 -> ADR-116

conversation truth
ADR-088 -> ADR-089 -> ADR-091 -> ADR-103

context ownership and assembly
ADR-095 -> ADR-096 -> ADR-098 -> ADR-101

conversation provenance
ADR-105 -> ADR-108 -> ADR-111
```

ADR-115 is authoritative for the separation between bounded composite model
providers and durable agent runtimes. Jobs, Runs, Moves, and agentic
orchestration do not belong inside `model.infer`.

ADR-116 is authoritative for the first accepted bounded `agent.run` profile
and for the separation between kernel-owned typed role contracts and
plugin-owned agent, memory, tool, and computer-resource implementations. Its
single-Move cardinality is a conformance proof, not the general runtime
architecture. External production eligibility is limited to agentic-engine
commit `a6c2c596e9857c272990d7e3569cc16b86909e1f` against its exact accepted Core
pin and unchanged profile.

ADR-117 and ADR-118 are authoritative for inert source capability-contract
packages, runtime artifact revisions, verified-byte loading, and provider
contract sidecars. These are identity facts, not trust, semantic conformance,
routing, authority, or binding.

## Historical Rollout And Evidence Index

The following Accepted files retain any durable constraints in their Decision
sections, but their probe, rollout, audit, smoke, or proof objective is complete.
They are not a current roadmap and are intentionally absent from the default
spine:

- temporary probes and rollout fixtures: ADR-022, ADR-025, ADR-026, ADR-043,
  ADR-045, ADR-049, ADR-051, ADR-052, ADR-056, ADR-059, ADR-060, and ADR-062;
- completed boundary audits: ADR-061 and ADR-070;
- provider smoke paths: ADR-085 and ADR-087; and
- historical delegated runtime proof seam: ADR-114, whose current constraints
  are supplied by its explicit amendment metadata.

This index changes no ADR status. It prevents transient evidence from being
mistaken for current architecture while preserving accepted historical
decisions until an evidence-backed consolidation can supersede them honestly.

## Proposed Decisions

- ADR-119: exact operation connection binding and agent-role deferral. It is
  review material only and is not part of the Current Decision Spine. The
  proposal adds only a host-gated deterministic exact-connection proof and
  leaves generalized role admission, trust, production dispatch, memory, and
  computer-resource contracts deferred. Its proposed companion is
  `docs/superpowers/specs/2026-07-11-exact-operation-connection-binding-boundary.md`.

Every Proposed ADR must appear in this section. Accepted, Rejected, or
Superseded decisions must be removed from it in the same change that updates
their status.

## Consolidation And Maintenance

Do not delete, renumber, or rewrite historical decisions to make the sequence
look cleaner. Reduce cognitive load through explicit status, a bounded spine,
and verified supersession.

A subsystem needs a consolidation review when any of these is true:

- understanding one current invariant requires following more than five ADRs;
- one ADR has accumulated three or more semantic amendments;
- rollout, smoke, audit, or surface-specific ADRs dominate the chain; or
- a milestone closes and its implementation sequence is no longer useful as
  active architecture.

A consolidation review does not automatically create another ADR. First
reconstruct current behavior from accepted decisions and tests. Create one
consolidating ADR only when it can state a smaller verified current contract
and explicitly supersede the replaced chain. Historical files remain in place.

Run a read-only spine and consolidation review before each milestone transition
or after ten newly Accepted ADRs, whichever comes first. A clean review creates
no new file.

When accepting, amending, or superseding a decision:

- update every affected ADR's precedence metadata;
- update the Current Decision Spine and Proposed Decisions sections;
- keep implementation evidence out of `Status` unless it is needed to explain
  current eligibility;
- update or name the exact normative companion;
- add tests for executable invariants; and
- run the ADR corpus structural checks.

## Consistency Audits

The 2026-07-10 full-corpus architecture cross-check is recorded at
`docs/superpowers/specs/2026-07-10-adr-consistency-audit.md`.

The 2026-07-12 governance and maintainability audit is recorded at
`docs/superpowers/specs/2026-07-12-adr-governance-and-corpus-maintainability-audit.md`.

Audits update a prior report or add a dated audit report. They do not allocate
an ADR number merely to record that review occurred.
