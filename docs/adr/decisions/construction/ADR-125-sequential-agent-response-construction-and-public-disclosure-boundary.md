# ADR-125: Sequential Agent Response Construction And Public Disclosure Boundary

Date: 2026-08-15

## Status

Accepted

Accepted on 2026-08-15 after owner architecture review.

Clarified 2026-11-05 with ADR-175: initial v2 challenge preparation, expiry,
decisions and invalidation use one admitted writer each. Exact receipt validation
belongs to that writer; acknowledged commit and confirmed cleanup replace a
routine second snapshot. Later consumption retains its own authority and CAS.
This shares storage ownership with ADR-123 without merging consent identities,
construction authority or disclosure rules. Standalone inspection owns one snapshot.

Normative companion: docs/adr/companions/2026-08-15-sequential-agent-response-construction-and-public-disclosure-contract.md

Amends: ADR-040, ADR-123

Amended by ADR-159 on 2026-09-09 for explicitly selected function-tool
conversation construction. That additive operation reuses the public-text
operator package with distinct initial consent and source/sink identities;
its gated conversation output may be durable. The original CLI/HTTP v2
operation, host-role revisions, and no-persistence disclosure remain unchanged.

Amended by ADR-147 on 2026-09-20 for explicitly selected ordinary conversation
construction. Its distinct host roles and one-use signed Web review reuse only
this public-text operator package and ADR-124's evaluator. The gate may publish
one canonical conversation output; the original CLI/HTTP operation and ADR-159's
function-tool construction identities and revisions remain unchanged.

Builds on ADR-097, ADR-117, ADR-118, and ADR-124.

Acceptance establishes the v2 contract boundary only. Providers and adapters
remain production-ineligible, and release qualification remains separate.

Clarified on 2026-08-15: the sole companion's fixed internal host-role revision and
authority identity complete ADR-124 plan-seal mechanics for this operation; its private
source-result commitment and transient operation/execution/stage derivations complete the source/execution join. They add no public or durable identity, release coordinate, generic grammar, or amendment target.

## Context

ADR-124 provides shared construction mechanics but no production adapter. The
first consumer is the successful public response of
`agent.run.sequential.trusted_host.v1`, preserving its provider result and terminal
Job/Run/Move truth. Users must review operator recipients before the Run starts;
a serializer hook would authorize disclosure too late. HTTP duplicate suppression
must also cover construction and release across restart and concurrent workers.
Known Run success with withheld disclosure needs a distinct command-result family.

The admission gate is met: exact consent, authority, restart and disclosure
choices span CLI and HTTP, with materially different alternatives below.

## Decision

Branespace admits one optional constructed-disclosure path for the first live
successful result of `agent.run.sequential.trusted_host.v1`. Its execution
profile and provider package remain unchanged; this surrounding response
operation is not another agent engine profile.

### Closed Operation And Legacy Compatibility

Construction is selected explicitly before challenge preparation. An
unselected operation follows the existing ADR-123 v1 prepare, challenge,
approval, start, response, command-result, CLI, and HTTP behavior byte for
byte. No settings default, enabled plugin, sole provider, response content,
or post-terminal policy may silently move a v1 operation into construction.

A selected operation uses a separately versioned v2 prepare, displayed-plan,
challenge, approval, start-digest, and command-result family. Every enclosing
DTO whose closed shape changes receives a new identity. The implementation
must never parse a selected v2 value as v1 or emit transformed bytes under a
v1 response or command-result identity.

The operation fixes these production identities:

```text
construction selection  agent.run.sequential.response_construction_selection.v1
explicit profile        agent.run.sequential.response_construction.explicit.v1
source adapter          agent.run.sequential.response_source.v1
construction port       agent.run.sequential.response.before_disclosure.v1
subject                 agent.run.sequential.public_text_subject.v1
operator capability     agent.run.sequential.response.transform
operator contract       agent.run.sequential.response.transform.public_text.v1
operator request        agent.run.sequential.response.transform.request.public_text.v1
operator response       agent.run.sequential.response.transform.response.public_text.v1
final host gate         agent.run.sequential.public_response_gate.v1
sink/result contract    agent.run.sequential.public_response_disclosure.v1
CLI sink adapter        agent.run.sequential.public_response_sink.local_cli.v1
HTTP sink adapter       agent.run.sequential.public_response_sink.local_http.v1
public command result   agent.run.sequential.command_result.v2
```

`ai.branespace.core.agent_runtime` stewards these operation contracts and the
exact ADR-117 operator package. Stewardship grants no provider monopoly,
selection, trust, or authority.

### Preparation, Consent, And Exact Selection

The v2 path uses the fixed explicit profile at one exact host-owned revision.
Under ADR-097 it accepts one explicit operation override: an ordered tuple of
zero through thirty-two exact provider ids. The override is binding input, not
a profile. The host resolves it before persisting the challenge and seals:

- the exact ADR-123 Run binding and initiating destination;
- the response source adapter, port, subject, and transform package;
- the selected required operator stages in that exact total order;
- each provider, plugin, capability, risk, activated manifest, runtime
  artifact, ADR-117 reference, ADR-118 sidecar, handler shape, and ordinal;
- the fixed empty configuration for every stage and its commitment;
- host-derived local-same-process execution and no-mediated-nested-effect facts;
- exact reveal, ordinary invocation, lifecycle, gate, and sink authority;
- the mandatory host gate and exact CLI or authority-verified HTTP sink; and
- the fixed withhold/no-fallback/no-retry policy.

The displayed plan and warning name every selected operator and order, state
that each receives its current candidate derived from the final response, and
identify the purpose and sink. They show `execution_location=local_same_process`,
`mediated_nested_effects=none`, and `containment=none`, and warn that ambient OS
access remains possible and no transform is guaranteed to make output safe.

The trusted presenter approves one combined Run-and-disclosure plan. The
construction selection and every binding above participate in its token-keyed
plan commitment and HTTP start digest. A bearer, raw Boolean, saved profile,
plugin UI, or ordinary capability grant is not human consent or reveal
authority.

Beyond the ordered provider-id tuple, the request accepts no plugin, package,
contract, digest, risk, handler, authority, location, egress, or configuration
value; the host derives and seals them. There is no profile store or public
configuration dispatcher, and every stage configuration is exactly `{}`.

### Source And Subject Custody

Only the sole live ADR-123 invocation owner may enter construction. It does so
after the agent provider result, Run terminalization, strict lifecycle
readback, and mandatory Memory observation lane are known under ADR-123, but
before the first public response disclosure or HTTP start finalization.

The source adapter revalidates the exact unchanged
`agent.run.sequential.response.v1` from that owner and atomically derives X0.
A caller cannot supply, reconstruct, or pair a terminal response with a
separately prepared flow. The response object, provider result, Run, Moves,
trace, observation facts, and lifecycle ids remain producer truth and never
become operator-controlled fields.

`agent.run.sequential.public_text_subject.v1` is a closed immutable ordered
tuple of Unicode-scalar text blocks. It contains no lifecycle, provenance,
provider, authority, routing, recipient, or sink fields. The source maps only
the response's exact ordered output text into X0.

The subject permits zero through 4,096 blocks and 1,048,576 canonical UTF-8
bytes. Present blocks are non-empty; all-removed content is zero blocks. The
host validates the exact contract and canonical bytes at X0 and every Xi.
Operators receive only this post-terminal host candidate, never an ADR-122
computer response/callback. The unchanged computer-output-flow identity
`computer.output_to_agent_bound_model_and_local_operator.v1` never names them.

### Operator Invocation And Runtime Stop

All selected stages implement the one Core-stewarded ADR-117 package above.
Its closed request and response carry only the exact subject and fixed schema
metadata; neither contains configuration, authority, provider selection,
callbacks, or a generic invoker. Every provider publishes the exact source
reference and ADR-118 sidecar and is called only through ADR-124's dedicated
host-initiated exact-provider path.

Immediately before each reveal, the host revalidates the plan-to-route join,
active artifact and mounted generation, handler, contract, risk, permission,
reveal, privacy, locality, and egress authority. Unselected providers receive
nothing. Every stage is synchronous, endomorphic, required, and invoked once.
The fixed profile grants no nested model, Memory, network, computer,
filesystem, secret, storage, or other effect authority.

Construction admission and stop share the atomic runtime-scope registry
`accepting -> stopping` transition. It is stop's first state change, before
teardown, callbacks, await, or yield. Once stop wins, no new handler begins.
An already-admitted handler may finish; a non-returning same-user handler may
delay operation and stop indefinitely but never makes release eligible. Stop
does not prove ambient work stopped. There is no Core deadline or thread-
cancellation guarantee; killable custody requires a later decision.

### Mandatory Gate And Public Result

Zero-stage and nonzero-stage selections both apply the mandatory host gate to
exact Xn. Only `allow` creates a destination-bound release. Denial, known
pre-sink failure, invalidity, authority drift, custody loss, or pre-sink
uncertainty with a provably unclaimed release and unopened sink yields
lifecycle-present `disclosure_withheld`. A known post-claim sink failure yields
`disclosure_failed`. Before a terminal destination disposition, uncertainty
about claim, CAS, readback, or whether a sink opened yields `outcome_unknown`.
All carry no disclosure.

There is no raw-X0, last-good-generation, v1 response, or partial-disclosure
fallback. Withholding never changes the already completed Run, reinvokes an
agent role, creates a failed Move, or manufactures a new terminal fact.

`agent.run.sequential.public_response_disclosure.v1` contains only its exact
schema identity and the final ordered text blocks. It has no source-response
identity and no provider or lifecycle envelope. The v2 command result carries
bounded lifecycle metadata, exact released/withheld/failed/unknown disclosure
disposition, and a nullable disclosure. It never contains
`agent.run.sequential.response.v1`; the companion fixes the exact union.

For known withholding, the CLI emits the exact content-free v2 result, one
fixed diagnostic, no candidate, and a nonzero exit. A sink failure never falls
back and promises no result delivery. HTTP returns a bounded no-store v2 result
for proven pre-claim failure. Neither path rewrites the completed Run.

### One-Use Sink And HTTP Idempotency

Each sink owns one linearization point joining current sink authority, the
destination-bound release claim, and permission for one dispatch. A separate
`revalidate()` followed by `consume()` is insufficient. If revocation wins,
no disclosure is released. If the release claim wins, one dispatch may
proceed; later concurrent revocation does not retroactively roll it back.
The CLI authority is immutable inside its sole live coordinator. Every HTTP
authority-revoking mutation and its release claim use the same lock, CAS, or
lease; a last check followed by a separate claim does not qualify.

The CLI sink uses the sole foreground coordinator and one non-exportable live
claim. It has no durable replay or recovery promise. Process loss destroys X0
and the release; a new process cannot resume or redisclose it.

The HTTP sink extends the fresh ADR-040 start reservation through Run,
construction, gate, and release. It first validates and serializes the bounded
v2 result in memory. One authority-serialized CAS moves the exact expected row
from `in_progress` directly to `completed`; that terminal CAS is the durable
release claim. Strict readback precedes one attempt to hand those exact bytes
to the HTTP surface.

The durable row and request digest contain only pre-X0 plan, operation, and
lifecycle material. X0/Xi or disclosure bytes and response-derived subject,
generation, or release commitments and hashes never enter durable data,
events, traces, or idempotency. Exact final-content binding remains live.

HTTP row disposition is exact:

```text
release claimed for one HTTP handoff        completed
known Run failure or pre-claim withholding  failed
release-claim CAS or strict-readback unknown in_progress
```

`completed` records one durably admitted dispatch, not transport delivery.
Post-readback handoff/socket uncertainty is outside command-result disposition;
it leaves `completed`, promises no replacement v2 result, and is unrecoverable.
Branespace never retries it. Preterminal uncertainty stays `in_progress`,
returns `outcome_unknown` without disclosure, and never retries.
Duplicates, inspection, expiry, disconnect recovery, and restart are metadata-
only: they never reconstruct X0, invoke a participant, claim a release, or emit
raw v1. This is not exactly-once delivery or an atomic database/socket effect.

A process-local or permanently bounded claim registry is not production
release authority. No fixed lifetime claim count may deterministically disable
later operations; capacity refusal fails closed, and reclamation cannot erase
the sole replay barrier.

### Diagnostics, Ownership, And Eligibility

Branespace-owned completion handling is total, content-free, and must not
invoke provider-controlled inspection or formatting outside its failure
boundary. Candidate content and commitments, configuration, paths, callables,
provider text, and traceback locals stay out of owned diagnostics, traces,
logs, and errors. Plugin logging, finalization, interpreter diagnostics, and
malicious same-user code remain outside this guarantee.

Kernel construction services remain payload-blind. The ADR-123 application
owner holds source/Xi custody, exact operator runtime scopes, the gate, sink,
and HTTP row transaction. Surfaces validate transport and emit one already
constructed result; they do not pair flows, call operators, or own replay
truth. The data layer owns only the existing operation-specific HTTP CAS and
retention rules, not a generic flow ledger.

The companion fixes v2 mechanics and leaves ADR-123's v1 companion unchanged.

Production eligibility requires the exact package and reproduced digests; a
reviewed, pinned, contract-declared no-effect local provider and ADR-118
sidecar; operation adapters; runtime-stop, replay, sink, diagnostic, and
adversarial conformance; disposable rehearsal; clean release coordinates; and
separate qualification.

## Alternatives Considered

- **Defer construction.** Safest today, but it misses the approved requirement.
- **Intercept serializers.** Consent is late; mismatches and fallback become likely.
- **Reuse v1 or add an agent profile.** Identity would be false; execution is unchanged.
- **Infer construction from plugins.** Content reveal and order become ambient.
- **Persist or resume X0/Xi.** This creates sensitive truth and recovery state.
- **Include artifact publication.** ADR-065 custody and effects are different.

## Non-Goals

This decision does not admit artifacts, token middleware, streaming, type changes, optional
stages, fallback, retry, parallelism, DAGs, open membership, saved profiles, arbitrary
configuration, generic contract authoring, effectful or remote operators, restart resume,
response replay, exactly-once delivery, hard deadlines, hostile-plugin containment, semantic
filter correctness, or public distribution and release policy.

## Consequences

The Run remains durable truth while a host-sealed linear operator stack acts on
transient public text; operators target contracts and surfaces share meaning.

Costs are a v2 family, combined consent, durable HTTP custody, explicit Run-success/disclosure states, and no lost-output recovery, preferable to hidden interception or false v1 identity.
