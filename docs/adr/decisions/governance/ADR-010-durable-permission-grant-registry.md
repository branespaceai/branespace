# ADR-010: Durable Permission Grant Registry

Date: 2026-06-16

## Status

Accepted

Amended by ADR-175 on 2026-10-05: explicit grants are Core-owned local policy persisted through the selected admitted Core storage adapter; authority, tuple, lifecycle, risk and recovery rules remain unchanged.

Amended by ADR-173 on 2026-10-05 for conjunctive principal/resource authority around existing capability grants; a matching plugin tuple grants no cross-principal access.

Amended by ADR-159 on 2026-09-06: only the fixed critical providerless Agent-use gate uses exact active Agent package/context-v2/worker compatibility instead of provider prerequisites; the delegated leaf substitutes only its Run-sealed exact consumer requirement, retaining its own scoped grant.

## Context

Capability declarations express what a plugin may provide or request; they
cannot let a plugin authorize itself. Permission authority therefore needs a
durable, inspectable local-node lifecycle that remains separate from manifests,
plugin lifecycle, provider selection, and invocation.

## Decision

Explicit permission grants are Core-owned local policy persisted through the
selected admitted Core storage adapter under ADR-175. Durable permission
transition events are canonical; current grant rows project those facts. Adapter
selection creates no additional grant authority or separate local policy store.
SQLite remains the bundled default implementation of these semantics.

Plugin manifests have no top-level `permissions` field. `capabilities.requires`
declares only the maximum request intent of a caller, and a provider's admitted
capability descriptor supplies the trusted risk class.

The generic grant identity is exactly:

```text
caller plugin id + capability name + provider-declared risk class
```

Provider identity may be route and prompt context, but it is not an additional
field in this generic tuple. A capability that needs narrower provider, model,
resource, or operation scope uses its own accepted scoped-authority schema
instead of silently widening the generic grant.

A grant does not prove that a caller is installed, active, or currently
declares the capability; it does not prove a provider exists; and it does not
select or load a provider. At admission time the broker independently requires
an active caller, its admitted requirement, a selected active provider, the
provider's registered risk, and an effective grant when that risk requires one.
Caller input cannot lower effective risk.

## Grant Lifecycle

Each tuple follows this state machine:

```text
missing --grant--> active
active  --grant--> active
active  --revoke-> revoked
revoked --revoke-> revoked
revoked --grant--> active
missing --revoke-> missing
```

Granting a missing tuple or reactivating a revoked tuple appends
`kernel.permission.granted`. Revoking an active tuple appends
`kernel.permission.revoked`. Granting an already-active tuple and revoking an
already-revoked or missing tuple are successful idempotent no-ops and append no
transition event.

Revoke retains the row and records bounded status, actor, and time metadata;
it never hard-deletes permission history. Only `active` rows are effective
broker inputs. Current-state inspection may show both active and revoked rows.

Permission transition event payloads contain only the tuple fields:

```json
{
  "caller_plugin_id": "ai.branespace.example",
  "capability_name": "example.invoke",
  "risk_class": "high"
}
```

They do not contain payloads, provider responses, headers, authority tokens,
idempotency keys, handler or module names, paths, tracebacks, or secrets.

The generic mutation commands are
`kernel.permission_grants.grant` and
`kernel.permission_grants.revoke`. They are admitted only from the trusted
`local.cli` origin. Origin is host composition metadata, not caller input, and
admission occurs before home resolution, database access, or any durable
effect. Grant creation remains independent of source, lifecycle, activation,
routing, and provider availability.

Revocation changes only effective permission state; it does not blur surface
durability rules. A trusted CLI denial may retain its admitted metadata-only
trace, while an HTTP denial before admission remains non-mutating: no
idempotency reservation, request envelope, provider call, invocation trace, or
event is created for that denied request.

## Audit Inspection

Grant history is a typed, bounded, read-only view over the two permission
transition event types, ordered by ledger sequence. The event ledger remains
canonical; no permission-audit projection table is introduced.

The audit view exposes only event identity/time/source/actor, action, and the
three tuple fields. It supports bounded sequence pagination and metadata
filters. A missing or unreadable database produces a diagnostic without
creating local state. A malformed matching event is reported as a bounded
invalid-entry diagnostic and never exposes its raw or partially parsed payload.

Transport surfaces may project this read model, but inspection never mutates a
grant, imports plugin code, invokes a provider, reserves idempotency, or creates
jobs, runs, or moves.

## Promptability And Recovery

Promptability is a conservative read-only classification over trusted
permission, routing, and preflight facts. It is not a second permission system
and never grants authority. A denial is promptable only when the caller and
capability are admitted identities, exact selected provider/risk metadata is
known, the caller is active and declares the capability, the effective grant is
absent or revoked, the denial is the bounded high-risk grant-required case, and
all source/runtime/database diagnostics are clean. Missing or
security-significant unknown facts make the result `not_promptable`.

Prompt and diagnostic output is metadata-only. It must not echo request or
response payloads, event JSON, headers, authority or handoff tokens,
idempotency keys, source roots, implementation names, local paths, tracebacks,
environment data, settings values, or secrets. Selected provider identity is
explanatory context and does not alter the generic grant key.

Promptability is a sensitive read even though it is non-mutating. A local HTTP
projection must verify the host-owned command authority before database access,
query parsing that could echo input, or promptability evaluation. Rejection is
bounded and must not reveal query values or internal diagnostics. CLI and Web
Shell projections may expose the same read model only through their separately
trusted composition boundaries.

The implemented recovery subject is intentionally fixed:

```text
caller:     ai.branespace.system.permission_gate_probe_caller
capability: system.permission_gate_probe.observe
risk:       high
route:      host-selected, never request-selected
```

Recovery first recomputes current promptability and rejects any subject drift,
ambiguity, diagnostic failure, active grant, or non-promptable state. A
successful recovery delegates to the existing grant lifecycle; it does not
write SQL directly or create another permission ledger. The generic grant and
revoke commands remain CLI-only. Any other surface reaching the fixed recovery
service requires its own admitted command authority.

Recovery does not approve, retry, or replay the denied request. It creates no
request or response envelope, invocation trace, idempotency reservation,
provider call, prompt event, job, run, move, brane, relation, setting, secret,
or lifecycle transition other than the grant transition itself. The user must
initiate the original operation again through its normal authority path.

## Consequences

Permission intent, effective policy, current state, audit history, and recovery
remain distinct but composable. A grant can be reversed without destroying
history, and a denial can be explained without retaining sensitive request
content.

The tradeoff is a deliberately narrow generic grant. Provider-specific or
operation-specific authority requires a separate typed schema, and general
browser permission management is not implied by the fixed recovery proof.
