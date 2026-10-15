# ADR-127: Agent Run Model-Only Composition Preset Boundary

Date: 2026-08-20

## Status

Accepted

Amended by ADR-171 on 2026-10-01 to admit the separately revisioned
`profile.routing.preset.v1` family and exact references to this family's saved
Profiles. Model-only documents, defaults, grants and execution remain unchanged;
routing selection neither creates authority nor rewrites a target revision.

Amended by ADR-171 on 2026-10-15 to permit the exact active global default as
initial router configuration only when no saved settings or authored classifier
default exists. Later default changes do not propagate into saved router settings.

Accepted on 2026-08-20 after the owner selected Agentic composition presets as
the first saved profile family.

Builds on ADR-006, ADR-023, ADR-040, ADR-071, ADR-074, ADR-097, and ADR-116.

Amended by ADR-128 to admit a separately owned
`model.embedding_target_preset.v1` family without changing this model-only
family's document, commands, tables, default, or Run semantics.

Amended by ADR-135 to admit a separately owned
`agent.run.composition_preset.sequential_trusted_host.v1` family without
changing this model-only family's document, commands, tables, default, or Run
semantics.

## Context

Users configuring an initial Branespace node may enable several agent and model
providers. Requiring them to reselect the same compatible agent, model
provider, and model for every model-only Run makes onboarding and ordinary use
unnecessarily repetitive.

The `profile_id` values already visible in capability-contract catalogs are
semantic contract identities, not user configuration. ADR-097 deliberately
accepts no universal profile table, profile Brane, settings key, or precedence
lattice. A first saved family must therefore name one concrete consumer and
define its identity, persistence, drift, precedence, authority, and removal
semantics without becoming a generic profile subsystem.

The architecture admission gate is met. The onboarding and Agentic surfaces
are real consumers; saved selection is durable user state and a public command
contract; event-first dedicated storage, plugin settings, browser state, and
deferral are materially different; ADR-097 leaves this contract-specific
choice open; the decision is independent of one provider; and Agent Run,
connection, command, and Shell ownership are known.

## Decision

Branespace admits one saved profile family:

```text
family schema      agent.run.composition_preset.model_only.v1
execution profile  agent.run.single_move.model_only.v1
```

A preset records intended composition for that exact execution profile. It is
configuration, not an operation binding or authority.

### Closed Preset State

Every preset has:

```text
preset_id
display_name
agent_provider_id
agent_provider_plugin_id
model_provider_id
model_provider_plugin_id
model_id
revision
status: active | deleted
created_at
updated_at
deleted_at?
```

The family and execution-profile identities are fixed by the contract rather
than caller fields. Preset ids are host-validated opaque identifiers and are
never reused. Revisions are opaque optimistic-concurrency values. Create is
idempotent only for the same id and exact document; replace is a complete
document compare-and-swap; delete creates a tombstone and cannot be undone.

The exact provider-plugin pairs prevent a provider id from being silently
reinterpreted under another plugin. A preset deliberately does not retain
runtime handles, artifact revisions, activated-manifest digests, binding
digests, grants, authority scopes, connection ids, secret refs, secret values,
prompts, outputs, model prices, provider options, or egress claims. Those are
resolved and revalidated at their existing operation boundaries.

Multiple active presets may coexist. One event-derived global default may
point to one active preset in this family. Setting the same default is
idempotent; clearing it is explicit; deleting the default preset atomically
clears the pointer. There is no implicit default based on creation time,
alphabetical order, sole availability, plugin activation, or browser storage.

### Durable Truth And Projection

Canonical preset facts append under one bounded source using these event
families:

```text
kernel.agent_run.composition_preset.created
kernel.agent_run.composition_preset.replaced
kernel.agent_run.composition_preset.deleted
kernel.agent_run.composition_preset.default_set
kernel.agent_run.composition_preset.default_cleared
```

Create and replacement events carry one complete closed non-secret snapshot.
Deletion and default events carry only the identifiers, revisions, and bounded
origin needed to prove the transition. Family-specific current-preset and
default tables are transactional projections updated with the event append;
they are rebuildable and not canonical truth. No generic `profiles` table,
settings namespace, or event payload is introduced.

### Availability And Drift

Read-only inspection returns stored intent separately from current
availability. Availability is recomputed from the current lifecycle,
activation, mounted runtime, exact provider/plugin identities, handler
readiness, model-provider options, and connection usability that the existing
operation can safely inspect. It is never stored back into the preset.

A missing, disabled, replaced, unactivated, unloaded, incompatible,
unconfigured, unhealthy, or model-missing participant makes the preset
unavailable or indeterminate with a bounded reason. The host never substitutes
another provider, model, connection, or preset. Reappearance of the exact
identities may make the unchanged preset available again.

### Selection And Precedence

The optional default preselects fields in a trusted direct surface and may seed
initial router settings under ADR-171's bounded setup rule. It never starts
work. Selecting a preset expands to its exact current fields, and
the user may make an explicit per-operation override before submission. That
explicit operation selection wins for that one request and does not mutate the
preset or default.

Every Run still follows ADR-116 admission and creates a fresh exact
`agent.run.binding.v1`. Core revalidates the selected agent provider, leaf model
provider, model, active generation, runtime requirements, and exact model
authority. A preset id is not accepted by a provider, does not replace those
fields in the command, and is not a reusable grant. Saving or defaulting a
preset cannot invoke a provider or disclose content.

### Commands And Surfaces

Transport-neutral application services expose create, full replace, delete,
set-default, and clear-default commands plus bounded list/get queries. The
commands admit trusted `local.cli` and authority-verified `local.http`; browser
code cannot choose origin or actor. HTTP responses are authenticated,
`no-store`, bounded, and secret-free. A stale revision conflicts before event
or projection mutation.

The Shell receives only typed preset operations, not a database, event store,
runtime registry, bearer, vault, or generic profile service. Frontend drafts
are ephemeral. CLI and HTTP use the same application commands and event-first
state transitions.

After transport ambiguity, clients refetch preset and default projections and
do not blindly retry a changed compare-and-swap. Preset mutation has no model
or external provider effect and does not enter the generic HTTP capability
idempotency namespace.

### Onboarding Use

The bundled onboarding contribution may create several presets in this family,
for example one cloud and one local-model selection, and may set one explicit
default after every referenced exact option is chosen. Provider credentials
remain in ADR-074 connection onboarding and supported vaults. A wizard must not
place a credential, secret hash, or secret-shaped value in a preset or use
profile creation as proof that a provider is currently runnable.

## Alternatives Considered

- **A universal profile store.** Rejected because profile meaning,
  availability, precedence, authority, and migration are contract-specific.
- **Agent-plugin settings.** Rejected because cross-provider user selection
  would become private state owned by one replaceable engine plugin.
- **Browser-local presets.** Rejected because they would be non-authoritative,
  disappear across clients, and compete with onboarding and CLI state.
- **Persist exact operation bindings.** Rejected because runtime artifacts,
  grants, connections, and availability must be revalidated for each Run.

## Consequences

Users can retain several named Agentic model-only compositions and one explicit
default without granting ambient execution or creating a universal profile
model. Event-first persistence and exact drift reporting add a dedicated
projection and command family, but keep provider/model selection legible and
reversible.

ADR-128 admits one separately owned embedding-target preset family. ADR-135
admits one separately owned sequential trusted-host preset family with optional
Memory and one computer-resource selection. Other Memory-aware, multi-agent,
conversation, construction, computer-resource, and profile families remain
unadmitted. No family may reuse this table or precedence by analogy; each
requires its own concrete contract and authority analysis.
