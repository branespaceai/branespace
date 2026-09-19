# ADR-128: Model Embedding Target Preset Boundary

Date: 2026-08-20

## Status

Accepted

Accepted on 2026-08-20 after the owner required independent cloud, local,
self-hosted, and organization-provided inference and embedding selections.

Amends: ADR-127

Builds on ADR-071, ADR-074, ADR-079, ADR-081, ADR-097, and ADR-121.

## Context

A user may legitimately run inference through one provider while producing
embeddings through another. Examples include cloud inference with a local
Ollama embedding model, a self-hosted embedding service, or an enterprise
plugin that provides organization-approved embeddings. Requiring inference
and embedding choices to share a provider would create needless cost, egress,
availability, and governance coupling.

ADR-121 already defines `model.infer.v1` and `model.embed.v1` as independent
capabilities and requires exact vector-space identity. ADR-127 admits only the
model-only Agent Run preset family. That family cannot honestly absorb an
embedding target: the model-only Run does not consume embeddings, and doing so
would turn one contract-specific preset into a universal profile by accident.

The architecture admission gate is met. Onboarding, System settings, Memory,
retrieval, and enterprise embedding plugins are concrete consumers; the saved
choice is durable cross-surface state; a separate family, extending the Agent
Run family, private plugin settings, and deferral have materially different
tradeoffs; ADR-127 expressly left other families unadmitted; and ownership of
model capabilities, vector spaces, connections, and consumer indexes is
already explicit.

## Decision

Branespace admits one independent saved embedding-target family:

```text
family  model.embedding_target_preset.v1
```

It records reusable user selection intent for an exact `model.embed.v1`
provider and model. It is neither an inference setting nor an embedding
operation binding, vector-space authority, corpus configuration, or grant.

### Closed Preset State

Every preset has:

```text
preset_id
display_name
embedding_provider_id
embedding_provider_plugin_id
embedding_model_id
revision
status: active | deleted
created_at
updated_at
deleted_at?
```

The family identity is fixed by the contract. Preset ids are opaque,
host-validated, and never reused. Revisions are opaque optimistic-concurrency
values. Create is idempotent only for the same id and exact document; replace
is a complete document compare-and-swap; delete creates a tombstone and cannot
be undone.

The provider-plugin pair prevents silent reinterpretation of a provider id by
another plugin. A preset does not store a connection id, secret reference,
secret value, credential, runtime handle, artifact revision, grant, authority
scope, provider option, vector dimensions, vector-space digest, corpus id,
index id, or egress decision. Connections and secrets retain their existing
owners and boundaries.

Multiple active embedding presets may coexist. One event-derived global
default may point to one active preset in this exact family. The default is
only trusted-surface selection intent. No creation-order, sole-provider,
browser-storage, inference-preset, or provider-brand rule creates an implicit
embedding default.

### Durable Truth And Projection

Canonical facts append under one bounded source using these event families:

```text
kernel.model.embedding_target_preset.created
kernel.model.embedding_target_preset.replaced
kernel.model.embedding_target_preset.deleted
kernel.model.embedding_target_preset.default_set
kernel.model.embedding_target_preset.default_cleared
```

Create and replacement events carry one complete closed non-secret snapshot.
Deletion and default events carry only the identifiers, revisions, and bounded
origin needed to prove the transition. A dedicated current-preset table and
singleton default table are transactional projections updated with the event
append. They are rebuildable and not canonical truth.

This family must not reuse the Agent Run preset tables or introduce a generic
`profiles` table, profile Brane, settings namespace, or precedence lattice.
The rule in ADR-127 that only its model-only family is admitted is amended only
to allow this separately owned family; ADR-127's state, commands, and default
remain unchanged.

### Availability, Vector Space, And Drift

Read-only inspection reports stored intent separately from current
availability. Availability is recomputed against an exact active
`model.embed.v1` provider whose current owning plugin matches the preset and an
exact currently advertised model option. The provider option supplies the
current exact vector-space identity required by ADR-079 and ADR-121. That
identity may be displayed as a transient resolution, but is never persisted
into the preset.

A missing, disabled, replaced, unactivated, unloaded, incompatible,
unconfigured, unhealthy, model-missing, or indeterminate provider makes the
preset unavailable or indeterminate with a bounded reason. The host never
substitutes another embedding provider, plugin, model, connection, or vector
space. Reappearance of the exact identities may make the unchanged preset
available again.

Every consumer that uses a preset expands it to the exact provider/plugin/model
intent and resolves and binds the current vector space at its own operation
boundary. Consumer-owned corpus and index configuration remains authoritative
for existing vectors. Changing or deleting the global default never changes an
active corpus, mixes vector spaces, revectorizes data, invokes a provider, or
authorizes egress. Revectorization remains an explicit consumer-owned state
transition.

### Commands, Surfaces, And Extensibility

Transport-neutral application services expose create, full replace, delete,
set-default, and clear-default commands plus bounded list/get queries. Commands
admit trusted `local.cli` and authority-verified `local.http`. HTTP is
authenticated, bounded, `no-store`, and secret-free. CLI and HTTP share the
same application commands and event-first state transitions.

The Shell receives only typed embedding-preset and provider-options operations.
It receives no database, event store, generic profile service, runtime registry,
vault, raw bearer, or secret. After ambiguous transport or a stale revision,
clients refetch and never blindly retry a changed compare-and-swap.

Selection is capability-based, not provider-whitelisted. Any active first- or
third-party plugin that registers a conforming `model.embed.v1` provider and
typed provider-options result can be selected. Curated onboarding may recommend
known providers, but System configuration must also expose conforming local,
self-hosted, and enterprise providers without Core changes.

Onboarding may independently create and default one ADR-127 inference preset
and one embedding-target preset. It may choose the same provider plugin for
both or two different plugins. Provider connection onboarding is deduplicated
by its existing connection contract; credentials remain secret references and
never enter either preset.

### Migration And Compatibility

The family is an additive schema migration with no backfill. Existing Agent Run
presets and defaults retain their exact documents and behavior. A node with no
embedding preset has no implicit embedding selection. Older binaries that do
not recognize the new migration remain governed by the existing forward-only
database compatibility policy rather than silently ignoring newer durable
state.

## Alternatives Considered

- **Add embedding fields to the model-only Agent Run preset.** Rejected because
  that Run does not consume embeddings and the fields would falsely couple two
  independent capabilities.
- **One universal provider/model profile.** Rejected because inference,
  embedding, Memory, retrieval, and vector-index consumers have different
  binding, authority, and migration semantics.
- **Store the vector-space digest in the preset.** Rejected because it is a
  provider-resolved current contract and consumer-owned index identity, not
  reusable selection intent.
- **Keep embedding selection only in plugin settings.** Rejected because a
  replaceable consumer plugin would privately own a cross-provider user choice
  needed by onboarding, System settings, and multiple consumers.
- **Provider-specific onboarding fields.** Rejected as the governing model
  because it would exclude self-hosted and enterprise plugins by default.

## Consequences

Users can intentionally combine cloud inference with local, self-hosted, or
organization-provided embeddings and can retain multiple named embedding
targets. The independent default improves onboarding without creating ambient
authority or silently mutating vector-bearing consumers.

The system gains one dedicated event and projection family plus typed CLI,
HTTP, and Shell operations. Consumers must still bind exact current vector
spaces and explicitly migrate or revectorize their own data. Other profile
families remain unadmitted and may not reuse either preset table or default by
analogy.
