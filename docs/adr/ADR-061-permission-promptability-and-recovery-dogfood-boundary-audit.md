# ADR-061: Permission Promptability And Recovery Dogfood Boundary Audit

Date: 2026-06-29

## Status

Accepted

## Context

ADR-045 through ADR-060 created the first permission-gated dogfood loop for
branespace:

```text
first-party caller
-> high-risk capability
-> durable grant lifecycle
-> read-only diagnostics
-> fixed promptability projection
-> fixed recovery command
-> temporary Web Shell interaction verification
```

That loop deliberately stayed narrow. Permission grants and revokes are durable
local-node policy state. Promptability is diagnostic and non-authoritative.
Recovery is a fixed authority-bearing command that delegates to the existing
grant lifecycle. The temporary Web Shell is replaceable and only exercises
bounded local-node surfaces.

The sequence is now large enough that the next responsible step is not another
feature. The project should audit the whole dogfood boundary before adding more
permission UX, prompt persistence, generic recovery, provider routing,
background work, or final Web Shell behavior.

## Options Considered

### Option A: Continue Adding Dogfood Behavior

Proceed directly to prompt persistence, generic recovery, browser permission
management, or broader Web Shell permission UX.

This is rejected. The recent ADR sequence already added several adjacent
diagnostic and recovery surfaces. More behavior now would make it harder to
see whether the current authority flow, package boundaries, and guard coverage
are clean.

### Option B: Run A Narrow Architecture Audit

Audit the accepted ADR-045 through ADR-060 dogfood loop against the current
implementation, tests, and architecture guards. Record findings and propose
only small cleanup tasks if the audit identifies real drift or unnecessary
complexity.

This is the chosen option. It preserves the early Milestone 0 discipline: slow
down, check boundaries, and prefer deletion or tighter constraints over new
behavior.

### Option C: Add More Static Guards Without An Audit

Add additional architecture tests around recent permission and Web Shell
surfaces.

This is rejected as the primary next step. Static guards may be useful later,
but adding them without first auditing the current boundary risks encoding the
wrong rules or duplicating brittle assertions.

### Option D: Refactor The Permission Dogfood Code Now

Start cleaning up naming, duplicated rules, DTO shape, or Web Shell state
handling immediately.

This is rejected. Some cleanup may be justified, but this ADR should first
separate confirmed drift from merely uncomfortable but acceptable early-stage
code. Any implementation cleanup should come from audit findings.

## Decision

Use Option B.

Perform a narrow architecture audit of the permission promptability and
recovery dogfood boundary. The audit is read-only. It does not add runtime
behavior, source routes, UI controls, database migrations, dependencies, or
kernel primitives.

The audit should answer whether the current implementation still matches these
accepted constraints:

1. The kernel owns abstract permission and command-policy primitives only.
2. Durable grant and revoke events remain the permission lifecycle truth.
3. Promptability is a fixed diagnostic projection, not authority.
4. Recovery is a fixed command that delegates to the grant lifecycle.
5. Generic permission grant and revoke commands remain trusted CLI only.
6. Local HTTP exposes only accepted read surfaces and the one fixed recovery
   command.
7. The temporary Web Shell has no generic permission management, prompt
   persistence, retry, replay, provider selection, source-root controls, or
   final-shell assumptions.
8. Plugin source discovery remains inert, and runtime imports remain confined
   to the accepted runtime loading path.
9. Architecture guards protect real boundaries without becoming broader than
   the behavior they are meant to constrain.

## Audit Scope

Audit targets:

- ADR-045 through ADR-060;
- recent promptability, recovery, and interaction specs and plans;
- permission promptability app-service query;
- fixed trusted CLI recovery command;
- fixed local HTTP recovery command;
- permission grant lifecycle helper usage;
- local HTTP permission routes, contracts, schemas, and server composition;
- Web Shell promptability and recovery bridges, contracts, panel, and
  interaction test;
- architecture guards in `tests/test_architecture.py`;
- tests that prove deny, grant, revoke, promptability, recovery, no retry, no
  replay, no idempotency reservation, and no prompt event behavior.

The audit may inspect source files and tests. It must not edit those files
unless a separate follow-up implementation plan is approved.

## Finding Categories

Findings should be classified as:

- `boundary drift`: implementation exposes authority, imports, source roots,
  provider selection, or behavior outside the accepted ADR scope;
- `guard gap`: an accepted non-goal is not protected by tests or architecture
  guards where guard coverage is appropriate;
- `over-broad guard`: a guard blocks test-only or local implementation shape
  in a way that obscures the real boundary;
- `naming drift`: names or result values imply prompt authority, generic
  recovery, final Web Shell UX, or provider behavior that does not exist;
- `duplication risk`: the same policy rule is repeated in multiple places
  where a later change could diverge;
- `dependency risk`: dev-only or runtime dependencies have broader impact than
  ADR-060 intended;
- `no issue`: reviewed boundary matches the accepted ADRs.

Findings must include file references and explain why the issue matters. If no
issue is found in an area, the audit should say that directly.

## Non-Goals

ADR-061 does not add:

- runtime behavior;
- kernel primitives;
- app-service commands;
- HTTP routes;
- Web Shell UX;
- prompt persistence;
- prompt ids;
- request ids;
- retry or replay;
- idempotency for recovery;
- generic permission grant, revoke, promptability, or recovery surfaces;
- provider routing expansion;
- source-root request controls;
- migrations;
- dependencies;
- settings or secrets behavior;
- background workers;
- sandboxing;
- marketplace trust;
- cloud sync;
- real model providers;
- chat, memory, agents, or 3D shell behavior.

## Audit Method

The audit should be run through an explicit plan. If the audit touches code or
tests, use the subagent-driven workflow so each task can inspect one boundary
with fresh context and produce a small set of reviewable findings.

The audit should prefer existing local tools:

```sh
rg
sed
.venv/bin/python -m unittest
npm --prefix shell/web run test:interaction
```

Full verification is not required before reporting audit findings unless the
audit proposes code changes. If the audit only reports findings, targeted
commands are sufficient to confirm repo state and existing guard behavior.

## Consequences

The project pauses feature expansion and validates the current permission
dogfood loop as architecture, not product UX.

The main cost is time spent reviewing boundary shape instead of adding
behavior. That cost is appropriate for early Milestone 0 because the
permission/capability loop is central to the microkernel substrate.

If the audit finds issues, follow-up work should be small and separately
approved. If the audit finds no issues, the next ADR can proceed from a cleaner
baseline.
