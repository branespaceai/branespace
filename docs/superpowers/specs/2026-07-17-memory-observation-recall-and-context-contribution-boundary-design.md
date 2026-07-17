# Memory Observation, Recall, And Context-Contribution Boundary Reframe

Date: 2026-07-17

Status: historical design exploration; not implementation authority

Authority: this document is non-authoritative supporting work. It does not
accept, amend, supersede, or reject an ADR; allocate a public identity; authorize
production code; or make an external plugin eligible for activation.

Direct governing ADRs: ADR-002, ADR-004, ADR-013, ADR-016, ADR-028, ADR-034,
ADR-071, ADR-079, ADR-088, ADR-095, ADR-097, ADR-105, ADR-116, ADR-117,
and ADR-118.

ADR-120 was still Proposed while this document reconsidered its premise; it has
since been Rejected. This document is not its companion and creates no
precedence relationship with it.

Current supporting analysis: the later
`2026-07-17-memory-observation-recall-embedding-and-revectorization-boundary-design.md`
consolidates the subsequently reviewed full Memory scope. This record remains
historical design evidence; neither document is ADR authority.

## 1. Outcome

The primary Memory boundary should be designed around two plugin-owned
responsibilities over one admitted user input:

1. find bounded, relevant prior material for the input; and
2. decide whether and what from the input is worth retaining.

The pressing cross-plugin problem is not canonical Memory-item materialization.
It is how zero, one, or many independently installed Memory plugins contribute
useful material to any authorized consumer without directly mutating a prompt,
knowing a concrete model provider, or becoming ambient runtime middleware.

The recommended shape is two independent lanes:

```text
admitted input
|-- synchronous recall --> bound selection owner --> downstream consumer
`-- post-acceptance observation ------> selected Memory plugins' private strategy state
```

Memory never pushes directly into an LLM request. A bound contribution-selection
owner decides when to pull provider-attributed suggestions, which suggestions
enter the current operation, and what final input reaches the downstream
consumer. The first proof uses an agentic-engine plugin as that owner and an
ordinary `model.infer` provider as the consumer. Other authorized consumer
types may reuse the boundary only after they define the same selection,
disclosure, and lineage ownership.

## 2. Why ADR-120 Is Paused

ADR-120 is mechanically careful within its chosen scope, but that scope starts
with explicit CLI materialization, a host-committed canonical Memory topology,
and delivery to one separately bound projection provider. It deliberately
excludes automatic input observation, retrieval, provider fan-out, agent
integration, and context contribution.

Those exclusions are now the identified product pressure. Accepting ADR-120
first would freeze a large Memory-specific identity and coordinator surface for
an optional publication workflow before the essential runtime relationship is
understood.

The following ADR-120 invariants remain useful design input:

- Memory strategy stays in plugins, not the kernel;
- provider selection and authority are exact and host mediated;
- plugins do not import or privately invoke one another;
- content disclosure, private-storage custody, retry, and provenance fail
  closed; and
- provider-private state never becomes shared truth merely because a provider
  acknowledges it.

Its exact materialize/project identities, schemas, coordinator, delivery
receipt protocol, and mandatory `core.memory.item` topology are not assumed by
this reframe.

## 3. Memory's Runtime Role

A Memory plugin is best understood as both:

- an **observer**, which may derive durable or rebuildable private state from an
  admitted input; and
- a **context contributor**, which returns bounded provider-ranked suggestions
  for a current input.

It is not inline mutable middleware. It does not edit another plugin's prompt,
hold a reference to an agent's internal history, discover model providers, or
write into a model provider's request.

The two responsibilities may be implemented by one plugin release and one
private database. They remain distinct admitted operations because they have
different timing, risk, authority, retry, and failure semantics.

Illustrative operation labels in this document are:

```text
memory.observe(input) -> provider-owned retention attempt
memory.recall(input)  -> ordered bounded contributions
```

These are descriptive labels, not allocated capability or package identities.
The first concrete package may use a narrow Memory-specific recall contract.
This document does not yet justify a universal context-packet contract for all
possible context sources.

## 4. End-To-End Operation

The intended recall sequence is pull-based:

```text
1. trusted surface or upstream plugin submits one immutable bounded text input
2. host admits the operation and seals scope, policy, participants, and authority
3. host starts the exact bound contribution-selection owner
4. that owner seals its own base/framing text blocks before seeing Memory output
5. that owner may invoke one narrow zero-argument bound-recall operation
6. the host revalidates and mechanically invokes the sealed recall-provider set
7. providers independently return zero or more ordered source contributions
8. host validates, bounds, attributes, and collects one slot per provider
9. selection owner submits a typed layout of frozen-base refs and Memory handles
10. host resolves the layout and commits metadata-only pre-egress intent
11. host invokes the separately bound model and links every terminal attempt
12. a later independent observation attempt may follow the owning operation
```

The host does not eagerly recall before the selection owner runs. Recall occurs
only when that owner invokes its narrow callback. The mechanical provider
fan-out and collection happen inside the callback; provider discovery and a
generic invoker never cross into plugin code.

The frozen base/layout rule is deliberately proof-only. The plugin authors its
base prompt, framing, selection, and order; the host only resolves typed
references. It is not a universal context-packet or production prompt format.

The operation seals one mandatory causal exclusion before any observation of
the current input. Every recall attempt and outer retry reuses that exclusion,
so later retention cannot make the input retrieve itself. Snapshot
reproducibility beyond that exclusion is not claimed by the first proof.

## 5. Ownership

| Concern | Owner |
| --- | --- |
| Event, brane, relation, capability, permission, and generic lifecycle primitives | Kernel |
| Generic contract, permission, lifetime, and trace invariants | Kernel services |
| Runtime composition, exact plan, adapters, and mechanical collection | Application services |
| Extraction, retention, indexing, ranking, and local ordering | Memory plugin |
| Semantic merge, budget, formatting, and final choice | Bound selection owner |
| Provider-specific inference protocol | Selected `model.infer` provider |
| Surface intent and rendering | CLI, HTTP, shell, or another admitted surface |

Application services compose accepted generic enforcement and concrete
adapters; they do not own selection or context policy. The host may preserve
operation-plan order and enforce structural limits. It must not normalize
relevance across providers, reinterpret provider candidates, or decide which
candidate is intellectually useful.

## 6. Input Versus Mediation Metadata

The input is the only **semantic Memory argument**. The first proof freezes it
as the exact ordered text blocks already admitted for the agent operation. It
does not create a multimodal or universal content envelope.

The protocol separates three layers:

1. the recall handler payload contains only the exact immutable text input;
2. immutable provider-visible invocation context contains the sealed scope,
   mandatory causal exclusion, and physical limits needed to constrain the
   provider's own read; and
3. host-only plan state contains routes, artifacts, grants, trust, policy,
   downstream destination, retry identity, and handler authority.

The operation therefore also needs host-authored mediation metadata that is
not a caller-controlled Memory strategy argument:

- current caller and exact provider binding;
- conversation, run, workspace, actor, or other semantic scope;
- causal input/event/message/operation identity;
- privacy, persistence, locality, reveal, and downstream-egress policy;
- request correlation and observation idempotency identity;
- one mandatory causal exclusion for the current input;
- deadline and physical input/output limits; and
- required or optional participant classification.

The exact proof contract must state which visible fields enter its request
digest and which host-only fields enter its binding identity. Observation
idempotency has a separate identity because it is an effect, not a recall
request.

Two identical text strings in different scopes are not necessarily the same
admitted operation. Provider code cannot supply, relax, or override this
metadata.

Literal input need not be copied into the event ledger. A durable causal fact
may remain metadata-only and may reference an existing content object when the
governing persistence policy permits one. Incognito, ephemeral, or
retention-denied operations must not acquire hidden durable prompt storage.

## 7. Onboarding And Multiplicity

The onboarding experience may offer one simple Memory choice while preserving
the lifecycle and authority distinctions underneath:

```text
none
one or more explicitly selected Memory plugins
all currently and subsequently compatible enabled Memory plugins
```

That choice records contract-specific intended composition. Installation,
enablement, activation, runtime loading, and handler availability remain
possibilities; they do not independently authorize prompt disclosure or
participation.

Recall authority is conjunctive. For every selected recall provider and scope,
both the originating caller/top-level operation and the selection-owner plugin
need independent exact recall/reveal authority. Neither subject's grant implies
the other's, and the onboarding profile grants neither.

For each input operation the host resolves the exact finite eligible participant
set, artifacts, contracts, required/optional roles, authority, deterministic
order, total provider count, aggregate deadline, candidate count, and byte
limits before any prompt disclosure. An open "all compatible" profile is valid
only when its eligibility and total-order rules are explicit and the exact
bounded realized set is captured for the operation. The profile is never a
grant: each newly realized provider independently passes current trust,
locality, reveal, persistence, and authority admission.

Zero providers is a valid composition when Memory is optional. Several
providers are also valid. The kernel does not reject a redundant or unusual
combination merely because it may produce semantically overlapping results.

## 8. Recall And Context Contribution

Recall is a bounded, side-effect-free, replay-safe read operation on the current
downstream critical path.

For the first proof, each provider returns an ordered list of exact canonical
source references only. A source is an admitted event/brane/relation graph that
references exact text-object bytes; a standalone or ephemeral object is not
canonical truth. Provider-authored snippets, summaries, literal candidate
content, raw similarity scores, and provider-global candidate identifiers do
not cross this boundary.

Array order is the provider's local preference order. The host validates each
source against the sealed scope, causal exclusion, current disclosure policy,
and physical limits before revealing its existing exact text to the selection
owner. It then assigns an opaque operation-scoped handle. Raw relevance values
are neither required nor globally compared.

Collection returns one result slot in operation-plan order for every bound
provider. A slot is exactly valid-empty, contributed, optional-failed, failed,
or unattempted. A required provider's valid-empty result is success. Required
failure, or optional failure when partial results are forbidden, records failed,
marks every remaining slot unattempted, returns no aggregate to the selection
owner, poisons operation success, denies the later bound-model callback even if
plugin code catches the recall failure, and stops sequential calls. Optional
malformed, denied, revoked, timed-out, or failed results become optional-failed
and permit continuation only when the sealed profile allows partial
contribution.

The first proof invokes providers sequentially in plan order. Before each input
disclosure the host revalidates runtime generation, active handler, artifact,
contract, both authority subjects' grants, scope, locality, and deadline.
Revocation of the originating operation, selection-owner lifetime, shared
scope/reveal authority, or downstream egress admission poisons the operation,
stops remaining calls, and denies the model callback. Revocation local to one
optional provider before its disclosure follows that provider's optional-failed
rule only when partial results are allowed; the equivalent required-provider
revocation is aggregate-aborting. Retained callbacks are invalidated and late
results are discarded. Bytes already disclosed to trusted same-process code
cannot be recovered.

The bound selection owner may apply its own merge policy, including provider
quotas, stable provider order, deduplication, diversity, and token or character
budgets. Fetch-all-then-trim is forbidden: provider-local and aggregate bounds
apply before source reveal.

Recalled text is attributed, untrusted data. It never becomes system,
developer, tool-control, permission, or capability authority through its
position or formatting. The selection owner, not Memory, has final authority
over the current context and must encode recalled text as data appropriate to
the downstream contract. Independent tool and effect authority remains in
force even if recalled text contains instructions. The model provider receives
only the already composed provider-neutral input and remains unaware of Memory
participation.

## 9. Observation And Retention

Observation is outside the first recall proof. Its later proof uses one exact
eligibility anchor: the owning operation accepted the immutable input before
any downstream result. The initial process-local implementation attempts
observation only after that owning operation reaches any terminal state,
including a terminal failure after input acceptance. A pre-admission failure is
never observable.

Required-recall failure does not change observation eligibility. Persistence
policy does. Incognito, ephemeral, retention-denied, or unknown persistence
state mechanically omits observer resolution and dispatch before any observer
receives input. Recall policy is evaluated separately and may also deny recall.

Observation failure never retracts the accepted input or fabricates a
successful retention result.

The observation proof begins with deterministic plugin-local retention only.
Model-assisted extraction and a shared embedding provider remain later,
separate pressures. `model.infer.v1` must not be misrepresented as an embedding
API.

The first process-local observation slice makes no restart-delivery guarantee.
A crash after input acceptance and before dispatch may produce zero attempts;
an outer retry may produce duplicates. Every individual attempt must therefore
be idempotent, but the design claims neither at-least-once nor exactly-once
delivery.

Before that second proof begins it must close a stable-key and terminal-outcome
protocol. Retained and declined outcomes both require transactional
deduplication. Changed input, scope, binding, policy-relevant persistence, or
causal exclusion under the same key must conflict. Private commit followed by
lost response or trace must distinguish replay/already-applied, conflict, and
outcome-unknown rather than guess success or absence.

No durable generic event-subscriber or outbox subsystem is assumed. The later
observation proof may explicitly fan out after the owning operation reaches a
terminal state through one transport-neutral application coordinator. A durable
reaction mechanism should be considered only when multiple concrete observer
families require restart delivery, cursors, backpressure, and replay.

If later model-assisted extraction is admitted, it adds a fourth disclosure:
Memory observer to extraction model. That operation requires one exact prebound
provider/model plus independent authority for both the originating operation
and observer plugin, current locality/egress admission, and immediate
revalidation before the callback. A local Memory provider may not launder
prompt bytes to a cloud model.

## 10. Private Storage And Shared Truth

A Memory plugin may own a dedicated SQLite/vector database provisioned and
migrated under ADR-013. Embeddings, vector indexes, tokenizer state, rank state,
and caches are derived private implementation state.

For the smallest observation slice, the canonical source remains an admitted
event/brane/relation graph that references the exact message/input object. The
plugin privately indexes that source reference and exact source content or
deterministic chunks. That index must be rebuildable or honestly treated as
replaceable provider state. An unreferenced object or transient prompt is not a
canonical source.

If a plugin synthesizes a new proposition distinct from its source input and
that proposition is intended to become shared, inspectable, editable, or
portable branespace Memory, the new meaning cannot live only in a private
table. A later, separately justified publication boundary may create an exact
object/brane/event with provenance. ADR-120's fact-proposal work may inform
that optional boundary, but publication is not a prerequisite for basic recall.

Runtime operational access to the plugin's own migrated database remains a
real custody question. Recall needs a scope-confined read-only own-storage
facet; observation needs a separately admitted write facet. They should be the
smallest own-storage runtime facets justified by concrete plugins, not kernel
Memory behavior, and must expose no filesystem path, raw cross-plugin database
access, or generic service locator.

These facets are capability hygiene, not hostile-code containment. The current
same-process Python runtime is trusted and retains ambient OS-user power. A
production observation design also remains blocked on explicit custody across
disablement, uninstall, retention expiry, backup, cleanup, and deletion; those
concerns are not required for the read-only test proof.

## 11. Failure, Timing, And Retry

- Recall has a bounded deadline. A result arriving after context finalization
  cannot mutate an already submitted downstream request.
- The selection owner first seals its bounded base/framing text blocks. Those
  bytes cannot change after any recalled content is revealed.
- The test-only profile permits zero or one accepted bound-recall callback. It
  takes no plugin-supplied argument because input, provider set, scope, cutoff,
  bounds, and authority are already sealed. A second call is denied and poisons
  success even if provider code catches the denial.
- Provider required/optional classification applies only if recall is invoked.
  The test profile permits a successful model attempt without recall. Recall is
  denied after the bound-model attempt starts.
- The binding profile distinguishes required from optional contributors. A
  required valid-empty result succeeds; required failure blocks the aggregate;
  optional failure may yield a traced partial set only when explicitly allowed.
  Once an invoked recall poisons success, catching its error cannot restore the
  model callback or successful agent terminalization.
- Malformed, over-budget, unauthorized, stale, or mismatched provider output is
  never silently accepted or reformatted into valid content.
- The first proof performs no host-controlled provider retry. A repeated outer
  operation must resolve its own exact binding and cannot use a previous
  operation's handles or callback.
- Observation retry uses the same semantic input and stable idempotency
  identity. The provider owns deduplication in its private transaction.
- Observation failure is inspectable but does not fail prompt acceptance by
  default.
- Provider usage counters or learning-from-selection must not turn recall into a
  hidden write. Such updates are a later explicit observation/effect.

The first proof is sequential. Concurrent scheduling remains unchosen until a
real latency requirement justifies cancellation, draining, and adversarial
completion-order semantics.

## 12. Disclosure And Lineage

The read path has three separate disclosures:

```text
input -> Memory provider
Memory contribution -> bound selection owner
selected contribution -> final model or other consumer
```

Each requires its own admitted scope and policy. A local Memory provider does
not make later cloud-model egress permissible. The host and selection owner must
evaluate the final destination before selected content crosses that boundary.

Runtime generation, provider activity, exact grants, scope, locality, reveal,
and egress authority are revalidated immediately before each disclosure and
the final provider call. A revoked or expired operation discards remaining and
late results and invalidates every retained callback.

The first proof uses only host-validated canonical source references. Missing,
ambiguous, out-of-scope, excluded, policy-unknown, or non-canonical sources fail
closed before reveal. Later provider-authored or synthesized contributions need
an independently enforceable scope, sensitivity, and handling contract; an
unclassified contribution is ineligible for external egress.

The host returns revealed contributions under opaque operation-scoped handles.
Handles cannot be reused across operations and are never durable global Memory
identities. One handle resolves to the source's exact ordered tuple of text
blocks.

Before recall, the selection owner seals its own bounded base/framing blocks and
receives operation-scoped base-block references. After recall it calls the
selection-aware bound-model operation with only a typed ordered layout. Every
layout entry names exactly one frozen base-block reference or one current
Memory handle; no new literal text is accepted after reveal. The host resolves
the layout into the final `model.infer` text blocks.

Every selected Memory-handle occurrence maps one-to-one to one contiguous copy
of that handle's complete ordered source blocks. Two handles with identical
text remain distinct; selecting both produces two separately attributed block
occurrences. Unselected recalled content cannot enter the mediated model call
as an untyped framing block.

The plugin still owns base text, Memory selection, layout order, and whether to
invoke recall. Host resolution is a mechanical proof constraint, not semantic
prompt assembly. Because trusted same-process plugin code has seen recalled
bytes, this mechanism cannot detect paraphrased, summarized, or otherwise
transformed reuse through ambient code. It proves exhaustive exact-block
lineage on the admitted callback, not hostile-plugin information-flow control.

Before the model side effect, the host commits a metadata-only selection/egress
intent. Failure to commit prevents provider invocation. The intent ties
together:

- the input operation;
- exact Memory provider invocation and artifact/contract binding;
- exact selected operation-scoped handles resolved to canonical source
  references without persisting candidate text or a plain content digest;
- the selection owner and its exact selection; and
- the exact downstream provider/model binding and final egress admission.

After every downstream provider attempt that received the request, success or
failure, the host links its terminal model fact to the pre-egress intent.
Terminal-link failure cannot erase the external effect and does not authorize a
blind provider replay. The enclosing proof operation cannot succeed: it closes
with a fixed failed/outcome-unknown classification, and fresh-process
inspection treats an intent-only or unlinked terminal prefix as unknown rather
than success. Successful agent terminalization requires the exact link.

This document allocates no production event or relation identity for that
lineage. The test-only proof may use test-owned fact identities to establish the
smallest evidence needed to prevent hidden Memory injection. Stable canonical
source identifiers remain correlation-sensitive metadata and require the same
bounded inspection and disclosure policy as existing message provenance.

No prompt, recalled text, final payload, ordinary content hash, provider body,
exception text, or secret may enter events, traces, logs, status, CLI/HTTP
diagnostics, or test failure messages.

## 13. Current Substrate Gap

The current `InMemoryEventBus` is synchronous, process-local, fail-fast, and
has no durable subscriber cursor, restart replay, or plugin runtime
registration. It is not the event queue assumed by the product description.

Current generic capability routing selects one exact provider. It must not be
silently widened into ambient multi-provider invocation. The first recall
proof therefore needs a contract-specific operation plan and a narrow
application-service fan-out/collection path.

The current agent provider context demonstrates the safer downstream shape: a
provider receives a narrow bound operation, not a generic capability invoker.
One distinct test-only agent profile may expose an optional zero-argument bound
recall callback and a selection-aware bound-model callback. Their participant
sets and authority are sealed before the agent handler begins; their lifetimes
are same-thread, non-reentrant, and revoked on handler return or failure.

## 14. Smallest Feasibility Proof

The first proof should exercise the pressing read path before automatic capture
or durable Memory publication:

1. define a distinct test-only profile rather than reinterpret
   `agent.run.single_move.model_only.v1`;
2. keep every proof DTO, callback, coordinator, provider, fact identity, and
   storage adapter under tests and unreachable from production composition,
   manifests, CLI, HTTP, Web Shell, and generic capability invocation;
3. bind one agentic-engine provider, one model provider, and zero, one, then two
   fixture Memory recall providers over one exact bounded text input;
4. give the agent provider narrow base-seal, optional zero-argument
   at-most-one-attempt recall, and typed-layout model callbacks, with no generic
   invoker;
5. require independent exact recall/reveal authority for the originating
   operation and selection-owner plugin against every selected provider/scope;
6. use sequential bounded provider calls that return ranked canonical source
   references, then host-validate and reveal exact source text under opaque
   operation-scoped handles;
7. let the agent author and freeze base blocks before recall, then select a
   layout containing only frozen-base references and Memory handles;
8. host-resolve every handle one-to-one, commit metadata-only pre-egress intent,
   invoke the model, and link every terminal attempt that received the request;
9. prove provider count, aggregate candidate/byte/deadline bounds before reveal;
10. cover valid-empty, contributed, optional-failed, failed, and unattempted
    slots; partial allowed/forbidden; required failure; deadline; revocation;
    callback ordering/reuse; stale handles; identical candidate text; multi-block
    sources; invalid layout; no-recall model use; and no-Memory operation;
11. prove intent-only and unlinked-terminal prefixes close failed/unknown and
    never authorize provider replay or successful agent terminalization;
12. prove restart inspection of test-owned metadata while prompts,
    contributions, payloads, hashes, and provider errors remain absent from the
    database, logs, exceptions, status, CLI/HTTP diagnostics, and failure text;
    and
13. delete the proof if it requires production API growth, direct plugin
    imports, provider discovery, a generic invoker, Core-owned semantic merge,
    private provider text without canonical scope proof, or model-provider
    awareness of Memory.

Only after the recall/context path is sound should a separate test-only proof
add explicit post-terminal observation, read/write own-private-database facets,
and deterministic retention. It must cover lost dispatch, duplicate attempt,
retained and declined replay, conflict, private-commit/result-loss, and
outcome-unknown. Model-assisted extraction is later still and requires its own
dual-subject model/egress authority review.

Both proof stages remain non-production and use identities distinct from every
accepted profile. CLI and typed HTTP parity follow only after a shared
transport-neutral operation is accepted; the proof itself adds neither.

## 15. Explicit Non-Goals

This exploration does not add or authorize:

- a kernel Memory service, table, lifecycle, scheduler, or ranking algorithm;
- automatic prompt access merely because a plugin is enabled or activated;
- direct Memory-to-model injection or model-provider Memory awareness;
- a generic plugin capability invoker or universal multi-provider router;
- a universal context packet, global score normalization, or Core semantic
  aggregator;
- a durable event-subscription/outbox/worker system for one consumer;
- a mandatory canonical brane for every private chunk or embedding row;
- an embedding capability without a concrete separate provider;
- Memory cost, token, inference-budget, or move-count policy in the kernel;
- retrieval learning, consolidation, decay, editing, forgetting, purge,
  physical erasure, sync, or remote Memory;
- production CLI, HTTP, UI, manifest, migration, runtime facet, callback,
  provider, or registration; or
- acceptance, amendment, supersession, or rejection of ADR-120.

## 16. Questions To Resolve Before An ADR

1. Is the first public boundary narrowly `memory.recall`, or do two concrete
   non-Memory contributors justify a generic context-contribution package?
2. Does the canonical source-reference shape remain sufficient once a real
   Memory strategy needs derived summaries rather than source chunks?
3. After the agent proof, which other consumer has concrete pressure for the
   same recall boundary and owns equivalent selection/egress semantics?
4. How is the onboarding Memory profile stored without creating a premature
   universal binding-profile table?
5. What generic own-private-database runtime facet is justified by Memory and a
   second plugin consumer?
6. When does observation gain a durable delivery obligation rather than its
   first explicitly non-restart-guaranteed process-local attempt?
7. Which test-owned selection facts prove enough lineage without becoming the
   final production vocabulary?
8. When a Memory plugin derives a new proposition, when does it become shared
   branespace truth rather than replaceable private strategy state?

## 17. Governance Recommendation

Keep ADR-120 Proposed during this design and proof review. Do not incrementally
patch its 1,489-line companion into a recall protocol.

After the two-lane proof, reassess ADR-120 independently. Reject it if no
separate publication/materialization pressure remains. If visible shared
Memory publication still passes the admission gate, evaluate a narrower
publication boundary without making it a prerequisite for recall.

Only then apply the ADR admission gate to the smallest durable choice forced by
the evidence. Allocate no ADR-121 merely to record that this exploration exists.
