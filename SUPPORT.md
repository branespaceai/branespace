# Branespace Support Policy

## Current Release

`0.1.0rc1` is an internal/private engineering release candidate. It is not a
publicly licensed distribution. Public distribution remains blocked until the
project owner selects and records licensing terms; the absence of a `LICENSE`
file is intentional.

The candidate is not release-qualified merely because a source checkout, wheel,
or individual plugin works. Qualification requires the final immutable release
bundle, its `compatibility-lock.json`, matching checksums, and every required
release gate. The completed private receipt chain is R → L → E → A → K → B →
T: runtime source, compatibility lock, sanitized gate evidence, acceptance
audit, closeout commit, qualified bundle, and annotated closeout tag. Unless
those records exist and agree, treat `0.1.0rc1` as a candidate under
validation.

## Candidate Qualification Envelope

The intended support promise is deliberately narrow. The candidate becomes
qualified only after the final live matrix passes for the exact coordinates in
its compatibility lock. The predecessor Sub-goal 3 live evidence was collected
on macOS 26.5.2 (build 25F84), arm64, with CPython 3.14.5. That is the exact SG4
qualification target; broader macOS arm64 versions are a target, not an inferred
qualification claim.

Within that exact environment, the `0.1.0rc1` candidate envelope is:

- one local node bound to loopback only;
- the exact CPython 3.14 dependency locks shipped with the release;
- synchronous `agent.run.sequential.trusted_host.v1` Runs;
- one exact Agentic Engine provider, one exact leaf model provider, one
  optional correlated Memory provider and scope, and one exact current-user
  macOS computer-resource provider;
- Ollama as the required local live-qualification path;
- the compatibility-lock-pinned Ollama client at
  `/Applications/Ollama.app/Contents/Resources/ollama`, invoked by absolute
  path after qualified-user ownership, mode, and exact-byte verification;
- one compatibility-lock-bound default Memory candidate when bound mode is
  selected; there is no Memory provider/scope discovery, arbitrary scope
  selection, or fallback in this version;
- trusted current-user command execution with `containment=none`;
- durable metadata inspection after restart, without Run resumption; and
- stopped-node, whole-home snapshot verification and restore into an absent
  target.

The predecessor live evidence used Ollama 0.32.5 and `qwen3.6:27b` at digest
`a50eda8ed977ab48a12431878896b27ffd5cef552c17af3317d9623b939a7f1e`.
An Ollama 0.32.6 client was also observed during SG4 work, but a client-version
observation is not live-server qualification. Only the exact client path and
bytes, server, models, host, source pins, and successful live matrix bound by
the final compatibility lock constitute the `0.1.0rc1` qualification claim;
the predecessor observations never do so by themselves.

## Implemented but Not Live-Qualified

The OpenAI model provider is implemented and covered by deterministic tests,
but `0.1.0rc1` does not claim credentialed live qualification unless the final
release evidence records a successful opt-in live gate. Selecting OpenAI sends
request data to the configured cloud service and is not a local-only path.

A platform or provider may be implemented or test-covered without being in the
qualified support envelope. A skipped platform, credential, hardware, or live
gate is unqualified; mocks do not substitute for that gate.

## Unsupported or Deferred

The following are outside the `0.1.0rc1` support envelope:

- parallel Runs inside one engine execution, child agents, general schedulers,
  worker pools, leases, checkpoints, restart resumption, redispatch,
  reconciliation, and automatic retry;
- sandboxing, workspace isolation, hostile or untrusted plugins, remote command
  execution, and every containment claim beyond `containment=none`;
- non-loopback HTTP exposure, TLS termination by Core, CORS-based direct access,
  multi-node operation, distributed coordination, and online backup;
- down migrations, in-place binary downgrade over a forward-migrated home,
  overwrite restore, partial restore, and cross-machine restore;
- Memory export/import, portable corpus exchange, and forensic erasure claims;
- Linux, Windows, macOS Intel, background or PTY computer execution, and generic
  device support; and
- a separately distributed Web Shell. Core publishes the versioned integration
  contract, while the separate shell remains an independent deliverable.

## Support Conditions

Operate only from one exact release bundle. Do not mix a Core wheel with
unpinned external plugin checkouts, reuse a home with an older binary after a
forward migration, or infer compatibility from matching version strings alone.
Contract identities, runtime artifact revisions, catalog hashes, source commits,
dependency locks, model coordinates, and host coordinates must all match the
release compatibility lock.

Do not use an `ollama` found through ambient `PATH` for qualification. The lock
pins the fixed real executable path and digest; a symlink, foreign owner,
group/world-writable mode, byte drift, or replacement during a gate is a hard
failure even when its reported version is unchanged.

The standalone checksum file is not a publisher-authentication mechanism. Use
the qualified verifier with exact clean Core closeout and external Git objects,
then check the annotated internal tag receipt. Because this RC has no signing
policy, an unsigned tag is trusted only when the repository and tag were
obtained through the established private project channel; it is not suitable
for public or untrusted distribution.

The Memory candidate in that lock is only a bounded probe. Its exact HTTP echo
does not establish scope existence, corpus data, policy, authority, or active
generation. A failed full preparation preflight remains a normal fail-closed
outcome, not grounds to substitute another candidate.

Before an upgrade, create and independently verify a stopped-node snapshot.
Rollback means restoring that snapshot into an absent home and running the
previous exact release bundle. See the
[backup, restore, and rollback runbook](docs/release/0.1.0rc1-backup-restore-rollback.md).

## Getting Help

`0.1.0rc1` has private engineering support through the repository owner's
established private project channel. Include the Core version, compatibility
lock digest, exact host coordinates, command or endpoint used, sanitized error
output, and whether any external effect may already have occurred. Never send
Bearer tokens, handoff codes, presenter-session keys, API keys, raw private
Memory content, or unredacted computer output.

Security issues follow [SECURITY.md](SECURITY.md). Operational recovery follows
the [operator recovery runbook](docs/release/0.1.0rc1-operator-recovery.md).
