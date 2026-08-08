# Release Operations

These documents are the operator-facing contract for Branespace `0.1.0rc1`.
They are supporting release records, not architecture authority. Accepted ADRs
continue to govern the system.

## Release Status

`0.1.0rc1` is an internal/private engineering release candidate. Public
distribution is blocked pending owner-selected licensing terms. The complete
candidate is qualified only when the final immutable multi-repository bundle,
`compatibility-lock.json`, K-authenticated acceptance audit, audit-pinned
evidence, `SHA256SUMS`, qualified bundle verification, and annotated closeout
tag receipt agree.

A Core wheel by itself is useful for Core installation verification, but it is
not a runnable four-role Agentic Engine release. Do not compose it with arbitrary
plugin checkouts. Use only the exact catalogs and revisions named by the final
compatibility lock.

## Runbooks and Contracts

- [Installation and verification](0.1.0rc1-installation-and-verification.md)
- [Compatibility lock and bundle](0.1.0rc1-compatibility-lock-and-bundle.md)
- [Closed compatibility-lock schema](schemas/compatibility-lock-v1.schema.json)
- [Closed acceptance-procedure registry](0.1.0rc1-acceptance-procedures.json)
- [Closed acceptance-audit schema](schemas/acceptance-audit-v1.schema.json)
- [Closed release-tag-receipt schema](schemas/release-tag-receipt-v1.schema.json)
- [Stopped-node backup, restore, and rollback](0.1.0rc1-backup-restore-rollback.md)
- [Operator recovery](0.1.0rc1-operator-recovery.md)
- [Web Shell integration contract v1](0.1.0rc1-web-shell-integration-v1.md)
- [Support policy](../../SUPPORT.md)
- [Security policy](../../SECURITY.md)
- [Changelog](../../CHANGELOG.md)

The release plan is
[Sub-goal 4: Production Release Convergence](../superpowers/plans/2026-08-06-subgoal-4-production-release-convergence.md).
The plan records work and evidence requirements; it does not replace Accepted
ADRs or make an incomplete gate pass.
