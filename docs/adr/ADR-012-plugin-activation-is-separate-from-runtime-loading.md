# ADR-012: Plugin Activation Is Separate From Runtime Loading

Date: 2026-06-18

## Status

Accepted

Amended by ADR-013 for plugin-owned migration orchestration.

## Context

branespace now has inert plugin source discovery, durable installed/enabled/
disabled lifecycle state, activation preflight diagnostics, durable permission
grants, declared capability and contract catalogs, and declared settings schema
catalogs.

The next boundary is plugin activation. Activation must not become a shortcut
for importing plugin code, running plugin SQL, registering active capability
providers, granting permissions, or choosing runtime providers.

The existing `plugin_lifecycle` registry records durable administrative intent:
`installed`, `enabled`, and `disabled`. That table should not become a mixed
bag of phase outcomes, failure details, runtime state, or JSON caches. Likewise,
the project should not introduce a generic event middleware abstraction merely
to maintain plugin status projections. That would broaden the kernel before the
activation boundary itself is stable.

## Decision

Plugin activation is a durable local-node phase outcome. It is separate from
plugin lifecycle intent and separate from runtime loading.

The terms mean:

- `enabled`: the installed plugin is selected for participation in the local
  node, subject to activation and later runtime phases.
- `activated`: the enabled plugin's manifest contracts have passed activation
  validation for a specific plugin id, version, source manifest path, and
  manifest digest. Activation admits contracts; it does not load runtime code.
- `runtime_loaded`: plugin runtime code has been loaded into a process. This is
  a later runtime phase, not a synonym for activation.
- `failed`: not a standalone lifecycle state. Failures belong to a specific
  phase, such as activation, plugin migration, runtime loading, or provider
  registration.

The event ledger is the canonical history for plugin phase outcomes. Activation
success and failure must be represented by durable events, such as:

- `kernel.plugin.activation.succeeded`
- `kernel.plugin.activation.failed`

The current phase status is a derived read model. The first activation slice
should compute this status on demand by folding the relevant durable events.
It must not add a physical `plugin_phase_status` table, a
`plugin_lifecycle.projection_phase` JSON field, a SQLite view over phase
events, or a generic event middleware subsystem.

A physical phase-status projection table may be introduced later if real query
volume, startup cost, or runtime coordination requires it. If introduced, it
must be explicitly rebuildable from events and treated as a projection, not
canonical truth.

Activation may admit non-executable plugin contracts without importing runtime
code. This includes contracts such as brane types, relation types, event types,
projections, streams, capability declarations, and settings schemas. Admission
does not by itself make a provider invokable, create a running projection,
open a stream, write settings, or grant authority.

Settings schema enforcement is a later active-contract registry concern. When
introduced, active settings validators must be sourced from activated plugin
contracts, not from source-discovered manifests. The first activation slice must
not silently turn declared settings schemas into setting write validators.

`ActiveCapabilityRegistry` must not be populated during source discovery,
installation, enablement, preflight, or activation. Active capability providers
may be registered only after a later runtime loading and provider registration
boundary produces active provider descriptors.

Plugin migrations are separate from activation's contract-admission decision.
The first activation slice may check plugin-declared migration files for
presence during preflight, but it must not read, parse, apply, or record those
migrations as applied. ADR-013 refines the later operational boundary: a
user-facing activation command may orchestrate a separate plugin-owned
migration phase before recording activation success. Arbitrary plugin SQL must
not execute against the branespace kernel database. Plugin-owned migrations
must target plugin-owned storage or another explicitly sandboxed plugin storage
boundary.

Shared application data must not be shared through plugin-owned common DDL.
Shared truth belongs to kernel-mediated events, branes, relations, objects, and
projections. Plugins may react to admitted contracts through later runtime and
reaction systems, but they must not directly mutate another plugin's tables or
create common shared tables in the kernel database.

## Out Of Scope For The First Activation Slice

The first activation implementation must not include:

- plugin runtime imports;
- runtime-loaded state;
- active capability provider registration;
- capability provider routing;
- permission grant creation or permission prompts;
- plugin SQL execution as part of contract admission;
- plugin migration ledgers;
- plugin-owned database creation;
- settings schema enforcement;
- projection runners;
- stream handlers;
- generic event middleware;
- a physical plugin phase-status projection table;
- a JSON phase cache on `plugin_lifecycle`;
- mutating HTTP endpoints;
- frontend, chat, model provider, memory, embedding, scene, channel, device, or
  robotics behavior.

## Consequences

`plugin_lifecycle` remains small and normalized around durable administrative
state. It does not absorb activation, runtime, or failure details.

Activation can become durable and inspectable without weakening the source
catalog boundary or making declared capabilities invokable.

Failure reporting remains precise because failures are attached to phases, not
collapsed into one global plugin state.

The system can defer a physical phase-status projection until there is evidence
that on-demand event folding is too slow or too complex. This keeps the early
schema smaller while preserving a clean path to a rebuildable projection later.

Keeping plugin SQL out of the kernel database protects the core local node from
malicious or defective plugin migrations. Shared plugin behavior must flow
through branespace contracts and durable facts instead of common plugin-owned
tables.

Future runtime work must preserve this separation. It must not collapse
activation, runtime loading, active provider registration, provider routing,
permission grants, and shared data mutations into one mechanism.
