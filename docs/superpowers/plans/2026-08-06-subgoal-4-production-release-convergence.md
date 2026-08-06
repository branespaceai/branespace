# Sub-goal 4: Production Release Convergence

**Status:** In progress  
**Date:** 2026-08-06  
**Authority:** Accepted ADRs 001, 013, 016, 071, 074, 079, 081, 097,
115, 116, 117, 118, 121, 122, and 123, including the exact normative
companions incorporated by ADRs 117, 118, 122, and 123  
**Predecessor:** `docs/superpowers/plans/2026-08-02-subgoal-3-public-sequential-alpha.md`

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
   dependency-lock hashes, and qualified host/model coordinates.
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
3. Add Memory-scope discovery to the existing HTTP composition-options
   projection so a Web Shell can select a valid provider/scope without hidden
   provider knowledge.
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
   installation/support material, and `SHA256SUMS`.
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

The Git choreography avoids circular commit dependencies:

1. Finish all Core runtime, package, install, backup, and hardening changes.
2. Commit that exact revision as the immutable **Core runtime pin**.
3. Repin and commit Agentic Engine, Memory, and macOS computer provider to the
   Core runtime pin; run every external suite from clean worktrees.
4. Run the non-live full Core matrix and the opt-in live Ollama + Memory +
   macOS-computer CLI and HTTP matrix on those exact pins.
5. Add a closeout-only Core compatibility lock and acceptance audit that refer
   to the final external commits. No runtime behavior may change after the
   runtime pin.
6. Build and verify artifacts from the runtime pin, attach closeout metadata,
   and create the RC tags only after every source and artifact check passes.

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
  content leak scans, fresh-process metadata-only inspection, and final clean
  worktree verification.

## Release Claim Rule

Sub-goal 4 is complete only when the immutable source pins, dependency locks,
installed artifacts, snapshot recovery path, full regression matrix, and live
four-role production evidence all agree. A skipped live/platform gate is
reported as unqualified, not inferred from mocks. A failed recovery or
shutdown gate blocks the RC. The final handoff must distinguish the exact
qualified host from broader platform aspirations and must list every remaining
unsupported boundary explicitly.
