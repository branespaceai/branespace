# ADR-012: Plugin Activation Is Separate From Runtime Loading

Date: 2026-06-18

## Status

Accepted

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Amended by ADR-160 on 2026-09-09: host-validated inert authorization declarations
may publish immutable catalog records after successful exact activation, including
for connection-only releases. Publication does not require runtime loading and
does not choose a registration or confer authorization.

## Context

Source discovery, administrative lifecycle, contract admission, and executable
runtime availability answer different questions. Collapsing them would make
manifest text callable, preserve stale runtime claims, and hide phase failures
inside one plugin status.

## Decision

The plugin phases have distinct authority:

- `enabled` is durable local intent that an installed release may participate;
- `activated` is durable admission of the contracts and prerequisites for one
  exact release/manifest identity;
- `runtime_loaded` is the process-local fact that admitted executable code and
  its contributions were loaded and validated; and
- `failed` always describes a specific phase, never a standalone lifecycle
  state.

Activation is identified by the current plugin ID, release version, manifest
path, and manifest contract digest, plus the verified runtime artifact revision
when the release has executable content. It may orchestrate the separate
plugin-owned migration phase defined by ADR-013, but it does not import runtime
code, register callable providers, select routes, invoke handlers, grant
permissions, start projections, or open streams.

Activation outcomes append:

- `kernel.plugin.activation.succeeded`; and
- `kernel.plugin.activation.failed`.

The event ledger is canonical phase history. Current activation and the
activated-contract catalog are derived on demand from:

- the current `enabled` lifecycle record;
- one non-conflicting source candidate for the same plugin ID, version, and
  manifest path;
- the latest activation outcome; and
- an exact match between that outcome and the current manifest identity.

An older success becomes non-current when the plugin is disabled, the source
candidate disappears or conflicts, the path/version/digest changes, the
runtime artifact identity no longer matches, or the latest activation outcome
is failure. No deactivation event is required merely to make the derived view
stop admitting contracts.

Current activation is not stored in a physical phase-status or
activated-contract table, SQLite view, lifecycle JSON cache, or generic event
middleware. Any future materialized projection must be justified by measured
need, explicitly rebuildable, and non-authoritative.

Activation must not add a physical `plugin_phase_status` table. Plugin SQL must
not execute against the branespace kernel database, and
`ActiveCapabilityRegistry` must not be populated during source discovery,
installation, enablement, preflight, or activation.

## Activated Contracts

Activation may admit non-executable declarations including brane, relation,
event, capability, settings, projection, stream, connection, and other
versioned contract families. Source catalogs continue to show declarations
independently; activated catalogs are a separate read model.

Admission alone does not:

- make a provided capability callable;
- create a provider descriptor or handler;
- choose among multiple providers;
- grant caller authority;
- turn a settings schema into a write validator;
- run a projection or subscribe to a stream; or
- import a plugin module.

Activated capability requirements identify a caller's maximum request intent,
including for an entrypoint-free plugin. Provider behavior and all callable
runtime contributions remain runtime-derived.

Activated-contract reads do not reopen plugin-owned storage to re-prove
migrations. Activation success is the durable statement that its exact
identity's prerequisites were current. Source errors and conflicts remain
diagnostics and never admit a partial contract set.

Source discovery and preflight stay inert. They may validate manifest shape,
identity, declared artifact metadata, and migration-file presence, but they do
not execute plugin code or SQL, create plugin storage, or record activation.

Shared data is never established through common plugin DDL. Cross-plugin truth
uses events, branes, relations, objects, and projections; private plugin storage
does not become a second shared substrate.

## Consequences

The lifecycle registry remains normalized around administrative intent while
activation is durable and inspectable without claiming that executable code is
available. Event folding and exact identity checks add composition work, but
they prevent stale activation history or source presence from acquiring
runtime authority.
