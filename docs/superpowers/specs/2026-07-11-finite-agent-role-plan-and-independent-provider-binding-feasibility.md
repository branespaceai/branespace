# Finite Agent Role Plan And Independent Provider Binding Feasibility

Date: 2026-07-11

## Status

Completed deep feasibility and consistency audit. Retained as design history,
not as a recommended implementation plan.

Authority: Non-authoritative historical design evidence. Accepted ADRs govern;
this file grants no implementation or production authority.

Governing ADRs: None. Proposed ADR-119 carries forward only the exact
same-owner connection-binding subset described below.

An entropy-reduction review on 2026-07-11 rejected promotion of this document's
generalized static-admission design. Proposed ADR-119 now carries forward only
the demonstrated exact same-owner connection-binding subset in
`2026-07-11-exact-operation-connection-binding-boundary.md`. It deliberately
defers the engine bridge, static admission lifecycle, trust registry, role
plan, budget, observation, dual-authority, and durable bundle designs explored
here. Where details differ, proposed ADR-119 governs review, but neither
document grants implementation authority while the ADR remains Proposed.

This document is not an accepted architecture decision and grants no
implementation or production authority. ADR-078, ADR-097, ADR-116, ADR-117,
and ADR-118 remain authoritative. The closed
`agent.run.single_move.model_only.v1` proof remains unchanged.

This document proposes a candidate resolution for the second architecture-
design item in
`2026-07-11-dynamic-agent-run-session-feasibility.md`: finite role planning,
independent memory and computer-resource providers, composed authority,
budgets, explicit connection selection, and frontend binding boundaries. It
does not accept the dynamic agent-run protocol, memory contracts,
computer-resource contracts, a product surface, or any concrete provider.

## Proposed Direction

The next general agent runtime should use five separate host concepts:

```text
agent provider role requirements
-> host-owned selection intent
-> exact operation-scoped role plan
-> dual-subject authority and budget admission
-> finite revocable runtime roles
```

These concepts must not collapse into one request object.

The role plan bounds one admitted operation's future authority surface. Static
admission does not create a Run. A later dynamic protocol may consume it into
one Run without letting the plan describe the engine's algorithm, predict the
number of Moves, or require the engine to use every bound role. A role can be
used zero, one, or multiple times only when that future execution profile,
role contract, plan budget, and policy all permit the behavior.

Memory and computer resources remain independent plugin families. An agentic
engine may consume their accepted public contracts through bound roles, but it
must not own their provider registries, credentials, configuration, storage,
allocation, or lifecycle.

The first normative follow-up should be one consolidated ADR and companion,
not separate ADRs for roles, budgets, frontend selection, and connections.
This boundary is new behavior rather than a clarification, so silently
rewriting ADR-097 or ADR-116 would erase decision history. The new ADR should
amend the affected decisions explicitly while keeping the number of new ADRs
to one.

## Verified Baseline

The accepted Core baseline for this audit is:

```text
8f45ef3cce29c9d7ac791fb6ad331194e4eae87a
```

At that revision:

- ADR-116's dedicated `agent.run` proof binds one exact agent provider and one
  exact terminal model provider;
- its restricted controller permits exactly one model attempt because that is
  the proof profile's closed cardinality;
- ADR-117 provides exact source capability-contract packages, provider
  compatibility references, and consumer requirements;
- ADR-118 provides host-derived activated runtime artifact revisions and
  exact provider contract sidecars;
- provider sidecars are identity claims, not semantic conformance proof,
  trust, routing, authority, or binding;
- the generic `CapabilityBindingPlan` is inspection-oriented and too weak for
  authoritative agent role composition; and
- ADR-078 runtime contexts can resolve only the selected provider plugin's
  global-default connection by connection type.

The current external agentic-engine release is useful interoperability
evidence but not a Core contract. Its private memory input seam and
`ComputerResourceProvider` registry prove that adapters are feasible. Their
raw `memory_items`, backend aliases, filesystem paths, and provider registry
must not become kernel contracts or caller-authored authority.

## Terms And Ownership

### Agent provider role requirement

An agent provider role requirement is an artifact-bound declaration of the
finite role slots one exact `agent.run` provider can consume under one exact
host-visible execution profile.

It describes compatibility and cardinality ceilings. It does not select a
provider, grant authority, create a Run, or encode the engine loop.

### Selection intent

Selection intent is host-owned configuration or an explicit trusted local
operation choice. It can express which provider, connection, or resource
configuration the user wants for a role slot.

Selection intent is not authority and is not sent inside the agent goal. A
profile may be durable later, but profile persistence and precedence are not
accepted here.

### Role plan

A role plan is the deterministic, immutable, operation-scoped resolution of a
finite set of delegated role bindings. The enclosing operation binding selects
the exact agent provider.

The plan contains identity and policy metadata only. It contains no goal,
prompt, memory content, provider secret, raw connection settings, command
body, model output, process output, or checkpoint content.

### Admission specification and bundle

The admission specification canonically combines the operation binding, role
plan, budget envelope, observation policy, selected-contract evidence,
connection bindings, and host-owned configuration identities. Its digest is
computed before permission lookup and is the stable object authorized by the
original caller.

The final admission bundle adds the exact caller and engine grant records or
revisions that admitted that specification. It is recorded atomically before
execution. This two-stage shape avoids a digest cycle: grants bind the
admission-specification digest, while the final bundle records those grants and
all complete constituent payloads or exact durably retained references.

### Runtime role

A runtime role is a host-materialized attenuation of one accepted role binding.
It may be represented later as a proposal target or a revocable handle. It is
not a durable grant, service locator, provider registry, or generic capability
router.

### Resource configuration

A resource configuration is a host-managed reference to provider-specific
setup such as a Docker context and image policy, an E2B template, an Azure
subscription and VM template, or a local-host execution policy.

It is distinct from a configured account connection, an allocated resource
instance, and an operation lease.

## Proposed Separation

The normative follow-up should preserve these distinctions unless it explicitly
rejects one with a safer accepted replacement:

```text
source package       != runtime provider sidecar
availability         != selection
selection intent     != operation role plan
role plan            != authority
admission spec       != admitted bundle
authority            != runtime handle
connection           != resource configuration
resource config      != allocated instance
allocated instance   != operation lease
engine checkpoint    != shared memory
provider claim       != verified isolation guarantee
```

This design treats merging one of these pairs as a hidden-authority or
uninspectable-state risk that the acceptance matrix must address.

## Agent Provider Role Requirements

The host cannot safely bind arbitrary roles merely because an engine plugin
requires a capability. Different agent providers in one plugin release may
support different slots, cardinalities, or contract versions. The next
normative design therefore needs an agent-provider-specific role-requirement
descriptor published atomically with the provider's existing runtime
contribution.

Conceptually, one descriptor needs:

```text
agent provider id and plugin id
exact accepted agent engine/runtime contract identity
activated manifest digest
host-derived runtime artifact revision
execution profile id
role-plan schema id
finite role-slot declarations
descriptor digest
```

Each role slot needs:

```text
slot id
required capability name
accepted exact capability-contract packages
minimum bindings
maximum bindings
whether one concrete provider may fill multiple bindings
```

Role reuse is not a provider-declared permission. The accepted execution
profile, exact role contract, operation budget, and host policy decide whether
one bound role may be invoked more than once.

There is not yet an exact general engine contract to reference. ADR-117's
package format has one request and one response schema, while ADR-116
deliberately separates the provider-facing result from the public
`agent.run` response. The normative follow-up must choose explicitly between:

- a distinct versioned engine protocol capability plus a public `agent.run`
  operation contract; or
- an extension that can represent both membranes without treating them as the
  same schema.

An `agent.run` sidecar cannot be honest until that decision and exact package
exist. The current proof-specific provider result and public response must not
be collapsed merely to fit ADR-117's present package shape.

Disposition in the superseded ADR-119 draft: use a separate future
`agent.engine.protocol` capability package behind a public `agent.run` facade
without extending ADR-117. The reduced ADR-119 rejected that reservation and
leaves the dynamic exchange unnamed until its concrete protocol is designed.

The normative schema must use closed fields, bounded strings, bounded counts,
canonical ordering, canonical JSON, and a chained digest. The exact limits and
golden vectors belong in the companion acceptance matrix.

The descriptor may narrow the plugin release's source
`capabilities.contract_requirements`; it cannot widen them. Every accepted
package in a role slot must already be an exact package accepted by the
provider plugin's source requirement for that capability.

The descriptor must not contain:

- provider selections;
- connection ids;
- resource configuration;
- budgets chosen for one Run;
- prompt or goal fields;
- provider-specific request fields;
- Python classes or import paths for memory or computer providers;
- a step count, expected Move sequence, loop name, or termination algorithm;
- a wildcard capability name or contract version range; or
- a callback that executes during binding.

Slot ids may be engine-provider-specific because different harnesses may expose
different semantic roles. Capability and package identity provide the stable
type. Switching engines may require remapping a saved profile to the new
provider's slots; it must never silently map by load order or a guessed alias.

## Host-Owned Selection Intent

The first accepted resolver should accept only an explicit, complete trusted
local selection. It should not implement a precedence lattice yet.

An operation selection identifies:

- the exact original caller plugin;
- one exact agent provider;
- one exact execution profile supported by that provider;
- zero or more concrete bindings for each declared role slot;
- an exact provider id for every concrete role binding;
- an exact contract sidecar and host profile for every selected provider;
- host-managed connection and resource-configuration references where needed;
- the closed capability-specific authority input needed by the host resolver,
  such as the requested model id for `model.infer`;
- a finite budget envelope; and
- result-disclosure choices only from the contract and policy-permitted set.

Disposition in the superseded ADR-119 draft: these fields form one bounded canonical
`agent.run.admission_selection.v1` payload embedded in the durable admission
specification. It accepts no opaque authority scope or digest.

Required slots must meet their declared minimum. No slot may exceed its
declared maximum. Optional unselected slots produce no runtime role. Ambiguity
blocks execution; one available provider is not an implicit selection.

The selection must not be accepted from:

- the agent goal or metadata;
- a model response or tool call;
- provider-private settings;
- environment variables interpreted by the engine;
- active-provider enumeration performed by the engine;
- provider load order;
- a global connection default inferred after the plan was authorized; or
- an unversioned frontend object reused after runtime or policy drift.

Future host-owned profiles may record reusable selection intent. A profile may
constrain or name providers, connections, and configurations, but it still
does not grant permission. Profile persistence, scope precedence, portability,
and brane identity require a later accepted slice.

## Exact Operation Role Plan

The role plan should be contract-specific to `agent.run`; it must not become a
generic kernel `BindingPlan` resolver by convenience.

The exact operation binding and role plan are separate closed payloads. The
operation binding conceptually contains:

```text
schema id and version
execution profile id
original caller plugin id
agent provider binding
agent provider role-requirement descriptor digest
selected-contract evidence digest
trust-policy revision and decision digest
role-plan identity and digest
budget-envelope identity and digest
observation-policy digest
operation-binding digest protocol
```

The agent provider binding needs:

```text
provider id and plugin id
accepted agent engine/runtime contract identity and digest
activated manifest digest
runtime artifact revision
effective risk
```

The role plan itself contains only a bounded, canonically ordered collection
of concrete role bindings plus its schema and digest protocol. It does not
contain the caller, engine provider, budget values, expected Move count,
invocation count, sequence, graph edges, retries, candidates, defaults, or
resolution diagnostics.

Every concrete role binding needs:

```text
operation-local role id
provider-declared slot id
versioned profile-recognized role type
profile-approved multiplicity (`routed` only for the first executable profile)
capability name
exact contract steward, id, and digest
provider id and provider plugin id
activated manifest digest
runtime artifact revision
provider contract sidecar identity
effective risk
role authority-basis schema id and digest, excluding operation/grant identity
zero or more named connection-slot bindings, each with exact connection id,
  connection type/declaration digest, connection-revision digest, allowed
  secret-requirement digest, and connection-binding digest
optional host-owned configuration reference and digest
observation-policy identity and digest
```

The role id is a unique operation-local alias selected by the host. It is not a
provider id and cannot carry authority by itself. Concrete role bindings are
canonically sorted by role id. Duplicate role ids are invalid. Reusing one
provider in multiple roles is permitted only when the provider requirement,
contract, policy, and independent role scopes allow it.

For the first executable general profile, every delegated role provider plugin
should be different from the selected agent provider plugin. Otherwise the
engine can use private same-plugin code while presenting the action as a
kernel-mediated role. One distinct delegated provider may fill several exact
roles when the plan shows each scope. Same-plugin delegated roles require a
later explicit decision and must not be inferred from separate provider ids.

The first profile should also bind only providers whose complete effect is
described by the selected role contract. A provider with an undeclared
downstream requirement, hidden composite route, or private recursive dispatch
is ineligible. Later nested composition needs its own finite subplan,
authority, budgets, and provenance.

Human-readable names, descriptions, icons, readiness prose, and provider
diagnostics do not participate in the authority digest. They may change
without changing authority and must not be used as identity.

The role plan contains only bindings that resolved. Required or optional
omissions and ambiguity reasons belong in bounded resolution diagnostics, not
as executable placeholder roles.

## Operation-Scoped Contract Intersection

The caller-to-agent edge and engine-to-role edges need separate intersections.
They must not be collapsed into one generic provider check.

### Caller to agent operation

The resolver must prove:

```text
original caller is runtime-active
AND caller source manifest declares requires: agent.run
AND caller accepts the exact public agent contract when that package exists
AND trusted exact public agent package
AND selected agent provider plugin source compatibility reference
AND selected agent provider runtime sidecar
AND selected agent provider activated manifest/runtime artifact revision
AND exact active agent provider descriptor and context-aware handler
AND exact agent-provider role-requirement descriptor
AND original-caller policy, plan authority, risk, disclosure, and budget
```

This preserves ADR-116's active-caller and declared-requirement gate. A scoped
grant cannot make an inactive caller or a caller with no declared `agent.run`
dependency eligible.

### Engine to delegated role

For every delegated role provider, the resolver must prove:

```text
trusted exact source package
AND selected agent plugin is runtime-active
AND selected agent plugin declares the required role capability
AND selected agent plugin exact consumer contract requirement
AND agent-provider role requirement for that slot
AND provider plugin source compatibility reference
AND exact provider runtime sidecar
AND activated manifest digest
AND host-derived runtime artifact revision
AND exact active provider descriptor and handler
AND connection/configuration eligibility when applicable
AND policy, authority, risk, disclosure, and budget admission
```

The resolver must use one immutable runtime/source snapshot. It must not join
records loaded from different generations.

The current runtime result is not yet that snapshot. It retains active
providers, activated manifest digests, runtime artifact revisions, and provider
sidecars, but the capability-contract catalog used during loading is transient.
The returned generation does not retain the exact package bodies, consumer
requirements, provider source references, source provenance, or a trust-policy
decision needed for authoritative intersection.

Before role planning, Core needs a bounded immutable selected-contract evidence
snapshot tied to the mounted runtime generation. Internally it must retain the
exact selected package/schema data, consumer and provider references, source
manifest provenance, activated identities, and trust-policy revision/evidence
needed to reproduce the decision. Public inspection may expose bounded
identities and reason codes, not schema bodies or private trust-policy data.

The snapshot must be built from verified bounded source records in the same
loading generation. Re-reading source manifests during operation admission
would create a mixed-generation TOCTOU path. Retaining a global catalog-valid
boolean is not a substitute for retaining exact selected evidence.

ADR-118's provider sidecar proves an exact runtime artifact made an exact
package identity claim. It does not prove the implementation behaves according
to the package. Production eligibility still needs release acceptance evidence,
trust policy, and runtime validation around every request and response.

The current repository has no accepted source trust policy for security-
sensitive contract selection. That is a real implementation blocker. Source
root order, the `ai.branespace.core` prefix, a matching steward id, a valid
digest, and repo-local discovery are not sufficient trust rules by themselves.
The normative follow-up must define a narrow host trust input for the exact
package source and release provenance before role-plan enforcement can claim
production safety.

No global `structurally_valid` or `all_references_resolved` catalog boolean may
gate the plan. An unrelated malformed plugin must not deny a valid selected
route. Conversely, an unrelated valid package must not rescue a malformed or
ambiguous selected identity.

The current generic `CapabilityBindingPlan` may remain a read-only diagnostic.
It must not be reused as the authoritative role plan because it does not bind
contract packages, sidecars, runtime artifacts, connections, authority,
budgets, disclosure, or the agent provider requirement.

### Host-readable operational semantics gap

ADR-117's semantic profile is bounded normative prose. Core must not parse that
Markdown to decide effects, retry safety, disclosure, required provenance, or
authority schemas. ADR-118's sidecar adds exact identity only.

Before a general role resolver can execute a role family, the normative design
must provide host-readable semantics for at least:

```text
effect and external-dispatch class
retry and replay safety
request and observation limits
default disclosure and persistence mode
required intent, terminal facts, and provenance relation
capability-specific authority-scope schema
contract-defined connection slots and provider connection-type mapping rules
recoverable and fatal outcome codes
```

That may be a bounded structured companion to a trusted contract package or
contract-specific host code. It must not be provider-supplied executable
validation and must not turn semantic prose into a policy interpreter. The
first implementation may support only exact contract families with explicit
host validators; unsupported packages remain ineligible even if their source
references and sidecars resolve.

## Composed Authority

Authority has two independent subjects.

### Original caller authority

The original caller authorizes one exact composed `agent.run` operation. Its
scope must bind at least:

```text
admission-specification digest
agent provider identity and runtime revision
execution profile
complete role-plan digest
complete budget digest
observation-policy digest
selected-contract evidence and trust-decision digest
```

This proposal follows ADR-116's model-only composition pattern and does not
require the original caller to hold transitive direct grants for every role
capability. Requiring those grants would expose engine implementation
dependencies. A future normative decision could choose a stricter conjunct,
but it must still keep the engine's independent role grant and must show the
caller the complete effective route and risk surface.

### Engine authority

The selected agent provider plugin independently needs exact authority for
every role it may exercise. Each role grant is keyed by:

```text
engine plugin id
operation-local role id and provider-declared slot id
role capability name
effective risk
role authority-basis schema id and digest
admission-specification digest
```

Digest construction must be acyclic. The role plan commits only to each role's
provider/configuration authority basis. The admission specification then
commits to the complete role plan. Caller and engine grant scopes are derived
afterward and bind the admission-specification digest plus the relevant role
basis. The final admission bundle records those grant scopes and records. A
role-plan field must never contain a grant digest that itself contains the
role-plan or admission-specification digest.

If two role bindings use the same capability with different providers,
connections, resource configurations, locality, egress, models, or mounts,
they require distinct scopes. One broad grant cannot be reused as a wildcard.

The engine plugin must also declare the required capability and accepted exact
contract package in its activated source release. A runtime role-requirement
descriptor cannot manufacture a missing source dependency.

### Runtime attenuation

A runtime role is usable only while all durable grants, the role plan, the
runtime generation, selected-contract evidence, trust-policy revision, the
selected provider, and every connection/configuration dependency remain valid.
Revoking either subject's grant, withdrawing source trust, disabling a selected
connection, replacing a plugin release, or invalidating the plan revokes the
role.

The runtime object must be operation-affine, future phase-affine, bounded,
non-serializable, non-copyable where practical, and atomically revoked. A
retained role cannot be used after the host advances or closes its scope.

The host must revalidate the caller-plan grant and all selected engine-role
grants before invoking the engine, after every engine proposal before Move
admission, and immediately before each provider effect. For the first profile,
loss of either authority subject prohibits all further Moves. Partial role
withdrawal and continued execution require later binding-revision semantics.

Provider dispatch is not the final disclosure boundary. Immediately before
every secret reveal, the host must revalidate the exact caller grant, engine
role grant, admission specification, runtime/trust generation, role/provider
revision, connection binding, and operation/phase fence. After a provider
effect returns and canonical facts are recorded, the host must revalidate both
authority subjects plus the observation/content policy immediately before
returning an observation or persisting content. Revocation during an in-flight
effect cannot undo that effect, but it must suppress later secret or result
disclosure and prevent another Move. Metadata-only terminal facts may still be
required to record what occurred.

Effective risk cannot come from the frontend, goal, engine, or invocation
request. Until trusted contract risk floors are accepted, a role must use at
least the active provider descriptor's risk and any higher host policy floor.
Computer execution and mutation-bearing memory roles should be treated as
high risk in their first proof; a provider's lower self-declaration must not
become a downgrade path.

## Later Dynamic Runtime Role Surface

The eventual engine-facing surface may expose a finite collection of bound
role references. A role reference may reveal:

- operation-local role id;
- slot id;
- capability and exact contract/schema identities needed to construct a
  canonical request;
- bounded remaining-attempt information; and
- the contract-defined observation policy.

It does not reveal secrets, raw settings, connection secret refs, provider
registries, other eligible providers, policy internals, host services, durable
stores, or arbitrary routing methods.

Two runtime protocols remain possible:

```text
synchronous role handle:
  exact_bound_role.invoke(canonical_request)

host-driven advance:
  engine returns (role_id, canonical_request)
  host validates and invokes the exact binding
```

This feasibility design does not select between them. The dynamic agent-run
ADR must do so. In either form, no API accepts a capability name, provider id,
plugin id, connection id, or route override at invocation time.

A method such as `invoke_capability(name, provider, payload)` remains
forbidden. A finite role id is safe only because the host already bound its
complete contract, provider, authority, budget, and lifecycle.

## Budget Envelope

Dynamic execution must be finite without predicting its algorithm.

The earlier synchronous-profile candidate considered these meterable facts:

```text
maximum engine advances
maximum total delegated role attempts
maximum attempts per concrete role
maximum canonical request bytes per attempt
maximum canonical observation bytes per attempt
maximum aggregate canonical request bytes
maximum aggregate canonical observation bytes
maximum concurrently active Moves fixed by the profile
```

Disposition in the superseded ADR-119 draft: the static `agent.run.role_budget.v1` keeps
only total/per-role attempt and request/observation byte ceilings. Engine
advance, Move, and concurrency dimensions remain entirely deferred to the
dynamic profile so static admission does not prejudge its interaction model.

The exact envelope must be finite, host-authored, canonically ordered, and have
its own digest. The enclosing operation binding and caller authority scope bind
that budget digest alongside the separate role-plan digest. The aggregate
attempt ceiling may be lower than the sum of per-role ceilings, allowing a later
dynamic profile to enforce it independently. This static decision does not
define dispatch or counter consumption. A role not present in the plan has a
limit of zero.

The static role-plan decision owns only the envelope schema, canonicalization,
host limits, and digest binding. Reservation, consumption, exhaustion, refund,
and commit-uncertainty behavior below belong to the later dynamic-profile
decision.

Budget dimensions that Core cannot prove must not be advertised as enforced.
Model tokens and monetary cost need trusted provider usage facts. Wall-clock
limits need cancellable workers or leases. Child-agent limits need descendant
escrow. Resource cost needs provider facts and conservative reservation.

Reservation rules must be explicit:

1. Reserve an engine-advance unit before invoking the engine.
2. Validate a role proposal before creating a Move.
3. Reserve the role attempt and byte ceilings before provider dispatch.
4. Release a reservation only when Core proves no dispatch occurred.
5. Consume dispatched, failed, timed-out, and outcome-unknown attempts.
6. Never let provider prose or exception type refund a budget.
7. Never reset consumption through a retry or a reconstructed in-process
   controller.

Budget exhaustion in the first synchronous profile is terminal and fail-
closed. Extension, replenishment, or rebinding requires a future quiescent
phase revision and is not accepted here.

## Result Disclosure And Persistence

Request/result schema validation, result size, engine visibility, and durable
persistence are different gates.

The default for a role response is:

```text
host validates canonical response
-> raw provider details remain host-only and ephemeral
-> engine receives no content unless an exact observation policy permits it
-> durable facts remain metadata-only unless a content owner persists a ref
```

An observation policy should resolve to one closed mode such as:

```text
none
canonical_response
bounded_sanitized_observation
content_object_reference
```

The exact allowed modes belong to each contract family. The frontend and
engine cannot request a more revealing mode than contract and policy allow.

Model reasoning generally requires a bounded canonical model response.
Memory retrieval generally returns bounded references and metadata; its
separate disclosure role may reveal selected sensitivity-filtered content.
Computer execution may disclose bounded sanitized stdout, stderr, exit
metadata, and artifact references. Provider-native diagnostics, cloud tokens,
raw filesystem content, environment values, and unbounded logs remain hidden.

Persisted content needs an accepted message, artifact, memory, or other content
owner with retention, privacy, provenance, and reveal policy. Role-plan events,
Move metadata, traces, and authority scopes must not become accidental content
stores.

## Explicit Connection Selection

ADR-078 currently exposes only:

```text
provider context -> require_default_connection(connection_type_id)
```

That path is valid for the accepted legacy slice but insufficient for a role
plan in which a user selects a specific account or computer resource.

The existing context is also broader in one direction and narrower in another:
it lets the selected provider request any connection type declared by its own
plugin, but it cannot consume one exact authority-bound connection instance.
It must not be widened into a general role handle. The new path must attenuate
the provider to only the connection slots already present in the operation
binding.

The superseded design assumed that exact selection always required a new
authority version or conjunctive connection-use scope. Reduced ADR-119 rejects
that generalization for its same-owner model fixture: choosing one connection
inside the already granted exact provider and connection type is a strict
narrowing. Cross-plugin use or per-connection permission may still require a
new conjunctive scope later; ADR-079 remains unchanged.

The separate exact-binding path is conceptually:

```text
host role plan
-> named connection slot
-> exact connection id/type/declaration digest
-> operation-scoped provider connection
-> secret by declared requirement name
```

Provider code may request only a contract-declared connection slot such as
`account`. It may not pass a connection id or enumerate connections. The host
has already bound the slot to one exact usable connection.

The slot needs an authoritative source. A trusted structured contract
companion should define each slot id, semantic purpose, cardinality, and whether
it is required. An atomically published provider connection-requirement
descriptor should then narrow that slot to one activated connection type and
the exact secret requirement names the provider may read. The descriptor must
be keyed to the exact provider, contract sidecar, activated manifest, and
runtime artifact revision.

The provider descriptor cannot invent a slot absent from the trusted contract
or name a secret requirement absent from the activated connection type
declaration. The operation binding records the slot id, connection type id,
allowed-requirement digest, exact connection id, type declaration digest,
connection revision, and binding digest. This makes the attenuation
deterministic without exposing those ids as request fields.

Static admission must validate every exact connection binding for active
status, non-deletion, activated declaration, type digest, settings schema,
required SecretRefs, exact role/slot/provider revision, admission
specification, and both authority subjects, but it reveals no secret. The later
dynamic protocol must additionally prove a readable backend, unique consumed-
admission-to-Run link, and current execution-phase fence immediately before a
reveal.

The existing `ConnectionRecord` has no canonical bindable revision. Its
`connection_type_digest` proves the type declaration, not the current settings
and secret-reference mapping. Timestamps are not canonical configuration
identity. The separate exact-binding extension therefore needs a host-derived
non-secret connection revision digest over at least:

```text
connection id
connection type id
declaring plugin id
activated connection type digest
canonical validated settings
canonical secret requirement-name -> SecretRef mapping
```

Display name, projection timestamps, status timestamps, and raw secret values
must not participate. Status is revalidated separately. The digest may commit
to a secret reference because the reference selects the configured credential;
the reference itself remains non-authoritative and must not be exposed to the
provider or public inspection.

Changing settings, changing a `SecretRef`, adding or removing a requirement,
or changing the connection type digest makes the old role plan stale. Rotating
the secret value behind the same `SecretRef` does not change the connection
revision and should not require role-plan reauthorization. It changes the
ephemeral value used by later reads. Pinning a particular secret-value version
would require a versioned vault contract and is not accepted here.

That rotation rule relies on ADR-076/ADR-078's trusted-local secret mutation
boundary. A runtime role must never retain a previously revealed `SecretValue`;
each admitted provider effect resolves the currently bound requirement inside
its fresh operation scope. If untrusted, remote, or version-addressable vault
mutation is introduced later, the connection authority must bind an exact
secret-generation fact or treat rotation as plan drift.

The app-service boundary needs an exact-id usability resolver that applies the
same validation as default resolution without reading or mutating the global
default. Temporarily changing the global default to emulate operation binding
is forbidden.

The current same-plugin ownership rule remains the safe first default. Shared
connection use by another provider plugin requires an explicit operation-
scoped connection-use grant binding:

```text
operation-local role id and connection slot id
consumer provider id and plugin id
consumer activated manifest digest and runtime artifact revision
connection id, type digest, revision, and connection-binding digest
allowed secret-requirement digest
admission-specification digest
caller and engine authority grant revisions/digests
Run id plus execution-phase generation/fence
operation lifetime and revocation state
```

The grant must not reveal secret values or turn `SecretRef` into authority.
Cross-plugin use must never be inferred from matching connection type names or
from the connection declaring plugin's approval alone.

`require_default_connection` should remain available only to contracts whose
accepted binding semantics permit that legacy behavior. The general agent role
plan must not silently resolve a global default after caller authority was
granted.

## Host-Owned Resource Configuration

Provider-specific computer configuration must stay outside the goal, role
request, and engine private configuration.

The plan may reference an exact host-owned resource configuration by opaque id
and digest. The configuration owner resolves provider-specific fields such as
image, template, region, machine class, Docker context, SSH target, or local
path policy only inside the selected provider's operation context.

Sensitive local paths and provider configuration should not be copied into
public events or broad permission inspection. Authority and provenance should
use stable object/location references plus digests and coarse classifications.
The host must still retain enough protected local state to revalidate the exact
configuration.

Replacing or editing a resource configuration changes its digest and makes an
old plan stale. A provider cannot substitute its own default or environment-
selected backend.

## Memory Independence

Memory must remain at least three separate concerns:

```text
engine scratch/checkpoint state
durable or reusable memory operations
context contribution to a model request
```

Engine scratch belongs to the engine and is not shared memory. Durable memory
belongs behind independent memory-provider contracts. Context contribution
uses the existing context-assembly direction and cannot mutate prompts by
side effect.

The future memory stewardship design should define separate contract families
for at least:

- retrieval;
- recording or proposing new memory;
- consolidation/merging/decay work; and
- disclosure of exact selected memory content; and
- context contribution through the context-assembly boundary.

Exact capability names and schemas are deliberately not reserved here. In
particular, deletion, forgetting, retention changes, and contradiction
resolution must not be smuggled into a generic `memory.write` operation.

One candidate source steward is a source-only `core.memory` plugin family. It
must declare packages and vocabulary only. It must not become the default
memory provider, own an index, select participants, or gain runtime priority.
Stewardship remains non-exclusive under ADR-117.

Memory provider plugins may own:

- extraction, retrieval, ranking, and filtering;
- consolidation, contradiction, decay, and retention strategies;
- embeddings and provider-private indexes;
- scheduled or event-driven maintenance workflows; and
- provider-specific storage adapters.

Core owns only shared contract validation, exact binding and authority,
canonical brane/event/relation identity, provenance, policy, and content-owner
boundaries. A provider-private index may be a projection, but it cannot be the
only canonical identity for memory that is advertised as portable or shared.

Initial multiplicity and authority should remain separated:

| Memory role | Multiplicity | Authority |
| --- | --- | --- |
| retrieval | finite `fan_in` | advisory; returns filtered opaque references and authorized metadata, not content by default |
| record | `routed` | authoritative durable write proposal |
| consolidate | `routed` | authoritative derived/successor proposal, never source overwrite |
| disclose | routed by exact record/provider | host-authorized content reveal for an exact destination and egress scope |
| context contribution | existing context-assembly rules | proposes bounded candidates; does not itself grant retrieval or reveal |

These are future memory-family semantics. The first executable general agent
profile may remain `routed`-only and exclude memory entirely; a later memory
profile can admit bounded `fan_in` retrieval without changing the engine's loop
ownership.

Retrieval and disclosure are separate effects. A retrieval response should
let the host validate bounded memory-record references, scores, effective
scope, and provenance; the engine sees only the filtered subset authorized for
its destination. Content is returned only through an exact disclosure
operation for selected references under sensitivity, destination, and egress
authority.
`context.contributor` may propose or transform candidates, but it does not
authorize reading private memory or revealing it to a model.

Retrieval metadata is itself sensitive. Record existence, stable ids, scores,
scope names, source labels, and provenance can disclose private relationships
without revealing content. Engine-visible retrieval results must therefore be
filtered for the exact destination and sensitivity scope and should use opaque,
operation-bound references by default. Full stable ids, source-derived labels,
and provenance remain host-only unless separately authorized. A later
disclosure proposal may present an opaque reference; the host resolves it to
the exact record under the same admission and phase fence.

Recording and consolidation are durable memory-domain effects, not generic
capability traces or context compaction. A record operation must produce
host-validatable provenance-backed shared facts. Consolidation must add
derivation, successor, contradiction, or supersession facts and must never
silently overwrite or delete its sources.

The user or effective scope subject owns shared memory data. The provider owns
strategy and private projections, not source-message or artifact content.
Memory records must retain source identities, effective scope, sensitivity,
retention, and provenance without adding memory-specific fields to generic
kernel branes or object-store ports. Incognito or ephemeral source content
must not become durable memory without explicit authority. Consolidation may
narrow scope or raise sensitivity; it must not broaden scope or lower
sensitivity.

Usage count, last-used time, ranking, decay, embeddings, and indexes should be
projections from durable facts. Forgetting remains retrieval decay by default;
destructive deletion requires a separate explicit lifecycle decision.

A daily consolidation job may run independently of an agentic engine. An
agent Run can bind a retrieval role from one memory plugin and a recording role
from another if both exact contracts and policies permit it. Multiple memory
providers may coexist in distinct concrete roles without direct imports.

Retrieval authority, record authority, consolidation authority, and context
disclosure authority require distinct scopes. A read grant cannot authorize a
write. A memory result cannot enter model context without content reveal and
context-assembly authority.

## Computer-Resource Independence

Computer resources are not generic tools and not an engine `backend` string.

The future contract family must distinguish at least:

```text
connection/account
resource configuration/template
allocated resource instance
host-owned operation lease
one admitted execution or transfer operation
release/cleanup
```

Exact capability names and schemas are deliberately not reserved here. The
normative design should decide whether acquire, execute, inspect, transfer,
renew, and release are separate capability packages. A single unscoped
`computer.use` contract is unacceptable.

One candidate source steward is a source-only `core.computer_resources` plugin
family. It must not implement a local shell, Docker, E2B, Modal, Azure, SSH, or
other provider.

Concrete plugins own:

- provider SDK, CLI, API, and transport behavior;
- account and secret requirements;
- provider-specific configuration and readiness;
- allocation, attachment, staging, execution, synchronization, and cleanup;
- concrete isolation mechanisms and diagnostics; and
- provider-specific cost and locality facts.

Core owns lease identity, admission, expiry, revocation, fencing, lifecycle,
authority, budgets, and durable causal facts. Provider success cannot directly
write or mutate host lease state.

Local-host, container, remote-sandbox, VM, and managed-cloud providers may
implement common contracts, but their authority scopes are not interchangeable.
At minimum, scopes must bind exact provider/configuration identity, resource
class, permitted operation classes, object/mount references, egress policy,
instance limit, lifetime, and host-known isolation classification.

Provider-declared isolation is a claim, not proof. A malicious or defective
provider can label itself `strong`. Policy must not downgrade risk or allow
host data disclosure based only on an untrusted self-description. Only host
verification or a separately trusted attestation can establish a host-known
isolation classification. Release provenance authenticates which code made a
claim; it does not verify the property. Explicit user consent may authorize
clearly labeled unverified high-risk execution, but it cannot satisfy policy
that requires strong isolation.

Full local-host execution is a distinct high-risk scope. It cannot inherit a
cloud-sandbox grant, and a cloud sandbox cannot silently mount host paths that
were not in the exact configuration and authority digest.

## Frontend Selection And Rebinding

The frontend is a control surface over host-owned state, not a router.

The future user flow should be:

```text
inspect eligible engines and role slots
-> inspect eligible provider/configuration candidates
-> submit explicit trusted-local selection intent
-> host resolves and returns a bounded plan preview
-> user grants or confirms exact effective authority
-> host re-resolves and starts only if the preview is still current
```

Inspection may expose sanitized metadata such as display name, contract
identity, risk, locality, connection readiness, declared isolation, and
configuration label. It must not expose secret refs, settings bodies, local
paths, provider exception text, or unbounded diagnostics.

A preview digest is not authority. Start must re-resolve from trusted inputs
and reject source, runtime, connection, configuration, policy, or grant drift.
The frontend cannot force execution by replaying an old digest.

The first synchronous profile should lock the role plan for the Run. The user
may choose a different memory or compute provider for the next Run. Rebinding
an active Run is not accepted.

Future rebinding requires:

- a durable quiescent or paused state;
- no active Move or provider dispatch;
- a new phase/plan revision and budget revision;
- complete authority and dependency revalidation;
- revocation of every old runtime role;
- durable audit linking old and new revisions; and
- checkpoint compatibility or explicit restart semantics.

The current Run state machine has no such paused phase. A frontend toggle must
not simulate rebinding by mutating an in-memory context.

## Durable Identity And Provenance

The earlier persistence candidate placed one metadata-only admission bundle
atomically beside Job/Run admission before the first engine or delegated
provider effect, binding that lifecycle to the complete specification and
grant records.

Disposition in the superseded ADR-119 draft: static admission persists the complete bundle
behind one metadata-only retention-root event and creates no Job, Run, or Move.
The later dynamic protocol must atomically consume one unused admission when it
binds the exact goal/input owner and creates the real Job/Run. This avoids
inventing queued lifecycle semantics before an engine protocol exists.

Every delegated role attempt must have:

- one host-created Move with contiguous sequence;
- role id, capability, contract, provider, plan, and authority digests in
  content-free metadata;
- pre-dispatch intent;
- canonical provider terminal facts;
- a host-authored relation from the Move to the exact child invocation; and
- strict readback before the observation is returned to the engine.

These per-attempt facts are requirements for the later dynamic-profile ADR,
not acceptance work for the static role-plan substrate.

One Move cannot hide multiple independently authoritative effects. Memory
record plus model inference, resource acquire plus process execution, or child
agent plus tool use require separately admitted durable operations unless a
future contract proves one atomic provider effect with one authority scope and
one canonical outcome.

The admission-specification or role-plan digest alone is insufficient. Strict
inspection after source replacement or process loss requires the final
canonical admission bundle to retain:

```text
complete trusted-host admission selection
complete operation binding
complete role plan
complete budget envelope and observation policy
selected-contract/source/trust evidence
exact connection/configuration binding payloads
caller authority record identity/revision
every engine-role authority record identity/revision
every connection-use authority record identity/revision
all constituent digests plus the final bundle digest
```

Every constituent payload, or an exact content-addressed reference whose bytes
are durably retained, must be recorded atomically with admission. The bundle
need not become a new SQL table.

Disposition in the superseded ADR-119 draft: one bounded content-addressed bundle plus one
metadata-only retention-root admission event is the complete static fact. No
Job/Run metadata participates, and inspection rejects missing, duplicate,
malformed, contradictory, or cross-admission facts.

The current generic object-store port alone is not sufficient because it does
not establish bounded durable publication or retention. The superseded draft made
the admission event the permanent root and requires a durable pending pin to
close the object/SQLite crash window.

The same superseded bounded stage-and-pin design also roots the complete
direct-operation connection-binding bundle from its metadata-only binding
event. That direct event and the existing model-start event commit atomically,
allowing the binding to remain reconstructible after provider source or runtime
replacement without retaining settings or secrets.

A reusable user profile, if later accepted, is a meaningful brane. An
operation plan is an immutable authority fact and should not be silently
treated as mutable settings.

## Failure And Drift Rules

Resolution failure creates no Job, Run, Move, role handle, secret read, or
provider call.

The following fail the operation before execution:

- missing or ambiguous required role selection;
- consumer requirement/package/sidecar mismatch;
- untrusted or conflicting selected package source;
- missing exact provider handler;
- stale manifest or runtime artifact revision;
- invalid or disabled selected connection/configuration;
- missing caller or engine scoped authority;
- budget inconsistency;
- result-disclosure policy mismatch; or
- any role not declared by the selected agent provider requirement.

After execution begins, source/runtime/grant/connection/configuration drift
revokes affected runtime roles and prevents another dispatch. The future
dynamic profile must classify whether that terminalizes the Run, yields for
explicit rebinding, or becomes `outcome_unknown`; this document does not choose
that lifecycle.

An unrelated plugin runtime contribution failure must not invalidate a selected
plan unless it creates source, lifecycle, activation, or trust uncertainty for
the selected scope. A failure in the caller, engine, or any selected role
provider does invalidate the plan.

## Rejected Alternatives

### Engine-owned provider registry

Rejected. It gives the engine ambient discovery and routing authority and makes
memory and compute replacement depend on engine-private code.

### Generic `invoke_capability`

Rejected. It erases exact role contracts, provider binding, scope, budgets,
and causal provenance.

### Role choices in the goal

Rejected. Goal content is untrusted semantic input and cannot select authority,
connections, providers, or resource configuration.

### Global-default computer resource

Rejected. A hidden default can switch local/cloud execution, egress, mounts,
cost, or isolation without changing caller authority.

### One memory interface owned by the engine

Rejected. It makes retrieval, recording, consolidation, context disclosure,
and lifecycle one inseparable implementation dependency.

### One `computer.use` capability

Rejected. Allocation, execution, transfer, and release have different effects,
budgets, retry safety, and provenance.

### Trust every valid source package

Rejected. Structural validity and a matching digest do not authenticate a
steward or provider release.

### Provider isolation claims as policy facts

Rejected. Provider self-description is not security evidence.

### Live frontend rebinding

Rejected for the first profile. The current state machine lacks a quiescent
phase, fencing, checkpoint compatibility, and plan revision protocol.

### Expand ADR-116's binding schema

Rejected. `agent.run.binding.v1` is a closed proof-specific schema. This
candidate assumed a future general role plan would use a new contract and
coexist unchanged; reduced ADR-119 does not yet accept that contract.

## Implementation Boundary

No production dynamic agent, memory, or computer-resource path should be
implemented from this document alone.

Proposed ADR-119 and its reduced companion decide only whether to accept one
test-only exact same-owner connection-binding proof. They do not accept any
generalized static subset from this feasibility exploration.

A later dynamic-profile decision must first choose the engine exchange and
define provider dispatch, budget consumption, Move outcomes, recoverability,
effect provenance, aggregate lifecycle, and commit uncertainty. Memory and
computer-resource package schemas remain separate later decisions. At least
two real role families must demonstrate common binding semantics before Core
introduces a general role-admission contract.

## Superseded Candidate Acceptance Matrix

The rejected generalized candidate would have required tests proving:

- ADR-116 behavior and golden vectors are unchanged;
- zero, one, and multiple finite roles canonicalize deterministically;
- required-slot underflow and maximum-slot overflow fail before lifecycle;
- duplicate role ids, unknown slots, capability mismatch, and contract
  widening fail closed;
- the original caller is active and declares `requires: agent.run` before any
  grant, plan, or provider work can make it eligible;
- exact consumer requirement, provider source reference, runtime sidecar,
  manifest digest, artifact revision, and handler intersection is mandatory;
- selected package, consumer/provider references, source provenance, and trust
  evidence come from one bounded immutable runtime generation;
- unrelated malformed source/runtime data cannot deny or rescue the selected
  scope;
- untrusted selected package provenance fails closed;
- original-caller plan authority and engine per-role authority are both
  necessary and independently revocable;
- first-profile same-agent-plugin, registered-downstream, and host-classified
  composite/delegated role providers are rejected without claiming detection
  of undeclared behavior;
- frontend/request/goal/provider route overrides cannot change a role;
- exact named connection-slot selection and new authority work without
  exposing ids as provider request fields or secrets in inspection;
- cross-plugin connection-use grants bind the exact role, slot, provider
  revision, connection revision, admission specification, authority revisions,
  and admission id; the later dynamic profile separately adds the unique
  consumed-admission-to-Run link and phase fence before disclosure;
- connection/configuration drift invalidates the plan;
- budget envelopes canonicalize separately from role plans and cannot name an
  absent role or exceed host limits;
- the complete canonical admission bundle, not only plan/specification
  digests, round-trips through fresh-process inspection after selected source
  replacement;
- the static proof invokes no engine or delegated provider handler and creates
  no Job, Run, or Move; and
- source and production scans contain no concrete memory, local shell, Docker,
  E2B, Modal, Azure, SSH, or other resource provider in Core.

Test fixtures should include at least two providers for one capability, two
bindings to one provider under distinct roles, an optional omitted slot, an
unrelated broken plugin, a stale sidecar, a disabled connection, a changed
connection revision, a changed host-policy decision, and an untrusted duplicate
package source. Non-null resource configuration remains deferred.

The later dynamic-profile acceptance matrix must separately prove reservation
and consumption under dispatch uncertainty, raw-result disclosure, retained-
role denial, per-Move intent and child facts, recoverable/fatal outcomes,
provenance, authority revocation immediately before secret reveal and result
delivery, and aggregate fresh-process inspection. Those are intentionally not
role-plan acceptance criteria.

## External Agentic-Engine Guidance

The current external agentic-engine release should remain on the accepted
ADR-116 proof until a general contract is accepted.

Its next source-only compatibility improvement is to declare an exact
`capabilities.contract_requirements` entry accepting `model.infer.v1`; its
current manifest requires `model.infer` but does not declare that consumer
requirement. Adding the requirement does not authorize dynamic roles or change
routing, but it is necessary for the later exact intersection.

That source edit is not inert for deployment. ADR-117 includes consumer
requirements in the activated manifest digest, and ADR-116 production
eligibility is pinned to one immutable external commit. The plugin must publish
a new versioned release, replace the installed release, explicitly re-enable
and reactivate it, obtain any required scoped reauthorization, restart, prove
fresh-process inspection, rerun the complete ADR-116/ADR-118 acceptance matrix,
and pin a new immutable external commit. The currently accepted external commit
remains eligible only for its unchanged release.

The external plugin should not:

- declare an `agent.run` or engine-protocol provider sidecar before accepted
  package identity represents the public and provider-result membranes;
- expose scratch-engine backend names, workspace paths, memory lists, provider
  registries, or max-step fields through the Branespace request;
- implement provider discovery or connection selection;
- assume a callback or host-driven advance protocol before the later dynamic-
  profile ADR;
  or
- vendor a memory or computer-resource implementation into its Branespace
  production release.

Its private adapters may later map an exact host role to its internal memory or
computer-resource ports. That adapter mapping is plugin behavior and must
retain no host context or authority after the operation scope closes.

## Recommended Sequence

1. Review the reduced ADR-119 and exact-connection companion.
2. Accept ADR-119 only after architecture, security, and documentation closure.
3. If accepted, prove one deterministic terminal `model.infer.v1` exact-
   connection route with no default fallback, no new authority scope, no
   object-store protocol, and no change to ADR-116.
4. Design the dynamic agent exchange from concrete engine behavior while
   preserving engine-owned continuation and termination.
5. Accept independent memory contracts and prove interchangeable providers.
6. Accept independent computer-resource lifecycle and execution contracts and
   prove local plus remote fixture substitution.
7. Generalize a common role-binding contract only after those real families
   demonstrate shared semantics.
8. Add checkpointed rebinding, child-agent delegation, and concurrent profiles
   only after quiescence, fencing, checkpoint, and descendant-budget semantics
   are accepted.
