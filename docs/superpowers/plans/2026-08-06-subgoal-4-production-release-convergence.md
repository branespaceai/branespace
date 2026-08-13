# Sub-goal 4: Production Release Convergence

**Status:** Completed at the verified pretag boundary on 2026-08-13
**Date:** 2026-08-06
**Authority:** Accepted ADRs 001, 013, 016, 071, 074, 079, 081, 097,
115, 116, 117, 118, 121, 122, and 123, including the exact normative
companions incorporated by ADRs 117, 118, 122, and 123
**Predecessor:** preserved at tag `docs-baseline-2026-08-13` as
`docs/superpowers/plans/2026-08-02-subgoal-3-public-sequential-alpha.md`
**Completion boundary:** the final lock, 46-record evidence ledger, acceptance
audit, closeout commit, verified bundle, and pretag receipt passed independent
review. Creating or publishing a tag remains a separate owner-authorized action.

## Outcome

Converge the accepted one-node sequential trusted-host stack into a
production-grade, macOS-first backend release candidate. The release must be
installable from immutable artifacts, reproducible from exact dependency and
cross-repository pins, recoverable through a tested stopped-node snapshot, and
supported by executable regression, upgrade, failure, and live four-role
evidence.

This is a release-convergence plan, not a new architecture decision. It adds
operational machinery, verification, packaging, and bounded hardening around
the existing accepted architecture. It must not expand the kernel or weaken
any accepted policy boundary merely to simplify release work.

## Qualified RC Envelope

The initial release candidate is deliberately narrow:

1. One loopback-only local node on the qualified macOS arm64 host.
2. CPython 3.14 and the exact dependency lock shipped with the release.
3. Synchronous sequential Runs using
   `agent.run.sequential.trusted_host.v1`.
4. One exact Agentic Engine, one exact leaf model, one optional correlated
   Memory provider/scope, and one exact current-user macOS computer resource.
5. Ollama as the live-qualified local model provider. The OpenAI provider is
   implemented and tested but is not credentialed-live-qualified by this
   sub-goal unless that opt-in gate is actually run.
6. Trusted-host current-user command execution with `containment=none`.
7. Durable inspection after restart, but no Run resumption, redispatch,
   reconciliation, or automatic retry.
8. Stopped-node whole-home backup and restore into an absent target only.

## Explicitly Unsupported or Deferred

- Parallel Runs within one Agentic Engine execution, child agents, generic
  schedulers, worker pools, leases, checkpoints, or restart resumption.
- Sandboxing, workspace isolation, hostile plugins, remote command execution,
  or any containment claim.
- Remote HTTP exposure, multi-node operation, distributed coordination, or
  online backup.
- Down migrations, in-place binary downgrade over a forward-migrated home, or
  partial/cross-machine restore.
- Memory export/import, portable corpus exchange, or forensic erasure claims.
- Linux, Windows, macOS Intel, background/PTY command execution, and generic
  device support.
- A public licensing decision. Until the owner selects distribution terms,
  the RC is an internal/private engineering artifact and public distribution
  remains blocked on explicit legal metadata.
- The separate Web Shell implementation. Core must publish and test the exact
  versioned integration contract it consumes.

## Work Package 1: Freeze the Release Contract

1. Keep this plan as the executable scope record; do not allocate a new ADR.
2. Establish `0.1.0rc1` as the Core package/API release identity from one
   source of truth.
3. Define a closed machine-readable compatibility lock containing the release
   envelope, exact Core runtime commit, exact external repository commits,
   plugin and runtime identities, contract/sidecar digests, catalog hashes,
   dependency-lock hashes, qualified host/model coordinates, the fixed real
   Ollama client path and exact executable digest, and exact hashes for the
   R-pinned acceptance-procedure and release-receipt contracts.
4. Commit a Web Shell integration contract covering both launch-fragment
   handoffs, one-use redemption, in-memory bearer/presenter custody, Origin
   rules, proof construction, idempotency, approvals, cancellation, restart
   invalidation, no-store responses, and the sequential state machine.
5. Correct stale predecessor documentation without rewriting historical
   evidence.

## Work Package 2: Graduate Production Memory

1. Preserve the four historical Gate-A tests against their frozen baseline;
   port only the current-production verifier and tests to current Core module
   boundaries.
2. Verify installation, activation, private migrations, exact contract and
   sidecar identities, settings, restart, Recall, Observe, and revectorization.
3. Bind the separate Web Shell build to the compatibility lock's one closed,
   non-secret `memory_candidate_probe`, then use the existing HTTP
   composition-options projection only to validate and echo that exact
   candidate. The endpoint is not Memory discovery or enumeration, the shell
   sends no plugin id in the query, and an empty or mismatched echo leaves
   bound Memory unavailable without fallback. V1 supports only the locked
   default scope. The echo proves mounted provider correlation and syntactic
   scope shape, not scope existence, data, policy, authority, or active
   generation; full challenge preparation may still fail closed.
4. Commit a content-safe four-repository smoke harness and run:

   - an empty-scope seed Run whose terminal Observe retains a unique fact;
   - restart and an independent CLI Run that Recalls the fact and performs the
     Agentic Engine computer-model-computer strategy;
   - the same production path through authenticated HTTP using explicit
     Memory selectors and the accepted out-of-process approval flow;
   - local revectorization, restart recovery, and recall from the promoted
     generation.

5. Prove that private Memory content stays out of Core-managed durable state,
   while Jobs, Runs, Moves, capability facts, active vector-space identity,
   and every SQLite database remain coherent and inspectable.

## Work Package 3: Reproducible Packaging and Installation

1. Bound direct runtime and development dependencies and generate hash-bearing
   PEP 751 locks for the qualified macOS arm64 / CPython 3.14 target.
2. Build a wheel and source distribution, inspect their contents, and prove
   that all Core migrations are present while tests and top-level source
   catalogs are absent.
3. Install the wheel non-editably into a fresh environment from the server
   lock and smoke `--version`, `init`, `doctor`, and server startup/help.
4. Build a release bundle containing the Core artifacts, persistent Core,
   Agentic Engine, Memory, and macOS-computer catalogs, compatibility lock,
   lock-pinned R operator documents, K's acceptance audit, every audit-pinned
   sanitized evidence file, and `SHA256SUMS`.
5. Add one authoritative local release command. Hosted CI, when a remote is
   configured, must invoke the same validation and test-tier entry points.

## Work Package 4: Upgrade, Backup, Restore, and Rollback

1. Implement a versioned, offline node-snapshot directory format in
   application/CLI layers; add no kernel backup primitive.
2. Require all node processes to be stopped. Refuse active locks/journals,
   symlinks, hard links, unsafe file types, changing inventories, corrupt
   SQLite databases, foreign-key failures, and invalid object hashes.
3. Include the Core database, every expected plugin-private database, local
   content-addressed objects, staged runtime artifacts, and relevant local
   configuration/lifecycle material. Exclude logs, ephemeral coordination
   state, and all secret values.
4. Emit a canonical manifest with release/pin coordinates, migration ledgers,
   file sizes, modes, and SHA-256 hashes; build privately and publish
   atomically.
5. Verify a snapshot independently and restore only into an absent target,
   validating everything before atomically publishing the restored home.
6. Define rollback solely as restoring the verified pre-upgrade snapshot and
   running the previous exact release bundle. Never down-migrate and never run
   an old binary over a forward-migrated home.
7. Prove fresh/idempotent initialization, representative `0008` through
   current migration, failure/retry, older-binary rejection, appended private
   plugin migration/rejection, snapshot round-trip, corruption refusal, and
   rollback round-trip with Memory rows, objects, and runtime artifacts.
8. Enforce private local-home permissions and power-loss-conscious object
   publication durability where the host filesystem permits it.

## Work Package 5: Failure and Shutdown Hardening

1. Establish one release-wide shutdown-settlement invariant that is longer
   than every pinned first-party provider timeout plus bounded worker and
   observation cleanup. Do not claim hard cancellation of an already in-flight
   provider request.
2. Prove time-scaled stalled-provider shutdown and a real server-process
   `SIGTERM` path.
3. Add real SQLite-full tests for both pre-effect and post-effect persistence
   failure. Pre-effect failure must dispatch nothing; post-effect uncertainty
   must retain intent, record `outcome_unknown`, quarantine where required,
   and never retry.
4. Kill a subprocess during an active `BEGIN IMMEDIATE`, then prove rollback
   journal recovery and database integrity.
5. Kill a real Core process after computer T1, then prove fresh inspection,
   quarantine, no redispatch, and no resumption.
6. Exercise live CLI `SIGINT` and a public two-Run physical-resource
   contention race through supported surfaces.

## Work Package 6: Immutable Pins and Release Evidence

The cycle-free closeout choreography is **R → L → E → A → K → B → T**:

1. Finish all Core runtime, package, install, backup, schema, documentation, and
   hardening changes; commit that exact revision as immutable runtime pin R.
2. Repin and commit Agentic Engine, Memory, and macOS computer provider to R.
3. Build Core artifacts from clean R outside every checkout, then freeze the
   canonical compatibility-lock bytes L with exact artifact, catalog, plugin,
   model, host, and R-operator-document hashes.
4. Run every R-pinned procedure-registry gate against L on exact clean R/E/M/C,
   emitting one sanitized canonical evidence file E per named gate. The Core
   non-live gate runs the exact fast and extended tiers, excluding the separate
   live test. The artifact gate fresh-rebuilds exact R after L and compares both
   artifacts to L. Four-role-derived generic records hash the exact structured
   CLI and HTTP evidence from which they are projected; they cannot be
   fabricated as summary-only siblings. An authoritative runner executes every
   direct procedure with its R-pinned timeout and writes its canonical evidence;
   evidence is never hand-authored. Run the 36 non-final direct-generic gates
   first, then one no-replace four-role transaction that publishes two
   structured and seven derived records. The final clean-pin gate requires
   those other 45 records, then revalidates current exact clean R/E/M/C. No
   required gate may be skipped or aggregated away. Qualified child processes
   use fixed `/usr/bin:/bin` PATH authority; the Ollama client is invoked by its
   lock-pinned absolute path after current-user ownership, restrictive-mode,
   and stable-byte checks.
5. Create canonical acceptance audit A. A records L's digest and exact
   R/E/M/C/host coordinates and hashes every E file, but contains neither K nor
   a release tag.
6. Commit exactly L and A once over R to obtain K. K is a single-parent direct
   child whose sole parent is R; the R..K diff must contain only
   `locks/compatibility-lock.json` and
   `docs/release/0.1.0rc1-acceptance-audit.json`.
7. From clean R, validate K and every external Git object; build and independently
   verify bundle B from R artifacts/documents, external Git catalogs, K's L/A
   blobs, and A-pinned E.
8. Create annotated RC tag T on K only after B passes. Its canonical receipt
   records K, L/A/checksum digests, the bundle-verification result, exact host,
   and time. The qualified receipt verifier requires an annotated-tag object
   targeting exact K, validates its canonical JSON message, correlates it to B,
   and re-runs bundle verification. No source byte may change after K.

The release gate uses two independent canonical Core clones, each with an
in-tree `.git` directory; linked checkouts created by `git worktree add` are
unsupported. The authoritative build and release tools execute in one clean
detached checkout at R. L and A are prepared in the separate closeout checkout
and become the only K changes. Artifacts, E, and B live outside both checkouts.
Never copy L, A, or evidence into R: R must remain exactly clean, and those
closeout files do not exist at that historical revision. A cannot claim post-K
bundle verification; only T records that later result.

## Required Regression Matrix

The release gate comprises all of the following, not a subset inferred from
fixture coverage:

- Architecture, ADR corpus, contract/package digest, plugin-boundary, and
  test-tier inventory checks.
- Every non-live Core test plus Ruff lint and formatting checks.
- Full Agentic Engine, Memory current-production, and macOS-provider suites.
- Fresh noneditable artifact installation and installed-runtime smoke.
- CLI/HTTP parity, authorization, presenter, approval, idempotency,
  cancellation, shutdown, restart, no-resumption, contention, and storage
  failure paths.
- Core and plugin migration upgrade/retry/rejection matrix.
- Offline backup verify/restore/rollback positive and negative matrix.
- Live Ollama inference and embedding with the exact recorded model digests.
- Live four-role production CLI and authenticated HTTP proofs using exact clean
  repository pins.
- SQLite integrity/foreign-key checks, object-hash verification, sensitive
  content leak scans, fresh-process metadata-only inspection, and pre-closeout
  clean R/E/M/C checkout verification.
- Qualified K-bound bundle verification followed by the canonical annotated-tag
  receipt; this is post-audit evidence and is never backfilled into A.

## Release Claim Rule

Sub-goal 4 is complete only when the immutable source pins, dependency locks,
installed artifacts, snapshot recovery path, full regression matrix, and live
four-role production evidence all agree. A skipped live/platform gate is
reported as unqualified, not inferred from mocks. A failed recovery or
shutdown gate blocks the RC. The final handoff must distinguish the exact
qualified host from broader platform aspirations and must list every remaining
unsupported boundary explicitly.
