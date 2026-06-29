# Temporary Web Shell Interaction Verification Boundary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the ADR-060 dev-only rendered interaction verification boundary for the temporary Web Shell `PermissionPromptabilityPanel`.

**Architecture:** Keep runtime behavior unchanged. Accept the ADR, add architecture guards that confine the test harness, add a Vite-native Vitest/jsdom test script under `shell/web`, and add one direct Solid component interaction test for the fixed promptability/recovery panel. Do not add backend routes, production runtime dependencies, browser e2e tooling, final shell architecture, generic permission UI, retry/replay, prompt persistence, provider controls, storage, or plugin/kernel changes.

**Tech Stack:** Python `unittest` architecture guards, SolidJS direct `render`, TypeScript, Vitest, jsdom, existing Vite Web Shell package, `npm --prefix shell/web run test:interaction`, `npm --prefix shell/web run typecheck`, `npm --prefix shell/web run build`.

---

## Boundary Audit Summary

The pre-plan audit found these constraints:

- `shell/web/package.json` currently has only `dev`, `build`, and `typecheck` scripts. There is no Web Shell test runner.
- `shell/web/package-lock.json` exists with lockfile version 3 and must be updated by npm rather than hand-written.
- `shell/web/src/host/PermissionPromptabilityPanel.tsx` already implements the ADR-059 recovery behavior. ADR-060 should verify that rendered behavior, not change it.
- `shell/web/src/bridge/permissionPromptabilityClient.ts` and `shell/web/src/bridge/permissionRecoveryClient.ts` already own route strings, authority headers, bodyless POST behavior, and parsing. Component interaction tests must mock these bridges and must not duplicate route/header/body assertions.
- `shell/web/src/host/shellAuthority.ts` owns command authority token state. Component interaction tests may mock `getCommandAuthorityToken` but must not use shell handoff fragments, browser storage, or real local authority.
- `tests/test_architecture.py` already has Web Shell source-map helpers and ADR-059 guards. Add ADR-060 guards near those Web Shell guards and keep them string/structure focused.

## File Structure

Create:

- `docs/superpowers/plans/2026-06-29-temporary-web-shell-interaction-verification-boundary.md`
- `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`

Modify:

- `docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md`
- `docs/superpowers/specs/2026-06-29-temporary-web-shell-interaction-verification-boundary-design.md`
- `tests/test_architecture.py`
- `shell/web/package.json`
- `shell/web/package-lock.json`

Do not modify:

- `branespace/kernel/**`
- `branespace/data_layer/**`
- `branespace/app/**`
- `branespace/bootstrap/**`
- `branespace/surfaces/**`
- `plugins/**`
- `shell/web/src/bridge/*.ts`
- `shell/web/src/contracts/*.ts`
- `shell/web/src/host/PermissionPromptabilityPanel.tsx`
- `shell/web/src/host/ShellRoot.tsx`
- migrations

Stop and revise the ADR if implementation pressure appears to require production code changes, endpoint changes, bridge changes, browser storage, Playwright/browser e2e, screenshot tests, broad test framework architecture, provider controls, retry/replay behavior, prompt persistence, generic permission controls, or backend changes.

---

### Task 1: Accept ADR-060 And Add Package Harness Guards

**Files:**

- Modify: `tests/test_architecture.py`
- Modify: `docs/adr/ADR-060-temporary-web-shell-interaction-verification-boundary.md`
- Modify: `docs/superpowers/specs/2026-06-29-temporary-web-shell-interaction-verification-boundary-design.md`
- Modify: `shell/web/package.json`
- Modify: `shell/web/package-lock.json`

- [ ] **Step 1: Verify the current package harness is absent**

Run:

```sh
npm --prefix shell/web run test:interaction
```

Expected: FAIL because `test:interaction` is not defined.

- [ ] **Step 2: Add JSON support and Web Shell package constants to architecture tests**

Modify the top of `tests/test_architecture.py`:

```python
import ast
import json
import re
import tempfile
import unittest
```

Add package constants near `SHELL_WEB_SRC_ROOT`:

```python
SHELL_WEB_ROOT = PROJECT_ROOT / "shell" / "web"
SHELL_WEB_SRC_ROOT = SHELL_WEB_ROOT / "src"
SHELL_WEB_PACKAGE_JSON = SHELL_WEB_ROOT / "package.json"
ADR_060_INTERACTION_TEST = "host/PermissionPromptabilityPanel.interaction.test.tsx"
```

If `SHELL_WEB_SRC_ROOT` already exists as `PROJECT_ROOT / "shell" / "web" / "src"`, replace that exact assignment with the two-step `SHELL_WEB_ROOT` form above.

- [ ] **Step 3: Add a package JSON helper**

Add this helper near `shell_web_required_source`:

```python
def shell_web_package_json() -> Mapping[str, object]:
    return json.loads(SHELL_WEB_PACKAGE_JSON.read_text(encoding="utf-8"))
```

- [ ] **Step 4: Add the ADR-060 accepted-document guard**

Add this test near the ADR-059 accepted-document guard:

```python
def test_temporary_web_shell_interaction_verification_boundary_has_accepted_adr(
    self,
) -> None:
    adr_path = (
        PROJECT_ROOT
        / "docs"
        / "adr"
        / "ADR-060-temporary-web-shell-interaction-verification-boundary.md"
    )
    self.assertTrue(adr_path.is_file())
    source = adr_path.read_text(encoding="utf-8")
    required_snippets = (
        "# ADR-060: Temporary Web Shell Interaction Verification Boundary",
        "## Status\n\nAccepted",
        "Use Option C.",
        "PermissionPromptabilityPanel.interaction.test.tsx",
        "devDependencies.vitest",
        "devDependencies.jsdom",
        "The test harness is a verification boundary, not runtime architecture.",
        "must not create a shell test framework that leaks into production code",
    )
    normalized_source = re.sub(r"\s+", " ", source)
    for snippet in required_snippets:
        with self.subTest(snippet=snippet):
            if "\n" in snippet:
                self.assertIn(snippet, source)
            else:
                self.assertIn(re.sub(r"\s+", " ", snippet), normalized_source)
```

- [ ] **Step 5: Add package harness boundary guard in red state**

Add this test near the Web Shell ADR-059 guards:

```python
def test_web_shell_interaction_test_harness_is_dev_only_and_bounded(self) -> None:
    package_config = shell_web_package_json()
    scripts = package_config.get("scripts")
    dependencies = package_config.get("dependencies")
    dev_dependencies = package_config.get("devDependencies")
    self.assertIsInstance(scripts, dict)
    self.assertIsInstance(dependencies, dict)
    self.assertIsInstance(dev_dependencies, dict)
    assert isinstance(scripts, dict)
    assert isinstance(dependencies, dict)
    assert isinstance(dev_dependencies, dict)

    self.assertEqual(
        scripts.get("test:interaction"),
        "vitest run --environment jsdom",
    )
    self.assertEqual(set(dependencies), {"solid-js"})
    self.assertIn("vitest", dev_dependencies)
    self.assertIn("jsdom", dev_dependencies)

    forbidden_runtime_dependencies = {
        "vitest",
        "jsdom",
        "happy-dom",
        "playwright",
        "@playwright/test",
        "cypress",
        "puppeteer",
        "selenium-webdriver",
        "@testing-library/dom",
        "@testing-library/jest-dom",
        "@testing-library/solid",
        "@testing-library/user-event",
        "react",
        "react-dom",
    }
    self.assertEqual(sorted(forbidden_runtime_dependencies & set(dependencies)), [])

    forbidden_dev_dependencies = {
        "happy-dom",
        "playwright",
        "@playwright/test",
        "cypress",
        "puppeteer",
        "selenium-webdriver",
        "@testing-library/dom",
        "@testing-library/jest-dom",
        "@testing-library/solid",
        "@testing-library/user-event",
        "react",
        "react-dom",
    }
    self.assertEqual(sorted(forbidden_dev_dependencies & set(dev_dependencies)), [])
```

- [ ] **Step 6: Run the new package guard and verify red**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_interaction_test_harness_is_dev_only_and_bounded
```

Expected: FAIL because `test:interaction`, `vitest`, and `jsdom` are not present in `shell/web/package.json`.

- [ ] **Step 7: Add the dev-only test harness dependencies through npm**

Run:

```sh
npm --prefix shell/web install --save-dev vitest jsdom
```

Expected: `shell/web/package.json` and `shell/web/package-lock.json` are updated. No production dependency should be added.

- [ ] **Step 8: Add the exact interaction test script**

Modify `shell/web/package.json` scripts to include:

```json
"test:interaction": "vitest run --environment jsdom"
```

Keep the existing `dev`, `build`, and `typecheck` scripts.

- [ ] **Step 9: Run the package guard and verify green**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_interaction_test_harness_is_dev_only_and_bounded
```

Expected: PASS.

- [ ] **Step 10: Run the interaction script and verify it is wired but has no tests yet**

Run:

```sh
npm --prefix shell/web run test:interaction
```

Expected: FAIL with a Vitest "No test files found" style message. This is acceptable red state for Task 2.

- [ ] **Step 11: Commit Task 1**

Run:

```sh
git add -A
git commit -m "Add temporary Web Shell interaction harness boundary"
```

Commit only after Step 9 passes. The `test:interaction` command may still fail because the interaction test file intentionally does not exist until Task 2.

---

### Task 2: Add The Rendered Promptability Panel Interaction Test

**Files:**

- Modify: `tests/test_architecture.py`
- Create: `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`

- [ ] **Step 1: Add interaction test boundary guard in red state**

Add this test near `test_web_shell_interaction_test_harness_is_dev_only_and_bounded`:

```python
def test_web_shell_permission_promptability_interaction_test_is_fixed_scope(self) -> None:
    sources = shell_web_source_map()
    test_source = shell_web_required_source(sources, ADR_060_INTERACTION_TEST)

    required_snippets = (
        'import { render } from "solid-js/web";',
        'from "vitest"',
        'vi.mock("../bridge/permissionPromptabilityClient"',
        'vi.mock("../bridge/permissionRecoveryClient"',
        'vi.mock("./shellAuthority"',
        "<PermissionPromptabilityPanel",
        'authorityState="redeemed"',
        '"not_promptable"',
        '"promptable"',
        "queryRecoveryAction",
        "recoverPermissionGate",
        "fetchPermissionPromptability",
        "getCommandAuthorityToken",
        "toHaveBeenCalledTimes(1)",
        "toHaveBeenCalledWith({ authorityToken: COMMAND_AUTHORITY })",
        "expect(fetchPromptability).toHaveBeenCalledTimes(2)",
    )
    self.assertEqual(
        [snippet for snippet in required_snippets if snippet not in test_source],
        [],
    )

    forbidden_symbols = (
        "/api/v1/",
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "body:",
        "query:",
        "URLSearchParams",
        "prompt_id",
        "promptId",
        "request_id",
        "requestId",
        "provider_id",
        "providerId",
        "payload",
        "risk_class",
        "riskClass",
        "actor_id",
        "actorId",
        "source_root",
        "sourceRoot",
        "plugin_source_root",
        "pluginSourceRoot",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "window.location.hash",
        "branespace_handoff",
        "invokeSystemProviderProbe",
        "preflightSystemProviderProbe",
        "capabilityInvocationClient",
        "/api/v1/capability-invocations",
        "Retry",
        "Replay",
        "grantPermission",
        "revokePermission",
    )
    self.assertEqual(
        [symbol for symbol in forbidden_symbols if symbol in test_source],
        [],
    )
```

- [ ] **Step 2: Run the new interaction guard and verify red**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_interaction_test_is_fixed_scope
```

Expected: FAIL with `FileNotFoundError` for `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`.

- [ ] **Step 3: Add the direct Solid interaction test file**

Create `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`:

```tsx
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import { fetchPermissionPromptability } from "../bridge/permissionPromptabilityClient";
import { recoverPermissionGate } from "../bridge/permissionRecoveryClient";
import type { PermissionPromptabilityResponse } from "../contracts/permissionPromptability";
import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";
import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";
import { getCommandAuthorityToken } from "./shellAuthority";

vi.mock("../bridge/permissionPromptabilityClient", () => ({
  fetchPermissionPromptability: vi.fn(),
}));

vi.mock("../bridge/permissionRecoveryClient", () => ({
  recoverPermissionGate: vi.fn(),
}));

vi.mock("./shellAuthority", () => ({
  getCommandAuthorityToken: vi.fn(),
}));

const COMMAND_AUTHORITY = "test-command-authority";

const fetchPromptability = vi.mocked(fetchPermissionPromptability);
const recoverGate = vi.mocked(recoverPermissionGate);
const commandAuthority = vi.mocked(getCommandAuthorityToken);

describe("PermissionPromptabilityPanel interaction boundary", () => {
  beforeEach(() => {
    document.body.replaceChildren();
    fetchPromptability.mockReset();
    recoverGate.mockReset();
    commandAuthority.mockReset();
  });

  afterEach(() => {
    document.body.replaceChildren();
  });

  test("hides the recovery action when command authority is unavailable", async () => {
    commandAuthority.mockReturnValue(undefined);

    const { host, dispose } = renderPanel("absent");
    await waitFor(() => host.textContent?.includes("Command authority unavailable."));

    expect(queryRecoveryAction(host)).toBeUndefined();
    expect(fetchPromptability).not.toHaveBeenCalled();
    expect(recoverGate).not.toHaveBeenCalled();

    dispose();
  });

  test("hides the recovery action when the snapshot is not promptable", async () => {
    commandAuthority.mockReturnValue(COMMAND_AUTHORITY);
    fetchPromptability.mockResolvedValueOnce(promptabilitySnapshot("not_promptable"));

    const { host, dispose } = renderPanel("redeemed");
    await waitFor(() => host.textContent?.includes("not_promptable"));

    expect(queryRecoveryAction(host)).toBeUndefined();
    expect(fetchPromptability).toHaveBeenCalledTimes(1);
    expect(recoverGate).not.toHaveBeenCalled();

    dispose();
  });

  test("invokes fixed recovery once and refreshes promptability after recovery", async () => {
    commandAuthority.mockReturnValue(COMMAND_AUTHORITY);
    fetchPromptability
      .mockResolvedValueOnce(promptabilitySnapshot("promptable"))
      .mockResolvedValueOnce(promptabilitySnapshot("not_promptable"));
    recoverGate.mockResolvedValueOnce(recoveryResponse());

    const { host, dispose } = renderPanel("redeemed");
    await waitFor(() => queryRecoveryAction(host) !== undefined);

    const recoveryAction = queryRecoveryAction(host);
    expect(recoveryAction).toBeDefined();
    recoveryAction?.click();

    await waitFor(() => recoverGate.mock.calls.length === 1);
    await waitFor(() => fetchPromptability.mock.calls.length === 2);

    expect(recoverGate).toHaveBeenCalledTimes(1);
    expect(recoverGate).toHaveBeenCalledWith({ authorityToken: COMMAND_AUTHORITY });
    expect(fetchPromptability).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("not_promptable");

    dispose();
  });
});

function renderPanel(authorityState: "absent" | "redeemed" | "failed") {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => <PermissionPromptabilityPanel authorityState={authorityState} />,
    host,
  );
  return {
    host,
    dispose: () => {
      disposeSolid();
      host.remove();
    },
  };
}

function queryRecoveryAction(root: ParentNode): HTMLButtonElement | undefined {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === "Enable system gate",
  );
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 25; attempt += 1) {
    if (assertion()) {
      return;
    }
    await new Promise((resolve) => {
      setTimeout(resolve, 0);
    });
  }
  throw new Error("Timed out waiting for interaction state.");
}

function promptabilitySnapshot(
  promptability: "promptable" | "not_promptable",
): PermissionPromptabilityResponse {
  return {
    appHome: null,
    sourceSurface: "local_http",
    diagnosticSource: "local_http_capability_invocation_preflight",
    callerPluginId: "ai.branespace.system.permission_gate_probe_caller",
    capabilityName: "system.permission_gate_probe.observe",
    requestedProviderId: null,
    selectedProviderId: "system.permission_gate_probe_provider",
    selectedProviderPluginId: "ai.branespace.system.permission_gate_probe_provider",
    selectedCapabilityName: "system.permission_gate_probe.observe",
    selectedRiskClass: "high",
    preflightState: "admission_denied",
    preflightReason: "permission_required",
    admissionState: "denied",
    admissionReason: "permission_required",
    permissionAllowed: false,
    permissionReason: "missing_permission_grant",
    callerActive: true,
    callerDeclaresCapability: true,
    handlerReady: true,
    effectiveGrantState: promptability === "promptable" ? "absent" : "active",
    promptability,
    promptabilityReason:
      promptability === "promptable" ? "permission_can_be_recovered" : "already_granted",
    missingSubjectFacts: [],
    databaseError: null,
    grantReadError: null,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeFailedImportCount: 0,
    runtimeFailedEntrypointCount: 0,
    runtimeFailedProviderValidationCount: 0,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
  };
}

function recoveryResponse(): PermissionRecoveryResponse {
  return {
    recoveryState: "granted",
    recoveryReason: "permission_recovered",
    callerPluginId: "ai.branespace.system.permission_gate_probe_caller",
    capabilityName: "system.permission_gate_probe.observe",
    selectedProviderId: "system.permission_gate_probe_provider",
    selectedRiskClass: "high",
    promptability: "promptable",
    promptabilityReason: "permission_can_be_recovered",
    effectiveGrantStateBefore: "absent",
    grantStatus: "active",
    grantedBy: "local.http",
    grantedAt: "2026-06-29T00:00:00Z",
    alreadyGranted: false,
    reactivated: false,
  };
}
```

- [ ] **Step 4: Run the interaction test and verify green**

Run:

```sh
npm --prefix shell/web run test:interaction
```

Expected: PASS with three `PermissionPromptabilityPanel interaction boundary` tests.

- [ ] **Step 5: Run the focused architecture guard and verify green**

Run:

```sh
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_web_shell_permission_promptability_interaction_test_is_fixed_scope
```

Expected: PASS.

- [ ] **Step 6: Run Web Shell typecheck**

Run:

```sh
npm --prefix shell/web run typecheck
```

Expected: PASS.

- [ ] **Step 7: Commit Task 2**

Run:

```sh
git add -A
git commit -m "Add permission promptability interaction test"
```

---

### Task 3: ADR-060 Verification Pass

**Files:**

- Modify only if verification reveals a concrete issue:
  - `tests/test_architecture.py`
  - `shell/web/src/host/PermissionPromptabilityPanel.interaction.test.tsx`
  - `shell/web/package.json`
  - `shell/web/package-lock.json`

- [ ] **Step 1: Run focused verification**

Run:

```sh
npm --prefix shell/web run test:interaction
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
.venv/bin/python -m unittest tests.test_architecture
git diff --check
```

Expected: all commands pass.

- [ ] **Step 2: Fix any focused verification failures with the narrowest change**

If a command fails, change only the file directly responsible for that failure. Re-run the failing command before continuing. Do not alter runtime code unless the failure proves the existing code violates ADR-059 behavior.

- [ ] **Step 3: Run full verification before final commit or merge**

Run:

```sh
.venv/bin/python -m unittest
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
npm --prefix shell/web run typecheck
npm --prefix shell/web run build
npm --prefix shell/web run test:interaction
git diff --check
```

Expected:

- Python unittest passes.
- Ruff check passes.
- Ruff format check passes.
- Web Shell typecheck passes.
- Web Shell build passes.
- Web Shell interaction tests pass.
- `git diff --check` is clean.

- [ ] **Step 4: Commit any verification-only fixes**

If Step 2 changed files after Task 2, run:

```sh
git add -A
git commit -m "Verify temporary Web Shell interaction boundary"
```

Skip this commit if there are no changes.

---

## Self-Review Checklist

- ADR-060 status is accepted.
- The design spec says implementation is approved.
- The plan does not add production behavior.
- The package harness adds only `test:interaction`, `vitest`, and `jsdom`.
- The interaction test renders only `PermissionPromptabilityPanel`.
- The interaction test mocks promptability, recovery, and authority modules.
- The interaction test avoids route strings, headers, bodies, idempotency, storage, prompt ids, request ids, provider payloads, retry, replay, grant controls, and revoke controls.
- No Python package, kernel, data layer, app service, HTTP route, plugin source, or runtime bridge code changes are planned.
