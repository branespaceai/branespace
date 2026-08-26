# Architecture Decision Register

This file is the authoritative entry point and governance policy for
branespace architecture decisions. ADR numbers preserve decision identity;
they are not a progress counter, and implementation slices do not each need a
new decision.

## Authority Model

- The durable decision in an `Accepted` ADR is architecture authority until it
  is explicitly amended or superseded.
- A `Proposed` ADR is review material only. It cannot authorize implementation,
  production activation, migration, or external-plugin eligibility.
- The Current Decision Spine below is the default navigation surface. Every
  current Accepted ADR is an anchor in that spine; Proposed ADRs remain in the
  separate proposal register until accepted.
- Implementation sequences, tests, release pins, and acceptance evidence prove
  conformance at a point in time. They do not accept or amend architecture.
- Files under `docs/adr/companions/` contain mechanical detail incorporated by
  one exact Accepted ADR. They have no authority outside that ADR's scope and
  status.
- `LEGACY-MAP.md` reserves removed decision identities and resolves historical
  text. It is not a second source of current authority.

## Reading Workflow

1. Read this register before opening individual ADRs.
2. Start with the relevant Current Decision Spine anchor.
3. Confirm the target ADR's `Status`.
4. Follow explicit current amendment or supersession metadata.
5. Read only the task-specific anchors and any exact normative companion needed
   for the affected boundary.
6. Treat rollout descriptions and historical supporting documents as evidence,
   not permission to bypass a current gate.

## Status Vocabulary

Every numbered ADR uses exactly one of these values as the first non-empty line
under `## Status`:

- `Proposed`: under review; no implementation authority.
- `Accepted`: current architecture authority, subject to explicit amendment.
- `Superseded`: retained decision text whose governing meaning was replaced.
- `Rejected`: considered and deliberately not adopted.

Implementation state and production eligibility are separate evidence. Do not
invent compound statuses such as `Partially Accepted`, `Implemented`, or
`Accepted Candidate`.

Allowed transitions are `Proposed -> Accepted`, `Proposed -> Rejected`, and
`Accepted -> Superseded`. An Accepted ADR never returns to Proposed.

## New ADR Admission Gate

A new numbered ADR is justified only when every answer is concrete:

1. **Concrete pressure:** Does a real consumer or implementation force the
   choice now rather than merely making it imaginable?
2. **Durability:** Does it establish or change long-lived ownership, trust,
   authority, canonical truth, persistence, a cross-boundary contract, a
   public identity, a package boundary, or state-machine semantics?
3. **Alternatives:** Are at least two materially different viable choices,
   including deferral, worth recording with their tradeoffs?
4. **Novelty:** Can the change instead be an honest clarification or bounded
   in-place amendment to an existing ADR? If yes, do not allocate a number.
5. **Stability:** Is the choice independent of one endpoint, fixture, provider,
   implementation phase, test matrix, or rollout sequence?
6. **Ownership:** Are the governing anchors, affected contracts, owner, and
   precedence effect known precisely?

If any answer is no or unknown, write a design or feasibility specification or
an implementation plan. Do not create an ADR to make uncertainty look settled.

The following do not independently justify an ADR:

- implementation plans and commit sequences;
- tests, fixtures, smoke paths, dogfood gates, and release pins;
- audit completion and consistency-review evidence;
- CLI, HTTP, or UI exposure of accepted service semantics;
- field schemas, vectors, error catalogs, and acceptance matrices;
- documentation or terminology corrections; and
- deferral without a durable boundary choice.

These may expose a real architecture question. The ADR records the durable
choice, not its rollout.

## Document Placement

| Document | Purpose | Authority |
| --- | --- | --- |
| ADR | Durable architecture choice and tradeoffs | According to ADR status |
| Normative companion in `docs/adr/companions/` | Exact schemas, algorithms, limits, or vectors named by one ADR | Only through that Accepted ADR |
| Design or feasibility spec | Exploration, alternatives, unresolved questions | Non-authoritative |
| Implementation plan | Ordered implementation, migration, and verification work | Non-authoritative |
| Audit report | Findings, reconciliation evidence, and follow-up | Non-authoritative |
| Product vision | Enduring why, north star, and engineering philosophy in `VISION.md` | Informative; ADRs govern concrete decisions |

Prefer no normative companion. Permit at most one when exact mechanical detail
would obscure the decision. The ADR must declare it on one closed
`Normative companion: docs/adr/companions/<basename>.md` line in `Status`.
Only an Accepted ADR may retain a live companion. The companion inherits that
ADR's Accepted status and exact scope, introduces no independent choice, and
cannot create a companion chain. Every file in `docs/adr/companions/` must be
declared by exactly one Accepted ADR; keep no orphan, rejected, proposed,
superseded, plan, audit, or historical file there.

## Amendment Semantics

- **Clarification:** Explain existing Accepted meaning in the existing ADR with
  a dated note; do not allocate another number.
- **In-place amendment:** Correct one bounded rule in the existing ADR when the
  correction does not independently pass the admission gate. Name the old and
  new rule and the reason.
- **Cross-ADR amendment:** When a genuinely new decision changes part of an
  Accepted decision, both ADRs name the exact changed rule. The newer ADR uses
  one closed `Amends: ADR-NNN, ADR-NNN` line in `Status`.
- **Supersession:** When a substantial older decision is replaced, mark it
  `Superseded`, name one replacement, and add reciprocal metadata.
- **Builds on:** Informative context only. It creates no precedence relation.

Existing `Extended by` lines are historical metadata. Do not add new ones. If
the extension is required to interpret current policy, use an amendment;
otherwise it merely builds on the prior decision.

## Complexity Budget

- One ADR owns one coherent architecture decision, not one development step.
- Keep the durable decision, alternatives, boundary, and consequences in the
  ADR. Move exhaustive schemas, algorithms, vectors, and rollout sequences to
  at most one named companion or to a non-authoritative plan.
- A new ADR should normally remain below roughly 300 lines. Crossing 400 lines
  requires explicit architecture-review justification and a deliberate check
  that mechanical detail has been removed.
- Create an independently versioned identity only when it independently crosses
  a boundary, receives policy or authority, is durably referenced, evolves, or
  is externally verified.
- Do not generalize from one provider, fixture, or operation. Require a second
  concrete consumer for a reusable kernel abstraction unless a security
  invariant makes earlier generalization unavoidable.

## Current Decision Spine

The spine is the complete current Accepted corpus. Number gaps resolve through
`LEGACY-MAP.md` and are intentional. Proposed decisions are deliberately not
spine authority.

```text
kernel truth, storage, and package boundaries
ADR-001 -> ADR-002 -> ADR-003 -> ADR-004 -> ADR-005

human-facing local surfaces
ADR-005 -> ADR-006 -> ADR-040 -> ADR-042 -> ADR-126 -> ADR-129 -> ADR-130
                                                                -> ADR-133 -> ADR-134 -> ADR-138

plugin source, registry authority, lifecycle, runtime, and contracts
ADR-007 -> ADR-008 -> ADR-012 -> ADR-013 -> ADR-016 -> ADR-064
        -> ADR-117 -> ADR-118 -> ADR-133 -> ADR-140
                              -> ADR-139
                              -> ADR-141
ADR-007 -> ADR-129 -> ADR-130

permission and capability execution
ADR-010 -> ADR-023 -> ADR-028 -> ADR-034 -> ADR-079 -> ADR-138
                                       -> ADR-139
                                       -> ADR-141

authorized candidate-information construction and release
ADR-004 -> ADR-023 -> ADR-034 -> ADR-097 -> ADR-117 -> ADR-118 -> ADR-124
        -> ADR-125
        -> ADR-141

artifact substrate and bounded local import
ADR-065 -> ADR-132 -> ADR-136

connections and model inference
ADR-003 -> ADR-074 -> ADR-071 -> ADR-079 -> ADR-081 -> ADR-131 -> ADR-136 -> ADR-138
                                                                           -> ADR-139

conversation truth, context, binding, and provenance
ADR-088 -> ADR-103 -> ADR-095 -> ADR-097 -> ADR-105 -> ADR-134 -> ADR-136 -> ADR-138
                                                               -> ADR-137
                                                               -> ADR-139
                                                               -> ADR-140

composite providers, durable agent runs, and plugin-owned Memory
ADR-115 -> ADR-116 -> ADR-121 -> ADR-123 -> ADR-134 -> ADR-136 -> ADR-138
                                             -> ADR-137

contract-specific Agentic and embedding composition presets
ADR-097 -> ADR-116 -> ADR-127 -> ADR-128
                    -> ADR-123 -> ADR-135
                    -> ADR-131

plugin-owned computer execution
ADR-004 -> ADR-097 -> ADR-122 -> ADR-123
```

ADR-097 distinguishes installed multiplicity, durable binding profiles, and
operation-scoped plans. A deterministic binding may select one provider or an
ordered open middleware chain; the kernel mediates contracts and authority but
does not judge whether a user-selected compatible composition is useful.

ADR-115 separates bounded composite `model.infer` delegation from durable
agent runtimes. ADR-116 treats its first bounded `agent.run` profile as a
conformance proof, not a kernel-owned move count or agent harness. Agent loops,
decomposition, memory strategy, and computer-resource orchestration remain
plugin behavior over independently bound contracts and kernel-owned durable
authority primitives.

The 2026-08-21 in-place amendments to ADR-040, ADR-079, and ADR-116 admit only
one dedicated trusted-Shell inspect/grant/revoke flow for the exact leaf-model
authority of a prepared direct model-only Agent Run. Core derives the caller
and complete scope from the sealed runtime; presets never grant authority, a
grant never runs the profile, and generic HTTP permission or model authority
remains unadmitted.

ADR-121 admits plugin-private Memory observation/recall, a separate embedding
contract, exact vector-space identity, revectorization, inert settings actions,
one distinct Memory-aware agent profile, a typed provider-owned content-free
model target/options query over exact non-secret connection settings, and one
Memory-specific read-only active-generation pin facet before final binding and
during exact revectorization start, Job acquisition, and restart reacquisition.
The bounded autonomous revectorization path may inspect only an exact
`local_runtime` / `local_process` desired target with a non-null exact
provider-owned connection type whose secret-requirement set is empty, through
that existing typed provider-options facet. This creates no kernel Memory
service, generic metadata/private-SQL inspection, wider secret-capable provider
context, or change to the model-only profile.

ADR-117 and ADR-118 govern inert source contract packages, verified activated
runtime artifacts, and provider-contract sidecars. Those identities do not by
themselves grant trust, authority, routing, semantic conformance, or binding.
ADR-117's 2026-07-31 in-place amendment retains the ordinary
`capability_name + ".response."` schema-id rule and admits only the exact
`agent.run.provider_result.v1` provider return in the `agent.run` package's
response-schema role. It creates no general provider-result namespace and
the amendment itself publishes no package or digest. The separate inert
`core.agent_runtime` `0.1.3` steward-manifest implementation now publishes the
exact package and four independently reproduced digests without claiming
provider authority. Its finalized Memory wording preserves engine-owned
callback order and adds no pre-strategy Recall constraint.

ADR-004 admits only six closed, versioned `branespace.plugin_api` leaves as
exact-object import aliases for external production plugin artifacts: its
initial four, ADR-139's immutable provider-failure value, and ADR-136's exact
contextual model-inference contract aliases and bounds. They create no broad
SDK, reverse Core dependency, compatibility or conformance proof, artifact
access, materialization, routing, policy, permission, or authority surface.

ADR-122 admits critical trusted-host computer execution as an independently
provided plugin contract with explicit executable/arguments/cwd semantics,
exact resource binding, supervised or finite Run-delegated authority,
intent-before-effect provenance, honest no-containment claims, and no generic
invocation or isolated fallback. Computer execution remains outside agent
engines. Its sole normative companion fixes only the first direct-supervised
profile: safe runtime resource resolution, private binding, token-keyed plan
commitment, `local.cli` controlling-terminal approval, exact one-attempt
ordering, alias-collapsed durable quarantine, CLI/HTTP parity, and the dedicated
provider-supervisor registration gate. It does not admit Run delegation or an
agent computer role.

ADR-123 admits the distinct synchronous
`agent.run.sequential.trusted_host.v1` profile: plugin-owned semantic
verification and unbounded-by-Core sequential Moves, one exact leaf model,
optional correlated Memory, one finite trusted-host computer delegation, and a
clean-exec per-Run engine worker. Trusted CLI or Web Shell presenters approve
the exact outer plan, and selected predicates may require exact in-Run
operation approval. Known validated computer results always terminalize their
admitted Moves and return automatically only to the still-live, unfrozen,
non-revoked worker; delivered results may reach only the exact bound
model/egress or initiating local result through host mediation. This remains
trusted same-user code, not plugin containment or a generic role runtime.
ADR-117 now permits its exact provider-result identity in the package response
role, but the semantic document, closed schemas, four independently reproduced
digests, references, sidecars, pins, and conformance evidence remain required
before any provider can claim or execute the profile. Implementation artifacts,
source candidates, surfaces, pins, matrices, and release evidence demonstrate
conformance only for their exact coordinates. They do not amend or broaden the
accepted architecture by themselves.

ADR-124 admits one shared kernel construction-flow family for bounded,
synchronous, one-shot, linear transformation of immutable candidate
information before disclosure or materialization. Operation-specific contracts
own source, port, subject, and sink meaning; the host seals one exact closed
plan, revalidates authority before every reveal, applies one mandatory final
gate, and permits only the destination-bound approved generation to reach the
sink. Candidate generations are not durable truth, and no concrete adapter is
production-eligible without its own exact contract and authority.

ADR-125 admits one optional, explicitly selected v2 construction boundary for
the first live successful ADR-123 sequential response. The unchanged v1
response becomes transient X0 only after terminal and observation readback;
exact required local operators produce immutable public-text generations, a
mandatory host gate controls release, and only a distinct disclosure may reach
the selected CLI or HTTP sink. Unselected v1 stays byte-exact. HTTP finalizes
one content-free durable release claim before one handoff; it never persists or
replays candidate content, and acceptance alone grants no production eligibility.

ADR-126 makes the production Web Shell a separately pinned artifact served by
its own loopback process. The browser uses that process as its sole Origin and
reaches Core only through a relative same-origin `/api` proxy. Core artifacts
do not absorb the Shell asset tree, and Node/Vite remain build-time rather than
ordinary-user runtime requirements.

ADR-127 admits the first saved binding-profile family only for
`agent.run.single_move.model_only.v1`. Its event-first presets and optional
global default retain exact agent-provider and model-provider/model intent,
but are never authority, connection selection, runtime compatibility, or an
operation binding. ADR-128 adds a separate event-first embedding-target preset
family so inference and embedding providers/models can be selected
independently. Its default never changes consumer-owned vector state, and every
consumer still resolves and binds the exact current vector space. Neither
decision creates a universal profile table or precedence lattice.

ADR-135 adds a separate event-first preset family only for ADR-123's exact
sequential trusted-host execution profile. It retains intended agent,
inference/model, optional Memory, and computer-resource selections plus one
family-local default. The preset is configuration only: every Run still
resolves current participants and obtains ADR-123's fresh exact authority and
approvals. It does not change or reuse the model-only or embedding families.

ADR-129 admits multiple durable local plugin-registry source authorities and
the first bounded anonymous discovery/catalog protocol. The official registry
is a host-curated recommendation, not an implicit persisted source or silent
fallback. Every network read is an explicit local operation against one exact
enabled source; endpoint plus pinned-key identity outranks remote claims, and
priority never hides same-coordinate digest conflicts. Registry metadata stays
inert. Remote package acquisition remains unadmitted until a later exact
signed-package, provenance, hostile-archive, and local-materialization
amendment; existing local source discovery and lifecycle install identities do
not accept marketplace URLs.

ADR-130 assigns concrete first-party plugin implementations to independently
versioned repositories, keeps only inert Core contract stewards in the Core
catalog, and moves conformance-only plugins to explicit test fixtures. It keeps
onboarding as irreducible host behavior shared by CLI and HTTP/Web application
consumers. Local registry development uses explicit source roots, an explicit
pinned seed command, local Wrangler D1 state, and a distinct non-official
development registry identity; neither process startup nor sibling layout may
silently fetch or discover plugins.

ADR-131 admits a separate provider-account model catalog operation for one
exact active provider. Its dedicated operation-scoped context can resolve only
that provider's exact configured connection and declared secrets for one
bounded content-free metadata read. Results remain transient and distinguish
account availability from adapter compatibility. Static provider options still
govern exact target resolution, saved presets remain unchanged by one-run
overrides, and every selected model still requires exact operation authority.

ADR-132 admits one bounded trusted-local artifact import operation over the
existing ADR-065 graph and object identities. It does not widen either accepted
Agent Run request: imported material is not available to a model or computer
resource until a later exact attachment-aware profile defines contextual role,
materialization or multimodal encoding, egress, and lifecycle semantics.

ADR-133 admits one host-owned, monotonic runtime-generation expansion for the
closed first-party onboarding set. It lets the shared CLI and HTTP/Web
onboarding service activate, load, and immediately query a selected provider
without a manual Core restart. Candidate construction still uses the exact
activation-matched runtime loader and publishes atomically; it admits no generic
runtime route, replacement, unload, lifecycle replay, arbitrary plugin, or
Ollama daemon/model management. ADR-140 adds only its exact first-party local
lexical provider as the fourth eligible registration-only runtime.

ADR-134 admits a Core-owned durable Agentic session over the existing
conversation identity and the first explicit conversation-turn brane and state
machine. Turn acceptance is event-first and idempotent; a server worker owns
model-only dispatch independently of the browser; object-backed submitted and
generated messages survive refresh and restart; queued work may resume, while
possibly dispatched work becomes `outcome_unknown` rather than being blindly
retried. Its 2026-08-22 in-place amendment adds event-backed rename/archive
metadata, one-session-per-Agentic-view restoration, reconnectable lifecycle
snapshots, and cancellation that fences output without claiming provider
rollback. Its 2026-08-25 clarification permits an archived session to appear
only in an exact-identity Restore inventory; while archived, it is not a view,
conversation/history selector, or alternate model-context source. Durable
history does not silently become model context, and the underlying Agent Run
profile remains unchanged.

ADR-136 admits the separate attachment-aware
`agent.run.single_move.contextual.v1` and `model.infer.contextual.v1`
contracts. A durable turn seals exact artifact/version/content identities and
one exact recipient confirmation; Core revalidates and materializes bounded
bytes only after current authority, while the existing text-only profiles stay
unchanged. ADR-137 adds a bounded Core-owned transient live-activity stream for
actual provider output deltas and sanitized engine/tool progress. Activity is
not durable truth, fake replay, or raw chain-of-thought; final messages and
lifecycle facts remain canonical.

ADR-138 replaces isolated ordinary durable-session turns with two additive,
session-owned conversation-history profiles. The exact bound agent provider
owns role mapping, framing, and layout through one restricted operation source,
while Core deterministically selects the newest bounded whole completed-text
pairs before decode, records the metadata-only selection, and proves exact
message-to-child-model lineage. The contextual variant adds only ADR-136's
current-turn attachments. Both history profiles require the unchanged exact
leaf-model grant and a second exact, profile-and-binding-scoped history-egress
grant before materialization and again before model custody; neither grant can
substitute for the other, and legacy profiles retain their old authority
meaning. There is no third context provider or preset family, prior attachment,
failed output, ambient Shell transcript, summarization, truncation, silent
fallback, or automatic retry.

ADR-139 admits one immutable provider-authored alternate outcome containing
only a closed provider-independent failure code. The generic invocation remains
`provider_failed`, failed model and session states remain unchanged, raw remote
diagnostics remain plugin-private, and arbitrary exceptions still collapse.
The optional session diagnosis is derived only through exact child-model
provenance and grants no authority, routing, provider-health, retry, fallback,
or recovery semantics.

ADR-140 admits one bounded plugin-owned cross-session semantic-neighborhood
projection for completed canonical conversation messages. Core seals exact
focus and candidate identities and hard bounds; the first separately versioned
local lexical provider returns only validated message identities and finite
scores; and the Shell owns disposable layout, camera, and navigation. Results
never merge sessions, enter model context, create graph truth, reuse private
Memory state, expose raw vectors, or fabricate semantic particles. That exact
local, stateless provider is the only ADR-140 addition to ADR-133's closed
onboarding runtime set; alternate spatial providers inherit no eligibility.

ADR-141 admits one domain-agnostic, construction-only
`construction.transform` capability and typed runtime registration marker.
Plugins steward exact endomorphic ADR-117 subject packages; the host seals an
explicit ordered provider tuple around one atomic canonical-envelope input,
applies the mandatory gate, and releases at most one local disclosure. Generic
invocation, automatic capability-response interception, arbitrary sinks, and
durable event fan-out remain excluded; ADR-125 stays unchanged.

ADR-141's 2026-08-25 in-place amendment admits only one dedicated trusted local
CLI projection. Command admission fixes `local.cli` and
`local.node.operator` before runtime or provider work and commits both into the
one-use authority. The unchanged local-return sink owns construction release;
canonical stdout only projects its closed result, and write failure changes the
process outcome rather than construction truth. HTTP, Shell, Web Shell, and
backend-plugin initiation remain unadmitted.

## Proposed Decisions

- ADR-142: Public Release Publication And Provenance Boundary

Every Proposed ADR must appear here. A proposal must be added or removed in the
same change that creates it or changes its status.

## Legacy Baseline And Identity Preservation

The 2026-07-12 pre-release baseline consolidation reduced 119 numbered files to
32 current Accepted anchors without changing runtime behavior. Exact prior text
is preserved at annotated tag `adr-baseline-2026-07-12`, commit
`86a44c6432199c0c9d1a909e9f02d132ace6ff60`.

`LEGACY-MAP.md` records every absorbed, evidence-only, or rejected identity and
its current anchor where one exists. Current files must not cite removed ADRs;
historical records available through named baselines may retain old references
that resolve through the map and baseline. Removed and allocated numbers are
permanently reserved. The next eligible number is `143`.

Do not create redirect stubs, symlink forests, duplicate archive ADRs, or a
second authoritative register.

## Consolidation And Maintenance

The default rule remains: do not delete, renumber, or rewrite decision history
to make a sequence look cleaner. Reduce cognitive load through disciplined
admission, concise anchors, explicit precedence, and non-authoritative evidence.

The 2026-07-12 pre-release compaction is a narrow milestone-baseline exception,
approved with a complete disposition map, clean committed baseline, immutable
tag, permanent identity reservations, restated durable rules, current-reference
migration, executable structural checks, and full verification. It does not
authorize routine deletion.

The owner-approved 2026-08-13 post-milestone documentation consolidation is a
separate supporting-record baseline, not an ADR-corpus rewrite. The annotated
tag `docs-baseline-2026-08-13` preserves the exact clean pre-consolidation tree
at commit `f9bac48b8003e2ecd1d6bd9d368b999471f7fd6b`. Documentation-architecture
commit `74944f9364fab84b3a0000a2a94c40f1e5dcc146` records the exact initial
disposition. The public tree needs no duplicate audit or disposition archive:
Git history preserves retired supporting records, while the exact companions
incorporated by current Accepted ADRs live under `docs/adr/companions/`.
This consolidation changes no runtime behavior or architecture authority.

Any future baseline compaction requires the same explicit approval and all of
those safeguards. It must not hide runtime or public-contract changes inside a
documentation rewrite.

Run a read-only spine and consolidation review before each milestone transition,
after ten newly Accepted ADRs, or whenever the current corpus exceeds 40
Accepted ADRs. A clean review creates no file and no number.

Also review when:

- one invariant requires following more than five anchors;
- one ADR accumulates three semantic amendments;
- rollout, smoke, audit, or surface documents begin acting as authority; or
- a milestone closes and chronology obscures the current contract.

When accepting, amending, superseding, or consolidating a decision:

- update all precedence metadata and the Current Decision Spine;
- keep implementation evidence out of `Status`;
- update the exact normative companion declaration when applicable;
- reserve every retired identity in `LEGACY-MAP.md`;
- update executable invariants; and
- run the ADR corpus structural checks.

Architecture audits are point-in-time evidence. Preserve them in the relevant
review, issue, or commit history rather than growing a second live corpus in
the default documentation tree.
