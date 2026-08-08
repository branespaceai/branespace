# Changelog

All notable release-level changes to Branespace Core are recorded here. This
file describes product releases; Accepted ADRs remain the architecture authority.

## Unreleased

- Runtime source commit R intentionally contains no populated compatibility
  lock, acceptance evidence/audit, qualified bundle receipt, or closeout tag.
  Release qualification produces and verifies those later through the closed
  R → L → E → A → K → B → T closeout sequence.

## 0.1.0rc1 - 2026-08-06

### Status

- Established the first internal/private engineering release-candidate identity.
- Public distribution remains blocked pending owner-selected licensing terms.
- Qualification is limited to the exact compatibility lock and release evidence;
  an individual source checkout or Core artifact is not the complete release.

### Added

- Reproducible Core wheel and source-distribution tooling with exact
  macOS arm64 / CPython 3.14 server and development locks, checksums, artifact
  inspection, and a fresh non-editable installation smoke.
- A loopback-only CLI and HTTP node surface, in-memory command-authority handoff,
  and versioned Web Shell presenter-session and proof contracts.
- The synchronous `agent.run.sequential.trusted_host.v1` path across one exact
  Agentic Engine, one leaf model, optional correlated Memory, and one current-user
  macOS computer resource.
- Durable Jobs, Runs, Moves, approval/effect facts, restart inspection, and
  metadata-only HTTP inspection without restart resumption or redispatch.
- A versioned stopped-node whole-home snapshot, independent verification, and
  atomic restore into an absent target.
- Operator installation, verification, recovery, backup/restore/rollback,
  support, security, and Web Shell integration documentation.
- A closed canonical compatibility-lock schema plus executable offline lock,
  catalog, manifest, checksum-inventory, and complete-bundle verification. A
  populated closeout lock is valid only after every exact pin and artifact is
  final and therefore exists outside runtime source R until closeout K.
- A separate closed acceptance-audit/evidence schema and cycle-free closeout
  chain. The lock pins every runtime-source operator document, K authenticates
  the audit, the audit pins the exact evidence inventory, and qualified bundle
  verification precedes the annotated internal tag receipt.
- A lock-pinned 46-gate procedure registry, authoritative canonical evidence
  runners, and a canonical annotated-tag receipt contract for the terminal
  private closeout record.

### Security Boundaries

- The trusted-host worker and computer provider run as the current user with
  `containment=none`; no sandbox or hostile-plugin claim is made.
- Secrets remain external to ordinary settings and are excluded from snapshots.
- Ollama is the required local live-qualification path. SG4 qualification
  exists only when the fixed absolute client executable, its exact bytes, and
  the complete final-lock-bound live evidence are authenticated by the later
  closeout; OpenAI support is deterministic-test-covered but is not
  credentialed-live-qualified unless its opt-in gate is separately recorded.
- Bearer tokens, launch handoffs, and presenter-session keys are memory-only and
  are invalidated by restart.

### Known Limitations

- No parallel or child-agent execution, restart resumption, automatic retry,
  remote HTTP, online backup, down migration, in-place downgrade, partial or
  cross-machine restore, sandboxing, or non-arm64-macOS qualification.
- Cancellation cannot guarantee termination of an already dispatched external
  effect. Uncertain outcomes are not automatically retried.
- The separate Web Shell frontend is not part of the Core source distribution;
  Core publishes its exact versioned integration contract.
