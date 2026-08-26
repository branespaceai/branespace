# ADR-142: Public Release Publication And Provenance Boundary

Date: 2026-08-25

## Status

Proposed

Builds on ADR-007, ADR-040, ADR-117, ADR-118, ADR-126, ADR-129, and ADR-130.

## Context

Branespace can construct and qualify exact Core, separately pinned Web Shell,
compatibility, legal, recovery, and evidence artifacts locally. A successful
local qualification does not establish a canonical public publisher, immutable
public identity, authenticated transfer from qualification custody, or honest
recovery after a partially completed remote publication.

Direct publication from a qualification shell would combine private diagnostic
custody with public mutation authority. Rebuilding in hosted CI would produce
different bytes. A persistent privileged self-hosted runner would retain public
authority beside local source and evidence. A one-job runner reduces job reuse,
but does not clean its host, constrain which workflow can claim it by itself, or
make several GitHub effects transactional. Provider-generated source archives
also do not promise a stable outer byte representation and cannot stand in for
qualified uploaded source artifacts.

The architecture admission gate is met. The first public Core distribution and
ADR-126's independently pinned Web Shell are concrete subjects. Public identity,
candidate authentication, mutation authority, attestation meaning, and partial
effect state are durable trust choices not owned by an existing ADR. Direct
local publication, hosted rebuild, persistent self-hosted publication, split
no-rebuild publication, and deferral differ materially. The choice is release-
independent: local qualification owns candidate truth, the organization owns
public identity and policy, and one protected publisher owns remote effects.

## Decision

Branespace adopts a split, no-rebuild public-product-release ceremony. Only an
owner-authenticated candidate that already passed exact canonical qualification
may cross into the public publisher. Intake, inspection, and publication may
transport and verify bytes; they cannot compile, rebuild, repin, regenerate,
repair, reinterpret a failed gate, or select another source coordinate.

### Canonical Public Identity And Scope

The canonical Core and product-release repository is:

```text
https://github.com/branespaceai/branespace
```

It is organization-owned. A fork, mirror, package index, workflow run, personal
repository, asset URL, or plugin repository cannot impersonate that identity.
The publisher operates only after the exact closeout commit is present in the
canonical repository; it neither creates the repository nor rewrites a branch.

ADR-130's first-party plugin repositories are outside this publisher's mutation
scope. A product release may upload one compatibility-selected aggregate plugin
source bundle, but that bundle is only a distribution convenience over the
manifest's exact immutable repository coordinates. It is not an independent
plugin release, source authority, registry acquisition package, publisher
signature, or permission to mutate those repositories.

GitHub-generated `Source code (zip)` and `Source code (tar.gz)` links are
provider-generated snapshots. They are not candidate members, checksum
subjects, qualified artifacts, installation packages, or canonical source
distributions. Any canonical source distribution is an explicitly uploaded,
locally qualified, manifest-digested asset.

### Authenticated Candidate And Non-Circular Digest Graph

One closed candidate envelope contains exact public payload assets, one
canonical `public-release-manifest-v1`, one canonical
`public-release-commitment-v1`, and its detached signature. The manifest names
every payload asset by exact relative name, media role, byte size, and SHA-256,
and binds the release identity, tag name, closeout commit, compatibility lock,
participating source coordinates, qualification results, public legal and
support records, and the exact sanitized evidence inventory.

Manifest and commitment objects are closed JSON documents encoded as exact
`branespace.canonical_json.v1` bytes with no trailing newline. Reusing
ADR-117's accepted repository protocol avoids a second serializer or canonical
JSON dependency: it admits only unique-key objects, arrays, Unicode-scalar
strings, signed 64-bit integers, booleans, and null; sorts object names by
Unicode scalar-value sequence; preserves array order; emits shortest UTF-8 with
the protocol's exact JSON escapes; and applies no normalization or locale
collation. Parsing rejects duplicate keys, floating values, out-of-range
integers, and lone surrogates. Input bytes must equal their canonical
re-encoding. Schemas reject unknown fields and non-lowercase `sha256:` digests.
The objects contain no credential, local path, mutable URL as evidence, private
diagnostic, bearer, handoff, prompt, conversation, attachment, provider body,
secret, or private signing key.

The digest graph is strictly forward-only:

```text
payload bytes -> payload SHA-256 values -> manifest bytes M -> SHA-256(M)
-> commitment bytes C -> SHA-256(C) -> detached signature S
```

No node contains its own digest or a later node's digest. Transport-artifact
digests, workflow-run identities, remote object ids, release attestations, and
the post-publication attempt record are downstream evidence and never inputs to
M, C, or S.

C binds exactly the canonical repository, release and tag identities, closeout
commit, `SHA-256(M)`, the
`.github/workflows/public-release.yml` blob digest, and the candidate-signing
key fingerprint. S is an OpenSSH `sshsig` Ed25519 signature over the exact C
bytes in namespace `branespace.public_release_candidate.v1`. The one accepted
public key is owner-approved before candidate creation and fixed at
`.github/release-trust/public-release-candidate-v1.pub` in the closeout commit.
Its fingerprint is `sha256:` plus the lowercase SHA-256 hex digest of the
decoded OpenSSH public-key blob. A key carried only inside the candidate is
never trusted.

An unassigned project license, incomplete required review, non-current source
coordinate, failed qualification, signature failure, or unavailable required
asset makes the candidate ineligible. Candidate signing authenticates the
commitment; it does not itself prove that qualification was correct.

### Split Identities And Required Repository Policy

The ceremony separates these authorities:

- the candidate-signing step exposes only the offline signing key and no GitHub
  credential;
- a local registrar may generate one just-in-time runner configuration but
  receives no candidate-signing or publication credential;
- the intake and inspection jobs have no tag, release, environment, package,
  ruleset, or attestation write authority;
- a human public-release reviewer is distinct from the candidate custodian and
  workflow initiator and is never the publisher identity; and
- one dedicated publisher integration receives a short-lived, repository-only
  token inside the protected publish job.

Before intake, an owner configures and the release preflight revalidates:

- immutable releases for the canonical repository;
- a protected public-release environment with required review, self-review
  disabled, and administrator protection-rule bypass disabled;
- a protected tag namespace that denies create, update, force, and deletion to
  ordinary actors; when initial creation requires bypass, the sole bypass actor
  is the dedicated publisher integration and its workflow is authorized only
  for the create-only sequence below;
- read-only default workflow permission, an immutable action allowlist, and a
  protected exact publisher workflow; and
- no broad role, human, team, deploy key, shared GitHub Actions identity, or
  unrelated application on a release ruleset bypass list.

Repository and organization administrators can change these controls and
therefore remain explicit roots of trust; the ceremony does not claim technical
separation from a malicious organization owner. The ordinary release path must
nevertheless use distinct credentials and must fail if the configured review,
identity, or bypass separation cannot be observed exactly.

GitHub ruleset bypass is actor-scoped, not a per-operation proof of create-only
authority. The publisher integration can technically exercise the permissions
present in its short-lived token while it is a bypass actor. The dedicated
identity, protected exact workflow, minimal token, create-only implementation,
and evidence narrow that trust; they do not make integration compromise safe.

These are required repository and organization configurations, not
unconditional platform guarantees. Preflight must prove that the canonical
repository's GitHub plan, visibility, and current settings expose and enforce
the exact controls above. An unavailable, degraded, or unobservable control
defers publication; it is never approximated by a broader identity or bypass.

### Hardened One-Job Intake

Private candidate custody crosses into Actions through one just-in-time,
one-job self-hosted intake runner. Its organization runner group admits only the
canonical repository and
`.github/workflows/public-release-intake.yml` at the full closeout commit;
pull-request, fork, mutable-ref, reusable-caller, and other workflow access are
denied. The runner receives no long-lived GitHub credential, project secret,
publication token, registrar credential, or unrelated checkout.

The local operator, not GitHub, must provide a fresh disposable execution
environment containing only the public candidate, pinned intake tooling, and a
private work directory. The job verifies C and S against the preconfigured key,
then revalidates M, every payload digest, and public-content constraints before
uploading one short-retention Actions artifact. A platform artifact digest is a
supplemental transport check; hosted jobs recompute the candidate graph and
fail on any mismatch.

One-job automatic de-registration is not disk erasure, memory isolation,
credential revocation, host containment, or proof of cleanup. Runner and worker
diagnostics are forwarded to bounded private durable custody, the execution
environment and work directory are destroyed after the job, and cleanup is
recorded. If exact workflow restriction, fresh isolation, diagnostic custody,
or destruction cannot be provided for a public repository, JIT intake is not
eligible and publication is deferred.

### Hosted Inspection And Protected Publication

A GitHub-hosted inspection job downloads the intake artifact and independently
revalidates M, C, S, source commit, complete inventory, digests, and public
content with read-only permission. A separate GitHub-hosted publish job waits
on the protected environment review, receives only its job-scoped attestation
authority and dedicated publisher token, and repeats the verification before
its first effect.

Release workflows cannot be invoked from pull-request-authored code, use
mutable actions, or call an untrusted reusable workflow. Environment approval
does not repair a mismatched candidate or grant broader ruleset bypass.

### Non-Transactional Staged Publication

GitHub tag creation, draft-release creation, asset upload, release publication,
release immutability, and attestation are separate remote effects. Branespace
does not describe them as one transaction. The protected publisher performs a
tested create-only sequence:

1. verify the controller's durable pre-effect intent and prove the tag, release,
   asset names, and predicate subjects absent;
2. create the exact annotated tag and draft release, upload each exact asset,
   and re-read every observed digest;
3. publish the complete draft under repository release immutability; and
4. emit the publication attestations and perform bounded final readback.

The publisher never clobbers, overwrites, edits, force-pushes, replaces, deletes,
or reuses an existing public identity. Automated cleanup does not erase a
partial draft, tag, asset, or attestation. A conflicting identity or a failure
proven to precede all publication effects is `failed_pre_effect`; after the
first possible effect, automatic retry and repair are forbidden.

A timeout, disconnect, cancellation, runner loss, or ambiguous response after
that boundary is `outcome_unknown`, not failure. Read-only reconciliation may
prove exact complete success or classify the observed subset as `partial`. It
cannot continue the sequence. A partial or unresolved version identity is
burned; publication requires a new candidate version unless reconciliation
proves the original publication complete.

### Publication Attestation Contract

Repository release immutability and its GitHub-generated release attestation
bind the published tag, commit, and release assets. In addition, every
manifest-listed payload and M receives a Branespace publication attestation
whose in-toto subject name and SHA-256 equal the published bytes. Its predicate
type is exactly:

```text
https://branespace.ai/attestations/publication/v1
```

Its predicate input is the following closed v1 object. Branespace writes that
input as exact `branespace.canonical_json.v1` bytes before attestation:

```json
{
  "candidate_commitment_sha256": "sha256:<64 lowercase hex>",
  "candidate_manifest_sha256": "sha256:<64 lowercase hex>",
  "canonical_repository": "branespaceai/branespace",
  "closeout_commit": "<40 lowercase hex>",
  "publication_mode": "no_rebuild_distribution",
  "release_tag": "<exact manifest tag>",
  "schema_id": "branespace.public_release_publication.v1",
  "schema_version": 1
}
```

This predicate claims only that a GitHub-hosted protected publisher distributed
an exact pre-built subject from the authenticated candidate. It is neither build
provenance nor SLSA provenance and must never use a SLSA predicate type.

Verification computes the downloaded subject digest; verifies GitHub's immutable
release attestation; verifies the custom attestation against GitHub's Actions
artifact-attestation trust root with the Sigstore Public Good instance disabled;
requires OIDC issuer `https://token.actions.githubusercontent.com`; and requires
the exact canonical repository, predicate type,
`.github/workflows/public-release.yml`, signer source digest equal to the
closeout commit, and a GitHub-hosted signer. It then enforces the closed
predicate, downloads M, C, and S from the immutable release, recomputes their
canonical bytes and digest graph, verifies S under the owner-approved key and
namespace, and checks the subject against M. A root, key, workflow, predicate
type, or repository identity supplied only by the candidate or a fork is not a
trust anchor.

GitHub's verifier establishes the attestation signature and asserted workflow
identity; it does not understand Branespace's custom predicate semantics. The
Branespace verifier must therefore independently enforce the exact closed field
set, values, canonical candidate graph, and subject-to-manifest relationship.
GitHub's attestation action may serialize the parsed predicate inside the signed
in-toto statement; Branespace does not claim preservation of the predicate-input
wire spelling and verifies the decoded closed object instead.

### Durable Publication Attempt State

The local publication controller creates one durable, content-free attempt
record before JIT registration and is its single writer. Before dispatching a
publish-capable job, it durably enters `publishing` and emits the exact
attempt-id and C-digest authorization that the protected job must verify.
Consequently, a controller crash after dispatch is conservatively recoverable
as a possibly effected attempt rather than an unrecorded remote mutation.

Verified hosted phase receipts and bounded read-only remote observations feed
the record; workflow logs or mutable UI status are not a second truth. The
record binds attempt id, M and C digests, release/tag/commit, workflow run and
job identities, phase timestamps, last completed effect, observed remote object
ids and digests, cleanup, and bounded failure or uncertainty codes. It retains
no credential, candidate payload, private diagnostic, or secret.

The closed states are:

```text
prepared -> intake_staged -> inspected -> publish_requested -> publishing
     |            |             |                 |              |
     +------------+-------------+-----------------+--------------+-> failed_pre_effect
                                                               +-> published
                                                               +-> partial
                                                               +-> outcome_unknown
outcome_unknown --read-only reconciliation--> published | partial
```

`published` requires exact final readback of the tag object, immutable release,
asset set and digests, release attestation, and every publication attestation.
`failed_pre_effect` requires proof that no publication effect occurred and may
start a new attempt id for the same candidate. `partial` is terminal.
`outcome_unknown` suppresses mutation until read-only reconciliation resolves it
or preserves it for owner handling.

### Registry And Plugin Publication Remain Separate

This decision grants no registry acquisition key, marketplace moderation,
plugin-repository mutation, plugin signing, package-index publication, or
automatic update authority. ADR-129 and ADR-130's signed-package and registry
publication boundaries remain closed until separately admitted and implemented.

## Alternatives Considered

- **Publish from the qualification shell:** rejected because it combines
  candidate custody, verification, and public mutation in one long-lived local
  authority and weakens ambiguous-effect reconciliation.
- **Rebuild or qualify in hosted CI:** rejected because it publishes hosted
  rebuilds instead of the exact locally qualified bytes and creates a second
  construction authority.
- **Use a persistent privileged self-hosted publisher:** rejected because it
  retains public mutation authority beside source, diagnostics, and release
  inputs across jobs and releases.
- **Treat a one-job runner as sufficient isolation:** rejected because one-job
  routing does not wipe or contain the host, restrict claimants by itself,
  preserve diagnostics, or make downstream effects atomic.
- **Defer public publication:** viable whenever licensing, independent review,
  repository policy, candidate authentication, qualification, or the required
  platform controls are incomplete.

## Consequences

Consumers can verify that published bytes match an owner-authorized candidate,
exact source coordinates, and a GitHub-hosted publication record without
mistaking publication for a rebuild. This narrows trust; it does not eliminate
trust in the candidate custodian, qualification host, owner-approved signing
key, repository administrators, GitHub's identity and attestation services, or
the locally qualified toolchain and dependencies.

Release immutability prevents ordinary modification of a published tag and
asset set; it does not promise perpetual availability or prevent an authorized
administrator from deleting release or attestation records. Deletion is outside
the ordinary publisher, leaves the version identity burned, and requires an
audited owner incident or retirement action.

The cost is an offline candidate-signing identity, explicit role separation,
protected repository policy, a hardened disposable intake environment, two
hosted verification stages, non-transactional partial-effect handling, and a
durable attempt ledger. Publication remains blocked while this proposal is not
accepted or while any required control, owner trust anchor, implementation,
rehearsal, license, review, or canonical qualification is incomplete.
