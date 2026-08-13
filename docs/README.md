# Branespace Documentation

Branespace has three top-level narrative documents:

- [VISION.md](../VISION.md) owns the enduring product philosophy and engineering
  consequences.
- [AGENTS.md](../AGENTS.md) owns tactical instructions for AI coding agents.
- [README.md](../README.md) is the public product and developer front door.

One fact should have one owner. Other documents link to that owner rather than
restating it.

## Durable authority

The [Architecture Decision Register](adr/README.md) is the sole entry point for
durable architecture authority. Read the register first, then only the Accepted
ADRs and exact normative companions governing the work at hand.

A vision statement, README, implementation plan, test, audit, or release record
does not accept or amend architecture.

## Policies and operations

- [Security policy](../SECURITY.md)
- [Support policy](../SUPPORT.md)
- [Changelog](../CHANGELOG.md)
- [Release operations](release/README.md)
- [Web Shell development](../shell/web/README.md)

These files have distinct audiences and contractual purposes. They should remain
narrow and should link to one another instead of duplicating detailed rules.

## Supporting architecture records

The retained files under [superpowers/](superpowers/README.md) exist only where
an ADR, executable contract vector, governance audit, or frozen release
coordinate still requires their exact paths. They are not a general archive or
a second architecture register.

Completed plans, feasibility diaries, and superseded audits are removed from the
default branch once any durable knowledge has moved to its proper owner. Their
exact pre-consolidation text is preserved at the annotated
`docs-baseline-2026-08-13` tag. The complete disposition is recorded in
[superpowers/disposition-2026-08-13.tsv](superpowers/disposition-2026-08-13.tsv).

## Documentation lifecycle

Before adding a durable document, identify:

1. its audience;
2. the fact or contract it uniquely owns;
3. its authority;
4. its expected lifetime; and
5. the event that will retire it.

Prefer updating an existing owner over adding another narrative. Working notes
and implementation plans are temporary by default. If a document has no unique
owner or lifecycle, it should not enter the default branch.
