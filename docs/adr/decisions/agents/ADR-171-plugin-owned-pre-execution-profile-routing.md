# ADR-171: Plugin-Owned Pre-Execution Profile Routing

Date: 2026-10-01

## Status

Accepted

Accepted on 2026-10-01 after the owner approved independently replaceable routing plugins that select an
existing executable Profile before submission, with optional classifier inference and without changing the
Agentic Engine. Implementation and release qualification remain separate evidence.

Owner-approved in-place amendment on 2026-10-25 replaces the fixed classifier history window with
independently selected, model-aware context preparation. The dated decision below coordinates ADR-095/097/137
without changing destination execution authority or the one-classifier-attempt rule.

Owner-approved in-place amendment on 2026-10-01 extends the prompt-only classifier callback with an optional
output-token limit. An omitted limit now defers to the model-provider plugin instead of imposing a fixed Core
cap; different classifier models need different generation budgets. Exact model binding, authority, result
bounds and the single-attempt rule remain unchanged.

Clarified on 2026-10-02 with ADR-159: a local trusted-Shell routing submission composes the existing
selected-tool catalog preflight before ordinary Agent submission. This reuses existing catalog authority, not
routing authority.

Clarified on 2026-11-09: exact queued-parent custody and same-owner acknowledgement observation, without replay.

Owner-approved in-place amendment on 2026-10-15 admits one-time initial classifier settings during trusted
setup, with plugin-authored defaults before the saved Basic Inference default. It does not grant model or
routing authority.

Owner-approved in-place amendment on 2026-10-15 admits current workspace-v5 Agent destinations through their
existing ordinary sequential conversation path. ADR-134/135 retain presenter, Run-limit and execution custody;
ADR-159's function-tool path and explicit upgrade boundary remain unchanged.

Amends: ADR-034, ADR-064, ADR-095, ADR-097, ADR-127, ADR-134, ADR-135, ADR-137

Builds on ADR-004, ADR-079, ADR-115, ADR-116, ADR-117, ADR-118, ADR-123,
ADR-136, ADR-138, ADR-139, and ADR-159.

Amended by ADR-172 on 2026-10-04 for plugin-owned calendar calculation, canonical scheduled occurrence
admission and its explicit, finite deferred local presentation authority. Only ADR-172's named scheduling
boundary changes; ordinary execution, browser authority and per-effect permissions remain exact.

Amended by ADR-175 on 2026-10-18: personal recovery retains historical routing receipts without adopting their
reservations, mutation or handoff authority.

## Context

A user may want a simple request handled by Basic Inference and a task requiring tools handled by an Agent.
Selecting a fixed execution Profile for every turn cannot express that policy. The owner requires routing
strategies and editable guidance to remain plugin-owned, with multiple implementations installed independently
and no concrete model-provider dependency in Core.

An inference facade that secretly starts an Agent would collapse model egress and Agent effect authority.
ADR-115's composite provider permits only one preselected downstream inference with the same model identity.
ADR-123 binds the actual engine and its participants before Job creation. Neither contract admits a classifier
followed by arbitrary provider or engine substitution.

## Admission Gate

- **Concrete pressure:** the owner requires a selectable router for real Basic
  Inference and Agent conversations while leaving the working engine unchanged.
- **Durability:** routing adds a public contract, separate disclosure authority,
  revisioned configuration, and an idempotent durable decision before execution.
- **Alternatives:** explicit manual selection, hidden composite inference, and
  an explicit pre-execution decision have different ownership and failure modes.
- **Novelty:** a decision spanning both existing execution families belongs to
  neither model transformation nor an Agent harness. Reinterpreting either
  existing profile as a router would conceal its new authority and lifecycle.
- **Stability:** the boundary is independent of a router algorithm, model,
  provider, endpoint, prompt, engine, or release sequence.
- **Ownership:** Core owns eligible bindings, grants, reservations and canonical
  decisions; plugins own routing interpretation and classifier framing. The
  exact amended profile and session rules are named in Status.

## Decision

### A distinct routing capability

The high-risk capability `profile.route`, package `profile.route.v1`, is stewarded by the existing inert
`ai.branespace.core.tools` manifest. A routing provider proposes one alias from a host-sealed finite candidate
set, or reports valid uncertainty. It returns neither an inference answer nor an Agent result. Registration,
activation and compatibility claims grant no authority. The exact schema identities are
`profile.route.request.v1` and `profile.route.response.v1`, with `profile.route.semantics.v1`.

Only the dedicated host-owned routing path admits this capability. It checks the exact scoped disclosure
grant, the original host conversation principal, the selected active registered provider and contract risk,
command policy and current trusted conversation-surface and prepared custody. The original caller is the Core
conversation owner identified by `ai.branespace.core.conversations`; its inert stewardship manifest is not a
runtime participant. It does not synthesize an activation or an unscoped grant, or require ordinary
conversations to declare a mandatory routing-provider dependency. Conversations remain available with no
routing plugin installed. Generic CLI, HTTP and plugin invocation and generic payload tracing reject
`profile.route` before provider work; the dedicated owner retains only the routing metadata defined below.

Each routing implementation is an ordinary independently installed plugin. Plugins own algorithms, prompts and
declared settings. Core never identifies a router by a concrete plugin id or interprets its model-family
names, confidence thresholds or prompt meaning. There is no general routing framework, provider registry in
plugin custody, generic capability invoker, or private cross-plugin call. A model-only inference facade and
nested Agent execution remain outside this decision; ADR-115 and all existing execution contracts stay
unchanged.

### Independently revisioned routing Profiles

A new event-first `profile.routing.preset.v1` family is selectable in the same conversation Profile control as
Basic Inference and Agent. It is configuration, not an executable Agent profile or a grant. It uses ordinary
create, complete replace, delete, exact-revision and currentness discipline. Profiles are not an array in
global plugin settings, and saving one does not revise unrelated Profiles.

Each Profile captures:

- its display name and exact routing provider/plugin identity;
- the activated router manifest/runtime identity and selected settings revision;
- one through 32 ordered candidates, each with a unique alias, user-authored
  description, and exact executable Profile family, id and revision; and
- an optional explicit fallback alias belonging to that same candidate set.

Candidates are existing model-only Profiles, current function-tool Agent Profiles, or current workspace-v5
Agent Profiles (`agent.run.composition_preset.sequential_trusted_host.v5`). They are complete saved
selections, not isolated engine or model ids. Earlier sequential families and routing Profiles are not
candidates. There is no recursive routing, provider discovery, current-default substitution, or automatic
target revision upgrade. Missing, deleted, changed, unavailable or incompatible targets cannot be silently
replaced.

Workspace-v5 destinations use ordinary sequential conversation submission with their exact saved execution
profile, native tools, computer and Memory choices, original trusted presenter and captured Run limits.
Eligibility does not migrate Profiles, insert candidates or grant permissions. Function-tool destinations
alone use their existing selected-tool catalog preflight. Native effects retain their ordinary authority and
result custody. Existing review and explicit fallback rules apply equally to all three admitted families.

The router's declared module settings may contain zero or one `model.infer` model selector. That selector
designates the optional classifier. More than one is ambiguous and rejected; Core never guesses among model
settings. The exact provider/model is captured and independently authorized. Other settings remain
plugin-owned configuration. Configuration changes invalidate old prepared custody; a fresh save/review
captures the current revision.

The conversation control retains the selected routing Profile after a decision. The resolved executable
Profile is separately shown as execution provenance. Routing does not overwrite the user's selection or change
a running Job/Run.

### Initial classifier settings

Trusted installation/activation and model-onboarding setup may initialize an activated router with exactly one
required `model.infer` selector and no stored settings. Bounded startup reconciliation may finish that setup
once its runtime is ready. Recognition uses the routing contract, never concrete plugin or model identities.
Optional, deterministic and ambiguous classifiers are not selected.

Saved user settings take precedence over plugin-authored schema defaults, which take precedence over the exact
active Basic Inference global default. An authored classifier choice that is invalid, incomplete or
unavailable requires explicit configuration; it is never replaced by the instance default. Other required
settings must be satisfied by declared defaults. With no usable choice, routing remains unavailable and
ordinary module settings expose what needs choosing.

The host validates the complete settings document, exact model options and structured-inference contract
before using the ordinary event-first settings command with an expected absent revision. The selected source
default, activated schema and runtime must still be current at the serialized write boundary. Any saved
settings, including an intentionally empty document, win over setup. Unknown writes are read back, never
blindly retried. Setup invokes no inference and grants no permissions. Schema declarations remain inert; this
trusted setup policy owns the write authority, not discovery or the manifest itself.

Discovery, listings, Profile inspection and message dispatch do not initialize settings. Later default changes
do not rewrite saved settings, Profile revisions, candidates, active operations or held prompts. There is no
runtime substitution. Activation success remains distinct from incomplete classifier configuration.

### Closed portable request and result

Every request has exactly these fields; every object is closed:

| Field | Meaning and bound |
| --- | --- |
| `schema_version` | Integer `1`. |
| `task_text` | Current submitted text, at most 262,144 UTF-8 bytes. |
| `history_handle` | Opaque invocation-scoped handle for canonical conversation history. |
| `task_handle` | Distinct opaque handle for the protected current task, candidates and attachment metadata. |
| `candidates` | One through 32 objects: `alias`, `label`, `description`. As clarified with ADR-121 on 2026-11-26, a host label may identify Memory on the exact destination. Ordinary destination grants govern every submission. |
| `attachments` | Zero through eight objects: `media_type`, `size_bytes`. |
| `previous_alias` | Matching previous exact candidate alias, or the empty string. |

Task text may be empty only when at least one attachment is selected. This portable allowance does not widen
the current conversation or destination input contracts; ordinary conversation submission still requires
nonempty text. Aliases are unique nonempty unpadded strings of at most 64 UTF-8 bytes; labels are nonempty,
unpadded and at most 128 bytes; descriptions are at most 4,096 bytes. Strings contain Unicode scalar values.
Attachment media types and sizes inherit the existing contextual-input bounds, including the 16 MiB aggregate
limit. No attachment name, path, content, credential, Memory recall, raw tool transcript or executable target
configuration crosses this routing request boundary. Context is selected from canonical session text, not
reconstructed by the Shell or read by the routing plugin. Oversized task ingress rejects explicitly;
historical context follows the selected model-aware strategy below. Previous selection metadata is context,
not permission or a rule to force the same destination.

Every result has exactly `schema_version`, `outcome`, and `target_alias`:

- `schema_version=1`, `outcome=selected`: `target_alias` must exactly match one
  candidate from this request;
- `schema_version=1`, `outcome=uncertain`: `target_alias` must be empty.

Unknown fields, invalid strings, invented aliases, mixed results and malformed payloads are rejected. Freeform
reasoning is not a decision fact. The host validates structure and membership, not semantic quality or
suitability.

### One optional host-mediated classifier

A live routing context exposes `plugin_settings={"settings": captured_snapshot}`, an immutable settings view,
`classifier_available`, and the optional `invoke_bound_classifier(instructions, /, *, layout=(history_handle,
task_handle), max_output_tokens=None)` operation for classification. The plugin authors framing from admitted
input and its settings. Instructions are nonempty Unicode text, not whitespace-only. Core preserves the exact
protected handles and measures the complete native request. Framing is ordinary text input to the exact
`model.infer.structured.v1` contract; this does not claim native system-message priority or widen that model
package.

An omitted `max_output_tokens` or explicit `None` uses the compactor's exposed output reserve and current
model facts. An explicit limit must be a positive non-Boolean integer and remains covered by the complete
native budget. Core introduces no replacement token default or retry on truncation. The fixed routing-result
schema and `max_result_bytes=2,048` bound remain independent of the generation limit. An invalid limit poisons
the single callback attempt before model egress.

The host supplies the configured model, fixed routing-result schema, exact current authority and ordinary
inference provenance. The callback accepts no model/provider override, result schema, connection, registry or
capability name. Its validated value has the same selected/uncertain result shape and candidate membership
rules as above. At most one classifier attempt is admitted. Zero attempts permits a deterministic routing
implementation. A second attempt, malformed callback, authority failure, provider failure or uncertain
classifier effect poisons the operation even if plugin code catches it. The context and all callbacks are
revoked at handler completion and cannot be retained.

### Separate authority and explicit uncertainty

Routing review identifies the routing Profile revision, router release and settings, exact candidate
revisions, fallback and input-disclosure class. It separately identifies the optional classifier
provider/model/egress recipient. The dedicated routing grant authorizes only this selection and disclosure.
Its subject is the original caller, `ai.branespace.core.conversations` for ordinary session submission; the
routing plugin cannot grant itself access. Ordinary exact classifier model authority is independently required
for the routing plugin. Destination model, history, attachment, Memory, computer, tool and operation approvals
remain independently current and conjunctive. No grant is inferred, copied or widened from a selected
destination Profile.

Recent text can be private. It reaches the local routing plugin and, only if enabled and authorized, the exact
classifier. Artifact bytes and arbitrary history remain excluded. Neither selection nor a classifier result
authorizes model egress or effects at the selected destination. Before ordinary submission, Core revalidates
the chosen exact Profile, input compatibility and its existing authority requirements.

For a local trusted-Shell submission selecting an Agent, that preparation includes ADR-159's existing
catalog-readiness preflight for only the selected Profile's saved tools. Core retains the original presenter
and local command origin, requires already active exact catalog grants, and performs at most one discovery per
distinct selected source/connection. It checks saved lineage, Profile and presenter currentness, cancellation
and the original routing deadline before and after refresh. Refresh does not extend that deadline, replace a
Profile revision or add tools. Already admitted catalog or credential work retains its own owner and bounds;
stopping routing does not prove its cancellation. Known preflight refusal before ordinary submission is
distinct from uncertain catalog work and from uncertain turn acceptance. Neither uncertainty permits automatic
replay or another destination.

Only a valid `uncertain` result may resolve to the explicit configured fallback. Without that configured
alias, the request remains unresolved for explicit user choice. The fallback undergoes the same currentness,
compatibility and authority checks as any selected candidate. Core does not infer a "most capable" target.
Invalid output, denied authority, unavailable dependencies, provider failure, timeout, cancellation and
unknown outcome never trigger fallback or rerouting. Once destination submission starts, its failure cannot
select another target.

### Durable decision before ordinary submission

Core reserves one routing attempt against the conversation, caller's submission idempotency key, exact routing
configuration and input fingerprint before any router or classifier dispatch. The reservation shares the
conversation's nonterminal admission fence. Concurrent ordinary or routed submissions cannot both claim the
same idle conversation. Reusing a key with changed input or configuration rejects rather than overwriting its
meaning.

Content-free canonical events record reservation, dispatch, terminal selection or failure, and linkage to the
ordinary accepted turn. The selected event fixes the actual target family/id/revision and whether valid
uncertainty used the configured fallback. Classifier invocation provenance is linked when present. These
events and typed relations, with rebuildable indexes, are canonical; there is no second conversation,
transcript, Job or Run owned by the router. Task/context text, classifier prompts, raw responses and reasoning
are not copied into routing audit. Existing canonical conversation content retains its ordinary ownership
after actual acceptance.

The selected decision is committed before target submission. A deterministic target-submission idempotency
identity binds that handoff. Repeating the same request reads the recorded decision/receipt and never
classifies again. If the target already accepted, its exact receipt wins; if acceptance has not happened, the
selected decision may complete that same handoff after fresh currentness checks. It cannot choose a newer
revision or another target.

Queued routing retains the same queued input as its parent. The destination writer verifies the canonical
dispatching input, conversation, exact request-key digest and complete captured routing request. Only that
parent is exempt from the competing-intake fence; unrelated active inputs, routes and scheduled occurrences
still block admission. Queue settlement uses the existing accepted-turn receipt; a key prefix grants no authority.
If the destination's acknowledgement wait expires while its live owner is still preparing acceptance, routing
may observe that exact owner's receipt within the original deadline. It never submits again, changes target,
extends the deadline, or converts missing proof into success.

Missing proof after possible router/classifier dispatch preserves unknown outcome; restart never blindly
replays classification or target execution. Known pre-dispatch rejection is distinct from uncertain dispatch.
Cancellation and archive/deletion fences apply before new admissions. The destination alone creates its
ordinary Job/Run/Move identities and follows its existing failure, approval and recovery rules. This is an
idempotent acceptance handoff, not an Agent resume protocol or new child-agent boundary.

After ADR-175 personal recovery, canonical current history bounds active routing reservations, owner recovery,
mutation and target handoff. Historical receipts remain inspectable in their recorded state; restoring a
backup does not invent a failure or unknown outcome. An old request key reads its historical receipt and
cannot resume it. Fresh requests retain ordinary routing and destination checks.

## Alternatives And Consequences

Manual selection remains available and avoids classifier cost. A hidden inference-to-Agent wrapper is rejected
because it obscures egress and effect authority. A new routing engine is unnecessary for one pre-execution
decision and would change the working engine. Automatic selection from the registry or after failed execution
is rejected because it invents authority and replay.

The selected design adds one small contract and optional inference call, while keeping strategy replaceable
and execution inspectable. Misclassification can still choose an unsuitable authorized target; structural
validation is not a quality guarantee. Routing can avoid expensive Agent work for simple requests but does not
itself repair tool-loop latency or guarantee lower total latency. The first boundary introduces neither
remote-channel routing, nested routers, mid-Run model switching, parallel candidates, speculative execution
nor an automatic fallback after execution begins.

### Independently authorized router context (2026-10-25)

A routing Profile with a classifier selects one compaction provider and either `compact` (default) or `recent`
strategy. Recent mode has an exposed token budget; both modes resolve the exact classifier's model facts,
output reserve and shared fallback policy. Compact mode preserves canonical coverage using independently
authorized summary children. Recent mode deliberately selects the newest eligible canonical text within its
configured token allowance and remaining model capacity, without summary inference. The host records the
omitted prefix explicitly; it never labels omitted context as summarized. Neither mode mutates original
messages or silently switches strategy. The destination prepares its own canonical context. Under the 2026-11-23 image-input amendment, a selected text-only function-tool Profile can receive the original text without the images. The route records the omitted images before dispatch.

Classifier framing is an explicit layout of protected plugin-authored instruction text and host-issued
current-request/history handles. Every required handle occurs exactly once in its admitted position. The host
owns canonical source custody, protected task/candidate/attachment metadata, and omission/coverage evidence;
plugins cannot forge that evidence or embed an unverified replacement transcript. The final complete native
request is measured after rendering. Recent selection uses local exact accounting or a conservative bound
before any remote counter; only its candidate request may be disclosed to that counter. Unmeasurable or
oversized protected input fails explicitly. Physical transport limits may reject but cannot silently choose
history. The old eight-turn/context-byte window is removed, and the old classifier-prompt byte ceiling is not
a context policy.

Summary preparation is lazy. Recent mode has no summary authority requirement, summary callback or
summary-model measurement. A deterministic router with no classifier needs no fabricated model or compaction
role. Compact mode invokes summary children only when necessary, through ADR-095's shared owner and exact
model grants; they cannot recursively compact, classify or reroute. One classifier attempt remains distinct
from these independently journaled summary children.

An exposed bounded overall routing budget includes preparation. Deadline and cancellation handling retain
uncertainty for any started child; the classifier's used flag alone is not effect evidence. Unknown summary
outcome fences classifier, fallback and automatic retry. Context progress belongs to the private conversation
and routing attempt, not a fabricated accepted turn. ADR-137 projects its durable revision without advancing
the routing decision revision for each progress update.

One Save and authorize workflow reviews router and explicitly selected destination compaction rights together.
Exact grants remain distinct; identical identity and payload requests are committed once, while unequal
payload collisions fail. Every reviewed Profile revision, provider/settings binding and grant state is
revalidated at commit. No unreviewed destination tool/computer grant is implied. Saving and authorization form
an admitted command or an explicit recoverable pair of commands with exact receipts. An uncertain save cannot
be resubmitted as another Profile, and ordinary compaction requires no repeated consent prompt.
