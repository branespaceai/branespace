# ADR-120: Plugin-Owned Memory Materialization And Projection Boundary

Date: 2026-07-16

## Status

Rejected

Normative companion: docs/superpowers/specs/2026-07-16-plugin-owned-memory-materialization-and-projection-contract.md

Builds on ADR-002, ADR-004, ADR-010, ADR-013, ADR-016, ADR-023, ADR-034,
ADR-040, ADR-064, ADR-065, ADR-079, ADR-097, ADR-117, and ADR-118.

Rejected on 2026-07-17. Its Core-canonical materialize/project premise was not
adopted after the concrete product pressure became plugin-private observation,
recall, embeddings, agent consumption, and vector-space migration. It never
acquired implementation authority. ADR-121 is the separately reviewed Accepted
alternative, not a supersession of this rejected proposal.

ADR-013 remains the plugin-database migration authority; ADR-016/118 retain
artifact custody. ADR-034/040 extension points permit this dedicated path and
generic CLI/HTTP exclusion without changing those decisions.

## Context

The external default Memory design and repository have one concrete production
pressure:

```text
explicit local materialization
-> plugin-authored closed fact proposal
-> host-owned canonical object/brane/relation/event commit
-> fresh same-plugin continuation from durable facts
-> one prebound provider's private derived projection
-> durable metadata-only projection qualification
```

Memory strategy and projection meaning must remain plugin behavior. Canonical
identities, graph integrity, command authority, provider binding, grants,
artifact custody, transactions, and durable facts remain host mediated. A
direct plugin import, plugin-visible writer, retained context across commit,
generic invoker, ambient event listener, raw database handle, or Core-authored
projection body would violate that split.

The callbacks are mechanically narrow on purpose but remain the minimum
ownership seam: removing proposal makes Core decide Memory admission/topology;
removing continuation makes Core author projection data; retaining one callback
across commit preserves phase-one authority. V1 therefore uses two fresh calls.

A package-excluded Core proof and external Core-free fixture established that
two fresh semantic calls can surround an independent canonical commit and use
one provider's bounded private transaction. It did not prove a composed restart
or create production identity or authority.

The earlier full Gate-A design also included retrieval, preview, suppression,
and purge. Those need unresolved disclosure, concurrency, cleanup-custody, and
liveness rules; none is needed to prove one explicit item can materialize and
project through external provider roles.

The ADR admission gate is met: a concrete external consumer design forces
public contracts, durable vocabulary, replay, authority, and database custody;
materially different alternatives exist; accepted ADRs leave this unowned.

## Decision

branespace admits one dedicated, transport-neutral **Memory materialization
coordinator** for a CLI-first v1 slice. It is an application-layer authority
membrane, not a kernel Memory service, a generic fact writer, or a Memory
strategy.

The selected semantic Memory plugin owns whether to decline or propose the
closed canonical topology and owns the post-commit projection body. The host:

- seals the complete operation and downstream binding;
- invokes only the exact selected handlers and contracts;
- validates generic closed-shape, fidelity, stewardship, graph, authority, and
  transaction invariants;
- allocates canonical identities and commits through existing generic
  services;
- derives delivery identity and mediates one exact projection provider; and
- reconstructs qualification only from strict canonical facts and receipts.

No production Memory class, lifecycle, registry, fence, token, lease, policy,
table, migration, or service is added under `branespace/kernel/**`. The
coordinator belongs under `branespace/app/services`; Memory-specific SQLite
queries and the restricted provider-database adapter belong under
`branespace/data_layer/sqlite`. Existing generic kernel domain objects and
ports remain unchanged.

The exact v1 flow is:

```text
admit CLI command and seal the full binding
-> reconcile exact materialization evidence
-> fresh side-effect-free semantic proposal call when absent
-> return and revoke all proposal-call authority
-> object put, canonical transaction, and strict graph readback
-> fresh same-artifact semantic continuation from committed facts
-> return and revoke all continuation-call authority
-> content-free exact projection-provider readiness call
-> exact provider delivery through its own private-database transaction
-> normalized metadata-only receipt transaction and strict readback
```

## Command, Binding, And Authority

The materialization command is:

```text
kernel.memory_items.materialize
```

Trusted CLI commands grant or revoke the exact projection scope:

```text
kernel.memory_projection.authority.grant
kernel.memory_projection.authority.revoke
```

They derive caller, provider, contracts, scope, store, generation, risk, and the
existing generic scoped-permission digest from active selections. They accept
no raw scope/digest and add no Memory grant table or event family.

V1 admits only host-authored `local.cli` origin and one-attempt
`direct_command` authority attributed to `local.node.operator`. The CLI emits a
canonical UUIDv4 operation id before effects when the operator omits one. Once
a materialization fact exists, the same id plus exact request and binding asks
for reconciliation; changed data conflicts. Before that commit, decline or
crash leaves no durable correlation, so changed reuse cannot be detected. The
CLI instructs callers to retry unchanged. The id is not authority, a durable
grant, or an at-most-once callback promise.

The command explicitly selects one semantic provider, one projection provider,
one logical store, and one store generation. Registry order, defaults,
sole-candidate fallback, provider output, settings, and environment values
cannot select or change them.

The semantic source provides `memory.materialize` with its exact compatibility
reference/sidecar and requires `memory.project` through one requirement whose
`accepts` contains the exact project package. The selected project source
provides `memory.project` with its exact compatibility reference/sidecar. As the
real project caller, the semantic plugin needs one active exact grant before
continuation toward projection, readiness, or disclosure. Its absence does not
undo canonical materialization; the item remains projection-pending. The host
derives both scopes and nests one fixed explicit-local persistence observation
in the direct scope/binding; this creates no policy registry, and incognito,
ephemeral, retention-denied, remote-only, or unknown
mode is outside v1. The companion fixes every fresh check around proposal,
commit, continuation, readiness, and disclosure. Its final in-provider-
transaction grant read and observation re-derivation is the authorization
linearization point for private mutation: earlier committed revocation prevents
the effect; later revocation does not suppress the truthful receipt.

Eligibility is the exact ADR-118 intersection of trusted steward package,
provider source compatibility references, matching staged-artifact sidecars,
active artifacts/current handler slots, the semantic consumer's project
requirement, fixed persistence observation, and exact grant. No constituent
alone supplies compatibility or authority.

Both admitted capabilities are high risk. Every generic local CLI capability
entry point and ADR-040 generic HTTP preflight/invocation entry point rejects
them before home/database access, runtime loading, content processing, grant
reads, handler lookup, idempotency reservation, event append, or provider
execution. This ADR admits no HTTP Memory command; a later typed HTTP surface
must independently satisfy ADR-040 authority and idempotency.

## Public Identity Budget

The inert steward is:

```text
ai.branespace.core.memory
```

Stewardship grants no exclusive implementation, routing, or selection
authority. The default and third-party Memory plugins remain independently
installable providers.

The complete new identity budget is:

```text
commands:             kernel.memory_items.materialize
                      kernel.memory_projection.authority.grant
                      kernel.memory_projection.authority.revoke
read-only query:      kernel.memory_items.status
capability/packages:  memory.materialize / memory.materialize.v1
                      memory.project / memory.project.v1
semantic profiles:    memory.materialize.semantics.v1
                      memory.project.semantics.v1
package schemas:      memory.materialize.request.v1
                      memory.materialize.response.v1
                      memory.project.request.v1
                      memory.project.response.v1
brane type:           core.memory.item
relations:            core.memory.item.has_content_object
                      core.memory.item.in_scope
                      core.memory.item.has_source
events:               kernel.memory.item.materialized
                      kernel.memory.projection.receipt.recorded
event source:         kernel.memory
binding/content/body: memory.materialization.binding.v1
                      memory.item.content.v1
                      memory.item.projection.v1
authority scopes:     memory.materialize.direct_authority_scope.v1
                      memory.project.authority_scope.v1
database facet:       memory.project.provider_database.transaction.v1
```

Each package binds both calls to one handler/artifact; its semantic profile and
branch validator make the discriminant exact without misusing ADR-117
`accepts`. Brane/relation/event identities are durable references. The fixed
persistence observation is nested, not a policy identity. Other schemas cross
durable/plugin boundaries; the named database facet crosses a least-authority
runtime boundary but is not a capability.

## Canonical Materialization

The bounded, side-effect-free, replay-safe proposal receives content, one scope
brane, source anchors, and host correlation only—no route, durable identity,
writer, database, grant, or host service. It may decline or author the exact
closed topology; the host neither constructs it nor judges Memory usefulness.
After return, the host copies and freezes the proposal and revokes only its
host-owned operation context and facets. It rechecks all gates, validates exact
content/scope/source fidelity and generic graph invariants, then writes the
content-addressed object. Inside one existing `BEGIN IMMEDIATE` transaction a
cooperatively budgeted DB-side sentinel first proves family operation-id
attribution; a result-limited lookup then returns at most two raw candidates:

- no fact permits one atomic item, relation, generic creation-event, and
  materialization-event commit;
- one exact complete fact with the same request and binding is canonical replay
  and creates nothing; and
- malformed, ambiguous, conflicting, or multiple evidence blocks; query or
  deadline uncertainty is `outcome_unknown / canonical`, never absence.

The transaction serializes competing commits: callbacks may repeat, but two
canonical graphs cannot commit. No at-most-once callback or metering is claimed.

An object written before a failed or losing graph transaction may remain
unreferenced. It is not canonical Memory, is never projected by this operation,
and is disclosed as retained local residue rather than called deleted.

Success requires strict readback of one complete graph, event, binding, object,
and matching digests. A second materialization event is always corruption.

A fresh continuation is reconstructed from readback and uses the bound semantic
provider, plugin, manifest, artifact, handler slot, and sidecar. A fresh process
may register a new callable for that exact slot from the same artifact. Like the
proposal, continuation is side-effect-free and replay-safe. It gets no proposal
object or phase-one authority and derives byte-stable projection data solely
from canonical evidence.

## Projection And Provider-Owned Storage

Before projection content crosses the provider boundary, the exact provider
receives one content-free readiness request for the presealed store and
generation through a read-only private-database transaction. Readiness is a
snapshot, not mutation authority.

Delivery uses a host-derived stable key over the canonical materialization and
the exact semantic-consumer, projection-provider, artifact, contract, store,
and generation binding. The payload digest is deliberately excluded from the
key and stored beside it as a conflict discriminator:

- absent key: mutate the projection and store key plus digest atomically;
- same key and digest: perform no second effect and report exact replay; and
- same key with another digest: fail conflict without mutation.

Before mutation, the delivery transaction must match private inventory for the
sealed store/generation. The facet binds that observation, database, artifact,
key, digest, and generation into a sticky known outcome; readiness cannot
substitute.

Only matching `committed`/known-commit and `already_committed`/known-replay are
positive; both normalize to durable `projected`, never a raw acknowledgement.
The provider-private transaction may commit before the outer handler response
can be validated. A malformed or disagreeing response therefore produces no
Core receipt while preserving the facet's known or unknown effect state; retry
uses only the same stable key and digest.
Another Core transaction applies the same attribution sentinel and bounded
receipt lookup before validating the derived key:

- no exact receipt permits one append;
- one exact receipt prevents a second append; a concurrent attempt may already
  have invoked or replayed the provider; and
- changed, partial, malformed, unreadable, or multiple receipts block.

The receipt qualifies that exact provider/key/digest/generation only. It proves
no searchability, coverage, hidden-copy absence, isolation, or provider honesty.

`memory.project.provider_database.transaction.v1` exists only on the dedicated
project context, never generic `ProviderInvocationContext`. The host derives
the database from the selected plugin and requires it to be existing,
activation/migration-current, integrity-valid, and in the admitted journal mode.

The host fixes read/write mode and owns one bounded, synchronous, same-thread,
non-reentrant transaction. No path, raw handle, transaction/DDL/migration
control, managed-ledger access, attachment, extension, or other-plugin access
crosses it. The provider owns schema/SQL/indexing/deduplication; the host owns
custody, restrictions, revocation, commit/readback, and outcome classification.

## Retry, Recovery, And Status

Materialization and projection status is a fold over canonical facts:

```text
no materialization fact and no receipt  -> not materialized
one complete fact, no exact receipt      -> materialized / projection unqualified
one complete fact plus one exact receipt -> materialized / projected
receipt without a complete fact          -> blocked
any partial or internally inconsistent durable evidence, or multiplicity
                                          -> blocked
```

A retry first reconciles both facts before any plugin call. Exact
materialization skips proposal and canonical writes. Exact receipt skips
continuation and provider execution. Unknown Core commit is read back before
semantic redispatch. Unknown provider outcome may retry only the same binding,
key, and digest; provider-private deduplication converts a prior commit into an
exact replay. Missing exact artifacts, grants, a matching fixed persistence
observation, or database leaves canonical projection pending and the attempt
unavailable; `blocked` is reserved for inconsistent canonical evidence. No
default or compatible replacement resumes it.

Recovery is an explicit repetition of the CLI command with the same operation
id, request, and selections. There is no startup hook, event subscriber,
outbox, background worker, lease, owner-death oracle, or automatic retry.
Decline is a transient provider result, not a durable operation terminal.

A read-only status query may reconstruct the states above and bounded
identity metadata. It does not reveal content, inspect provider rows, repair
facts, invoke a plugin, or create a new public capability. Lookup uncertainty
returns fixed unavailable with no status record.

## Trust And Content Boundary

The local account, installed artifact, Python runtime, SQLite, and VFS are
trusted. The database facet is custody/audit hygiene, not hostile-plugin
containment or hard cancellation; trusted code retains ambient process power.

Literal content may persist only in the local content-addressed object store,
including disclosed unreferenced residue, and the selected provider database.
Events, receipts, authority, traces, diagnostics, errors, and logs stay
content-free; errors cross only as fixed categories. Object ids/digests are
correlation-sensitive metadata visible in status/event/SQLite inspection.

## Explicit Non-Goals

This decision does not add:

- retrieval/reveal, suppression/purge/deletion, rebuild, or provider rollover;
- automatic capture/semantic processing, models, or agent integration;
- HTTP/UI, defaults/fallback/fan-out, remote projection, sync, or egress;
- Memory lifecycle/operation/fence/token/lease state, workers, or recovery;
- a generic fact writer, invoker, continuation SDK, database API, raw SQL
  handle, service locator, event listener, or kernel Memory implementation; or
- containment, hard cancellation, physical erasure, or hidden-copy claims.

## Alternatives Considered

- **Defer production after the proof.** Lowest immediate risk, but it leaves the
  external design with no lawful installable runtime path.
- **Admit complete Gate A.** Retrieval and suppression/purge would introduce
  unresolved disclosure, fencing, cleanup lineage, and liveness state.
- **Add a reusable fact/continuation/database substrate.** One consumer does not
  justify the generic service-locator risk.
- **Add Memory reservation/fence tables.** Existing serialized commits and
  provider dedupe protect this slice; extra state would put lifecycle in Core.
- **Let the plugin commit facts or retain a callback across commit.** Rejected:
  semantic code would gain host mutation or retain phase-one authority.

## Consequences

An external Memory plugin can be installed and exercised through one honest
CLI materialize/project/status path while the kernel remains unchanged and
Memory meaning stays in plugin code. Retry safety derives from canonical facts,
existing transactions, exact durable binding, and provider-owned dedupe rather
than a new lifecycle registry.

The slice is intentionally incomplete: it can prove materialization and
projection but cannot yet search, preview, forget, or participate in an agent.
Retrieval is the next independent contract pressure. Suppression and purge
remain deferred until their concurrency and custody rules can be accepted
without turning Memory lifecycle into kernel state.

Acceptance requires final schemas/profiles/digests/vectors/failures and review
agreement that implementation needs no Memory kernel code or Core table. It
would authorize only this boundary; real Core/plugin code, migrations,
packaging, restart/leakage acceptance, and CLI smoke must still pass.
