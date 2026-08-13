# Retained Supporting Architecture Records

This directory is a compatibility location for the small set of supporting
records whose exact paths remain coupled to an Architecture Decision Record,
an executable contract vector, a governance audit, or the frozen
`0.1.0rc1` release coordinate.

It is not a general archive, an active planning area, or a second source of
architecture authority.

## Authority

The [Architecture Decision Register](../adr/README.md) is the sole entry point
for durable architecture decisions.

A supporting document is non-authoritative unless one exact Accepted ADR names
it as that ADR's normative companion. A companion inherits only the status and
scope of its governing ADR. It cannot accept, amend, or supersede architecture
by itself.

Terms such as `proposed`, `recommended`, `complete`, `approved`, or
`gate passed` inside a supporting record do not change that rule.

## Current contents

The default branch retains only:

- four normative companions governed by Accepted ADRs 117, 118, 122, and 123;
- the rejected ADR-120 companion needed for exact historical contract vectors;
- two ADR-corpus governance audits referenced by the decision register; and
- the Sub-goal 4 release-convergence plan required by the frozen release
  contract.

No active implementation plan or design exploration lives here.

## History

The annotated tag `docs-baseline-2026-08-13` preserves the complete
pre-consolidation documentation corpus. The exact disposition of all 181 former
plans and specifications is recorded in
[disposition-2026-08-13.tsv](disposition-2026-08-13.tsv).

Removed files remain available through that immutable Git coordinate. They
should not be restored merely to keep historical links convenient, and they
must not be copied into a new `archive/` directory. Git history is the archive.

Historical references in retained records resolve through the baseline tag
when their original path no longer exists on the default branch.

## Adding supporting material

Prefer no new supporting document. Use an ADR only for a durable decision that
passes the admission gate in the ADR register.

An exact companion is appropriate only when one Accepted ADR must delegate
closed schemas, algorithms, limits, vectors, or similarly mechanical detail
that would obscure the decision. The ADR must name its exact path, and the
companion must name exactly that governing ADR.

A temporary design or implementation note must identify its purpose, owner,
authority, and retirement event. Remove it when the work closes after moving
any durable knowledge to `VISION.md`, an ADR, maintained reference
documentation, executable schemas, or tests.

Do not preserve completed plans or feasibility diaries on the default branch
by default. A release-required record belongs with its versioned release
contract; current user or developer guidance belongs in the relevant README.
