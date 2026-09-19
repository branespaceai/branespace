# ADR-124: Authorized Information Construction Flow Boundary

Date: 2026-08-14

## Status

Accepted

Accepted on 2026-08-14 after owner architecture review.

Amends: ADR-004, ADR-034, ADR-123

Builds on ADR-010, ADR-023, ADR-028, ADR-064, ADR-065, ADR-097, ADR-117, and ADR-118.

Acceptance admits only the shared construction-flow boundary below. It does not make any concrete
source port, operator, disclosure surface, or material sink production-eligible. Each operation-specific
adapter still requires its exact contract, authority, custody, and conformance evidence.

Amended by ADR-141 on 2026-08-25 to admit one reserved, typed-only `construction.transform` provider
role, plugin-stewarded endomorphic ADR-117 subject packages, and one atomic host-owned
canonical-envelope-to-local-return operation. Automatic producer adaptation, ambient participation,
arbitrary sinks, and durable event fan-out remain unadmitted.

## Context

Users may legitimately want one selected policy to transform candidate information across independent
producers: for example, removing links from agent responses or checking staged artifacts before
publication. The producer may be a plugin, user message, imported document, device, or host service.

Duplicating every producer behind a filtering wrapper would multiply providers and couple behavior
to implementations. Letting enabled plugins intercept arbitrary results would be worse: participation,
order, content reveal, authority, failure, and final release would become ambient and uninspectable.

ADR-097 already admits deterministic ordered middleware and exact operation plans. It does not define
the source-to-release custody needed here: immutable candidate generations, producer eligibility, an
exact source commitment, a mandatory final admission gate, or a destination-bound sink. Those rules
are shared by public-response and staged-artifact cases even though their subject and materialization
contracts remain different.

The ADR admission gate is met. Two distinct operation shapes create concrete pressure, and the choice
changes kernel ownership, disclosure authority, public identity separation, and a cross-boundary
contract. Materially different alternatives exist; this decision is producer-independent and has
exact ownership and precedence.

## Decision

branespace admits one kernel-mediated **construction-flow family** for
building an operation's candidate information before disclosure or
materialization.

A construction flow evaluates one declaratively assembled, host-sealed linear
operator stack over immutable candidate generations through one bounded,
synchronous, operation-scoped, one-shot custody:

```text
sealed operation plan
-> source adapter yields immutable X0
-> operator O1 yields immutable X1
-> ...
-> operator On yields immutable Xn
-> mandatory host gate
-> destination-bound approved release
-> exact sink adapter
```

`Construction flow` is normative; `linear operator stack` is explanatory only.
Operation-specific contracts own the source, port, subject, and sink meanings.
The flow is neither durable semantic truth nor a plugin message bus.

### Terms And Boundaries

A **construction port** is an exact versioned operation-and-phase identity. It
names one subject contract, one endomorphic transformation protocol, and the
phase before one exact sink. It is a semantic contract, not a Python object in
`kernel/ports`, a plugin address, or a universal callback name.

A **source adapter** owns the boundary from producer truth to candidate X0.
Its exact contract and revision state support; existing sources are closed unless
their governing contract opts in. Support is required before a selected operator
receives Xi, but not for zero-stage host gate/sink policy. It grants neither
selection nor reveal authority.

Support is content-free and known before X0, never inferred from candidate
content or a Boolean returned beside the producer result. A host-authored
choice may narrow it; producer output cannot disable mandatory sink policy.

A **subject** is one bounded immutable value governed by one exact
operation-specific subject contract. V1 operators are endomorphic: each
receives exactly Xi and must return the same exact subject type as Xi+1.
Producer-owned lifecycle, provenance, authority, and protected envelope fields
remain outside operator control.

A **generation** is an operation-local candidate with an ordinal, exact
subject identity, predecessor commitment, and private content commitment. It
is not a brane, event, artifact version, public response, or canonical fact.
Creating Xi+1 never mutates Xi.

A **profile** is ADR-097 composition intent. V1 profiles resolve a closed,
exact participant set and total order. Installation, enablement, activation,
registration, catalog order, load order, sole availability, and profile
selection are each insufficient to participate or receive content. Open
membership that may admit later providers is deferred.

An **operator stage** is one plan-local ordinal bound to one exact capability
provider and transform contract. It knows only its current subject and bounded
configuration, never a producer object, prior generation, neighbor, registry,
service locator, generic invoker, gate, sink, or `next()` callback.

The **final gate** is host-owned release policy; no plugin selects, reveals to,
or approves itself. The **sink adapter** alone maps an approved generation into
its operation-owned disclosure or materialization contract. Flow approval is
necessary but not sufficient for a sink effect.

### Preparation And Exact Custody

Before requesting or revealing X0, the application coordinator must:

1. admit the operation and identify its real initiator, source, subject, and sink;
2. discover only content-free operator metadata and resolve the selected profile;
3. validate source support for selected stages, their contracts, lifecycle, and identity;
4. validate risk, permission, reveal, locality, egress, gate, and sink authority;
5. seal exact participants, order, configuration commitments, failure, gate, and sink.

Every stage binding includes the exact provider id, plugin id, capability, risk,
activated-manifest digest, runtime-artifact revision, ADR-117 contract,
ADR-118 sidecar, handler shape, ordinal, configuration commitment, and
authority scope. A global catalog result cannot replace that intersection;
an unrelated invalid plugin cannot disable a closed exact plan.

The pre-X0 plan cannot pretend to commit unknown content. Source yield and
flow evaluation therefore remain under one operation-owned custody. After X0
exists, the host creates a private execution commitment joining the exact
plan, source adapter, X0, gate, and destination-specific sink. A caller cannot
pair an independently supplied producer result with an independently prepared
flow. A plan or digest is correlation, never bearer authority.

### Authority And Invocation

Source, operation initiator, operator-capability caller, and sink are distinct
roles unless an exact governing contract proves otherwise.

When the governing operation has a real plugin caller for the operator
capability, that caller's active requirement and ADR-010 grant may participate.
A direct CLI or authority-verified HTTP initiator, and any other operation with
no real plugin caller, instead uses dedicated closed host construction
authority under ADR-023 and ADR-028. Core must not invent a caller plugin id.

Profile selection, producer support, an ADR-117 reference, an ADR-118 sidecar,
an artifact revision, and ordinary capability permission still do not grant
content reveal. Revealing Xi to an operator is itself disclosure, before the
final gate. Immediately before each call, the application coordinator
revalidates the same stage-to-route identity, active runtime generation,
contract and sidecar, handler, risk, permission, reveal, privacy, and egress
authority sealed for that ordinal.

Construction stages use one dedicated host-initiated, exact-provider path,
not provider-less generic routing. It preserves ADR-034's exact registered
handler lookup, execution-time currentness, bounded request and response
validation, sanitized failures, and content-free attribution. Runtime loading,
handler references, provider contexts, and calls remain application/runtime
custody; no callable or runtime registry enters the kernel service or a plugin
context.

Construction authority permits only receipt of the exact subject and return
of a replacement subject. Model, network, computer, secret, filesystem,
financial, physical, or other nested effects require their own accepted typed
contract, exact binding, egress decision, authority, and terminal semantics.
Until those exist, an effectful operator is ineligible. The final gate cannot
undo an operator's prior egress or effect.

### Evaluation, Failure, Gate, And Sink

The kernel construction service evaluates a sealed plan once and in ordinal
order. Every selected V1 stage is required. It validates the exact subject
before and after each one-attempt invocation.

Preparation ambiguity, incompatibility, or missing authority fails before X0.
Source failure, invalid X0, operator failure, invalid replacement, identity or
authority drift, gate denial, invalid gate result, custody loss, and
uncertainty withhold the entire result. Later stages and the sink do not run.

There is no automatic retry, provider fallback, participant substitution,
reordering, last-good-generation release, or raw-X0 fallback. A deliberately
sealed zero-stage plan may pass X0 through the mandatory gate; that is not
fallback after failure.

The gate evaluates exact Xn, including X0 when there are no stages. Denial,
failure, invalidity, uncertainty, or `approval_required` without a separately
accepted one-use approval contract withholds. V1 accepts no approval resume.

Only an allow verdict creates an approved release bound to the exact plan,
execution commitment, Xn, gate, and sink. Before any effect, the sink
revalidates authority and atomically claims and consumes it. Any second or
concurrent claim is rejected, including at the same destination; once claimed,
the release is never reusable, even when the effect outcome is unknown.

If dispatch, an external effect, publication, commit, or readback may already
have occurred, the owning adapter preserves `outcome_unknown`; it does not
retry, claim rollback, refund authority, or select another provider. Timeout
or cancellation may revoke host callbacks and withhold release, but it does
not prove that same-user plugin code, descendants, or external effects stopped.

Branespace-owned propagation of source, operator, gate, or sink exception text;
candidate bytes or hashes; secrets; paths; callable metadata; and raw configuration
does not enter public errors, generic traces, or logs. This does not contain
plugin-authored logging or interpreter finalization; inspection is content-free.

### Truth, Persistence, And Existing Operations

Construction never rewrites producer truth, durable events, branes, Jobs,
Runs, Moves, source artifacts, or provider results. Intermediate generations
are transient operation custody unless a separately authorized sink persists
the approved final value. This ADR admits no generic flow table, flow event,
lineage brane, editable construction history, or durable content retention.

For ADR-123, the exact provider result, terminal Job/Run/Move facts, and
host-synthesized `agent.run.sequential.response.v1` remain unchanged. An
operation-specific source adapter may use that revalidated response as X0 only
after terminal success and before first live CLI/HTTP disclosure. A transformed
generation cannot retain the source-response identity. Only a distinct,
gate-approved disclosure contract may reach its sink; withholding does not
rewrite Run success, reinvoke a role, or fall back to the raw response.

This ADR allocates no test-derived public DTO. Before that ADR-123 adapter can
be production-active, its exact source commitment, disclosure identity,
CLI/HTTP mapping, and companion invariants must be accepted and executable.
The current direct response path remains unchanged until that gate is met.

Candidate artifact bytes and generations are not `core.artifact` or
`core.artifact.version` truth. A future artifact sink separately owns capture,
path and object custody, atomic publication, provenance, and ADR-065 brane and
relation creation. Flow approval alone creates none of them.

### Package Ownership

- `kernel/domain` owns immutable construction values, verdicts, dispositions, and validation rules.
- `kernel/services` owns deterministic plan validation and the shared one-shot state machine.
- Narrow `kernel/ports` protocols may represent effects without importing implementations.
- `app/services` and app runtime own coordination, discovery, lifecycle snapshots,
  authority composition, handler calls, source commitment, and concrete adapters.
- Operation contracts own their port, subject, source, disclosure, and materialization identities.
- Plugins own transforms, exact capability packages and sidecars, and private settings.
  They never import or mutate another plugin.
- The data layer persists only operation-specific facts; there is no universal flow store.

This ADR adds no generic flow-port or operator manifest family. V1 uses
ADR-117 packages and ADR-118 sidecars. Clarified on 2026-08-14: deferral
reserves no operation-specific subject or port vocabulary to Core; the kernel
still owns only the small universal flow grammar. A future accepted grammar must
let plugins and contract stewards author exact namespaced, versioned, schema-described,
semantically documented, digest-bound subject and port contracts under all current
immutability, operation-scope, host-selection, policy, and authority rules. It is a
contract-authoring escape hatch, not an untyped runtime one: no `Any`, ambient
subscription, public grammar, catalog family, or plugin-author facade is admitted now.

## Alternatives Considered

- **Direct imports, monkey-patching, or ambient interception.** Rejected
  because they hide participation, order, content disclosure, and authority.
- **Duplicate or wrap every producer.** Rejected because it couples one policy
  to every engine, model, source, and provider implementation.
- **Use an untyped callback/event bus or only durable facts.** Rejected for
  pre-release construction: the former creates ambient access, while the latter
  is appropriate only for after-the-fact observation.
- **Make the final gate another selected operator.** Rejected because a plugin
  cannot grant its own disclosure or materialization authority.
- **Keep bespoke ADR-097 pipelines or defer.** Rejected because two distinct
  operation shapes would duplicate the same custody, gate, and sink invariants.

## Non-Goals

This decision does not admit optional stages, fallback policies, type-changing
transforms, observers, decorators, fan-in, fan-out, ensembles, streaming,
parallelism, DAGs, nested flows, generic invokers, automatic retries,
checkpointing, restart resume, hot reload, universal profile storage, generic
approval UI, generic artifact publication, durable generation content,
marketplace trust, publisher authentication, semantic-conformance proof,
secure erasure, or hostile-plugin containment.

The current system remains trusted same-user software with
`containment=none`. A construction flow constrains only the conforming
kernel-mediated path; it is not a sandbox, confidentiality boundary, malware
scanner, guarantee that a filter detects every target, or proof that output is
safe or correct.

## Consequences

Branes and construction flows are complementary: branes and durable facts
describe what exists and happened, while construction flows build candidate
additions before admission.

Producers and operators remain independently replaceable. Users can select a
deterministic processing stack without direct plugin coupling, while source
support, exact runtime identity, content reveal, order, final admission, and
sink effects remain host-mediated and inspectable.

The cost is explicit operation adapters and authority at every reveal and
release boundary. That cost prevents a convenient transformation hook from
becoming ambient plugin access or a second universe of durable truth.
