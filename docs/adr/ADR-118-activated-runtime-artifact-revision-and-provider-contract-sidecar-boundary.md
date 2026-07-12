# ADR-118: Activated Runtime Artifact Revision And Provider Contract Sidecar Boundary

Date: 2026-07-11

## Status

Accepted

Accepted on 2026-07-11.

Normative companion: docs/superpowers/specs/2026-07-11-runtime-artifact-revision-and-provider-contract-sidecar.md

This ADR extends ADR-008, ADR-016, ADR-063, ADR-072, ADR-079, ADR-097,
ADR-115, ADR-116, and ADR-117. It does not authorize capability-contract
enforcement during routing or binding and does not change
`agent.run.binding.v1`.

## Context

ADR-117 added exact source capability-contract packages and plugin-capability
compatibility references. It deliberately did not call those declarations
runtime provider conformance: one plugin release may register multiple
providers, and a source manifest cannot identify which exact runtime artifact
implements which package.

The next boundary needs an exact runtime fact without expanding
`ActiveCapabilityProviderDescriptor`. A valid fact must bind:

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

The runtime artifact revision cannot be an opaque plugin-supplied version and
cannot be the manifest digest renamed. It must be derived by the host from a
bounded set of stable artifact bytes. At the same time, the sidecar remains a
declaration by plugin code. Hashing code identity does not prove semantic
correctness, trust, or safe behavior.

## Decision

branespace adds two separate runtime facts:

1. a host-derived **activated runtime artifact revision** for a bounded,
   manifest-declared artifact set; and
2. an atomically published **provider contract sidecar** for an exact runtime
   provider and exact ADR-117 package.

The four-field active provider descriptor remains unchanged.

### Manifest Artifact Set

`plugin.json` gains one optional top-level field:

```json
{
  "runtime_artifacts": [
    "provider_runtime/__init__.py",
    "provider_runtime/runtime.py"
  ]
}
```

The field is an unordered set represented as a list. The host validates and
stores it in sorted order. Omission or an explicit empty list preserves the
prior parsed and activation digest shape. Non-empty presence participates in
the activation manifest digest.

Artifact paths are bounded relative POSIX paths. Absolute paths, empty or dot
segments, `..`, backslashes, duplicate paths, non-scalar Unicode, symlinks,
directories, devices, and FIFOs are rejected. Exact count, path, per-file, and
aggregate limits are fixed by the sole normative companion declared in
`Status`.

### Content-Addressed Artifact Stage

During activation, before the success event is appended, the host performs
stable directory-relative no-follow reads of every declared artifact. It
derives one domain-separated revision from sorted relative paths, executable
bits, byte lengths, and SHA-256 content digests, then copies those exact bytes
into a private content-addressed stage under the Branespace home. The stage is
completed by atomic rename and verified before the activation transaction may
record success. A failed activation may leave only a harmless unreferenced
content-addressed stage; no activation event points to an incomplete stage.

The activation success event records `runtime_artifact_revision` when the
manifest declares artifacts. The host repeats complete stage verification
inside the activation transaction immediately before returning an idempotent
success or appending a success event. Runtime loading resolves that revision to
the private stage and captures the complete verified bytes in one bounded
snapshot. Revision-pinned Python modules compile from that snapshot through a
host loader; they are never reopened by pathname for import and are never
imported from the mutable source directory. The host verifies the stage again
after entrypoint registration and before publication. A missing, modified, or
malformed stage fails closed.

The host staging phase also returns the exact normalized artifact paths.
Activation requires those paths to equal the manifest declaration, and runtime
loading independently requires the verified staged paths to equal the current
activated declaration. A syntactically valid event that names a revision with
a different path set therefore cannot load as the current manifest.

Successful activation history also fixes the runtime artifact identity for one
durable release identity. A different revision for that same plugin name,
version, and manifest path records drift and remains blocked across retries;
only explicit release replacement may establish a new revision.

The declared set must contain the resolved Python entrypoint source and every
plugin-local parent-package `__init__.py` needed to import it. The resolved
entrypoint callable and every provider or lifecycle handler must use a code
object compiled by the host snapshot loader from that exact artifact set.
Pathnames, `__file__`, source lookup, and symlink resolution are not provenance.
This prevents a staged module from re-exporting an entrypoint or registering a
handler whose executable code came from mutable source outside the revision.

The snapshot loader gives declared packages synthetic, non-filesystem search
locations, so undeclared plugin-local relative imports are unavailable from the
runtime import path. This first revision still does not prove the
absence of provider code that imports environment packages, reads absolute or
external files, executes generated code, loads native dependencies, or calls
external services. Those behaviors remain governed by capabilities, policy,
packaging/trust, and later containment work. The revision identifies the
staged plugin bytes; it is not a sandbox or publisher attestation.

Private read-only modes and verification prevent accidental/Core-controlled
mutation from being accepted. They do not make files immutable against an
arbitrary process already acting as the same local OS user. Such post-event
deletion or tampering causes later runtime loading to fail closed; ADR-118 does
not claim signed storage, hostile-local-user containment, or persistence
against owner tampering.

### Runtime Declaration API

After registering a provider, plugin runtime code may call a narrow method
equivalent to:

```text
declare_provider_contract(
    provider_id,
    steward_plugin_id,
    contract_id,
    contract_digest,
)
```

Plugin code cannot supply provider plugin id, capability name, activated
manifest digest, or runtime artifact revision. Core derives those values from
the registration context, matching provider descriptor, activated manifest,
and host artifact snapshot.

The declaration must match exactly one provided-capability compatibility
reference in the same activated manifest. That reference must resolve without
ADR-117 source-catalog failure codes to the exact available package. A
declaration with no provider, wrong capability surface, absent or unresolved
source reference, mismatched digest, duplicate identity, missing artifact set,
or changed artifact revision fails the whole plugin contribution before
publication.

One provider may declare multiple exact packages from its source compatibility
surface. Sidecar identity requires exactly one provider descriptor but does not
require handler readiness; handler validation remains an independent invocation
gate. The sidecar identity is:

```text
(provider_id, steward_plugin_id, contract_id, contract_digest)
```

### Atomic Publication

Provider descriptors, handlers, authority descriptors, downstream
requirements, lifecycle hooks, agent requirements, and provider contract
sidecars stage in one `RuntimeContribution`. If any sidecar or artifact check
fails, none of that plugin's runtime contribution is published. Unrelated
valid plugins remain eligible. The active capability registry is sealed before
the process-local generation is exposed. Runtime failure diagnostics remain
visible, but admission fails globally only for source/lifecycle/activation
uncertainty or when the caller's own runtime contribution failed. An unrelated
failed contribution cannot disable a valid selected route.

`PluginRuntimeLoadingResult` and bounded local runtime inspection expose the
published sidecars and artifact revision. Each new identity collection exposes
at most 4,096 records and at most 1,048,576 aggregate UTF-8 field-value bytes,
with total and omitted counts. Inspection strips nested sidecar copies from
per-plugin load results so no alternate object path bypasses those limits.
Source profile/schema bodies, plugin exception text, verified byte snapshots,
and artifact bytes are never exposed. Import, registration, entrypoint, and
lifecycle exceptions crossing plugin execution use fixed host diagnostics.

### Absence And Enforcement

A provider with no runtime declaration has no sidecar. Core does not infer one
from a source reference. In this compatibility phase, absence does not disable
legacy providers that are not selected by an exact-contract consumer.

ADR-118 does not yet enforce consumer/provider intersection during generic
routing, `model.infer`, `agent.run`, or future role binding. A later accepted
binding decision must require, in its own operation scope:

```text
trusted exact source package
AND consumer contract requirement
AND provider source compatibility reference
AND provider runtime sidecar
AND activated manifest/runtime generation
AND policy and authority
```

No global catalog-validity boolean may replace that scoped intersection.

## First Proof

The repo-local OpenAI and Ollama model provider releases become the first
proof. Their releases advance from `0.1.1` to `0.1.2`; each declares its exact
runtime artifact source file and registers a provider sidecar for
`model.infer.v1` with package digest:

```text
sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391
```

Their plugin versions increase and must follow explicit release replacement,
enablement, activation, any required reauthorization, and server restart.
The rollover proof begins from a behavioral `0.1.1` fixture with the exact
source compatibility reference but no artifact declaration or runtime sidecar,
replaces it at the same source path, and verifies the `0.1.2` sidecar in a
fresh process.

The external agentic-engine plugin remains outside this repository. It may
adopt the same runtime artifact and sidecar declarations only after this Core
decision is accepted and independently pinned.

## Explicit Non-Goals

ADR-118 does not add:

- proof that implementation behavior satisfies a semantic profile;
- signatures, publisher trust, marketplace attestations, or remote trust;
- generic contract negotiation, ranges, aliases, or provider precedence;
- routing or binding enforcement based on sidecars;
- dynamic plugin reload;
- memory, computer-resource, tool, or agent implementations;
- a generic runtime command/capability API; or
- a migration or durable sidecar table.

## Acceptance Gate

ADR-118 may move to Accepted only when one Core revision proves:

1. bounded immutable manifest artifact declarations, activation-digest
   coverage, and omission compatibility;
2. stable no-follow staging, atomic content-addressed publication, activation
   event pinning, and fixed digest vectors;
3. staged entrypoint, parent-package, and loader-owned code-object provenance
   coverage for provider/lifecycle handlers, including pathname-spoof and
   verified-byte import race closure;
4. a narrow runtime declaration API with host-derived identity fields;
5. exact resolved ADR-117 source-reference validation;
6. per-plugin atomic failure with unrelated-plugin containment;
7. unchanged four-field active provider descriptors;
8. bounded local inspection with total/omitted counts, no nested identity
   bypass, and no source bodies, exception text, snapshots, or artifact bytes;
9. OpenAI and Ollama proof declarations and lifecycle rollover tests;
10. adversarial path, file, race, duplicate, malformed, and forged-identity
    matrices; and
11. focused and complete tests, lint, formatting, architecture checks, and an
    independent security review passing.

Acceptance evidence from the accepting Core worktree:

- all 2,257 tests passed;
- all 244 architecture and capability-contract architecture tests passed;
- the 219-test runtime artifact, sidecar, provider-runtime, first-party
  rollover, and model-inference focus matrix passed;
- Ruff lint, Ruff format verification across 541 files, and `git diff --check`
  passed; and
- independent security/filesystem and architecture/documentation closure
  reviews completed after remediation. The final governance-only finding was
  resolved by this acceptance and the matching companion status below.
