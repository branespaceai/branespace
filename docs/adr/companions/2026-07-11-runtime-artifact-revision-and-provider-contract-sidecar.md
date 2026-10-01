# Runtime Artifact Revision And Provider Contract Sidecar Specification

Date: 2026-07-11

Status: Accepted normative companion to ADR-118

Authority: This document inherits only ADR-118's Accepted status and scope.

Governing ADR: ADR-118. No other ADR incorporates this file.

## 1. Scope

This specification fixes the first host-derived runtime artifact revision and
provider-scoped contract sidecar, plus ADR-118's 2026-09-02 optional
provider/capability artifact subset. It adds inspectable runtime identity and
one narrower host-derived identity for `model.embed`. It does not make source
or runtime declarations trusted proof of semantic correctness, and it does not
itself grant provider selection, binding, or invocation authority.

## 2. Manifest Grammar

`runtime_artifacts` is an optional top-level plugin-manifest list. Omission
normalizes to an empty tuple and is omitted from the activation manifest
payload. A non-empty declaration is normalized to sorted path order and is
included in that payload.

`provider_runtime_artifacts` is an optional top-level list of closed objects:

```json
{
  "provider_id": "ai.branespace.example.embedding",
  "capability_name": "model.embed",
  "artifact_paths": ["provider_runtime/runtime.py"]
}
```

Each object contains exactly `provider_id`, `capability_name`, and
`artifact_paths`. This amendment accepts only `model.embed`; the capability
must occur in the same manifest's `capabilities.provides`. `artifact_paths` is
a non-empty subset of that manifest's `runtime_artifacts`, uses the same path
grammar and bounds, and normalizes to sorted order. Entries are unique and
sorted by `(provider_id, capability_name)`. If the normalized list is
non-empty, runtime validation requires it to cover every `model.embed` provider
registered by the plugin exactly once; a plugin cannot mix scoped declarations
with implicit whole-runtime fallback.

`provider_id` and `capability_name` use the existing non-empty, unpadded,
lowercase dotted-identifier grammar. No aliases, ranges, or provider version
selectors are admitted.

Omission or explicit `[]` normalizes to an empty tuple and is omitted from the
activation manifest payload, preserving legacy manifest digests. A non-empty
normalized list is included in that payload. At most 4,096 entries are
accepted; the manifest's existing source-byte bound remains independently in
force.

Normative limits:

```text
maximum artifact paths per plugin               4096
maximum artifact path depth                       16
maximum one artifact path UTF-8 bytes            1024
maximum one path-component UTF-8 bytes            255
maximum one artifact file bytes              16777216
maximum aggregate artifact bytes             67108864
maximum provider runtime artifact declarations  4096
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

On POSIX, for each sorted path, activation staging:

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
success. Whole-stage paths need not be duplicated in the event because they
already participate in the pinned manifest digest. Every new success event
also carries the exact normalized `provider_runtime_artifacts` list, including
`[]` for whole-runtime fallback. The field is compatibility provenance for
later ADR-121 legacy-pin admission. Field absence is legacy evidence only under
Section 9's per-plugin sequence rule; absence alone is not proof.

Runtime loading resolves only the event-pinned content-addressed directory,
re-verifies its complete revision, and captures every verified byte in one
bounded snapshot. A host snapshot loader compiles declared Python modules from
that snapshot. Verified in-process callbacks may use private loaded-release
module namespaces; the clean-exec worker bootstrap retains its isolated
meta-path loader. Both preserve complete logical imported-module evidence and
exact compiled-code provenance. Private namespace identity supplies no durable
release, permission, provider, or execution authority. It never reopens their pathnames for executable import and never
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

After full-stage verification, the host selects a provider declaration's exact
file metadata from that verified snapshot and derives its scoped provider
artifact digest. It does not stage or load a second tree. Before retaining the
facet, it requires exactly one registered `model.embed` provider with the
declared identity, and requires both its registered handler and selected
provider-options resolver callables to have snapshot-loader code origins among
the declared paths. The check uses original callable code identity before any
host retention wrapper. Missing, duplicate, capability-mismatched, or
out-of-subset direct origins fail the plugin contribution before publication.

Filesystem modes are accidental-mutation controls, not hostile-local-user
containment. A process already acting as the same OS user may delete or alter
owner-controlled files after an event. Subsequent verification then fails
closed. This protocol does not claim signatures, immutable storage, or
persistence against local owner tampering.

### 3.1 Windows Native Equivalent

The 2026-09-30 amendment admits one Windows adapter while preserving Section 2's
canonical path grammar, Section 4's revision v1 and all count/byte bounds. Windows
does not reinterpret an existing POSIX revision. The following rules replace only
POSIX filesystem mechanics; activation and snapshot loading above remain exact.

- Admission requires a retained root handle whose resolved volume-GUID root is
  a fixed local volume and whose handle-derived filesystem facts identify NTFS
  with persistent ACLs. UNC, remote/mapped shares, other filesystems, or unavailable
  proofs fail closed; a drive letter is not sufficient evidence.
- Before native lookup, reject drive/device/UNC syntax, ADS/colon, forbidden or
  control characters, reserved device names including extension and superscript
  aliases, trailing dot/space, and names the OS cannot represent exactly. Retain
  canonical code points: do not case-fold, trim, or rewrite the artifact identity.
  Exact directory enumeration and stable file identities must reject case or
  short-name aliases and duplicate physical files, including in case-sensitive
  directories. Only declared files and their necessary parent directories occur
  in the completed tree; named streams are not admitted.
- Open roots without following reparses, then open one validated component at a
  time with `NtCreateFile` relative to the retained parent directory handle and
  `FILE_OPEN_REPARSE_POINT`. Reject every reparse attribute and non-regular or
  multiply linked file. Retain the relevant handles, compare stable volume/file
  identity, attributes, link count, size and change/write times before and after
  bounded reads, and reject detected replacement or mutation. Directory sharing
  may allow read/write/delete with relative-handle custody and identity checks;
  artifact file reads allow only read sharing. Sharing is not proof against ACL
  mutation: compare the exact security descriptor before and after staged reads
  and traversal as well.
- Source `executable` is true exactly when the final filename has an ASCII
  case-insensitive `.exe`, `.com`, `.bat`, or `.cmd` suffix. A staged file's exact
  DACL execute rights must round-trip that value. Do not infer it from `st_mode`
  or a readonly attribute. This may intentionally produce a different revision
  on another OS; there is no cross-OS compatibility assertion.
- Create roots and temporary directories with an explicit protected DACL,
  non-impersonating process user SID as owner, and exactly two non-inherited allow
  ACEs for that user and BUILTIN Administrators, each `FILE_ALL_ACCESS`. Sealed directories
  grant each SID exactly `FILE_GENERIC_READ | FILE_GENERIC_EXECUTE`; sealed files
  grant `FILE_GENERIC_READ`, plus `FILE_GENERIC_EXECUTE` exactly when executable.
  Validate owner, protection, absence of inheritance and exact ACE rights on
  existing roots and staged readback. Null/broad/extra ACEs, unavailable token or
  required rights, an impersonating thread, or unverifiable descriptors reject
  admission. Acquire required write/security/delete handles before sealing; do not
  weaken ACLs to regain them.
- Before exposing a new stage, close its child creation handles and reverify the
  sealed tree through ordinary read handles so retained writers cannot block
  concurrent readers. Retain the directory handle needed for publication. After
  relinquishing child cleanup rights, never reopen or unseal to regain them;
  failed or race-losing publication may leave an unused sealed temporary tree.
- Flush every written file with `FlushFileBuffers` before closing its writable
  handle. Publish on the same proved volume using retained handles and
  `SetFileInformationByHandle` with `FileRenameInfo`, replacement disabled. An
  existing target is never overwritten: verify its exact complete stage or fail.
  Verify the published target before the activation transaction and again inside
  it. Cleanup failure may leave an unreferenced temporary directory; it cannot
  turn failed custody or ambiguous publication into success. An ambiguous rename
  must not trigger deletion through the former temporary handle.

This Windows protocol does not claim directory-fsync or power-loss durability.
After a crash, absent or corrupt event-pinned bytes fail verification and remain
unavailable; no missing stage is reconstructed from mutable source. ACLs are
accidental-mutation controls, not protection from the current owner or privileged
administrators. Native Windows handle, ACL, alias/race and restart tests are
required for platform conformance; mocks cannot establish these properties.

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

The provider/capability-scoped digest protocol id is:

```text
branespace.provider_runtime_artifact_digest.v1
```

It uses the same normalized `RuntimeArtifactFile` records and hashes
`branespace.canonical_json.v1` bytes for this domain-separated envelope:

```json
{
  "canonical_json_protocol": "branespace.canonical_json.v1",
  "digest_protocol": "branespace.provider_runtime_artifact_digest.v1",
  "plugin_id": "ai.branespace.fixture",
  "provider_id": "ai.branespace.fixture.embedding",
  "capability_name": "model.embed",
  "artifacts": [
    {
      "path": "a.py",
      "executable": false,
      "size_bytes": 5,
      "content_digest": "sha256:8ed3f6ad685b959ead7022518e1af76cd816f8e8ec7ccdda1ed4018e8f2223f8"
    },
    {
      "path": "pkg/runtime.py",
      "executable": true,
      "size_bytes": 10,
      "content_digest": "sha256:58a44735ffdfa6b14977516ad6e6e642d477999cd361537028f2d6b99e07ad68"
    }
  ]
}
```

For those exact fixture records:

```text
provider_artifact_digest = sha256:3a9b8f735eb8420ba63c1347df6600c582b5fde6cdfcf43cde41113f4d08e319
```

The whole runtime revision, activated manifest digest, plugin version,
connection state, model selector, and remote service state are deliberately
absent from this envelope. The exact plugin, provider, capability, path, mode,
size, and content identities remain inside it. If the plugin omits or empties
the declaration family, each of its embedding providers' artifact digests is
the existing whole `runtime_artifact_revision`; Core does not rehash the whole
set with this protocol.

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

A scoped provider declaration strengthens only the direct-origin rule: its
exact registered handler and provider-options resolver must originate in the
declared subset. Helper modules, environment packages, generated code, native
dependencies, remote APIs, model weights, and service behavior are not proven
to be a transitive or semantic closure merely because the direct callables
pass. The release owner is responsible for declaring every byte that can
change the provider/capability's promised vector-space behavior.

## 6. Provider Contract Runtime Declaration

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

One provider runtime artifact declaration is valid only when:

1. its three-field manifest object and bounds are exact;
2. exactly one registered provider matches its provider id, plugin id, and
   `model.embed` capability;
3. the non-empty declaration set exactly covers every `model.embed` provider
   registered by the plugin;
4. every declared path belongs to the verified whole runtime artifact set;
5. the registered handler and selected provider-options resolver have direct
   snapshot-loader origins in that subset; and
6. the scoped digest is derived from the exact verified file metadata under
   `branespace.provider_runtime_artifact_digest.v1`.

Failure is `failed_provider_validation` and atomically excludes the entire
plugin contribution. The provider contract sidecar remains the exact
eight-field record in Section 6 and continues to carry the whole runtime
artifact revision.

Handler readiness is not part of sidecar identity. A descriptor-only provider
may publish a valid sidecar but remains non-invokable until the independent
handler gate is satisfied. Duplicate or mismatched handlers still fail the
plugin contribution atomically.

## 8. Publication And Inspection

`RuntimeContribution` and `PluginRuntimeLoadingResult` carry deeply immutable
model-embedding provider runtime artifact facets in addition to sidecars. Each
facet contains the exact provider descriptor, activated manifest digest, whole
runtime artifact revision, scoped-or-fallback provider artifact digest, and
normalized artifact paths. It is host-derived and plugin code cannot supply or
mutate it.

The same runtime results and runtime inspection carry sidecars as sorted
tuples. Sort key:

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

An omitted or empty `provider_runtime_artifacts` family means each embedding
provider artifact digest is exactly the whole runtime revision. This fallback
preserves existing manifest digests, vector-space construction, and provider
behavior; it does not infer a subset. A non-empty partial family fails instead
of falling back for omitted providers.

Unrelated invalid source references or sidecars do not globally poison another
plugin. Validation is scoped to each declaration and contribution. Runtime
admission keeps aggregate failures as diagnostics, fails closed for a failed
caller's own contribution, and preserves valid selected routes from unrelated
runtime failures.

Under ADR-121's 2026-09-11 amendment, the host may preserve an exact
historical `model.embed.vector_space.v1` descriptor when every provider-declared
semantic field equals the current target and activation-success provenance
reconstructs only its historical artifact leaf. This covers scoped artifacts
as well as whole-runtime fallback. Runtime integrity and all effect authority
continue to bind the current activated runtime separately.

An exact empty `provider_runtime_artifacts` array proves whole-runtime fallback.
Field absence is valid legacy evidence only strictly before the selected plugin's
first activation-success event containing that top-level key. A non-empty array
must contain one unambiguous exact provider/capability declaration; its artifact
paths select verified historical files for the scoped digest. Historical stages
are never imported or executed. Both historical and current stages are verified.

Duplicate top-level keys, malformed non-null revisions, contradictory provenance,
invalid declarations, or unavailable required stages make compatibility unavailable.
Missing/null revisions are not candidates. The query is bounded to 4096 distinct
revision/declaration candidates; repeated valid activations do not exhaust it.

The reconstructed descriptor must match the stored digest with provider/plugin,
model and revision, dimensions, both preprocessing identities, encoding,
normalization and distance metric unchanged. Changes in executable bytes alone
do not require revectorization. A semantic change requires a shadow generation;
providers must revise their declared semantics when embedding behavior changes.
No existing vector or descriptor is rewritten or relabeled.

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
12. provider declaration grammar, normalization, bounds, subset validation,
    unsupported capability, dangling/duplicate identity, direct handler and
    resolver origins, atomic failure, fixed scoped-digest vector, and
    declaration-omission fallback;
13. declared-provider legacy-to-current rollover proof, fallback-activation
    provenance, pre-marker field-absence acceptance, at/after-marker absence
    denial, duplicate `provider_runtime_artifacts` and either-order duplicate
    `plugin_id` denial, malformed non-null revision with fallback/scoped evidence
    denial, distinct-revision rather than row-count bounding, missing/drifted
    historical stage, unchanged semantics across shared-file edits, other-vector-leaf mismatch, and
    no-rewrite proofs, plus exact OpenAI scoped-manifest conformance; and
14. complete suite, lint, format, architecture, and independent reproduction.
