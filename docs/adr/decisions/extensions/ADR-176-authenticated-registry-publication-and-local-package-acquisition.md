# ADR-176: Authenticated Registry Publication And Local Package Acquisition

Date: 2026-10-13

## Status

Accepted

Accepted on 2026-10-13 after the owner approved the reviewed publication and
installation design, including TUF verification, immutable packages, publication
tied to availability, and acquisition into the existing local lifecycle.

Amends: ADR-007, ADR-040, ADR-129, ADR-130

Normative companion: docs/adr/companions/2026-10-13-registry-package-acquisition.md

Builds on ADR-008, ADR-117, ADR-118, ADR-173, and ADR-175.

## Context

A catalog that cannot supply an installable package does not meet the product
contract. Core currently admits anonymous metadata reads and explicit local
source installation, but no operation may turn downloaded bytes into source.
The official plugin monorepo provides independently versioned real consumers.
The Registry, trusted local CLI, and Web Shell need one coherent release path.

The admission gate is met: those consumers exist; signing trust, executable-byte
custody and durable provenance are long-lived boundaries; metadata-only deferral,
custom signed descriptors and TUF have different costs and guarantees; this is
the new cross-ADR decision reserved by ADR-129 rather than a clarification of
its metadata-only authority; it is independent of rollout; and the publication,
application, kernel lifecycle and storage owners are identified below.

## Decision

An authenticated Registry release may become an inert, locally custodied source
through one explicit acquisition operation. The existing exact-source lifecycle
then installs it. A public catalog entry requires complete publication of its
available package and signed metadata. Draft listings and prototype packages
cannot impersonate installable releases.

### Registry release authority

Use TUF's standard signed-metadata workflow, consistent snapshots, Ed25519
signatures, freshness checks and authorized root succession. Branespace owns the
bounded transport and package profile, not a replacement cryptographic protocol.
The application release pins the verifier dependency; kernel code does not
import TUF or perform network or filesystem operations.

Existing ADR-129 sources do not silently gain acquisition trust. A separate,
explicit local consent binds one enabled source identity to exact bootstrap
root bytes and fingerprint. The official application may ship that root;
custom and staging roots require visible exact confirmation. Bootstrap origin
and registry identity remain pinned. TUF root succession cannot change them or
mutate the v1 browse-source key set. Source disablement/deletion prevents new
acquisition without disabling an installed release.

Verified metadata observations and acquisition receipts are canonical events.
Derived caches cannot lower accepted versions or replace trust. Per-source
compare-and-swap serializes canonical changes, and the source revision advances
with acquisition trust/observation changes. This narrowly amends ADR-129's
revision use; the source's immutable identity is unchanged. Restored history
cannot claim later rollback knowledge; acquisition requires exact history
reconciliation or explicit trust recovery after a generation change.

### Immutable release and publication

One release binds plugin ID/version, registry identity, source repository,
immutable commit plus plugin subpath, manifest and package digests, package size,
inventory, license/notices and compatibility. A coordinate never changes bytes;
repairs use a new version. Official plugins may share one owner-maintained
monorepo while retaining independent release coordinates and lifecycle. This
amends ADR-130's usual one-repository-per-plugin custody rule.

Preparation selects exact clean source coordinates and produces a reviewable
candidate. Publication authenticates the candidate and publisher authority,
uploads immutable package/metadata objects, verifies readback, then atomically
advances catalog membership and metadata pointers through an audited
compare-and-swap. No mutable alias in another store participates in that commit.
Unknown outcomes require readback; they are not retried blindly. An incomplete
upload is not visible. OIDC login alone never grants publication authority.

The first publisher is owner-operated and restricted to admitted first-party
candidates. Community publisher self-service is not required by this decision.
Keys are protected operator/secret-store material. Root and release authority
are separate from ordinary web sessions. Freshness renewal and recovery are
part of an operational registry, not omitted maintenance instructions.

Withdrawal may stop new acquisitions while preserving immutable coordinates and
audit history. It does not silently remove installed code. Publication proves
availability and admitted compatibility at publication, not permanent uptime,
correctness of every external service, or hostile-code containment.

### Inert local source admission

Application composition owns transport, bounded archive validation and private
content-addressed materialization. The kernel owns deterministic authority,
identity, revision and receipt rules through existing storage ports. Durable
events remain canonical across all selected database providers; no SQLite-only
shortcut is admitted.

Download verifies signed target, expected size/digest, exact manifest agreement,
closed file inventory and the hostile-archive rules before source admission.
It runs no package code, installer, dependency resolver, migration or hook.
The first package profile carries supported Python/data content, legal material
and declared runtime resources. It cannot mutate Core's interpreter environment.
Platform/native/helper requirements must be explicit and checked for the chosen
host; a manifest-only declaration is not evidence of an executable feature.

The canonical receipt binds the exact source, bootstrap authority, verified
metadata, package and manifest, local custody and selected history. A crash may
leave unreferenced bytes; bytes alone confer no lifecycle state. Recovery
reconciles the exact receipt and immutable bytes rather than reinterpreting a
partial operation as success. An installed release resolves its recorded source
after restart without scanning every historical downloaded version.

This amends ADR-007 solely to admit these verified acquired sources. Discovery
remains inert. ADR-008's local-source install request and lifecycle states remain
unchanged. Enablement, activation, runtime loading, credentials, routing and
permissions keep their owners. ADR-117 contract digests and ADR-118 runtime
revisions are not registry signatures or download-verification receipts.

### Trusted local surfaces

ADR-040 admits dedicated acquisition probe, trust and install operations from
trusted local CLI/HTTP. Admission precedes body interpretation, home access and
egress. An operation names one exact source, expected revision and release;
callers cannot supply arbitrary download URLs or extraction destinations.
Recheck source authority before durable publication and lifecycle effects.

The CLI and Web Shell compose the same application service. The public Registry
cannot guess a user's loopback URL, retain a Core bearer, or grant local command
authority. It can expose an exact installation command and an honest route to
the local trusted Registry view. A native handoff must retain the current Shell
authority boundary. No startup contact, automatic install or cross-source
fallback is introduced. Installed plugins continue to work during an outage.

## Alternatives Considered

- Metadata-only import: useful in development, but does not meet catalog meaning.
- Direct Git/ZIP installation: omits the required provenance and archive boundary.
- Custom signatures plus version counters: fewer dependencies, but requires us
  to own the complete update-security protocol and its failure/recovery rules.
- TUF: selected for the already necessary verification semantics, accepting its
  dependency, key-custody and metadata-renewal operating costs.

## Consequences

Listing, immutable bytes and installation become one coherent release contract.
The implementation must still demonstrate full real-interface conformance,
package/legal completeness and failure behavior before publishing candidates.
Architecture acceptance is not release qualification. Production deployment,
the installed macOS distribution and whole-product release remain subject to
their existing separate approvals and entry gates.
