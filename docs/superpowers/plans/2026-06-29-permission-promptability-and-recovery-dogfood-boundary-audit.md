# Permission Promptability And Recovery Dogfood Boundary Audit Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Audit the ADR-045 through ADR-060 permission promptability and recovery dogfood loop without adding behavior.

**Architecture:** Keep this audit read-only. Use small independent passes over ADRs, app-service permission code, HTTP boundaries, Web Shell boundaries, and architecture guards. Produce findings with file references, then decide whether a separate cleanup ADR or implementation plan is needed.

**Tech Stack:** Python `unittest`, `rg`, `sed`, existing Solid/Vite Web Shell tests, `npm --prefix shell/web run test:interaction`, no new dependencies.

---

## Boundary Audit Summary

The approved ADR-061 boundary says:

- no runtime behavior;
- no kernel changes;
- no app-service command changes;
- no HTTP route changes;
- no Web Shell UX changes;
- no migrations;
- no dependencies;
- no prompt persistence;
- no generic promptability or recovery;
- no retry or replay;
- no provider routing expansion.

The audit should inspect code and tests, then report findings. It should not
edit source files. If cleanup is needed, create a separate follow-up plan.

## File Structure

Read only:

- `docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md`
- `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`
- `docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md`
- `docs/adr/ADR-048-permission-audit-http-read-boundary.md`
- `docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md`
- `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`
- `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`
- `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md`
- `docs/adr/ADR-053-permission-prompt-recovery-boundary.md`
- `docs/adr/ADR-054-permission-promptability-read-projection-boundary.md`
- `docs/adr/ADR-055-permission-promptability-local-http-read-boundary.md`
- `docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md`
- `docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md`
- `docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md`
- `docs/adr/ADR-059-web-shell-fixed-permission-recovery-control-boundary.md`
- `docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md`
- `docs/adr/ADR-061-permission-promptability-and-recovery-dogfood-boundary-audit.md`
- `docs/superpowers/specs/2026-06-29-permission-promptability-and-recovery-dogfood-boundary-audit-design.md`
- `branespace/app/services/permissions/promptability_queries.py`
- `branespace/app/services/permissions/recovery_commands.py`
- `branespace/app/services/permissions/commands.py`
- `branespace/app/services/permissions/dtos.py`
- `branespace/app/server/permissions.py`
- `branespace/app/server/main.py`
- `branespace/surfaces/http/routes/permissions.py`
- `branespace/surfaces/http/contracts/permissions.py`
- `branespace/surfaces/http/contracts/services.py`
- `branespace/surfaces/http/schemas/permissions.py`
- `shell/web/src/bridge/permissionPromptabilityClient.ts`
- `shell/web/src/bridge/permissionRecoveryClient.ts`
- `shell/web/src/contracts/permissionPromptability.ts`
- `shell/web/src/contracts/permissionRecovery.ts`
- `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`
- `shell/web/package.json`
- `tests/test_architecture.py`
- `tests/test_permission_promptability_inspection.py`
- `tests/test_permission_recovery_commands.py`
- `tests/test_http_permission_promptability.py`
- `tests/test_http_permission_recovery.py`

Do not modify files during this audit.

---

### Task 1: Repo State And ADR Chain Audit

**Files:**

- Read: `docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md`
- Read: `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`
- Read: `docs/adr/ADR-047-permission-grant-audit-inspection-boundary.md`
- Read: `docs/adr/ADR-048-permission-audit-http-read-boundary.md`
- Read: `docs/adr/ADR-049-permission-audit-web-shell-read-boundary.md`
- Read: `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`
- Read: `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`
- Read: `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md`
- Read: `docs/adr/ADR-053-permission-prompt-recovery-boundary.md`
- Read: `docs/adr/ADR-054-permission-promptability-read-projection-boundary.md`
- Read: `docs/adr/ADR-055-permission-promptability-local-http-read-boundary.md`
- Read: `docs/adr/ADR-056-permission-promptability-web-shell-read-boundary.md`
- Read: `docs/adr/ADR-057-trusted-cli-permission-recovery-boundary.md`
- Read: `docs/adr/ADR-058-fixed-local-http-permission-recovery-command-boundary.md`
- Read: `docs/adr/ADR-059-web-shell-fixed-permission-recovery-control-boundary.md`
- Read: `docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md`
- Read: `docs/adr/ADR-061-permission-promptability-and-recovery-dogfood-boundary-audit.md`

- [ ] **Step 1: Confirm repo state**

Run:

```sh
git status --short --branch
git log --oneline -12
```

Expected: branch is `main`; worktree is clean before audit execution.

- [ ] **Step 2: Extract accepted boundary facts**

Run:

```sh
rg -n "## Status|## Decision|Non-Goals|must not|does not add|promptability|recovery|retry|replay|generic|source-root|Idempotency|Web Shell" docs/adr/ADR-04*.md docs/adr/ADR-05*.md docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md docs/adr/ADR-061-permission-promptability-and-recovery-dogfood-boundary-audit.md
```

Expected: all ADR-045 through ADR-061 files are accepted or audit-scoped, and
the recent non-goals consistently forbid generic permission UX, prompt
persistence, retry, replay, source-root controls, and provider routing
expansion.

- [ ] **Step 3: Record ADR-chain findings**

Return findings in this shape:

```text
Task 1 findings:
- no issue: ADR chain consistently separates diagnostics from authority.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 2: App-Service Promptability And Recovery Audit

**Files:**

- Read: `branespace/app/services/permissions/promptability_queries.py`
- Read: `branespace/app/services/permissions/recovery_commands.py`
- Read: `branespace/app/services/permissions/commands.py`
- Read: `branespace/app/services/permissions/dtos.py`
- Read: `tests/test_permission_promptability_inspection.py`
- Read: `tests/test_permission_recovery_commands.py`

- [ ] **Step 1: Inspect fixed promptability subject**

Run:

```sh
rg -n "SYSTEM_PERMISSION_GATE_PROMPT|inspect_system_permission_gate_promptability|LOCAL_HTTP_COMMAND_ORIGIN|PROMPTABLE|NOT_PROMPTABLE|effective_grant_state|read_permission_grants|classify_promptability" branespace/app/services/permissions tests/test_permission_promptability_inspection.py
```

Expected: promptability is fixed to the system gate caller and capability,
composes local HTTP preflight, reads effective grant state, and returns
diagnostic strings only.

- [ ] **Step 2: Inspect fixed recovery mutation boundary**

Run:

```sh
rg -n "recover_system_permission_gate_prompt|recover_system_permission_gate_prompt_from_local_http|PERMISSION_RECOVERY|_grant_permission_through_lifecycle|grant_permission|recovery_is_allowed|fixed_recovery_subject_matches|Idempotency|trace|envelope|replay|retry|prompt" branespace/app/services/permissions tests/test_permission_recovery_commands.py
```

Expected: CLI recovery admits only local CLI; local HTTP recovery admits only
local HTTP; both inspect promptability before mutation; mutation goes through
`_grant_permission_through_lifecycle`; no idempotency, envelopes, traces,
prompt events, retry, or replay appear in the recovery implementation.

- [ ] **Step 3: Run focused app-service tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_permission_promptability_inspection tests.test_permission_recovery_commands
```

Expected: tests pass.

- [ ] **Step 4: Record app-service findings**

Return findings in this shape:

```text
Task 2 findings:
- no issue: fixed promptability and recovery app-service boundaries match ADR-054 through ADR-058.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 3: Local HTTP Boundary Audit

**Files:**

- Read: `branespace/app/server/permissions.py`
- Read: `branespace/app/server/main.py`
- Read: `branespace/surfaces/http/routes/permissions.py`
- Read: `branespace/surfaces/http/contracts/permissions.py`
- Read: `branespace/surfaces/http/contracts/services.py`
- Read: `branespace/surfaces/http/schemas/permissions.py`
- Read: `tests/test_http_permission_promptability.py`
- Read: `tests/test_http_permission_recovery.py`

- [ ] **Step 1: Inspect accepted route shape**

Run:

```sh
rg -n "permission-promptability/system-gate|permission-recovery/system-gate|Authorization|Idempotency-Key|Query|Body|recover_system_gate|inspect_system_gate|local_http_command_authority_verifier|permission_recovery_command|permission_promptability_reader" branespace/app/server branespace/surfaces/http tests/test_http_permission_promptability.py tests/test_http_permission_recovery.py
```

Expected: promptability is one authority-verified `GET`; recovery is one
authority-verified `POST`; authority verification happens before app-service
reads or commands; recovery has no body, no query-controlled subject, and no
idempotency behavior.

- [ ] **Step 2: Check no generic HTTP permission mutation**

Run:

```sh
rg -n "permission-recovery|permission-prompts|grant_permission|revoke_permission|permission-grants.*post|permission-grants.*put|permission-grants.*patch|permission-grants.*delete|caller_plugin_id.*permission-recovery|capability_name.*permission-recovery" branespace/surfaces/http branespace/app/server
```

Expected: only the accepted fixed `/permission-recovery/system-gate`
references appear for recovery, and no generic HTTP grant, revoke, prompt, or
recovery routes appear.

- [ ] **Step 3: Run focused HTTP tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_http_permission_promptability tests.test_http_permission_recovery
```

Expected: tests pass.

- [ ] **Step 4: Record HTTP findings**

Return findings in this shape:

```text
Task 3 findings:
- no issue: fixed local HTTP promptability and recovery boundaries match ADR-055 and ADR-058.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 4: Temporary Web Shell Boundary Audit

**Files:**

- Read: `shell/web/src/bridge/permissionPromptabilityClient.ts`
- Read: `shell/web/src/bridge/permissionRecoveryClient.ts`
- Read: `shell/web/src/contracts/permissionPromptability.ts`
- Read: `shell/web/src/contracts/permissionRecovery.ts`
- Read: `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- Read: `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`
- Read: `shell/web/src/host/ShellRoot.tsx`
- Read: `shell/web/package.json`

- [ ] **Step 1: Inspect bridge and contract boundaries**

Run:

```sh
rg -n "permission-promptability/system-gate|permission-recovery/system-gate|Authorization|Accept|Idempotency-Key|Content-Type|body|query|URLSearchParams|localStorage|sessionStorage|indexedDB|document.cookie|retry|replay|provider|sourceRoot|source_root|promptId|requestId" shell/web/src/bridge/permissionPromptabilityClient.ts shell/web/src/bridge/permissionRecoveryClient.ts shell/web/src/contracts/permissionPromptability.ts shell/web/src/contracts/permissionRecovery.ts
```

Expected: promptability bridge uses fixed authorized read; recovery bridge
uses fixed bodyless POST with `Authorization` and `Accept`; contracts expose
bounded response fields only; no browser storage, idempotency, retry, replay,
provider controls, source-root controls, prompt ids, or request ids.

- [ ] **Step 2: Inspect panel and interaction behavior**

Run:

```sh
rg -n "recoveryAvailable|promptable|recoverPromptableGate|recoverPermissionGate|refreshPromptability|Enable system gate|retry|replay|Idempotency-Key|Content-Type|localStorage|sessionStorage|indexedDB|document.cookie|provider|source_root|sourceRoot|promptId|requestId|invokeSystemProviderProbe" shell/web/src/host/PermissionPromptabilityPanel.tsx shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx shell/web/src/host/ShellRoot.tsx
```

Expected: panel gates recovery on authority and promptable snapshot, calls the
fixed bridge, refreshes promptability after recovery, and does not import or
invoke capability invocation retry or replay paths.

- [ ] **Step 3: Run focused Web Shell interaction test**

Run:

```sh
npm --prefix shell/web run test:interaction
```

Expected: the interaction test passes.

- [ ] **Step 4: Record Web Shell findings**

Return findings in this shape:

```text
Task 4 findings:
- no issue: temporary Web Shell promptability and recovery boundaries match ADR-056, ADR-059, and ADR-060.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 5: Architecture Guard Audit

**Files:**

- Read: `tests/test_architecture.py`

- [ ] **Step 1: Inspect guard scope**

Run:

```sh
rg -n "shell_web_source_map|include_tests|ADR_060|permission_promptability|permission_recovery|fixed_local_http_permission_recovery|web_shell_permission_promptability|web_shell_permission_recovery|generic_permission_grant|Idempotency-Key|source_root|retry|replay" tests/test_architecture.py
```

Expected: runtime Web Shell guards exclude test/spec files by default; ADR-060
opts into test sources explicitly; guards distinguish accepted fixed recovery
from forbidden generic permission management.

- [ ] **Step 2: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected: tests pass.

- [ ] **Step 3: Record guard findings**

Return findings in this shape:

```text
Task 5 findings:
- no issue: architecture guards are scoped to accepted ADR boundaries.
- issue: category, severity, file:line, observed behavior, expected boundary, recommendation.
```

Do not edit files.

### Task 6: Synthesis And Follow-Up Recommendation

**Files:**

- Read: all findings from Tasks 1 through 5.

- [ ] **Step 1: Consolidate findings**

Group findings by category:

```text
boundary drift
guard gap
over-broad guard
naming drift
duplication risk
dependency risk
no issue
```

Expected: duplicate findings are merged, and each remaining issue has a file
reference and a concrete recommendation.

- [ ] **Step 2: Decide follow-up path**

Use this decision rule:

```text
high or medium boundary drift -> propose separate cleanup ADR before code
low guard/naming/duplication issue -> propose a small follow-up implementation plan
notes only or no issue -> recommend no code changes
```

- [ ] **Step 3: Report audit result**

Return a concise audit report:

```text
Summary:
- One sentence describing whether ADR-045 through ADR-060 remain aligned.

Findings:
- [low] [naming drift] path/to/file:123 Finding sentence. Recommendation sentence.

No-issue areas:
- Reviewed boundary name and files.

Verification:
- Command name and pass/fail result.

Recommended next step:
- No code change, cleanup ADR, or cleanup implementation plan.
```

Do not edit files.

## Plan Self-Review

- Spec coverage: ADR chain, app-service boundary, HTTP boundary, Web Shell
  boundary, architecture guards, and synthesis are all covered.
- Placeholder scan: no placeholders remain.
- Scope check: the plan is read-only and does not include implementation
  tasks.
- Type consistency: command and file names match the current repository paths.
