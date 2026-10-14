# ADR-176: Authenticated Registry Publication And Local Package Acquisition

Date: 2026-10-13

## Status

Accepted

Accepted on 2026-10-13 after the owner approved the reviewed publication and
installation design, including TUF verification, immutable packages, publication
tied to availability, and acquisition into the existing local lifecycle.

Amended in place on 2026-10-13 after the owner approved the contributor portal
design, a public open-source license allowlist, risk-based admission and a
separate release signer. The initial first-party-only publication restriction
is replaced by the bounded publisher authority below; existing immutable
releases and local installation authority are unchanged.

Clarified in place on 2026-10-14 with owner approval for deployment-owned
transactional notifications; invitations do not confer reviewer authority.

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

Application binaries and their interpreter/launcher remain outside this plugin
authority. ADR-162's owner-approved 2026-10-14 acquisition amendment owns that
separate macOS boundary; Registry roots and signers cannot authorize app updates.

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

The owner-approved 2026-10-14 notification clarification admits deployment-owned
transactional email for reviewer invitations and submission progress. An
invitation records operator intent and provides an onboarding link; neither mail
possession nor a matching verified address grants reviewer authority. The operator
still binds an exact issuer/subject. Consented, verified notification contacts are
scoped to that same principal and kept separate from membership. Durable delivery
receipts distinguish queued, accepted and uncertain effects without changing
submission truth or automatically replaying an uncertain send. Emails contain
bounded status and links; private packages, evidence and approval controls remain
behind the current portal permissions.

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

Registry owns explicit publisher memberships, namespace reservations, immutable
submissions, review evidence and publication decisions. An account from its
configured braneID issuer may enroll in a fresh unclaimed personal namespace;
reserved, existing and organizational identities require separate proof. Login
alone never claims another publisher or grants reviewer or signing authority.
Contributors retain their own source repositories and declared licenses. The
official Registry admits a versioned explicit open-source license allowlist;
first-party AGPL-3.0-only ownership does not relicense community submissions.

Submissions remain private quarantine content until complete publication.
Mandatory integrity, ownership, manifest, source, license and supported-profile
checks precede approval. Automatic approval requires a closed declarative
profile whose actual reviewed consumer and installability have been proved;
executable code, sensitive effects, unresolved findings and unsupported analysis
cannot become low risk from a publisher label, empty permissions or a clean scan.
Higher-risk submissions require an explicitly authorized human reviewer who is
not their submitter. Mandatory integrity failures cannot be approved away.

Every decision binds exact package, source, manifest, dependency and evidence
digests plus policy revision. Current membership, namespace and decision state
are checked again at signing and atomic publication. Updates do not inherit
approval. Durable transitions and receipts preserve concurrent and uncertain
outcomes; draft or approved state is not public catalog membership.

Root keys remain offline operator authority. Release signing may be delegated
to a separately custodied service that independently verifies current exact
approval; neither public intake nor scanner execution receives its private key
or arbitrary signing authority. Scanning is not hostile-code containment. Any
package execution requires an isolated disposable runner without publication
credentials, inherited private mounts or unrestricted egress. Freshness renewal
remains separate and cannot admit target membership.

Public and privately hosted Registry/braneID deployments use distinct issuers,
sessions, stores, policy and signing roots. There is no implicit federation,
public fallback, account linking or disclosure of private submission content.
An authenticated private download profile needs separately admitted transport
authority; this amendment does not turn anonymous acquisition into a login flow.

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
