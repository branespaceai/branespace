# ADR-004: Plugin Communication Is Kernel-Mediated

Date: 2026-06-08

## Status

Accepted

## Context

branespace is a plugin-oriented microkernel built around persistent semantic
objects called branes. As first-party and third-party plugins grow, direct
plugin-to-plugin calls would create hidden coupling, dependency cycles, fragile
ordering assumptions, policy bypasses, and long-term code entropy.

The kernel must preserve plugin replaceability while keeping events durable,
actions auditable, and high-risk effects policy-gated.

## Decision

Plugins must not communicate through direct imports, hidden globals, private
service calls, shared mutable implementation state, or direct access to another
plugin's tables.

Plugin interaction must be mediated by the kernel through stable contracts and
primitives:

- events;
- branes;
- relations;
- capabilities;
- projections;
- policies;
- streams.

The kernel subsystem that mediates this boundary is the Interaction Membrane.
In Milestone 0, this remains a small contract surface: plugin manifests, event
contracts, capability declarations, validation, and tests. Runtime dispatch,
plugin inbox/outbox tables, projection subscriptions, stream mediation, and
reaction scheduling are later concerns.

Plugins publish contracts, not internal classes. A plugin may declare provided
or required capabilities, brane types, relation types, event types, projections,
streams, settings schemas, and migrations. Plugin manifests do not declare
permission grants; durable permission grants are local-node policy state. Hard
dependencies on a specific plugin are rare and require explicit justification.

Automatic plugin reactions should be monotonic whenever possible: they should
add events, branes, relations, observations, artifact versions, or checkpoints
rather than silently removing or rewriting truth. Non-monotonic or irreversible
actions require stronger coordination and policy.

## Consequences

Plugin manifests are kernel contracts, not convenience metadata.

Capabilities are typed effects requested through the kernel, not ordinary
function calls. Later capability descriptors must carry enough metadata for
schema validation, effect classification, risk classification, idempotency, and
policy evaluation.

Capability risk is trusted contract metadata. Callers request a capability by
name; the permission broker derives the effective risk from the registered
capability descriptor, not from caller-supplied request data.

Events emitted by plugins must eventually carry causal metadata sufficient for
audit, replay, loop prevention, and idempotent reaction handling.

The preferred dependency direction is:

```text
plugin -> kernel contract -> provider plugin
```

not:

```text
plugin -> concrete plugin implementation
```

The kernel can remain small only if plugins communicate by projecting durable
facts, contracts, capabilities, and relations into the shared brane space.
