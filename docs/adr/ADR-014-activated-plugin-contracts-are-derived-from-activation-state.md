# ADR-014: Activated Plugin Contracts Are Derived From Activation State

Date: 2026-06-18

## Status

Accepted

## Context

branespace now has inert plugin source discovery, durable installed/enabled/
disabled lifecycle state, activation preflight, activation success and failure
events, plugin-owned migration orchestration during activation, and read-only
catalogs for source-declared capabilities, plugin contracts, and settings
schemas.

The next boundary is the difference between a contract that is merely declared
in a source manifest and a contract that the local node has admitted through
activation. This distinction must be made before settings validation, projection
runners, stream subscriptions, runtime loading, active capability provider
registration, or capability routing can be implemented safely.

The word `active` is already reserved for runtime provider descriptors in
`ActiveCapabilityRegistry`. Using the same word for activation-admitted
contracts would blur a boundary that ADR-007, ADR-011, ADR-012, and ADR-013 all
protect.

## Decision

Activated plugin contracts are a derived read model over existing local-node
state. They are not source catalog entries, not runtime-loaded modules, and not
active capability providers.

An activated plugin contract is admitted only when all of the following are
true:

- the plugin has a durable lifecycle record;
- that lifecycle record is currently `enabled`;
- source discovery has a non-conflicting activation manifest candidate for the
  same plugin id;
- the latest activation phase event for that plugin is
  `kernel.plugin.activation.succeeded`;
- the activation event matches the current lifecycle version, manifest path,
  and activation manifest digest.

If the plugin is disabled, the manifest disappears, the source path changes, the
manifest digest changes, the lifecycle version changes, or the latest activation
phase event is a failure, the plugin contributes no activated contracts. No
separate deactivation event is required for the derived read model to stop
admitting those contracts.

The first activated-contract implementation should compute this read model on
demand from:

- `plugin_lifecycle`;
- source-discovered activation manifest candidates;
- folded activation success and failure events;
- the same manifest digest logic used by activation.

It must not add a physical `activated_plugin_contracts` table, a SQLite view, a
materialized view, a JSON phase cache, or a generic event middleware system. A
physical projection may be introduced later only if measured query volume,
startup cost, or coordination needs justify it. If introduced, it must be
rebuildable from the event ledger and lifecycle/source state.

The read model may expose these activation-admitted declarations:

- brane types;
- relation types;
- event types;
- projections;
- streams;
- capability declarations;
- settings schemas.

Capability declarations admitted by activation are still only declarations.
They must not populate `ActiveCapabilityRegistry`, create active provider
descriptors, make capabilities invokable, select providers, or grant
permissions. Multiple activated plugins may declare that they provide the same
capability; this is valid and remains separate from runtime routing.

Settings schemas admitted by activation are eligible to become the future source
for settings validators. This ADR does not make them validators yet. Settings
write enforcement must be introduced as a separate slice and must source its
validators from activated settings schemas, not from source-discovered
manifests.

Projection and stream declarations admitted by activation are eligible to become
future sources for projection runners and stream subscriptions. This ADR does
not start runners, open streams, import runtime code, or create subscriptions.

Declared source catalogs remain useful and must keep their current semantics:
they show what exists in plugin source manifests, regardless of install,
enablement, or activation. Activated-contract catalogs must be exposed as a
separate read model or an explicit activation-scoped query, not by silently
changing declared source catalog behavior.

Read-only CLI or HTTP inspection may expose activated-contract counts and
entries. Such surfaces must remain queries only. They must not activate plugins,
load runtime modules, populate active providers, grant permissions, write
settings, execute migrations, or mutate lifecycle state.

## Failure And Staleness Handling

Activation failure admits no contracts.

Missing or invalid source manifests admit no contracts, even if an older
activation success event exists. The existing activation event remains durable
history, but it is not current for the local node when it no longer matches the
source manifest and lifecycle record.

Plugin-owned migration state is not re-read by the activated-contract catalog.
Activation success is the durable statement that activation prerequisites,
including any required plugin-owned migration phase, were satisfied for the
recorded manifest identity.

Source discovery errors and conflicts should be visible as diagnostics in
application-layer query results where useful, but diagnostics do not create
partial contract admission.

## Out Of Scope

This ADR does not implement:

- plugin runtime imports;
- `runtime_loaded` state;
- active capability provider registration;
- capability provider routing;
- permission prompts or grants;
- settings write validation;
- projection runners;
- stream subscriptions;
- plugin SQL execution;
- plugin-owned migration changes;
- shared chat, file, memory, model-run, or artifact schemas;
- a physical activated-contract projection table;
- a generic event middleware system;
- mutating HTTP endpoints;
- frontend or shell work.

## Consequences

The project gains a precise middle layer between inert source manifests and
runtime-loaded providers. Later systems can ask which contracts the local node
has admitted without treating raw source data as operational state.

The activation boundary remains useful but non-executable. It can admit contract
metadata without importing plugin runtime code or creating active providers.

Settings validation, projection execution, stream handling, runtime loading, and
capability routing get a safer future input: activated/admitted declarations,
not source-discovered declarations.

The database stays low-entropy. The event ledger remains canonical for phase
history, and current activated-contract state is derived until a real need for a
rebuildable physical projection appears.
