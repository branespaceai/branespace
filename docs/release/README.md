# Release Operations

Use the [0.1.0 release operations guide](runbooks/0.1.0-release-operations.md)
for the stable build. The [support envelope](runbooks/0.1.0-support-envelope.md)
defines the Core and Safari test environment. The [first stable verification guide](qualification/0.1.0-corrected-verification.md)
explains how to verify the published binaries and read the results of the
[qualification procedures](qualification/0.1.0-acceptance-procedures.json).

## Historical 0.1.0rc1 records

These documents ship unchanged in the release bundle. **Source** links use
the repository layout; **Bundle** links use the installed bundle layout.
Links marked **Source only** refer to material outside that bundle.

These documents are the operator-facing contract for Branespace `0.1.0rc1`.
They are supporting release records, not architecture authority. Accepted ADRs
continue to govern the system.

### Release candidate status

`0.1.0rc1` is an internal/private engineering release candidate in R&D
release-contract repair before a fresh qualification. No
`v0.1.0rc1` tag exists. The private pretag candidate completed on 2026-08-13 is
superseded: its compatibility lock L, evidence E, acceptance audit A, closeout
commit K, bundle B, and pretag receipt are invalid for the repaired source and
must not be reused. The source is licensed under `AGPL-3.0-only`, but public
distribution remains blocked until the exact source coordinates are frozen,
the complete release contract passes, and publication is separately authorized.

A complete tagged candidate exists only after a new immutable
multi-repository runtime coordinate R and compatibility lock L are frozen, the
closed 48-gate ledger is rerun with no unauthorized skips (the macOS source
verifier alone freezes exactly seven historical Debian skips), and L, E, A, K, B,
`SHA256SUMS`, qualified bundle verification, annotated tag, and closeout
receipt all agree. Creating or publishing that annotated tag remains a
separate owner-authorized action.

A Core wheel by itself is useful for Core installation verification, but it is
not a runnable four-role Agentic Engine release. Do not compose it with arbitrary
plugin checkouts. Use only the exact catalogs and revisions named by the final
compatibility lock.

### Release candidate runbooks and contracts

- Installation and verification ([Source](runbooks/0.1.0rc1-installation-and-verification.md); [Bundle](0.1.0rc1-installation-and-verification.md))
- Compatibility lock and bundle ([Source](runbooks/0.1.0rc1-compatibility-lock-and-bundle.md); [Bundle](0.1.0rc1-compatibility-lock-and-bundle.md))
- [Closed compatibility-lock schema](schemas/compatibility-lock-v1.schema.json)
- Closed acceptance-procedure registry ([Source](qualification/0.1.0rc1-acceptance-procedures.json); [Bundle](0.1.0rc1-acceptance-procedures.json))
- [Closed acceptance-audit schema](schemas/acceptance-audit-v1.schema.json)
- [Closed release-tag-receipt schema](schemas/release-tag-receipt-v1.schema.json)
- Stopped-node backup, restore, and rollback ([Source](runbooks/0.1.0rc1-backup-restore-rollback.md); [Bundle](0.1.0rc1-backup-restore-rollback.md))
- Operator recovery ([Source](runbooks/0.1.0rc1-operator-recovery.md); [Bundle](0.1.0rc1-operator-recovery.md))
- [Web Shell integration contract v1](0.1.0rc1-web-shell-integration-v1.md)
- [Web Shell candidate preparation — Source only](web-shell/0.1.0rc1-web-shell-candidate-preparation.md)
- [Web Shell independent accessibility review — Source only](0.1.0rc1-web-shell-accessibility-review.md)
- Release notes ([Source](runbooks/0.1.0rc1-release-notes.md); [Bundle](0.1.0rc1-release-notes.md))
- Support envelope ([Source](runbooks/0.1.0rc1-support-envelope.md); [Bundle](0.1.0rc1-support-envelope.md))
- [Security policy](../../.github/SECURITY.md)

The release plan is
Sub-goal 4: Production Release Convergence ([Source](qualification/0.1.0rc1-production-release-convergence.md); [Bundle](0.1.0rc1-production-release-convergence.md)).
The plan records work and evidence requirements; it does not replace Accepted
ADRs or make an incomplete gate pass.

Source checkout templates for the independent Web Shell review and rollback:

- [Review draft — Source only](web-shell/0.1.0rc1-web-shell-accessibility-owner-review-template.json)
- [Unassigned review signature — Source only](web-shell/0.1.0rc1-web-shell-accessibility-owner-review-signature-template.sig)
- [Rollback selection — Source only](web-shell/0.1.0rc1-web-shell-rollback-selection-template.json)
