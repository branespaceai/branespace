# Permission Promptability And Recovery Dogfood Boundary Audit Design

Date: 2026-06-29

## Status

Approved for audit planning. ADR-061 is accepted.

## Target ADR

ADR-061: Permission Promptability And Recovery Dogfood Boundary Audit

## Goal

Audit the current ADR-045 through ADR-060 permission dogfood loop before adding
more behavior.

The design answers one narrow question:

```text
Does the implemented promptability and recovery dogfood loop still match the
accepted microkernel, capability, permission, HTTP, and temporary Web Shell
boundaries?
```

The audit should produce findings and proposed cleanup tasks only if needed.
It must not add runtime behavior, new routes, Web Shell UX, dependencies,
migrations, prompt persistence, generic permission controls, provider routing,
or final shell assumptions.

## Current State

The recent ADR sequence built a deliberately narrow path:

- ADR-045 added a first high-risk permission-gated dogfood plugin path.
- ADR-046 added durable grant revoke lifecycle state.
- ADR-047 through ADR-049 made grant history inspectable through typed read
  surfaces.
- ADR-050 through ADR-052 made current permission decision and local HTTP
  preflight diagnostics visible without permission mutation.
- ADR-053 defined prompt and recovery vocabulary without behavior.
- ADR-054 through ADR-056 added fixed promptability projection through
  app-service, trusted CLI, local HTTP, and Web Shell read boundaries.
- ADR-057 added fixed trusted CLI recovery.
- ADR-058 added fixed local HTTP recovery.
- ADR-059 added one temporary Web Shell fixed recovery control.
- ADR-060 added dev-only rendered interaction verification for that control.

The latest verified state on `main` is clean, with the current head:

```text
726f316 Keep Web Shell runtime guards off test sources
```

The current Web Shell is temporary. It is a local inspection and dogfood
surface, not final product shell architecture.

## Recommendation

Use an audit-only boundary.

Audit the current source, tests, and guard coverage in small independent
passes. Do not implement cleanup during the audit. Do not add guard tests
before the audit identifies a specific gap. Do not normalize names or DTOs
until the audit confirms the drift is real and worth changing.

The audit should be conservative: finding nothing in a reviewed area is a
valid result.

## Options Considered

### Option A: Proceed To More Permission UX

Add prompt persistence, browser permission management, generic recovery, or
final Web Shell UX.

This is rejected. The current loop has enough moving pieces that another
behavior slice would increase architectural uncertainty.

### Option B: Audit First

Review the existing dogfood loop from durable permission truth through
temporary Web Shell interaction verification.

This is recommended. It protects the kernel/capability substrate before the
project adds more authority-bearing surfaces.

### Option C: Add Guards First

Write more static architecture tests based on the recent ADR non-goals.

This is rejected as the first step. Guarding before auditing can encode
duplicated or over-broad assumptions.

### Option D: Cleanup First

Immediately fix suspicious naming, duplicated constants, or broad guard
patterns.

This is rejected. Cleanup should come from concrete findings, not from
discomfort with a large but still-valid boundary.

## Audit Questions

The audit should answer:

1. Does promptability stay diagnostic and fixed-subject?
2. Does recovery stay fixed-subject and authority-bearing without becoming a
   generic grant route?
3. Does local HTTP verify authority before touching local state for sensitive
   promptability and recovery paths?
4. Does recovery delegate to the durable grant lifecycle and avoid a second
   permission state machine?
5. Do denied local HTTP invocation and recovery paths avoid idempotency
   reservation, request envelopes, traces, prompt events, retry, and replay?
6. Do Web Shell bridge and panel files avoid route leakage, source roots,
   provider controls, browser storage, and final-shell assumptions?
7. Does ADR-060's test harness remain dev-only and scoped to rendered
   interaction verification?
8. Are architecture guards appropriately scoped, or are any of them hiding
   boundary rules in brittle text scans?
9. Are there naming or result-value mismatches that could mislead future
   implementation work?
10. Are accepted ADR non-goals still represented by implementation or guard
    coverage where appropriate?

## Audit Targets

Primary source targets:

```text
branespace/app/services/permissions/promptability_queries.py
branespace/app/services/permissions/recovery_commands.py
branespace/app/services/permissions/commands.py
branespace/app/services/permissions/dtos.py
branespace/app/server/permissions.py
branespace/app/server/main.py
branespace/surfaces/http/routes/permissions.py
branespace/surfaces/http/contracts/permissions.py
branespace/surfaces/http/contracts/services.py
branespace/surfaces/http/schemas/permissions.py
shell/web/src/bridge/permissionPromptabilityClient.ts
shell/web/src/bridge/permissionRecoveryClient.ts
shell/web/src/contracts/permissionPromptability.ts
shell/web/src/contracts/permissionRecovery.ts
shell/web/src/host/PermissionPromptabilityPanel.tsx
shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx
shell/web/package.json
tests/test_architecture.py
tests/test_permission_promptability_inspection.py
tests/test_permission_recovery_commands.py
tests/test_http_permission_promptability.py
tests/test_http_permission_recovery.py
```

Reference targets:

```text
docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md
docs/adr/ADR-046-permission-grant-lifecycle-boundary.md
docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md
docs/adr/ADR-048-permission-audit-http-read-boundary.md
docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md
docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md
docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md
docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md
docs/adr/ADR-053-permission-prompt-recovery-boundary.md
docs/adr/ADR-054-permission-promptability-read-projection-boundary.md
docs/adr/ADR-055-permission-promptability-local-http-read-boundary.md
docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md
docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md
docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md
docs/adr/ADR-059-web-shell-fixed-permission-recovery-control-boundary.md
docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md
```

## Finding Format

Each finding should include:

- category;
- severity: `high`, `medium`, `low`, or `note`;
- file and line reference where practical;
- observed behavior;
- expected boundary;
- recommendation.

If a pass finds no issues, it should record `no issue` with the reviewed files
and the boundary checked.

## Non-Goals

This audit design does not add:

- code changes;
- test changes;
- architecture guard changes;
- HTTP routes;
- Web Shell behavior;
- prompt persistence;
- prompt ids;
- generic recovery;
- grant/revoke browser controls;
- retry or replay;
- provider selectors;
- source-root controls;
- database migrations;
- dependencies;
- background workers;
- settings or secrets behavior;
- real provider plugins;
- chat, memory, agents, or 3D shell behavior.

## Execution Model

Use the subagent-driven workflow for audit execution because the audit touches
multiple code and test areas. Each subagent should inspect one independent
boundary and return findings only. The main session should synthesize findings
and decide whether a separate cleanup ADR or implementation plan is needed.

Do not let subagents edit files during the audit. If a subagent finds a real
issue, record it with exact file references and defer changes until a follow-up
cleanup task is approved.

## Verification

Before running the audit, confirm repo state:

```sh
git status --short --branch
git log --oneline -12
```

Targeted verification may include:

```sh
.venv/bin/python -m unittest tests.test_architecture
.venv/bin/python -m unittest tests.test_permission_promptability_inspection
.venv/bin/python -m unittest tests.test_permission_recovery_commands
.venv/bin/python -m unittest tests.test_http_permission_promptability
.venv/bin/python -m unittest tests.test_http_permission_recovery
npm --prefix shell/web run test:interaction
```

If no code changes are made, full verification is optional. If follow-up code
or test changes are later approved, run the full current verification set.

## Open Decisions

The audit should not decide these in advance:

- whether naming drift exists;
- whether any architecture guard is too broad;
- whether a cleanup commit is needed;
- whether any finding deserves a new ADR.

Those decisions should come from concrete audit results.
