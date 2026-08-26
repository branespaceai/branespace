# ADR-118: Activated Runtime Artifact Revision And Provider Contract Sidecar Boundary

Date: 2026-07-11

## Status

Accepted

Accepted on 2026-07-11.

Normative companion: docs/adr/companions/2026-07-11-runtime-artifact-revision-and-provider-contract-sidecar.md

Builds on ADR-071, ADR-097, ADR-115, ADR-116, and ADR-117. This ADR does
not authorize capability-contract enforcement during routing or binding and
does not change `agent.run.binding.v1`.

Amended by ADR-133 on 2026-08-21 to allow the standard exact-staged-artifact
loader to construct a fully validated candidate for the closed, monotonic
onboarding runtime expansion. This does not admit general dynamic reload or
artifact replacement.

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

branespace accepts two separate runtime facts:

1. a host-derived **activated runtime artifact revision** for one bounded,
   manifest-declared artifact set; and
2. an atomically published **provider contract sidecar** for one exact runtime
   provider and one exact ADR-117 package.

`ActiveCapabilityProviderDescriptor` remains exactly:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

Artifact and package identity live in sidecars rather than expanding this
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

The artifact revision identifies the staged plugin bytes. It is not a sandbox,
signature, publisher attestation, or proof that code avoids environment
packages, absolute files, generated code, native dependencies, network access,
or external services. Read-only modes and verification prevent accidental or
Core-controlled drift from being accepted; they do not contain another process
acting as the same local OS user. Later deletion or tampering makes loading
fail closed.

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
sidecars stage in one plugin `RuntimeContribution`. If any artifact or sidecar
check fails, none of that plugin's contribution is published. Unrelated valid
plugins remain eligible.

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
durable sidecar tables, or hostile-local-user containment.

## Consequences

Activated providers can expose stable, inspectable byte identity and exact
contract association without making source claims executable authority or
expanding the routing descriptor. Atomic contribution publication contains
invalid plugin state. The remaining deliberate gap is enforcement: trust,
compatibility, binding, policy, and authority still must be intersected by a
future concrete consumer in its own operation scope.
