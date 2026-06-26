# Permission Prompt Recovery Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add ADR-053 and guard that permission prompt/recovery remains a bounded design vocabulary with no new mutation, persistence, HTTP, Web Shell, provider-routing, or runtime prompt behavior.

**Architecture:** Implement ADR-053 as an accepted architecture boundary plus regression guards. The only source changes should be documentation and tests: no kernel prompt primitive, no data-layer prompt tables, no app-service prompt query, no HTTP prompt endpoint, and no Web Shell prompt/recovery controls. Preserve existing CLI denied trace behavior and local HTTP denied-before-admission non-mutation.

**Tech Stack:** Markdown ADR, Python `unittest` architecture guards, existing local HTTP capability invocation tests, SQLite event inspection helpers, `ruff`, Web Shell typecheck/build for merge verification.

---

## File Structure

- Create `docs/adr/ADR-053-permission-prompt-recovery-boundary.md`
  - Accepted ADR derived from the approved design spec.
  - Defines promptability, prompt lifecycle vocabulary, recovery semantics, audit expectations, and exclusions.
- Modify `tests/test_architecture.py`
  - Add an ADR presence/content guard so ADR-053 remains recorded.
  - Add guards that HTTP routes do not expose prompt/recovery endpoints or mutation.
  - Add guards that the Web Shell does not expose prompt/recovery controls, storage, replay, or mutation.
- Modify `tests/test_local_http_capability_invocations.py`
  - Strengthen existing denied high-risk local HTTP tests to assert that no permission prompt/recovery event appears during non-admitted requests.

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/app/services/**`
- `branespace/app/server/**`
- `branespace/surfaces/http/**`
- `shell/web/src/**`
- `plugins/**`

ADR-053 is a boundary-setting step. If implementation work seems to require runtime promptability code, stop and narrow the plan before coding.

---

### Task 1: Add Failing ADR-053 Boundary Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add the accepted ADR content guard**

In `tests/test_architecture.py`, inside `ArchitectureBoundaryTests`, immediately after `test_http_routes_do_not_expose_permission_grant_lifecycle_mutation`, add:

```python
    def test_permission_prompt_recovery_boundary_has_accepted_adr(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-053-permission-prompt-recovery-boundary.md"
        )

        self.assertTrue(adr_path.exists(), f"{adr_path} must exist")
        source = adr_path.read_text(encoding="utf-8")
        required_snippets = (
            "# ADR-053: Permission Prompt And Recovery Boundary",
            "## Status\n\nAccepted",
            "Promptability is not authority.",
            "`not_promptable`",
            "`promptable`",
            "`presented`",
            "`resolved`",
            "`dismissed`",
            "`expired`",
            "Any HTTP grant or revoke mutation",
            "remains forbidden without a separate ADR.",
            "Web Shell grant/revoke/prompt/approve/recovery controls remain out of scope.",
            "local HTTP denial before admission must remain non-mutating and non-tracing",
            "trusted CLI denial may remain traceable according to ADR-035",
        )

        for snippet in required_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, source)
```

- [ ] **Step 2: Add the HTTP no-prompt-surface guard**

In the same class, immediately after the ADR content guard, add:

```python
    def test_http_routes_do_not_expose_permission_prompt_or_recovery_surface(
        self,
    ) -> None:
        route_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")))
        forbidden_symbols = (
            "/permission-prompt",
            "/permission-prompts",
            "/permission-recovery",
            "permission_prompt",
            "permission_prompts",
            "permissionPrompt",
            "permissionPrompts",
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "promptable",
            "promptability",
            "append_prompt",
            "kernel.permission_prompt",
            "kernel.permission.prompt",
            "kernel.permission.recovery",
        )
        offenders = []

        for route_path in route_paths:
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])
```

- [ ] **Step 3: Add the Web Shell no-prompt-control guard**

In `ArchitectureBoundaryTests`, near the existing Web Shell permission audit and decision guard tests, add:

```python
    def test_web_shell_does_not_expose_permission_prompt_or_recovery_controls(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "promptable",
            "promptability",
            "Prompt permission",
            "Permission prompt",
            "Recover permission",
            "Approve permission",
            "Approval prompt",
            "/api/v1/permission-prompt",
            "/api/v1/permission-prompts",
            "/api/v1/permission-recovery",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in forbidden_symbols
            if symbol in source
        )

        self.assertEqual(offenders, ())
```

- [ ] **Step 4: Run the new architecture guards and confirm the intended red state**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_prompt_recovery_boundary_has_accepted_adr \
  tests.test_architecture.ArchitectureBoundaryTests.test_http_routes_do_not_expose_permission_prompt_or_recovery_surface \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls
```

Expected result:

```text
FAILED (failures=1)
```

The failure must be only `test_permission_prompt_recovery_boundary_has_accepted_adr`, because the ADR file does not exist yet. The HTTP and Web Shell no-surface guards should pass against the current baseline.

Do not commit after this task. The red test must be fixed by Task 2 before committing.

---

### Task 2: Add ADR-053

**Files:**
- Create: `docs/adr/ADR-053-permission-prompt-recovery-boundary.md`
- Reference: `docs/superpowers/specs/2026-06-26-permission-prompt-recovery-boundary-design.md`
- Reference: `docs/adr/ADR-045-first-permission-gated-capability-dogfood-boundary.md`
- Reference: `docs/adr/ADR-046-permission-grant-lifecycle-boundary.md`
- Reference: `docs/adr/ADR-050-capability-permission-decision-http-read-boundary.md`
- Reference: `docs/adr/ADR-051-permission-decision-web-shell-read-boundary.md`
- Reference: `docs/adr/ADR-052-capability-preflight-web-shell-diagnostics-boundary.md`

- [ ] **Step 1: Write the ADR file**

Create `docs/adr/ADR-053-permission-prompt-recovery-boundary.md` with this content:

````markdown
# ADR-053: Permission Prompt And Recovery Boundary

Date: 2026-06-27

## Status

Accepted

## Context

ADR-045 introduced the first first-party high-risk permission-gated dogfood
path. A caller plugin can request a provider capability, admission can select a
high-risk provider, and the permission broker can deny before a durable grant
exists.

ADR-046 added durable grant revocation semantics. ADR-047 through ADR-049 made
permission grant audit history inspectable through trusted local reads and the
Web Shell. ADR-050 and ADR-051 made the current permission decision visible
through local HTTP and the Web Shell. ADR-052 made route-aware local HTTP
preflight diagnostics visible in the fixed Web Shell capability probe.

The system can now deny, explain, grant, revoke, audit, and inspect the first
permission-gated path through narrow local-first boundaries. It still does not
have a permission prompt or recovery model. That absence is intentional:
browser permission mutation requires separate user-intent, authority,
confusion-resistance, audit, and trust-presentation designs.

The next small step is to define what a permission prompt means and when a
denied permission-gated request is safe to present as recoverable. This
boundary prepares the system for future UI or CLI recovery flows without
adding grant/revoke controls, HTTP mutation, replay, storage, or provider
routing expansion now.

## Options Considered

### Option A: Keep Diagnostics Without A Prompt Model

Continue with grant audit, permission decision, and preflight diagnostics only.
Denied requests remain visible as diagnostics but not as promptable recovery
subjects.

This preserves the smallest surface, but it leaves the next permission UX step
underspecified. Once the browser can show denial metadata, implementation
pressure will naturally move toward buttons, recovery hints, and prompts. Those
need explicit boundaries before they appear.

### Option B: Define Prompt And Recovery Semantics Without Mutation

Define promptability, prompt states, required facts, forbidden data, and
recovery semantics now. Do not add mutation paths, UI controls, persistence, or
replay.

This is the chosen option. It gives future ADRs a vocabulary for prompt UX and
recovery without increasing authority today. It keeps the project in the
local-first substrate phase and preserves the current sequence of small,
auditable boundaries.

### Option C: Add CLI Prompt Or Recovery Commands Now

Add CLI commands that list promptable denied requests and jump to grant or
revoke flows.

This is premature. The system has not yet defined what promptable means, which
facts are safe to retain, whether prompts are durable, or how a prompt resolves
against grant lifecycle state changes.

### Option D: Add Web Shell Prompt And Grant/Revoke UX Now

Add browser controls that explain a denial and let the user approve, grant, or
revoke directly.

This is rejected. Browser permission mutation needs a separate design for local
authority, user intent, CSRF and confusion resistance, audit, recovery, trust
presentation, and failure handling. Prompt visibility must not quietly become
permission management.

### Option E: Persist A Prompt Record For Every Denial

Automatically append durable prompt records whenever a CLI, HTTP, or Web Shell
read observes a denied permission-gated request.

This is rejected for now. Durable prompt records raise retention, spam,
deduplication, expiration, privacy, and event-ledger questions. Those questions
belong in a separate persistence design if direct read projections become
insufficient.

## Decision

Use Option B.

ADR-053 defines a permission prompt boundary without adding a permission
mutation path. A prompt is a bounded, local explanation that a permission-gated
request cannot proceed and that the request is recoverable only through a
separate explicit authority path.

The prompt model is derived from existing permission and preflight facts. It
does not create a second permission system. Grant and revoke events remain the
durable source of truth for effective permission. Admission and preflight
continue to decide whether a request can proceed. Promptability is a diagnostic
classification over those facts.

## Prompt Subject

A prompt subject is the smallest tuple that can explain the permission problem
without replaying or exposing the original request.

Required prompt subject facts:

- source surface, such as trusted CLI, local HTTP, or Web Shell diagnostic;
- caller plugin id;
- requested capability name;
- selected provider id when route-aware preflight selected one;
- selected provider plugin id when route-aware preflight selected one;
- selected capability name when it differs from the requested capability;
- selected risk class;
- denial or not-ready reason;
- current effective grant state for the caller/capability/provider tuple;
- whether the caller is active;
- whether the caller declares the required capability; and
- diagnostic source, such as permission decision inspection, admission
  inspection, or invocation preflight.

If a fact is unavailable, the prompt model must represent that absence with a
bounded state such as `unknown` or `not_available`. It must not fill gaps with
request-controlled text or raw diagnostic payloads.

## Promptability Criteria

A denied permission-gated request is `promptable` only when all of the
following are true:

1. The caller plugin id is known and comes from activated runtime or configured
   first-party subject metadata.
2. The capability name is known and comes from a registered or declared
   capability contract.
3. The selected provider and selected risk class are known when route-aware
   admission or preflight is the diagnostic source.
4. The denial reason is one of the bounded permission, admission, or preflight
   reasons already produced by the system.
5. The effective grant state can be read or safely classified as unavailable.
6. The source surface is known.
7. The prompt can be explained without including raw request payloads, secrets,
   request headers, idempotency keys, source paths, provider payloads, or event
   JSON.
8. Presenting the prompt would not imply that the current surface has grant or
   revoke authority.

A request is `not_promptable` when any required subject fact is unknown in a way
that changes security meaning. Examples include malformed requests, unknown
callers, unknown capabilities, unresolved provider ambiguity, request-selected
source roots, request-selected provider ids outside an accepted route boundary,
runtime failures that prevent trustworthy caller/provider classification, or
diagnostics that would require exposing raw payload data to explain the denial.

Promptability must be conservative. If the system cannot explain the denial
with bounded facts, it should remain diagnostic-only rather than creating a
prompt.

## Prompt Lifecycle Vocabulary

The prompt lifecycle is conceptual in this ADR. It is not a database schema,
event type, worker contract, or browser storage model.

States:

- `not_promptable`: the system cannot safely present a recovery prompt for this
  denial.
- `promptable`: the system has enough bounded facts to present a recovery
  prompt, but no prompt has been shown by a designed surface.
- `presented`: a future approved surface has shown the prompt to the local
  user. Presentation should become auditable if prompts become durable.
- `resolved`: a future approved authority path changed the underlying
  permission condition or otherwise made the prompt no longer pending.
- `dismissed`: the local user explicitly declined or closed the prompt without
  permission mutation.
- `expired`: the prompt facts no longer match current runtime, route, provider,
  grant, caller, or capability state.

State transitions must not grant or revoke permission by themselves. Grant and
revoke remain separate durable grant lifecycle operations.

## Recovery Semantics

Promptability is not authority.

A prompt may explain that a denied request could be recovered by granting a
specific caller access to a specific high-risk capability/provider tuple. It
must not:

- grant permission;
- revoke permission;
- approve a request;
- retry or replay the denied request;
- reserve idempotency;
- create a request envelope;
- append an invocation trace;
- append a permission grant event;
- append a permission revoke event;
- append a prompt event unless a separate ADR defines durable prompts;
- activate plugins;
- load provider handlers outside existing diagnostic paths; or
- mutate settings, secrets, jobs, runs, moves, branes, relations, or plugin
  lifecycle state.

Future recovery flows must route permission mutation through the grant lifecycle
boundary from ADR-046 or a separate accepted authority boundary. If a grant is
created after a prompt, the user must still initiate any denied command again
through the normal invocation path. ADR-053 does not introduce automatic replay.

## Audit Expectations

The event ledger remains the source of truth for permission mutation:

- grant creates a durable grant event;
- revoke creates a durable revoke event; and
- effective permission is derived from the grant lifecycle.

Promptability calculation can remain a read-only projection over current
diagnostics. It does not need to append events in this boundary.

If a separate ADR persists prompt presentation or resolution, those records
should be auditable and should reference bounded prompt subject facts rather
than raw request payloads. Durable prompt records must be deduplicated and must
not replace grant or revoke events.

This design preserves existing denial behavior:

- trusted CLI denial may remain traceable according to ADR-035;
- local HTTP denial before admission must remain non-mutating and non-tracing;
- local HTTP denial must not reserve idempotency or create request envelopes;
  and
- Web Shell read diagnostics must not append events.

## Security And Privacy Exclusions

Permission prompts must never include:

- raw request payloads;
- raw provider request or response payloads;
- raw event JSON;
- raw permission grant rows;
- request headers;
- authorization tokens;
- command authority tokens;
- shell handoff codes;
- idempotency keys;
- secret values or secret references beyond bounded identifiers accepted by a
  separate design;
- source roots or plugin source roots;
- runtime module names;
- handler function names;
- local file paths;
- tracebacks;
- stack traces;
- process environment values;
- plugin source contents; or
- database connection details.

Displayed strings must come from bounded enums or server-produced diagnostic
fields already allowed by accepted read boundaries. Prompt text must not echo
user-controlled payload values.

## Surface Boundaries

Trusted CLI may gain promptability inspection or recovery commands after a
separate design. The CLI remains the only current grant/revoke mutation
authority.

Local HTTP may expose read-only promptability inspection after a separate
design, but ADR-053 does not add an endpoint. Any HTTP grant or revoke mutation
remains forbidden without a separate ADR.

The Web Shell may display promptability as read-only diagnostics after a
separate design, but it must not add grant, revoke, approve, prompt, recovery,
replay, provider selector, caller selector, capability selector, source-root,
payload editor, or browser storage controls in this boundary.

## Architecture Guards

Architecture tests must continue the recent Web Shell permission boundary
pattern:

1. Web Shell source must not contain grant, revoke, approve, prompt, or recovery
   controls.
2. Web Shell source must not call HTTP permission grant or revoke mutation
   routes.
3. Web Shell source must not introduce provider selectors, caller/capability
   inputs, source-root controls, payload editors, command history, replay, or
   browser storage for permission prompts.
4. Local HTTP denied capability invocation must remain non-mutating before
   admission: no idempotency reservation, request envelope, provider invocation,
   trace append, prompt event, or other event append.
5. Trusted CLI denied invocation behavior must preserve ADR-035 traceability.
6. No Python source may import from top-level `plugins/` or treat the source
   catalog as a package.

## Consequences

The project gains a vocabulary for permission prompts before any prompt UI or
mutation path exists.

Future grant/revoke UX has a bounded recovery model to build on.

The current Web Shell read-only boundary remains intact.

Promptability stays diagnostic and conservative.

Existing grant lifecycle audit remains the durable source of truth for
permission changes.

Tradeoffs:

- The design adds another conceptual state model before there is a visible
  prompt surface.
- A separate implementation must decide whether prompt presentation is
  ephemeral, projected, or durable.
- Recovery remains manual until a separate authority design adds explicit
  commands or UI.

## Acceptance Criteria

1. ADR-053 defines permission prompt semantics without adding grant/revoke
   mutation.
2. Promptability is conservative and based on bounded permission, admission, or
   preflight facts.
3. Prompt lifecycle states are named and explicitly non-authoritative.
4. Recovery requires a separate explicit grant/revoke authority path.
5. Prompt facts exclude raw payloads, secrets, headers, idempotency keys,
   source roots, provider payloads, event JSON, tracebacks, and plugin internals.
6. Existing trusted CLI denied trace behavior remains preserved.
7. Existing local HTTP denied-before-admission behavior remains non-mutating and
   non-tracing.
8. Web Shell grant/revoke/prompt/approve/recovery controls remain out of scope.
9. No provider routing, frontend permission UX, database migration, background
   worker, sandboxing, marketplace, cloud sync, or settings/secrets behavior is
   added.

## Follow-Up Work

Likely follow-up ADRs:

- a small promptability read projection if direct permission/preflight
  diagnostics become insufficient;
- CLI-only prompt recovery commands after promptability is implemented;
- Web Shell read-only prompt display after a dedicated presentation design;
- Web Shell grant/revoke UX only after dedicated authority, user-intent,
  confusion-resistance, audit, and trust-presentation designs;
- durable prompt presentation/resolution events only after retention,
  deduplication, expiration, and privacy are designed; and
- generic permission inspector UX only after fixed dogfood paths have proven the
  model.
````

- [ ] **Step 2: Run the ADR-053 architecture guard selectors**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_permission_prompt_recovery_boundary_has_accepted_adr \
  tests.test_architecture.ArchitectureBoundaryTests.test_http_routes_do_not_expose_permission_prompt_or_recovery_surface \
  tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_does_not_expose_permission_prompt_or_recovery_controls
```

Expected result:

```text
OK
```

- [ ] **Step 3: Commit the ADR and architecture guards**

Run:

```sh
git add docs/adr/ADR-053-permission-prompt-recovery-boundary.md tests/test_architecture.py
git commit -m "Add permission prompt recovery boundary ADR"
```

---

### Task 3: Guard Local HTTP Denial Against Prompt Events

**Files:**
- Modify: `tests/test_local_http_capability_invocations.py`

- [ ] **Step 1: Add a helper for forbidden prompt/recovery event types**

In `tests/test_local_http_capability_invocations.py`, immediately after `fixed_clock`, add:

```python
def assert_no_permission_prompt_events(
    test_case: unittest.TestCase,
    event_type_values: tuple[str, ...],
) -> None:
    prompt_events = tuple(
        event_type
        for event_type in event_type_values
        if (
            "permission_prompt" in event_type
            or "permission.prompt" in event_type
            or "permission.recovery" in event_type
        )
    )
    test_case.assertEqual(prompt_events, ())
```

- [ ] **Step 2: Strengthen the before-grant denied local HTTP test**

In `test_permission_gate_denies_before_grant_without_idempotency_or_trace`, replace:

```python
            self.assertEqual(event_types(app_home), before_event_types)
```

with:

```python
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)
```

- [ ] **Step 3: Strengthen the after-revoke denied local HTTP test**

In `test_permission_gate_after_revoke_denies_without_idempotency_or_trace`, replace:

```python
            self.assertEqual(event_types(app_home), before_event_types)
```

with:

```python
            after_event_types = event_types(app_home)
            self.assertEqual(after_event_types, before_event_types)
            assert_no_permission_prompt_events(self, after_event_types)
```

- [ ] **Step 4: Run the focused local HTTP denial tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_local_http_capability_invocations.LocalHttpCapabilityInvocationTests.test_permission_gate_denies_before_grant_without_idempotency_or_trace \
  tests.test_local_http_capability_invocations.LocalHttpCapabilityInvocationTests.test_permission_gate_after_revoke_denies_without_idempotency_or_trace
```

Expected result:

```text
OK
```

- [ ] **Step 5: Commit the local HTTP prompt-event guard**

Run:

```sh
git add tests/test_local_http_capability_invocations.py
git commit -m "Guard permission prompt recovery non-mutation"
```

---

### Task 4: Focused ADR-053 Verification

**Files:**
- Verify only; no file edits.

- [ ] **Step 1: Run architecture tests**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture
```

Expected result:

```text
OK
```

- [ ] **Step 2: Run focused permission/capability tests**

Run:

```sh
.venv/bin/python -m unittest \
  tests.test_local_http_capability_invocations \
  tests.test_http_capability_invocation_preflights \
  tests.test_cli
```

Expected result:

```text
OK
```

- [ ] **Step 3: Run formatting and whitespace checks**

Run:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected result:

```text
All checks passed!
```

for `ruff check`, an unchanged-files success for `ruff format --check`, and no output from `git diff --check`.

- [ ] **Step 4: Confirm branch status**

Run:

```sh
git status --short --branch
git log --oneline -5
```

Expected result:

```text
## codex/adr-053-permission-prompt-recovery-boundary
```

with no uncommitted files, and the top commits should include:

```text
Guard permission prompt recovery non-mutation
Add permission prompt recovery boundary ADR
Add permission prompt recovery boundary design
```

---

### Task 5: Merge-Readiness Verification

**Files:**
- Verify only; no file edits.

- [ ] **Step 1: Run the full backend test suite**

Run:

```sh
.venv/bin/python -m unittest
```

Expected result:

```text
OK
```

The existing `httpx2/_models.py:397` deprecation warning may appear during HTTP tests. It is acceptable if the tests still pass.

- [ ] **Step 2: Run backend lint and format checks**

Run:

```sh
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
```

Expected result:

```text
All checks passed!
```

for `ruff check`, and an unchanged-files success for `ruff format --check`.

- [ ] **Step 3: Run Web Shell static checks**

Run:

```sh
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
```

Expected result:

```text
typecheck passes
build passes
```

- [ ] **Step 4: Run final git checks**

Run:

```sh
git diff --check
git status --short --branch
```

Expected result:

```text
## codex/adr-053-permission-prompt-recovery-boundary
```

with no uncommitted files and no output from `git diff --check`.

---

## Implementation Notes

- Do not add `PermissionPrompt`, `permission_prompt`, `promptability`, or prompt lifecycle classes to Python source in this ADR.
- Do not add `permission-prompts` HTTP routes.
- Do not add Web Shell prompt panels, buttons, banners, recovery hints, or storage.
- Do not add database migrations.
- Do not add event types for prompt presentation or resolution.
- Do not add CLI prompt commands.
- Preserve the existing local HTTP denial behavior: denied high-risk capability invocation before a grant or after revoke must not reserve idempotency, create request envelopes, invoke providers, append traces, append prompt events, or append any other event.
- Preserve trusted CLI denied trace behavior from ADR-035.
- Keep all plugin source discovery inert and data-only.
