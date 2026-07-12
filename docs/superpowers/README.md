# Supporting Architecture Work

This directory contains design work, implementation plans, feasibility notes,
acceptance matrices, and audit evidence. It is intentionally separate from the
authoritative ADR register at `docs/adr/README.md`.

This README is a documentation convention delegated by that register. It does
not make this directory, or itself, a second source of architecture authority.

## Authority

Files here are non-authoritative by default. A document becomes normative only
when one exact Accepted ADR incorporates its exact path as a companion. The
companion inherits that ADR's status and scope; it cannot independently accept,
amend, or supersede architecture.

Terms such as `proposed`, `recommended`, `normative`, `complete`, `approved`,
or `gate passed` inside a supporting document do not override the ADR register.
When supporting prose conflicts with an ADR, the ADR governs.

## Directories

- `specs/`: design specifications, feasibility work, detailed contract shapes,
  audit reports, and acceptance matrices.
- `plans/`: ordered implementation, migration, testing, and rollout work.

A plan may implement an Accepted ADR. It does not become architecture authority
by being executed successfully.

## New Supporting Documents

Every new file should state near its beginning:

```text
Date
Status or purpose
Authority statement
Governing ADRs, if any
```

Use language that distinguishes:

- `proposed`: unresolved design input;
- `completed`: work or analysis finished, not architecture accepted;
- `historical`: retained evidence no longer recommended; and
- `normative companion`: exact detail incorporated by one named ADR.

Do not use a supporting document to create a second status system for ADRs.

## Normative Companions

Prefer no companion. When one is necessary:

- one ADR incorporates at most one companion by exact repository path;
- the ADR declares that path on one closed `Normative companion:` line in its
  `Status` section;
- the companion names exactly that ADR and inherits its status;
- the ADR owns the decision and alternatives;
- the companion owns only exact schemas, algorithms, limits, failure codes,
  vectors, or acceptance matrices;
- the companion introduces no independent architectural choice; and
- companions do not reference another document as a further normative layer.

Changing a companion in a way that changes architecture requires the governing
ADR's normal clarification, amendment, or supersession process.

## Historical Evidence

Do not delete prior specs or plans merely because implementation finished or a
later design changed direction. Mark the newer precedence clearly and keep
historical material out of the current decision spine.

Supporting documents may retain references to ADR identities and paths that
were removed from the current pre-release corpus by the 2026-07-12 baseline
consolidation. Resolve those identities through `docs/adr/LEGACY-MAP.md`; read
their exact original files at annotated tag `adr-baseline-2026-07-12` (commit
`86a44c6432199c0c9d1a909e9f02d132ace6ff60`). A historical reference does not
restore the removed file to current authority and should not be mechanically
rewritten when doing so would falsify the repository state the document records.

Audits and feasibility notes should update an existing report or add a dated
supporting report. They should not consume an ADR number unless the review
produces a new durable decision that passes the ADR admission gate.
