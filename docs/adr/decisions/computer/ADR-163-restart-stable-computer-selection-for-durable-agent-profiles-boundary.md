# ADR-163: Restart-Stable Computer Selection For Durable Agent Profiles Boundary

Date: 2026-09-05

## Status

Accepted

Accepted on 2026-09-05 after ordinary product testing proved that a named sequential
profile became unavailable after every Core restart even though the user had not
changed its computer selection. The owner required one uniform profile lifecycle
without exposing an internal managed-versus-user-authored distinction.

Amends: ADR-122, ADR-123, ADR-135, ADR-146, ADR-148

Builds on ADR-006, ADR-023, ADR-097, ADR-117, ADR-118, ADR-134, and ADR-147.

Amended by ADR-159 on 2026-09-06 for stable computer selection in tool profiles, and on 2026-09-11 for explicit family-v5 upgrades at the same identity/default; startup grants nothing and performs no tool upgrade. Its 2026-09-13 stable-context amendment uses v4 excluding exactly three transient computer/host handles. Its owner-approved 2026-09-30 context v5 additionally replaces only operational Memory commitments with host-derived intent; computer selection, exact Run bindings and currentness stay unchanged. Historical v3/v4 grants never authorize v5, which requires explicit new review without conversion, backfill or migration. Fresh semantically equivalent preparation may reuse unrevoked v5 consent; stale preparations and revoked grants never revive.

## Context

ADR-122 deliberately gives every mounted computer resource a fresh opaque `resource_reference`. That reference dies with its mounted Core generation so an
old operation cannot be replayed against a new provider artifact, policy, principal,
or resource binding. ADR-123 carries it into each newly prepared sequential Run.

ADR-135 nevertheless stored the same generation-local reference as durable
profile intent. ADR-146 repaired the onboarding-managed default by replacing
its reference on startup when exactly one first-party local resource was ready.
That repair did not apply to another named profile. A profile selecting a local
Ollama model therefore remained present after restart but was unavailable only
because its otherwise unchanged computer reference had expired.

This is not meaningful user-visible drift. A person selected a logical
computer resource, not one Core process's anti-replay handle. Recreating the
profile after each restart loses durable continuity, while rewriting every
profile to whichever resource happens to be available would silently
substitute providers and contradict the original selection.

ADR-123 requires one computer participant per Run, not one computer resource
in the whole runtime. Its composition-options contract permits several mounted
resources. Sole availability, registry order, a display label, a safe
descriptor digest, or an alias-collapsed physical-resource lock therefore
cannot recover durable selection identity. In particular, the safe descriptor
intentionally excludes provider identity and can be equal for two different
provider facets.

The admission gate is met. A real saved profile and ordinary restart force a
choice over durable identity, provider conformance, event-backed migration, and
the boundary between configuration and operation authority. Persisting the
live reference, rebinding every profile, storing a stable logical selection,
and requiring manual recreation have materially different safety and product
tradeoffs. The choice applies to any conforming computer provider and is not an
endpoint, fixture, or one-provider workaround.

## Decision

### Separate Durable Selection From A Live Resource Handle

Branespace distinguishes two identities:

```text
computer_selection_id   restart-stable logical profile selection
resource_reference      generation-local exact operation handle
```

`computer_selection_id` is an opaque, non-secret, host-authored `sha256:`
value using digest protocol `computer.resource.selection_id.v1`. It is stable
across an ordinary Core restart and provider artifact upgrade only while the
exact provider plugin, provider, and provider-owned logical resource identities
remain unchanged.

The host derives it from the private mounted binding's exact tuple:

```text
provider_plugin_id
provider_id
provider_resource_id
```

The digest is SHA-256 over the shared canonical JSON encoding of this exact
domain-separated envelope:

```json
{"canonical_json_protocol":"branespace.canonical_json.v1","digest_protocol":"computer.resource.selection_id.v1","selection":{"provider_plugin_id":<exact>,"provider_id":<exact>,"provider_resource_id":<exact>}}
```

The fixed first-party local-macOS selection vector is
`sha256:823fde4df081e008e64793cea982cf7541103a7c529bf7f0d49a6fef5f02cd5d`.
Providers and callers never author the resulting id, and the raw tuple does not
enter the safe computer descriptor or durable profile projection. The id is
not a bearer token, provider callback input, permission, approval, grant,
route, connection, physical-resource lock, or proof that a current resource
exists.

The existing `provider_resource_id` now carries a provider conformance duty for
profile-selectable resources: the same provider must retain it for the same
logical selectable resource across resolver calls, mounts, process restarts,
and artifact upgrades. It must rotate when that logical resource changes. A
provider-id, plugin-id, or resource-id change is a different selection even if
the safe descriptor or physical authority appears equivalent. Provider aliases
are never substituted through a shared physical-resource lock.

This logical identity does not weaken ADR-122 currentness. Every mount still
creates a fresh `resource_reference`, descriptor seal, private binding,
generation id, artifact revision, policy digest, limits digest, and readiness
state. Any drift governed by ADR-122 continues to rotate or invalidate that
live state.

### Current Sequential Preset Family V5

The current durable family is:

```text
agent.run.composition_preset.sequential_trusted_host.v5
```

It replaces v4's stored `computer_resource_reference` with exactly one
`computer_selection_id`. Every other v4 selection remains unchanged, including
the optional image-generation and Web-search provider/plugin/model triples.
Family v5 continues to map only to the unchanged current execution profiles:

```text
agent.run.sequential.conversation_tools_trusted_host.v4
agent.run.sequential.conversation_contextual_tools_trusted_host.v5
```

No Agent execution package, request schema, provider callback, native-tool
contract, or operation-authority scope changes. Preset families v2, v3, and v4
remain exact readable historical state and cannot be created, chosen for a new
submission, or silently reinterpreted as v5. An already accepted nonterminal
turn bound to v4 may finish only through the closed compatibility resolution
below; v2 and v3 retain their prior historical-only meaning.

A trusted create or complete-replace surface presents a current composition option through its generation-local `resource_reference`.
The host resolves that exact reference against the current private mounted binding and persists only the derived id. A transport without
current mounted-generation custody, including the standalone CLI, cannot create or complete-replace; it remains limited to read, delete,
and default administration. An arbitrary caller-supplied selection id or private provider tuple cannot create a profile binding.

Read inspection returns stored selection intent separately from momentary
availability. Current `agent.run.sequential.composition_options.v2`, schema
version 2, adds the opaque `computer_selection_id` beside each live reference
and safe descriptor. Options v1 remains an exact historical identity outside
current registration; there is no version negotiation. The selection id does not enter
ADR-122's generic safe descriptor or inspection record, the raw provider tuple
is never exposed, and the Agent worker never receives the options catalog.

### Exact Resolution On Every Run

Availability inspection and Run preparation derive the selection id for each
current validated mounted binding and require exactly one eligible, ready match
to the stored value. Zero matches make the profile unavailable. More than one
match, a duplicate logical identity, malformed provider state, or any
currentness failure is indeterminate and fails closed. Neither case selects a
resource by order or fallback.

Only after that match does the host expand the saved selection into the
resource's current generation-local `resource_reference`. ADR-123 then performs
its unchanged complete preparation flow: exact participant resolution,
resource and provider revalidation, binding and plan sealing, policy checks,
presenter challenge, finite delegation, and every required initial and in-Run
approval. The saved selection grants no computer effect and cannot revive a
stale plan.

Safe-descriptor change does not rewrite a profile. It is evaluated as current
planning and binding state, and incompatible trust, target, contract, policy,
limits, readiness, or runtime state still blocks preparation. Selection
continuity means only that the same declared logical resource can be considered
again; it is never evidence that the resource remains safe or authorized.

### One-Time V4 Migration Requires Durable Exact Lineage

The host may derive one v4 selection tuple only from these closed proofs:

1. the stored v4 reference still resolves to one exact current mounted binding;
   or
2. the same reference occurs in canonical host-authored ADR-146 managed-default
   resource lineage and fully revalidated canonical `kernel.job.created` sequential Job binding(s) carrying that reference in `computer_binding`.

The second proof is limited to a reference proved through the deterministic managed identity; it neither requires nor confers managed ownership on another profile that holds it. Each Job
event must be the unique `kernel.runtime` creation event for its Job, record its creation state as `queued`, and match the metadata's initiator actor.
Its mirrored Job row must match immutable id, type, and canonical payload; current state may differ only when its full durable lifecycle and current state validate. Event and row
must pass the immutable recorded sequential-Job, outer-binding, computer-binding, and digest checks. Every
qualifying Job binding for the reference must yield one identical exact
`provider_plugin_id`, `provider_id`, and `provider_resource_id` tuple. The managed
event proves host authorship of the historical reference; the Job binding
proves its provider-owned logical identity. Neither alone suffices. The host
derives the selection id from that tuple and requires one exact current ready
match; no singleton can supply a missing historical resource identity.

If the exact v4 profile revision is not referenced by a nonterminal durable
conversation turn, startup or another bounded reconciliation may
compare-and-swap it once into v5. Automatic migration preserves the profile id,
display name, and every non-computer selection. If the exact revision is also
the family default, the same transaction refreshes that pointer. The ordinary
complete replacement event records the new family and selection id; the old
snapshot remains canonical historical truth.

If a nonterminal turn retains that exact v4 profile revision, automatic
migration must skip it. An already accepted queued turn whose existing durable
state machine still permits fresh Run preparation may alone use the same closed
lineage proof to obtain the current live resource reference and finish. This
does not make v4 available to a new turn, mutate the queued turn's selection,
resume a non-resumable Run, or reconstruct or retry an uncertain effect. A
later reconciliation may migrate the profile only after no nonterminal turn
references the old revision.

Direct computer-resource listing, preparation, approval, and execution APIs
never accept a stale reference, selection id, or legacy alias; their existing
same-generation reference rule is unchanged. The compatibility path is
strictly internal to the already-bound turn and returns only the freshly
resolved reference to the normal ADR-123 preparation boundary.

Migration and compatibility never infer lineage from one current resource,
display name, profile shape, model choice, descriptor, physical lock, actor,
order, or availability. In proof two, any absent, duplicate, malformed, or
conflicting event, Job row, binding, or tuple invalidates lineage. A multiply
matching current selection makes the profile visible with “computer selection
needs updating” and performs no mutation or fallback.

An explicit trusted edit can select a current computer and compare-and-swap an
eligible active v4 profile, default or non-default, into a complete v5 document
without recreating its identity. As a deliberate complete replacement, it may
change other fields. An exact default pointer refreshes in the same transaction;
revision, default, or nonterminal-turn conflict fails closed. Historical v2/v3
retain ADR-148's historical-only meaning and receive no generic bridge.

The family migration itself preserves the display name. Once the exact ADR-146 managed
default is v5, a separate one-time compare-and-swap may modernize only exact
legacy `Standard agent — {same model}` to `Agent — {same model}`. Other names and profiles are unchanged;
an exact no-op returns without mutation. Every mutating v5 complete replacement, including managed name/tool reconciliation or a trusted user edit, must in the same transaction prove no nonterminal durable turn retains its exact current revision;
any such turn blocks mutation. This modernization may be one additional event during first upgrade. After these one-time changes, an ordinary
restart changes only momentary availability and the resolved reference; it does
not append a profile event or rotate the revision.

### One Product Concept: Profiles

All v5 profiles have the same persistence, availability, selection, and repair
lifecycle whether first created during onboarding or later edited by a user.
The deterministic onboarding-managed id remains an internal ownership proof
only for the bounded host changes ADR-146 permits, such as first-run default
construction and optional-role reconciliation. It is not a distinct product
profile type and does not control restart survival.

Human-facing surfaces call these objects **Profiles**. They may identify the
default or explain initial configuration, but do not present “standard profile”
and “custom profile” as different lifecycle classes. A user-authored profile is
never adopted for managed mutation merely because its document resembles it.

### Authority And Security Remain Unchanged

Selection derivation, profile creation, migration, availability inspection,
and restart resolution perform no model request, computer operation, tool call,
connection use, credential read, grant, approval, or external effect. They
cannot retry an uncertain effect. The selection id must stay out of secrets,
provider requests, generic effect authority, and Agent-authored routing.

Durable events remain canonical profile truth. Current profile tables and
availability are rebuildable projections. A safe automatic or explicit family
transition appends the ordinary complete profile snapshot under
compare-and-swap rather than editing an old event or row in place. A failed or
interrupted transition leaves the prior profile exact and recoverable.

## Alternatives Considered

- **Make `resource_reference` stable across restart.** Rejected because that
  handle is an intentional generation and anti-replay boundary for computer
  authority.
- **Rebind every saved profile to the sole ready resource on startup.** Rejected
  because ADR-123 permits several resources and availability is not evidence of
  the user's prior provider or resource selection.
- **Use the safe descriptor digest as identity.** Rejected because it excludes
  provider identity, changes with ordinary safe semantic drift, and may be
  equal for distinct provider facets.
- **Use the physical-resource lock as identity.** Rejected because it
  intentionally collapses provider aliases that share one physical authority
  and therefore cannot preserve the selected provider lineage.
- **Persist the raw private provider tuple in the profile.** Rejected because
  the host can derive an opaque id without exposing private binding and routing
  facts through public profile state.
- **Require every affected profile to be recreated manually.** Rejected as the
  normal lifecycle. Explicit one-time reselection remains the only honest
  recovery when legacy data contains no unambiguous lineage.

## Consequences

Named profiles now preserve the user's logical computer choice across ordinary
Core restarts without preserving any operation authority or producing startup
revision churn. Model, Memory, image-generation, and Web-search selections are
unaffected, so a local-model profile remains the same profile after restart.

Computer providers that want restart-stable profile selection must maintain a
truthful stable `provider_resource_id` for each logical resource. Deliberate
provider or logical-resource identity changes make the profile unavailable
until the user chooses again; they are never treated as harmless artifact
upgrades.

The cost is one new opaque digest identity, preset family v5, exact current-generation
resolution, a bounded one-time v4 migration, and a narrow compatibility path for
already accepted nonterminal v4 turns. Unknowable legacy lineage cannot be repaired
by guessing, but remains visible and can be upgraded with one explicit choice.
