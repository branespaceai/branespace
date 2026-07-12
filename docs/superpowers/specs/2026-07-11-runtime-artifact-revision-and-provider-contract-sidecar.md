# Runtime Artifact Revision And Provider Contract Sidecar Specification

Date: 2026-07-11

Status: Accepted normative companion to ADR-118

Authority: This document inherits only ADR-118's Accepted status and scope.

Governing ADR: ADR-118. No other ADR incorporates this file.

## 1. Scope

This specification fixes the first host-derived runtime artifact revision and
provider-scoped contract sidecar. It adds inspectable runtime identity. It does
not make source or runtime declarations trusted proof of semantic correctness,
and it does not yet change provider selection or binding.

## 2. Manifest Grammar

`runtime_artifacts` is an optional top-level plugin-manifest list. Omission
normalizes to an empty tuple and is omitted from the activation manifest
payload. A non-empty declaration is normalized to sorted path order and is
included in that payload.

Normative limits:

```text
maximum artifact paths per plugin               4096
maximum artifact path depth                       16
maximum one artifact path UTF-8 bytes            1024
maximum one path-component UTF-8 bytes            255
maximum one artifact file bytes              16777216
maximum aggregate artifact bytes             67108864
maximum provider contract declarations per plugin 256
maximum exposed sidecars per inspection          4096
maximum exposed activated identities             4096
maximum UTF-8 field-value bytes per identity slice 1048576
```

Each path:

- is a Unicode-scalar string;
- is non-empty and at most 1024 UTF-8 bytes;
- has at most 16 segments, each at most 255 UTF-8 bytes;
- uses `/` separators only;
- is relative;
- has no empty, `.`, or `..` segment;
- contains no backslash or NUL;
- names one file, not a directory; and
- is unique after exact code-point comparison.

## 3. Stable Artifact Staging

For each sorted path, activation staging:

1. walks from a no-follow source-directory descriptor and opens every
   component directory-relative without following symlinks;
2. requires a regular file;
3. rejects source files with multiple hard links;
4. reads at most 16777217 bytes;
5. records whether any executable bit is set;
6. rejects an oversized result before hashing or copying;
7. compares device, inode, mode, link count, size, modification time, and change
   time before and after the read; and
8. writes the exact bytes to a private temporary stage without following links.

Path traversal is prevented by validated components and directory-relative
opening. A symlink in any declared path component, hard link, FIFO, device,
directory, socket, replacement, or detected in-place mutation fails closed.
The aggregate counter advances incrementally and rejects at 67108865 bytes.

After every file is copied and fsynced, the host derives the revision, makes
the staged tree read-only except for executable bits, and atomically renames
the temporary directory to:

```text
<home>/runtime_artifacts/<64 lowercase revision hex>/
```

If that content-addressed directory already exists, the host verifies every
declared staged file and rejects any extra file, missing file, type mismatch,
mode mismatch, or byte mismatch. It never overwrites an existing revision.

The activation success event includes the exact revision. Staging completes
before the event transaction. An unreferenced completed stage is harmless; an
incomplete Core-published stage is never addressed by an activation event. The
host repeats complete verification inside the activation transaction
immediately before idempotent success or success-event append.

The host-only staging phase result also carries the normalized artifact paths.
The activation service requires exact equality among those paths, the current
manifest declaration, and the staged artifact metadata before it may append
success. The paths need not be duplicated in the event because they already
participate in the pinned manifest digest.

Runtime loading resolves only the event-pinned content-addressed directory,
re-verifies its complete revision, and captures every verified byte in one
bounded snapshot. A host meta-path loader compiles declared Python modules from
that snapshot. It never reopens their pathnames for executable import and never
adds the staged root to `sys.path`. Declared packages use synthetic empty
search locations so undeclared plugin-local submodules cannot fall through to
the filesystem. The host re-verifies the complete stage after registration and
before publication. A plugin with a pinned revision is never imported from its
mutable source directory. The verified staged path set must equal the current
activated manifest path set exactly; a syntactically valid event whose revision
contains a different declared path set fails loading closed.

Successful activation history fixes one revision, including absence, for an
exact durable release identity. A different revision for the same plugin name,
version, and manifest path records `activation_runtime_artifact_drift` on every
retry until explicit release replacement occurs.

Filesystem modes are accidental-mutation controls, not hostile-local-user
containment. A process already acting as the same OS user may delete or alter
owner-controlled files after an event. Subsequent verification then fails
closed. This protocol does not claim signatures, immutable storage, or
persistence against local owner tampering.

## 4. Revision Protocol

The protocol id is:

```text
branespace.plugin_runtime_artifact_revision.v1
```

For each file:

```text
path
executable
size_bytes
content_digest = sha256:<64 lowercase hex>
```

The host hashes `branespace.canonical_json.v1` bytes for this envelope:

```json
{
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "branespace.plugin_runtime_artifact_revision.v1",
  "plugin_id": "ai.branespace.example",
  "artifacts": [
    {
      "path": "runtime.py",
      "executable": false,
      "size_bytes": 123,
      "content_digest": "sha256:..."
    }
  ]
}
```

The resulting revision is `sha256:` plus lowercase SHA-256 hex. Manifest
digest is deliberately not inside this envelope because the sidecar carries
it separately.

Literal artifact and revision vectors must be fixed before acceptance and
independently reproduced without importing the Core revision implementation.

The fixed v1 vector is:

```text
plugin_id = ai.branespace.fixture

a.py
  executable = false
  bytes = alpha
  size_bytes = 5
  content_digest = sha256:8ed3f6ad685b959ead7022518e1af76cd816f8e8ec7ccdda1ed4018e8f2223f8

pkg/runtime.py
  executable = true
  bytes = print(42) followed by LF
  size_bytes = 10
  content_digest = sha256:58a44735ffdfa6b14977516ad6e6e642d477999cd361537028f2d6b99e07ad68

runtime_artifact_revision = sha256:8bf3889e06f5aa3610cb7da1381a301445f26fd3b37a75bc90783396d8fee6c6
```

The independent reproduction uses ordinary sorted-key, compact JSON with
UTF-8 output over the exact envelope above; it does not call the Core digest
implementation.

## 5. Required Coverage

For Python entrypoint `package.runtime:register`, the declared set must include:

```text
package/__init__.py
package/runtime.py
```

and any plugin-local module or resource needed by its handlers. A top-level
`runtime:register` entrypoint must include `runtime.py`.

The entrypoint module must be loaded by the snapshot loader. The resolved
entrypoint callable, provider handlers, and lifecycle handlers must use code
objects produced by that loader from the captured artifact bytes. Current
pathnames, source lookup, and symlink resolution do not establish provenance.
An entrypoint or handler whose code object was not compiled from the snapshot
fails provider validation. Modules outside the staged directory are environment
dependencies, not plugin artifacts under this protocol, and this revision does
not attest them.

## 6. Runtime Declaration

Plugin code supplies exactly:

```text
provider_id
steward_plugin_id
contract_id
contract_digest
```

The declaration object is deeply immutable and uses ADR-117 identifier and
digest rules. It cannot contain capability, plugin, manifest, artifact, risk,
route, authority, or connection fields.

The host publishes exactly:

```text
provider_id
provider_plugin_id
capability_name
activated_manifest_digest
runtime_artifact_revision
steward_plugin_id
contract_id
contract_digest
```

All host-derived strings come from already validated descriptors and snapshots.

## 7. Validation

One runtime declaration is valid only when:

1. exactly one staged provider descriptor matches `provider_id` and plugin id;
2. the activated manifest provides that capability;
3. that provided declaration contains the exact steward/contract/digest source
   reference;
4. the ADR-117 catalog contains exactly one corresponding resolved provided
   reference for the same plugin and capability;
5. the exact package is available without semantic/schema identity conflict;
6. a non-empty artifact revision was derived for this activated plugin; and
7. the sidecar identity is unique within the plugin contribution.

Failure is `failed_provider_validation`; no descriptor, handler, authority,
requirement, hook, or sidecar from that plugin is published.

Handler readiness is not part of sidecar identity. A descriptor-only provider
may publish a valid sidecar but remains non-invokable until the independent
handler gate is satisfied. Duplicate or mismatched handlers still fail the
plugin contribution atomically.

## 8. Publication And Inspection

`RuntimeContribution`, `PluginRuntimeLoadingResult`, and runtime inspection
carry sidecars as sorted tuples. Sort key:

```text
provider_id
steward_plugin_id
contract_id
contract_digest
```

Inspection exposes every sidecar field and aggregate count. It never exposes
artifact bytes, source code, semantic-profile text, schema bodies, verified
snapshot bytes, or plugin-controlled exception text. Import, registration,
entrypoint, and lifecycle failures crossing plugin execution use fixed host
diagnostics. Per-plugin inspection results contain no nested sidecar copies.
The sidecar and activated identity collections are each limited to 4,096
returned records and 1,048,576 aggregate UTF-8 field-value bytes. Total and
omitted counts are returned.

`ActiveCapabilityProviderDescriptor` remains exactly:

```text
provider_id
provider_plugin_id
capability_name
risk_class
```

## 9. Absence Semantics

No source reference creates a sidecar. No runtime declaration means no runtime
contract identity. Legacy providers without declarations may still load in
this phase, but an exact-contract binding accepted later must reject them.

Unrelated invalid source references or sidecars do not globally poison another
plugin. Validation is scoped to each declaration and contribution. Runtime
admission keeps aggregate failures as diagnostics, fails closed for a failed
caller's own contribution, and preserves valid selected routes from unrelated
runtime failures.

## 10. Required Tests

At minimum:

1. omitted/empty/present activation digest behavior;
2. 4096/4097 path, 16/17 depth, 1024/1025 path-byte, 255/256 component-byte,
   16777216/16777217 file-byte, and 67108864/67108865 aggregate boundaries;
3. every invalid path class, duplicate, symlink, hard link, FIFO, directory,
   socket, device, and source mutation;
4. deterministic ordering, executable-bit behavior, and fixed revision vectors;
5. atomic stage publication, existing-stage verification, and activation-event
   pinning;
6. staged entrypoint/package-parent coverage, loader code-object provenance,
   out-of-stage and symlink-path-spoof rejection, and a transient path-mutation
   barrier proving snapshot execution;
7. exact registration field closure and immutable declarations;
8. missing provider, wrong source reference, unresolved reference, digest
   mismatch, duplicate, absent artifacts, missing stage, and modified stage;
9. atomic plugin failure and unrelated-plugin containment;
10. restart-stable bounded inspection, exact record/byte boundaries, omitted
    counts, no nested sidecar bypass, and no body/byte/exception disclosure;
11. unchanged active provider descriptor architecture guard;
12. OpenAI/Ollama legacy-to-current rollover proof and declaration-omission
    negative proof; and
13. complete suite, lint, format, architecture, and independent reproduction.
