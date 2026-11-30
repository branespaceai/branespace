# ADR-147: Durable Conversation Agentic Tool Loop Boundary

Date: 2026-08-27

## Status

Accepted

Amended in place on 2026-11-30 with ADR-117/123/159. The first stable text
and contextual Agent contracts describe the host-issued history descriptor.
Inline history in development declarations carries no upgrade obligation.

Amended by ADR-170 on 2026-09-25 for a locally paired remote channel route and
host-owned, route-bound single-use approval presenter. Existing grants remain
conjunctive; remote access and outbound disclosure require separate local
authorization. Local CLI and Web authority are not inherited or impersonated.

Coordinated with ADR-138’s owner-approved 2026-09-24 text-selection amendment:
current conversation context includes submitted text from failed/cancelled turns
under selection v2 and fresh exact context authority. Historical scopes/events
retain their meaning; unfinished outputs and uncertain-effect recovery are unchanged.

Amended by ADR-159's owner-approved 2026-09-22 model-round policy amendment only
for its function-tool execution profiles: a prepared/current `agent.run` policy
replaces their fixed 33-round ceiling, with initial and historical value 33.
The exact captured snapshot belongs to canonical `Job.created` metadata. Plugin
stopping preferences, accepted-turn schemas and published packages are unchanged.

Amended in place on 2026-09-22 with owner approval, coordinated with ADR-123/159:
computer allowance and delegation lifetime no longer have fixed host-owned upper
ceilings of 16/3600. New captured values are positive exact representable integers
subject to current capability policy. Historical accepted v1 remains fixed at
16/1800; old accepted values, lifecycle meanings and plugin packages stay exact.

Amended in place on 2026-09-21 with owner approval, coordinated with ADR-123/159:
the old app-wide request-default template is retired. Numeric computer limits
are explicitly requested within current capability-policy ceilings; construction
selection is separate. Accepted-event v1/v2/v3 meanings and digests remain exact.
An accepted value is immutable intent, not an exemption from current computer
admission policy; tightening may reject future admissions without rewriting it.

Amended in place on 2026-09-13: explicit Send may capture local request defaults
for the existing finite computer allowance and delegation lifetime. The accepted
turn retains those values; subsequent settings changes cannot rewrite queued or
active intent. The 2026-09-21 amendment below adds current policy admission checks.
That earlier amendment added no authority or response-construction path.

Amended in place on 2026-09-20 on the owner's instruction: ordinary text-v4 and
contextual-v5 conversation responses may select ADR-124 construction independently
of function-tool support. Selection is captured before acceptance; a separate
one-use signed Web review binds the exact prepared Run, operators and destination
before source dispatch. Published execution packages and existing consent are
unchanged. The ADR-123 companion fixes the additive accepted event and host roles.

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Accepted on 2026-08-27 after manual product testing showed that standard
onboarding could make Memory, a computer resource, and a sequential Agentic
Engine preset ready while ordinary conversation turns still bypassed that
preset. A request to inspect an image, create a PDF, and print it consequently
fell back to one-Move artifact authoring and refused the available computer.

Amended in place on 2026-08-27 after the first real Web Shell rehearsal proved
that a sequential provider and its companion one-Move conversation provider
may have distinct provider ids. A sequential turn now seals both identities:
the sequential provider owns execution, while the companion provider identity
owns revalidation of the already-existing exact conversation-context grant.

Amended in place on 2026-08-27 after the authorized image rehearsal proved that
the original sequential profile's exact `model.infer.v1` callback could copy an
accepted artifact into the operation workspace but could not transmit that
artifact to the bound model. The generic text-only profile remains unchanged.
The additive contextual capability later incorporated into the exact
conversation-specific profile binds `model.infer.contextual.v1` and includes
only that turn's sealed artifact inputs. This corrects the missing model-egress
leg without widening the generic profile or any existing grant.

Amended in place on 2026-08-28 after an overnight Web Shell session accepted
new durable turns after its eight-hour presenter custody had expired. A Web
sequential turn now seals the exact presenter-session selector supplied by the
trusted Shell. Core verifies that exact session and sufficient preparation
runway before accepting the turn, and the worker later resolves only that
session or its authenticated rotation successor. Missing, expired, ambiguous,
or substituted presenter custody rejects before durable acceptance; singleton
or most-recent-session inference is forbidden.

Amended in place on 2026-08-28 after a conversational acknowledgement repeated
already completed artifact work. Core had appended its imperative operation-
workspace protocol to `request.goal`, making host custody text part of both the
model's apparent user objective and ADR-123's exact original Memory input. The
current submitted user blocks are now the complete and sole operative goal.
Core carries the workspace as separate closed host metadata, and the Engine
must treat prior conversation, Memory, accepted artifacts, workspace custody,
available tools, and tool results only as context, evidence, capability, or
constraint unless the current turn requests corresponding work.

Amended in place on 2026-08-28 after package-conformance review proved that the
released generic sequential profile and its closed request schema correctly
reject non-empty conversation metadata. Ordinary durable conversations now use
the two additive exact profiles
`agent.run.sequential.conversation_trusted_host.v1` and
`agent.run.sequential.conversation_contextual_trusted_host.v1`, with the exact
request schemas `agent.run.request.sequential_conversation.v1` and
`agent.run.request.sequential_conversation_contextual.v1`. The generic
sequential contracts, profiles, schemas, and digests remain unchanged.

Amended in place on 2026-08-29 after Agentic Engine 0.3.14 retired live
registration of the two one-Move `conversation_artifacts` profiles. Companion
conversation-authority revalidation now selects the surviving one-Move
`conversation_history` model-only or contextual profile from the accepted
attachment shape. The actual conversation-specific sequential execution
profiles above are unchanged. Retired identities remain readable as historical
durable facts but cannot be newly registered or bound.

Amended by ADR-148 on 2026-08-29 so compatible ordinary conversations select
new additive v2 profiles with exact `image.generate.v1` and `web.search.v1`
roles. The v1 conversation profiles, generic sequential profiles, computer
callback, current-turn goal rule, and workspace semantics retain their exact
meaning; neither native tool is smuggled through model inference or computer
execution.

ADR-148's 2026-08-30 immutable-package correction restores this ADR's two v1
conversation packages to their first-published exact bytes and digests. Those
v1 packages and the v2/v3 tool-capable packages retain their exact historical
bytes but leave live registration. Compatible new managed-standard
conversations select the text-v4/contextual-v5 pair, exact
`image.generate.v2`, and unchanged `web.search.v1` roles. Historical recognition is read-only and
cannot register or bind a provider, prepare or dispatch a Run, or confer
authority. The current-turn goal, workspace, computer, and settlement rules
are unchanged.

Amended in place on 2026-08-30 after a successful image-generation turn made
its 1,725,839-byte PNG part of later conversation context and the next turn
could not fit the base64 copy inside ADR-123's immutable 1,048,576-byte Agent
request bound. Exact historical coordinates
`agent.run.sequential.conversation_contextual_tools_trusted_host.v4`,
`agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v4`,
and `agent.run.request.sequential_conversation_contextual.v2` remain immutable.
Current contextual turns use additive profile v5 and
request-schema v3: the bounded Agent request carries the accepted artifact
identities but no artifact bytes, while Core keeps the exact accepted artifact
blocks in private challenge-affine custody and supplies them to every
`model.infer.contextual.v1` callback for that Run. Text-only profile v4 and
request-schema v2 are unchanged. Managed-standard preset family v4 maps only
to that current text-v4/contextual-v5 pair.

Amends: ADR-123, ADR-125, ADR-134, ADR-135, ADR-138, ADR-144, ADR-145, ADR-146

Builds on ADR-042, ADR-065, ADR-088, ADR-095, ADR-103, ADR-105, ADR-116,
ADR-121, ADR-122, ADR-132, ADR-136, and ADR-137.

Amended by ADR-159 on 2026-09-06: only the additive function-tool conversation profiles expose finite host-mediated proposals and resilient known-settlement evidence; the current-turn goal rule, exact retained roles and old execution packages remain unchanged.
Its 2026-09-14 no-additional-effect initiation amendment applies this ADR's existing ordinary rule only to its original undelegated, unconstructed already accepted Shell turns with per-operation computer/tool approval; direct initial endpoints and independent consent remain unchanged.

## Context

ADR-123 already assigns arbitrary goal interpretation, task decomposition,
planning, action selection, semantic verification, and replanning to the exact
bound Agentic Engine plugin. It provides typed model, Memory, and computer
callbacks and exact per-operation computer approval. ADR-146 now makes the
standard participants and a complete sequential preset ready during ordinary
onboarding.

Those decisions do not connect the durable conversation worker to that tool
loop. ADR-134 sessions still select one-Move history or artifact-authoring
profiles. ADR-144 can create bounded provider-authored bytes, but it cannot
execute a general local tool or materialize files produced by one. The Web
Shell also lacks a durable-session presenter for an exact operation pending
inside a background turn. Teaching an artifact prompt about printing merely
special-cases one request while leaving the ownership defect intact.

The architecture admission gate is met. The change crosses durable turn
selection, computer authority, browser reattachment, operation workspace
custody, artifact publication, crash semantics, and plugin/Core ownership.
Ordinary Web Shell and local CLI conversations are concrete consumers. A
persistent broad grant, an exact runtime approval, one-Move file authorship,
and a general tool loop have materially different authority and recovery
semantics.

## Decision

### Standard Conversations Use The Ready Sequential Preset

ADR-147's first-published conversation allocation remains frozen:

| Accepted artifacts | Contract and execution profile | Semantic profile | Request schema |
| --- | --- | --- | --- |
| none | `agent.run.sequential.conversation_trusted_host.v1` | `agent.run.semantics.sequential.conversation_trusted_host.v1` | `agent.run.request.sequential_conversation.v1` |
| one or more | `agent.run.sequential.conversation_contextual_trusted_host.v1` | `agent.run.semantics.sequential.conversation_contextual_trusted_host.v1` | `agent.run.request.sequential_conversation_contextual.v1` |

Their first-published semantic/request/response/package digests are normative
and reproduced in ADR-123's exact companion. In particular, v1 prior-message
text is non-empty and unpadded; the v1 identity is never widened to accept
leading or trailing whitespace or a whitespace-only completed message. Both
conversation-v1 packages are historical-only: they remain valid for exact
durable readback but are absent from live source registration and cannot be
newly provided, bound, prepared, dispatched, or selected by a conversation.

When the managed standard preset family v4 is current and every bound provider
is runtime-ready, a newly accepted ordinary durable conversation selects one
current profile from the accepted attachment shape:

| Accepted artifacts | Contract and execution profile | Semantic profile | Request schema |
| --- | --- | --- | --- |
| none | `agent.run.sequential.conversation_tools_trusted_host.v4` | `agent.run.semantics.sequential.conversation_tools_trusted_host.v4` | `agent.run.request.sequential_conversation.v2` |
| one or more | `agent.run.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.semantics.sequential.conversation_contextual_tools_trusted_host.v5` | `agent.run.request.sequential_conversation_contextual.v3` |

The two current request schemas carry `branespace.conversation_context.v2`
with the selected message count and coverage digest. Core keeps message
content, including significant whitespace, in its authorized source selection.
The contextual request carries no `attachments` field or artifact bytes.
Accepted artifact identities remain sealed in turn metadata. The exact
validated artifact blocks remain solely in Core's private transient
custody. Conversation v1, tool-capable v2/v3, contextual v4, and preset
families v2/v3 are immutable
historical coordinates: no live source registration, new preset, default,
turn, provider compatibility claim, or preparation may select them.

The existing generic `agent.run.sequential.trusted_host.v1` and
`agent.run.sequential.contextual_trusted_host.v1` contracts, execution
profiles, semantic profiles, request schemas, and digests retain their exact
meaning and remain available only to callers that explicitly select those
generic contracts. Conversation context never widens either generic identity.

The current text-v4 and contextual-v5 conversation profiles use the same sealed
preset coordinates and the same generic Engine-owned strategy. The contextual
conversation profile is a distinct contract and authority identity, not a
widening of the text-only conversation profile. Its bound model role requires
the existing exact `model.infer.contextual.v1` contract. Core includes the
accepted artifacts from its private challenge-affine custody in every bound
model callback for that Run; the Engine still selects callback order and
model-input text layout and cannot add, remove, replace, or route artifact
bytes. The fixed-size Agent request and displayed plan contain no base64 copy.
A text-only conversation turn never binds or invokes the contextual model
contract.

The accepted turn seals the exact preset revision and resolved agent, model,
Memory, and computer selections. A later default change or plugin-generation
change cannot alter queued work. If the standard preset is absent, stale, or
incompatible with the turn's exact text-only or contextual profile, Core
returns a typed readiness failure; it does not silently fall back to a
one-Move profile. Existing explicitly selected compatibility profiles retain
their exact behavior.

An explicitly captured request uses positive exact representable integers for
computer allowance and delegation lifetime, bounded by current capability policy.
Its accepted-event variant seals both values, and preparation and presenter runway
use that same snapshot. The 2026-09-22 amendment removes the prior 16/3600 ceilings;
it does not change a sealed value, extend authority or widen a plugin package.
Historical omitted requests, their digests and accepted events retain their exact
shape and fixed 16-operation/1800-second behavior. A new omitted sequential
request captures current numeric policy into accepted-event v2 only after
idempotency lookup, so replay retains its original accepted snapshot. Omission
never inherits saved response construction. This historical interpretation
never bypasses ADR-123's current computer-policy ceilings. A tighter policy rejects
an excessive retained envelope before future computer admission; it does not
mutate the accepted fact, grant, deadline or already admitted effect. Missing or
malformed new canonical evidence fails closed; mutable settings never supply a
replacement. New Shell requests capture the displayed policy envelope explicitly;
the underlying request field name does not establish a plugin-default setting.
ADR-159's function-tool turns separately capture their displayed model-round
policy snapshot in canonical `Job.created` metadata, unchanged from preparation.
This does not add fields to accepted-event v1/v2/v3 or reinterpret old request
digests. Subsequent model admission applies both captured and current ceilings;
historical absent capture remains 33 and new missing capture fails closed.
Response construction is a surrounding host operation, independent of function
tools. An explicitly selected ordered stack, including an empty stack, is sealed
in additive accepted-event v3; omission and null retain the existing v1/v2 forms.
After Run preparation and before source dispatch, a separate one-use signed Web
review binds the exact Run-plan commitment, turn, destination and ordinary
conversation construction display. Send authorizes ordinary execution; neither
Send nor saved settings substitutes for this operator-reveal review.

The source admits only fresh successful sequential output after terminal and
Memory readback. Selected construction suppresses provider activity and raw
previews. The mandatory host gate and exact sink alone may publish one canonical
conversation output with content-free provenance. Failure withholds output while
preserving Run truth; cancellation, uncertainty or custody loss grants no fallback,
replay or reconstruction after restart. Basic Inference and private model callbacks
are unchanged. The ADR-123 companion fixes the bounded request/event and host-role
forms; ADR-125's public-text operators and all execution packages remain exact.

For a Web-submitted sequential turn, the accepted turn also seals the exact
non-secret presenter-session selector supplied by the trusted top-level Shell.
The selector is not command authority and cannot approve an operation. Before
durable acceptance, Core requires that exact presenter session, or its
authenticated reattachment successor, to be live in the current host
generation with enough remaining lifetime for initial challenge and delegation
preparation. The worker repeats that check before preparing the Run and never
selects a presenter by singleton count, recency, bearer possession, Origin, or
session search. A stale selector fails closed without creating a turn; expiry
after acceptance remains a typed known failure and never causes redispatch.

The accepted turn separately seals the exact companion one-Move Agent provider
id and plugin id selected by the conversation profile. That identity exists
only to rederive and revalidate ADR-145's exact leaf-model and
conversation-context grant. It cannot execute the sequential turn, and the
sequential provider identity cannot be substituted into the one-Move grant.
Both providers must remain owned by the same exact Agent plugin and bind the
same exact model provider, plugin, and model at acceptance.

For every new live turn, companion revalidation selects exactly
`agent.run.single_move.conversation_history.model_only.v1` when the accepted
turn has no artifacts and
`agent.run.single_move.conversation_history.contextual.v1` when it has one or
more. The retired `conversation_artifacts` pair remains valid only when reading
historical durable turns and context-selection events; no current provider may
declare it and no new turn or companion binding may select it.

Before the sequential request leaves Core, Core selects the same bounded,
role-labelled completed conversation text governed by ADR-138 and revalidates
the existing ADR-145 conversation-context and leaf-model grant in the same
transaction. The Engine receives that selected prior context separately from
the current user goal through the exact closed metadata admitted only by the
selected conversation request schema. The enclosing ADR-123 sequential prepare
validator admits exactly the turn binding, bounded role-labelled context
object, and one `branespace.operation_workspace.v1` host-custody object. The
workspace object contains exactly its schema version, working/input/output
directory paths, bounded ordered input filenames, and the fixed output count,
per-file, and aggregate byte limits. It is host protocol, not user content or a
request to read, modify, copy, or publish any file. `request.goal` contains
exactly the submitted current-turn user text blocks and no workspace prose,
history, Memory, artifact description, or host instruction. The generic
`agent.run.request.v1` and generic contextual request schema retain empty
metadata and reject the conversation envelope. No profile receives an
unbounded transcript, deleted or archived content, or unselected artifact
bytes. If the persistent exact context grant is absent, revoked, stale, or
mismatched, the turn fails closed before Engine or model custody rather than
silently dropping the prior conversation.

The Agentic Engine plugin remains the sole owner of goal interpretation,
planning, task and subtask decomposition, private model instructions, private
action grammar, tool choice, verification, and replanning. Core never adds
request-specific instructions, detects printing or document tasks, parses the
engine's action vocabulary, or contains a catalog of user intents.

Every Engine-selected action, effect, and user-facing output must be causally
necessary to satisfy the current submitted turn. Prior completed work and the
mere availability of Memory, artifacts, a workspace, or a computer never imply
continuation, retry, repetition, mutation, copying, or republication. An
explicit current-turn request may use those materials to continue or revise
work; an acknowledgement or unrelated turn may terminate without a computer
Move or artifact output. Core does not classify acknowledgements or other
intent categories to enforce this rule.

### Capability Readiness Is Not Effect Authority

Onboarding installs, activates, mounts, configures, and selects the standard
Agentic foundation. It grants no model egress or computer effect. A saved
preset is capability configuration, not authority.

For a Core-owned durable conversation turn, the host may consume ADR-123's
outer Run challenge without a separate user prompt only when every computer
predicate in the sealed plan is `per_operation`. That consumption grants only
the ability to propose a later exact operation. It grants no executable,
argument, working-directory, filesystem, network, package-installation, or
physical-effect authority. ADR-159 applies the same rule to its original
function-tool variant only under its closed per-operation restrictions; finite
request-set and constructed variants retain explicit initial approval.

Every actual computer operation therefore pauses before intent and effect and
requires one fresh, exact, one-use decision. The trusted presenter displays at
least:

```text
exact executable
exact ordered arguments
exact working directory
bound resource
risk and external/physical-effect warning
```

Approval authorizes only that committed operation under the already finite Run
allowance and expiry. Denial returns a typed denial to the still-live engine so
it may replan or stop. There is no default approval, wildcard executable
grant, hidden retry, or onboarding-level **do whatever** permission. A future
persistent delegation policy requires a separate decision with explicit scope,
risk, revocation, expiry, and audit semantics.

The Web Shell uses its current trusted presenter session to sign the exact
pending operation. A local CLI asks the equivalent exact question on its
controlling terminal. Neither surface may manufacture, broaden, or infer the
operation.

### Durable Turn, Refreshable Presentation

The Core session worker owns the turn independently of any browser. A pending
operation is indexed by exact session, turn, Run, operation, commitment,
fingerprint, nonce, expiry, and host generation. Its durable approval record
remains content-free under ADR-123; the exact operation packet remains bounded
process-local custody and is disclosed only to a fresh trusted presenter.

Browser refresh, navigation, or closure does not cancel the turn or deny the
operation. A newly authenticated Shell session may reattach to the same
pending operation, inspect it, and submit one exact decision. Retiring the old
Shell presenter material invalidates only that presenter's proof, not the
server-owned turn.

Core restart cannot reconstruct a pending exact operation packet or resume the
non-resumable ADR-123 worker. Recovery marks the turn failed or
`outcome_unknown` according to durable effect evidence, invalidates stale
approval, and never replays or automatically retries a possibly dispatched
operation.

### Operation-Local Workspace And Artifact Publication

Each sequential conversation turn receives one Core-owned, operation-local
workspace with closed directories:

```text
inputs/   exact copies of accepted artifact inputs
work/     private intermediate files
outputs/  proposed user-facing result files
```

The host communicates only this generic directory contract and its bounds to
the engine through the closed operation-workspace metadata object, never by
appending an instruction to the user goal. It does not tell the engine which
program, language, package,
document format, or command to use. Computer operations still pass through
ADR-122 and ADR-123; the workspace path itself is not computer authority.

Input artifacts retain their accepted exact identities and hashes. Output
collection accepts only bounded regular files directly beneath `outputs/`,
rejects symlinks, special files, traversal, duplicate names, and any per-file,
count, or aggregate overflow, and reads bytes only after successful Run
settlement. Media type is host-derived from bounded metadata and may fall back
to `application/octet-stream`; it is not a safety claim.

Core publishes the complete validated output set through ADR-144's existing
content-addressed artifact graph and turn relation in the same terminal turn
transaction as the generated message and exact Run provenance. Publication is
all-or-none. The Agentic Engine receives no object-store, database, event,
relation, or durable-artifact authority, and provider-returned paths are never
durable truth.

Workspace output publication is a second admitted source of ADR-144 artifact
drafts beside the unchanged pure one-Move provider result. Both converge only
at Core's bounded publication service. Generated artifacts then follow
ADR-145's default next-turn context and exact **Don't use** exclusion rules.

The durable context-selection event identifies the admitted prior messages.
Core retains the ordered sources and their roles. The Engine receives the
descriptor and positions host-issued handles for authorized disclosure.
Memory recall supplements the selected conversation sources.

### Failure And Observation

A denied operation, exhausted allowance, unavailable resource, malformed
action, tool failure, model failure, or output-validation failure remains an
ordinary typed observation available to the engine while the Run is live. The
engine may replan within its own policy and the sealed finite host allowance.
Core does not claim that installing a package, writing a file, sending network
traffic, or printing can be rolled back.

The exact command intent and lifecycle remain durable through ADR-122/ADR-123.
Raw command output, private model reasoning, workspace contents, and approval
secrets do not enter generic events or logs. Sanitized activity may reach
ADR-137's transient stream. A terminal response must not claim that an effect
succeeded unless the corresponding typed computer result is known-valid.

## Alternatives Considered

### Add More Task-Specific Prompt Instructions

Rejected because user goals are open-ended and task semantics belong to the
Agentic Engine. Printer, PDF, browser, shell, Python, and package-manager cases
must not become Core or profile branches.

### Grant Broad Computer Authority During Onboarding

Rejected because immediate capability does not require ambient effect
authority. It would hide exact commands, collapse risk distinctions, and make
model-generated physical or network effects surprising.

### Require An Outer Approval For Every Conversation

Rejected because a plan containing only per-operation predicates performs no
computer effect before the exact operation decision. Repeating a broad
ceremony on ordinary text-only turns adds friction without disclosing the
actual action.

### Keep Tool Runs Outside Durable Conversations

Rejected because users reasonably expect one conversation to reason, use
tools, survive browser refresh, and retain its artifacts. A separate expert
Run surface exposes internal topology and loses ordinary context continuity.

## Consequences

A correctly onboarded user can submit an open-ended goal in the normal
conversation surface. The selected engine may use Memory, iterate with its
model, propose exact local operations, receive human decisions, replan, and
publish resulting files without task-specific Core logic.

The implementation must add a session-owned sequential binding, refreshable
operation presenter, bounded workspace custodian, and focused Shell approval
projection. The security cost is deliberate: normal conversations can propose
powerful same-user actions. Each actual action remains visible, exact,
finite, one-use, and independently approved; Branespace still makes no
sandboxing or rollback claim. The steward must publish the two additive exact
conversation contract packages and independently reproduced digests, and a
provider must claim those exact packages in a new immutable plugin release;
neither step may mutate or reinterpret an existing generic package.
