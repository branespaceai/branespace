# ADR-159: Profile-Bound Agent Tools And Resilient Invocation Boundary

Date: 2026-09-06

## Status

Accepted

Amended in place on 2026-09-27 with owner approval: an optional execution
context admits arbitrary-schema typed effectful tools and finite host services.
Its acknowledgement, authority and lifetime rules amend ADR-150/154 only for
same-plugin record access through the existing host service; CRUD ownership,
old tool bindings and published packages remain exact.

Clarified 2026-09-26: acknowledged result disclosure does not renew or require invocation readiness; all current source/model authority and pinned-lineage checks remain.

Amended in place on 2026-09-26 with owner approval for optional, exact
computer-artifact acquisition during contextual-tools v2 Runs. The amendment
below coordinates ADR-122/123/136: a separately registered critical acquisition
capability, explicit one-use read and exact-version model-disclosure reviews,
and canonical acquired-input provenance. Existing execute, model and Agent
packages, initial-input grants and uncertain outcomes retain their meanings.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.
Further amended with ADR-170: the 2026-09-27 remote preflight amendment below extends only new-task catalog readiness.

Current selection follows ADR-138’s owner-approved 2026-09-24 text-selection amendment. Fresh exact context authority includes failed/cancelled requests; historical scopes/events, unfinished-output exclusion and uncertain-effect recovery remain unchanged.

Amended in place on 2026-09-22 with owner approval: the model-round policy amendment
replaces function-tool profiles' fixed 33-round limit with prepared/current `agent.run` policy.
Coordinated ADR-123/147 amendments preserve plugin strategy,
historical 33, published packages and accepted-turn schemas.

Amended in place on 2026-09-22 with owner approval, coordinated with ADR-123/147:
computer allowance and delegation lifetime use current capability-policy ceilings without fixed 16/3600 upper limits. Host-private positive exact values/deadlines, published packages, predicates, response construction and consent/currentness rules remain unchanged.

Amended in place on 2026-09-21 with owner approval, coordinated with ADR-123/147
and ADR-149/153: the compiled Agentic Engine settings exception and app-wide
request-default template are retired. Computer limits are capability-policy
ceilings; explicit response-construction selection has separate generic custody.
Engine defaults and their user configuration belong to plugin declarations.

Amended by ADR-165 on 2026-09-09 for plugin-declared skills and optional Run-bound reading; it adds no effect authority or generic invoker, and existing public packages retain their bytes.

Normative companion: docs/adr/companions/2026-09-06-profile-bound-agent-tools-v1-contract.md

Amends: ADR-004, ADR-010, ADR-016, ADR-028, ADR-034, ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-116, ADR-117, ADR-118, ADR-122, ADR-123, ADR-125, ADR-131, ADR-134, ADR-135, ADR-136, ADR-138, ADR-145, ADR-146, ADR-147, ADR-148, ADR-150, ADR-154, ADR-163

Amended by ADR-160 for OAuth authorization, custody and policy joins (2026-09-06), static-MCP response commitments (2026-09-08),
typed-resource dispatch commitments in the existing invocation journal (2026-09-09), and reviewed public-client URL onboarding (2026-09-11). The further 2026-09-11 amendment admits root HTTPS resources and standard OAuth discovery/client identity. Exact destination, consent and credential-use fences remain mandatory; no same-Run replay is added.

ADR-160's further 2026-09-11 catalog terminal-rejection amendment releases ordinary credential use after host context closure and canonical rejection. Its owner-approved 2026-09-16 recovery amendment also admits a separate exact canonical host-custody closure fact for OAuth MCP tool use. Missing closure proof and independent reflection fences remain; unknown tool-effect outcomes and the prohibition on replay are unchanged.

Builds on ADR-023, ADR-097, ADR-121, ADR-122, ADR-137, ADR-139, ADR-162, and ADR-164.

Accepted jointly with ADR-160 on the owner's reviewed instruction; release qualification is separate.
Clarified 2026-09-09: initial consent retains Memory/native roles and closes finite typed-read delegation.
Amended in place on 2026-09-20 on the owner's instruction: saved response-operator selection is also available to ADR-147 ordinary conversations through their distinct reviewed host operation. Function-tool support is not an operator requirement; existing construction identities, consent and packages remain exact.
Amended 2026-09-09 on the owner's instruction: explicit MCP consent may persist for a conversation or selected Profile.
Amended 2026-09-11 on the owner's instruction: one user-facing Agent profile supports optional tools and a shared Agent default; explicit editing may upgrade an existing current workspace preset in place.
Amended 2026-09-13: later equivalent explicit discovery may refresh new preparation's readiness while preserving original saved lineage, mismatch quarantine and already-prepared tool deadlines. Further amended on the owner's instruction: trusted Shell preflight may refresh insufficient catalog readiness before a requested new Run or explicit permission review using only already granted catalog access.
The former 2026-09-13 saved-defaults amendment presented one request template
under System Modules. Its ownership and compiled-manager rule are replaced by
the 2026-09-21 amendment below; historical accepted values remain immutable.
Further amended 2026-09-13 on the owner's instruction: stable context grants distinguish Profile disclosure permissions from ADR-163's transient mounted computer identities, preserving exact Run custody.
Amended 2026-09-14 on the owner's instruction: original undelegated, unconstructed accepted Shell turns use ADR-147's no-additional-effect initiation; direct initial endpoints and independent effect consent remain unchanged.
Amended 2026-09-15 on the owner's instruction: immutable prepared configuration is invalidated by committed selected-dependency changes. Edits outside the plugin lifecycle leave the loaded release in use; explicit replacement publishes a new generation. Fresh operational authority and per-Run custody remain separate.
Further clarified 2026-09-15 with ADR-137's owner-approved complete provisional-answer snapshot: only an unconstructed conversation may show its confirmed successful Agent response before mandatory Memory follow-up; selected construction, including an empty stack, withholds this preview. Final publication and command-result ordering are unchanged.
Amended 2026-09-16 on the owner's instruction: an optional plugin-selected model-input composition callback preserves exact ordered source handles while materializing one text block. The flat callback, published packages and effect authority remain unchanged.

Amended 2026-09-16 on the owner's explicit instruction: attachments are optional in the additive contextual-tools v2 Profile; old contracts and exact grant authority remain unchanged.

Clarified 2026-09-16 for MCP result interoperability: bounded finite decimal results may be rendered losslessly as untrusted text; canonical values, public packages and effect authority retain their existing meaning.

## Context

Typed integrations and custom MCP catalogs need model-native function proposals; existing text/image/Web callbacks cannot supply them without new contracts. An Engine registry creates ambient authority; remote descriptions cannot decide risk or effects. Known failures must remain usable evidence. Uncertain effects cannot be replayed; a new profile preserves those outcomes without reinterpreting Moves. The choice changes contracts, plugin communication, model egress, Run binding and worker state. Fixed callbacks, ambient invocation, a finite broker and deferral have distinct tradeoffs.

## Decision

### Exact material acquired during a Run

An optional contextual-tools v2 SDK operation may acquire one file from the
already selected computer. The plugin owns native path interpretation and
bounded immutable snapshot creation; it explicitly links a distinct, same-release
critical acquisition provider to that resource. Core verifies this link, exact
contract/release and policy. Older profiles and undeclared sources remain
unsupported; registry order, command stdout and image-shaped tool JSON grant
nothing. The companion owns wire schemas and limits.

Two separate trusted one-use reviews are mandatory: first the exact path,
resource and acquisition release; then the captured canonical version/content
and selected model destination. Read approval, computer execution authority and
initial attachment grants cannot substitute for disclosure approval. Current
leaf-model and Run grants remain conjunctive. Expiry, cancellation, presenter
loss or identity drift prevents new effect admission; reconnecting never
recreates approval. Raw paths and bytes remain outside durable approval records.

A retained acquisition Move records a known read or preserves uncertainty.
After exact receipt readback, the existing artifact owner publishes the snapshot
and acquired-input provenance independently of Run success. Only separately
approved versions enter later model Moves, with current graph/digest/authority
checks and unchanged contextual encoding. Initial and acquired inputs share the
eight-version/16 MiB Run budget. The engine receives references and metadata,
never storage access. Unknown dispatch or settlement stops without replay.
Later-turn reuse requires exact version selection and current disclosure
consent; historical selection digests and grants remain immutable.

This amendment reuses existing computer, artifact, model and Run owners.
Workspace scanning, stdout reinterpretation, model-provider filesystem access
and a new general content-source registry are rejected. Another source must
independently admit its acquisition contract. The cost is two explicit reviews
and additional custody; there is no provider/model coupling or implicit egress.
The 2026-09-26 architecture review retains this bounded amendment under the
existing owner rather than allocating a duplicate decision. Mechanical detail
is confined to the existing companion; the amended ADR review ceiling is 450 lines.
The 2026-09-27 review moves duplicate remote mechanics there to retain this ceiling.

### Prepared configuration and change-driven validity

Previously, successive Run boundaries reconstructed selected roles, source packages and provider options to prove a Profile current. The application now admits immutable configuration once per exact saved revision and mounted release, then observes committed changes to its selected dependencies. A bounded process-local index may warm after Save; canonical events remain truth. Cross-process writes and change-back invalidate affected entries. Incomplete history, database replacement or unreadable evidence cannot retain positive validity; publication requires unchanged dependencies. Preparation failure cannot change a committed Save's outcome.

The loaded release retains validated source declarations, packages and executable snapshot. Out-of-band source edits leave it in use until explicit lifecycle change. Disable, replacement, activation or generation loss invalidate affected preparation; no Run substitutes a release. New loading and worker launch still verify pinned bytes. This refines ADR-016/118 freshness without claiming protection from arbitrary trusted in-process code.

For these Profiles, model/native options are configuration observations of the exact mounted release and selected settings/connection dependencies, reusable while those inputs remain unchanged. They do not guarantee remote availability, select another account, authorize refresh or grant permission. Explicit inspection may observe newer availability; other option consumers retain their semantics. Invocation retains operation, credential and response validation.

Reusable facts are detached immutable values. Memory owners, computer resources, catalog readiness deadlines, presenter proofs, grants, dispatch seals and Run/thread custody remain per Run. Revocation, cancellation, exact grant matching, credential use and validation of new worker payloads, arguments and results remain live checks. The tradeoff is explicit dependency invalidation ownership instead of repeated reconstruction from mutable source files. The existing companion fixes the invalidation and publication rules.

### Optional attachments without mode switching

An Agent profile that supports files must also accept an ordinary text-only turn.
The additive contextual-tools v2 model and Agent contracts admit zero to eight
accepted artifacts; the saved Profile keeps one exact model contract for both
cases. The host does not fabricate context, change providers, select a text-only
fallback, or borrow another contract's permission. Existing contextual v1 packages
retain their required-artifact semantics and bytes.

The selected Profile may be explicitly replaced at its existing id using a fresh
compatibility snapshot and the ordinary revision/nonterminal-turn fence. The new
revision preserves user intent for the provider, model and selected tools; their
new exact binding evidence and scopes require their own current grants. No grant,
remembered consent or accepted Run is silently migrated. The same callbacks,
Memory provenance, artifact custody and effect fences apply. This small additive
contract costs new provider declarations and exact permission admission, avoiding
a saved Profile with two model modes and implicit authority conversion. The exact
companion fixes identities, bounds and replacement rules.

### Capability policy, plugin settings and response-construction selection

The combined request-default template and compiled Engine manager are retired.
ADR-123 owns computer policy; Capability contracts renders owner schemas. Plugin
declarations own defaults/overrides, rendered generically in System Modules.
Response construction instead has separate generic run controls and event-backed
custody, preserving order, repetitions, null/empty selection and independent
review/permission. Atomic conversion preserves valid values and historical facts.

Send captures displayed values. Revision changes invalidate unsubmitted Shell
review, not explicit caller requests, accepted turns or retained preparations.
Current policy gates new admission; edits never rewrite grants or confer access.
The companion fixes conversion, typed CAS, unknown writes and change-back rules.

### Model-round safety policy and plugin stopping preferences

For this ADR's function-tool execution profiles, `agent.run` owns the maximum
host-mediated model rounds per Run, independent of Engine strategy. Initial and
historical 33 remain; configuration admits any positive exactly representable
integer without an arbitrary operational maximum. Other execution profiles and
published 32 definition/proposal/invocation and 64 exchange capacities remain
unchanged. Policy cannot widen a package or silently truncate a transcript.

Preparation captures the displayed policy in the signed plan; admission persists
that exact snapshot in canonical `Job.created` metadata atomically with Job/Run
creation before effects. Historical absence means 33; new capture is mandatory.
Every model admission checks the next ordinal against captured and current
ceilings under the admission transaction fence. Raising cannot enlarge a sealed
Run; tightening preserves settlement. Accepted-turn variants remain unchanged.

Plugin declarations own stopping preferences; a read-only captured-budget
projection permits engine planning but confers no authority. Core never interprets
concrete Engine keys or decides continuation. The companion fixes custody/fences;
reusing Setting/Job facts costs explicit prepared/current admission validation.

### A finite broker selected by a saved Profile

Core admits the host-owned providerless `agent.run.tool_use` coordinator only inside the two additive function-tool Agent profiles. It is fixed `critical` authority, not an ADR-117 capability, provider, plugin handler, or generic RPC. Kernel types own immutable plans, validation, scope, and state rules; transport-neutral application services compose persistence, policy, and exact leaf dispatch. Concrete tool behavior remains in plugins.

A saved Profile explicitly selects a finite ordered set. Installation, activation, connection readiness, catalog discovery, and sole availability select nothing. Preparation seals the set; live Runs never acquire tools or substitute missing bindings. The Engine receives bounded display definitions and nonserializable, revocable, Run/worker-affine opaque handles. An alias or handle selects a sealed binding and grants no authority.

The 2026-09-11 amendment unifies the user-facing Agent profile, with optional typed/MCP tools and the shared
sequential default; Basic Inference remains separate. Current workspace and function-tool documents retain
exact internal execution selections. An explicit save may upgrade family-v5 to a function-tool document at the
same id, preserving creation/history and atomically advancing its default revision. The save requires a fresh
tool/model snapshot, exact predecessor revision, current stable computer selection, and no nonterminal turn
using that revision. Existing events, grants, accepted turns and execution packages are never rewritten or
widened. Startup does not upgrade presets; customized onboarding profiles cease automatic reconciliation.
Clarification on 2026-09-12: expiring editor snapshots do not erase the user's selected intent. The host may
project non-authorizing comparison digests for exact tool/account identity and reviewed binding content.
An editor may carry an already selected, unchanged binding into a fresh snapshot; changed or unavailable
bindings require explicit review or removal. Only current snapshot binding IDs enter the existing save
command. Comparison metadata never restores catalog custody, performs discovery, grants access, or substitutes
for save/Run currentness. The companion fixes the excluded freshness and ordering fields.

Empty tool selection is valid. Planning, execution and verification remain Engine-owned; this amendment
changes no child-agent execution boundary and authorizes no multi-agent claim. ADR-162 presenter rules and
ADR-164 rollover still apply: restarting or renewing a browser never resurrects operation approval. ADR-163's
stable selection and per-Run resource resolution remain exact.

Clarification on 2026-09-06: each saved function-tool Profile pins exactly one of the two execution profiles
and its corresponding model contract. Its entire selection snapshot and compatibility record use that
contract, including an explicit empty tool set. A turn with incompatible artifact requirements is unavailable;
it cannot switch contracts, rewrite saved bindings, or borrow the other profile's grants. Changing this
selection requires a complete Profile replacement from a fresh matching snapshot under the existing revision
fence.

Clarification on 2026-09-07: a saved binding's positive catalog revision is the canonical `catalog.observed`
event sequence, not its three-transition operation revision or an in-memory counter. It identifies evidence
and grants no authority.

Amended in place on 2026-09-13: an expired original observation no longer forces an unchanged saved Profile to be replaced after explicit discovery.
New preparation may join the original admitted selection to a later complete, exactly equivalent canonical observation within its unchanged
300-second readiness window. The saved binding identity, selected definitions, grants and remembered consent remain unchanged. Any observed catalog
mismatch permanently quarantines that original lineage, including after change-back. Prepared tools retain their pinned readiness observation and deadline;
a later read cannot renew a live Run. Read-only inspection performs no discovery, and new discovery still requires its independent active catalog grant.

The further 2026-09-13 preflight amendment permits the trusted Shell to perform that bounded discovery
before a requested new Run or current-permission review, for selected sources with expired, unavailable or
at most 60 seconds' readiness under active exact catalog grants. Page loads, GETs, timers and tool calls do
not discover. Pending/unknown discovery blocks dispatch; uncertain results stop without automatic retry.
The companion preserves independent metadata admission, exact joins, the 300-second window and no grant, Profile save, consent or prepared-Run renewal.

With ADR-170, the 2026-09-27 remote preflight amendment permits bounded host preflight before a new task from the exact live paired route,
using its unchanged saved Profile and existing catalog grants. Only valid canonical saved lineage with expired or at most 60 seconds' readiness
may refresh; missing, changed or unknown authority fails closed. Private route-affine custody admits no generic remote catalog command,
local impersonation, changed catalog adoption, automatic uncertain retry or renewal of an existing Run.

Clarification on 2026-09-07: initial consent consumption for a function-tool turn atomically records its exact
Job, Run, invocation, and approved binding before worker launch. The existing turn projection derives that
association from a content-free `kernel.conversation.turn.agent_run_bound` event and keeps it across
interruption or restart. This closes the provenance needed to inspect an unclosed Run; it adds no turn state,
retry authority, or fabricated Move. The existing execution relation retains its exact Move-bearing shape.

### Two contribution lanes

A typed tool projects one exact registered capability package. Independent contract-steward and provider
policy sidecars establish effect, disclosure, settlement, and retry floors. Request projection inserts only
the fixed schema version and identity-copies every remaining model-authorable field. Response projection
identity-copies only a steward-declared closed top-level field set. There are no callbacks, coercions,
defaults, hidden routing fields, or policies inferred from prose. The durable leaf scope must be derivable
before the Run. Physical and regulated financial effects are ineligible. Typed tools must be secretless or use
ADR-160's exact OAuth protected-resource context; direct static-secret typed tools are ineligible.

Amended in place on 2026-09-09: generic typed reads may use a saved-binding-derived provider/package/policy
leaf scope, closing their missing admission path without one host adapter per contract. It authorizes
schema-valid reads at that exact provider and OAuth resource. It excludes Agent/model identity, aliases,
catalog snapshots and arguments; Agent-use and request consent remain separate. It never replaces dedicated
capability authority. A validated ordinary response proves completion; business status remains result data
without inferred failure semantics.

A remote gateway supplies distinct `mcp.catalog.read.v1` (`high`, read) and `mcp.tool.invoke.v1` (`critical`,
unclassified external effect) providers. Individual MCP descriptors are untrusted bounded data, never
contracts or risk claims. Source contribution and gateway selection are independent, explicit, and
snapshot-fenced. A connection owner contributes an inert source facet; custom sources are event-backed branes
with exact connection relations and revision CAS. Source, registration, then selection are acyclic
commitments.

Remote registration and source replay remain exact inert, release-bound commitments.
Publication creates no selection or operation context, connection or credential
access. OAuth selectors alone cannot establish registration eligibility. Source
and gateway selections preserve event-backed revision CAS, exact endpoints,
existing connection identity and no ambient writer. Only the fixed source-only
catalog caller gets its narrow exception. The one-operation remote connection
context exposes only its sealed protocol methods, never a general resolver,
vault, transport or cross-plugin import. The existing companion retains the
2026-09-07/08 registration, replay, recipient and dispatch-marker mechanics.

### Generic typed execution contexts

The optional `execution_context` contribution admits arbitrary plugin-defined
request and result schemas under the existing exact package and policy join.
Its host-created context supplies a typed completion acknowledgement and optional
finite prepared host services. Zero services are valid: arbitrary business
behavior stays in plugins without a business-specific Core adapter.

The Engine remains caller and grant holder. Preparation commits the descriptor
and every service's exact authority fingerprint into an additive saved binding
and leaf scope before Run creation. Each service owns its schema and authority;
Core composes those services without an ambient name/payload invoker. Registered
risk/effect/egress floors, current grants and exact argument approval remain
conjunctive. Merely declaring optional connections does not make local work
remote; actual selected service authority determines source access and egress.

`context.complete` records one invocation-bound trusted contract acknowledgement,
not an independent proof of side effects or an OS containment guarantee. It does
not settle early. Host service evidence takes precedence: uncertainty cannot
become known and a confirmed effect cannot become `no_effect`. Missing or
malformed receipts and callback exceptions after dispatch preserve uncertainty;
invalid business results cannot erase a confirmed effect or authorize replay.
The context is thread-affine, bounded, nonserializable and revoked before
settlement. Closing it neither cancels a dispatched effect nor restores it on
restart. The existing companion fixes the additive grammar and monotone rules.

The same-plugin record service reuses ADR-150/154's schema, revision, authority
and effect path without exposing a database, writer, secret or locator. This
optional adapter is not the universal tool model. The former read-only path,
OAuth lane and exact historical bytes remain unchanged. Requiring host adapters
for every business tool is rejected; trusting result prose as effect evidence
is also rejected. The cost is explicit acknowledgements and bounded dependency
preparation rather than implicit success or authority.

### Additive model and worker contracts

`model.infer.tools.v1` and `model.infer.contextual_tools.v1` carry closed bounded ordered definition and
exchange arrays in ordinary request fields. Dynamic schemas and arguments cross only as validated canonical
JSON strings. Results use canonical JSON strings or the bounded untrusted text normalization described below;
no open JSON object or new scalar type crosses the package boundary. Exact provider/model compatibility
facets and package sidecars are required; model listings and name heuristics prove nothing.

One response is assistant output, exactly one proposal, or sanitized malformed- proposal evidence. Mixed or
multiple proposals dispatch no prefix. Core independently reparses aliases, JSON, schema, and bounds. The new
conversation execution profiles use binding/provider-context v2 and the v2 worker protocol, retaining Memory,
computer, native image/Web, construction, and artifact roles. Amended 2026-09-09 on the owner's completion
instruction: an explicitly selected response stack uses ADR-124 and ADR-125's unchanged public-text operator
package before canonical conversation publication. Additive consent and source/sink identities bind this one
live turn; intermediate candidates remain transient. Only the gated output and content-free provenance become
durable. Failure withholds output, preserves Run truth, and grants no replay or fallback. Old contracts,
scopes, and ABI remain byte-exact, with no inference fallback.

The 2026-09-16 ordered-text composition amendment follows ADR-165's optional SDK
extension precedent. The plugin explicitly chooses composition and retains context
selection; Core owns exact custody and materialization. Only the two function-tool
profiles gain this alternative to ADR-123's one-block-per-handle mapping. Original
handle order, completed Recall provenance and artifacts remain exact in selection
v2; the flat callback and selection v1 are unchanged. No context is dropped or
re-sealed, package or authority is widened, or uncertain effect replayed.
Composition avoids fragmentation limits without a new text cutoff or token-capacity
promise. Contextual segmentation can change; universal provider-byte equivalence
is not claimed. Larger model packages are unnecessary for one valid composed text
block. The existing companion fixes the additive operation and evidence schema.

### Authority and informed approval

Approval transition events retain the exact content-free record and its digest; the current approval table is
a replayable projection of those events.

The exact Engine plugin remains caller and grant holder. Every tool passes the providerless Agent-use gate and
the ordinary registered leaf contract, policy, provider currentness, connection, and exact five-field scoped
grant checks. Only its static consumer manifest/package requirement may be replaced by
`agent.run.tool_leaf_consumer_requirement.v1`, sealed after Job, Run, worker, and durable authority exist. It
binds the exact package and finite set, grants nothing, and contains no argument or approval. Provider
sidecars and lifecycle checks remain mandatory. Generic invocation rejects the dedicated path.

Model tools, context-egress v4, Agent-use, leaf, and catalog scopes remain separate acyclic commitments.
The 2026-09-13 stable-context amendment replaces mount-affine v3 disclosure grants for current preparation with
a stable semantic commitment, so normal restart preserves reviewed Profile permissions. Exactly three transient host-generation/resource handles are excluded; exact Run bindings and all currentness checks stay intact.
Historical v3 scopes retain their exact bytes and revocation. They never authorize v4: its one-time explicit grant uses existing review, with no conversion, backfill or migration. The companion fixes the closed projection.
Profile authorization may atomically grant the missing set without starting a Run; revoking Agent-use does not revoke independently reusable model/leaf grants.
The 2026-09-14 no-additional-effect initiation amendment permits only an already accepted Core-owned trusted Shell Send to consume the original function-tool outer challenge without a second human prompt.
All computer predicates and selected tool bindings must require `per_operation`; finite request-set delegation and response construction are excluded. Memory/native roles retain their exact independent grants and custody; direct CLI/HTTP initial endpoints retain their ceremony.
Fresh turn, Profile, binding, presenter and private launch-custody checks remain. No effect consent is granted or remembered, and no plan, deadline or uncertain outcome is renewed or replayed. MCP operation consent remains exact or independently explicitly remembered below.

Ordinary grants never approve model-authored arguments. MCP defaults to exact operation approval, with every
argument in bounded Core rendering. The user may explicitly allow future arguments for that exact tool and
connection in this conversation, or remember consent for the selected Profile. This replaces the former
unconditional per-call rule to avoid repetitive approval. Consent is durable, inspectable and revocable;
provider, policy, tool definition, endpoint, authorization or model-recipient changes require fresh consent.
Catalog freshness alone does not renew or invalidate it. Critical risk and all other grants remain unchanged.
Only typed read-only tools may use a finite, fully materialized, count/deadline-bounded Run allowance; other
typed tools require exact approval.

Web decisions require phase-specific authenticated presenter proof over the operation, rendering, request
commitment, Origin, session, challenge, nonce, and expiry. HTTP bearer authority is not human consent. CLI
approval requires the controlling terminal. Approval consumption, budget reservation, Move, intent, and
invocation seal commit atomically. Denial, stale authority, independently proven presenter loss, expiry, or
noninteractive use dispatches nothing and disables only that tool. Transport loss is not a decision.

Clarification on 2026-09-08: the Job-specific tool presenter derives its key from the existing private parent
presenter key and exact public session metadata. HTTP transports metadata only; bearer authority cannot
retrieve a signing key. The companion fixes domain-separated derivation, preserving the existing parent
lifetime and one-use operation proof without new authority.

### Settlement and result custody

Pre-Move rejection creates safe evidence linked to the completed model Move. After tool Move creation, proved
pre-dispatch failure completes that Move with a known no-effect settlement. Known success and known semantic
failure use `MoveState.COMPLETED`; a separate settlement records effect certainty and recovery.
Confirmed-effect failure permits only a final model answer, no later tool. Proven no-effect failure may permit
bounded repair or unrelated work. Integrity failure is Run-fatal only when no effect is proved.

Any possible unconfirmed tool effect terminalizes the turn as `outcome_unknown` while preserving its running
Job, Run, and in-flight Move. There is no settlement receipt, public answer, automatic retry, or resume.
Neither `isError`, 401/403, timeout, cancellation, nor plugin prose proves absence of an effect. A consumed
dispatch marker defeats a claimed `proven_no_bytes_sent`. OAuth mutation uncertainty before tool dispatch
separately disables that exact tool with no tool effect, permitting unrelated work.

ADR-160's 2026-09-16 recovery amendment separately records proved closure of exact OAuth MCP tool credential use.
This may unblock a later independently authorized refresh or invocation; it is not a settlement receipt and
never rewrites the original unknown effect or its running Job/Run/Move. Active callbacks remain fenced.
Historical recovery requires actual owner quiescence and exclusion, not a deadline, restart or new generation.

Raw results and the ordered transcript stay in private Run-scoped custody. The Engine receives safe
observations and opaque handles. Each later model call consumes a fresh result-release seal; Core reconstructs
the exact exchange using dedicated untrusted frames. Known failures disclose metadata only. Terminalization,
cancellation, worker loss, and exhausted budget erase private material. Metadata-only receipts replay from
events. The orthogonal `completed_with_tool_limitations` presentation creates no new lifecycle state. Existing
transient activity remains content-free.

The 2026-09-16 result-normalization correction replaces rejection of otherwise
valid bounded MCP results containing finite decimals with lossless JSON text
rendering in the existing untrusted text field. The plugin retains number
lexemes rather than rounding through binary floating point. Canonical-compatible
results keep their existing representation. Neither this text nor a server's
advisory output schema satisfies a sealed canonical result schema. The same
combined byte, structural, credential-admission and settlement limits apply.
This avoids expanding the shared canonical value domain, discarding remote
fields, or introducing a new public contract for ordinary result text.

### Network and public boundaries

Initial MCP uses Streamable HTTP over strict public HTTPS. Every network step validates the exact endpoint,
all A/AAAA answers, pinned public IP and TLS name, deadline, and current binding. Mixed/private/changed
answers, redirects, ambient proxies, and resolver fallback reject. A complete catalog has bounded freshness
and duplicate-free identities. Incomplete pagination is unsealable. Catalog change quarantines selection; it
never hot-adds tools or proves remote schema immutability. Arguments are approved against the exact observed
definition.

The original versioned plugin API leaves and optional extensions declared in the companion
have closed exports and no ambient Core service, storage, registry, or transport access. ADR-117's outer schema language is
unchanged. V1 excludes stdio/private-network MCP, arbitrary execution, parallel calls, server-initiated
callbacks, resources/prompts/sampling/elicitation, inferred idempotency, and same-Run OAuth pause/resume.
Test-only loopback transport grants no production eligibility.

## Alternatives Considered

- Widening existing inference would reinterpret published semantic, schema, grant, and egress identities.
- An ambient registry or name/payload invoker permits effects outside the saved finite binding.
- Fixed callbacks alone cannot represent a changing user-selected MCP catalog.
- Remote schemas/annotations cannot establish authority, confidentiality, or settlement guarantees.
- Failing every Run on a tool error loses useful known-no-effect evidence; uncertain effects still require stopping.

## Consequences

The finite broker enables selected typed and remote tools while old profiles remain usable. Known failure
becomes useful durable evidence; uncertainty stays conservative. The cost is additive contracts, a worker ABI,
exact approval and selection machinery, private result custody, and stricter compatibility gates. The
companion fixes fields, limits, digests, package bytes, transitions and vectors. It does not attest to server
honesty, sandbox plugins, or authorize release qualification.
