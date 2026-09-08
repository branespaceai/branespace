# ADR-159: Profile-Bound Agent Tools And Resilient Invocation Boundary

Date: 2026-09-06

## Status

Accepted

Normative companion: docs/adr/companions/2026-09-06-profile-bound-agent-tools-v1-contract.md

Amends: ADR-004, ADR-010, ADR-016, ADR-028, ADR-034, ADR-040, ADR-064, ADR-071, ADR-074, ADR-079, ADR-116, ADR-117, ADR-118, ADR-123, ADR-131, ADR-134, ADR-135, ADR-136, ADR-138, ADR-145, ADR-147, ADR-148, ADR-163

Amended by ADR-160 on 2026-09-06 for authorization, registration, credential
release, response admission and distinct OAuth/MCP policy joins; its 2026-09-08
bearer-admission clarification fixes host-only static-MCP commitments.

Builds on ADR-023, ADR-097, ADR-121, ADR-122, ADR-137, ADR-139, ADR-146,
ADR-162, and ADR-164.

Accepted jointly with ADR-160 on the owner's reviewed MCP/tools instruction.
Architecture acceptance is distinct from implementation and release qualification.

## Context

Two concrete consumers need model-native function proposals: selected typed
integration operations and a user-configured remote MCP catalog. Existing
text-only inference and fixed image/Web callbacks cannot represent either
without changing published contracts. Giving an Engine a registry instead
creates ambient authority. Remote schemas and descriptions cannot decide
risk, custody, retry, or effect semantics.

Known tool failures should be usable evidence. The existing sequential worker
poisons its session on callback failure, while uncertain external effects must
remain unclosed and must never be replayed. A new profile makes these different
outcomes explicit without reinterpreting historical Moves.

The admission gate is met: the choice changes public contracts, plugin
communication, model egress, Run binding, worker state, and provenance. Fixed
callbacks, ambient invocation, a finite broker, and deferral have different
tradeoffs independent of one provider, endpoint, or implementation sequence.

## Decision

### A finite broker selected by a saved Profile

Core admits the host-owned providerless `agent.run.tool_use` coordinator only
inside the two additive function-tool Agent profiles. It is fixed `critical`
authority, not an ADR-117 capability, provider, plugin handler, or generic RPC.
Kernel types own immutable plans, validation, scope, and state rules;
transport-neutral application services compose persistence, policy, and exact
leaf dispatch. Concrete tool behavior remains in plugins.

A saved Profile explicitly selects a finite ordered set. Installation,
activation, connection readiness, catalog discovery, and sole availability
select nothing. Preparation seals the set; live Runs never acquire tools or
substitute missing bindings. The Engine receives bounded display definitions
and nonserializable, revocable, Run/worker-affine opaque handles. An alias or
handle selects a sealed binding and grants no authority.

The new preset family retains ADR-163's stable `computer_selection_id`, explicit
mounted-option selection, exact per-Run current-resource resolution, and uniform
user/managed Profile lifecycle. Function-tool profiles are opt-in. They neither
change ADR-146's legacy global default nor rewrite old presets. ADR-162's live
presenter rules and ADR-164's controlled runtime rollover remain applicable;
a restarted or renewed browser does not resurrect operation approval.

Clarification on 2026-09-06: each saved function-tool Profile pins exactly one
of the two execution profiles and its corresponding model contract. Its entire
selection snapshot and compatibility record use that contract, including an
explicit empty tool set. A turn with incompatible artifact requirements is
unavailable; it cannot switch contracts, rewrite saved bindings, or borrow the
other profile's grants. Changing this selection requires a complete Profile
replacement from a fresh matching snapshot under the existing revision fence.

Clarification on 2026-09-07: a saved binding's positive catalog revision is the
canonical `catalog.observed` event sequence, not its three-transition operation
revision or an in-memory counter. It identifies evidence and grants no authority.

Clarification on 2026-09-07: initial consent consumption for a function-tool
turn atomically records its exact Job, Run, invocation, and approved binding
before worker launch. The existing turn projection derives that association
from a content-free `kernel.conversation.turn.agent_run_bound` event and keeps
it across interruption or restart. This closes the provenance needed to inspect
an unclosed Run; it adds no turn state, retry authority, or fabricated Move.
The existing execution relation retains its exact Move-bearing shape.

### Two contribution lanes

A typed tool projects one exact registered capability package. Independent
contract-steward and provider policy sidecars establish effect, disclosure,
settlement, and retry floors. Request projection inserts only the fixed schema
version and identity-copies every remaining model-authorable field. Response
projection identity-copies only a steward-declared closed top-level field set.
There are no callbacks, coercions, defaults, hidden routing fields, or policies
inferred from prose. The durable leaf scope must be derivable before the Run.
Physical and regulated financial effects are ineligible. Typed tools must be
secretless or use ADR-160's exact OAuth protected-resource context; direct
static-secret typed tools are ineligible.

A remote gateway supplies distinct `mcp.catalog.read.v1` (`high`, read) and
`mcp.tool.invoke.v1` (`critical`, unclassified external effect) providers.
Individual MCP descriptors are untrusted bounded data, never contracts or risk
claims. Source contribution and gateway selection are independent, explicit,
and snapshot-fenced. A connection owner contributes an inert source facet;
custom sources are event-backed branes with exact connection relations and
revision CAS. Source, registration, then selection are acyclic commitments.

Clarification on 2026-09-07: the explicit gateway choice is an event-backed
selection brane for one source and connection, separate from both normalized
source and client commitments. Save and clear use an exact predecessor revision;
clearing or replacing the selection invalidates its captured discovery custody.
Restart preserves inspectable intent, never an options token, grant, handler,
catalog definition, or dispatch context. The companion closes these selection
events and their typed relation to existing connection events.

Clarification on 2026-09-07: remote source and client registration use closed
inert records. Core derives the client's two policy digests only after joining
its distinct ordinary providers, retained handlers, and exact package sidecars
to the same activated release. A source joins its owner's exact connection
declaration; OAuth selectors alone cannot establish registration eligibility.
The companion fixes these record shapes. Publication creates no selection or
operation context and performs no connection or credential access.
Normalized source and client bindings remain separate commitments. The host's
connection-revision fence uses the latest canonical connection lifecycle event,
so coincident timestamps cannot preserve a stale selection. This leaves
ADR-074's existing connection-binding digest unchanged.

Amended in place on 2026-09-07: the custom-source creation and replacement
facts now include the complete closed non-secret source content, rather than
its digest alone, so canonical events can reconstruct the accepted brane.
The exact connection relation targets that connection's unique earlier
creation event using the existing event participant type. Its digest commits
the connection id and creation-event id; no second connection identity or
credential-bearing source object is introduced. Disabled sources cannot be
updated or re-enabled; deletion remains terminal. The companion fixes replay
and projection mechanics under the existing ownership and CAS rules.

Clarification on 2026-09-07: the endpoint commitment hashes the closed
`connection.endpoint.v1` record containing schema version and the exact sealed
HTTPS endpoint. It performs no URL normalization or network admission. The
separate projection commitment retains the declaration and field provenance.
The existing strict destination policy must admit this exact value before
dispatch; canonicalization cannot silently retarget a granted source.

Only `ai.branespace.core.remote_tool_catalog_caller` receives the source-only
catalog-caller exception: no runtime, provider, stewardship, or invoke authority.
`ai.branespace.core.tools` stewards the fixed MCP packages. MCP wire/session
behavior belongs to the gateway plugin. Its one-operation remote connection
context exposes only the sealed endpoint, exact argument schema, conditional
credential access, durable one-use dispatch marker, and conditional raw bearer-
response admission. No shared connection resolver, arbitrary setting, vault,
network client, or cross-plugin runtime import is exposed. ADR-160 governs the
exact-instance OAuth and bearer-response joins.

Clarification on 2026-09-08: static-MCP recipient acceptance is event-backed,
with accepted/invalidated revisions and a separate signed recipient review coupled to exact catalog grants.
Replay restores metadata only; repair requires fresh explicit rebind/regrant.

Clarification on 2026-09-07: the existing dispatch-marker acknowledgement
returns the host's exact operation cutoff on the shared process monotonic
clock. The gateway tightens its local network budget before credential access
or connection establishment and retains that cutoff across all catalog pages.
This makes the existing rule that a tighter Run, approval, or policy deadline
wins executable without a new context method, transport authority, or durable
coordinate. An invalid, expired, missing, or lost acknowledgement cannot prove
the marker unconsumed and permits no request or bearer release. ADR-160's
credential fence, token-release and response-admission rules are unchanged.

Amended in place on 2026-09-07: catalog operations now record reservation and
dispatch-start facts before their existing observed/rejected terminal facts.
Previously the frozen event table omitted the durable prefix required by the
accepted one-use marker. Each operation is an event-backed brane with exact
connection/grant causal events. Replay preserves an interrupted prefix and
creates no context or retry authority. Only complete admitted catalog metadata
is durable; transient definitions expire and require explicit discovery after
custody loss. Rejection proves no catalog was admitted, not that no request was
sent. The companion closes this existing operation's record and CAS mechanics.

### Additive model and worker contracts

`model.infer.tools.v1` and `model.infer.contextual_tools.v1` carry closed bounded
ordered definition and exchange arrays in ordinary request fields. Dynamic
schemas, arguments, and structured results cross only as validated canonical
JSON strings. Exact provider/model compatibility facets and package sidecars
are required; model listings and name heuristics prove nothing.

One response is assistant output, exactly one proposal, or sanitized malformed-
proposal evidence. Mixed or multiple proposals dispatch no prefix. Core
independently reparses aliases, JSON, schema, and bounds. The new conversation
execution profiles use binding/provider-context v2 and the v2 worker protocol,
retaining Memory, computer, native image/Web, construction, and artifact roles.
Old contracts, scopes, and ABI remain byte-exact, with no inference fallback.

### Authority and informed approval

Approval transition events retain the exact content-free record and its digest;
the current approval table is a replayable projection of those events.

The exact Engine plugin remains caller and grant holder. Every tool passes the
providerless Agent-use gate and the ordinary registered leaf contract, policy,
provider currentness, connection, and exact five-field scoped grant checks.
Only its static consumer manifest/package requirement may be replaced by
`agent.run.tool_leaf_consumer_requirement.v1`, sealed after Job, Run, worker,
and durable authority exist. It binds the exact package and finite set, grants
nothing, and contains no argument or approval. Provider sidecars and lifecycle
checks remain mandatory. Generic invocation rejects the dedicated path.

Model tools, context-egress v3, Agent-use, leaf, and catalog scopes remain
separate acyclic commitments. Profile authorization may atomically grant the
exact missing set without starting a Run. Revoking Agent-use authority does
not revoke independently reusable model/leaf grants.

Persistent grants never approve model-authored arguments. Every arbitrary MCP
call requires `per_operation` approval after full validation and before its
Move. The trusted presenter sees every argument in bounded Core rendering,
not merely a digest. Only typed read-only tools may use a finite, fully
materialized, count/deadline-bounded Run delegation allowance; every other
eligible typed tool requires exact operation approval.

Web decisions require phase-specific authenticated presenter proof over the
operation, rendering, request commitment, Origin, session, challenge, nonce,
and expiry. HTTP bearer authority is not human consent. CLI approval requires
the controlling terminal. Approval consumption, budget reservation, Move,
intent, and invocation seal commit atomically. Denial, stale authority,
independently proven presenter loss, expiry, or noninteractive use dispatches
nothing and disables only that tool. Transport loss is not a decision.

Clarification on 2026-09-08: the Job-specific tool presenter derives its key
from the existing private parent presenter key and exact public session
metadata. HTTP transports metadata only; bearer authority cannot retrieve a
signing key. The companion fixes domain-separated derivation, preserving the
existing parent lifetime and one-use operation proof without new authority.

### Settlement and result custody

Pre-Move rejection creates safe evidence linked to the completed model Move.
After tool Move creation, proved pre-dispatch failure completes that Move with
a known no-effect settlement. Known success and known semantic failure use
`MoveState.COMPLETED`; a separate settlement records effect certainty and
recovery. Confirmed-effect failure permits only a final model answer, no later
tool. Proven no-effect failure may permit bounded repair or unrelated work.
Integrity failure is Run-fatal only when no effect is proved.

Any possible unconfirmed tool effect terminalizes the turn as `outcome_unknown`
while preserving its running Job, Run, and in-flight Move. There is no settlement
receipt, public answer, automatic retry, or resume. Neither `isError`, 401/403,
timeout, cancellation, nor plugin prose proves absence of an effect. A consumed
dispatch marker defeats a claimed `proven_no_bytes_sent`. OAuth mutation
uncertainty before tool dispatch separately disables that exact tool with no
tool effect, permitting unrelated work.

Raw results and the ordered transcript stay in private Run-scoped custody.
The Engine receives safe observations and opaque handles. Each later model
call consumes a fresh result-release seal; Core reconstructs the exact exchange
using dedicated untrusted frames. Known failures disclose metadata only.
Terminalization, cancellation, worker loss, and exhausted budget erase private
material. Metadata-only receipts replay from events. The orthogonal
`completed_with_tool_limitations` presentation creates no new lifecycle state.
Existing transient activity remains content-free.

### Network and public boundaries

Initial MCP uses Streamable HTTP over strict public HTTPS. Every network step
validates the exact endpoint, all A/AAAA answers, pinned public IP and TLS name,
deadline, and current binding. Mixed/private/changed answers, redirects, ambient
proxies, and resolver fallback reject. A complete catalog has bounded freshness
and duplicate-free identities. Incomplete pagination is unsealable. Catalog
change quarantines selection; it never hot-adds tools or proves remote schema
immutability. Arguments are approved against the exact observed definition.

Only the eight exact versioned plugin API leaves declared in the companion are
admitted, with closed exports and no Core service, storage, registry, or general
transport access. ADR-117's outer schema language is unchanged. V1 excludes
stdio/private-network MCP, arbitrary execution, parallel calls, server-initiated
callbacks, resources/prompts/sampling/elicitation, inferred idempotency, and
same-Run OAuth pause/resume. Test-only loopback transport grants no production
eligibility.

## Alternatives Considered

- Widening existing inference would reinterpret published semantic, schema,
  grant, and egress identities.
- An ambient registry or name/payload invoker permits effects outside the saved
  finite binding.
- Fixed callbacks alone cannot represent a changing user-selected MCP catalog.
- Remote schemas/annotations cannot establish authority, confidentiality, or
  settlement guarantees.
- Failing every Run on a tool error loses useful known-no-effect evidence;
  uncertain effects still require stopping.

## Consequences

The finite broker enables selected typed and remote tools while old profiles
remain usable. Known failure becomes useful durable evidence; uncertainty stays
conservative. The cost is additive contracts, a worker ABI, exact approval and
selection machinery, private result custody, and stricter compatibility gates.
The companion fixes mechanical fields, limits, digest preimages, package bytes,
transitions, and vectors. Those rules do not attest to a remote server's
honesty, sandbox a trusted-host plugin, or authorize release qualification.
