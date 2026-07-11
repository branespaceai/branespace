# ADR-008: Durable Plugin Lifecycle Registry

Date: 2026-06-13

## Status

Accepted

Amended by ADR-117: installing the same plugin id from a changed source
release identity replaces the durable release metadata atomically, resets the
durable state to `installed`, and appends
`kernel.plugin.release.replaced`. Exact release reinstalls remain idempotent.

Extended by ADR-118: non-empty manifest-declared runtime artifacts are staged
and host-reverified before activation success. A successful release identity
cannot adopt a different runtime artifact revision through repeated activation;
explicit release replacement is required.

## Context

Milestone 1 needs plugin lifecycle state before first-party feature plugins can
be dogfooded safely. Source discovery is intentionally inert, and source
manifests must not imply installation, enablement, activation, runtime loading,
or active capability provider registration.

Status checks also need to distinguish source catalog availability from durable
local-node plugin state. Counting directories would blur that boundary and make
plugin lifecycle state implicit.

## Decision

The local node stores durable plugin lifecycle state in a SQLite-backed plugin
lifecycle registry. This registry records only durable local-node states:
`installed`, `enabled`, and `disabled`.

The complete lifecycle taxonomy remains:

- `source_discovered`
- `installed`
- `enabled`
- `activated`
- `runtime_loaded`
- `disabled`
- `failed`

`source_discovered` belongs to explicit source catalog discovery, not the
durable registry. `activated`, `runtime_loaded`, and `failed` are reserved for
future activation/runtime validation and process state; they are not implemented
by this decision.

Lifecycle transitions append durable events:

- `kernel.plugin.installed`
- `kernel.plugin.release.replaced`
- `kernel.plugin.enabled`
- `kernel.plugin.disabled`

A source release identity is the exact tuple of plugin id, name, version,
source root, and manifest path. Installing an already-known plugin id has two
closed outcomes:

- an exact identity match returns the existing lifecycle record without a
  mutation or event; or
- any identity change atomically replaces the name, version, source root, and
  manifest path, preserves `installed_at`, advances `updated_at`, resets state
  to `installed`, and appends `kernel.plugin.release.replaced` with explicit
  before/after identity and state snapshots.

Release replacement never preserves enablement implicitly. The user must
explicitly enable and activate the replacement release. Existing activation
facts and exact manifest-bound authority remain in the ledger but do not match
the replacement identity.

Installing a plugin from a source catalog does not activate it, import runtime
code, run migrations, register active capability providers, or grant
permissions. Enabling a plugin records intent/state only; it still does not make
declared capabilities invokable.

## Consequences

Status and doctor checks read installed/enabled counts from the durable
lifecycle registry. They do not infer those counts from repository source
directories.

The kernel owns lifecycle domain objects and service rules. Filesystem scanning
and SQLite persistence remain outside the kernel.

Capability catalogs and the `ActiveCapabilityRegistry` remain separate.
Manifest-declared capabilities may be visible in source/catalog views, but only
explicit active provider registration can make a capability invokable.

Future plugin activation work must add separate activation/runtime validation
instead of weakening source manifest validation or treating enablement as
runtime loading. Activation preflight may verify declared plugin migration file
presence beside the plugin manifest, but it must not read migration contents,
parse, apply, or record those migrations before a deliberate
activation/migration execution subsystem exists.

Release replacement is intentionally neutral about upgrade versus downgrade;
the local user selects an explicit configured source. Future marketplace or
trust policy may constrain allowed version transitions without changing this
durable lifecycle primitive.
