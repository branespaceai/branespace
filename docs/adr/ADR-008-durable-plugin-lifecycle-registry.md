# ADR-008: Durable Plugin Lifecycle Registry

Date: 2026-06-13

## Status

Accepted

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
- `kernel.plugin.enabled`
- `kernel.plugin.disabled`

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
