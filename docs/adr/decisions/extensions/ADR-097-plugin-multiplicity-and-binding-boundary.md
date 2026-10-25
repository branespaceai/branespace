# ADR-097: Plugin Multiplicity, Profiles, And Operation Binding Boundary

Date: 2026-07-06

## Status

Accepted

Amended in place on the owner's implementation instruction, 2026-10-25,
for explicitly Profile-bound shared compaction under ADR-095/071; see below.

Amended by ADR-171 on 2026-10-01 for plugin-owned pre-execution selection from
an exact saved Profile candidate set. The plugin proposes an alias; host
admission still produces the operation plan. No ambient downstream routing,
registry discovery, inferred permission or active-Run substitution is added.

Amended by ADR-171 on 2026-10-15 for bounded initial classifier setup: trusted
setup may save an authored default or the exact saved Basic Inference default
only when router settings are absent. This does not select an operation or grant
authority; later user settings and exact operation binding remain authoritative.

Clarified on 2026-07-14 for direct surface initiation and plugin-contributed
operation UI.

## Context

Users may install and enable several plugins for the same broad purpose:
multiple agent engines, model providers, memory strategies, computer-resource
providers, context components, verifiers, surfaces, channels, or device
controllers. That overlap is valid and must not make plugin activation fail.

At the same time, enablement must not grant ambient influence over prompts,
provider requests, tools, runtime state, policy decisions, or physical
resources. Headless and autonomous operations need the same deterministic
selection discipline as human-driven surfaces.

## Decision

branespace separates three concepts:

```text
installed and enabled multiplicity = available possibilities
binding profile                   = intended composition policy
operation binding plan            = exact resolved participation
```

Plugin activation is availability, not selection. A profile is configuration,
not execution or permission. Every authoritative or exclusive operation must
resolve a deterministic operation plan before side effects begin.
ADR-171 separately permits one-time initial classifier configuration during
trusted setup; activation alone still grants no execution or model authority.

## Available Multiplicity

Overlapping installed, enabled, activated, or source-declared plugins may
coexist. Availability says only that a candidate may be considered after its
source package, lifecycle state, runtime provider identity, compatibility, and
policy are validated.

Availability does not:

- select a participant;
- order middleware;
- grant a capability or secret;
- authorize data reveal or egress;
- allow route overrides;
- permit direct plugin-to-plugin calls;
- make source declarations executable.

Source compatibility remains inert under ADR-117. Exact runtime provider
identity sidecars remain host-enriched facts under ADR-118. Neither fact
family binds anything by itself. When a governing operation contract opts
into either identity family, its binding must deliberately intersect the
required facts with lifecycle and policy. ADR-118 itself authorizes no binding
enforcement and does not alter existing contract-specific bindings.

## Binding Profiles

A binding profile records durable intended composition for a scope. A caller
may also supply an explicit operation override; that override is a binding
input, not itself a profile. A profile may constrain eligible contracts,
plugins, providers, locality, ordering, cardinality, budgets, privacy/egress
policy, required and optional participants, fallback behavior, or resource
classes.

A profile may express either:

- a closed composition that names exact participants; or
- an open composition rule that admits every candidate satisfying explicit
  compatibility, lifecycle, scope, and policy predicates.

A profile does not load providers, hold runtime handles, invoke plugins, grant
permissions, or prove that its candidates are currently available. Profile
storage and precedence are contract-specific; this ADR accepts no universal
profile table, profile brane, settings key, or global precedence lattice.

## Operation Binding Plans

An operation plan is the exact result of resolving one operation. Depending on
the contract, it identifies:

- the operation and relevant brane, conversation, workspace, run, actor, or
  resource scope;
- exact plugin, provider, capability, and contract identities;
- trusted source-package and runtime-provider identity digests where required;
- participant roles, authority, cardinality, and deterministic order;
- policy, permission, locality, reveal, egress, and resource constraints;
- required omissions, denials, ambiguities, and failure reasons.

The plan is produced by host policy and accepted binding logic, not by a
provider choosing its own downstream route. It authorizes only the current
operation and cannot be retained as ambient authority for a later operation.
Whether a particular contract persists its plan or represents it as a brane is
outside this general ADR.

If a required binding cannot be resolved exactly, execution fails cleanly or
remains pending for explicit choice without authoritative side effects.
Plugin load order, catalog sort order, install time, activation time, and
"only candidate currently present" are not selection policy.

## Open Ordered Middleware

A deterministic binding may itself be an open ordered middleware chain. When
the governing contract and profile say "all compatible enabled middleware",
the resolver may admit every candidate that passes the explicit eligibility
and policy predicates.

This remains deterministic only when the contract or profile also defines a
total order and the operation plan materializes the exact participant set and
order used for that operation. If eligibility or order is unresolved, the
chain is ambiguous and does not execute.

Open membership is not ambient participation:

```text
enabled candidate
-> compatibility and identity validation
-> policy and authority admission
-> deterministic ordered operation plan
-> kernel-mediated invocation
-> trace
```

This model intentionally permits unusual, redundant, experimental, or
semantically poor plugin combinations when they are compatible and policy
allows them. The kernel enforces contracts, authority, ordering, isolation,
and traceability; it does not impose a product-quality opinion about a user's
chosen middleware river.

## Composition And Authority

Contracts may use these composition modes when their concrete protocol needs
them:

- `singleton`: exactly one participant for the scope;
- `routed`: one participant selected per operation from many available;
- `pipeline`: an ordered transformation or policy chain;
- `fan_in`: many contributors merged by a later bound stage;
- `fan_out`: one request independently sent to many participants;
- `ensemble`: many results resolved by a bound aggregator or arbiter;
- `observer`: non-owning observation and derived output;
- `sidecar`: optional bounded enrichment without final authority;
- `exclusive`: one lease holder for a resource or actuation scope.

Multiplicity is separate from risk and authority. A participant may be
contributory, observational, advisory, authoritative, or exclusive. Additive
facts and observations are preferred, but authority-bearing decisions such as
final context, provider route, write-capable tool use, deletion, external
send, spending, or device actuation require explicit coordination and policy.

Many contributors or observers are not ambiguous when the operation has a
deterministic merge or observation rule. Multiple singleton candidates, an
unordered pipeline, an unbound arbiter, or competing exclusive owners are
ambiguous.

## No Ambient Injection

No plugin may mutate another plugin's prompt, request, runtime state, tool
list, memory, policy result, or resource merely because it is enabled. Plugins
communicate through accepted kernel-mediated contracts and durable facts:

```text
plugin proposes
policy constrains
binding coordinates
bound authority decides
trace records
```

Surface selection may supply an explicit operation choice, but surfaces do not
replace binding for scheduled, background, remote, agent-to-agent, or device
operations.

A trusted direct surface may submit exact role selections for one current
operation without becoming a plugin caller. The host still validates those
selections against one sealed runtime generation and records the resulting
binding. Plugin-contributed UI may propose compatible choices to the trusted
shell, but enablement alone never selects a provider and UI code never receives
ambient provider discovery or invocation authority.

## Agent Binding Clarification

ADR-116's `agent.run.binding.v1` is one concrete contract-specific operation
binding: an exact agent provider plus an exact, different-plugin terminal
model provider and model. It does not establish a generic resolver.

For agent runs, a finite set of exact typed role bindings prevents ambient
provider discovery and authority growth. "Finite" describes the bound role
and authority set for one operation; it does not prescribe a fixed number of
moves, a static action graph, or a kernel-owned agent loop. Subject to its
accepted profile and authority, the bound agent-engine plugin owns dynamic
continuation and termination.

## Consequences

Users can compose multiple implementations without turning enablement into
ambient execution. Closed selection and open middleware are both valid forms
of deterministic binding. The cost is explicit: every effect-bearing contract
must define enough compatibility, ordering, authority, ambiguity, and trace
semantics for its operation plan instead of relying on hidden defaults.

### Profile-bound context compaction (2026-10-25)

Basic Inference and Agent Profiles may select one exact `context.compact.v1`
provider. That saved selection participates in the Profile revision, dependency
currentness and operation plan. Under ADR-171's 2026-10-25 amendment a routing
Profile independently selects classifier context preparation; its destination
then prepares its own context under the destination Profile's compaction role. An opaque
model alias remains qualified by its actual provider and connection. No ambient
compactor discovery, substitution or additional model destination is admitted.

The compaction provider's model child needs its own exact model-inference grant;
selecting the role does not copy the Engine's grant. Review identifies source
disclosure, summarization destination and selected-database retention. Module
settings own the explicit unknown-capacity fallback and qualified overrides.
The source-retention grant uses `context.compact.authority_scope.v1`, binding the
saved Profile revision, exact compactor release, summary destination
scope and canonical message/settled-tool source policy. A broad capability grant
cannot replace it. Basic Inference and Agent permission reviews derive the same
scope; Basic mutations carry the reviewed digest, while Agent mutations consume
their existing exact requirement snapshot. Both recheck current configuration
inside the grant transaction. Revocation prevents subsequent preparation or use.
A Profile without a compaction role cannot silently truncate its input or acquire
a summarizer. Changed role, model, connection or settings invalidates preparation.

ADR-095 owns strategy/custody; ADR-071 owns capacity and measurement. Existing LOS
construction is a separate role and cannot supply implicit compaction authority.

Operational compactor settings (capacity assumptions, accounting margins, response
reserves and reduction targets) bind prepared-request currentness, not additional
consent. They cannot change the source-access, recipient, retention or strategy
rights encoded in the exact grant. Changing them invalidates in-flight preparation
and cached-generation compatibility, but does not prompt again for unchanged
rights. Changed Profile strategy, source access, release or destination requires
an updated exact review. This distinction is part of the owner-approved
2026-10-25 cutover; it is not permission to broaden scoped-grant matching.
