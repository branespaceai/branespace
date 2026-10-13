# Registry Package Acquisition Profile

Status: Accepted normative companion to ADR-176

## Scope

This defines the mechanical `branespace.registry.package.v1` and successor
`branespace.registry.package.v2` profiles admitted by ADR-176. It does not enlarge
its authority or change v1 catalog discovery. V1 retains its original bytes and
AGPL-3.0-only license restriction. V2 changes only the license field's admitted
shape; publication license policy remains Registry-owned.

## Signed repository

The verifier is Python TUF 7.0.1 using traditional TUF metadata envelopes,
Ed25519 keys, SHA-256 targets and consistent snapshots. Experimental DSSE
envelopes, alternate download origins and ambient proxy/retry behavior are not
admitted. The initial profile uses root, timestamp, snapshot and targets roles
without delegated targets. A target is an immutable package or release document.

The metadata base is exactly `<source origin>/api/registry/v1/tuf/metadata/`;
the target base is exactly `<source origin>/api/registry/v1/tuf/targets/`.
Both are host-derived. The bootstrap root probe fetches `1.root.json` from that
metadata base. Trust commits only after its SHA-256 matches the exact locally
confirmed digest and the root verifies its own declared signature threshold.
An already bound bootstrap cannot be replaced in place; recovery requires a
new explicit authority binding with a new identity and preserved history.

The bootstrap's root digest and exact source identity are immutable. TUF's
successive root verification is allowed within that binding. Placeholders and
unsigned v1 release descriptors never become package authority. HTTPS is
required; a loopback HTTP transport is available only in explicitly injected
disposable test composition, never as a hosted acquisition default.

Limits: root 65,536 bytes; timestamp 16,384 bytes; snapshot 262,144 bytes;
targets 8,388,608 bytes; release document 1,048,576 bytes; package 67,108,864
bytes; at most 32 root rotations and 10,000 targets. Reject delegations.
One explicit acquisition has a monotonic 120-second transport budget, no
redirects, no retries, identity content encoding and at most 64 requests.
Reads stream through declared byte limits and verify final URL, status and size.
Blocking resolver overruns are detected after return; this is not process-level
cancellation or DNS-rebinding containment.

All four roles have distinct keys. Initial thresholds are one. Root signing
keys remain offline operator authority. Targets keys may reside in ADR-176's
separate release signer, never public intake or scanner execution. Its input is
an exact current approved submission, not arbitrary metadata to sign.
Snapshot/timestamp renewal may use admitted operational keys. Maximum issued validity is 366 days for root,
90 days for targets, 7 days for snapshot and 24 hours for timestamp. Normal
timestamp renewal occurs before half its lifetime; snapshot renewal occurs
before half its lifetime. Renewal cannot change target bytes or membership.
Expired metadata fails closed and never disables installed plugins.

## Release document

The signed target path is `releases/<plugin-id>/<version>.json`. It names the
package target `packages/<lowercase-sha256>.bspkg`. TUF's consistent snapshot
hash prefix is transport spelling, not part of those logical target paths.

The release is closed UTF-8 JSON with unique keys and no floating numbers:

```text
schemaVersion: 1
profile: branespace.registry.package.v1
registryId
pluginId
version
name
manifestSha256: lowercase hex
package: {target, sha256, sizeBytes}
source: {repository, commit, subpath}
license: AGPL-3.0-only
compatibility: {python, coreVersion, platforms, architectures}
files: [{path, sha256, sizeBytes}]
```

For V2, `schemaVersion` remains 1 and `profile` is
`branespace.registry.package.v2`. `license` is one case-sensitive SPDX identifier,
syntactically `[A-Za-z0-9][A-Za-z0-9.+-]{0,127}`; expressions, whitespace and
`LicenseRef-` identifiers are not admitted. The Registry verifies the actual
identifier against its versioned license allowlist and the package's legal
inventory. Core verifies the signed bounded value and nonempty license content;
it does not choose the Registry's license policy or offer a legal assessment.
Older Core versions that only admit V1 reject V2. Publication must not advertise
their compatibility based only on an unchanged Core version string.

The source repository is a credential-free HTTPS URL; commit is a full immutable
Git object ID; subpath is a canonical relative path. Compatibility is an exact
Core version and the Python minor `3.14`, with explicit supported OS and CPU
names. Untested combinations are not inferred from Python's portability. No
field names a local path, credential, URL supplied as download authority, or
executable installer. Separate inert listing prose retains its existing schema.

## Archive

Use ZIP_STORED with UTF-8 canonical relative file paths and regular files only.
At most 4,096 files, depth at most 16, path at most 240 UTF-8 bytes, each file at
most 16 MiB and aggregate archive size at most 64 MiB. Fixed timestamps,
deterministic name order and regular 0644 metadata make identical content yield
identical package bytes. No executable installer mode is interpreted.

Reject empty/dot/parent components, leading slash, backslash, colon, control
characters, non-NFC names, casefold collisions, duplicate members, links/devices,
encrypted files, ZIP64, compression, comments, extra fields, preambles, trailing
data, overlapping records and local/central-header disagreement. Every member
must match exactly one signed inventory item. Enforce size before allocating
or writing, and recompute each digest from the member bytes.

The package includes exact `plugin.json`, declared runtime artifacts/migrations,
the applicable license text, needed notices/source material, and optional bounded
`catalog.json`. Validate the manifest with current Core semantics. Legal/source
files are inert package content, not new runtime artifacts or authority.

Materialize through private regular directories and exclusive no-follow writes;
never call `extractall`. Verify any already present content-addressed package
before reuse. An unexpected path, content change or symlink is an integrity
failure, not an opportunity to replace local data.

## Durable facts and concurrency

Canonical acquisition facts bind source ID/identity, trust-binding identity,
bootstrap root bytes/digest, selected history, metadata versions/digests, exact
release/package/manifest identity, and immutable local custody. A reducer checks
closed shapes, predecessor revisions, monotonic observations and coordinate
conflicts. Raw private keys or external service credentials never enter facts.

Each mutating source operation rechecks the source revision and enabled state
inside its selected-storage transaction. It appends the acquisition fact and
advances the existing source revision in the same transaction. Concurrent
operations therefore cannot independently commit against one revision. No
package or metadata cache directory is used concurrently by verifier instances.
The paired source-replacement event carries `acquisition_fact_digest` (the
`sha256:`-prefixed digest of the canonical acquisition payload). Replay rejects
an orphan on either side and allows a document-preserving source revision only
when this reciprocal link validates.

Metadata files are private content-addressed derived custody; canonical facts
retain their digest and rollback high-water marks. Cache reconstruction must
verify exact retained digests or freshly authenticate metadata without lowering
those marks. Missing cache state never starts a silently fresh trust history.
Freshness and selected history are rechecked before source/lifecycle admission.

Materialized source and canonical receipt precede lifecycle installation.
Reconciliation can inspect that same immutable receipt and retry only the local
idempotent exact-source install after confirming its state. It never repeats
publication, grants authority, or runs plugin code. Catalog queries show only
committed release generations whose packages passed exact readback.

## Required rejection scenarios

Verify wrong root/signature, expired/rolled-back metadata, conflicting same
version, wrong target origin, changed source revision, deleted/disabled source,
manifest/package/inventory disagreement, hostile ZIP variants, interrupted
materialization, concurrent publication/acquisition, uncertain database commit,
missing object readback, restart and restored-history acquisition fencing.
Publication and installation evidence must identify the tested host profile.
