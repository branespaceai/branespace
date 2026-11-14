# ADR-095: Conversation Stage And Context Composition Ownership Boundary

Date: 2026-07-06

## Status

Accepted

Amended in place 2026-11-14 with ADR-105/138/175, owner approved: canonical
Context generations use verified changes and bounded full checkpoints.

Clarified 2026-11-04 with ADR-175: compaction construction consumes the Context
owner's captured Profile metadata without opening storage or granting authority.
Its first preparation or retention boundary selects current compactor settings
and validates exact grants together with that boundary's current owner facts.
Later effects validate the same selection against fresh facts. Captured Profile
metadata and selected configuration are data, not retained permission decisions.

Owner-approved in-place amendment, 2026-10-25: shared model-aware compaction;
see the dated amendment below and coordinated ADR-071/095 ownership.

Amended by ADR-171 on 2026-10-25 for independently authorized router context,
explicit recent-token omission and separately journaled summary children.

Clarified 2026-11-02: bounded metadata supplied at admitted compaction dispatch
is value data; its reuse grants no later source, model or publication authority.
With ADR-071, native measurement owns its disclosure and result checks; compaction
does not repeat those checks around the same host measurement callback.
Clarified 2026-11-03: Context admission owns one coherent Profile/compactor
selection; later read policy consumes explicit detached facts, not a private
implementation fingerprint. Empty host tool exchange data performs no retention.
With ADR-123/175, pure Context authority checks share one fresh Run/Context
snapshot; Computer resource resolution remains at actual role admission.
Amended 2026-11-03 under the approved operation-owned storage plan, coordinated
with ADR-175: Context begin and publication admit their own current authority
inside their serialized writer. Host policy consumes that writer's detached
facts once; a separate pre-write or post-write authority read is not required.
Native mutation guards and acknowledged commit/cleanup remain mandatory.
Amended 2026-11-04 with ADR-123/175: an owning model settlement may append the
exact generation-use event and lineage relation in the same transaction as its
model terminal. This records the attempted effect, including a known failure;
revocation or cancellation cannot erase its provenance. Context ownership,
publication identity and exact terminal validation remain mandatory. Standalone
consumers retain their explicit journal writer until their settlement owns it.
Amended 2026-11-04 with ADR-071: native measurement facts and returned compactor
handles require local lifetime, identity and shape validation, without a separate
authority read. Each subsequent source access, provider disclosure and publication
retains its own authority owner. This replaces the earlier fresh result-authority
rule; internal value acceptance does not authorize a later effect.
Corrected 2026-11-04 after regression review, with ADR-071: actual native
inference admission validates model and Context facts together after participant
callbacks. Prepared-request consumption also requires current authority; this
restores the guarded callback boundary in place of the local-only exemption.
Native measurement retains its independent disclosure admission.
Clarified 2026-11-05 with ADR-071: provider entry owns role-participant resolution.
Later native request/credential release owns a fresh model/Context authority read,
without repeating Computer resolution. Required source and remote-destination
callbacks retain their own currentness checks; no prior read grants later release.

Clarified 2026-11-05 with ADR-071/079/175: bound inference records actual Context
generation use in its terminal writer, releasing neither acknowledgement until
commit and cleanup succeed. Context construction before that child's claim may
invoke compaction and therefore retains its separate authority observation.

## Context

ADR-088 provides durable conversation, message, content, bounded-window, and
local-main substrate. That substrate must not grow into a kernel-owned chat
runtime. Choosing prior messages, memories, artifacts, tool results, run state,
or environmental data for a model request is product behavior and a data
disclosure decision. It may expose local user data to an external provider and
cannot be ambient, unbounded, or hidden in a shell.

The repository also contains narrow trusted-local model-turn and context
diagnostics. They prove the substrate, but they do not establish the owner or
algorithm for a production conversation stage.

## Decision

Concrete conversation-stage behavior is plugin-owned product behavior over
shared kernel contracts:

```text
kernel substrate
-> source conversation vocabulary
-> explicitly bound conversation-stage and context plugins
-> admitted operation
-> derived shell projection
```

Context composition is **plugin-owned, explicit, policy-gated, and
operation-bound**. It must use deterministic binding under ADR-097, remain
bounded and inspectable, and record exact model-input lineage under ADR-105.
No enabled plugin may inject prompt content, mutate another plugin's runtime,
or become a context participant by installation, discovery, enablement, load
order, or source declaration alone.

## Ownership

The kernel owns only reusable primitives and policy mechanisms: events,
branes, relations, capabilities, permissions, object references, generic state
machines, and jobs/runs/moves where their generic lifecycle is required. It
does not own transcript semantics, prompt assembly, memory retrieval,
summarization, compaction, assistant identity, provider defaults, inbox rules,
or conversation UI state.

The data layer persists canonical substrate and generic projections such as
relation adjacency. It must not introduce transcript, main-conversation,
context-cache, or inbox tables as hidden semantic truth. Feature projections
remain derived, rebuildable, and explicitly owned.

`ai.branespace.core.conversations` stewards base conversation vocabulary. It
does not have exclusive authority to create, operate, project, or render
conversation branes.

A bound conversation-stage plugin may own concrete algorithms such as opening
the local main conversation, selecting visible windows, composing model
context, using separately bound memory providers, applying summaries or
compaction, coordinating model turns, and publishing shell projections. A
first-party implementation receives no privileged bypass; it uses the same
capability, policy, binding, event, brane, relation, and projection boundaries
as third-party plugins.

Application services may compose accepted operations and concrete adapters,
but they do not own product policy. Shells collect intent, render projections,
and invoke admitted operations; they do not own durable selection, model
authority, or context policy.

## Context Composition Invariants

Every product context operation must satisfy all of these rules:

1. **Explicit scope.** The operation identifies its conversation, run,
   workspace, or other brane scope. It does not infer context from the open UI.
2. **Operation binding.** The operation resolves exact eligible participants,
   ordering, and authority before content is revealed or transformed.
3. **Policy before disclosure.** Content reveal, provider locality, external
   egress, privacy mode, and capability authority are evaluated before data
   becomes model input.
4. **Physical bounds.** Database rows, object bytes, messages, and text or
   model budgets are bounded before decoding or assembly. Fetch-all-then-trim
   is rejected.
5. **No ambient injection.** Plugins contribute only through accepted
   contracts selected by the operation binding.
6. **Exact lineage.** Every durable message whose content enters a model
   request is linked to that invocation as required by ADR-105. Hidden prior
   messages are forbidden.
7. **Metadata-first inspection.** Content is not returned to diagnostics or
   surfaces without explicit reveal authority, and errors never echo private
   content.
8. **Derived output.** A composed packet, prompt, role mapping, summary, or
   trace is not canonical conversation truth unless a separate accepted
   contract says otherwise.

This ADR accepts no universal context algorithm, fixed provider taxonomy,
prompt template, provider-role mapping, memory strategy, or context packet
schema. Context implementations may expose different protocols when real
consumer pressure justifies them, but their contracts must preserve the
invariants above.

## Provider-Free Stewardship

The source-only stewardship manifest:

```text
ai.branespace.core.context_assembly
```

remains inert and provider-free:

```text
entrypoints = {}
capabilities.provides = []
capabilities.requires = []
```

It is not a context composer, contributor, default profile, resolver, or
runtime participant. No static context-role names are authoritative merely
because they appeared in historical design exploration. Such names are
non-normative vocabulary until a concrete implemented provider contract is
admitted. The kernel and source manifest reserve no eight-role taxonomy.

## Trusted-Local Diagnostic Bridges

The existing host operations are frozen diagnostic bridges:

- a submitted-text-only conversation model turn;
- a bounded read-only context preview;
- a separate explicit context-bound conversation model turn.

They may remain for substrate inspection and testing, but no production
conversation path may treat them as authoritative context/stage behavior. They
must not gain hidden defaults or become the implicit backend for a product
surface before an exact runtime context or stage provider is accepted and
deterministically bound.

Both model-turn bridges target an existing conversation and require explicit
caller, provider, and model selection. They complete local graph and model
admission before appending submitted content, record the submitted message
before provider execution, and invoke the provider only through the accepted
`model.infer` capability path. The submitted message remains if the external
call later fails. A model-output message is created only for a validated
successful response after required tracing and provenance; results are
metadata-first unless explicit trusted-local output reveal is requested.

The bounded preview selects from an existing conversation using a capped
latest relation-adjacency read. It decodes only bounded candidates, accepts
only an unambiguous message with exactly one valid
`core.message.content.v1` object, applies a whole-message character budget
from newer to older local ingestion, and reports selected messages from older
to newer ingestion order. Multiple content objects are omitted as ambiguous
because ADR-088 defines no cross-object order or role. Oversized, missing,
unsupported, or malformed content is omitted without disclosure. Output is
metadata-first; selected text is visible only under an explicit trusted-local
reveal flag.

The context-bound turn is a separate explicit operation. It:

1. requires an existing conversation plus explicit caller, provider, model,
   message limit, and text budget;
2. selects non-empty prior context before appending the submitted message;
3. fails without mutation rather than silently falling back when no prior
   context fits;
4. sends selected prior text blocks followed by the submitted text through the
   existing `model.infer` contract;
5. keeps the submitted message if provider execution later fails; and
6. appends model output only after valid completion, required tracing, and the
   exact provenance required by ADR-105.

The submitted-text-only operation remains unchanged and contains no prior
conversation context. Neither bridge accepts memory, search, compaction,
tools, agentic continuation, provider-specific chat payloads, or implicit
provider/model choice.

## Consequences

Conversation and context algorithms remain replaceable plugins instead of
becoming kernel or shell policy. The price is an intentional production stop
line: source vocabulary and trusted-local diagnostics are not sufficient for
a product conversation stage. Production execution requires a real provider
contract, deterministic operation binding, policy admission, and durable
lineage.

### Shared context compaction (2026-10-25)

The owner approved an independently selected compaction provider shared by Basic
Inference and Agent engines. The plugin owns chunking, summarization and summary
consolidation; consumers identify protected instructions/current intent and settled
context. Core owns exact source custody, capability admission, model/child authority,
publication and budget validation. This is not ambient interception of every model
call and does not turn the existing output construction stack into a context owner.

A prepared operation binds one model budget from ADR-071 and one compaction
configuration revision. If context fits both the model and the selected local
preparation policy, no summarization call is needed. Otherwise bounded source
pages and derived summaries cover the eligible history before any
window omission. Failed/cancelled turns retain submitted intent. Unfinished output,
unresolved effects and pending tool-call identity cannot become fabricated history
or approval evidence. Complete settled tool exchanges may be represented by labelled
summaries; originals require explicit retention before recoverability is claimed.

The admitted compaction invocation may supply an immutable, content-free metadata
snapshot for its original bounded handles: source byte counts and reduction flags.
Metadata callbacks validate operation lifetime, thread, reentry and handles locally;
reading already supplied values needs no further database authorization. No source
text, source identity or permission verdict is included. New handles, customized
callbacks, source loading, model disclosure and durable publication retain their
own authority boundaries. Revocation cannot recall previously supplied metadata
and never permits a subsequent effect. Plugin strategy and canonical sources
retain their existing owners; no additional capability or contract identity arises.

Host measurement callbacks own native disclosure and local result validation under
ADR-071. Compaction validates operation lifetime, handles and measurement shape
locally; it does not wrap those callbacks in another model-authority acquisition.
Reusing an exact prepared measurement discloses nothing new and grants no dispatch.
Source readers retain current private-source custody, publication retains its
independent authority, and actual model dispatch rechecks the prepared request.
Returning an internal prepared request performs identity/budget validation, not a
premature dispatch check. This assigns each check to its actual effect owner;
plugin entry, summary effects, cancellation and uncertainty remain guarded.
Returned compactor handles are internal data. Local lifetime and handle validation
open no storage; subsequent measurement or publication owns fresh authority even
when extracting a custom result executes provider code.

Initial Context admission selects the current Profile, compactor configuration
and exact grant in one coherent owner phase. Subsequent read boundaries consume
the same detached fact contract for conversation and routing owners; the model
owner may supply those facts in its own final acquisition. Context policy still
runs after that callback, without selecting a second implementation by inspecting
private methods. Writer-bound source retention and publication keep their own
in-session authority. An empty host-validated tool exchange has no retention
effect or callback to authorize; custom iterables are outside that value contract.
This does not authorize subsequent source access or model disclosure.

For a local Run with no retained tool-result source requiring participant
callbacks, Context preparation validates current Run/delegation, model, Memory
and Context facts in one coherent acquisition. It does not re-resolve a Computer
resource on each preparation check. Actual model-role admission still resolves
the bound participants and observes authority after those callbacks before
dispatch. Remote-parent authority and retained-source callbacks remain mandatory
where selected. Native measurement still checks fresh disclosure authority;
this distinction neither reuses an allow decision nor admits a new effect from
an earlier preparation observation.

Summary generations are derived content with exact ordered source references and
coverage watermarks. The invocation records the summary actually disclosed, with
separate transitive source lineage under ADR-105. Summary publication is atomic
against expected source/currentness; deleted or inaccessible sources invalidate
reuse and expansion. The selected instance database stores normalized summary,
coverage and operation records under ADR-175; no second SQLite store is admitted.

Context begin and publication each own one serialized transaction. Current
private ownership, turn/routing state, Profile, runtime, settings and exact grants
are acquired and validated there, before the fixed canonical writes. Host source
validators share that transaction; any unexpected mutation, including a rolled-back
savepoint, aborts it. Callback-free writes use their own appended facts. Repeating
authority reads before or after that write does not strengthen its atomicity.
Only acknowledged commit and confirmed cleanup release the result; uncertainty
does not permit retry. Provider/model callbacks remain outside database leases
and retain their own disclosure authority. Persisting Context lineage does not
itself authorize model inference or release of a prepared request.

A scoped, content-free compaction operation reports preparation, summarization and
fit checking plus completed/cancelled/failed/uncertain outcomes. Durable operation
readback and ADR-137 live projection serve both consumers. Reading status never
starts or retries work. No raw prompt, summary or provider exception enters progress.
No-progress and oversized protected context are explicit outcomes, not truncation
or unbounded retries. Nested summarizer calls cannot recursively compact themselves.
An exposed source-materialization budget may require progressive preparation
before a full native request can be measured; it never establishes token capacity
or authorizes dispatch without final model-request measurement.

The 2026-10-25 owner-approved pre-release cutover replaces ADR-138's closed
20-candidate/10-turn/12,000-character window and exact-raw-only composition rule.
Configuration and fresh disclosure authority bind broader source and summarizer
access. Old environment/profile migration is not required; unrelated contracts,
capability policy and uncertain-effect rules retain their independent meanings.

### Canonical generation changes (2026-11-14)

Previously every publication repeated every unit and its source relation as
separate events. A long conversation therefore multiplied writes at each model
call. A generation now records its parent generation and the units added and
removed, with the count and digest of the complete ordered metadata. Its exact
model-use relation still binds the published generation, never an inferred head.
A full checkpoint is mandatory without a parent, after changed compaction, and
every 32 generations in the same conversation and composition domain. This bounds
reconstruction to 31 inherited records while amortizing full metadata writes.
Unit metadata may share one canonical event; source identities, revisions, spans,
roles and summary identities remain exact. No message or summary text is stored
in that event. Readers reconstruct in order and verify every count and digest;
missing parents, cycles, duplicate identities, foreign domains, invalid changes
and conflicting publications fail closed. Old full unit/relation records remain
readable and immutable. This changes storage representation, not source access,
compaction policy or fresh disclosure authority. ADR-175 owns native persistence
on every selected engine; mutable expansion/head indexes are only projections.
