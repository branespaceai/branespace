# ADR-118: Activated Runtime Artifact Revision And Provider Contract Sidecar Boundary

Date: 2026-07-11

## Status

Accepted

Clarified with ADR-153's owner-approved 2026-10-25 v5 workspace amendment:
named frontend worker and binary resources are members of the same exact
`runtime_artifacts` set, under unchanged whole-release custody and package
bounds. User-selected physical documents are not runtime artifacts; the browser
file presentation path neither stages them nor changes this revision algorithm.

In-place amended on 2026-09-30 with owner approval: Windows staging may use the
companion's closed local-NTFS handle and protected-DACL protocol instead of POSIX
descriptors and modes. Its platform-local executable rule and narrower directory
durability guarantee are explicit; revision v1, current verification, activation
authority, and the existing POSIX protocol remain unchanged.

Amended by ADR-161 on 2026-09-30: verified historical/current artifacts may prove
completed relevance projection reuse. Current executable identity stays exact;
compatibility supplies no authority and never relabels historical provenance.

Clarified on 2026-09-25 with ADR-016: private loaded-release module namespaces
permit independent verified callbacks without process-wide import swapping.
Code still compiles only from the exact captured artifact; logical module
provenance, worker import exclusions, and stage verification remain mandatory.

Amended by ADR-153 on 2026-09-19: its opt-in v2 installed-view operations require
exact activated provider-sidecar intersection and current runtime identity at
dispatch and result release. This does not widen generic capability routing.

Amended by ADR-159 on 2026-09-15: the already validated mounted release supplies
immutable artifact and contract identity for prepared Profiles. Source edits
outside the lifecycle do not invalidate loaded code. Explicit lifecycle changes
remain authoritative, and new loading or worker launch still verifies pinned
bytes; this is no claim of containment against trusted in-process code.

Amended by ADR-165 on 2026-09-09 for plugin-declared skill resources and the
optional Run-bound skill-reading context. It adds no effect authority or generic
provider invoker; existing public execution packages retain their bytes.

Accepted on 2026-07-11.

Normative companion: docs/adr/companions/2026-07-11-runtime-artifact-revision-and-provider-contract-sidecar.md

Builds on ADR-071, ADR-097, ADR-115, ADR-116, and ADR-117. This ADR does
not authorize capability-contract enforcement during routing or binding and
does not change `agent.run.binding.v1`.

Amended by ADR-133 on 2026-08-21 to allow the standard exact-staged-artifact
loader to construct a fully validated candidate for the closed, monotonic
onboarding runtime expansion. This does not admit general dynamic reload or
artifact replacement.

In-place amendment on 2026-09-02: the old derivation rule reused one plugin's
whole `runtime_artifact_revision` as every embedding provider's
`model.embed.vector_space.v1.provider_artifact_digest`. The new rule preserves
that whole revision as the exact activation and execution identity, and admits
one optional manifest-declared provider/capability artifact subset from which
the host derives a separate domain-separated provider artifact digest. The
reason is to keep unrelated bytes in the same plugin release from changing a
mathematical vector-space identity. The paired ADR-121 amendment governs use
of that digest and exact legacy-vector compatibility; neither amendment treats
the declaration as semantic, transitive-dependency, or remote-service proof.

Amended by ADR-159 on 2026-09-06: tool projections, policy sidecars and per-model tools compatibility stage atomically with their exact provider/package/runtime generation; these facets cannot replace existing source compatibility or provider-contract evidence.

Amended by ADR-121 on 2026-09-11 for semantic compatibility across these
artifact identities: byte changes alone do not imply a changed embedding space.
This ADR continues to require verified current executable provenance and exact
provider/capability declarations; compatibility grants no runtime authority.

## Context

ADR-117 source packages and compatibility references identify plugin-release
claims. They cannot identify which exact runtime provider uses a package or
which executable bytes implement it. One plugin may register several
providers, and source compatibility is not runtime conformance.

The runtime needs a bounded identity fact that binds an exact provider to an
exact activated artifact revision and exact contract package without expanding
the minimal active-provider descriptor. The artifact revision must be derived
by the host from stable bytes, not accepted as an opaque plugin version or a
renamed manifest digest. The provider-to-contract association must publish
atomically with the rest of that plugin's runtime contribution.

Neither fact proves behavioral correctness, source trust, publisher identity,
or sandboxing.

## Decision

branespace accepts two foundational runtime facts:

1. a host-derived **activated runtime artifact revision** for one bounded,
   manifest-declared artifact set; and
2. an atomically published **provider contract sidecar** for one exact runtime
   provider and one exact ADR-117 package.

For an exact operation contract that needs provider-implementation identity,
Core may additionally derive a host-owned **provider runtime artifact facet**
from an optional provider/capability subset of the already verified whole
artifact set. This is a narrower identity over staged bytes, not a second
executable stage, activation identity, routing descriptor, or provider claim
accepted without host verification. This amendment admits that facet only for
`model.embed`.

`ActiveCapabilityProviderDescriptor` remains exactly:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

Whole runtime and package identity live in sidecars, while a scoped provider
artifact identity lives in the host-derived facet. Neither expands this
routing descriptor.

## Manifest Artifact Set

`plugin.json` may declare:

```json
{
  "runtime_artifacts": [
    "provider_runtime/__init__.py",
    "provider_runtime/runtime.py"
  ]
}
```

The list represents an unordered set and is stored in sorted order. Omission
or an explicit empty list preserves the prior parsed and activation-digest
shape. A non-empty declaration participates in the activation manifest digest.

For `model.embed`, `plugin.json` may additionally declare:

```json
{
  "provider_runtime_artifacts": [
    {
      "provider_id": "ai.branespace.example.embedding",
      "capability_name": "model.embed",
      "artifact_paths": [
        "provider_runtime/runtime.py"
      ]
    }
  ]
}
```

Each closed entry names one exact provider/capability identity and one
non-empty, unordered subset of `runtime_artifacts`. Omission or an explicit
empty list preserves the prior parsed and activation-digest shape. Non-empty
entries participate in the activation manifest digest, are unique by
`(provider_id, capability_name)`, and are stored in that identity order with
their paths sorted. If the list is non-empty, it must cover every
`model.embed` provider registered by that plugin exactly once; partial mixing
of scoped and fallback identities inside one plugin is rejected. A dangling
provider, unsupported capability, missing provided-capability declaration,
duplicate identity, empty path set, or path outside the whole artifact set
fails closed.

Artifact names are bounded relative POSIX paths. Core rejects absolute paths,
empty or dot segments, `..`, backslashes, duplicate paths, non-scalar Unicode,
symlinks, directories, devices, FIFOs, and values outside the companion-defined
count, path, file-size, or aggregate-size limits.

## Content-Addressed Activation Stage

Before recording activation success, Core performs stable directory-relative,
no-follow reads of every declared artifact. It derives a domain-separated
revision from the sorted relative paths, executable bits, byte lengths, and
SHA-256 content digests. Those exact bytes are copied to a private content-
addressed stage under the Branespace home and published by atomic rename.

The stage must be complete and verified before an activation event can refer
to it. Core verifies the exact normalized path set and complete staged content
again inside the activation transaction immediately before either idempotent
success or a new success event. Failed activation may leave only an
unreferenced content-addressed stage.

Activation success records `runtime_artifact_revision` when artifacts are
declared. Successful activation history fixes that revision for one durable
release identity. A different revision for the same plugin name, version, and
manifest path is drift and remains blocked across retries; explicit release
replacement is required.

Every new activation success also records the normalized
`provider_runtime_artifacts` list, including an explicit empty list when the
whole-runtime fallback applies. Field presence is a per-plugin compatibility
marker. For ADR-121 only, field absence proves a legacy-shaped activation only
when that event's sequence is strictly earlier than the selected plugin's first
activation-success event whose top-level payload contains
`provider_runtime_artifacts`, regardless of the field's value. Absence at or
after that marker, duplicate top-level keys, or malformed selected-plugin
compatibility provenance makes the legacy proof unavailable. This content-free
evidence does not make the declaration an authority or semantic-conformance
claim.

### Windows Native Staging

Windows admission is limited to a fixed local NTFS volume with persistent ACLs,
proved from retained handles. Every child opens relative to its retained parent
without following reparses; unrepresentable names, aliases, hard links, mutation,
or incomplete custody fail closed. Canonical paths are never normalized for the
OS. The executable boolean is derived from the closed native suffix rule and
round-tripped through exact DACL execute rights, not POSIX mode emulation.
Revisions are platform-local; equal source bytes do not prove cross-OS identity.

Private creation and sealed readback require the current user's ownership and
exact protected current-user/Administrators DACLs. Missing rights or native
primitives reject admission; readonly attributes are not an ACL replacement.
Retained directory handles preserve custody across sealing and no-replace publication.
Mandatory file flushing and exact post-publication verification precede activation.
Windows supplies no directory-fsync or power-loss durability guarantee here;
missing or damaged stages after restart are unavailable, never silently rebuilt.
Current users and administrators remain trusted and can change owner-controlled
ACLs; this is no secrecy, immutability, or containment claim against them.
Native conformance must be demonstrated separately from mock tests or OS selection.

## Revision-Pinned Runtime Loading

Runtime loading resolves the activated revision to the private stage, verifies
it, and captures all declared bytes in one bounded snapshot. Revision-pinned
Python modules compile from that snapshot through a host loader. They are not
imported from the mutable source directory and are not reopened by path during
module execution.

The declared set must include the resolved entrypoint and every plugin-local
parent-package `__init__.py` needed for import. The entrypoint callable and
every registered provider or lifecycle handler must have a code object
compiled by the host snapshot loader from the declared set. Path strings,
`__file__`, source lookup, and symlink resolution are not provenance.

Declared packages receive synthetic non-filesystem search locations, making
undeclared plugin-local relative imports unavailable through the plugin import
path. Core verifies the stage again after entrypoint registration and before
publishing the runtime contribution. Missing, modified, path-mismatched, or
malformed stage data fails closed.

For a declared provider subset, Core also requires the exact registered
`model.embed` handler and exact selected provider-options resolver to have
snapshot-loader code origins in that subset. It derives the provider artifact
digest only from the verified metadata of those declared staged files and the
exact plugin, provider, and capability identities. The whole stage remains the
only executable source and is still verified in full.

The artifact revision identifies the staged plugin bytes. It is not a sandbox,
signature, publisher attestation, or proof that code avoids environment
packages, absolute files, generated code, native dependencies, network access,
or external services. Read-only modes and verification prevent accidental or
Core-controlled drift from being accepted; they do not contain another process
acting as the same local OS user. Later deletion or tampering makes loading
fail closed.

Likewise, a provider subset establishes only a stable identity for the exact
declared files and direct callable origins. It does not prove that the subset
is a complete transitive dependency closure, that the code is semantically
correct, or that remote weights, APIs, or service behavior are immutable. The
provider remains responsible for exposing the strongest honest remote model
revision separately under its operation contract.

## Provider Contract Sidecar

After registering a provider, plugin runtime code may declare:

```text
declare_provider_contract(
    provider_id,
    steward_plugin_id,
    contract_id,
    contract_digest,
)
```

Plugin code cannot supply provider plugin id, capability name, activated
manifest digest, or runtime artifact revision. Core derives those fields from
the registration context, exact provider descriptor, activated manifest, and
verified artifact snapshot.

The resulting sidecar binds:

```text
provider id
provider plugin id
capability name
activated manifest digest
runtime artifact revision
contract steward plugin id
contract id
contract digest
```

The sidecar continues to carry the whole `runtime_artifact_revision`.
Provider-scoped artifact identity does not change its exact eight-field shape.

The declaration must match exactly one compatibility reference on the same
provided capability in the activated manifest, and that reference must resolve
to the exact available ADR-117 package without source-catalog failure. No
provider, wrong capability, missing or unresolved reference, digest mismatch,
duplicate identity, absent artifact set, or artifact drift fails the entire
plugin contribution before publication.

One provider may declare several exact packages from its source compatibility
surface. A sidecar identifies package association; handler readiness remains a
separate invocation gate. The declaration identity within one provider is:

```text
(provider_id, steward_plugin_id, contract_id, contract_digest)
```

Core never infers a sidecar from source references alone.

## Atomic Publication And Failure Containment

Provider descriptors, handlers, authority descriptors, downstream
requirements, lifecycle hooks, agent requirements, and provider contract
sidecars and provider runtime artifact facets stage in one plugin
`RuntimeContribution`. If any artifact, facet, or sidecar check fails, none of
that plugin's contribution is published. Unrelated valid plugins remain
eligible.

The active registry is sealed before the process-local generation is exposed.
Admission fails globally only for source, lifecycle, or activation uncertainty,
or when the caller's own runtime contribution failed. An unrelated invalid
contribution cannot disable a valid selected route.

Exceptions crossing plugin execution are reduced to fixed host diagnostics.
Plugin exception text, source bodies, verified snapshots, and artifact bytes
are not exposed.

## Inspection

Bounded local runtime inspection exposes activated artifact revisions and
published sidecars. Each new identity collection returns at most 4,096 records
and at most 1,048,576 aggregate UTF-8 field-value bytes, with explicit total
and omitted counts. Per-plugin results do not carry nested sidecar copies that
could bypass those limits.

Inspection does not expose semantic-profile or schema bodies, plugin exception
text, byte snapshots, or artifact contents.

## Absence And Enforcement

A provider without a runtime declaration has no sidecar. In this compatibility
phase, absence alone does not disable legacy providers that are not selected by
an exact-contract consumer.

For provider artifact identity, omission or emptiness of the plugin's entire
`provider_runtime_artifacts` family deliberately makes all of its embedding
providers fall back to the whole `runtime_artifact_revision`. It does not
derive a differently hashed whole-set surrogate, so existing manifests and
exact historical values retain their meaning.

This ADR does not enforce contract intersection during generic routing,
`model.infer`, `agent.run`, or future role binding. A later accepted operation
boundary must require, in that operation's scope:

```text
trusted exact source package
AND consumer contract requirement
AND provider source compatibility reference
AND exact provider runtime sidecar
AND activated manifest and runtime generation
AND policy and authority
```

No global catalog-validity boolean may replace this scoped intersection. A
sidecar proves neither semantic conformance nor permission.

## Non-Goals

ADR-118 does not add signatures, publisher or marketplace trust, semantic
conformance proof, contract negotiation, ranges, aliases, provider precedence,
sidecar-based routing or binding enforcement, dynamic reload, generic runtime
capability invocation, memory or computer-resource implementations, new
durable sidecar tables, transitive dependency analysis, remote-service
attestation, or hostile-local-user containment.

## Consequences

Activated providers can expose stable, inspectable byte identity and exact
contract association without making source claims executable authority or
expanding the routing descriptor. Atomic contribution publication contains
invalid plugin state. The remaining deliberate gap is enforcement: trust,
compatibility, binding, policy, and authority still must be intersected by a
concrete consumer in its own operation scope. ADR-121 performs that
intersection only for `model.embed`; it does not turn these identities into a
generic binding rule.

An embedding provider may now retain one vector-space artifact identity across
a release that changes only unrelated staged bytes, while the whole activated
runtime remains exact and drift-sensitive. The cost is a narrow release-owner
declaration whose completeness the host cannot prove beyond direct callable
origins; undeclared providers remain conservatively coupled to the whole
runtime artifact.
