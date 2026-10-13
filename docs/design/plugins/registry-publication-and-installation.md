# Registry publication and installation

Date: 2026-10-13

Status: Owner-approved supporting design (2026-10-13; ADR-176 governs). This document changes no Accepted ADR and
authorizes no remote acquisition or public release by itself.

The implemented staging outcome and its verification limits are recorded in
[the staging R&D results](registry-staging-installation-results.md). The starting
point and investigation evidence below describe the pre-implementation review.

The subsequent [contributor portal design](registry-contributor-workflow.md)
addresses braneID publisher enrollment, automatic and human review, and private
enterprise registries. The owner approved it on 2026-10-13; the in-place ADR-176 amendment owns its authority.

## Product requirement

A published catalog entry is a distributable plugin release. Its exact package
is available anonymously to users of that registry, and a compatible Branespace
Core can verify and install it without Git, a source checkout, or a rebuild of
the host. Browsing-only placeholders do not enter the public plugin catalog.

Installation retains the existing distinction from activation, permissions,
credentials, provider selection, and runtime availability. Platform requirements
and external helpers are visible before installation. A Linux-specific provider
can be globally discoverable while being incompatible with a macOS host.

The immediate deployment target remains the approved Cloudflare staging
registry. Staging is internet-accessible; its downloadable plugin code is public
even while GitHub repositories remain private. Production domains and a qualified
macOS application release remain separate deployment and qualification decisions.

The owner approved AGPL-3.0-only for original first-party plugin code on
2026-10-13, preserving existing third-party licenses.

## Verified starting point before implementation

Core inert discovery over its explicit catalog, the official plugin monorepo,
and the nested computer-provider catalog returns 61 unique records, no errors,
and no conflicts. One additional recursive filesystem match is a test fixture
and is excluded by normal discovery.

| Source | Count | Observation |
| --- | ---: | --- |
| Official plugin monorepo | 48 | All pass current activation-manifest validation and local package preparation. |
| Core catalog | 13 | Contract stewardship and source declarations; 11 reject activation because their entrypoints are empty. |
| Prepared local packages | 50 | 48 external plugins plus two Core declarations accepted by the current preparer; preparation is not runtime conformance. |

The existing preparer produced 6,029,128 bytes across those 50 unsigned,
explicitly non-publishable archives. Their exact contents were copied into a
disposable explicit source catalog and installed through the current application
service. All 50 reached `installed`; repeating each exact installation was
idempotent. Nothing was enabled, activated, imported as plugin runtime code,
downloaded remotely, or applied to a real development home.

The rehearsal initially failed because its test harness initialized SQLite
tables without the current storage-selection binding. Replacing that obsolete
harness setup with `initialize_selected_core` made the scenario pass. Product
code was unchanged. This evidence uses disposable SQLite only and says nothing
about the other storage engines' installation or new-protocol conformance.

At design review, the Registry had no admitted real releases. Its publisher endpoint
returned 501, signing keys were placeholders, and Core had no remote acquisition
operation. The local importer deliberately could not target hosted staging.

The current local archive format also omits license texts, dependency/runtime
support claims, signed metadata, and authenticated publication. It must not be
promoted unchanged or relabeled as a distribution package.

## Approved durable decision

Admit one new boundary: an authenticated Registry release can become a verified,
inert, locally custodied source; the existing plugin lifecycle then installs
that exact source. Registry visibility follows successful publication of this
complete release, never a loose listing import.

This requires the cross-ADR amendment explicitly reserved by ADR-129. It also
changes ADR-007's source admission, ADR-130's publication ceremony and repository
coordinate rule, and ADR-040's closed local command family. ADR-008 lifecycle
states and ADR-117/118 capability and runtime-artifact identities stay distinct.
ADR-142's proposed whole-product publisher is a separate subject.

The ADR admission questions have concrete answers: the Registry and CLI/Shell
are present consumers; remote executable-byte custody and signing trust are
durable choices; metadata-only deferral, a custom signed protocol, and a standard
update protocol are materially different; this is not a clarification of the
currently forbidden operation; the choice survives the initial rollout; and
Registry publication, application transport/materialization, kernel authority
and lifecycle, and storage adapters have identifiable owners. Owner approval
was recorded in Accepted ADR-176 on 2026-10-13.

### Signed metadata and trust

Use The Update Framework (TUF) for authenticated targets, consistent snapshots,
freshness, rollback detection, and authorized signing-key rotation. Use the
maintained Python verifier with a Branespace-owned bounded transport; do not
implement a competing signature/update protocol. This introduces a justified
runtime dependency. The reviewed candidate is `tuf==7.0.1`; its tagged package
metadata explicitly lists Python 3.14 and depends on `securesystemslib` and
`urllib3`. Pin and verify the resolved dependency set during implementation;
the package declaration alone is not compatibility evidence.

Official releases use an application-shipped bootstrap root. Staging and private
registries use an explicit operator-confirmed bootstrap root and its fingerprint.
Existing browse-only source records remain browse-only. Acquiring package trust
is a new durable, source-scoped consent operation; an active-looking v1 key or
discovery capability does not upgrade an existing source's authority.

The new consent binds the current source identity, exact HTTPS origin, bootstrap
root bytes/digest, protocol profile, and enabled source revision. Root rotation
may occur only through TUF's verified succession from that bootstrap authority.
It does not change the pinned origin or the separate v1 browsing identity.
Loss of the trusted root requires explicit operator recovery, never trust in
whatever key the server currently returns. Staging and production roots differ.

Store trusted metadata observations, acquired-release provenance, and the
highest accepted metadata versions as canonical facts with transactional
projections through Core ports on every supported storage backend. Local TUF
cache files are derived data, not a new security authority. Serialize updates
per source and recheck the current source revision at commit. Restoring old
local history cannot claim to retain later rollback protection: acquisition
requires reconciliation or explicit trust recovery before resuming.

Existing installed plugins work offline. New acquisitions require fresh signed
metadata. Catalog discovery remains inert; there is no startup download,
background installation, automatic retry, or fallback to another registry.

TUF does not replace package validation, publisher authorization, Core policy,
or runtime containment. It verifies signed metadata under the configured trust
root. The first-party publication signer remains a trusted authority.

### Release identity and package

A release binds canonical plugin ID, plugin version, registry identity,
repository URL, immutable commit, plugin subpath, manifest hash, package hash
and size, file inventory, license/notice inventory, and tested compatibility.
The official monorepo is source custody; each plugin remains independently
versioned. A commit does not publish every plugin in the repository.

One ID/version cannot acquire different bytes later. Repairs require a new
plugin version. The package contains the exact Core `plugin.json`, declared
runtime artifacts and migrations, source-owned catalog prose, and applicable
license/source/notice material. Ordinary repository files, secrets, tests,
caches, virtual environments and undeclared files are excluded. Required source
and license material must be reviewed; a runtime-file whitelist alone is not a
complete distribution review.

Use a deterministic, bounded ZIP containing regular files only. Independently
verify streamed size/hash, manifest agreement, inventory completeness, and each
file's hash before local admission. Reject traversal, absolute paths, drive
prefixes, duplicate names, links, devices, case/Unicode collisions, encrypted
members, overlapping entries, and excessive counts, sizes or expansion. Never
extract through a general `extractall` call or run a package-supplied installer.
The exact encoding, limits and rejection vectors belong in the acceptance
specification; the existing 64 MiB development limit is evidence, not an implicit
decision for the new protocol.

The first admitted profile carries Python/data plugin content supported by the
installed host. It does not run pip, npm, shell setup hooks, or mutate Core's
interpreter environment. A release with an unsatisfied Python/native dependency
or helper prerequisite is not admitted for that host profile. Its reviewed
listing states the compatible profiles and setup requirements. Capability
requirements remain resolved through current Core contracts, not guessed from
folder names or a new cross-plugin import mechanism.

### Publication and catalog visibility

An explicit operator publication command prepares one immutable candidate from
clean commit-plus-subpath sources. Preparation performs Core validation,
declared-content capture, legal inventory, compatibility checks and a disposable
installation rehearsal. Draft candidates remain outside catalog queries.

The authorized publisher uploads immutable package and signed metadata objects
into the registry's existing object store, verifies exact readback, and then
atomically advances one publication generation in D1. That transaction admits
the release rows, catalog membership and signed-metadata pointer together.
The Worker serves all current aliases from that generation. This avoids a
distributed transaction between mutable object-store aliases and D1 rows.
Missing or mismatched objects cannot produce a visible listing.

Publication uses an authenticated, audited compare-and-swap and an exact
candidate digest. General OIDC sign-in does not grant publishing authority.
The first slice is owner-operated first-party publication; community publisher
self-service is not needed to make the official catalog installable.

An interrupted upload may leave unreachable objects. A lost commit response is
`outcome_unknown` until exact generation and object readback resolve it. It is
never automatically retried as a fresh publication. Already published versions
are not overwritten or reused after withdrawal.

Signing root and release authority remain separate from the web application's
ordinary account credentials. Private keys use protected operator custody or
the appropriate Worker secret mechanism, never repository variables or
publication artifacts. Timestamp renewal and signing-key recovery must be
implemented and rehearsed before a persistent hosted catalog is advertised.
Expired metadata blocks new installation while preserving installed plugins.

A security withdrawal can remove a version from new-install eligibility while
retaining its immutable identity and audit history. Global availability does
not silently remove or disable already installed code, and cannot promise that
a network service will never have an outage.

### Core and user experience

The trusted local CLI and Web Shell use the same application operation. The
request names one enabled source, its expected revision, an exact plugin/version
and the reviewed package identity. It cannot supply an arbitrary fetch URL,
filesystem destination, credential, remote command or source priority fallback.

The application verifies the signed target, downloads into private temporary
custody, validates the archive, and atomically materializes a content-addressed
source under the selected home. It records immutable provenance before exposing
the source to lifecycle installation. A crash between filesystem and database
steps is reconciled from exact bytes and durable phase facts; directory presence
alone never means installed. Conflicting coordinates fail visibly.

The final step invokes the existing exact local-source install operation.
Enablement, activation, runtime loading, permission grants, credentials and
selection retain their current owners. Installed source selection survives a
restart through the recorded exact source identity, not a scan of all historical
download directories. The current supervisor/restart mechanism governs runtime
changes.

The Registry provides a working installation action tied to the exact release.
The first full path must work inside Core's Registry view and through the CLI.
A public website cannot send authenticated commands to a user's loopback Core
by guessing its URL or bearer. A website action may provide the exact CLI
command and guide the user to Core; any native-app/deep-link handoff needs the
existing trusted Shell boundary and a separate explicit consent check.

### Staging completion criteria

1. Accept the remote-source admission decision and its exact package/TUF
   profile, updating reciprocal ADR metadata and executable invariants.
2. Prove one real plugin end to end with disposable services: prepare, sign,
   publish, browse, acquire, verify, install, restart, and inspect provenance.
3. Exercise invalid signatures, replay/expiry, wrong origin, wrong manifest,
   hostile archives, duplicate/concurrent publication, interrupted acquisition,
   source disablement, same-version conflicts and publication readback failure.
4. Rehearse each eligible official plugin from its packaged contents. Check
   activation/runtime prerequisites and include required license/source notices.
   Preserve explicit platform and helper limitations; do not count inert Core
   declarations or test fixtures as standalone installed features.
5. Deploy the admission workflow to staging, publish only successful candidates,
   and repeat the real install path from hosted staging into a fresh home.
   Every visible row must resolve to exact available package bytes.
6. Verify source persistence across restart, offline operation of installed
   plugins, and no change to the selected database or local permission state.

These are focused R&D completion criteria. Canonical release qualification and
the macOS distribution build still follow the repository's separate entry gate.

## Alternatives and recommendation

Metadata-only import is simpler but does not satisfy the owner's requirement.
Direct Git/ZIP downloads bypass the existing trust and archive boundary.
A small custom signed-descriptor protocol reduces dependencies but makes this
project own rotation, rollback, freshness and concurrent-publication semantics.
TUF adds dependency and operating cost; it is the recommended foundation for
the already required update-security properties. Cloudflare D1/R2 and existing
Core lifecycle/storage ports remain the concrete infrastructure.

## Sources and evidence

- [ADR-129](../../adr/decisions/extensions/ADR-129-durable-plugin-registry-source-authority-and-bounded-metadata-boundary.md)
  and its exact companion reserve remote acquisition for a later decision.
- [ADR-130](../../adr/decisions/extensions/ADR-130-first-party-plugin-repository-ownership-and-explicit-development-workspace.md)
  defines the immutable publication candidate and current local-only workflow.
- [TUF specification 1.0.36](https://theupdateframework.github.io/specification/v1.0.36/)
  describes signed roles, version/expiry checks, root succession and consistent
  snapshots; the implementation must verify the selected supported spec version.
- [Python TUF client API](https://theupdateframework.readthedocs.io/en/latest/api/tuf.ngclient.updater.html)
  exposes a custom fetcher and requires caller-managed single-instance cache
  access. Its default retries/proxy behavior must not replace Core's transport
  rules. The linked API is a research source, not an unpinned runtime dependency.
- [Python TUF 7.0.1 package metadata](https://github.com/theupdateframework/python-tuf/blob/v7.0.1/pyproject.toml)
  supplies the proposed verifier version's Python and dependency declarations.
- Private disposable evidence: `/private/tmp/branespace-plugin-catalog-readiness-20261013/`.
  It contains inventory, non-publishable packages, the initial harness failure,
  and the 50-package local-install/idempotency result. It is not public release
  evidence and must not be uploaded to staging as a publication candidate.

The exact local investigation commands, run from the Core checkout, were:

```sh
.venv/bin/python -B /private/tmp/branespace-plugin-catalog-readiness.py /private/tmp/branespace-plugin-catalog-readiness-20261013
.venv/bin/python -B /private/tmp/branespace-plugin-local-install-rehearsal.py
```

The first reported 61 discoveries and 50 prepared packages. The second reported
50 installations and 50 idempotent repeats after the harness correction above.
These are disposable investigation scripts, not a maintained release verifier.
At that initial investigation stage, no remote acquisition, plugin activation/runtime
check, external-service check, other-engine rehearsal, product suite, or
release-qualification gate had been run.
