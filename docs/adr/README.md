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

Numbered decisions are grouped by subject under `decisions/`. Eight ADRs remain
beside this register because the pinned [Web Shell integration v2 contract](../release/0.1.0rc1-web-shell-integration-v2.md)
links to those exact paths. Directory placement changes neither decision identity
nor authority; this register governs every location.

| Document | Purpose | Authority |
| --- | --- | --- |
| ADR | Durable architecture choice and tradeoffs | According to ADR status |
| Normative companion in `docs/adr/companions/` | Exact schemas, algorithms, limits, or vectors named by one ADR | Only through that Accepted ADR |
| Design or feasibility spec | Exploration, alternatives, unresolved questions | Non-authoritative |
| Implementation plan | Ordered implementation, migration, and verification work | Non-authoritative |
| Audit report | Findings, reconciliation evidence, and follow-up | Non-authoritative |
| Product vision | Enduring why, north star, and engineering philosophy in `docs/vision/VISION.md` | Informative; ADRs govern concrete decisions |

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

On 2026-11-30 the owner set 0.1.0 as the first supported public contract
baseline. ADR-117, ADR-123, ADR-147 and ADR-159 align seven development
conversation Agent packages with Core's host-owned history descriptor. The
steward and implementing plugins publish matching exact digests. Compatibility
within a supported major version applies from the first public release.

On 2026-11-27 the owner amended ADR-159 for local file previews. In a unified
Run, a request to show a file uses the approved read and conversation attachment.
Inspecting file contents with a model requires a separate disclosure review.
ADR-153 governs display and ADR-136 governs the bytes admitted to model input.

On 2026-11-27 the owner accepted an in-place ADR-153 amendment coordinated
with ADR-123. Bridge v7 permits automatic local presentation of one exact
file version already held by the displayed private conversation. The first
eligible card can open its verified preview. The person can select Text per
file. The Shell admits one live file preview within its shared contextual
frame budget. Existing attachment and acquisition custody and separate model
disclosure approval govern the source. No ADR identity retires.

The 2026-11-26 clarification to ADR-171 permits a candidate label to advertise
Memory observation or recall configured on the exact saved destination. ADR-121
permits an observing plugin to suppress equivalent active propositions in its
own corpus during the same atomic retention. Destination grants and independent
Memory disclosure authority still govern execution.

ADR-071 and ADR-159 were amended on 2026-11-22. Provider connections supply
reasoning defaults, saved profiles may override them, and providers own the
model-specific translation and stateless representation of settled tool results.

On 2026-11-23 the owner approved a general installed-app Agent SDK under
ADR-153 and ADR-159. A workspace view declares two exact same-release contracts
for inspection and preview. The owner’s 2026-11-25 amendment requires Core to create a dedicated
conversation for each verified app window and document. Core checks that ownership before
review and acceptance. Under the 2026-11-26 amendment to ADR-153, a person's
action in the app may show or focus the current document's conversation window.
Showing or hiding it preserves the conversation and consent. ADR-153 owns the app port and document lifetime.
ADR-159 owns Run capability admission, tool results and settlement. Existing
Profile grants and model disclosure stay in force. Under ADR-040/116, before
any later disclosure of this conversation's history the presenter names newly
selected recipients and asks once. The decision survives closing the document
and restarting Core. No ADR identity retires.

ADR-175/159/160's owner-approved 2026-11-18 native visit amendment replaces
repeated checks inside fixed adapter reads with native checks at visit entry/exit,
after indivisible owned write commands and around outside-adapter callbacks.
One counter read may serve an unchanged read segment within a visit only under
proven isolation/currentness; writes or callbacks end the segment, not the visit.
Structural audits belong to startup/physical-open/owned-maintenance; supported
changes invalidate/re-audit pooled connections. Privileged out-of-band structural
changes require close/restart. Direct release authority rows, rollback-sensitive
witnesses, foreign-data-write detection and successful cleanup remain mandatory.

ADR-175/159/160's owner-approved 2026-11-16 in-place amendment replaces the
2026-11-12 timed host-only and 2026-11-15 writer-only limits with explicit
prompt-owned change proofs. Complete local dependency coverage and a current
protected database counter justify reuse; otherwise read again. Irreversible
exits read direct authorization rows fresh. Human waits, rollback and prompt end
discard observations. Native checks follow the 2026-11-18 rule above; custody and public plugin checks stay unchanged.

ADR-095/105/138/175's owner-approved 2026-11-14 in-place amendments replace
repeated Context unit and history-selection writes with verified parent/change
records and full checkpoints every 32 records. Old records remain readable;
exact provenance and fresh source/effect/disclosure authority remain unchanged.

ADR-071/159/160/161/162/175's owner-approved 2026-11-12 in-place amendments
permit explicitly owned, bounded host-only preparation observations, immutable
model-fact discovery, preliminary two-second pairing observations, and local
commit signals with one ten-second reconciliation. Immediate local invalidation
covers writer settlement; effect/disclosure boundaries and maintenance stay fresh.
The 2026-11-16 rule above supersedes the retention restrictions of these named
host-only lanes; cross-prompt permission retention and unknown-effect replay
remain forbidden. The ten-second wake reconciliation remains independent.
ADR-071's 2026-11-24 clarification permits a mounted provider to declare release-wide
static model facts and accounting identity. Native measurement verifies them on the selected target.

ADR-123's 2026-11-05 cancellation-authority amendment assigns an original Run
owner's durable turn request to its cancellation writer. That writer selects
operator cancellation or known authority revocation from fresh facts. Once its
delegation CAS wins, later known denial or reapproval cannot erase cancellation;
unavailable evidence, uncertain effects and unproven termination still forbid closure.

ADR-125/175's 2026-11-05 initial-consent clarification applies the same admitted
writer and acknowledged native receipt to the distinct construction challenge.
Its v2 identity, construction authority and disclosure boundaries remain separate;
later consumption retains its own currentness and CAS.

ADR-123/175's 2026-11-05 initial-challenge clarification assigns preparation,
expiry and decisions one admitted writer each. Native command receipts become
acknowledged only after commit and cleanup; later consumption keeps its own CAS
and live custody. Standalone inspection owns one fresh snapshot.

ADR-121/175's 2026-11-05 Memory-selection clarification places prefix admission,
canonical selection and guarded receipt validation in one owned writer. Commit
and cleanup precede release; the receipt supplies no later effect authority.

ADR-123's 2026-11-05 native-claim clarification binds the Web/Image delegation
revision inside the claim writer, preserving inert preparation before it and
independent current effect/disclosure gates afterward.

ADR-071/095's 2026-11-05 release-ownership clarification retains role-participant
resolution at model provider entry. Native request/credential release separately
observes fresh model/Context authority without repeating Computer resolution;
required source and remote-destination callbacks retain their currentness checks.

ADR-123's 2026-11-04 known-denial clarification preserves the first fatal
authority failure through callback settlement, delivery and aggregate failure closure.
Later reapproval cannot revive that attempt; current denial or readiness permits
its known failure closure, while unavailable evidence still forbids closure.

ADR-123's 2026-11-04 cancellation-completion clarification keeps the normal
terminal decision in its durable writer despite a pending local attempt. After
worker return, only the original Run owner may finish an already observed durable
cancellation request; external attempt admission and callbacks stay closed.
Known no-effect rejection preserves completion, and uncertainty permits no retry.
An acknowledged terminal CAS also survives a later loser's uncertain classification or publication timeout;
missing terminal acknowledgement or committed revocation custody still withholds publication.

ADR-071/121/175's 2026-11-04 child-construction clarification makes bound
inference preparation an inert local binding. Actual child invocation owns fresh
runtime/grant admission; construction neither reads storage nor advances a
publication frontier, including an optional retention child that is never used.

ADR-121/175's 2026-11-04 coordination clarification replaces local Memory lock
databases with native shared/exclusive file locks. Existing exclusion, private
file custody and authority admission after waiting remain; selected database
transactions still own corpus generations and mutations. This introduces no
permission cache, plugin SQL access or mixed-version home support.

ADR-175's 2026-11-04 relation-set clarification assigns bounded canonical graph
creation to one existing writer command. Distinct brane targets are validated
once; canonical event ordering, projection atomicity, kernel validation and
acknowledged commit/cleanup are preserved across all selected adapters.
The same existing fact-set decision covers bounded event windows in that owner: each
selection retains its own limit, exact correlation, order and contradictory rows;
a subsequent call sees preceding writes. It adds neither a cache nor authority.

ADR-121/123's 2026-11-04 Recall-handoff clarification treats a validated result
under an exact caller-owned intent as internal settlement data. The Run records
the known outcome and owns current destination authority before worker enqueue;
there is no intermediate reveal acquisition. Standalone Memory fanout still
owns its final reveal check, and provider/corpus/child-effect gates are unchanged.

ADR-071/095's 2026-11-04 native-handoff correction restores current model/Context
authority at prepared-request consumption, replacing the earlier local-only
exemption after a reproduced revocation gap. Provider entry, participant callbacks
and credential access retain their authority owners. Exact identity, single use
and lifetime remain mandatory; already released bytes cannot be recalled.

ADR-123/175's 2026-11-04 aggregate-prefix clarification retains the same writer's
validated Move facts through its fixed terminal command. Exact native command
results and detached prefix evidence replace repeated receipt reads, with
original scope, mutation guards, cancellation, CAS and cleanup preserved.

ADR-169/175's 2026-11-04 completion-notification clarification assigns exact
terminal proof and notice publication to one independent selected-storage
writer. Core notification writes acquire admission inside that writer; plugin
lifecycle publication keeps its final callback-lifetime check. A failed notice
cannot change completed owner work or cause effect replay.

ADR-167/175's 2026-11-04 reporting-construction clarification treats an exact
invocation's captured history as a reporting destination, not an authority
decision. Creating a reporter with no prior episode to resolve opens no storage.
Failure writes still admit that history; recovery still captures and compares
the exact prior revision.

ADR-095/175's 2026-11-04 Context-construction clarification carries the captured
Profile as inert owner metadata. Compaction construction acquires no storage;
the first preparation or retention boundary selects current settings and
validates its exact authority in the same acquisition. Later effect owners
still validate current facts and the selected configuration.

ADR-175's 2026-11-04 canonical-command clarification assigns scoped Job/Run/Move,
brane/relation and event writes to selected adapter command participants. They
materialize caller inputs before acknowledging fixed writes and use the existing
kernel domain services for rules. Run and conversation writers share their
admitted history; arbitrary callback writes remain outside command ownership.

ADR-121/175's 2026-11-04 fanout-metadata clarification makes claiming a prepared
Memory plan and collecting its exact lanes local custody operations. Supplied
claim-writer runtime facts may be validated; those operations open no storage
and grant no provider or corpus access. Actual participant entry, corpus
transactions and result disclosure retain their current-authority owners.

ADR-123/159/175's 2026-11-04 host-handoff clarification assigns fresh result
disclosure authority to the actual destination window. Internal Move and model
returns carry their exact acknowledged settlement facts; local session
bookkeeping opens no storage. The worker window still observes current authority
and the full acknowledged prefix before bounded enqueue, including revocation
that committed after settlement.

ADR-121/123/175's 2026-11-04 Recall ownership clarification places delegation
revision binding and exact intent validation in the claim writer. Only its
acknowledged, clean commit hands that intent to the invocation owner. Each
selected corpus read admits authority in its own snapshot and returns after
confirmed cleanup, without another runtime acquisition. Later effect and
destination-disclosure authority remain separate.

ADR-123/175's 2026-11-04 worker-initialization clarification places current
Profile, runtime, participant and Run facts in one owned initialization read
after Computer resource preparation. Constructors validate captured identity;
they do not acquire authority. The already-consumed launch handoff also remains
local; initialization compares the current canonical turn with its captured turn.
Under ADR-121 the presealed Memory-pair transfer also validates only local custody;
current pair authority joins that same initialization read.
Initial-consent readback still precedes worker bootstrap, and no semantic request
or authority is disclosed before initialization. Initialization does not resolve
the Computer again, and later effect/disclosure gates retain fresh authority.

ADR-175's 2026-11-04 admitted-read clarification makes the fresh coherent
snapshot the ordinary read's observation point. Native scope/mutation guards,
captured admission pins, maintenance barriers and cleanup remain mandatory.
Independent committed-prefix confirmation is explicit; it does not refresh the
original facts or grant authority for later work.

ADR-121/175's 2026-11-04 Memory-callback clarification places participant
admission in the selected corpus writer, after waiting. The frontend retains
outer custody and exact corpus-context identity. A committed caller-owned
intent permits inert handle construction without another authority acquisition;
preparation and local lifetime activation do not authorize corpus access.
Provider entry, Recall release and standalone intent admission remain distinct.

ADR-071/095's 2026-11-04 preparation-result amendment separates fresh disclosure
authority from local validation of returned measurement facts and compactor
handles. The next effect or publication owns its authority. ADR-123/175's matching
preparation clarification places steering observation in model claim; local
materialization and an empty queue add no acquisition. Neither grants later access.

ADR-123/175's 2026-11-04 turn-publication amendment keeps the completed Run proof
and the new conversation/turn receipt in one publication writer. Its validators
reuse that writer's immutable Run facts and read its new turn facts before commit;
normal acknowledgement opens no later Run inspection. Cancellation and uncertain
outcome classification retain their existing owners. The ADR-123 companion fixes
the order; commit and confirmed cleanup remain prerequisites for release.

ADR-123/095/175's 2026-11-04 model-settlement amendment joins the terminal,
Context-generation use and exact receipt validation in the original writer.
No helper terminal lookup or separate Context-use transaction follows. Native
guards keep receipt validation pure; acknowledgement and release follow confirmed
commit and cleanup. The existing ADR-123 companion records the order.

ADR-115/175's 2026-11-05 delegation clarification assigns intent and settlement
validation to their admitted writers; commit and cleanup release receipts, while
only live-owner rollback proof permits a failure variant.
ADR-071/079/175's 2026-11-05 public-model clarification assigns generic and exact
primary/downstream authority to one owned admission read. Invocation joins fresh
authority, prior recovery facts and started in one claim writer before dispatch;
prepared observations grant no later effect authority and no callback spans storage.
ADR-071/079/095/175's 2026-11-05 bound-inference clarification joins exact
authority, typed validation and started in claim, and Context use in settlement.
Compaction preparation, post-callback authority and optional tracing retain their
separate obligations; callbacks never span a writer.
ADR-116/175's 2026-11-05 single-Move clarification applies owned initialization,
closure, and strict model claim/settlement. Claim admits current runtime/model authority
and writes intent/start atomically; settlement writes terminal/trace/Context use
atomically. Acknowledged commit and confirmed cleanup replace routine readbacks;
provider effects remain outside both transactions with fresh callback authority.
Initialization-prefix and authority checks share pre-dispatch observation. Closure
validates its terminal receipt under a native guard inside the writer; only proven
rollback permits an existing degraded failure variant.

ADR-121/175's 2026-11-04 bound-embedding clarification joins current parent/child
authority and the started fact in the claim, then outcome/trace and release
validation in settlement. Parent-sealed metadata grants no permission. Provider
execution remains outside storage; subsequent credential callbacks retain fresh
authority and uncertain commits permit neither release nor replay.

ADR-123/175's 2026-11-03 aggregate-terminal amendment puts private-turn cancellation,
delegation selection, exact acknowledged-prefix validation, terminal writes and
receipt validation in one writer. Freezing an acknowledged local prefix performs
no database read; exceptional uncertainty classification remains separate. Commit
and cleanup precede release; a requested cancellation rolls back normal completion
and enters the existing cancellation owner. No new identity or companion is added.

ADR-123/175's 2026-11-03 delivery clarification gives the release owner one
coherent current Run/turn/Profile/runtime/grant and exact-prefix acquisition.
Pure validators share its facts. Computer resolution belongs to effect admission;
delivery retains current runtime/binding metadata, destination authority and the
cancellation lock through enqueue. No new identity or companion is introduced.

ADR-095/175's 2026-11-03 Context-writer amendment applies the approved operation
ownership rule to begin and publication. Each writer acquires and validates its
current private owner, Profile, runtime, settings and grants before fixed writes.
Native mutation guards replace repeated pre/post authority reads; commit and
cleanup precede result release. Provider callbacks retain independent disclosure
admission outside transactions. No new identity or companion is introduced.

ADR-123/175's 2026-11-03 Observe-receipt amendment applies the approved
operation-owned acknowledgement rule to observation claim and terminal writers.
Its coordinated ADR-121 clarification combines the Memory intent with the claim
and the Memory outcome with terminal settlement. Preparing an inert draft grants
no effect authority; canonical fact validation remains in the owning writer.
Exact receipt validation and terminal Memory-fact validation use the owning
writer; acknowledged commit and confirmed cleanup precede result release.
Current effect authority, aggregate Run receipts, native mutation guards and
at-most-once custody remain. No new identity or normative companion is introduced.
Its custody clarification keeps the exact acknowledged Observe claim in the live
issuing ledger. Repeated immutable-fact checks open no storage; actual Memory
effects/corpus operations retain selected-history and current-authority admission.
Copied claims, another ledger/thread, settlement and restart grant no continuation.

The owner-requested 2026-10-26 ADR-081/133/146 amendment admits the exact vLLM
plugin to first-run onboarding. Its local identity connects only to a validated
loopback server; optional credentials use existing scoped connection custody.
ADR-131 catalog discovery also applies to authenticated local providers. Model
capacity, measurement and embedding identity remain provider-owned evidence;
OpenAI-compatible syntax grants neither tool compatibility nor remote egress.
Server installation and vLLM-Omni image generation are separate capabilities.

The owner-approved 2026-11-30 ADR-081/133/146 amendment admits DeepSeek, Groq,
LM Studio, Mistral, OpenRouter and xAI to first-run selection from configured
provider catalogs. LM Studio and Mistral also supply independent embeddings.
The native starter inventory remains independently verified.

The owner-requested 2026-10-26 ADR-133/146 amendment includes the first-party
context compaction runtime in the closed onboarding set alongside the Agentic
Engine. Fresh instances install both; managed Basic Inference and Agent
Profiles bind the exact compaction provider. ADR-095/097/138 retain summary
custody, Profile consent and model egress, with the selected instance database
under ADR-175. Starter inclusion grants no effect authority or new consent flow.

The owner-approved 2026-10-26 ADR-162 Homebrew amendment admits a bounded native
handoff across released stock removal/install phases. Settled service removal
may precede full candidate inspection; authenticated execution, exact storage
admission and prior-running restart retain their gates. Temporary files alone
grant no authority, rollback hooks cannot undo database progress, and unrelated
reinstallation cannot revive an old handoff. Known-safe restoration requires
proof; uncertainty retains a hold and guided native repair. This is an in-place
ordering/lifecycle amendment: ADR-162 already owns package replacement and
registrations, ADR-164 settlement and ADR-175 storage authority are unchanged.
No new number, retired identity, companion or LEGACY-MAP change is needed.

The owner-requested 2026-10-25 image parity clarification coordinates
ADR-081/131/148: the admitted cloud providers reuse ADR-136 contextual image
input and the independent image-generation v2 contract. Provider-native formats,
bounded conversion and explicit estimates stay plugin-local. Configured exact
deployment targets are adapter-supported candidates, not account or image
compatibility proof; the existing exact synthetic check and Profile grants apply.

The owner-approved 2026-10-25 provider onboarding amendment coordinates
ADR-081/133/146: Bedrock, Azure, Vertex and Cloudflare join the closed
registration-only provider set. Connection presentation consumes plugin
declarations. A separate Ollama setup capability may manage the Core host's
runtime and selected models only after an explicit, bounded setup review.
Inference, discovery, activation and runtime expansion remain effect-free with
respect to installation. Setup progress and recovery do not confer inference
authority. This is architecture approval, not release qualification.

The owner-approved 2026-10-25 ADR-153 v5 workspace amendment admits trusted
human-directed browser file presentation, declared dedicated-worker computation
and exact packaged resource reads, coordinated with ADR-118 custody. Files may
remain ordinary physical files without an internal artifact copy. File eligibility
and view consent grant no automatic filesystem effect; every action requires
trusted Shell interaction. Ordered v5 request identities remove lifetime replay
state accumulation. Existing v1-v4 profiles, autonomous capability policy and
Core server filesystem authority remain unchanged. No new decision identity or
normative companion is introduced; implementation evidence is separate.

The owner-approved 2026-10-25 pre-public context cutover coordinates ADR-071/081/131
(model budget facts and measurement), ADR-095/138 (shared plugin compaction),
ADR-105 (derived-source lineage), ADR-097 (Profile binding and consent distinct from
operational budget settings), ADR-171 (independent router compaction/recent mode
and a combined permission review), ADR-159 (settled
tool-context retention), and ADR-137 (typed progress). It replaces fixed
conversation windows with model-aware preparation and explicit module fallback
settings. Fresh environments are required; no old development-home compatibility
is requested. ADR-175 still owns the single selected database; ADR-097 owns exact
Profile binding, ADR-115 retains its narrow composite operation, and ADR-167 owns
operational failures rather than ordinary progress. This approval is architecture
authority, not evidence that implementation or release qualification has passed.

ADR-095's 2026-11-02 clarification permits bounded content-free metadata supplied
at admitted compaction dispatch to be read locally. Source loading, new handles,
model effects and publication retain authority; no permission verdict is cached.
The coordinated ADR-071/095 measurement-ownership clarification assigns fresh
disclosure/result checks to the native measurement owner. Compaction does not
repeat model admission around that protected host callback. Internal prepared
requests undergo identity/payload/budget validation; actual dispatch, source
access and publication retain their independent checks.
ADR-095's 2026-11-03 clarification assigns initial Profile/compactor selection to
one coherent Context phase and uses one explicit detached-fact read contract.
Empty host tool exchange data has no retention effect; nonempty retention and
later disclosure retain their separate authority.
With ADR-123/175, the same 2026-11-03 clarification assigns pure local Context
preparation to one fresh Run/model/Memory/Context acquisition. Computer resource
resolution stays at actual role admission; selected remote-parent and retained
tool-source callbacks remain mandatory. Actual dispatch revalidates its bound
participants. A retained-fact cache miss stays inside the original snapshot;
constructing an inert operation owner opens no preliminary database phase.

[ADR-176](decisions/extensions/ADR-176-authenticated-registry-publication-and-local-package-acquisition.md)
admits TUF-authenticated publication and explicit local package acquisition into
the existing plugin lifecycle. Separately consented trust, immutable release
coordinates, bounded package verification and canonical receipts preserve local
source authority. Publication atomically couples visible membership with verified
package availability. Acquisition observations advance the source revision; v1
browse identity remains unchanged. Official plugins may share an owner-maintained
monorepo. Its exact companion defines the signed repository and archive profile.
Its owner-approved 2026-10-13 contributor amendment admits Registry-owned
publisher enrollment, immutable private submissions, explicit license policy,
proved declarative automatic approval, human review and isolated release signing.
Ordinary braneID sessions, scanners and public intake never gain signing authority;
private deployments retain independent issuers, stores and roots.
Its 2026-10-14 notification clarification keeps email invitations and status
notifications outside reviewer grants and signed publication authority.

[ADR-173](decisions/governance/ADR-173-stable-principals-and-private-resource-authority.md)
owns stable offline principals, optional context-scoped external identity and
private resource authority. Login, resource access, capabilities and administrator
roles remain distinct; the local HTTP bearer is not person identity. Its coordinated
2026-10-05 ADR-143 clarification retains only content-free, canonically proven
private deletion receipt and cleanup authority after graph removal, never content
read, restoration or new-key success.
Its coordinated restoration amendment preserves principals and ownership while
requiring exact new-history membership/grant reconfirmation and newly issued API
proof beyond cutover; it does not equate token issuance with interactive sign-in.
Its 2026-10-12 ID restoration amendment requires closed maintenance and independent
current-state reconciliation before preserving passwords. Restored sessions,
one-time credentials, consent and signing keys are retired; client reopening
requires separate current registration/resource reconciliation and operator
approval. Same-deployment identity remains stable. This is ID's independent
authority, not Core restoration or a promise of immediate cached-token revocation.
Its same-day lifecycle clarification separates reconciliation, explicit client
repair and final completion. Completion verifies the approved registrations and
consumes the repair window; fresh confidential credentials are retained before
activation. No current revocation, owner binding or shared resource policy is
implicitly replaced by repair.
Its owner-approved 2026-10-14 enrollment amendment admits explicitly configured
self-service registration with verified email, library-owned recovery and bounded
transactional mail. Consented verified contact claims grant no application role;
private enrollment and transport remain independently configured.
[ADR-174](decisions/surfaces/ADR-174-managed-core-service-and-maintenance-authority.md)
owns the designated managed Core service, independently enrolled opaque node
credentials, origin-node execution, current disclosure authority, independent
maintenance proof and transaction/DDL handoff. Separate old-attempt evidence
authority grants no new work or unknown-outcome rewrite. Its 2026-10-05
owner-confirmed queue clarification requires an exact human-session Resume arm,
fresh human/enrolled-origin proof and atomic head acceptance. Sign-out, expiry or
restart closes new promotion; accepted attempts retain their separate custody.
Recognized restoration retains newer/uncertain work metadata for independent
operator review and disposition, never old-credential intake or effect replay.
Its coordinated ADR-132 clarification admits bounded private artifact import
and exact-version retrieval under the same current service/resource authority,
without admitting Agent attachments or sharing local material on context join.
[ADR-175](decisions/substrate/ADR-175-startup-selected-core-storage-adapters.md)
owns independently admitted startup storage, SQLite as bundled default and
engine-independent persistence invariants. Feature activation and logical plugin
ownership remain separate. Its coordinated ADR-010 clarification persists explicit
grants through the selected Core adapter without changing local grant authority,
tuple, lifecycle, registered risk or fixed recovery. Its native pre-Core setup
profile has distinct temporary authority and recoverable owned OS-vault credential
custody; it neither depends on database-backed browser bindings nor becomes
ordinary Core authority. Managed maintenance retains ADR-174's exact independent
operator and drain boundaries.
Its owner-approved 2026-10-30 lifecycle amendment retains one selected services
instance with bounded reusable transports below ordinary facets and mandatory
host-owned closure. Consumers settle before storage closes and process maintenance
exclusion ends; active or failed cleanup is not settlement. Existing exact API
digest admission rejects stale packages before import. Immutable contract/binding
identity and feature-plugin APIs remain unchanged; no no-op lifecycle fallback,
new decision identity or normative companion is introduced.
ADR-175 remains within the bounded architecture-review length. Pool budgets, tests
and algorithms remain in non-authoritative implementation evidence.
ADR-123's 2026-11-03 content-sealing clarification requires zero storage acquisitions
for sealing worker-supplied text and acknowledging it. Worker/session custody,
ordering, lifetime and local cancellation exclusion remain; no effect or later
result-release authority follows. Its existing exact companion records the boundary.
This clarifies existing local protocol semantics without a new decision or identity.
ADR-175/123's owner-approved 2026-11-03 model-start amendment puts authority checks,
selection, intent and the exact child started fact in one serialized writer. Closed
commands return exact facts after acknowledged commit and confirmed cleanup without
a separate preflight or routine start reread. Known abort rolls back the whole start;
unknown commit or failed cleanup grants no dispatch or retry. ADR-123's existing exact
companion records the order; terminal commits and receipts remain separate.
Its owner-approved 2026-10-31 vector-reuse amendment, coordinated with ADR-161,
shares immutable projection artifacts and exact logical base membership while
bounding each slot-based serving scope to two owned slots. Under the 2026-11-25
Oracle conversation amendment the database snapshot pins published membership
over one stable embeddings table per configured space. Query custody spans the complete
callback and native cleanup; reuse cannot evade readers or uncertain outcomes.
The unreleased v1 inheritance contract is corrected in place without legacy
compatibility. Operator DDL and per-engine recipe/resource admission remain separate.
Its owner-approved 2026-10-31 operation-custody amendment, coordinated with ADR-160,
retains detached typed facts under fresh complete dependency evidence and retains
structural admission only under protected generation/maintenance custody. Committed
cross-process change evidence remains separate from rollback-sensitive native
witnesses. Closed acquisitions use the actual fresh visibility cut; generic and
admitted plugin database callbacks keep their guards. Fixed commands preserve
canonical order, CAS and recovery commits; exact committed receipts remain distinct
from current authority. The existing ADR-160 companion fixes direct OAuth boundaries,
conditional refresh confirmation substitution and pure scan/durable settlement
separation. Plugin ownership, scoped online vector availability, external authority
and unknown outcomes remain unchanged. These are bounded amendments to existing
owners; SQL budgets and migration inventories are non-authoritative evidence.
Its 2026-11-02 clarification permits composing existing bounded typed fact sets under
the same selected history and private scope. Consumers validate raw facts after
native cleanup; actual callback and effect boundaries retain their freshness checks.
Its owner-approved 2026-11-03 command-result amendment replaces routine independent
canonical-event and model-start receipt reads with exact results after acknowledged commit and confirmed
scope cleanup. Known commit and cleanup failure remain separate; unknown acknowledgement
permits no replay. ADR-123's aggregate Run receipts and current effect/delivery authority remain.
The coordinated ADR-122/123/175 Move-receipt amendment validates the shared lifecycle's
exact T1/T2 facts inside each writer. Only acknowledged commit and confirmed cleanup
permit post-commit custody notification, effect dispatch or known settlement. Receipt
validation cannot mutate storage. Inert lifecycle construction and prefix staging open
no storage; the claim validates the complete durable prefix. Direct-supervised Computer
execution and separate current delivery authority retain their existing contracts.
The coordinated observation clarification makes one coherent read's observation point
explicit for pure validators after cleanup. A subsequent mutation is observed at the
next operation; facts never carry authority across an actual callback or effect boundary.
The 2026-11-03 clarification also permits host metadata validators to use their caller's
owned transaction and exact history, without independent read sessions or publication
of provisional frontiers. Plugin database callbacks retain their separate custody.
The 2026-11-05 ADR-159/175 clarification applies that same operation ownership to
uncached Profile consumers. Generation cache limits affect retention only; cold
preparation captures consumer-local inert metadata before storage, and operation
participants compare it without re-entering provider preparation.
That clarification also joins Profile grant inspection/mutation to their selected
phase: prepared child, service and channel checks share its facts; exact grant
revisions and receipts are validated before commit, then released after confirmed
cleanup. Independent duplicate reconciliation cannot renew withdrawn authority.
The coordinated ADR-121/175 handle clarification keeps construction and local lifetime
checks free of storage acquisitions. Captured release metadata conveys no authority;
actual callbacks still acquire fresh authority after waiting and retain their guards.
The owner-approved 2026-10-31 maintenance-input clarification permits only a typed
record-preparation snapshot under full canonical operator admission when ordinary
readiness is blocked. It binds the selected revision/history and one plugin's
lifecycle/activity; it grants no DDL authority, ordinary fallback or generic callback.
Preparation still rechecks under maintenance custody.
The 2026-11-04 editorial consolidation removes duplicated ADR-175 Status chronology
and incorporates its unique clauses into the decision, preserving setup, recovery,
plugin, vector and operation ownership. ADR-159's amendment metadata is also shortened.
Their existing below-400 and below-450 line limits remain; no decision identity,
precedence, normative companion or legacy-map change follows.
Its 2026-10-12 inspection clarification permits an explicit selected-adapter
connection probe with transient credentials, without vault or database writes;
passing the probe grants no initialization authority.
Its owner-directed 2026-10-25 amendment with ADR-001 consolidates private
pre-release SQL histories into fresh-install baselines with equivalent final
schemas. Existing development stores and receipts are not rewritten; their
later reset remains a separate owner action. Native DDL uncertainty and receipt
validation remain exact, and future changes append checksummed forward migrations.
Its owner-approved 2026-10-24 amendment admits explicit same-tab setup renewal through
separate memory-only proof within the original four-hour native session. Action credentials
remain at most fifteen minutes; renewal rotates both credentials and never replays an effect.
An initial link, expired action bearer or ordinary Shell authority cannot renew setup. Closing
the owner or continuing to Core retires renewal custody. The concrete expired-setup experience,
finite delegated-authority consequence and alternatives of repeated native relaunch or a new
browser-to-native bridge establish the admission review. ADR-175 owns this bounded choice,
with reciprocal ADR-162 metadata; no new number, companion or retired identity is needed.
The same-deployment restoration amendment preserves immutable initialization,
advances current history under an external admission anchor, and requires a
captured complete current tail. ADR-143 known deletion exclusions survive; missing
tail disaster recovery and deployment transfer remain outside the initial profile.
Acceptance authorizes implementation, not engine or
enterprise production eligibility. No normative companion is introduced.
Its 2026-10-10 factory clarification keeps private bootstrap files and credential
ownership with the host. Bundled and separately packaged storage implementations
consume the same captured revision, destination and read-only credential contract;
the contract's availability does not itself admit an external package.
Its setup clarification selects an exact admitted provider artifact and renders
bounded inert non-secret field declarations. Adapter ports own credential probes;
the host still creates references and owns vault custody and recovery.
Its 2026-10-12 transport amendment admits explicit personal loopback TCP,
verified TLS otherwise, driver/system trust and bounded public CA import;
managed/network downgrades remain forbidden.
Its owner-directed 2026-10-16 amendment requires one selected database for all
instance-owned relational state, including Memory and relevance vectors, private
operation ledgers and structured message/business content. Physical file bytes
remain in the file store; their metadata and relationships remain in the DB.
The owner's same-day clarification requires at least 3NF for relational models,
explicit keys and database-enforced relationships. Preserved JSON encodings do
not substitute for that model; canonical events and rebuildable projections keep
their existing roles. Schema review remains part of the correction.
The owner then explicitly removed legacy-data import and backward compatibility
from this pre-release correction, authorizing fresh databases and a reset of the
development environment when the replacement is ready. This does not authorize
resetting other deployments. Fresh-instance correctness and current-version
backup/restore remain required; compatibility work is not a cutover gate.
ADR-013/121/150/156/158/161 retain logical ownership and effect/authority semantics,
but no longer require separate plugin SQLite files. Missing backend capabilities
never authorize fallback. Existing implementations require explicit correction.
The admission review found concrete Memory/relevance and message/record consumers,
durable placement and recovery consequences, and the alternatives of retaining
split stores or using one database with logical isolation. The owner chose the
latter. ADR-175 already owns selected persistence, so this is a bounded amendment;
no identity retires, no new number or normative companion is introduced.

The owner-approved 2026-10-17 amendment to ADR-175, coordinated with ADR-161,
admits bounded online native vector provisioning by the selected trusted adapter
using separate operator credentials. Normal runtime credentials retain no DDL.
Exact space/generation objects, durable Job/event intent and catalog reconciliation
bound this exception; general migrations and restoration retain full exclusion.
The pure relevance planner may consume bounded validated storage capabilities,
without receiving I/O or maintenance authority. Chosen native index semantics
are sealed into the ranking descriptor and never silently substituted.
New model dimensions create concrete pressure; authority and recovery are durable
consequences. Offline-only provisioning and runtime DDL are the alternatives.
This is an engine-independent amendment owned by ADR-175/161, not a new decision
identity or normative companion. Implementation and engine qualification remain
separate from this approval.

The 2026-11-25 owner-approved amendment to ADR-161 and ADR-175 selects one
database-indexed table per configured Oracle conversation embedding space.
Explicit setup and upgrade own DDL. Transactional membership publishes new chat
vectors while preserving current-generation and source authority.

The 2026-10-31 admission review found concrete message and record projection
consumers repeatedly copying completed bases and constructing native indexes.
Logical generation ownership, shared artifact retention, query custody and the
public storage operation are durable choices. Per-generation copies, bounded
serving reuse and deferral are materially different alternatives; the owner chose
bounded reuse and direct correction of unreleased v1, not a compatibility layer.
ADR-161 owns projection semantics and ADR-175 physical persistence, so bounded
reciprocal amendments suffice: no new ADR number, retired identity or normative
companion is needed. Their additional text records these enduring boundaries;
algorithm recipes, cost thresholds and experiments remain non-authoritative.
The decision does not infer an Oracle limitation from unavailable diagnostics:
native VECTOR/ANN internals are trusted, optional counters are not admission
prerequisites, and native result correctness remains required. Resource work
targets Branespace's redundant SQL, connections, copying and explicit rebuilds.

The owner-approved 2026-10-17 record-storage amendment to ADR-175/150, coordinated
with ADR-013, admits adapter-owned native field/child tables and foreign keys from
exact plugin declarations. Exclusive maintenance precedes activation success;
active work postpones it. No feature SQL, runtime DDL, JSON/EAV fallback or new
online exception follows. Normalized intent/catalog reconciliation and retained
historical schemas participate in recovery. Exact nested historical references
preserve captured versions. Generic display projections remain rebuildable.
The same approval clarifies optional external plugin databases under ADR-154:
the one-database rule governs Branespace-managed state, while separately declared
external ownership, connections and policy remain available without hidden mirrors.
Concrete record plugins, durable identity/integrity/custody effects, and the
alternatives of Core-coded domain tables or JSON/EAV storage establish the admission
review. ADR-150 owns record meaning and ADR-175 owns selected physical persistence;
the choice applies across engines and releases. No new number, normative companion
or identity retirement is needed. Their existing scopes remain coherent after
consolidation review; implementation and qualification remain separate.

On 2026-11-27 the owner amended ADR-175's supervised record preparation with
ADR-013 and ADR-164. An accepted update has no overall time limit. The native
owner reports measured work and can stop between verified database steps. The
initiating browser retains access to this single update across reloads. The
local desktop launcher can reopen a retained update for a fresh browser using
a one-time scoped handoff. A person can explicitly resume once the owner
reconciles the original approval, installed release and database journal.
The previous hard window could expire mid-migration.
This extends the existing owners, without a new ADR, companion or retired identity.

The owner-approved 2026-10-25 record-preparation handoff amendment, owned by
ADR-175 with reciprocal ADR-013/164 metadata, admits an exact authenticated Web
activation as pending native work before activation success. Admission reserves idle custody,
exempting only the initiating HTTP response. Post-response proven shutdown releases shared
runtime custody; a supported native supervisor obtains exclusive maintenance and revalidates
instance/history, plugin source/artifact/declarations
and preserved HTTP actor/Origin authority. CLI and Web share preparation and activation
rules while retaining consumer-specific custody orchestration. Only durable outcome and
verified new-runtime correspondence establish success; ambiguity grants no automatic retry.
Installed and fixed-origin development supervisors may own the handoff only with a proven
custody transition; unsupported or unsupervised Web refuses actionably before effects.
No plugin restart control, generic DDL or online maintenance exception follows.
A live Web runtime holding shared storage custody is the
concrete pressure; bounded delegation and exact settlement are the durable consequences.
Manual stop/CLI preparation and runtime DDL are the alternatives. Existing selected-storage,
activation and supervisor owners govern this cross-consumer choice: no new number,
companion or retired identity is needed. Shared readiness rules remain in shared services;
transport and native process ownership do not move into those rules.

Its owner-approved 2026-10-16 amendment permits an exact ADR-162 update action to
delegate compatible admission of the already selected storage provider and store.
Forward-maintenance scope and provider backup/recovery prerequisites precede file
replacement; exclusion and canonical receipts remain mandatory. Other provider or
destination choices, incompatible/unknown maintenance and uncertain completion
retain guided recovery. Managed ADR-174 authority remains unchanged.
The owner-approved 2026-10-22 forward-recovery amendment permits explicit restoration
from an earlier backup through an exact trusted adapter route while retaining the current
selected artifact/schema and destination. Immutable source validation, native preparation,
complete current-tail/deletion retention and canonical admission provenance remain mandatory;
no admission-event fabrication, history renumbering, downgrade or automatic restore follows.
A code-only update invalidating its prior backup supplies concrete pressure. The durable
recovery contract and alternatives (same-revision refusal or excluded downgrade) belong to
ADR-175, coordinated with ADR-162's existing capture-only delegation. This bounded, engine-
independent amendment needs no new number, companion or identity retirement. Implementation
and transition qualification remain separate; no historical dev-data importer is authorized.

The owner-approved 2026-10-22 SQL Server scope amendment requires a dedicated database per
Core instance, with ID and unrelated applications in separate databases on the same server.
Native whole-database recovery is the concrete pressure; database ownership and operator scope
are durable. Shared schemas with custom reconstruction and deferral were the alternatives.
ADR-175 owns this boundary, so this is an in-place amendment, not a new decision. Other engines'
cohosting rules, runtime privileges and ADR-173's independent ID recovery remain unchanged.
The tradeoff is separate database provisioning in exchange for native backup/restore. Exact media,
workspace and permission checks remain implementation work. No new companion or retired identity
is introduced; existing normal-update capture authority and release qualification are unchanged.

The owner-approved 2026-10-22 SQL Server media amendment admits a DBA-provisioned folder
shared only by Core, SQL Server and their existing administrators. Explicit paths and access
metadata bind temporary native media; bounded streaming produces the private final archive.
A server-written native backup is the concrete pressure. File custody is durable; custom row
reconstruction, a new transfer service and deferral are the alternatives. ADR-175 owns the
existing recovery boundary, so this is an in-place amendment with no new number, companion,
retired identity or second store. Provisioning cost buys a native route without broad SQL
privileges. Normal-update capture and explicit-restoration authority remain unchanged;
implementation and native-platform qualification remain separate.

The owner-approved 2026-10-18 amendment extends same-instance backup and explicit
restoration to personal native ownership without managed enrollment. The selected
adapter captures the database; file/configuration archives remain separate and bound
to the same manifest. Exclusive custody, independent history anchor, complete current
tail, known-deletion exclusions, new-history admission and uncertainty rules remain.
Updates may create the required recovery point, never restore it automatically. Selected
sessions expose the already captured history pin; this cannot adopt database history.
ADR-162 clarifies the existing personal recovery consequence: prior-history browser
registrations stay historical; the native owner may use ordinary fresh dual-proof
pairing. Current-history eligibility also bounds active quotas and cannot be minted
by replaying a prior registration. No new pairing mechanism, grant, identity or
normative companion follows; ADR-162's existing exact companion records the lookup rule.
ADR-134 applies that approved recovery boundary to personal work: canonical current
history bounds worker selection, active-turn exclusion and input capacity; historical
facts remain inspectable without mutation or replay. New personal work retains ordinary
control defaults and permission checks, without managed enrollment or Resume authority.
ADR-171 applies that history boundary to routing reservations, owner recovery and
target handoff: historical receipts remain readable without mutation or replay.
ADR-172 applies the same boundary to scheduled occurrences and current capacity;
explicit resumption captures a new definition and future due time without replay.
Personal remote update recovery is the concrete consumer; retained identity, ownership
and recovery authority are durable. Managed conversion and deferral were the alternatives.
This engine-independent choice fits ADR-175 with reciprocal ADR-162/134/171/172 metadata, not a new
number or normative companion; no identity retires and LEGACY-MAP remains unchanged.
Implementation and qualification are separate.

The 2026-10-05 admission review found three independent decisions: person/resource
authority, managed deployment ownership and startup persistence trust. Folding
these into local transport or SQLite mechanics would hide new authority. Their
reciprocal amendments preserve existing local profiles and effect semantics.
No prior identity is retired; ADR-172 remains reserved and current.

The bounded setup and managed-queue amendments retain those owners: startup trust
and boot credential custody belong to ADR-175; enrolled-origin promotion and
maintenance belong to ADR-174; pending-input lifecycle remains ADR-134. Review
found no independent new decision requiring another number or consolidation:
merging them would combine startup trust, resource lifecycle and runtime authority.
Existing personal queue and ordinary browser/secret profiles remain unchanged.
No identity retires and no normative companion is added.

The coordinated restore amendment passed the same admission questions: recognized
same-deployment rollback forces lineage, authority and retained-evidence rules,
but none requires a new owner or ADR identity. ADR-175 owns the external anchor
and lineage, ADR-174 closed maintenance and old-attempt custody, ADR-173 renewed
membership/grants/proof, ADR-134 current-history intake cohorts and historical
inspection, and ADR-143 preserved deletion exclusions. It does not
authorize continuous rollback detection, ID recovery or a production-ready backup
implementation. No retired identity or companion changes.

The subsequent bounded ADR-173 ID recovery amendment applies the owner's explicit
password-preservation decision to a native rollback that revived a revoked session,
used code and replaced password. Its current-state proof and credential authority
are durable, but their owner already exists in ADR-173: the novelty gate rejects
a new number. Resetting all passwords and deferring ID recovery were alternatives;
reconciliation preserves only independently proven current credentials. Core's
restore decision remains unchanged; no identity retires or companion is added.

The bounded ADR-010/175 grant-persistence clarification passed all admission
questions: existing permission commands, inspection and preflight force selection
now (**concrete pressure**); canonical policy persistence is **durable** and
engine-independent (**stability**). A separate local policy database splits Core
authority, while deferral leaves those consumers SQLite-bound (**alternatives**).
Existing ADR-010 policy and ADR-175 persistence cover the choice (**novelty** and
**ownership**). Consolidation would mix permission semantics with startup trust;
this amendment adds no distinct owner, decision, companion or retired identity.

[ADR-172](decisions/agents/ADR-172-plugin-owned-schedules-and-core-owned-occurrences.md)
owns replaceable calendar calculation, canonical scheduled occurrence admission,
skipped missed runs, and finite deferred local presentation custody. It adds the
first-party local scheduler to onboarding; existing Profile, model and effect
authority remain separate. Conversation reuse is configurable and defaults to
a fresh conversation per run. Its owner-approved 2026-10-17 amendment, coordinated
with ADR-143/173, retains content-free, relationally enforced deleted-conversation
references and terminal occurrence outcomes. Deletion pauses current reuse tasks
for explicit review; new-conversation tasks retain their state. No replay or
conversation access is granted. The reproduced delete/reopen failure supplies
concrete pressure; retained history and future admission are durable consequences.
Keeping live branes, cascading history and forbidding deletion are alternatives.
Existing scheduling/deletion owners cover this engine-independent choice, so no
new decision number, retired identity or normative companion is required.

ADR-148's owner-approved 2026-10-03 Web-budget amendment, coordinated with
ADR-081/159, separates a finite configurable provider request budget from result
validation. Completed, validated answers survive observed action overruns with
content-free numeric diagnostics. The requested limit is not a provider-side
cost guarantee; existing completion, source/byte bounds, exact authority and
no-replay rules remain. Its same-day result amendment replaces all-actions-completed
validation with completed response/answer and at least one completed native Web action.
Known unsuccessful or unfinished action evidence is discarded with content-free counts;
statuses are never rewritten. Unknown statuses, incomplete envelopes and transport
timeouts still fail. The public Web/image contracts and Run budgets are unchanged.

ADR-171's owner-approved 2026-10-01 pre-execution routing boundary adds the
plugin-owned `profile.route.v1` capability and independent
`profile.routing.preset.v1` family. A finite set of exact saved executable
Profiles bounds selection; optional classifier inference has separate exact
disclosure and model authority. Only valid uncertainty may use an explicitly
configured fallback. Core reserves and records the decision before ordinary
submission, preserving idempotency, the conversation busy fence and uncertain
outcomes. The selected routing Profile remains separate from actual execution.
Its 2026-11-09 clarification preserves the exact personal queue parent through
the destination writer and observes a delayed acknowledgement only from the same
live destination owner, within the original deadline and without resubmission.
Its same-day bounded callback amendment permits an optional positive output-token
limit; omission uses the shared model-aware router context budget while fixed result bounds and
single-attempt semantics remain unchanged.
The 2026-11-23 ADR-071/136/159/171 amendment distinguishes profile input authority
from provider vision support. An image-only reduction at handoff is recorded. A
definitive model modality rejection permits one measured reduction on the same
model. Permission failures and uncertain outcomes retain their ordinary handling.
ADR-071's 2026-11-25 clarification permits the destination review to preselect
selected files using the exact model's provider-reported image input support.
Its 2026-10-15 initial-classifier amendment permits trusted setup to save one
validated choice when settings are absent: plugin-authored defaults precede the
exact saved Basic Inference default. ADR-064/097/127 are amended only for this
initialization; discovery remains inert, saved edits win, and later default
changes, message dispatch and listings do not rewrite settings or grant authority.
Existing engines, model packages, target grants and active Runs are unchanged.
Its 2026-10-15 destination amendment admits current workspace-v5 Agents alongside
model-only and function-tool Profiles. ADR-134/135 retain ordinary sequential
submission, exact presenter, captured Run limits and receipt linkage. Earlier
families remain excluded; no conversion, automatic candidate insertion or grant
is implied. ADR-159's function-tool catalog preflight and upgrade rules stay exact.
ADR-159's owner-approved 2026-10-02 unified-callable amendment adds one v4
model-facing catalogue and correlated exchange, with provider-owned representation.
Existing selected native/plugin owners retain exact permissions, effects, budgets
and uncertainty; old packages and Profiles are unchanged. ADR-071/081/117/123/136/148/165
are reciprocal only for this additive boundary; the existing companion fixes limits.

ADR-159's owner-authorized 2026-10-03 argument-normalization clarification admits
one optional pure provider SDK for bounded lexical repair of complete argument
objects. Native schema codecs remain reversible and provider-owned; Core keeps
exact schemas, duplicate-key rejection, approval and effect settlement. Truncated
or multiple argument documents receive no inferred completion or prefix dispatch.

The coordinated ADR-159/171 2026-10-02 clarification composes existing local
catalog-readiness preflight for the chosen Agent before ordinary submission.
Original presenter custody, active exact catalog grants, saved lineage,
at-most-one discovery and the original routing deadline remain binding.
Catalog uncertainty never becomes permission to retry or reroute; existing
catalog and credential owners retain any already admitted work.

ADR-159's owner-approved 2026-10-01 refresh-handoff clarification permits one
fresh exact review after confirmed successful OAuth renewal exhausts the old
review before catalog reservation. The original preparation budget, unchanged
selection/grant, at-most-one discovery, and ADR-160's no-uncertain-retry fences
remain. Typed recovery opens the affected connection without granting authority.

ADR-159's owner-approved 2026-09-30 catalog-lifetime amendment, coordinated with
ADR-170, keeps 300-second freshness for new Run admission. An admitted Run retains
its immutable selected definitions and pinned lineage within its original finite
approved lifetime. Catalog age alone no longer shortens invocation or settlement;
operation deadlines, revocation, current authority and permanent observed-mismatch
quarantine remain binding. No rediscovery, witness replacement or existing Run,
approval or operation extension is admitted. The explicit tradeoff is a longer
window of undetected remote change; public packages and ADR-160 custody stay exact.

ADR-159's owner-approved 2026-09-30 temporary-debugger amendment, coordinated
with ADR-071/123, admits explicitly enabled bounded process-memory copies of
prepared portable requests, separately from unchanged execution custody and
content-free durable audit. Exact Profile revisions and actual Run/model calls
remain distinct from configuration; no wire capture, restart recovery or replay
is admitted. Editable Engine guidance stays plugin-owned settings with current
revision fences. The existing companion fixes limits and clear/disable semantics.

ADR-159's owner-approved 2026-09-30 instruction-separation amendment, coordinated
with ADR-071/081/123/136, adds contextual-tools v3 model and Agent identities.
Explicit Engine instruction handles and context retain separate content-free
lineage; provider plugins own native instruction-channel translation. Historical
packages, profiles and selections remain immutable, explicit replacement needs
existing permission review, and no flattening fallback or continuation state is
admitted. The existing ADR-159 companion fixes this bounded seam; no new ADR or
companion is introduced.

ADR-161's owner-approved 2026-09-30 amendment, coordinated with ADR-118/121/156/157,
separates completed projection compatibility from current runtime authority.
Verified same-semantic vectors survive embedding, source or relevance-provider
release changes; a changed route needs a fresh current-authority Job and model-free
transfer of its exact proved base. Historical Jobs and uncertainty stay immutable.
Current grants never arise from compatibility, meaningful semantic changes still
require rebuilding, and unavailable proof is not evidence of required reindexing.
No new ADR, companion, vector relabeling or cross-authority fallback is introduced.
Its owner-approved 2026-10-01 amendment admits proved semantically neutral source-settings
revisions for the same Core-local dataset. Canonical Job/settings history reconstructs
the old scope exactly; current grants and a fresh route Job remain mandatory.

ADR-159's owner-approved 2026-09-30 amendment, coordinated with ADR-121/163,
uses additive context-disclosure v5 for function-tool Profiles. Closed host-derived
Memory intent replaces operational Memory commitments while exact per-Run
bindings, empty Recall's no-egress behavior and invocation checks stay intact.
Explicit new consent covers prospective selected recipients; fresh equivalent
semantics may reuse an unrevoked grant across internal revisions or change-back.
Historical v3/v4 grants never authorize v5, and stale custody or revoked authority
never revives. No new ADR identity or consent-churn counter is introduced.

ADR-156/167's owner-approved 2026-09-28 amendment separates host-local read-only
query availability from historical uncertainty. A new complete/current query may
resolve captured same-scope incidents; old receipts, external-effect uncertainty,
exact revision fences and no-replay rules remain unchanged.

ADR-156's 2026-09-28 clarification keeps lexical/embedding hybrid cosine in its
provider-owned versioned ranking space. The Shell's local cutoff remains
independent of federation and feedback. ADR-153/159's coordinated tool-result
view amendment admits opt-in bounded presentation snapshots of successful typed
tools, without retaining raw transcripts or changing existing CRUD contracts.

ADR-153's owner-directed 2026-10-04 automatic-view amendment replaces repeated
v4 pre-mount consent with automatic presentation of eligible captured results.
The particle's Revoke automatic view action closes its frame and persists a
browser-local per-result opt-out; manual opening and re-enabling remain explicit.
Exact renderer/source/provenance checks, bounded frames, feedback eligibility,
and v1/v2/v3 consent and effect boundaries remain unchanged.

ADR-150/153/154/159's coordinated owner-approved 2026-10-04 correction separates
core-local source identity from settings revision and historical tool-result
disclosure from live-tool preparation. Existing local bindings require exact
owner-proved equivalence; actual source, release, scope and live permission
checks remain. External authority contracts and retained capture bytes are unchanged.

ADR-153's owner-directed 2026-11-26 amendment lets a verified newer release of
the same installed plugin present its existing v4 result snapshots automatically
when the complete card declaration and read-only result contract match. Capture
provenance belongs to the original invocation. Asset and content reads remain
bound to the exact current renderer, and per-result opt-outs survive updates.
The owner-approved historical-name amendment on the same date lets a v4
renderer request only the same-plugin display labels for the exact local
record revisions in its bound result, under the originating read scope.

The 2026-11-25 in-place amendments to ADR-123 and ADR-159 admit explicit
Web Shell consent for repeated work in one request. The original live Run,
worker, presenter and exact authority bound each reuse. Computer consent covers
a reviewed command and working directory. Tool consent covers one reviewed
tool and recipient with the effects disclosed for that tool.
The same amendments also admit an explicit connection-wide choice for the finite
MCP tools named in the review and a read-only local folder choice. Folder access
requires a provider-enforced directory boundary. File edits and model disclosure
require independent decisions. Every new prompt starts a separate Run.

ADR-159's owner-approved 2026-09-28 amendment extends explicit remembered consent
to SDK execution-context typed tools, scoped to the exact conversation, Profile
and tool authority. Future validated arguments may include writes. Separate
typed consent identities preserve the existing MCP records and scopes; ordinary
grants, revocation, per-call dispatch fences and uncertain-effect rules remain.

ADR-159's owner-approved 2026-09-27 generic execution-context amendment admits
plugin-defined typed tools with optional, finite host-service dependencies and
an invocation-bound effect acknowledgement. The generic SDK owns no application
grammar. Saved v2 bindings seal the context and service fingerprints; existing
v1 bindings retain their exact semantics. ADR-150/154 admit canonical records as
one optional service through their existing authority and mutation owners.
Service authority remains conjunctive with Agent tool grants. This introduces
neither SQL into Core nor a replacement for existing CRUD contracts.

ADR-153's owner-approved 2026-09-27 appearance amendment permits an opt-in,
bounded presentation subscription on existing installed-view bridges. Effective
theme values update the same frame; records, effects, consent, verified assets
and prior views' unsolicited traffic remain unchanged. UIKit use is optional.

ADR-153's owner-approved 2026-09-25 amendment adds v3 contextual installed
plugin views. Exact verified renderers bind to current authority-qualified
subjects under ephemeral renderer-and-conversation disclosure consent; semantic
rank churn does not retarget active editors. Declared operations remain typed
and policy-mediated. Bound full-record proposals require independent schema,
revision and authority checks plus trusted review before existing CRUD. It
amends ADR-064/151/152/154 only for this new path; v1/v2, relevance authority and
the installed-code trust limit remain exact. No new ADR identity is allocated.
The coordinated ADR-150/154 amendment admits an optional host-private expected
authority equality guard on reads/replacements, including the existing complete
scope digest, so a dataset switch cannot retarget an open contextual editor.

ADR-170 owns locally paired remote channel conversation and approval authority.
Exact account/chat/participant and Profile bindings govern a dedicated remote
origin. Core owns canonical admissions, single-use approvals, disclosure and
uncertain delivery; verified plugins own bounded transport. It amends
ADR-004/016/023/123/134/147/159 only for that route; local authority remains exact.
The 2026-09-27 clarification locates local setup in a contract-derived trusted
module, retains distinct native capabilities and a separately reviewed Core
host policy, and binds managed listening to Core lifetime after turn recovery.
Its 2026-09-28 clarification lets a single-session transport send through the
exact route's live receive session: one attempt per send, no send custody beyond
the listener, no reconnect or retry, and unchanged v1 contract digests. Its
owner-approved 2026-09-28 amendment lets transport calls, never setup calls, use
the default connection of the provider plugin's single declared connection type
through ADR-074's lifecycle; a same-day clarification permits a pre-close
replacement on a service-announced refresh while unannounced loss still ends intake,
and another lets a polling transport repeat a failed read of the same unconfirmed
position at most three times without skipping or replaying input. A further
owner-approved amendment lets inspection and receive run a credential-free loopback
child listener for signed HTTPS push delivery through an operator-run tunnel; Core's
own HTTP node stays loopback-only.
The coordinated ADR-023/170 origin clarification keeps surface allowlists at
outer command admission. Bound internal model operations retain exact origin
provenance, parent authority and child grants without another surface allowlist;
this admits no new public command origin or invocation route.
The coordinated ADR-159/170 2026-09-27 remote preflight amendment permits one
bounded catalog refresh per selected source/client/connection before a fresh
admitted remote task, using the unchanged paired Profile and existing exact
catalog grants. Private route custody and canonical operation deduplication
retain all currentness, mismatch and uncertainty fences. Missing/changed
authority fails closed; no generic remote catalog command, new grant, changed
selected-definition adoption, uncertain retry or retained-Run renewal is added.
The coordinated 2026-11-16 amendment applies selected-tool equivalence to this same
remote boundary; unrelated catalog changes grant nothing and legacy conflicts stay blocked.

ADR-169 owns a durable local-operator notification inbox and read-only ongoing
work projection. Read/dismiss state is independent of operational recovery.
Core owners publish through kernel ports; the initial plugin entry is a bounded,
revoked app-lifecycle hook publisher, never a model-output side channel.
Existing Job, turn, relevance, and Memory owners retain execution and progress.
Its 2026-10-04 in-place amendment admits opt-in browser-local desktop alerts
with fixed private-content-free wording and navigation-only clicks while the
Shell is running, including uncertain outcomes; no remote push or delivery
guarantee is introduced.
The 2026-11-23 amendment keeps successful Agent replies in their conversations
and omits both inbox notices and desktop alerts for those replies.

ADR-016/118's 2026-09-25 clarification permits private loaded-release Python
module namespaces for concurrent verified in-process callbacks. Snapshot bytes,
logical import provenance, forbidden parent worker imports and all authority
fences remain exact. Private reflection entries have callback-scoped ownership;
legacy import cleanup cannot remove or resurrect them. This supplies neither
plugin thread-safety nor unbounded execution capacity.

ADR-123's 2026-09-25 approval-absence amendment permits a content-free `none`
read by an explicitly selected other live presenter only while the live Run
owner proves no approval is pending. Actor, authority scope, Shell Origin, and
host generation must match. Pending packets and decisions retain exact
Run-bound presenter affinity; no search, rebinding, grant, or effect is added.

ADR-081's owner-approved 2026-09-24 long-input amendment permits complete-text,
model-metadata-sized chunk preprocessing in embedding providers. Its exact
preprocessing identity binds the recipe and capacity; one-vector-per-input
contracts, live authority, explicit rebuilds and no uncertain-effect retry remain.

The owner-requested 2026-09-24 structured-generation amendment coordinates
ADR-071/081/121. It replaces native-schema-only admission with provider-owned
schema instructions and complete validated results, without finite model-name
gates. Native constraints are optional; bounded whole-output JSON framing may
be normalized. Exact packages, selected model/egress authority, Memory meaning,
completion evidence and no-retry rules remain unchanged. No ADR identity or
public package is replaced, and no live release is activated by this amendment.

The owner-approved 2026-09-21 ownership amendment coordinates ADR-123/147/159
and ADR-149/153. It retires the compiled Agentic Engine manager and app-wide
request-default template. Computer allowance and delegation lifetime are policy
ceilings for `computer.execute`'s delegated-authority profile, independent of
Engine implementation; current policy rejects excessive new admission, including
retained preparation, without rewriting sealed requests or prior grants.
Plugin declarations own implementation defaults and their user configuration.
Explicit response-construction selection has separate generic custody and review.
An atomic eventful conversion preserves valid saved numeric values and operator
selection while leaving historical events, accepted v1/v2/v3 meanings and public
packages unchanged. These bounded in-place corrections create no ADR identity.
ADR-123's 2026-09-22 clarification exposes the policy owner's field schema as
read-only inspection metadata for generic Shell forms. Backend validation,
canonical policy revision, grants and admission remain authoritative and unchanged.
Its owner-approved 2026-09-22 policy-ceiling amendment, coordinated with ADR-147/159,
removes the fixed 16-action and 3600-second upper limits from host-owned computer
authority envelopes. Current configured policy provides the operational ceiling;
positive exact numeric representation and timestamp arithmetic remain checked.
Initial values 16/1800 and historical accepted v1 readback remain unchanged.
Published plugin package bytes, digests, predicates and other protocol bounds
are unchanged; a larger policy never expands an already sealed request or grant.

ADR-159's owner-approved 2026-09-22 model-round policy amendment, coordinated
with ADR-123/147, replaces only its function-tool profiles' fixed 33 model-round
ceiling with a configurable `agent.run` policy. Initial/historical 33 remains;
positive exact representation has no arbitrary operational maximum. Preparation
captures the displayed snapshot; canonical `Job.created` metadata preserves it
before effects. Every later model admission obeys both captured and current
ceilings. Raising cannot enlarge a sealed Run; settlement remains available.
Plugin declarations own stopping preferences and the Shell renders owner schemas.
The 32 definition/proposal/invocation and 64 exchange capacities, published package
bytes, accepted-turn variants and other execution profiles remain unchanged.

ADR-153's owner-approved 2026-09-19 amendment places provider managers in their
own verified plugin artifacts and derives module settings/credentials from
activated declarations. Its additive v2 bridge admits finitely declared,
same-plugin operations through existing capability policy, exact contracts and
runtime sidecars (ADR-117/118); v1 remains unchanged. ADR-149's private Memory
custody and uncertain-effect rules remain in force. ADR-064 declarations remain
inert, and ADR-074 credentials remain host-owned.

ADR-007's 2026-09-24 clarification permits bounded source-owned catalog prose
for inspection and explicit Registry preparation, without executable release or
authority meaning. Its 2026-09-19 layout amendment permits one directory level for related
plugins inside an explicitly supplied source catalog. Flat catalogs, inert
discovery, manifest containment, duplicate-ID conflicts, and lifecycle authority
are unchanged; plugin directories and deeper descendants are never traversed.

ADR-007's 2026-11-11 in-place amendment lets a version 2 catalog sidecar name
one static preview image inside the plugin directory. Inventory inspection never
opens, inspects or hashes it; a host-owned read bound to the inspected source
and descriptor validates a bounded static PNG, JPEG or WebP and serves it to
trusted Shell code. Catalog prose and preview declarations introduce no new
executable identity or authority; existing manifest, declared runtime-resource
and signed-package integrity rules continue to apply to all included bytes.
There is no standalone preview packaging or remote registry preview protocol.

ADR-167 establishes one kernel-owned, event-backed operational-failure lifecycle
for declared plugin failures and safe host fallback observations. The bounded
active list is a projection; existing operation owners retain execution and
settlement. Recovery is explicit and capability-mediated, with current authority,
revision, and uncertain-effect fences. ADR-004 admits the shared fact boundary;
ADR-161 admits only exact-target recovery through its existing maintenance owner.
Normal means no unresolved observed failures in a complete current projection,
not universal plugin health. Status reads perform no recovery.
Its 2026-09-25 amendment keeps recovery evidence with each contract owner and
distinguishes ADR-156's proved completed response rejection from uncertain
execution. Exact-scope successful work and owner startup reconciliation can
publish conditional resolution; plugin identities and repair algorithms never
enter the shared kernel lifecycle. Historical unknown effects remain unchanged.
The 2026-11-26 clarification treats an owned conversation archive as an expected
end to a connectionless host-local lookup once its execution and child work close.
The owner may retire the archived availability scope from exact durable evidence.
Its 2026-09-27 clarification permits recovery of reporting completeness through
the existing operation owner's exact custody and atomic startup reconciliation.
It admits no effect replay or automatic removal of anonymous lost-report evidence.
Its owner-approved 2026-11-10 amendment separates historical reporting coverage
from the verified current list. A canonical operator acknowledgement binds exact
gap and history identities after audit and owner reconciliation; it restores
current-status availability, never missing facts or uncertain effect outcomes.
New gaps remain visible, and failed optional pre-execution lookups create no gap.
Its further 2026-09-27 clarification makes provider independence mandatory for the
kernel, operational-status backend and dialog: typed contract owners validate
scoped facts; the shared algorithm applies identity/revision checks and lifecycle.
Normal owner workflows publish available recovery proof automatically. Concrete
plugin IDs may identify provenance or labels, never choose lifecycle behavior;
missing contract integration cannot be patched with plugin-specific clearing.
ADR-148/167's 2026-11-23 clarification keeps definite candidate rejections in the Profile editor.
The check owner can clear historical setup warnings from their exact terminal receipts during startup.

```text
global operational envelope and owner-specific recovery
ADR-004 -> ADR-139 -> ADR-167
ADR-159 -> ADR-160 -> ADR-167
ADR-156 -> ADR-161 -> ADR-167
```

ADR-160's owner-approved 2026-09-16 recovery amendment separates canonical host
credential-custody closure from external effect certainty. Exact proved closure
may release ordinary OAuth MCP tool credential use for later independently authorized
work; an active callback or unproved historical owner remains fenced. Reflection
and unknown token mutation retain their independent restrictions. ADR-159's
unknown outcome, original Run/Move history and prohibition on replay are unchanged.

ADR-159's 2026-09-16 MCP result-normalization correction admits bounded finite
decimal result values as losslessly rendered untrusted JSON text. Existing
canonical fields and public packages remain frozen; result-schema requirements,
credential admission, custody limits and uncertain-effect rules are unchanged.

```text
Core-native statistics and optional provider reporting
ADR-002 -> ADR-004 -> ADR-168
ADR-074 -> ADR-079 -> ADR-081 -> ADR-168
```

ADR-168 owns the Core-native metric catalog and optional host-attributed
reporting boundary. Input/output tokens are its first metrics. Canonical events
feed a normalized, rebuildable definitions/observations/values projection.
Existing model packages, terminal facts, grants and worker protocols remain
unchanged. Missing counts stay unknown; no billing or completeness guarantee
is implied. This primitive serves all conforming providers without special
Core dependencies on OpenAI, Ollama, Gemini, AWS or Azure.
Its 2026-10-04 clarification exposes per-turn model-token totals by joining the
exact Agent invocation/Job/Run to distinct canonical child calls. Optional
reporting, unknown/partial coverage and normalized event-backed storage remain
unchanged; no duplicate engine total or new billing contract is introduced.

ADR-121's owner-approved 2026-09-15 structured-retention amendment admits
ADR-071's additive `model.infer.structured.v1` and ADR-081's explicit provider
mapping only for Memory's independently bound retention child. The closed
schema/value boundary accepts only complete validated results. Existing exact
leaf grants remain required and distinct from new package/binding admission;
no grant migration, saved Profile rewrite, prompt or context reordering occurs.
The current ADR-159 native MCP profiles retain their main model/tool contracts
and worker protocol while their bound-Memory role may use this new child.
Old inference and public Memory package identities remain immutable.

ADR-159's owner-approved 2026-09-15 amendment separates immutable Profile
configuration from live Run authority. Selected committed dependency changes
invalidate prepared facts, including change-back; ordinary Run events do not.
ADR-016/118's loaded release remains in use after out-of-band source edits until
explicit lifecycle update. Model/native option observations may be retained for
unchanged Profile configuration under ADR-071/148; fresh grants, credential use,
fresh catalog admission, original Run deadlines and per-Run resource custody remain required.

ADR-160's 2026-09-11 catalog terminal-rejection amendment distinguishes completed
catalog custody from unfinished credential use. Ordinary canonical rejection
permits later independently admitted refresh; missing catalog terminal facts
and credential reflection remain fenced. The 2026-09-16 recovery amendment
above adds independent closure proof for OAuth MCP tool use; ADR-159's
outcome facts and prohibition on replay are unchanged.

ADR-166 records shared contextual feedback facts and provider-owned interpretation.
Its owner-approved 2026-09-28 presentation amendment hides confirmed strong
negative items in their assessed conversation by default, with explicit reveal
and feedback controls. This changes Shell visibility only; canonical sources,
provider scoring, raw cosine, eligibility and other conversations stay distinct.
ADR-156/161's 2026-09-10 amendments admit immutable message sources, whole-focus
retrieval and the existing durable maintenance workflow. The active message
surface supersedes ADR-140/155's lexical path; ADR-133/140's corresponding
onboarding amendment selects the local vector provider and inert message source.

ADR-161's 2026-11-08 clarification permits prospective exact live no-entry proof
after acknowledged child settlement and complete worker retirement. The existing
provider-owned recovery writer persists the terminal tombstone with historical
bookkeeping retained; failures, lost cleanup and restart supply no such proof.
Existing unresolved terminals remain immutable. No canonical child association,
new event/state, or normative companion is introduced.

ADR-161's owner-approved 2026-11-07 amendment requires current eligibility of immutable
message sources alongside live access after callbacks and acknowledged read cleanup, before
new embedding dispatch. Archival stops new model calls; restoration permits fresh
admission. Tombstone cleanup, truthful already-sent outcomes and no replay remain.

ADR-161/167's owner-approved 2026-11-16 amendment extends their 2026-09-22 explicit
retirement rule with one automatic local recovery per source since promotion, under
fresh source, maintenance and model authority for the same local embedding target.
External egress, changed targets and repeated failure retain operator review. A durable
provider retirement receipt and Core abandonment event release the exact source
quarantine while retaining the old uncertain effect and failure history. Ordinary
reads, automatic retries, and later independent success cannot clear uncertainty.

ADR-161's owner-approved 2026-09-27 amendment, reflected in ADR-167, replaces
whole-generation non-dispatch with exact current-operation non-dispatch when
every earlier dispatch has an exact completed receipt and no unresolved work
remains. An atomic terminal tombstone excludes late entry before proof is returned.
History and the checkpoint remain intact; successors require current grants and
fresh identities. Missing evidence or any unresolved effect still forbids replay
or successors without the exact retirement exception above. This changes no authority-local maintenance ownership.
Fresh authorized generations may recompute confirmed work, never replay the exact
closed operation or an uncertain effect.

```text
contextual assessment facts
ADR-004 -> ADR-156 -> ADR-166
```

ADR-159's 2026-09-09 finite-delegation clarification closes the additive initial
request-set variant and its exact allowance-to-invocation derivation; the
original per-operation ceremony and its identities remain unchanged.
Its owner-approved amendment on the same date replaces unconditional MCP
per-call consent with explicit, revocable conversation or selected-Profile
consent for the exact tool/connection; ordinary grants still imply no consent.
Its completion amendment also admits explicitly selected response construction
for these conversation profiles, preserving the original ADR-125 operation.
Its 2026-09-11 profile amendment presents Basic Inference and Agent, with optional
tools in Agent settings. Explicit current-v5 to function-tool replacement keeps
the same profile identity and history under revision/nonterminal fences and
advances the shared Agent default atomically; execution packages remain exact.
Its 2026-09-12 editor clarification preserves already selected unchanged tools
across snapshot expiry through host-projected comparison metadata, while fresh
save snapshots, explicit review of changes and all invocation fences remain required.
Its 2026-09-13 readiness amendment, amended with owner approval on 2026-11-16,
lets new preparation join unchanged saved lineage to a later complete canonical
catalog with equivalent selected definitions, including descriptions. Unrelated
tools may differ; legacy conflicting catalogs without per-tool evidence fail closed.
Binding identities and grants remain unchanged; selected-mismatch quarantine
survives change-back, and an existing preparation's observation/deadline is never
renewed. The 2026-09-30 amendment above separates that new-admission freshness from
an admitted Run's original approved lifetime. Read-only inspection performs no discovery.
Its further owner-requested 2026-09-13 preflight amendment permits automatic
catalog freshening before a requested new Run or explicit permission review
when readiness is expired, unavailable or has at most 60 seconds remaining,
using only already active exact catalog-read grants. Page loads, GETs, timers
and tool calls perform no discovery. Unknown results stop the attempt without
retry; no grant, Profile rewrite or prepared-Run renewal is added.
Its 2026-09-13 stable-context amendment separates persistent function-tool disclosure permission from
ADR-163's transient mounted identities. Additive context v4 commits the exact semantic binding while Run
binding v2 and currentness remain unchanged. Historical v3 never authorizes v4; one explicit new grant is
required through existing review, with no conversion, migration, package or worker ABI change.
The 2026-09-30 amendment above makes v5 current; this v4 derivation and its grants remain historical and exact.
Its 2026-09-14 no-additional-effect initiation amendment extends ADR-147's ordinary
rule only to original undelegated, unconstructed already accepted Shell turns.
All computer/tool operation approvals remain independent; direct initial
endpoints, finite request-set and constructed ceremonies stay exact. No new
consent record, grant, package, deadline extension or replay authority is added.

The spine is the complete current Accepted corpus. Number gaps resolve through
`LEGACY-MAP.md` and are intentional. Proposed decisions are deliberately not
spine authority.

```text
kernel truth, storage, and package boundaries
ADR-001 -> ADR-002 -> ADR-003 -> ADR-004 -> ADR-005 -> ADR-143
                              -> ADR-150 -> ADR-154 -> ADR-158 -> ADR-161
ADR-002 -> ADR-004 -> ADR-016 -> ADR-169

human-facing local surfaces
ADR-005 -> ADR-006 -> ADR-040 -> ADR-042 -> ADR-126 -> ADR-129 -> ADR-130 -> ADR-146 -> ADR-147 -> ADR-148 -> ADR-149 -> ADR-152 -> ADR-153 -> ADR-154 -> ADR-162 -> ADR-164
                                                                -> ADR-133 -> ADR-134 -> ADR-138 -> ADR-144 -> ADR-145 -> ADR-147 -> ADR-148 -> ADR-143

plugin source, registry authority, lifecycle, runtime, and contracts
ADR-007 -> ADR-008 -> ADR-012 -> ADR-013 -> ADR-016 -> ADR-064 -> ADR-150 -> ADR-152 -> ADR-153 -> ADR-154 -> ADR-158 -> ADR-161
        -> ADR-117 -> ADR-118 -> ADR-133 -> ADR-140 -> ADR-151 -> ADR-155
                                        -> ADR-146
                              -> ADR-139
                              -> ADR-141
ADR-007 -> ADR-129 -> ADR-130
ADR-004 -> ADR-117 -> ADR-118 -> ADR-148 -> ADR-155
ADR-008 -> ADR-016 -> ADR-164
ADR-007 -> ADR-012 -> ADR-118 -> ADR-165

permission and capability execution
ADR-010 -> ADR-023 -> ADR-028 -> ADR-034 -> ADR-079 -> ADR-138 -> ADR-148
                                       -> ADR-139
                                       -> ADR-141
                    -> ADR-154 -> ADR-158
ADR-040 -> ADR-149

authorized candidate-information construction and release
ADR-004 -> ADR-023 -> ADR-034 -> ADR-097 -> ADR-117 -> ADR-118 -> ADR-124
        -> ADR-125 -> ADR-159
        -> ADR-141

artifact substrate, bounded local import, and Agent-authored output
ADR-065 -> ADR-132 -> ADR-136 -> ADR-144 -> ADR-145 -> ADR-147 -> ADR-148

connections and model inference
ADR-003 -> ADR-074 -> ADR-071 -> ADR-079 -> ADR-081 -> ADR-131 -> ADR-136 -> ADR-138 -> ADR-154 -> ADR-158
                                                                           -> ADR-139
                                                     -> ADR-148

conversation truth, context, binding, and provenance
ADR-088 -> ADR-103 -> ADR-095 -> ADR-097 -> ADR-105 -> ADR-134 -> ADR-136 -> ADR-138 -> ADR-144 -> ADR-145 -> ADR-147 -> ADR-148
                                                               -> ADR-137
                                                               -> ADR-139
                                                               -> ADR-140 -> ADR-143 -> ADR-155

composite providers, durable agent runs, and plugin-owned Memory
ADR-115 -> ADR-116 -> ADR-121 -> ADR-123 -> ADR-134 -> ADR-136 -> ADR-138 -> ADR-144 -> ADR-145 -> ADR-147 -> ADR-148 -> ADR-163
                                             -> ADR-137
                    -> ADR-149

contract-specific Agentic and embedding composition presets
ADR-097 -> ADR-116 -> ADR-127 -> ADR-128
                    -> ADR-123 -> ADR-135 -> ADR-146 -> ADR-147 -> ADR-148 -> ADR-163
                    -> ADR-131

plugin-owned pre-execution selection of exact executable Profiles
ADR-097 -> ADR-127 -> ADR-134 -> ADR-135 -> ADR-171

plugin-owned computer execution
ADR-004 -> ADR-097 -> ADR-122 -> ADR-123 -> ADR-147 -> ADR-163

plugin-authored domain records, spatial semantics, and inert presentation
ADR-004 -> ADR-064 -> ADR-150 -> ADR-151 -> ADR-152 -> ADR-153 -> ADR-154 -> ADR-155 -> ADR-158 -> ADR-161

authority-affine relevance and multimodal semantic material
ADR-004 -> ADR-064 -> ADR-156 -> ADR-157 -> ADR-158 -> ADR-161
ADR-065 -> ADR-079 -> ADR-121 -> ADR-157 -> ADR-161
ADR-140 -> ADR-151 -> ADR-154 -> ADR-155 -> ADR-156 -> ADR-157 -> ADR-158 -> ADR-161

finite Profile-bound Agent tools and external authorization
ADR-004 -> ADR-117 -> ADR-123 -> ADR-148 -> ADR-163 -> ADR-159
ADR-074 -> ADR-040 -> ADR-159 -> ADR-160
```

ADR-148's existing conversation, native-tool, and artifact lanes retain the
compatible ordinary durable conversation defaults using its additive
text-v4/contextual-v5 tool-capable profiles. ADR-163 terminates the
composition-preset and computer-selection lanes with current preset family v5;
it changes no ADR-148 execution package. Contextual v4/request-schema v2,
tool-capable v2/v3 profiles, and preset families v2/v3 remain
immutable historical coordinates outside live registration and new binding.
Preset family v4 is separately retained under ADR-163's exact legacy rules.
ADR-148 does not supersede or widen ADR-147's first-published v1 conversation
profiles; it makes them exact historical-only coordinates. ADR-123's generic
sequential/contextual v1 contracts remain live, byte-exact, and available to
their already-admitted explicit CLI/HTTP callers.

ADR-159 adds opt-in function-tool Profiles with stable computer selection,
finite explicit typed/MCP bindings, a host-owned providerless critical broker,
additive model contracts and worker v2, exact per-operation argument approval,
private result custody, and known-settlement receipts. Old packages, preset
families stay exact historical configuration. The 2026-09-11 amendment permits
explicit current-v5 upgrades and a shared Agent default. Known tool failure may be
useful Agent evidence; possible unconfirmed tool effects leave the running
Job/Run/Move unclosed and terminalize the turn as outcome_unknown without replay.
Its 2026-09-16 ordered-text composition amendment admits an
optional SDK/worker operation selected by the plugin for the two function-tool profiles. Core resolves
the original handles before joining their text, preserves artifact order and records selection v2's
exact composition mode with original layout/Recall lineage. Flat selection v1, public packages and
authority remain unchanged; no new aggregate text cutoff, token guarantee or replay is introduced.
Its 2026-09-16 optional-attachment amendment adds contextual-tools v2 model and
Agent contracts with zero-to-eight selected artifacts and Agent request v4.
One saved Profile keeps one exact mode for text-only and attached turns. Explicit
canonical replacement at the same Profile id requires fresh compatibility
selection and exact new grants; no old package, permission or accepted Run is
rewritten. ADR-123 retains private artifact custody and existing worker semantics.

Its owner-approved 2026-09-26 exact-material amendment coordinates ADR-122/123/136:
optional contextual-tools v2 Runs may acquire one exact file through an explicitly
linked critical computer capability. Separate read and exact-version model
reviews, canonical acquired-input provenance and cumulative contextual bounds
remain mandatory. Old execute/model packages and initial-input grants do not
widen; unknown acquisition or settlement cannot be replayed. Explicit later-turn
reuse selects the captured version through existing attachment admission.
Automatic history selection does not gain acquired inputs; such a change would
require a separately reviewed selection contract.

The 2026-09-26 result-release clarification originally kept catalog readiness expiry on
new remote calls. The 2026-09-30 amendment replaces that invocation cutoff with
the admitted Run's original approved lifetime. Already acknowledged results retain
their independent disclosure checks without renewing tool readiness. Exact
pinned lineage, mismatch quarantine, current recipient/bindings and grants
remain mandatory; unknown results and lost custody cannot be reconstructed.

Its former 2026-09-13 saved-defaults amendment is corrected by the 2026-09-21
ownership amendment: ADR-123 governs computer-policy ceilings; construction
selection has separate generic custody; no compiled Engine manager remains.
The 2026-09-14 initiation amendment removes only the original
undelegated/unconstructed accepted Shell turn's redundant outer prompt, preserving
independent effect consent. Send captures the displayed envelope and selection;
current policy still gates future computer admission. Exact Profile navigation
and generic permission refresh remain separate. ADR-147 preserves accepted intent.
Its 2026-09-13 stable-context amendment adds disclosure scope v4, excluding exactly the Run binding's
top-level host generation and the computer binding's host generation/resource reference from a closed
semantic digest. All other commitments and exact Run custody remain; v3 grants retain historical inspection
and revocation but cannot satisfy v4. One explicit grant replaces recurring restart review; no grants migrate.
The exact companion closes scope-free saved bindings, Run consumer requirements,
and content-free approval records. Approval transition events carry that closed
metadata and its digest so current approval state remains replayable.
Its 2026-09-09 clarification carries existing optional Memory and native roles in
the already closed initial packet, preserving their independent authority and custody.
Its same-date read-only typed amendment supplies an exact pre-Run leaf scope for
generic packages, preserving separate dedicated authority, Agent-use and request
consent. Schema-valid ordinary read completion supplies bounded settlement evidence.
Its 2026-09-07 provenance clarification atomically records the exact active
turn/Job/Run association at initial consent consumption, before worker launch,
without a new turn state or a fabricated Move-bearing relation.
Its 2026-09-06 clarification makes the saved execution-profile selection
explicit: one text or contextual model contract, matching catalog snapshot and
compatibility, with no automatic switching for a differently shaped turn.
Its 2026-09-07 clarification carries the already sealed host deadline in the
existing dispatch-marker acknowledgement. The gateway tightens its network
budget before bearer access and across every page; no context method, durable
coordinate, or authority is added, and ADR-160's custody joins are unchanged.
The same date's remote registration clarification closes the inert source and
client records and makes client policy-digest derivation an exact release-local
join. Publication never selects a client or creates connection authority.
Normalized source/client commitments stay independent; remote connection
currentness additionally fences the latest canonical lifecycle event, including
updates with coincident timestamps, without changing ADR-074's digest protocol.
Its same-date gateway-selection clarification makes the explicit saved choice
an event-backed brane for one source and connection. Exact save/clear revisions
fence captured discovery custody; replay restores intent only. Normalized
source/client commitments and ADR-160's registration and credential joins stay
independent. The existing companion declares the closed selection facts.
Its same-date custom-source amendment retains complete closed source metadata
in creation/replacement facts for replay and binds the connection's unique
earlier creation event through the existing relation participant type. Source
revisions, terminal deletion, and connection ownership remain unchanged.
Its endpoint commitment clarification fixes the exact closed digest preimage,
separate from field provenance and strict network admission, with no silent
normalization or retargeting of a granted source.
Its catalog-operation amendment supplies the omitted durable reservation and
one-use dispatch prefix before observed/rejected outcomes. Replay never creates
new context or retry authority; catalog definitions remain expiring custody.
Its catalog-revision clarification names the canonical observation event
sequence as saved evidence, distinct from the operation's state-machine revision.
Its 2026-09-08 presenter-key clarification derives each Job's signing key from
the private parent key and exact public metadata. HTTP returns no tool key;
bearer authority still cannot supply argument consent or revive a retired child.
Its same-date static-recipient clarification fixes the existing static-MCP
acceptance as an event-backed brane coupled to the exact catalog grant. Closed
acceptance/invalidation revisions and a separate signed Web recipient review preserve fresh explicit
repair, stale-scope fencing and ADR-160's separate OAuth-generation rule.

ADR-160 separately governs exact OAuth authorization and custody, fixed activated
first-party effects, trusted immutable registration, two distinct approvals,
proactive single-flight refresh, and conservative local-only reconciliation.
Its owner-approved 2026-09-11 amendment adds reviewed public-client onboarding
for custom MCP URLs through one fixed capability and event-backed operation.
It precedes the existing OAuth ceremony, retains exact recipient/callback/scope
review and preserves uncertain registration without automatic replay.
Its further same-date standards amendment adds MCP challenge discovery, path/root
and RFC 8414/OIDC fallbacks, Client ID Metadata Documents, native-client metadata,
explicit issuer selection, reviewed client replacement and metadata-conditional
RFC 9207 validation. Public metadata is app identity, not a callback relay.
The same-date sign-in repair amendment permits provider-side permission choice
when the reviewed request names no scopes. The exact returned set binds the new
generation; named-request ceilings, fixed refresh scopes and separate tool
approval remain unchanged. Scope lists are bounded at 512 tokens within the
existing byte, depth and object limits.
The 2026-09-29 scope-choice amendment keeps an explicitly empty registration
choice unnamed when there are no previous grants, even when metadata advertises
basic scopes or refresh support. New reviews record the selection rule;
historical consent, named ceilings and exact refresh scopes retain their meaning.
Old canonical setup records remain decodable; new effect and runtime admission
uses the amended packages and discovery schema. Scope requirements receive fresh
consent; no same-Run escalation or uncertain-effect replay is introduced.
Its 2026-09-09 manifest-placement clarification extends ADR-007 and ADR-012 with
bounded inert connection-authorization declarations. Discovery only freezes them;
host validation and exact activation precede immutable catalog publication.
No runtime loading, automatic selection, or effect authority is added.
The same-date typed-resource marker clarification retains complete closed
resource commitments in existing Agent dispatch events and direct capability traces, keeping
credential use visible to refresh, disconnect and restart recovery.
Its 2026-09-07 bearer-guard clarification fixes independent one-pass decoding,
byte/Unicode-scalar handling and bounded failure vectors. It grants no release
authority and adds no confidentiality guarantee.
Its 2026-09-08 bearer-admission clarification freezes the guard-policy digest
and static-MCP host-only raw/normalized commitment. These metadata joins never
contain credential derivatives or substitute for live context and recipient
authority; ADR-159's package shapes and OAuth credential fences are unchanged.
Its same-date replay-record clarification requires the complete closed metadata
record in each introducing event, with digest and repeated-coordinate checks.
It preserves canonical replay without adding protocol payload or raw-document
custody to the journal; no precedence or state transition changes.
The same-date metadata-projection clarification fixes standard well-known
candidates and bounded secretless adapter fields without changing discovery
approval, issuer selection, or effect authority.
The registration-field clarification fixes origin-exact records and monotone
slot revisions, preserving history and preventing stale empty-slot replacement.
The profile-publication clarification freezes the sole inert profile and its
separate exact activated owner; neither publication nor import grants effects.
The selection-record clarification fixes the existing remote/typed parent
variants and host-issued choice provenance without adding effect authority.
Its exact registration relation and historical parent joins remain rebuildable
from canonical facts; inspection and repair grant no live eligibility.
The adapter-descriptor clarification fixes the existing pure schema/membrane
coordinates and acyclic runtime contribution commitment, with no effect grant.
Trusted code loading for registration supplies no metadata-operation context or
I/O; the distinct approval remains mandatory before effect admission.
The discovery-ceremony clarification fixes attempt-scoped adapter choice,
replayable reservation intent, initial graph ownership and review revisions.
The existing approval and exclusive-writer graphs remain unchanged; canonical
inspection, replay and expiry never supply consent or repeat an effect.
The public-metadata transport clarification bounds the existing sealed GET
wire path and retains prior dispatch admission, public-DNS rechecks and TLS
identity. Its concrete reader grants no authority or candidate selection.
The effect-journal clarification fixes the dedicated metadata invocation,
one-use reservation/dispatch CAS and terminal trace. Each discovery role has
one attempt per authorization operation; uncertain acknowledgement never retries.
The concrete discovery-policy commitment binds the public-address rules and
bounded DNS/TLS/HTTP behavior used by the host reader.
The owner-approved 2026-11-30 amendment extends the 2026-09-28 response-cookie
amendment. OAuth readers validate all header lines, discard unconsumed fields,
and preserve strict media and framing checks and ordered challenge lists.
Client registration requires the reviewed metadata adapter to validate both
documents and the exact target before dispatch. Its release identity binds
the setup review, and multiple matching adapters require an explicit choice.
Initial named grants may be a subset of the reviewed scopes. Readiness uses
the published grant, and refresh must preserve its exact scope.
The discovery-input clarification fixes the derived resource/endpoint preimages
and exact correspondence with the independently admitted MCP projection.
The terminal-discovery clarification closes option, rendering and initial
request commitments without adding another approval or effect authority.
The issuer-evidence amendment replaces identical per-role metadata scopes
with a second-read scope that also commits complete normalized candidate
evidence and its successful first-read ancestry. The reservation preserves
that closed record; raw documents remain private and replay grants no effects.
The standard-server clarification applies RFC metadata defaults and the fixed
PKCE/client-authentication profile while retaining local scope derivation.
The proof-lifetime amendment assigns issuer-proof expiry to second-approval
consumption. Consumed ceremony evidence and published generation lineage remain
immutable; existing drift, credential, maintenance-grant and network checks
continue to govern use. No recurring consent renewal or metadata retry follows.
Exact-instance typed/MCP contexts serialize credential use with mutation and
require recipient-confidentiality acceptance plus raw/normalized bearer-response
admission. Authorization never substitutes for capability, Profile, operation,
or model-egress authority. ADR-162 presenter lifetime and ADR-164 controlled
rollover still apply. Architecture acceptance is not implementation or release
qualification evidence.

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

ADR-074's 2026-08-29 in-place amendment admits one exact ref-free
default-credential manager ceremony. It returns only whether one declared
required credential is configured and can create or rotate it through the
existing connection/vault lifecycle. Automatic default creation is limited to
an exact activated type whose empty settings are valid and whose sole required
secret is the requested requirement; unusable defaults, read-only refs,
replays, and uncertain effects fail closed without substitution or automatic
retry. It creates no secret-value read, ref enumeration, generic connection
editor, plugin dispatcher, runtime authority, or grant.
After a proven credential mutation, command schema v2 may also report only the
sanitized `completed`, `not_applicable`, or `required` state of bounded
host-owned managed-profile reconciliation. That follow-up never changes the
proven credential outcome, reveals a preset/provider/secret identity, grants
profile mutation authority, or authorizes automatic credential retry.

ADR-121 admits plugin-private Memory observation/recall, a separate embedding
contract, exact vector-space identity, revectorization, inert settings actions,
one distinct Memory-aware agent profile, a typed provider-owned content-free
model target/options query over exact non-secret connection settings, and one
Memory-specific read-only active-generation pin facet before final binding and
during exact revectorization start, Job acquisition, and restart reacquisition.
ADR-175 applies selected persistence to that Job authorization and acquisition/
cutover custody; its 2026-10-16 amendment also places the private corpus in the
same database. ADR-121 retains logical corpus ownership, privacy and behavior.
Its 2026-09-11 amendment separates provider-declared embedding semantics from
executable provenance. Exact historical descriptors survive artifact-only
updates when successful activation evidence, verified stages and all semantic
leaves prove compatibility. Current runtime integrity and effect authority remain
independently sealed. The amendment also admits local and cloud rebuilding with
explicit owner approval of the exact collection and external target, durable Job
custody, current child grants and provider-owned source restrictions. No vector
is relabeled and an uncertain dispatched batch is not automatically repeated.

ADR-149 adds two dedicated high-risk operations over one exact active
provider-private corpus: a bounded, local, model-free item inventory and an
idempotent exact-revision logical forget. Forget creates a private content-free
tombstone that excludes the item from recall and revectorization; it is not
physical deletion, portable Memory, future semantic suppression, or forensic
erasure. ADR-153's 2026-09-19 amendment replaces the former compiled Memory
and Brave managers: activated declarations drive generic settings and credential
forms, while custom managers belong to their plugin's verified sandboxed view.
Memory retains typed private custody, host confirmation and provider-private
idempotency; declarations never grant generic transport or effect authority.
The 2026-09-21 ownership amendment removes the remaining compiled Agentic Engine
manager and concrete backend dependency. Plugin declarations own settings;
ADR-123/159's policy and construction surfaces remain independent generic controls.

ADR-150 admits the inert `domain_record_types` manifest family and one closed
host-owned create/query/full-replace/logical-tombstone state machine over exact
activated declarations. Plugins own every domain identity, closed record
schema, and bounded display or semantic-field selection; Core owns stable and
version branes, exact content-object relations, lifecycle facts, revision and
idempotency semantics, and a generic rebuildable current projection. Plugin
code receives no shared-store writer or mutation handler. A record declaration
creates no UI, spatial result, model context, Agent tool, egress, physical
deletion, or schema migration authority. Its 2026-08-31 in-place amendment
admits bounded same-manifest record references: canonical UUID fields create
immutable version-to-target-stable-brane relations in the same transaction,
after exact active-target validation, without cross-type result queries,
field-name inference, runtime writers, or synchronization. Its owner-approved
2026-10-17 amendment with ADR-175 adds normalized native business fields and
explicit nested historical-version references, while the selected adapter owns
schema preparation under ADR-013's activation ordering. External database choice
remains optional under ADR-154; Core-managed records remain in the selected store.
Its 2026-10-25 multiline projection clarification preserves canonical document
whitespace while mapping CRLF pairs, then remaining CR/LF/HT, to one ASCII space
per occurrence in selected summary and semantic leaves only, without trimming
or collapsing whitespace. Labels, NFC validation, other control rejection,
selector order and aggregate bounds remain unchanged; existing projection bytes
and independent relevance-facet recipes retain their meaning. This bounded
clarification belongs to ADR-150 and adds no authority, identity or companion.

ADR-152 admits one inert `domain_record_presentations` family for host-rendered
create, read, update, and logical-delete interactions. The trusted Shell owns
the DOM, accessibility, theme, confirmation, and typed record facade. Installed
plugins supply no JavaScript, HTML, CSS, URL, generic transport, or executable
frontend authority. Its 2026-08-31 in-place amendment adds only bounded
JavaScript-safe `integer` and same-manifest `record_reference` controls to the
fixed host renderer; record targets come from explicit typed queries and are
never inferred from domain field names.

ADR-153 admits the inert `view_types` family and one separately trusted
installed-plugin application class. Exact verified local JavaScript and
optional CSS run only in a host-generated opaque-origin iframe with one closed
same-manifest domain-record bridge. Query/read require ephemeral exact-view
data-release consent; create/update/delete requests open ADR-152 host forms and
never give the iframe raw mutation. Compile-time `bundled-trusted` modules stay
same-realm and separate. Opened tabs, ports, grants, DOM, and layout remain
disposable. The sandbox is authority reduction, not a confidentiality,
process-isolation, or availability guarantee against malicious JavaScript.
The additive v3 contextual profile admits finite `subject_access`, bound
`context.read`, and separately declared `domain_records.propose_update` with
trusted full-document review. Its explicit renderer-and-conversation consent
may cover multiple eligible instances, while every subject read and effect
still requires current authority. Arbitrary plugin controls do not require a
Core widget vocabulary, conversation disclosure, or remote executable assets.

ADR-162 gives one installed home a stable OS-assigned loopback Shell Origin and
one durable ECDSA P-256 public-key binding per paired browser profile. An
explicit trusted launch registers a binding through dual ECDSA and temporary
launch-presenter HMAC proof over the same Core-generated opaque bytes; later
one-use ECDSA challenges may reacquire the current process bearer and a fresh
binding-proven presenter without the old bearer. Ordinary open never mints
authority, revocation is binding-specific and fail-closed for every
binding-derived presenter path, transient authority loss locks rather than
destroys Shell composition, and browsers remain replaceable projections over
the same Core-owned home.

ADR-162's 2026-09-13 in-place amendment applies the same v2 pairing and renewal
to the explicitly launched fixed-origin Vite development topology. Home metadata
pins that origin; conflicts require explicit recovery. Vite validates and
supplies the protected proxy Host. ADR-164's 2026-09-25 amendment supervises controlled Core replacement while
Vite remains externally owned; ordinary bookmarks and saved onboarding
state never create browser authority.

ADR-162's owner-directed 2026-09-21 in-place amendment removes the initial
concurrent-presenter admission cap. Disposable page credentials remain bounded
by eight-hour expiry and rate-limited proof-based issuance, with eager expiry
cleanup and replacement of only the same document's presenter. Every document
has a fresh identity; another live page is never evicted. Repeated opening is
not a conversation or lifetime-use quota, and durable browser-profile binding
quotas remain separate. Bookmarks with a retained binding retry transient
renewal failures when Core is unavailable; this introduces no implicit pairing,
application-effect replay. The owner-approved 2026-10-14 in-place amendment admits
personal OS-user login startup around the existing installed supervisor, with
exact installation/release selection, bounded outer recovery and explicit removal.
Automatic startup grants no pairing, setup, database-selection or effect authority;
private service metadata remains operational. This is a bounded amendment because
ADR-162 already owns installed-runtime identity/listeners and ADR-164 owns child
rollover; no independent owner or new ADR number is needed. Managed boot-before-login
service authority remains with ADR-174.

ADR-162's owner-approved 2026-10-15 Windows native-control amendment replaces
the platform deferral with local-only named pipes: explicit protected current-user
DACLs, first-instance exclusion and verified connected-peer identity in both
directions. Clients confer no impersonation authority. Closed operations, bounded
frames/I/O and settled handle custody preserve existing supervisor ownership;
uncertain mutations never gain automatic retry, HTTP fallback or elevation.
Pairing, personal startup, ADR-164 settlement and private storage authority remain
unchanged. No new ADR identity, retired identity or normative companion is needed.

The owner-approved 2026-10-15 shared application inputs amendment separates
distributed program files from private operational state. macOS/Linux application
readers admit current-user or root ownership and public read access, reject
group/world write access, foreign owners, indirect paths and special files, and
preserve runtime containment and exact release checks. Instance/service custody
stays private to the current user. Inert catalogue reads grant no activation;
root ownership grants no acquisition trust, qualification or personal replacement
authority over package files. No new ADR identity or companion is introduced.

The 2026-10-14 re-registration clarification and single-instance local replacement
remain bounded standalone helpers. The owner-approved normal update amendment of
2026-10-16 supersedes their manual re-registration/storage-review/resume sequence
for compatible updates. One Update or native package command binds exact old/new
selections and all affected registrations, fences intake, waits for owner settlement,
replaces files through their installation owner, admits compatible selected storage,
then re-registers and restarts only previously running instances at stable origins.
Busy or unreachable consumers postpone before mutation; forceful shutdown is not
readiness. Shared custody starts before loading replaceable code and spans unpack,
hook gaps and reboot through a protected pending record. Only verified completion
or explicit repair releases it. Minimal consumer records contain no private data
or executable commands; same-user coordinators retain runtime/storage authority.
Uninstall retires exact startup registrations and retains private data. Downloads,
channel trust, new permissions, replay and automatic schema rollback are separate.

The owner-approved 2026-12-02 ADR-162 clarification makes successful native
Personal setup or Open remember that OS user's selected workspace for installation
updates. Turning off Start at login retains this participation. An explicit native
update may maintain a stopped remembered workspace under ADR-175 and leaves it
stopped. Foreground work that cannot settle postpones the update. Shared installers
continue to address only protected registrations through their ordinary OS users.
For a previously unregistered default workspace, the direct Mac owner can offer
one explicit same-user review of a verified prior application's active pairing
and selected Personal store. Only that confirmation remembers the workspace.
The ordinary update retains its separate ADR-175 inspection and admission.

This coordinated ADR-162/175 amendment passes the admission gate: ordinary native
updates force the choice now (**concrete pressure**); package custody and bounded
maintenance delegation are **durable**, independent of a manager or platform
(**stability**). Manual preparation fails the required experience; immutable
generations avoid in-place replacement but retain cleanup/schema duties; deferral
leaves updates unfinished (**alternatives**). Existing installed-runtime and
selected-storage anchors own the boundaries (**novelty**, **ownership**); ADR-164
still owns settlement and ADR-174 managed authority. No new or retired identity,
normative companion or LEGACY-MAP change is needed. Acceptance authorizes R&D
implementation, not release qualification or repository/channel trust.

The owner-approved 2026-10-14 application acquisition amendment adds a separate
macOS download boundary before that local replacement. Exact bytes/coordinates,
the pinned Developer ID team/application, resource integrity and Gatekeeper
acceptance precede candidate execution. HTTPS/script trust bootstraps acquisition;
native signatures do not claim channel freshness or rollback protection.
Application signing and release storage remain separate from ADR-176's plugin
Registry. Acquisition grants no setup, pairing, maintenance or update ownership.
No current ADR identity retires and the existing browser companion is unchanged.

The owner-approved 2026-10-19 Linux acquisition amendment extends ADR-162 through
native APT/DNF verification. Owner-controlled OpenPGP signing stays separate from
Cloudflare and plugin signing; staging and production have distinct pinned roots
and feeds. HTTPS bootstraps explicit-version acquisition. APT requires scoped
Signed-By and signed expiry; DNF requires metadata and package signatures. Failed
refresh never falls back to stale-cache success. Immutable packages/indexes precede
the signed catalog; repository eligibility is limited to Branespace names.
Normal-update custody, compatibility and private instance authority stay unchanged.
Requested Linux installation is the concrete pressure; repository trust is durable
and independent of a particular feed. HTTPS-only checksums, a separate application
TUF service and deferral are the alternatives. The existing acquisition owner admits
this bounded extension, so no new/retired identity, companion or LEGACY-MAP change
is needed. Acceptance authorizes implementation, not qualification or public release.

The 2026-11-30 Linux acquisition and update clarification binds distribution-specific
packages to the installed Linux distribution and release across acquisition and
update discovery. Ubuntu releases can require different native loader ABIs at the
same application version and CPU. A generic index would make those candidates
ambiguous. ADR-162 owns both boundaries. Its native signing authority, browser
companion and the portable package profile retain their existing scope.

The owner-approved 2026-11-30 DNF4 amendment keeps the existing installer in
charge of ordinary CentOS/RHEL transactions. DNF4 unloads the application's
own hook before final removal results. The separately signed, exact-version
`branespace-dnf4-transaction` RPM retains that operation, scopes repository
selection to the two named packages and becomes explicitly removable after all
custody settles. Manager-only code gains no private account authority. Native
history, current RPM state and file custody are required for completion. This
bounded extension to ADR-162 adds no signer, ADR, companion or retired identity.

The owner-approved 2026-10-20 Windows distribution amendment extends ADR-162's
existing acquisition and shared-input boundaries. Native Authenticode and an
owner-pinned signer authenticate an exact payload manifest before execution.
Staging/production signer policies remain separate; downloaded feeds cannot
replace trust. Administrators/SYSTEM may own protected read-only application
files; private instance, credential, service and recovery custody is unchanged.
PowerShell and Chocolatey use one native installation owner outside the recipe
directory and retain normal-update settlement and retirement. The requested
Windows package paths are present pressure; publisher trust and code ownership
are durable. HTTPS-only authentication and personal-only installation are the
alternatives. This is a bounded amendment to the existing owner, with no new or
retired ADR, LEGACY-MAP change, kernel abstraction or companion. ADR-175 and the
browser-binding companion remain unchanged. Approval permits implementation;
qualification, certificate purchases and public publication remain separate.

The owner-approved 2026-10-21 update discovery amendment admits explicit native
checks against an installation-owner-configured HTTPS advisory index. Protected
application inputs select origin, track, platform and owner; downloaded data cannot
change trust or supply commands. Staging/production and private distributions stay
separate. Checking sends no private instance data and grants no acquisition or
installation authority. Explicit Update authenticates the actual candidate through
its native owner and matches the accepted version/revision/compatibility before
settlement. Changed manager selection requires a fresh proposal. The index grants
no freshness or rollback guarantee. A common direct/package update experience is
the concrete pressure; distribution selection is durable and independent of an
endpoint. Manager-only discovery, a separate signer and deferral are alternatives.
The existing acquisition owner admits this bounded extension: no new/retired ADR,
LEGACY-MAP change or normative companion is needed. Scheduled checks, unattended
installation, qualification and public release remain separate.

ADR-162's 2026-10-14 packaging clarification makes the prepared personal runtime's
pinned public TLS roots explicit at application entry and clean-exec child launch.
Missing prepared trust fails closed, and connection-specific CA configuration
retains precedence. This neither grants network effects nor changes managed trust.

ADR-008 and ADR-040's 2026-11-22 uninstall amendment admits exact, authenticated
removal of one installation under the existing activity and reconciliation
rules in ADR-164. Under ADR-121 as amended by ADR-175, Memory stays in the
selected instance database. Removal ends that installation's activation history
for current-state reconstruction. Configured catalog sources and user documents survive.

ADR-164 admits one supervisor-owned controlled runtime-generation rollover
under ADR-040's 2026-09-24 admission amendment: HTTP plugin lifecycle commands
are refused before effects while this Core has admitted or durable pending
agent activity. Host admission serializes the check with new submissions and
Run starts; definite refusals release the Shell hold without rollover or retry.
Concurrent out-of-band CLI administration is outside that process-local gate.
Ordinary post-success rollover occurs only
after an authenticated plugin lifecycle command has durably succeeded and its
closed result requires process reconciliation. Only an installed supervised Core
or a Core child of the explicit fixed-origin development coordinator receives
the private one-shot requester; response finalization arms one
internal graceful-exit latch after outer response handling returns or fails,
and therefore after the final body-send attempt when one occurs; an exact
reserved Core exit status distinguishes the planned transition from a crash. The
supervised Uvicorn adapter sets its drain signal and `should_exit`; existing
effect settlement, retained listeners, whole-pair restart, stable Shell
reconnection, and exact new-runtime verification apply; activated readiness requires
owner-confirmed canonical-to-mounted correspondence, with null or omitted evidence still unknown. The first planned
replacement attempt does not consume crash budget, but failed replacement
startup remains bounded and fail-closed. Supervised development retains the
Core listener and one lifetime while Vite stays external; unexpected exit or
failed replacement stops that launch. Plain unsupervised development reports a
manual fallback: first-party composition distinguishes runtime
topology from browser recovery. Only a definite development result may release
its exact hold; ambiguous results and failed cleanup stay locked in both modes.
A successful exact `already_activated` repair may also request reconciliation
only when canonical activated identity differs from the mounted generation.
Onboarding lifecycle mutations share the same agent-activity fence.
ADR-175's 2026-10-25 exception admits pending native record preparation separately
from that success path; response admission is never durable activation success.
No plugin-controlled restart, generic reload, retry, rollback, or uncertain-
effect replay is admitted. The installed Shell atomically pre-arms a durable,
owner-bound local hold, treats an ambiguous response as success-unknown, and
never repeats the mutation. It unlocks only after ADR-162 renewal produces a
different Core-generation UUID and runtime inspection reports that exact UUID
plus complete, coherent plugin identity evidence; only bounded read-only
verification may be retried. A separate non-secret supervisor-lifetime UUID
prevents reload, sibling-tab, and same-supervisor re-pair bypass while allowing
a genuine full Branespace restart to retire the exact hold without claiming
that the earlier command succeeded.

ADR-164's owner-directed 2026-10-04 amendment admits the fixed, authenticated,
generation-fenced `shell.runtime.restart` command after explicit operator
confirmation. Existing graceful settlement precedes a new supervisor-owned
runtime lifetime on retained listeners; automatic plugin rollovers and crash
recovery keep the lifetime. Restart may obtain narrowly held browser authority
during reconciliation, without exposing ordinary commands or clearing a hold.
Only authenticated replacement proof permits automatic page reload. An
ambiguous response is never replayed, interrupted queues pause, and the existing
full-restart unverified recovery notice remains authoritative.

ADR-154 adds the inert `domain_record_authority` family and one provider-neutral
external-authoritative implementation of ADR-150's closed state machine. Its
original local mode retains Core custody. One settings-selected mode
governs the complete same-manifest record set; switching exposes a distinct
dataset and performs no copy, merge, migration, local mirror, or sync. External
operations require an exact high-risk contract provider, bound connection,
scoped authority, remote durable action ledger, positive record and corpus
revisions, and preserved `outcome_unknown` semantics. Mixed local and remote
spatial candidates use bounded in-memory authority snapshots and a composite
watermark rather than a fabricated global sequence. The ADR-153 bridge remains
unchanged and receives no provider, connection, secret, direct mutation, or
network authority.
ADR-154's 2026-09-23 clarification permits an explicit settings re-save across
a version-only manifest contract update, proved against the saved digest.
Current-schema validation, revision checks, dataset-switch admission and exact
new-release permissions remain required; changed contracts are not migrated.
The 2026-11-26 amendment also permits an explicit save of identical settings
for a reviewed release when its only other changes are runtime artifact
inventories, proved against the saved manifest digest using the old activation
and verified stage. Changed authority, schema and permissions retain their
existing review requirements.

ADR-117 and ADR-118 govern inert source contract packages, verified activated
runtime artifacts, and provider-contract sidecars. Those identities do not by
themselves grant trust, authority, routing, semantic conformance, or binding.
ADR-118's 2026-09-02 in-place amendment preserves the whole
`runtime_artifact_revision` as activation, execution, sidecar, and full-stage
currentness identity while admitting an optional `model.embed`
provider/capability artifact subset and domain-separated host digest. Direct
handler and resolver origins must lie in the subset, but neither the manifest
declaration nor host hashing proves transitive or remote semantic closure;
omission conservatively retains the whole revision as provider artifact. New
activation facts retain the normalized subset declaration, including explicit
empty fallback evidence, for ADR-121 compatibility checks.
Its owner-approved 2026-09-30 Windows amendment admits a closed local-NTFS
relative-handle and protected-DACL staging adapter. Platform-local executable
identity, no-replace publication, file flushing and exact readback preserve v1;
no cross-OS identity or directory-fsync/power-loss guarantee is inferred. Native
conformance and current activation authority remain separate requirements.
ADR-117's 2026-07-31 in-place amendment retains the ordinary
`capability_name + ".response."` schema-id rule and admits only the exact
`agent.run.provider_result.v1` provider return in the `agent.run` package's
response-schema role. It creates no general provider-result namespace and
the amendment itself publishes no package or digest. The separate inert
`core.agent_runtime` `0.1.3` steward-manifest implementation now publishes the
exact package and four independently reproduced digests without claiming
provider authority. Its finalized Memory wording preserves engine-owned
callback order and adds no pre-strategy Recall constraint.

ADR-004 admits only sixteen closed, versioned `branespace.plugin_api` leaves as
exact-object import aliases for external production plugin artifacts: its
initial model, embedding, and computer leaves; ADR-139's immutable
provider-failure value; ADR-136's contextual model contract; ADR-148's image
and Web-search contracts; ADR-154's remote-domain-record contract and narrow
provider context; ADR-155's query-scoped semantic-ranking v2
contracts; ADR-156's relevance-query contract; ADR-157's additive
multimodal-embedding contract; and ADR-158's plugin-local record contract.
ADR-158's two runtime contexts remain deferred eligibility gates, not exposed
leaves. These create no broad SDK, reverse dependency, importability proof,
generic connection, database, routing, policy, permission, or authority surface.

ADR-122 admits critical trusted-host computer execution as an independently
provided plugin contract with explicit executable/arguments/cwd semantics,
exact resource binding, supervised or finite Run-delegated authority,
intent-before-effect provenance, honest no-containment claims, and no generic
invocation or isolated fallback. Computer execution remains outside agent
engines. Its sole normative companion fixes only the first direct-supervised
profile: safe runtime resource resolution, private binding, token-keyed plan
commitment, `local.cli` controlling-terminal approval, exact one-attempt
ordering, alias-collapsed durable quarantine, CLI/HTTP parity, and the dedicated
provider-supervisor registration gate. ADR-175 applies selected Core persistence
with the same consent, atomic reservation, fresh readback and uncertain-effect
rules. The direct profile grants no Run delegation or agent computer role. ADR-163 adds a separate opaque restart-stable selection id
for durable profile intent while preserving the generation-local resource
reference as the mandatory direct-operation and anti-replay handle.
Its 2026-12-05 clarification with ADR-146 includes normal Windows desktop
launches with a verified interactive, medium-integrity UAC-limited token and
deny-only Administrators membership. The current-user resource never elevates.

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
accepted architecture by themselves. ADR-147 therefore leaves that generic
package unchanged and allocates separate conversation-specific profiles and
request schemas for ordinary durable turns rather than passing conversation
metadata through the generic request contract. ADR-163 resolves a durable
computer selection to one exact current resource before this complete binding
flow; one selected computer per Run does not imply one resource in the runtime
and never authorizes sole-availability fallback.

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
ADR-159's 2026-09-09 amendment reuses only its public-text operator package for
explicitly selected function-tool conversation construction, with separate
consent and source/sink identities and one canonical gated output publication.
ADR-147's 2026-09-20 response-construction amendment admits the same operator
package for ordinary text-v4/contextual-v5 conversations, with distinct host roles
and a separate signed review before source dispatch. Neither amendment changes
ADR-125's original operation or admits ambient model-response interception.

ADR-126's owner-approved 2026-10-15 in-place amendment separates exact tested-host
evidence from authenticated OS/ABI support bounds in new versioned records.
Legacy exact-host admission and exact package/runtime bytes remain unchanged.
ADR-162 consumes that policy for acquisition, launch and personal startup;
unsupported hosts fail without data mutation or fallback. Browser features,
native services and ADR-175 storage admission remain independent requirements.
No support floor, release qualification or public release is granted by this policy.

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
inference/model, optional Memory, and logical computer-resource selections plus
one family-local default. ADR-163's current family v5 stores a host-derived
restart-stable computer selection rather than an expired mounted-generation
reference. The preset is configuration only: every Run still resolves current
participants and obtains ADR-123's fresh exact authority and approvals. It does
not change or reuse the model-only or embedding families.

ADR-129 admits multiple durable local plugin-registry source authorities and
the first bounded anonymous discovery/catalog protocol. The official registry
is a host-curated recommendation, not an implicit persisted source or silent
fallback. Every network read is an explicit local operation against one exact
enabled source; endpoint plus pinned-key identity outranks remote claims, and
priority never hides same-coordinate digest conflicts. Registry metadata stays
inert. ADR-176 separately admits authenticated package acquisition, provenance,
hostile-archive verification and local materialization; existing local source
discovery and lifecycle install identities do not accept marketplace URLs.

ADR-130 assigns concrete first-party plugin implementations to independently
versioned sources (including the monorepo admitted by ADR-176), keeps only
inert Core contract stewards in the Core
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
The 2026-09-29 amendment admits provider-declared same-connection catalog links
for native-tool options v2 and bounded process-local metadata caches. Unverified
candidates require ADR-148's exact explicit check, never catalog inference.

ADR-132 admits one bounded trusted-local artifact import operation over the
existing ADR-065 graph and object identities. It does not widen either accepted
Agent Run request: imported material is not available to a model or computer
resource until a later exact attachment-aware profile defines contextual role,
materialization or multimodal encoding, egress, and lifecycle semantics.
ADR-174's managed counterpart retains those material/attachment boundaries and
adds exact private service custody and current-authority reads. Its admission
review found concrete pressure from managed object consumers and no independent
durable choice beyond ADR-173 ownership, ADR-174 custody and ADR-132 materiality.
No new ADR identity, normative companion or retired decision is introduced.

ADR-133 admits one host-owned, monotonic runtime-generation expansion for the
closed first-party onboarding set. It lets the shared CLI and HTTP/Web
onboarding service activate, load, and immediately query a selected provider
without a manual Core restart. Candidate construction still uses the exact
activation-matched runtime loader and publishes atomically; it admits no generic
runtime route, replacement, unload, lifecycle replay, arbitrary plugin, or
Ollama daemon/model management. ADR-140 adds only its exact first-party local
lexical provider as the fourth eligible registration-only runtime. Its
2026-08-29 in-place amendment makes the closed set a delta boundary: an
unrelated registration-only runtime already mounted by Core may remain only
with the exact same activated identity and normalized non-callable
contribution projection, but onboarding cannot newly load, replace, remount,
or replay it. A host-owned pre-import include set limits mounted candidates to
current plus requested IDs and keeps the ephemeral path wholly closed.
ADR-146's 2026-09-30 amendment limits its computer addition to the exact
host-selected macOS, Windows, or Linux plugin before any entrypoint import.
ADR-133/146's further 2026-09-30 amendment adds only the exact Gemini and Anthropic
inference runtimes to the registration-only set, preserving monotonic publication
and exact model authority without function-tool compatibility or effect grants.

The 2026-10-04 ADR-134/159 amendment adds event-backed pending operator inputs,
Core-owned serial handoff, pause-on-failure review (including pre-turn routing), and optional explicitly labelled
user context at supported function-tool model boundaries. It preserves the single
active turn, exact selection, instruction separation and approval boundaries.
ADR-174's 2026-10-05 managed clarification adds exact enrolled-origin and human
session Resume custody without persisting a human token or replaying an uncertain
handoff. Fresh sign-in alone cannot restart pending managed work.

ADR-134 admits a Core-owned durable Agentic session over the existing
conversation identity and the first explicit conversation-turn brane and state
machine. Turn acceptance is event-first and idempotent; a server worker owns
model-only dispatch independently of the browser; object-backed submitted and
generated messages survive refresh and restart; queued work may resume, while
possibly dispatched work becomes `outcome_unknown` rather than being blindly
retried. Its 2026-09-25 amendment permits bounded concurrent consumers across
independent conversations, retains one nonterminal turn per conversation,
leaves excess accepted turns queued, and drains all admitted claims on shutdown.
Its 2026-08-22 in-place amendment adds event-backed rename/archive
metadata, one-session-per-Agentic-view restoration, reconnectable lifecycle
snapshots, and cancellation that fences output without claiming provider
rollback. Its 2026-08-25 clarification permits an archived session to appear
in a bounded exact-identity inventory; ADR-143 adds separately confirmed
permanent deletion alongside Restore. While archived, the session is not a
view, conversation/history selector, or alternate model-context source.
Durable history does not silently become model context, and the underlying
Agent Run profile remains unchanged.
Its 2026-09-20 clarification requires exact command receipts for lost-response
reconciliation and preserves successful Run truth when conversation output
publication fails. Neither path authorizes automatic resubmission.

ADR-136 admits the separate attachment-aware
`agent.run.single_move.contextual.v1` and `model.infer.contextual.v1`
contracts. A durable turn seals exact artifact/version/content identities and
one exact recipient confirmation; Core revalidates and materializes bounded
bytes only after current authority, while the existing text-only profiles stay
unchanged. Its 2026-09-05 in-place amendment permits a local Ollama-compatible
provider to serialize exact strict-UTF-8 `text/*` artifacts deterministically
through an optional provider-native lane only when the complete framed prompt
is at most 262,144 UTF-8 bytes, without changing its native image path. An
oversized prompt, non-image binary, malformed UTF-8, or unsupported media
rejects as a known failure before provider access; the provider never
truncates. Larger or arbitrary inspection is unsupported by this lane and
requires a future additive Agent profile and separately authorized workspace or
computer-inspection boundary; there is no current fallback. No attachment may
be silently omitted, and uncertainty after possible provider custody remains
uncertain. ADR-137 adds a bounded Core-owned transient live-activity stream for
actual provider output deltas and sanitized engine/tool progress. Activity is
not durable truth, fake replay, or raw chain-of-thought; final messages and
lifecycle facts remain canonical.

ADR-137's owner-approved 2026-09-15 amendment also admits one Core-owned complete
answer snapshot after confirmed Agent success and before mandatory Memory follow-up
for an unconstructed ADR-159 conversation. It is not token replay or completion
proof. The current Turn cancellation fence, one-use publisher, unchanged size
bounds, explicit client opt-in and durable replacement govern the preview.
ADR-159's construction selection, including an empty stack, suppresses it; final
command-result and publication ordering remain unchanged.

ADR-138 replaces isolated ordinary durable-session turns with two additive,
session-owned conversation-history profiles. The exact bound agent provider
owns role mapping, framing, and layout through one restricted operation source,
while Core deterministically selects bounded whole turns and proves exact lineage.
Its owner-approved 2026-09-24 text-selection amendment adds submitted requests
from failed/cancelled turns under selection v2 and a fresh exact context grant.
V1 evidence and grants retain their narrower meaning; unfinished assistant output
and unknown-outcome turns remain excluded. The contextual variant accepts only exact ADR-136
selectors submitted for that turn. Both profiles require leaf-model authority
and the exact v2 conversation-context grant; neither substitutes for the other.
Core discovers no ambient artifact, third context provider, failed output,
hidden Shell transcript, silent fallback, or automatic retry.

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
Its 2026-08-31 and 2026-09-01 in-place amendments permit only bounded
post-ranking presentation enrichment for already-ranked current message nodes
after the same exact role-specific turn re-read: at most six content-free
artifact descriptors per message, plus safe-raster thumbnails under their
separate byte and decode budgets. Its 2026-10-04 in-place amendment admits
cross-session `user` attachments only with Core-proved first appearance;
unknown or inherited versions remain excluded. Exact `assistant` outputs are eligible; a source card may
aggregate and deduplicate at most six descriptors. Descriptors and media never
enter provider input, public semantic-node identity, selection, or ranking, and
stale or watermark-mismatched presentation work is suppressed and revoked.

ADR-151 adds a separate bounded semantic neighborhood from canonical
conversation focus to active ADR-150 domain records. Core derives ranking text
only from the declaration's `semantic_fields`, releases only validated bounded
label and summary display fields, and seals exact record revision, content,
declaration, provider, and dual-corpus freshness. The Shell may render generic
typed targets, but receives no arbitrary brane query, raw record, model context,
domain branch, mutation authority, or plugin frontend bytes.

ADR-155 adds separate additive v2 message- and record-ranking lanes that
keyset-stream every eligible completed focus message into query-scoped,
provider-owned in-memory snapshots, preserve provider-authored diversified
rank, and page one validated current result snapshot through Core-sealed opaque
cursors. V1 remains immutable, each existing 256-target candidate universe
remains bounded, and no durable index, background subscription, cross-lane
score normalization, remote-record mirror, or browser ranking follows.

ADR-156's 2026-09-25 clarification allows inert ADR-117 contract packages on
otherwise admissible semantic-only sources; this adds no executable or effect
authority and leaves pure contract stewards source-only.
ADR-156 admits one provider-neutral relevance federation over exact declared
semantic facets. Canonical authority determines whether an enabled route uses a
host-local projection or an authority-local provider; nonparticipation is
explicit, and no external corpus is silently mirrored or used as fallback.
Providers own candidate discovery, features, indexes, and score meaning while
Core owns route sealing, disclosure authority, currentness, validation, and
versioned federation. Raw scores merge only under one exact ranking space;
otherwise federation combines bounded ordinal ranks and preserves explicit
coverage, freshness, provenance, and partial-failure state. The contract grants
neither source reads nor Agent-context release.

ADR-156's owner-approved 2026-09-27 amendment admits optional provider-declared
raw cosine metadata, preserved with exact score identities on original
contributions and message projections. The Shell may filter visibility by that
qualified value while preserving ordinal order and retaining explicitly
unqualified evidence. It changes neither cross-space comparability nor ranking,
query aggregation, canonical reads, authority, or legacy score meaning; ADR-155
records the reciprocal presentation-only clarification.

ADR-157 admits exact bounded text, raster-image, and raster-region semantic
material plus a separate `model.embed.multimodal.v1` contract, vector-space
identity, and authority scope. It leaves text-only `model.embed.v1` immutable,
forbids source plugins from injecting arbitrary vectors, and keeps media
materialization with the selected host-local or authority-local relevance
route. Exact recipes, content versions, custody, egress, alignment, projection
generation, and deletion fencing remain explicit; a relevance claim still
grants no media read, presentation, or Agent disclosure.

Its owner-approved 2026-09-23 amendment uses exact provider model metadata to
select optional raster facets. Text-only spaces retain text-only indexing;
multimodal projection authority is separate from text grants and remains
conjunctive with ADR-161 source and maintenance authority. Missing metadata or
an unsuccessful image invocation is never silently treated as unsupported.

ADR-158 adds `plugin_local_provider` as a connectionless canonical record
authority. The same plugin owns logical truth while the host custodies its
migration-current private database through a future narrow operation context;
other plugins never read its schema. One local mode is the default, external
mode remains connection-bound, and switching exposes distinct datasets without
mirror, sync, or fallback. Before first publication, relevance v1 records
authority kind and conditions connection presence so this mode may choose
host-local or connectionless authority-local relevance. Record dispatch and
ready authority-local relevance stay unavailable until their deferred contexts
are implemented. ADR-161 now admits the separate persistent maintenance path.

ADR-161 makes relevance maintenance ownership exhaustive. Core owns durable
Jobs, target generations, checkpoints, attempt fences, and promotion only for
host-local projections; the selected authority/provider owns the durable
equivalent for every authority-local route. An exact plugin-local worker may
borrow host process time and a bounded same-plugin maintenance transaction
without turning its work ledger into a Core Job. Query remains read-only,
ordinary writes never wait for indexing, and no client backfills or mirrors a
remote corpus. One exact host-private pure planner lets the selected host-local
provider choose an embedding target and ranking descriptor in two construction
stages, while Core seals and revalidates the result without owning provider-
specific model-selection, ANN, settings-policy, or ranking rules. Its owner-approved
2026-09-23 amendment admits target-fenced operator reindex requests using those
same Jobs and provider facets; saved target changes require explicit rebuild
confirmation, while read-only progress and deferred attention are projections.
Its owner-approved 2026-10-31 amendment with ADR-175 permits immutable logical base
inheritance and at most two serving slots under exact generation/revision custody.
Its 2026-11-25 Oracle amendment uses one database-maintained index per conversation embedding space.
The existing unreleased v1 API changes directly; source CRUD, current-only query
authority, provider ranking, separate DDL authority and uncertain effects retain
their boundaries. Native feasibility and production conformance remain required.

ADR-143 adds one explicitly confirmed permanent deletion for an exact archived
conversation. Core removes that session's active graph projection and retries
cleanup of only unshared local message-content objects; append-only lifecycle
events, independent execution facts, shared content, artifacts, backups, and
external-provider copies are outside its erasure claim. Deletion advances the
conversation corpus and invalidates ADR-140 projections.

ADR-144 admits bounded Agent-authored artifact drafts and Core-owned atomic
publication into the durable artifact graph beside a completed conversation
turn. ADR-145 makes eligible exact input and output versions from completed
turns bounded default context for the next Web Shell composition. Transcript
cards expose disposable exact **Don't use** exclusions; incomplete bounded
reads fail closed, and the v2 context scope prevents reuse of narrower grants.
ADR-145's 2026-08-29 in-place amendment uses the surviving
`conversation_history` model-only and contextual profiles for every new live
selection. The retired `conversation_artifacts` pair remains reserved and
readable as historical durable identity but cannot be newly registered or
bound.

ADR-146 makes local Memory and the host-selected local computer standard onboarding
foundations, admits one exact resource-bearing monotonic generation expansion,
configures Memory from the selected model targets, and creates a complete
default sequential preset. Its 2026-09-30 amendment maps Core's own OS to one
closed macOS, Windows, or Linux plugin. Unknown OS or absent exact sources block
setup without fallback; selection confers no native conformance or authority.
Historical macOS lineage and saved exact selections are never reinterpreted.
Its owner-approved 2026-12-02 amendment admits explicit chat-only setup when personal
Windows Core positively identifies an interactive, non-elevated UAC-filtered administrator.
Core recognizes the selected ADR-127 Basic Inference default by its host-owned identity,
current revision and availability after restart. Standard readiness still requires the
full foundation. ADR-122 retains computer admission and each chat retains its Profile,
model and context permission boundaries.
The 2026-12-05 amendment offers Standard setup by default on that login with a
compatible Windows Computer provider. Existing Basic profiles can opt into Standard setup.
On an ordinary Windows account, Standard setup may record a reviewed PowerShell Desktop
selection for the exact ADR-163 Computer. Existing profiles require the same choice.
The composer checks it before sending, and each concrete command still requires ADR-122
approval of its executable, full arguments and working directory.
Its coordinated ADR-133 amendment also admits the exact Gemini and Anthropic
registration-only runtimes for ordinary text-contract Agent profiles. Catalog
availability does not supply function-tool support or bypass native protocol state.
ADR-163 replaces its per-restart resource-reference
rewrite with the same stable computer selection used by every Profile. The old
v4 reference may support one eventful exact-lineage migration, but only while
no nonterminal turn retains that profile revision; ambiguity is never
substituted. Its 2026-08-29 correction inherits ADR-133's exact
delta-closure rule for a pre-mounted unrelated registration-only runtime. It
also derives one deterministic managed preset id from the exact inference
default and makes that id, never document shape, the sole ownership proof for
bounded onboarding and post-credential reconciliation, not a distinct product
profile lifecycle. Optional unconfigured tools are
omitted; a newly ready role may be added only to that managed default, while a
bound role that loses credentials remains stored and makes the preset
unavailable. Credential follow-up reports only ADR-074's sanitized state and
grants no runtime effect authority. Its 2026-08-30 correction makes Memory
settings readiness release-aware and permits startup to compare-and-swap rebind
only unchanged standard selector values from a prior immutable Memory release
after deterministic managed ownership and both exact current model defaults are
proved. Missing, custom, different, ambiguous, or uninspectable settings remain
repair-required and receive no mutation or authority.

ADR-147 connects the ready standard sequential preset to ordinary durable
conversations without moving user-goal semantics into Core. The Agentic Engine
retains its execution packages under the 2026-09-13 captured-limit amendment:
explicit Send seals computer allowance/lifetime in accepted-event v2, while
historical v1 events retain their exact meaning and 16/1800 limits. The
2026-09-21 ownership amendment makes new omission capture current computer policy
into v2 after idempotency lookup; request digests and duplicate replay stay exact.
Its 2026-09-20 response-construction amendment adds accepted-event v3 for selected
operators, preserving null, empty, order and repetition semantics. A separate
one-use signed Web review binds the prepared Run, turn, destination and exact
operators before source dispatch. Provider activity and raw previews are withheld;
only gated output may become canonical. Settings changes cannot rewrite accepted
intent; ADR-123's current computer policy still gates new admissions. Restart
cannot reconstruct construction custody. The Agentic Engine
continues to own arbitrary planning, decomposition, tool choice, verification,
and replanning. A server-owned turn and process-local exact-operation presenter
survive browser refresh; every actual computer effect remains an exact,
one-use runtime decision. A bounded operation workspace converges successful
regular-file outputs into ADR-144's existing atomic artifact publication and
ADR-145's default next-turn context. Core restart never reconstructs or retries
a possibly dispatched operation. Its 2026-08-27 in-place amendment seals the
distinct companion one-Move Agent provider identity used to revalidate the
existing conversation-context grant instead of substituting the sequential
execution provider id. Its 2026-08-29 in-place amendment selects the exact
generic `conversation_history` companion profile from the accepted attachment
shape, while preserving the retired `conversation_artifacts` pair only for
historical readback. Its 2026-08-28 in-place amendment seals the exact
request-bound Web presenter-session selector and requires sufficient
preparation runway before turn acceptance. Later custody resolves only that
session or its authenticated rotation successor, never a singleton, latest,
or otherwise inferred presenter session. Its later 2026-08-28 amendment keeps
the exact current submitted user blocks as the sole operative goal and moves
generic operation-workspace custody into separate closed host metadata; prior
conversation, Memory, artifacts, workspace availability, and tool evidence
cannot independently reactivate completed work. Its package-boundary amendment
allocates only
`agent.run.sequential.conversation_trusted_host.v1` and
`agent.run.sequential.conversation_contextual_trusted_host.v1` to ordinary
durable conversations, with semantic profiles
`agent.run.semantics.sequential.conversation_trusted_host.v1` and
`agent.run.semantics.sequential.conversation_contextual_trusted_host.v1` and
request schemas `agent.run.request.sequential_conversation.v1` and
`agent.run.request.sequential_conversation_contextual.v1`. The generic
sequential identities and digests remain unchanged. ADR-148's 2026-08-30
immutable-package correction restores the two conversation-v1 packages to
their first-published component/package vectors. Their prior-message text stays
non-empty and unpadded; they are historical-only. The intended free-form rule
uses text request-schema v2/profile v4 and contextual request-schema v3/profile
v5. The latter carries no artifact bytes in the fixed-size Agent request; Core
keeps the exact accepted blocks in private challenge-affine custody for every
contextual model callback. Historical validation of conversation v1, retired
tool v2/v3, and contextual v4 packages is exact, read-only, and
non-authorizing. Generic sequential/contextual v1 remain separately live.

ADR-148 admits exactly two provider-neutral high-risk native-tool contracts:
current `image.generate.v2` and unchanged `web.search.v1`; immutable image v1
remains available only to exact historical bindings. Each has its own exact
provider, model, egress, and connection authority and one typed Agent role in
the current text-v4/contextual-v5 conversation pair; there is no generic tool
or capability invoker. ADR-163's current managed and user-authored
configuration uses preset family v5. Family v4 is exact legacy state subject
only to ADR-163's one-time lineage-proved migration and narrow compatibility
for an already accepted nonterminal turn; families v2/v3 remain immutable
historical profiles. The deterministic managed-default upgrade remains
eventful and occurs only after every exact current bound provider is ready;
ambiguous or partial states are untouched. Image v2 carries at most eleven
canonical chunks and 8,388,608 joined
bytes, while ADR-144's generic 786,432-byte/2-MiB artifact limits remain exact.
Image bytes remain Run-scoped until they converge through ADR-144's existing
atomic artifact publication. Search answers and ordered normalized source
records are bounded untrusted live evidence; ordinary Markdown links do not
create a durable citation graph. Account model listings and family names never
prove tool compatibility. A connection-bound role is ready only with the exact
usable default connection and presence of every declared required credential,
checked without reading secret values or returning refs. Onboarding omits an
unconfigured optional role and may add it later only through ADR-146's managed
identity reconciliation; a credential loss makes a bound preset unavailable
without silently rewriting it. Selection grants no effect. Definite editor check rejections stay with the candidate.
The 2026-09-29 amendment admits one-use, explicitly consented local-operator
compatibility checks through the registered image/search contracts. Canonical
metadata receipts survive restart for unchanged model, connection and release;
uncertain checks never replay and no check creates an Agent grant. ADR-131 and
ADR-159 retain their separate catalog, model and Profile authority boundaries.

The owner-approved 2026-11-30 ADR-131/148/159 amendment permits a local
operator to review one native function-tool check for an exact model and
registered inference package. The receipt binds the provider release, default
selection and connection revision. Profile and Run admission revalidate this
scope. A provider catalog listing alone cannot establish compatibility.

ADR-163 separates durable logical computer selection from ADR-122's
generation-local operation handle. Current sequential preset family v5 stores
the host-derived `computer_selection_id`, privately bound to the exact
provider-plugin, provider, and provider-resource tuple, and resolves it to one
ready current reference before every Run. The provider-owned resource id stays
stable only for the same logical selectable resource. New submissions require
v5. A v4 profile may migrate once from an exact live reference, or from the
conjunction of canonical ADR-146 managed-reference lineage and fully validated
canonical `kernel.job.created` binding(s) for that same reference that yield one
exact provider tuple, when no nonterminal turn retains its revision. Either
legacy fact alone is insufficient; an already accepted turn may use the same
closed proof only to finish.
Direct computer APIs accept no legacy alias. Every profile has the same restart
lifecycle, and the onboarding-managed identity remains internal rather than a
separate product type. After v5 migration, only that exact managed identity may
separately modernize `Standard agent — {same model}` to `Agent — {same model}`
once; this may be one additional first-upgrade event, never restart churn. No
selection or migration grants authority. The standalone CLI has no custody of
the running host's generation-local resource references, so it retains profile
read, delete, and default administration but cannot create or complete-replace.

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

ADR-165 admits plugin-packaged portable skills and bounded Run-affine instruction
resources. Enabled activated skills are available across conversation Profiles;
explicit `$`/`/` invocation and engine selection share one catalog. Core retains
resource custody and provenance while the engine owns instructional semantics.
Skill availability grants no tool authority and changes no existing model package.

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
permanently reserved. The next eligible number is `177`.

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

A read-only spine and consolidation review was completed on 2026-08-28 because
ADR-147 had accumulated three semantic amendments. No consolidation,
supersession, new ADR, companion split, or identity retirement is justified:
ADR-147 still owns one coherent durable-conversation tool-loop boundary, its
single exact ADR-123 companion already holds the mechanical cross-profile
detail, and the Current Decision Spine already terminates each affected lane at
ADR-147. Splitting the decision would duplicate authority and obscure the
deliberate generic-versus-conversation contract separation. Review again at the
next ordinary trigger above.

A read-only spine and consolidation review was completed on 2026-08-31 because
ADR-150 reached three semantic amendments. Consolidation is not justified:
ADR-150 remains the coherent Core-local record state machine, while ADR-154
separately owns the provider-neutral authority-selection and remote-custody
decision. Folding either into the other would obscure the deliberate
local-versus-remote canonical-owner boundary. No supersession, companion split,
or identity retirement is needed.

A read-only spine and consolidation review was completed on 2026-09-04 because
ADR-013 and ADR-154 each reached three semantic amendments. Consolidation is
not justified: ADR-013 owns private-schema migration and custody, ADR-154 owns
connection-backed remote authority, and ADR-158 owns same-host plugin-local
canonical authority. Combining them would blur physical custody, logical truth,
egress, and recovery. No supersession, companion split, or identity retirement
is needed.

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
