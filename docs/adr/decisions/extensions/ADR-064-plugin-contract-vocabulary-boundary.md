# ADR-064: Plugin Contract Vocabulary Boundary

Date: 2026-06-29

## Status

Accepted

Amended by ADR-171 on 2026-10-15 for trusted initial router setup consuming
existing literal settings defaults. Declarations remain inert; setup owns the
validated settings write, and neither defaults nor discovery grant authority.

Amended by ADR-121 on 2026-07-17 to admit inert `settings_actions`, the
namespaced `x-branespace-options` annotation, and the narrowly governed
`memory.active_generation_pin.v1` runtime facet without creating generic
execution, metadata inspection, selection, routing, or provider authority.

Amended by ADR-150 on 2026-08-29 to admit the closed inert
`domain_record_types` manifest family. Each declaration binds one versioned
record identity to exact brane, relation, lifecycle-event, closed JSON-schema,
and bounded display/semantic-selection identities. Activation validates that
data but grants no record, route, runtime handler, UI, or mutation authority.

Amended by ADR-152 on 2026-08-29 to admit the closed inert
`domain_record_presentations` manifest family. Each declaration describes one
host-rendered operation over an exact same-manifest domain-record type. It
contains no frontend code, route, transport, handler, opaque payload, or
authority.

Amended by ADR-153 on 2026-08-29 to admit the closed inert `view_types`
manifest family. It binds one installed-plugin view identity to exact verified
local assets and same-manifest domain-record read or host-presentation scopes;
the declaration itself executes nothing and grants no browser or mutation
authority.

ADR-153's 2026-09-19 amendment adds optional module placement and v2 exact
same-plugin operation references to `view_types`. They are inert consumer
requirements and never grants, routes, handlers or secret authority.

ADR-153's 2026-09-25 amendment adds v3 contextual placement, finite same-manifest
`subject_access` and a separately declared `propose_update` record operation.
These remain inert eligibility requirements; subject binding grants no read,
write, context disclosure or executable authority.

Amended by ADR-154 on 2026-08-31 to admit the closed inert
`domain_record_authority` manifest family. It binds one settings-selected mode
across the complete same-manifest domain-record set to either unchanged
Core-local custody or one exact same-plugin external provider and connection
type; the declaration grants no provider, connection, secret, egress, mutation,
schema-provisioning, or synchronization authority.

Amended by ADR-156 on 2026-09-04 to admit the closed inert `semantic_facets`
and `relevance_routes` manifest families. They declare bounded domain meaning
and mode-supported relevance placement without reading, indexing, routing,
granting, migrating, or invoking anything.

Amended by ADR-158 on 2026-09-04 to add the
`plugin_local_provider` kind to `domain_record_authority` and conditional
connectionless relevance routing. It names exact same-plugin providers but
remains inert and grants no database, invocation, indexing, or authority.

Amended by ADR-159 on 2026-09-06: the closed vocabulary gains only exact tool projection/request/response and policy facets, remote source/client, normalized argument schema, per-model compatibility, and sealed one-operation remote connection context; none grants authority.

Amended by ADR-160 on 2026-09-06: the closed vocabulary gains OAuth profiles, pure selected metadata adapters, trusted client-registration declarations, typed resource compatibility and complete candidate/issuer proofs; no adapter or remote document may select an issuer.

## Context

Plugins compose through the kernel-mediated membrane in ADR-004. Shared names
therefore need one meaning across source discovery, activation, runtime,
policy, persistence, and inspection.

Without a vocabulary boundary, a manifest declaration could be mistaken for
active behavior, authority, a singleton feature owner, a transport route, a
setting value, or a private plugin interface. Over-constraining the vocabulary
would be equally harmful because third-party plugins must be able to introduce
new semantic shapes without direct coupling.

## Decision

A plugin contract declaration is inert, inspectable, plugin-authored source
data that names a shared semantic shape.

By itself, a declaration does not:

- activate or import a plugin;
- register a runtime provider or handler;
- create branes, relations, events, projections, streams, tables, or routes;
- grant read, write, invocation, secret, connection, or device authority;
- select a provider or binding;
- create settings or secret values; or
- make another plugin an implementation dependency.

Source discovery remains data-only under ADR-007. Activation identity and
derived contract state are governed by ADR-012. Runtime providers and handlers
exist only after the runtime boundary in ADR-016.

## General Contract Families

The shared manifest vocabulary has these general families:

1. **Capability**
   - Names an effect contract a plugin may provide or require.
   - A source provider declaration states risk, but is not invokable; risk
     becomes effective only through a validated active provider descriptor.
   - Active registration, binding, permission, and invocation are separate.

2. **Brane type**
   - Names a persistent semantic object shape.
   - Declaration creates neither a brane nor type-specific storage or UI.

3. **Relation type**
   - Names a semantic edge among branes or other supported targets.
   - Declaration creates no relation and grants no relation-write authority.

4. **Event type**
   - Names a durable fact shape.
   - Declaration appends no event and starts no subscriber or worker.

5. **Projection**
   - Names a derived view over canonical truth.
   - A projection is not truth, a route, or a UI surface by default.

6. **Stream**
   - Names a transient flow shape for high-frequency data.
   - A stream is not durable truth and does not start processing by itself.

7. **Settings schema**
   - Describes the plugin-owned shape of stored settings.
   - A field may carry `x-branespace-options` conforming to
     `plugin.settings.capability_model_options.v1`. The annotation identifies
     an exact capability compatibility filter and cardinality for
     host-mediated options; it is not a stored value type, provider selection,
     routing default, availability claim, or authority.
   - The schema is not a settings value, secret schema, write authority, or an
     executable validator command.

8. **Settings action**
   - A `settings_actions` item conforming to `plugin.settings.action.v1`
     describes one inert affordance beside plugin settings.
   - It contains only a stable plugin-local action id, bounded presentation,
     literal `plugin.settings` placement, and one exact ADR-117 operation
     contract reference.
   - It contains no callable, module, script, URL, route, command name, opaque
     payload, provider/risk override, or authority. Only a separately admitted
     host-owned typed command may interpret a recognized reference.

Exact capability contract packages add steward-authored semantic profile,
request schema, response schema, and content-digest identities under ADR-117.
Compatibility references remain source claims; they do not prove runtime
conformance or lower provider risk.

Specialized manifest vocabularies remain governed by their focused retained
decisions:

- connection types and operation-scoped connection authority by ADR-074;
- provider metadata facets by ADR-071; and
- activated runtime artifacts and provider contract sidecars by ADR-118.

Those fields follow this ADR's inert-source rule unless their governing ADR
explicitly creates later activation or runtime behavior.

ADR-121 separately governs the Memory-specific
`memory.active_generation_pin.v1` runtime facet. It is registered only by an
active exact Memory provider and is not a manifest extension family, generic
metadata hook, capability, setting, route, or grant.

ADR-121's first admitted settings action references
`memory.revectorize.v1`. It creates no generic action dispatcher, action bus,
plugin route, or provider callback. Discovery, activation, listing, selection,
or clicking grants nothing; unsupported annotations, unknown fields, malformed
contract references, and duplicate action ids fail closed.

## Naming And Stewardship

A plugin id names a contributor. A contract name names a shared shape. They
are not interchangeable.

General named contracts use lowercase dotted identifiers. Plugin package
version is not contract version. Versioned contract identities exist only
where an accepted contract family, such as ADR-117 capability packages,
defines them.

Contract ownership means stewardship, not monopoly. A steward is responsible
for meaning, schema, compatibility, examples, and deprecation guidance. It
does not gain:

- exclusive provider, runtime, UI, or storage control;
- authority to reject another compatible plugin;
- load-order precedence;
- permission to import consumers or providers directly; or
- permission to hide shared truth in private state.

Multiple plugins may declare, consume, or provide the same compatible
contract. Duplicate declarations are visible source facts, not automatic
activation conflicts or implicit precedence. Runtime compatibility, routing,
binding, authority, and write ownership are decided by their own contracts.
ADR-097 governs host-authored provider bindings and plans.

Stewardship of a named event or relation does not imply exclusive authorship.
When a contract requires a sole or restricted author, that authority must be
stated separately, as ADR-116 does for agent-run durable facts.

## New And Ad-Hoc Contracts

A plugin may introduce a new semantic idea through an existing family when the
fit is honest:

- persistent object -> brane type;
- semantic edge -> relation type;
- durable fact -> event type;
- derived view -> projection;
- transient flow -> stream;
- requested effect -> capability; and
- plugin configuration shape -> settings schema; and
- inert settings-adjacent typed-operation affordance -> settings action.

An idea that does not fit must not be smuggled through settings, a fake
capability, generic metadata, or a private runtime convention. The repository
does not provide a generic `extension_contracts` escape hatch. A new
first-class family requires its own accepted decision and schema.

Any future extension family must be namespaced, stewarded, source-inspectable,
inert during discovery, lifecycle-aware, explicit about compatibility, and
explicit about truth versus projection or stream. Effects and authority must
remain policy-gated. An extension cannot create ambient authority, direct
plugin calls, hidden shared state, or load-order priority.

## Agent And Memory Implication

An agentic engine is a plugin participant, not a privileged kernel subsystem.
Its planning algorithm, stochastic branching, decomposition strategy, loop,
and ordinary move count are plugin behavior. Host-visible authority, binding,
budgets, durable lifecycle, and causal facts become shared contracts only when
an accepted profile requires them.

Replaceable memory, compute, tool, model, and other roles must communicate
through independently implementable contracts rather than private engine
imports. ADR-116 defines the current bounded proof profile and preserves this
future modularity; it does not turn one engine algorithm into kernel
vocabulary.

## Consequences

Source manifests can describe a growing semantic world without making source
text executable or authoritative. Stewardship remains compatible with many
providers, consumers, and middleware combinations. New ideas remain welcome,
but they must cross an inspectable contract boundary instead of entering
through private coupling.
