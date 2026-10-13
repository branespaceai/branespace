# Registry contributor portal and release admission

Date: 2026-10-13

Status: Owner-approved supporting design (2026-10-13). The owner requested braneID contributor
access, automatic approval of low-risk submissions, human review of higher-risk
submissions, and independent private enterprise deployments. The detailed
admission policy and signing change below are governed by the corresponding
2026-10-13 in-place amendment to Accepted ADR-176.
ADR-173 owns identity and Registry memberships; ADR-176 and its exact package
companion own publication and acquisition. This document grants no authority.

## Verified starting point

The latest Registry working copy was deployed to the existing staging Worker on
2026-10-13. Version `34104b06-e94d-44e9-9957-bc5f31f2280c` serves the new branding,
theme selector and catalog styling. TypeScript/build and six catalog URL tests
passed. Served HTML, JavaScript and CSS matched the built files byte for byte;
health reported signed acquisition available, braneID configured, and 48 releases.
The preceding deployment was `c2ee75d7-9f30-475e-9781-fb4fb4c241ce`.
This was a Registry app deployment, not package publication or release qualification.

Commands ran from `branespace_web/`, using the existing staging environment:

```sh
VITE_BRANESPACE_SITE_ORIGIN=https://branespace-site-staging.ivansivak.workers.dev VITE_BRANESPACE_DOCS_ORIGIN=https://branespace-docs-staging.ivansivak.workers.dev VITE_BRANESPACE_REGISTRY_ORIGIN=https://branespace-registry-staging.ivansivak.workers.dev CLOUDFLARE_ENV=staging CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false WRANGLER_SEND_METRICS=false npm run build:registry
npm run test:catalog --workspace @branespace/registry
WRANGLER_SEND_METRICS=false CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false node node_modules/wrangler/bin/wrangler.js deploy --dry-run --config apps/registry/dist/branespace_official_registry/wrangler.json
WRANGLER_SEND_METRICS=false CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false node node_modules/wrangler/bin/wrangler.js deploy --config apps/registry/dist/branespace_official_registry/wrangler.json
```

All commands exited successfully. Read-only HTTP checks also retrieved Ollama
`0.1.24`: its 500,672-byte package and 3,527-byte manifest matched their declared
SHA-256 digests. That delivery smoke test did not install code or independently
repeat Core's TUF verification. Browser inspection showed the updated branding,
theme selector and populated catalog. No schema migration, ID redeployment or
production route change was performed; broader product suites were not run.

Current implementation locations are relative to `branespace_web/` unless noted:

| Concern | Actual implementation |
| --- | --- |
| Public UI and API | `apps/registry/`, Worker `branespace-registry-staging` |
| Package and signed metadata bytes | Private R2 binding `PLUGIN_PACKAGES`, bucket `branespace-registry-packages-staging`, keys `registry-v1/sha256/<digest>` |
| Catalog, releases, publication generations and app sessions | D1 binding `REGISTRY_DB`, database `branespace-registry-staging` |
| First-party source | Private GitHub monorepo `branespaceai/branespace_plugins`; independent release versions within it |
| Account credentials | Separate ID application and database; Registry consumes OIDC |
| Publication | `src/worker/publication.ts` authenticates operator authority and admits only the official repository, namespace and AGPL-3.0-only profile |
| Community intake | `/publish` is an informational page; no submission, scanner, membership or reviewer workflow exists |

R2 is object storage, not a Git host. Contributors retain their own repositories;
the Registry needs an immutable source commit, subpath and exact package bytes.
Published packages can be downloaded through the Registry Worker. The bucket is
not exposed as a public upload/download endpoint. Staging and production names,
databases, objects and signing roots remain separate. Configured production
names are not evidence that a production service has been launched.

ID public signup, verified-email delivery, self-service recovery and privileged
action protection are not complete. Existing operator-provisioned accounts can
exercise staging; opening the portal to anyone also depends on those ID flows.

## Contributor experience

Keep the portal in the Registry application, under `/publish`; do not create a
second login system. A contributor signs in through the deployment's configured
braneID issuer and receives the Registry's own scoped session.

1. Create a publisher profile and obtain an explicit publisher membership.
   Self-service enrollment may allocate an unclaimed personal namespace under
   a Registry-owned prefix. Reserved official names, existing namespaces,
   organizations and domain claims need separate ownership proof. A display
   name, email or matching GitHub username never transfers ownership.
2. Submit a plugin ID/version, repository commit/subpath, package, declared
   compatibility, license/notices and description. The server computes hashes;
   a submitted digest or risk label is not authoritative.
3. See durable progress and bounded diagnostics for validation, security review,
   requested changes and publication. Private submissions and reports are visible
   only to current publisher members and explicitly authorized reviewers.
4. A fully checked, explicitly supported low-risk profile is automatically
   approved. Higher-risk and uncertain results enter the human review queue.
   Invalid or confirmed malicious packages are rejected or quarantined.
5. Approved exact bytes enter the existing signed publication ceremony. The
   listing becomes public only after package readback and the atomic catalog
   commit. Until then, it is a private submission, not an installable listing.

The same portal exposes a role-gated review queue: evidence, exact release diff,
requested authority, approve, reject and request changes. Reviewers cannot
approve their own submissions. Reviewer and publisher roles belong to Registry;
braneID login and ID administrator status do not grant either role.

## Admission rules

Every release, including an update from a previously approved publisher, passes
the mandatory checks. Risk is evaluated by a versioned Registry policy from
verified content, the runtime profile and registered capability contracts.
Publisher reputation may prioritize review, but cannot waive a mandatory gate.

| Result | Route |
| --- | --- |
| Complete checks, current ownership, and an expressly admitted declarative profile using reviewed consumers | Automatic approval |
| Python, JavaScript, native executables, migrations, setup hooks, new loaders, or a changed executable dependency | Human review; unsupported package mechanisms remain rejected |
| Credentials, network egress, computer execution, sensitive data, destructive/financial/physical effects, or agent instructions that can request those effects | Human review with the relevant capability and data-flow evidence |
| Missing evidence, unsupported scanner/language, scan outage, timeout or unresolved finding | Blocked validation or human review; never automatic approval |
| Invalid archive, conflicting immutable version, false ownership, prohibited content or confirmed malicious behavior | Reject/quarantine with an inspectable reason |

"Declarative" must be proved against a closed schema and a reviewed consumer;
an empty permission list, `.json` suffix, `backend-only` label or small package
is insufficient. Skill instructions and executable iframe views are not
automatically low risk. Core's current trusted-host execution is not hostile-code
containment, and a scan cannot establish that arbitrary code is harmless.

Before enabling automatic approval, demonstrate at least one actual installable
low-risk plugin profile end to end. This design does not invent a new data-only
plugin format or pretend the existing 48 executable releases qualify for it.
If the current lifecycle cannot consume such a profile, first implement and
admit that narrow profile; until then the automatic approval set is empty.

Mandatory checks cover bounded archive parsing and inventory, Core manifest and
contract validation, exact source/package correspondence, namespace/version
ownership, dependency inventory and advisories, secret and malware scanning,
static analysis, license/notices, and supported-host installation rehearsal.
Preserve scanner versions, policy version, dependency digests, timestamps and
findings against the immutable candidate. Findings are evidence, not a safety
certificate. Human approval cannot override corrupt bytes, failed ownership,
invalid signatures or other mandatory integrity gates.

Do not run uploaded code in the public Worker, on an operator workstation, or
beside signing keys. Any required build or execution test uses a disposable,
resource-limited worker with no production credentials, no inherited mounts and
denied egress by default. Test-platform coverage must match the advertised
compatibility; a Python version does not imply all operating systems work.
External scanners receive source only under an explicit disclosure policy;
private enterprise code is never silently sent to public analysis services.

## Custody, transitions and publication

Use a separate private quarantine object store for uploads and scan outputs.
The public Registry download binding cannot read it. D1 records submission
ownership and append-only transitions, with current-state projections for the
portal and work queue. No extra broker is necessary for the first bounded
worker: claim queued work through database compare-and-swap and retain attempts.

```text
draft -> uploaded -> validating -> approved -> publishing -> published
                             \-> needs_review -> approved / changes_requested / rejected
                             \-> validation_blocked / rejected
publishing -> outcome_unknown -> reconcile the recorded publication receipt
published -> withdrawn (preserve immutable identity and audit history)
```

An approval binds package, manifest, source, dependency inventory, policy and
scan-evidence digests. Editing bytes creates a new candidate and invalidates
old approval. Recheck membership, namespace, evidence freshness and policy
revision at signing and commit. Concurrent submissions cannot reserve or publish
different bytes for the same ID/version. Revoked membership closes pending work.
Use request IDs and receipts; do not resend an uncertain publication request.
Safe scan retries create explicit attempts rather than rewriting earlier results.

Keep root authority offline. Automatic publication needs a restricted release
signer because the present targets key is operator-held. Place that signer in a
separate publication service, outside both public intake and scanner execution.
It accepts only current exact approvals through a narrow authenticated protocol,
independently checks their authoritative state, and signs the existing TUF target
profile. It does not sign arbitrary caller-provided metadata. Scanners cannot
assert publisher ownership or approval, and the portal cannot read signing keys.

Continue the existing upload/readback/atomic publication transaction; do not add
a second listing path. Automatic approval without an operational signer would
still leave releases waiting for an operator and would not meet the requested
automatic publication outcome. Snapshot/timestamp renewal remains separate and
cannot admit new target membership. Interrupted signing and publication retain
their exact attempt and reconcile before any further effect.

The initial TUF companion rejects delegated targets and caps the repository at
10,000 targets. Preserve those limits during this slice. Capacity, D1 work per
commit and metadata growth need a measured operating envelope before public
scale; do not silently introduce delegation or weaken bounds to bypass a limit.

## Official and enterprise deployments

The official portal uses `registry.branespace.ai` and the hosted braneID issuer at
`id.branespace.ai` when production launch is approved. Staging uses its existing
workers.dev origins. Anonymous catalog reads do not require a braneID account.

An enterprise runs independently configured Registry and braneID deployments at
its own domains, for example `registry.example.internal` and `id.example.internal`.
It owns credentials, publisher roles, objects, scan data, policies and signing
roots. Login identity is the exact issuer/subject pair; identical usernames or
subjects across public and enterprise issuers are not one account. There is no
implicit federation, public fallback, synchronization or source disclosure.
Private catalog reads and package delivery must enforce enterprise access policy.
Core trusts that Registry root only through the existing explicit source flow.
Core's current acquisition transport uses anonymous HTTPS; authenticated private
downloads need an admitted credential flow as well as a private Registry server.

The shared protocol must not require Cloudflare. ID already has Worker/D1 and
Node/PostgreSQL compositions. Registry currently uses D1/R2-specific adapters;
a private runtime, database adapter and owned object-store adapter still need
implementation and end-to-end conformance. Configurable URLs alone do not make
the current Registry enterprise-ready. Personal offline Core use remains
independent of hosted identity and registries.

## Approved architecture delta

Prefer a bounded amendment to ADR-176 over a new ADR: publication already owns
the affected authority. Replace the first-party-only initial admission profile
with explicit publisher membership, namespaced ownership, immutable submission
evidence, risk-based approval and isolated release signing. Update its exact
companion where protected signing authority or admitted license values change,
the Current Decision Spine and focused executable invariants together. ADR-173
already assigns publisher/membership authority to Registry; no identity merge
or second password store is needed.

The simpler alternative is contributor intake followed by operator review and
signing for every release. That preserves current key custody and is a useful
first integration proof, but leaves low-risk publication manual. Letting the
public Worker sign anything a scanner labels clean is rejected: scanner failure
or an upload-path compromise would become release authority.

The owner approved an explicit open-source license allowlist for independent
plugins on 2026-10-13. The initial Registry policy admits AGPL-3.0-only,
Apache-2.0, BSD-2-Clause, BSD-3-Clause, ISC, MIT and MPL-2.0. Unknown identifiers,
license expressions and proprietary licenses remain outside that first policy.
The choice does not establish compatibility between mixed component licenses;
unresolved component obligations require review.

The owner has approved AGPL-3.0-only for first-party plugin code, not a universal
license requirement for independent contributors. Core's current acquisition
profile also enforces that first-party license. Preserve contributor licenses;
do not relicense submissions or invent contributor terms. Before community
publication, the V2 profile needs coordinated publisher and Core validation.
Advertised compatibility must exclude older Core versions that reject its
license/profile; changing the portal's dropdown is not sufficient.
Private enterprise policy may differ without weakening public source trust.

## Small implementation slices and evidence

First prove an existing braneID account can obtain a new personal publisher
membership, upload one immutable candidate into quarantine and inspect its
private status after restart. A second account must be denied access; neither
candidate bytes nor listing may be public. Apply upload limits, quotas, CSRF,
content-type restrictions, safe text rendering and rate controls before intake.

Then run the exact candidate through manifest/archive checks and isolated scan
execution; show one successful validation and one retained failure. Add the
reviewer decision and existing publication integration, including a same-version
race, altered bytes after approval, member revocation, stale scan results,
scanner outage and uncertain commit reconciliation. Test rejection of arbitrary
repository fetch destinations and keep private network fetch disabled in the
public deployment. Caller-supplied source URLs are provenance, not fetch grants.

Finally demonstrate the admitted low-risk path without operator intervention,
and a higher-risk path that cannot publish until the appropriate human approval.
Repeat with a second isolated issuer and private storage configuration, proving
there is no cross-deployment identity, object or signing fallback. Public signup,
recovery, privileged reviewer protection, licensing terms, abuse handling and
operational recovery remain launch gates. These are focused R&D slices; final
qualification and production deployment retain their separate approvals.


## Implemented R&D slice (2026-10-14)

The web implementation now has braneID-backed publisher enrollment, private
immutable uploads, durable history, bounded source and archive validation, a
review queue, explicit approvals and a separate cron-driven release signer.
`branespace_web/apps/registry/docs/CONTRIBUTORS.md` is the operational guide.
The first automatic profile is the existing closed title-record contract with
exact MIT license text. A second reviewer can approve license/notice differences
for that same closed contract. Executable and unsupported profiles enter review
with mandatory blockers; the general isolated scan and execution workers still
need implementation before those profiles can be approved. An approval button
cannot override missing checks.

The maintained contributor test uses real local HTTPS braneID and Miniflare
D1/R2, then passes the exact Worker-signed metadata and package to Python 3.14
Core in a disposable home. Trust, acquisition, installation, activation and
record-contract inspection after recomposition pass. Additional scenarios cover
subject/issuer isolation, self-review rejection, source mismatch, altered custody,
stale reports, queue restart, commit acknowledgement loss and membership
revocation during the atomic publication transaction. No untrusted executable
plugin is run in that rehearsal.

Focused checks: 12 Registry tests (contributor, identity and catalog), 10 Core
acquisition-verification tests and two governing ADR checks. Core HTTP tests needed
an authorized rerun with loopback sockets outside the restricted sandbox.
The existing official-publication regression script also passed with disposable
keys, including renewal and uncertain outcomes. TypeScript and staging builds
pass. Test inventory was refreshed for two new Core tests (18,539 identities);
that inventory check did not execute the full product suite. New contributor
source passes the structure checker (16 files, maximum 9 entries per directory,
maximum 272 physical source lines at that inspection). Existing Vite entrypoint
and static-asset directory conventions were preserved, and affected source root
count remains within 15 project-owned entries. No release qualification is claimed.

The owner designated `ivans@branespace.ai` as the intended reviewer, but has no
braneID account yet. Registry configuration records this as pending; it does not
grant access by email. An operator must verify and bind the actual issuer/subject
after account registration. First-party owner publication remains separate.
Public signup, verified-email delivery, recovery/MFA, general native-plugin scan
workers, authenticated enterprise downloads and a private Registry runtime remain
unfinished launch dependencies.

### Staging deployment readback

The contributor slice was deployed on 2026-10-14 (local date) to
`https://branespace-registry-staging.ivansivak.workers.dev/publish`:

- Registry Worker: `7d42c79f-6047-495d-a7ae-ce5985826a1b`.
- Private signer after secret provisioning: `4b04e12c-e1e1-4851-9126-6f80774fd853`.
- Additive migration `0007_contributor_submissions.sql` applied successfully.
- Private quarantine bucket: `branespace-registry-quarantine-staging`.
- Reviewer invitation for `ivans@branespace.ai`: pending, no subject; actual
  reviewer memberships remain empty.

Live health returned `ok` and `acquisitionAvailable: true`; the existing catalog
still contained 48 plugins and the pinned root digest was unchanged. HTML, both
compiled assets, theme initialization and downloadable package helpers matched
the local build byte for byte. Anonymous contributor access returned 401.
Browser inspection verified the portal and its redirect to the configured
staging braneID sign-in page. No account was created or reviewer role granted.
The private signer has no public route and contains only the three online TUF
role keys; the root key was not provisioned to a Worker.

The downloadable Python packaging helper also passed a disposable round trip
through the Registry archive parser, including Unicode, duplicate JSON rejection,
symlink rejection, output placement and overwrite protection. The complete
contributor publication/install rehearsal above ran locally; no community
package was published to staging to claim a live cron publication result.

Focused verification commands, from `branespace_web/` unless noted:

```sh
node --experimental-strip-types --test apps/registry/tests/contributors.test.ts apps/registry/tests/identity.test.ts apps/registry/tests/catalog-query.test.ts
npm run typecheck --workspace @branespace/registry
node apps/registry/scripts/verify-publication.mjs /private/tmp/branespace-publication-rehearsal-20261013/first-candidate /private/tmp/branespace-publication-rehearsal-20261013/keys
# From the Core repository:
.venv/bin/python -B -m unittest tests.unit.app.services.registry_acquisition.test_verification tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_current_decision_spine_contains_only_accepted_adrs tests.architecture.repository.test_project_metadata.ProjectMetadataTests.test_normative_companions_are_exact_single_layer_and_status_bound -v
```

The staging build/deploy command above was repeated for this contributor build;
the signer used `apps/registry/workflows/release-signer.staging.jsonc`. These
deployment observations supplement focused conformance checks. They are not
production or release-qualification evidence.
