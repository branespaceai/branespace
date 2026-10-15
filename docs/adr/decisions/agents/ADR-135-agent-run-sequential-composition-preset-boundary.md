# ADR-135: Agent Run Sequential Composition Preset Boundary

Date: 2026-08-23

## Status

Accepted

Amended by ADR-171 on 2026-10-01 for a separate routing Profile family whose
candidates may reference exact current function-tool Profile revisions. Its
2026-10-15 destination amendment also admits current workspace-v5 revisions
without profile conversion or inherited permissions.
Existing executable documents, defaults, grants and Run bindings stay exact;
routing does not select earlier sequential families or alter an active Run.

Accepted on 2026-08-23 after the owner required durable user profiles to
select the agent engine, inference provider and model, optional Memory
architecture, and trusted-host computer resource.

Amended by ADR-163 on 2026-09-05. Current preset family v5 stores an opaque
restart-stable `computer_selection_id` instead of a generation-local resource
reference while retaining every other v4 selection and the same current
execution profiles. All Profiles share this lifecycle. Existing v4 may move to
v5 only through the exact lineage, nonterminal-turn, and compare-and-swap rules
in ADR-163; v2 and v3 remain historical-only. Every Run still binds a fresh
resource reference and authority. The standalone CLI has no mounted-generation
custody, so its current profile surface is limited to read, delete, and default
administration; current create and complete-replace remain host-runtime operations.

Amended by ADR-146 on 2026-08-27 so standard onboarding creates or reuses one
complete default sequential preset after its exact Memory and computer
foundations are mounted. The preset remains non-authorizing.

Amended by ADR-147 on 2026-08-27 so a ready standard sequential preset is the
sealed execution selection for ordinary durable conversations. It remains
configuration only; exact model and computer authority is still obtained at
execution time.

Amended by ADR-148 on 2026-08-29 to add exact image-generation and Web-search
provider/plugin/model selections only to a new additive v2 tool-capable preset
family. Existing sequential preset documents and execution-profile digests
remain unchanged; every new selection is configuration rather than authority.

ADR-148's 2026-08-29 in-place correction retains that preset-family schema but
makes new/current presets select additive v3 execution profiles bound to image
v2 and Web search v1. Existing v2 execution-profile selections remain exact
historical configuration and are never rewritten silently.

ADR-148's 2026-08-30 immutable-package correction makes preset family
`agent.run.composition_preset.sequential_trusted_host.v2` historical with its
exact v3 execution-profile mapping and allocates current family
`agent.run.composition_preset.sequential_trusted_host.v4` mapped only to the
conversation text-v4 and contextual-v5 execution profiles. Existing custom or
ambiguous family-v2/v3 records are never rewritten. Only ADR-146's deterministic
managed default may upgrade through canonical compare-and-swap events after
every exact bound provider is current and runtime-ready.

ADR-146's 2026-08-29 managed-identity correction makes a versioned
host-derived preset id, calculated from the exact inference-default preset id,
the sole proof that a standard sequential preset is onboarding-managed. Equal
document shape, display name, command actor, provider family, or null optional
roles never authorize startup or credential-follow-up mutation of a custom
preset. The ordinary opaque-id, tombstone, compare-and-swap, and
no-substitution rules in this decision remain unchanged.

Amends: ADR-123, ADR-127

Builds on ADR-006, ADR-023, ADR-040, ADR-071, ADR-074, ADR-097, ADR-116,
ADR-121, ADR-122, ADR-123, ADR-127, and ADR-134.

Amended by ADR-159 on 2026-09-06: one opt-in function-tool preset family adds exact finite tool selections and retains ADR-163 stable computer selection; existing preset families, global default, and independently acquired operation authority remain unchanged.
ADR-159's 2026-09-11 amendment replaces the isolated function-tool product/default
rule: explicit current-v5 upgrades retain profile identity and history, and
current workspace/function-tool profiles share the Agent default. Exact
execution packages, revision fences and independently acquired authority remain.

## Context

ADR-127 admits several durable model-only Agent Run presets, but deliberately
does not extend them by analogy to other execution profiles. ADR-123 separately
admits the exact `agent.run.sequential.trusted_host.v1` execution profile and a
non-authorizing projection of eligible model, Memory, and computer choices.

The System Settings profile manager is now a concrete host-runtime writer, while
the trusted CLI and Agentic Shell consume the same durable named sequential
compositions. Browser drafts and one engine plugin's private settings are
insufficient: they cannot provide shared CLI/HTTP truth, survive another Shell
projection, select among agent engines, or report exact drift.

The admission gate is met. The choice changes durable configuration,
cross-surface contracts, event identity, and persistence. Deferral, browser
state, engine-owned settings, extending the model-only document, and persisting
operation bindings are materially different alternatives. The governing
execution, Memory, computer, model, command, and Shell boundaries are already
accepted and remain authoritative.

## Decision

Branespace admits one additional, separately owned saved profile family:

```text
family schema      agent.run.composition_preset.sequential_trusted_host.v1
execution profile  agent.run.sequential.trusted_host.v1
```

It is configuration for exactly ADR-123's sequential trusted-host profile. It
does not alter ADR-127's model-only family, ADR-128's embedding-target family,
or any operation binding.

### Closed Preset State

Every preset records:

```text
preset_id
display_name
agent_provider_id
agent_provider_plugin_id
model_provider_id
model_provider_plugin_id
model_id
memory_mode: disabled | bound
memory_plugin_id?
memory_recall_provider_id?
memory_observe_provider_id?
memory_scope_id?
computer_resource_reference
revision
status: active | deleted
created_at
updated_at
deleted_at?
```

When `memory_mode=disabled`, every Memory field is null. When it is `bound`,
all four Memory fields are present and name one exact same-plugin Recall and
Observe pair plus one exact scope. The computer selection is the opaque host
resource reference already used by ADR-122 and ADR-123. A preset never stores a
mounted seal, descriptor revision, runtime generation, artifact revision,
binding digest, grant, authority, approval, connection, secret, prompt,
computer predicate, delegation allowance, output, or result.

The exact provider/plugin pairs prevent provider identities from being
silently reinterpreted. The computer resource and every provider are resolved
and revalidated at operation preparation; no substitution or fallback is
allowed.

Multiple active presets may coexist. One separate global default may point to
one active preset in this family. Its identity and precedence never overlap the
model-only or embedding defaults. Create is idempotent only for the same id and
document; replacement is a complete compare-and-swap; deletion tombstones the
id and atomically clears this family's default when necessary.

### Durable Truth And Projection

Canonical facts append under the bounded source
`kernel.agent_run.sequential_composition_presets` using:

```text
kernel.agent_run.sequential_composition_preset.created
kernel.agent_run.sequential_composition_preset.replaced
kernel.agent_run.sequential_composition_preset.deleted
kernel.agent_run.sequential_composition_preset.default_set
kernel.agent_run.sequential_composition_preset.default_cleared
```

Family-specific current and default tables are transactional projections of
those events. They are rebuildable and are not a generic profile store. The
model-only and embedding tables, event types, defaults, and documents remain
unchanged.

### Availability, Selection, And Authority

Read inspection returns stored intent separately from momentary availability.
The host compares it with ADR-123's current composition-options projection and
the exact active provider/plugin ownership. Missing, disabled, replaced,
unloaded, incompatible, unconfigured, unhealthy, model-missing, Memory-scope
missing, or computer-resource-missing participants make the preset unavailable
or indeterminate with a bounded reason. Availability is never written back.

A default only preselects fields in trusted local surfaces. Selecting a preset
expands its stored intent; an explicit per-operation selection wins for that
operation without mutating the preset. Preparation still creates and displays
a fresh ADR-123 exact plan, verifies command authority, issues any presenter
challenge, resolves the resource, and obtains every required initial and
in-Run approval. A preset id is never accepted by a provider and never grants,
delegates, or consumes authority.

### Commands And Surfaces

Transport-neutral application services expose current-v5 create and complete
replace plus delete, set-default, clear-default, bounded list, and get
operations. Historical families cannot be newly created, replaced, or selected
as default; only ADR-163's exact v4-to-v5 family transition remains writable.
Mutations admit only trusted `local.cli` and authority-verified `local.http`.
HTTP is authenticated, `no-store`, bounded, and secret-free. Because a
standalone CLI process cannot hold the running host's generation-local resource
reference, its profile commands expose only list, get, delete, and default
administration. Browser drafts remain disposable projections.

After a transport-ambiguous mutation, callers refetch this family and its
default before another command. The command performs no provider invocation or
external effect and does not enter the generic capability-idempotency
namespace.

## Alternatives Considered

- **Add nullable fields to ADR-127's model-only document.** Rejected because it
  would change that closed family and conflate two execution profiles.
- **Store profiles in browser state.** Rejected because browser state is not
  canonical and cannot serve CLI or another Shell projection.
- **Store them in one agent engine's settings.** Rejected because a replaceable
  engine would own cross-plugin selection and could not select among engines.
- **Persist an ADR-123 operation binding or approval.** Rejected because every
  Run must re-resolve current participants and receive fresh exact authority.
- **Create a universal profile store.** Rejected because family meaning,
  availability, precedence, and authority remain contract-specific.

## Consequences

Users can keep several named sequential profiles and explicitly choose their
agent engine, inference provider/model, optional Memory plugin and scope, and
trusted-host computer resource. The configuration is durable, inspectable, and
shared by CLI, HTTP, and Shell while remaining non-authorizing.

The cost is one additional event-first family, projection, default, and public
command contract. Other memory-aware, multi-agent, construction, remote,
scheduled, or isolated-computer families remain unadmitted and cannot reuse
this persistence or precedence by analogy.
