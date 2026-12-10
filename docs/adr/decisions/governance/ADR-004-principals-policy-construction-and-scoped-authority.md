# ADR-004: Principals, Capability Policy Pipeline, Construction Operators, and Scoped Authority

Date: 2026-12-09

## Status

Accepted

Consolidates offline-first principals and private security spaces, external OIDC identity
linking and post-restore authority reconfirmation, outer command-origin admission, the four-phase
capability routing and permission pipeline, digest-scoped conjunctive grants, the synchronous
invocation membrane, and sealed information-construction operator flows. Cross-references refer
to the consolidated `ADR-001` through `ADR-020` decision corpus.

## Context

Every meaningful effect in Branespace—reading or mutating private resources, invoking models or
tools, disclosing conversation context, transforming candidate content, or actuating local or
physical systems—requires explicit, auditable authority across offline personal nodes and multi-
principal managed deployments (`ADR-016`). Fragmenting identity, origin checks, provider routing,
generic grants, parameterized digest-scoped grants, invocation tracing, and construction
pipelines across eight separate documents obscured how these gates compose conjunctively before
any effect executes.

## Decision

### 1. Offline-First Principals, Private Security Spaces, OIDC Linking, and Post-Restore Reconfirmation

Every personal Core home initializes offline—without contacting any external identity service—by
idempotently creating a stable UUIDv4 `kernel.identity.principal.v1` brane, a
`kernel.identity.private_space.v1` brane, their `kernel.identity.owns_private_space.v1` relation,
and `kernel.identity.local_initialized.v1` (`ADR-001`). A security space is a canonical authority
boundary, never a disposable Shell layout (`ADR-017`). Event `actor_id` attribution, transport
bearers, browser bindings, calling plugins, enrolled executor nodes, deployment administrators,
and resource owners remain distinct identities: caller-supplied headers or tokens never select a
principal, and managed administrators are never ambient readers of private spaces.

Optional external identity (`braneID` or enterprise OIDC) binds via protocol-verified
`ExternalIdentityKey(context_id, issuer, subject)` with exact case-sensitive `subject` matching—
never database case-folding, email, username, pairwise cross-client merging, or cross-issuer
inference (OIDC ID tokens identify login only and are never API bearers, and a "trusted LAN"
never substitutes for authentication or TLS). External OIDC issuers and memberships are operator-
admitted (`ADR-016`); plugins, agents, and first-login claims cannot enroll issuers or self-
provision memberships, and unlinking or rotating external identity preserves principal identity
and owned resources without cascade deletion or implicit personal-to-enterprise merging. Identity
(accounts, credentials, recovery tokens, signing keys), Core (principals, private spaces,
resource authority), and Registry (publisher rights; `ADR-006`) remain strictly separated
boundaries (`ADR-001` §3): signup/recovery flows never disclose account existence or auto-replay
uncertain transactional mail.

Protected aggregates bind `PrincipalScope(principal_id, private_space_id)` via
`kernel.identity.owns_resource.v1` (`ADR-007`, `ADR-008`, `ADR-010`, `ADR-014`, `ADR-020`). Scope
verification precedes every read, list, graph traversal, event query, search, stream, export, and
model-context build,
including read-only `managed.http` queries (content-free `ADR-010` deletion tombstones authorize
only prior-receipt lookup and pending cleanup, never content read or restoration). **Resource
ownership and capability grants are strictly conjunctive**: in `0.1.0`, generic and scoped
capability grants are instance-level policy (per-teammate grant overrides remain a future
enterprise extension), so a plugin grant never authorizes cross-principal data access, and owning
a resource never bypasses capability, egress, or credential policy. Keep `PrincipalScope` and
`ExternalIdentityKey` transport-neutral so personal nodes, enrolled managed nodes (`ADR-016`),
future browser-direct enterprise cloud-VM sessions, and offloaded compute sandboxes (`ADR-015`)
share one principal/space authority model without conflating executor hosts with human principals.

After a same-deployment Core restoration (`ADR-001` §8), principals and resource ownership
survive, but restored memberships and execution grants are historical evidence only: operators
must explicitly reconfirm active memberships and execution grants in the new history (`sequence >
transition_sequence`; already-active historical rows or idempotent no-ops cannot prove
reconfirmation), human API tokens must carry `iat > cutover_iat`, and nodes or managed contexts
require fresh enrollment without auto-transferring queued dispatches or Resume arms. Core
restoration never rewinds Identity; independent same-deployment Identity restoration keeps
admission closed during reconciliation and client repair, retires sessions, one-time tokens,
consents, and signing keys, and retains passwords only against out-of-band current-state proof.

### 2. Deterministic Outer Command Admission and Host-Authored Origins

Named outer mutations pass through pure `CommandPolicy(CommandDescriptor(name, allowed_origins))`
before any home/database write, transaction, event/brane/Job/Run/Move creation, runtime load, or
external effect. Unknown commands and unlisted origins deny non-mutatingly by default (`managed.http`
exposes only explicitly admitted per-command descriptors, never wholesale local commands); an
`allow` decision authorizes one attempt only (never acting as a bearer token, capability grant,
or generic `kernel.command.executed` event).

`command_origin` is host-composed metadata across the closed set of admitted surfaces—`local.cli`,
`local.http`, `managed.http`, `remote.channel` (`ADR-016`), and closed internal host maintenance
or query origins (`ADR-012`)—never chosen by request bodies, browser scripts, or plugins (there
is no `plugin.runtime` command origin, and surface initiators are never fabricated as fake plugin
IDs in permission tables). Bound child model or embedding calls inherit and verify parent
`command_origin` as provenance without maintaining duplicate surface allowlists.

### 3. Four-Phase Capability Pipeline and Generic Grant Lifecycle

Capability resolution separates four deterministic phases over the selected Core database
(`ADR-001`) and sealed process-local runtime registry (`ADR-002`):

1. **Activation dependency satisfiability:** manifest-only fixed-point elimination over enabled
   candidates without importing code, selecting routes, or consulting grants (`ADR-006`).
2. **Deterministic provider routing:** `CapabilityRoutePolicy` over active descriptors returns
   `none | selected | ambiguous | invalid_provider | capability_mismatch`. Multiple active
   providers without an explicit admitted selector return `ambiguous`—never load-order, lexical,
   first-wins, or silent fan-out selection.
3. **Selected-provider permission admission:** `PermissionBroker` returns `PermissionDecision`
   requiring an active caller, declared `capabilities.requires` intent, an active selected
   provider descriptor, and an effective `active` grant for every non-`low` risk class (projected
   by capability admission inspection as `admitted | denied | not_routed | unavailable`, failing
   closed on uncertainty). Effective risk comes exclusively from the registered provider
   descriptor across the eight-value closed `RiskClass` enum: `low | medium | high | critical |
   physical.observe | physical.simulate | physical.actuate | physical.emergency_stop`. Caller
   input never lowers risk; `0.1.0` broker evaluation gates all non-`low` risk classes uniformly,
   while `AGENTS.md` and domain policies reserve stricter operational authority discipline for
   `physical.actuate` than ordinary software automation.
4. **Read-only handler-aware preflight:** reports `ready | handler_missing | command_denied |
   not_routed | admission_denied | unavailable` (`handler_missing` is execution unavailability,
   not a permission prompt, and `ready` is never a transferable execution lease; `ADR-014`'s
   fixed-`critical` providerless `agent.run.tool_use` host gate validates active Engine, context,
   and worker compatibility rather than a provider descriptor).

Generic grants (`caller_plugin_id`, `capability_name`, `risk_class`) follow the event-backed
`missing -> active <-> revoked` state machine (`kernel.permission.granted` /
`kernel.permission.revoked`, retaining revoked rows without hard deletes and treating repeat
transitions as eventless idempotent no-ops; pre-admission HTTP origin or permission denials remain
strictly non-mutating with zero idempotency reservations, traces, or events). Generic grant and
revoke commands admit `local.cli` only, while conservative metadata-only promptability queries
(requiring pre-parse authority on `local.http`) and fixed system-gate recovery (`local.cli` and
`local.http`) delegate to the grant lifecycle without echoing payloads or replaying denied
requests.

### 4. Digest-Scoped Parameterized Authority and Synchronous Invocation Membrane

Capabilities whose risk, data egress, or cost depends on concrete provider, model, vector-space,
connection, resource, or tool targets require **`ScopedPermissionGrant`** records binding
`(caller_plugin_id, capability_name, risk_class, authority_scope_schema_id,
authority_scope_digest)` via `kernel.permission.scoped_granted` / `scoped_revoked` (`ADR-007`,
`ADR-009`, `ADR-010`, `ADR-011`, `ADR-014`, `ADR-015`, `ADR-020`). `authority_scope_digest` is
computed over the frozen scope mapping via deterministic sorted-key compact ASCII JSON
(`json.dumps(..., allow_nan=False, separators=(",", ":"), sort_keys=True)` UTF-8 SHA-256,
distinct from `ADR-002`'s `branespace.canonical_json.v1`)—requiring exact digest equality with
zero wildcards, model-family aliases, or unscoped fallbacks.

For scoped model, embedding, media, and search invocations (`ADR-009`, `ADR-014`), trusted host
operations derive scope attributes (including conservative `local_process` vs.
`external_provider` / `delegated` egress—rejecting caller-supplied raw scope JSON, digests, or
egress labels, and never letting custom base URLs downgrade `cloud_api -> external_provider` or
`composite_model -> delegated`—plus `connection_type_id` provenance rather than secret access)
from active runtime descriptors and verify authority **before** semantic request validation so
unauthorized callers gain no validation oracle. Single-hop composite delegation (`ADR-009`—
requiring dual-subject scoped grants where the outer caller holds both primary and downstream
scopes and the delegator holds the downstream scope), conversation-context egress (`ADR-010`),
artifact disclosure (`ADR-007`), tool leaves (`ADR-014`), and direct operator one-shot policies
compose conjunctively without widening leaf grants. Owned claim writers commit metadata-only
`started` intent alongside fresh exit-authority reads (`ADR-001` §5.3) before creating secret-
capable contexts (`ADR-005`) or dispatching effects, followed by one metadata-only terminal fact
(`payload_persisted=false`, `response_data_persisted=false`; `usage_summary` remains `{}` while
optional token metrics flow separately through `ADR-003`).

Generic synchronous invocations wrap finite JSON payloads in immutable request/response envelopes,
revalidate admission immediately before handler entry, revoke operation-scoped contexts in
`finally`, scan provider outputs and live activity for any revealed secret value (`ADR-005`—
rejecting leaked outputs as `response_invalid` and discarding leaked live activity as
`outcome_unknown` when external dispatch uncertainty applies or `provider_failed` otherwise),
collapse arbitrary exceptions to sanitized `provider_failed` (or `outcome_unknown` if external
dispatch may have occurred; only exact `ADR-002` `CapabilityProviderFailure` carries a closed
failure code), and append metadata-only `kernel.capability.invocation.traced` without reinvoking
providers if tracing fails. Dedicated lifecycle-bound capabilities (such as OAuth effects, Memory
operations, domain records, relevance, agent tools, media/search, channels, schedules, routing,
and compaction) bypass generic invocation in favor of their stricter domain orchestrators.

### 5. Sealed Information-Construction Flows and `construction.transform`

The kernel mediates bounded, payload-blind, linear one-shot construction flows:

```text
sealed plan -> source X0 -> endomorphic stages O1..On (0..32) -> mandatory host gate -> atomic one-use sink
```

Intermediate candidate generations `Xi` are immutable transient values—never branes, durable
events, or canonical truth. Before reading `X0`, the coordinator seals exact stage ordinals,
provider/plugin IDs, `high` risk, activated manifest digests, `ADR-006` runtime artifact
revisions and sidecars, `ADR-002` contract digests, configuration commitments, mandatory host
gate, and destination sink. Revealing `Xi` to a stage is itself a disclosure check: authority and
runtime currentness are revalidated before every stage, gate, and sink, and any drift, stage
failure, invalid output, `require_approval`, or uncertainty withholds the entire flow—never
falling back to raw `X0` or an earlier `Xi`, never retrying automatically, and preserving
`outcome_unknown` if a sink effect may have occurred.

`construction.transform` is a reserved fixed-`high`-risk marker registered solely via
`provide_construction_operator` (rejected by generic capability registration and generic CLI/HTTP
invocation), binding one synchronous contextless frozen-mapping handler to an endomorphic
`ADR-002` contract package whose closed request and response JSON schemas have distinct IDs and
identical normalized schema bodies (distinct from `ADR-020`'s dedicated response-construction
capability; an ordinary grant for `construction.transform` never confers candidate-reveal
authority outside an explicitly sealed construction plan). The local envelope projection command
(`kernel.construction_flows.construct_exact_subject`) admits `local.cli` (`local.node.operator`)
only before discovery, validates a `<= 1,048,576`-byte `branespace.canonical_json.v1` stdin
`construction.exact_subject_request.v1` command (`<= 1,048,832`-byte
`construction.subject_envelope.v1` after the fixed `+256`-byte schema-ID swap allowance) across
`0..32` explicit ordered provider IDs (preserving duplicates), and writes `released` envelopes to
stdout only after clean runtime shutdown and output-quarantine restoration.

## Consequences

Offline-first local ownership, OIDC/managed security spaces, host-authored surface origins,
deterministic routing, generic and digest-scoped grants, secret-leak barriers, and sealed
construction pipelines compose into one conjunctive authority architecture across all five SQL
engines. Consequently, callers face explicit fail-closed ambiguity, digest-exact scoped grants,
and mandatory post-restore grant reconfirmation rather than implicit wildcards or ambient admin
access.
