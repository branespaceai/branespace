# ADR-006: Plugin Supply Chain, Registry Compatibility, Acquisition and Setup Eligibility

Date: 2026-12-09

## Status

Accepted

Consolidates plugin source custody and monorepo ownership, inert source discovery, multi-registry
source authority, TUF-verified `.bspkg` package acquisition, the five-tier administrative and
activation lifecycle, content-addressed runtime artifact staging and contract sidecars, and
plugin-packaged `SKILL.md` instruction resources. Cross-references refer to the consolidated
`ADR-001` through `ADR-020` decision corpus.

## Context

Branespace's extension model requires a verifiable, non-ambient path from source authoring and
remote Registry publication through local cryptographic verification, filesystem staging, durable
contract activation across all five SQL engines (`ADR-001`), process-local snapshot execution
(`ADR-002`), and packaged agent skills (`ADR-013`)—without allowing discovery to execute code,
browsing trust to authorize executable downloads, out-of-band file edits to drift active releases,
or legacy per-plugin repository splits and private SQLite files to fragment the supply chain.

## Decision

### 1. Monorepo Source Custody, Core Stewards, and Inert Catalog Discovery

Top-level `plugins/` is an inert source catalog, never a Python package (`plugins/__init__.py` is
forbidden, and Branespace source must never import `plugins` or `plugins.*`). Core's in-tree
`plugins/` directory contains **only** the twelve inert Core contract stewards (source-only
vocabulary manifests; capability-contract stewards do not enter runtime activation) plus the
activatable capability-requirement-only declarative remote-catalog caller (`ADR-002`) so a blank
node owns substrate vocabulary without bundling feature implementations in Core.

Concrete first-party plugins reside outside Core in the owner-maintained **`branespace_plugins`
monorepo** under independently versioned plugin subpaths (retiring the legacy one-repository-per-
plugin rule), while third-party publishers retain their own repositories and open-source SPDX
licenses, and conformance-only probes live in test fixtures. First-run onboarding remains
transport-neutral host application behavior (`ADR-018`), never a lifecycle plugin.

Application composition traverses only explicitly supplied roots—never scanning parent or sibling
directories implicitly—reading `root/*/plugin.json` and one non-symlink grouping level
`root/*/*/plugin.json` within the resolved root. Duplicate canonical `plugin.id` values surface
explicit `SourceManifestConflict` diagnostics. A verified desktop may supply only its remaining
bundled manifests after an explicit provider replacement (§2). Their original catalog identities
stay intact. Other sources never lose a conflict by discovery order. Discovery reads
inert data only: it never imports Python, infers enablement or activation, prepares schemas,
registers providers, mutates settings, or grants permissions (`entrypoints: {}` is valid at
source discovery). Optional `catalog.json` sidecars (`<= 8,192` bytes, strict key validation)
supply inert summary/description prose and optional `schema_version == 2` static preview images
(`<= 512 KiB`, read via no-follow descriptors and byte-validated as static PNG, JPEG, or WebP for
trusted Shell chrome) without affecting plugin validity or `manifest_contract_digest`.

### 2. Multi-Registry Source Authority and TUF-Verified `.bspkg` Acquisition

Core persists up to `100` active local Registry source authorities (`plugin.registry_source.v1`;
`kernel.plugin_registry_source.{created,replaced,deleted}` in `ADR-001` storage) with immutable
identity coordinates (`kind: official | custom`, unique `registry_id`, unique canonical
`base_url`, `protocol_version`, Ed25519 browse keys, `allow_insecure_http`, and `identity_digest`)
and CAS-mutable `{display_name, enabled, priority}` (`deleted` is an irreversible tombstone;
`priority` orders presentation only and never resolves same-coordinate digest conflicts).
`https://registry.branespace.ai` (`ai.branespace.registry.official`) is an inert host
recommendation, never an implicit source or fallback. Every Registry browse or probe is an
explicit authorized local command (`ADR-004`, `ADR-016`) executed by the host protocol client over
HTTPS by default (plain HTTP only on explicit custom `allow_insecure_http=true`) with no
redirects, no ambient proxy, no automatic retry, and bounded DNS/IP preflight (documented
honestly as input validation rather than DNS-rebinding containment; source creation re-probes
before persisting confirmed `(registry_id, identity_digest)` and remote discovery never silently
rotates pinned keys).

**Metadata browse trust never grants executable acquisition trust.** Downloading installable
packages enforces **pinned HTTPS origins unconditionally** (never inheriting browse
`allow_insecure_http=true`) and requires a separate explicit local `trust` consent binding one
enabled source to exact bootstrap `1.root.json` bytes/SHA-256 and current Core `history_id`
(bootstrap roots cannot be mutated in place, TUF root succession cannot alter `base_url`,
`registry_id`, or browse keys, and restored Core histories fence acquisition until explicit
recovery; `ADR-001`, `ADR-004`). Package verification uses standard Ed25519 TUF (root, timestamp,
snapshot, targets; consistent snapshots, distinct role keys, no delegations, offline root
authority, and an isolated release signer verifying approved submissions—never granting signing or
reviewer authority from OIDC login or email invitations alone; application binaries remain outside
Registry authority under `ADR-017`/`ADR-018`). Canonical `kernel.plugin_registry.acquisition.v1`
(`trust`, `observation`, `receipt`) events commit atomically with `source.revision` advancement,
preserving monotonic TUF high-water marks even when target downloads fail.

For first-party v1 packages on the confirmed official Registry, signed `coreVersion` must
equal the host's supported baseline or its explicit compatibility marker. Carry these
identities forward only after verifying the contract. A distribution bump neither adds
a label nor implies a version range. All other sources and community packages require
the exact distribution version. Core checks before download and again at installation,
including receipt reconciliation. Only authorized official list requests may send the
marker to select an alternate. Older clients keep the default listing. Browse hints
grant no authority.

The official publisher can explicitly approve a particular first-party provider release for
setup in its signed package inventory. This uses the existing Registry signing authority.
Only the host can select the eligible providers and official bootstrap root (ADR-018).
Listing, acquisition, activation and permission remain separate decisions.

Each immutable signed release (`branespace.registry.package.v1` or SPDX `.v2`) binds registry ID,
plugin ID/version, `manifestSha256`, `.bspkg` digest/size, immutable `(repository, commit,
subpath)` Git coordinates, license, compatibility (`python`, `coreVersion`, platforms,
architectures), and closed file inventory. `.bspkg` archives use canonical uncompressed
`ZIP_STORED` (`<= 64 MiB` archive, `<= 16 MiB` per file, `<= 4,096` regular NFC paths, depth
`<= 16`, casefold-collision-free, verified by byte-exact canonical re-encoding without
`extractall`, requiring `plugin.json`, non-empty `LICENSE`, and all declared runtime artifacts),
run zero package code or hooks, materialize into private content-addressed host custody, record a
canonical `receipt`, and enter the standard local install lifecycle. Acquisition and receipt-only
reconciliation protect local installs. Only an explicit replacement of the exact current desktop
starter model provider by a newer setup-approved official release (ADR-018) can displace a local
baseline. Check the reviewed installed identity before download and again at lifecycle commit.
The receipt alone confers no replacement consent. Preserve the packaged files. Only the installed
verified successor takes that provider’s place in the desktop catalog on restart. A broken
successor cannot silently select the baseline. Uninstall restores availability of the bundled
source without enabling it. Registry submissions remain private quarantine content until verified immutable
upload readback and atomic CAS catalog publication (first-party `AGPL-3.0-only` ownership never
relicenses community allowlist SPDX submissions; mandatory integrity failures cannot be approved
away and updates never inherit prior approval; executable or sensitive submissions require an
authorized human reviewer distinct from the submitter, with any analysis isolated in a disposable
keyless runner; public and private Registry/`braneID` deployments never implicitly federate; and
withdrawal stops new acquisitions without removing installed code). A public Registry website
never guesses loopback URLs, holds Core bearers, or exercises local command authority (`ADR-016`,
`ADR-017`), and installed plugins continue operating offline during Registry outages.

### 3. Five-Tier Lifecycle Separation, Event-Folded Activation, and Schema Preparation

Core strictly separates five non-interchangeable phases:

```text
source_discovered != {installed | enabled | disabled} != activated != runtime_loaded
```

`failed` always qualifies a specific phase. Administrative state in the selected database
(`ADR-001`) transitions via `kernel.plugin.{installed,release.replaced,enabled,disabled,uninstalled}`
for release tuple `(plugin_id, name, version, source_root, manifest_path)`: reinstalling the
exact tuple is idempotent, while any changed coordinate resets state to `installed` via
`release.replaced` without carrying over enablement or activation. `uninstall` atomically appends
`disabled` (if enabled), removes the active lifecycle row, and appends `uninstalled`—retiring
prior activation history for current folding while preserving configured sources, historical
events, domain records, and user artifacts.

**Activation is event-derived (`kernel.plugin.activation.{succeeded,failed}`) with no standalone
mutable phase-status table** (rebuildable activation-event pointers on `plugin_lifecycle` remain
verified against joined canonical events) and never imports plugin code into
`ActiveCapabilityRegistry` (`ADR-002`). A plugin is currently activated iff its administrative
state is `enabled`, one non-conflicting source candidate matches `(plugin_id, version,
manifest_path)`, `migrations` is empty, and its latest post-uninstall activation event is
`succeeded` with matching `manifest_contract_digest` and `runtime_artifact_revision` (enforcing
bounded declaration-catalog capacity, versioned declaration-identity immutability, and non-empty
`entrypoints` except for the six closed non-entrypoint activation shapes:
`connection_type_only`, `capability_requirement_only`, `domain_record_contract_only`,
`semantic_contract_only`, `sandboxed_view_application`, and `skill_only`).

**Legacy per-plugin SQLite files and plugin `.sql` `migrations` are retired and rejected at
preflight (`ACTIVATION_PRIVATE_STORAGE_UNSUPPORTED`).** Plugins never execute SQL or DDL;
logical plugin-owned state resides in the single `ADR-001` database, and plugins declaring
`ADR-008` `domain_record_types` require verified offline adapter preparation under exclusive
maintenance (direct CLI maintenance or `ADR-001` §7 / `ADR-018`'s shutdown-proven Web-to-native
handoff) before `activation.succeeded` commits.

### 4. Content-Addressed Artifact Staging, Snapshot Sidecars, and `SKILL.md` Resources

Plugins with executable code, `ADR-019` view assets, or packaged skills declare
`runtime_artifacts` (`<= 4,096` relative POSIX paths, depth `<= 16`, `<= 16 MiB` per file,
`<= 64 MiB` aggregate). Before activation succeeds, Core reads every declared regular file via
no-follow parent handles (rejecting symlinks, NTFS reparse points, hard links, special files, and
concurrent mutation, staging under private owner/DACL modes with file flushing and honest non-
sandbox / Windows directory-durability bounds), computes `runtime_artifact_revision`
(`branespace.plugin_runtime_artifact_revision.v1`), stages bytes under `<home>/runtime_artifacts/`,
and re-verifies inside the activation transaction. Subsequent byte drift without explicit release
replacement fails closed (`activation_runtime_artifact_drift`). For `model.embed` (`ADR-009`) and
`relevance.query` (`ADR-012`), manifests may optionally declare `provider_runtime_artifacts`
subsets covering all providers of that capability (including direct callable provenance) so
unrelated plugin file edits do not perturb vector-space or relevance implementation digests while
whole `runtime_artifact_revision` remains the sole activation and stage identity.

At `ADR-002` runtime load, Core snapshots the verified stage into memory, compiles Python modules
exclusively from the snapshot without filesystem fallback, and validates `declare_provider_contract`
registrations (`<= 256` per plugin) into eight-field `ActiveCapabilityProviderContractSidecar`
records bounded by activated `contract_references` and resolved `ADR-002` packages (dropping a
plugin's entire `RuntimeContribution` on any mismatch).

Plugins may package up to `64` non-overlapping skills (`.../<name>/SKILL.md` plus inert
references/scripts/assets inside `runtime_artifacts`, requiring no Python entrypoint; installing
or reading a skill never imports or executes scripts). Enabled, activated skills form one cross-
Profile catalog supporting `$name`, leading `/name`, `$plugin.id:name`, and leading
`/plugin.id:name` references—masking fenced and inline code, Markdown blockquotes, and numeric
monetary tokens such as `$100`, and failing actionably on ambiguity or unavailability without
substitution. Conversation Runs (`ADR-013`; non-conversation Runs receive no ambient skill
catalog) receive an immutable revision-pinned catalog snapshot and Run-bound `skill_catalog` /
`skill_read` callbacks (`<= 32` reads, `<= 64 KiB` UTF-8 per read, `<= 256 KiB` Run budget,
recording content-free provenance); skill text and imported frontmatter (such as `allowed-tools`)
never confer tool, model, or computer authority or override the user's turn goal.

Core records managed instruction-only changes through the ordinary plugin lifecycle.
Only the lifecycle writer can identify a change as instruction-only. It checks the
managed source, the closed skill-only manifest with no entrypoints and the affected
release, including the previous release on replacement. Such changes update the skill
catalog for subsequent Runs without invalidating the executable generation. Missing
proof and executable changes retain the runtime fence. The Shell accepts a changed
lifecycle receipt without rollover only with matching Core evidence for the reviewed
skill manifest. The existing exemption for an absent, inactive uninstall remains.
An uncertain reply retains the existing recovery hold.

## Consequences

First-party monorepo plugins and third-party community releases share one deterministic supply
chain—inert discovery, explicit TUF root consent, canonical `.bspkg` verification, no-follow
content-addressed staging, event-folded 5-engine activation, snapshot-compiled sidecars, and
authority-free `SKILL.md` delivery—while retiring three normative companions (`1,093` lines), the
7-repository split rule, and per-plugin SQLite `.sql` migrations.
