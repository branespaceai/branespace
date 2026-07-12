# ADR Governance And Corpus Maintainability Audit

Date: 2026-07-12

Status: Completed governance audit and approved baseline consolidation

Authority: This report is non-authoritative audit evidence. ADR governance is
defined by `docs/adr/README.md`. This report creates no ADR, accepts no proposal,
and grants no implementation or production authority.

## Scope

The audit examined:

- all numbered ADRs through proposed ADR-119;
- `docs/adr/README.md` and the active decision spine;
- amendment, extension, and supersession metadata;
- ADR size, status, numbering, dates, and references;
- supporting specifications and implementation plans; and
- project instructions in `AGENTS.md` and
  `BRANESPACE_PROJECT_BLUEPRINT.md`.

The purpose was to reduce future decision entropy without rewriting or
reclassifying accepted history speculatively.

## Baseline Inventory

At audit time:

```text
numbered ADRs                         119
Accepted ADRs                         118
Proposed ADRs                           1
Superseded ADRs                         0
Rejected ADRs                           0
ADR lines                          38,418
median ADR lines                       336
ADRs over 300 lines                     75
ADRs over 400 lines                     27
ADRs over 500 lines                      4
largest ADR lines                    1,261
explicit Amended-by notes               25
explicit Extended-by notes              27
explicit Superseded-by notes              0
supporting specifications                76
supporting implementation plans          91
supporting spec/plan lines           127,002
```

The ADR dates span 2026-06-05 through 2026-07-11. Several days produced nine,
ten, or eleven accepted ADRs. Every referenced `ADR-NNN` identity resolves to an
existing file, and numbering is currently unique.

These numbers do not prove that an individual decision is wrong. They do prove
that the repository has used ADRs simultaneously as decisions, detailed
specifications, rollout journals, audit records, smoke paths, and acceptance
evidence.

## Findings

### P1: Accepted Status Does Too Much Work

All 118 prior ADRs remain Accepted and none are Superseded. A reader cannot use
status alone to distinguish current governing anchors from implementation
history or a completed audit slice.

Accepted history must remain intact, but future work needs a bounded navigation
surface and real supersession when a decision is replaced.

Seventeen Accepted files are primarily completed probe, rollout, audit, smoke,
or proof evidence. Their durable constraints may still govern, but treating
their transient objectives as a current roadmap would be incorrect.

### P1: ADRs And Supporting Specifications Are Conflated

The median ADR is 336 lines, and 75 ADRs exceed 300 lines. Many contain exact
payload fields, endpoint shapes, acceptance matrices, test fixtures, rollout
steps, commit evidence, and production pins. Those details may be valuable, but
placing all of them in the decision record obscures the durable choice.

The 76 specs and 91 plans already provide a supporting-document layer. Their
authority was not previously stated in one visible place, creating a risk that
old feasibility prose could be mistaken for current policy.

### P2: Amendment Stacks Increase Cognitive Load

The corpus contains 25 `Amended by` and 27 `Extended by` notes but no explicit
supersession. ADR-116 alone has accumulated 16 top-level clarification,
amendment, extension, proposal, and implementation-status notes and is 1,261
lines long.

This does not justify rewriting ADR-116 during this pass. It does make that
chain a priority candidate for a later read-only consolidation analysis.

### P2: The Decision Spine Was Navigation Without Admission Rules

The register already contained a useful current spine and correctly separated
proposed ADR-119 from implementation authority. It did not define when a new
number was justified, where supporting work belonged, how status transitions
worked, or when amendment debt should trigger consolidation.

The first governance draft still placed endpoint rollout records, the
historical ADR-114 proof seam, and the temporary ADR-102 diagnostic on the
default spine. A second corpus pass reduced the spine to stable subsystem
anchors and moved completed rollout/evidence records to an explicit historical
index without changing their status.

### P2: Amendment And Sequencing Metadata Was Ambiguous

ADR-038, ADR-095, and ADR-102 used unnumbered `Amended on` notes without
distinguishing an in-place correction from a clarification. ADR-041 and ADR-079
named ADR-115 as their amender while ADR-115 did not reciprocally name them.
Several accepted bodies also used stale "next implementation" wording after
later ADRs had completed the deferred work.

The pass now distinguishes in-place from cross-ADR amendments, classifies
ADR-095 and ADR-102 as clarifications, adds exact reciprocal ADR-115 metadata,
and labels the affected ADR-076, ADR-077, and ADR-081 sequencing prose as
historical.

### P2: Normative Companion Ownership Was Not Executable

ADR-117 and ADR-118 referred to normative companion specifications without
naming exact repository paths. The intended files named those ADRs, but a
supporting file cannot confer authority on itself. The first structural checks
also did not verify companion existence, ownership, status, or layering.

ADR-117, ADR-118, and proposed ADR-119 now use one closed `Normative companion:`
line in `Status`. Their companion headers state inherited authority and exact
ownership. A dynamic test checks both directions, status agreement, one-to-one
ownership, file existence, and absence of companion chains.

### P3: Stable Structural Invariants Were Unchecked

Before this pass, no focused test protected ADR number/title equality, status
vocabulary, required core sections, reference resolution, Accepted-only spine
membership, historical-evidence exclusion, proposal registration, reciprocal
amendments, or reciprocal supersession metadata.

## Governance Changes Applied

This pass deliberately did not allocate number `120`.

`docs/adr/README.md` now defines:

- the authority model and reading workflow;
- a closed status vocabulary and transitions;
- a six-part new-ADR admission gate;
- document placement rules;
- clarification, in-place amendment, cross-ADR amendment, supersession, and
  builds-on semantics;
- closed `Amends:` and `Normative companion:` metadata relations;
- prospective complexity and identity budgets;
- a reduced Accepted-only current decision spine;
- a historical rollout/evidence index;
- a complete Proposed Decisions section; and
- consolidation triggers and review cadence.

`AGENTS.md` now requires agents to read the register first and apply its
admission gate before creating a numbered ADR.

`docs/superpowers/README.md` now makes specifications and plans
non-authoritative by default and constrains normative companions to one exact
file incorporated by one Accepted ADR.

`BRANESPACE_PROJECT_BLUEPRINT.md` now points to the register as the sole ADR
governance source.

`tests/test_project_metadata.py` now checks stable corpus structure, proposal
registration, amendment/supersession reciprocity, companion ownership,
status, layering, and spine/evidence separation without testing total count,
exact prose, line limits, or a frozen list of ADR numbers.

The same prospective discipline was applied to ADR-119. It is now 279 lines,
down from the 363-line audit draft, while its one proposed companion retains
the exact schemas, algorithms, limits, failure codes, vectors, and acceptance
matrix. The post-application corpus contains 38,317 ADR lines; this count is
recorded for transparency, not used as a test or target.

## Prospective Rules, Not Retroactive Churn

The new policy applies prospectively. This pass does not:

- renumber or delete an ADR;
- mass-change Accepted decisions to Superseded;
- rewrite rollout history as if it never happened;
- reject an ADR because of its historical line count;
- create a metadata registry, template, schema, or standalone checker; or
- treat the Current Decision Spine as a second source of architectural truth.

ADR-061 and ADR-070 remain accepted historical files. Their audit-oriented form
is not precedent for assigning future audits an ADR number.

## Consolidation Backlog

Consolidation must be evidence-driven and subsystem-specific. Recommended
read-only review order:

1. **Capability authority and surfaces:** ADR-009 through ADR-061, separating
   durable authority rules from HTTP/Web Shell rollout history and dogfood
   evidence.
2. **Connections and model inference:** ADR-071 through ADR-087 and ADR-112
   through ADR-115, separating provider-independent contracts from provider and
   smoke-path evidence.
3. **Agent runtime:** ADR-115 through ADR-118, especially ADR-116's accumulated
   metadata and the separation between the proof profile and permanent
   ownership rules.
4. **Conversation and context:** ADR-088 through ADR-111, grouping durable
   content, authorship, context, provenance, and coordinator boundaries.
5. **Plugin runtime:** ADR-007 through ADR-034 plus ADR-063, ADR-064, ADR-097,
   ADR-117, and ADR-118, reducing activation/runtime/contract navigation.
6. **Artifacts:** ADR-065 through ADR-070, separating the durable artifact
   model from its completed boundary audit.

Each review may conclude that no consolidation ADR is justified. A new
consolidating ADR is allowed only when it can state a smaller verified current
contract and explicitly supersede the replaced governing decisions.

## ADR-119 Disposition

ADR-119 remains Proposed and authorizes no implementation. A formal architecture,
security, implementability, and documentation gate on 2026-07-12 rejected
acceptance of the current proposal.

Admission results:

| Gate | Result | Reason |
| --- | --- | --- |
| Concrete pressure | Fail | No current production provider, product surface, or external agent engine consumes exact connection selection; the only consumer is a private deterministic fixture. |
| Durability | Conditional pass | A complete binding event could be durable once a real operation needs it. |
| Alternatives | Fail | The ADR does not compare deferral, a no-slot host-bound handle, model-event versioning, and the proposed requirement/event pair. |
| Novelty | Pass | Exact operation selection is not already accepted. |
| Stability | Fail | The public identities and semantics are derived from one `model.infer` fixture and test rollout. |
| Ownership | Fail | The claimed amendments preserve rather than change ADR-075, ADR-078, ADR-079, and ADR-080, while the agent-role section duplicates ADR-116 ownership. |

The architecture review additionally found that:

- `provider.connection_requirement.v1`, its `slot_id`, and
  `kernel.connection.operation_binding.recorded` are capability-generic even
  though the only proof is model-specific and cardinality one;
- the existing model authority declaration already carries
  `connection_type_id`, so the additional provider requirement has not yet
  proved independent value;
- the general agent-role deferral section belongs to accepted ADR-116 or
  non-authoritative feasibility work, not this connection decision; and
- `connection_binding` already names different secret-lifecycle provenance in
  ADR-076 and needs an explicit distinction if revisited.

The independent security review found three P1 protocol defects:

1. lost-commit recovery matches semantic facts but not the exact event ids
   generated by the live publisher, so one attempt could dispatch after reading
   another attempt's commit;
2. an index-only migration cannot universally attribute duplicate-key JSON
   rows because SQLite accepts duplicate object keys while `json_extract`
   selects one occurrence; and
3. revalidation immediately before settings or secret disclosure does not
   fence a concurrent external connection mutation or authority revocation.

It also found incomplete invocation-phase conflict coverage, insufficiently
structural test-only reachability rules, assumed private runtime helpers that do
not yet exist, a missing configuration-digest input bound, and undefined repair
semantics for append-only malformed events.

The recommended disposition is `Proposed -> Rejected`, retaining the companion
as non-authoritative historical design. A future exact-connection ADR is
justified only when a concrete production consumer and authority surface exist;
it should use model-specific contracts unless a second independent capability
family demonstrates a reusable abstraction. ADR-119 is not a prerequisite for
designing a dynamic agent-engine exchange over the already accepted bound model
role and default provider-connection behavior.

## Read-Only Baseline Consolidation Design

Date: 2026-07-12

Status: approved and executed; retained as non-authoritative migration evidence

This section is non-authoritative audit evidence. It changes no numbered ADR,
status, precedence relation, runtime contract, or production eligibility.

### Classification Result

Every numbered ADR has exactly one proposed disposition:

```text
retain as current governing anchor       32
absorb durable rules into an anchor       62
demote rollout/surface/evidence records    24
reject and demote proposed ADR-119          1
                                         ---
total                                    119
```

The proposed current corpus therefore contains 32 numbered Accepted ADRs and
no Proposed ADR. Number gaps are intentional. Removed identities remain
reserved historical identities and must never be reused.

The 32 retained files currently contain about 10,079 lines before
consolidation. The rewrite should normally reduce that further by removing
rollout narration, copied amendment text, exact endpoint examples, test
matrices, and superseded phase sequencing. A rough review signal is a current
corpus below 8,000 lines, but semantic completeness governs; this is not a
formatting target or executable limit.

### Retained Governing Anchors

The `Absorbs` column identifies prior ADRs whose durable current rules must be
restated in the anchor before their files can leave the current register.
Absorption does not authorize behavior changes.

| Anchor | Consolidated responsibility | Absorbs |
| --- | --- | --- |
| ADR-001 | Internal forward-only SQLite migration integrity | none |
| ADR-002 | Append-only event-ledger truth | none |
| ADR-003 | Settings, secret references, and secret-value separation | none |
| ADR-004 | Kernel-mediated inter-plugin communication membrane | ADR-063 |
| ADR-005 | Backend package ownership and inbound-surface placement | none |
| ADR-006 | Web Shell package and durable-truth boundary | none |
| ADR-007 | Inert explicit-root plugin source discovery | none |
| ADR-008 | Durable plugin lifecycle intent and source identity | none |
| ADR-010 | Durable permission authority, trusted mutation, lifecycle, audit, promptability, and explicit recovery | ADR-009, ADR-024, ADR-046, ADR-047, ADR-053, ADR-057 |
| ADR-012 | Activation identity, contract admission, and derived activated state | ADR-014 |
| ADR-013 | Activation-orchestrated plugin-owned migrations | none |
| ADR-016 | Runtime loading, provider/handler publication, lifecycle start, host context, and declarative consumers | ADR-015, ADR-017 through ADR-021, ADR-031, ADR-084 |
| ADR-023 | Command-origin admission and authority separation | none |
| ADR-028 | Capability dependency satisfiability, routing, admission, and handler-aware preflight | ADR-011, ADR-027, ADR-029, ADR-030, ADR-032 |
| ADR-034 | Prepared capability invocation, envelopes, exact handlers, and durable traces | ADR-033, ADR-035 |
| ADR-040 | Local HTTP command authority, authenticated command preflight, bounded idempotency, generic invocation exclusions, and fixed recovery commands | ADR-039, ADR-041, ADR-044, ADR-058 |
| ADR-042 | Memory-only local shell authority handoff | none |
| ADR-064 | Inert plugin contract vocabulary and source/runtime claim separation | none |
| ADR-065 | Artifact identity, materiality, version ownership, and object references | ADR-066 through ADR-069 |
| ADR-071 | Provider-agnostic typed model inference, descriptive provider metadata, and explicit caller/provider/model selection | ADR-072, ADR-073, ADR-082 |
| ADR-074 | Host-managed connections, vault boundaries, onboarding, and operation-scoped secret access | ADR-075 through ADR-078 |
| ADR-079 | Exact model authority and metadata-only durable model invocation facts | ADR-080, ADR-083 |
| ADR-081 | First-party model-provider runtime adapter boundary | ADR-086 |
| ADR-088 | Conversation/message truth, content envelopes, append windows, and local-main designation | ADR-089, ADR-091, ADR-094 |
| ADR-095 | Plugin-owned conversation stage and explicit bounded context participation | ADR-092, ADR-096, ADR-098 through ADR-100, ADR-102 |
| ADR-097 | Plugin multiplicity, availability versus selection, profiles, and operation binding | ADR-101 |
| ADR-103 | Durable message authorship and non-transcript turn semantics | ADR-104 |
| ADR-105 | Conversation/model/capability causality and provenance relations | ADR-093, ADR-106 through ADR-111 |
| ADR-115 | Host-bound composite model delegation and separation from agent runtimes | ADR-112 through ADR-114 |
| ADR-116 | Distinct durable `agent.run` authority, facts, and modular role ownership | none |
| ADR-117 | Versioned source capability-contract packages and compatibility references | none |
| ADR-118 | Verified runtime artifact revisions and provider-contract sidecars | none |

ADR-034, ADR-028, and ADR-105 may need title normalization so their titles
describe the consolidated responsibility. Their ADR numbers remain unchanged.
ADR-116 keeps its externally consumed identity but must be rewritten as a
concise current contract rather than retaining copied reciprocal amendment
blocks and rollout evidence.

For ADR-098 through ADR-100, only the durable rule survives: context assembly
is plugin-owned, explicit, policy-gated, and operation-bound. The eight
unimplemented static role names remain non-authoritative design vocabulary
until concrete providers create implementation pressure. The inert
`core.context_assembly` source manifest remains provider-free.

ADR-102's conversation-stage operation ownership is absorbed by ADR-095. Its
durable model-input provenance rule must also be restated in ADR-105; this does
not make ADR-102 a second governing anchor.

### Records Demoted From Architecture Authority

These files describe useful implementation history but do not independently
govern current architecture after the retained anchors are complete:

| Category | ADRs | Current destination |
| --- | --- | --- |
| Probe, dogfood, and milestone rollout | ADR-022, ADR-025, ADR-026, ADR-043, ADR-045, ADR-062 | Legacy map plus existing plugin tests and historical specs/plans |
| HTTP, Web Shell, and read-projection slices | ADR-036 through ADR-038, ADR-048 through ADR-052, ADR-054 through ADR-056, ADR-059, ADR-060, ADR-090 | Governing service/surface anchor plus historical specs/plans |
| Completed audits and smoke/manual proofs | ADR-061, ADR-070, ADR-085, ADR-087 | Existing non-authoritative audit, smoke, and implementation evidence |

The code and tests proven by these records remain. Demotion means that adding
another endpoint, CLI adapter, panel, fixture, smoke path, or read projection
does not require another architecture decision when it conforms to an existing
transport-neutral service and authority boundary.

### ADR-119

ADR-119 should move from Proposed to Rejected as part of the same baseline
operation, then leave the current numbered corpus. Its exact design companion
remains historical non-authoritative evidence. The legacy map records the
rejection and the conditions under which a future concrete connection-binding
decision could be reconsidered.

### Preservation Without An Archive Forest

The consolidation should not move 87 numbered files into another directory and
call the problem solved. It also should not concatenate the full 28,000-plus
historical lines into one giant current document.

Preservation requires all of the following:

1. Commit the complete current corpus and implementation state before
   consolidation, then create an immutable annotated baseline tag such as
   `adr-baseline-2026-07-12`.
2. Add one concise `docs/adr/LEGACY-MAP.md` containing every removed ADR id,
   original title, final disposition, replacement anchor when applicable, and
   the exact baseline commit/tag containing the original text.
3. Reserve every removed number permanently. Structural tests must calculate
   uniqueness and the next-number floor across both current files and the
   legacy map.
4. Restate every durable current rule in its retained anchor before deleting
   the absorbed file. Git history preserves the exact historical prose; the
   current anchor preserves current informational value.
5. Keep historical specs and plans unchanged by default. They contain 1,301
   references to proposed removed ids across 135 files and intentionally
   describe old repository states. `docs/superpowers/README.md` should explain
   that legacy ADR paths resolve through the legacy map and baseline tag.
6. Update all current ADRs, the register, project instructions, current
   architecture docs, executable tests, and non-historical links so they refer
   only to retained anchors.
7. Do not create redirect stubs, symlink forests, duplicate archive ADR files,
   or a second authoritative register.

This preserves exact historical information without making every historical
slice part of every future agent's default architecture context.

### Cross-Repository And Executable Reference Gates

The audit found these concrete migration obligations:

- retained ADRs currently contain 75 references to proposed removed ADRs;
- Core tests directly read ADR-099/ADR-100 and ADR-113/ADR-114 paths;
- supporting documents contain the 1,301 historical references described
  above;
- the external `agentic_engine` repository refers to ADR-112 and ADR-113 in its
  README and design evidence; and
- the external acceptance baseline and source tests depend on ADR-115,
  ADR-116, ADR-117, and ADR-118, all of which remain retained identities.

The Core consolidation must update the two direct test dependencies to ADR-095
and ADR-115 respectively. After the consolidated Core commit exists, the
agentic-engine repository should replace current ADR-112/ADR-113 guidance with
ADR-115 terminology, update its Core pin, and rerun its external acceptance
suite. ADR-116 identity and its baseline field remain unchanged.

### Proposed Narrow Governance Amendment

The current register correctly defaults to preserving historical ADR files.
Actual numerical reduction requires one narrow exception for a pre-release
baseline compaction. The exception should be accepted only when every condition
below is true:

- the user explicitly approves the complete disposition map;
- the current implementation and ADR corpus have a clean committed baseline;
- an immutable baseline tag preserves the exact removed text;
- every removed id has one legacy-map entry and is permanently reserved;
- every absorbed durable rule appears in one retained anchor;
- no runtime behavior or public contract changes are hidden inside the
  documentation rewrite;
- current and external references have an explicit migration plan;
- all structural, architecture, and runtime tests pass; and
- an independent post-rewrite contradiction review finds no lost invariant.

This is a milestone-baseline exception, not permission for routine ADR deletion
or history rewriting. After compaction, the existing admission gate and
ten-accepted-ADR review cadence remain in force. Crossing 40 current Accepted
ADRs should trigger a mandatory read-only consolidation review, not automatic
deletion and not a hard prohibition on justified decisions.

### Atomic Execution Sequence

1. **Stabilize:** finish and commit the current runtime/audit fixes; start from
   a clean worktree and rerun the full suite.
2. **Preserve:** create the pre-compaction baseline commit and annotated tag.
3. **Consolidate:** rewrite the 32 retained anchors into concise current
   decisions, preserving exact contract identities and stop lines.
4. **Map:** add the complete legacy map and prospective governance amendment.
5. **Repoint:** update the 75 current cross-references, decision spine,
   proposal register, project instructions, direct-path tests, and current
   documentation.
6. **Remove:** delete the 62 absorbed, 24 demoted, and rejected ADR-119 files in
   the same consolidation change. Move ADR-119's companion to historical status
   without granting it authority.
7. **Verify:** run structural ADR checks, architecture tests, full Core tests,
   Ruff, formatting, and diff validation; independently compare every legacy
   map row to its anchor.
8. **Coordinate:** commit Core, then send the exact retained-identity and pin
   update to the agentic-engine repository and rerun external acceptance.

No numbered ADR should be deleted before steps 1 through 5 are complete in the
consolidation worktree. If any unique durable rule has no honest anchor, if a
rewrite requires runtime behavior changes, or if an external contract cannot be
mapped without ambiguity, stop and return that item for explicit review rather
than forcing the target count.

## Execution Result

The user approved this complete disposition map, and the baseline consolidation
was executed on 2026-07-12.

- Pre-consolidation state is commit
  `86a44c6432199c0c9d1a909e9f02d132ace6ff60`, preserved by the annotated tag
  `adr-baseline-2026-07-12`.
- The current numbered corpus contains 32 Accepted anchors and 5,308 lines.
- `docs/adr/LEGACY-MAP.md` contains 87 unique reservations: 62 absorbed
  decisions, 24 evidence records, and one rejected proposal.
- Current and legacy identities are disjoint and cover every number from 001
  through 119. The next eligible number is `120`.
- Every legacy title matches the tagged original. Current ADRs, executable
  tests, production source, and active project documents refer only to retained
  identities; historical specs and plans resolve old paths through the map and
  tag.
- No redirect stubs, symlinks, duplicate archive files, second numbered corpus,
  or new normative companion authority was introduced.
- Structural tests now verify current/legacy identity coverage, annotated-tag
  type and peel target, baseline title parity, current spine completeness,
  companion claims, and permanent number reservation.

Independent post-rewrite reviews found under-specified redaction,
authentication, bearer presentation, validation ordering, and manifest-family
rules; the retained anchors were corrected before consolidation commit. The
reviews also found two pre-existing runtime security defects in Ollama proxy
handling and secret-field classification. Those defects are deliberately not
hidden in this documentation rewrite and are assigned to a separate remediation
and verification commit before the next external-plugin Core pin.

The external agentic-engine acceptance gate must be rerun against the final
post-remediation Core commit. The retained ADR-115 through ADR-118 identities
and v1 runtime contract names are unchanged; an older exact Core pin is not
production evidence for the new revision.

## Verification Requirements

Closure requires:

- all ADR structural tests passing;
- every current-spine ADR resolving to Accepted status;
- the Proposed Decisions section matching the corpus exactly;
- all ADR references resolving;
- all normative companions resolving one-to-one with matching inherited status
  and no companion chain;
- lint, format, and diff checks passing;
- the full Core suite passing; and
- independent architecture/documentation review finding no unresolved P0-P3
  governance contradiction.
