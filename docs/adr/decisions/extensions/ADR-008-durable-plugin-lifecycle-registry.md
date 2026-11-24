# ADR-008: Durable Plugin Lifecycle Registry

Date: 2026-06-13

## Status

Accepted

## Context

Source discovery is inert, while installation and user participation intent
must survive process restarts. Those durable facts must remain distinct from
activation outcomes and process-local runtime availability.

## Decision

The SQLite plugin lifecycle registry stores only the durable administrative
states `installed`, `enabled`, and `disabled`.

The wider vocabulary is intentionally split:

- `source_discovered` is an inert catalog result;
- `installed`, `enabled`, and `disabled` are durable registry states;
- `activated` is a durable phase outcome for an exact release/manifest
  identity; and
- `runtime_loaded` is process-local availability.

`failed` always qualifies a phase; it is not a catch-all lifecycle state.

Lifecycle transitions append:

- `kernel.plugin.installed`;
- `kernel.plugin.release.replaced`;
- `kernel.plugin.enabled`;
- `kernel.plugin.disabled`; and
- `kernel.plugin.uninstalled`.

A source release identity is the exact tuple of plugin ID, name, version,
source root, and manifest path. Reinstalling the exact identity is idempotent.
Installing the same plugin ID with any changed identity atomically replaces the
release metadata, preserves `installed_at`, advances `updated_at`, resets the
state to `installed`, and appends `kernel.plugin.release.replaced` with bounded
before/after identity and state facts.

Replacement does not preserve enablement or current activation implicitly. Old
activation and authority facts remain history but do not match the replacement
identity. Upgrade and downgrade are treated alike at this primitive; the local
operator selected a different explicit source release.

Installing or enabling a plugin does not run migrations, activate contracts,
import runtime code, register providers, select routes, or grant permissions.

Activation preflight may validate declared migration file presence, but source
discovery and preflight do not read migration contents, create plugin storage,
apply SQL, or record migration state.

For releases that declare executable runtime artifacts, activation stages and
host-verifies the artifact revision before success. Repeated activation of the
same successful release identity cannot adopt different executable bytes;
changing the runtime artifact requires explicit release replacement.

### Amendment of 2026-11-22 — uninstalling one installation

An explicit operator decision can remove one exact installed plugin from the
selected lifecycle registry. Removal and its canonical event commit together.
An enabled installation first records disablement in that same transaction.
Its historical events and the configured source catalog survive. A later
installation, even of identical bytes, starts at installed with no current
activation. The existing authority, activity admission and runtime
reconciliation rules apply. Uninstalling a plugin grants no authority to erase
documents, run down-migrations or remove other installations.

## Consequences

Status and doctor derive installed/enabled counts from the durable registry,
never directory counts. The kernel owns lifecycle values and transition rules;
application composition owns source resolution and the data layer owns SQLite.

The explicit phase split costs more steps than treating installation as
readiness, but prevents stale durable rows from claiming that code is active in
the current process.
