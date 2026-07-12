# ADR-004: Plugin Communication Is Kernel-Mediated

Date: 2026-06-08

## Status

Accepted

## Context

branespace must allow plugins to complement, substitute, and compose with one
another without turning the product into a graph of private integrations.
Direct plugin coupling would create hidden authority, dependency cycles,
load-order behavior, fragile feature owners, and shared state that the kernel
cannot validate or audit.

## Decision

All inter-plugin composition crosses the **Interaction Membrane**:

```text
plugin -> kernel-mediated contract -> shared brane space -> plugin
```

The membrane consists of versioned and inspectable events, branes, relations,
capabilities, projections, policies, and streams. Settings schemas, contract
packages, compatibility references, and runtime contract sidecars may describe
these contracts, but such data is inert by itself: it creates no activation,
binding, routing, authority, invocation, or runtime-conformance proof.

Plugins must not communicate through:

- direct imports or calls into another plugin's runtime;
- hidden globals, shared mutable implementation state, or private service
  locators;
- direct reads or writes of another plugin's tables or private storage;
- provider-specific request fields or private routing knowledge when a stable
  capability contract is sufficient; or
- load-order overrides, monkey-patching, or unscoped supersession.

No user-facing feature has a privileged implementation owner. Plugins own
contract declarations, runtime contributions, projections, and facts. Features
emerge by composing those contributions over branes. A contract owner is a
schema steward responsible for compatibility and provenance, not the exclusive
provider, renderer, or consumer of that contract.

## Composition Rules

The membrane admits these forms of composition:

- **Declarations:** source manifests may declare only contract families that
  the closed manifest vocabulary and parser currently admit. A future
  namespaced family requires an accepted owner, schema or compatibility
  definition, provenance, risk metadata where effects are involved, and an
  explicit parser evolution. There is no generic `extension_contracts` escape
  hatch. Every declaration remains inert until the accepted lifecycle and
  runtime paths admit it.
- **Durable facts:** plugins may append validated events and create or relate
  branes through host services. Contributions are additive and monotonic by
  default. Destructive or irreversible behavior requires explicit policy,
  coordination, and audit.
- **Capabilities:** a caller requests a typed semantic effect. Multiple
  compatible providers may coexist. Explicit routing or binding policy selects
  a provider; caller code does not import or privately select one. Effective
  risk comes from the admitted provider contract, never caller input.
- **Projections:** plugins may publish replaceable views over canonical truth.
  A projection is never canonical merely because a shell renders it.
- **Streams:** transient token, media, or telemetry flow may use a mediated
  stream contract, but a stream must not become hidden durable truth.
- **Scoped selection or supersession:** policy may select or supersede a
  contribution for an explicit subject and scope. The decision must be visible,
  attributable, and auditable, and must not delete the superseded fact.

Runtime reactions must carry enough provenance and causality for audit,
idempotency, replay safety, budget enforcement, and loop prevention. A plugin
that performs meaningful long-running work must represent it through durable
events or jobs, runs, and moves rather than hidden process state.

Composite and agentic plugins follow the same rule. An engine may choose a
dynamic number and order of actions, agents, models, memory operations, tools,
or computer resources within host policy and budget. Each independent role is
bound through a finite, typed, operation-scoped contract; engine-local abstract
classes, registries, and algorithms remain plugin implementation details. A
composite plugin receives neither a generic capability invoker nor ambient
knowledge of concrete downstream providers.

## Consequences

The kernel mediates contracts and authority without absorbing feature behavior.
Plugins remain replaceable, multiple providers and projections can coexist, and
shared history stays inspectable.

The tradeoff is explicit composition machinery: plugins must publish durable
facts or request named capabilities instead of making convenient private calls.
That cost is necessary to keep a large plugin ecosystem policy-gated and to
prevent first-party plugins from acquiring privileges unavailable to third
parties.
