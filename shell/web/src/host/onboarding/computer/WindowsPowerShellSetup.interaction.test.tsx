import { render } from "solid-js/web";
import { describe, expect, test, vi } from "vitest";
import { createOnboardingOperations } from "../../../bridge/onboarding/onboardingClient";
import type { TrustedRouteClient } from "../../../bridge/transport/trustedRouteClient";
import { OnboardingWizard } from "../wizard/OnboardingWizard";
import { activeDisposers, buttonByLabel, onboardingOperations, onboardingSnapshot, registryOperations,
  useOnboardingWizardTestSetup, waitFor } from "../wizard/onboarding.test.fixture";
import { WindowsPowerShellSetup } from "./WindowsPowerShellSetup";

const route = "/api/v1/onboarding/windows-powershell";
const token = "sha256:" + "1".repeat(64);
function fixture() {
  const item = {
    state: "not_selected", computer_selection_id: "sha256:" + "2".repeat(64), selection_revision: 0, review_token: token,
    shell_profile_id: "shell.windows.powershell.desktop.v1", dialect_id: "shell.powershell.desktop.v1",
    executable: "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", executable_revision: "sha256:" + "3".repeat(64),
  };
  const get = vi.fn<TrustedRouteClient["get"]>(async () => ({ schema_version: 1, selection: { ...item } }));
  const post = vi.fn<TrustedRouteClient["post"]>(async (_url, input) => {
    const body = input.body as Record<string, unknown>;
    if (item.review_token !== body.review_token || item.selection_revision !== body.expected_revision) throw new Error("review changed");
    item.state = body.choice === "powershell" ? "selected" : "disabled"; item.selection_revision++;
    return { schema_version: 1, selection: { ...item } };
  });
  const client = { get, post, put: vi.fn(), delete: vi.fn(), postBinary: vi.fn(), postWithoutBody: vi.fn() };
  return { item, get, post, operations: createOnboardingOperations(client).windowsPowerShell! };
}
const checkbox = () => document.querySelector<HTMLInputElement>('[aria-label="Windows PowerShell setup"] input[type=checkbox]')!;
function mount(component: () => import("solid-js").JSX.Element) {
  const root = document.createElement("div"); document.body.append(root);
  const dispose = render(component, root); activeDisposers.push(dispose);
  return () => { dispose(); root.remove(); };
}

describe("reviewed Windows PowerShell setup", () => {
  useOnboardingWizardTestSetup();

  test("opens unchecked, skips without a write, and saves only the current explicit choice on reopen", async () => {
    const f = fixture();
    const renderPanel = () => mount(() => <WindowsPowerShellSetup operations={f.operations} />);
    const close = renderPanel();
    await waitFor(() => !!checkbox());
    expect(checkbox().checked).toBe(false); expect(document.body.textContent).toContain(f.item.executable);
    close(); expect(f.post).not.toHaveBeenCalled();
    const closeAgain = renderPanel(); await waitFor(() => !!checkbox());
    buttonByLabel(document.body, "Save PowerShell choice").click();
    await waitFor(() => document.body.textContent?.includes("PowerShell commands are off."));
    expect(f.post).toHaveBeenLastCalledWith(route, expect.objectContaining({ body: { choice: "disabled", expected_revision: 0, review_token: token } }));
    checkbox().click(); expect(f.post).toHaveBeenCalledTimes(1);
    buttonByLabel(document.body, "Save PowerShell choice").click();
    await waitFor(() => document.body.textContent?.includes("Windows PowerShell selected."));
    expect(f.post).toHaveBeenLastCalledWith(route, expect.objectContaining({ body: { choice: "powershell", expected_revision: 1, review_token: token } }));
    closeAgain(); renderPanel();
    await waitFor(() => checkbox()?.checked === true);
    expect(f.post).toHaveBeenCalledTimes(2);
  });

  test("resource drift and uncertain saves require a fresh read and a new explicit decision", async () => {
    const f = fixture();
    mount(() => <WindowsPowerShellSetup operations={f.operations} />); await waitFor(() => !!checkbox());
    checkbox().click(); f.item.state = "stale"; f.item.review_token = "sha256:" + "4".repeat(64);
    buttonByLabel(document.body, "Save PowerShell choice").click();
    await waitFor(() => document.body.textContent?.includes("save could not be confirmed"));
    expect(checkbox()).toBeNull(); expect(f.post).toHaveBeenCalledOnce();
    buttonByLabel(document.body, "Refresh PowerShell choice").click();
    await waitFor(() => !!checkbox()); expect(checkbox().checked).toBe(false);
    expect(document.body.textContent).toContain("has changed"); expect(f.post).toHaveBeenCalledOnce();
    f.item.state = "unavailable";
    f.get.mockResolvedValueOnce({ schema_version: 1, selection: { ...f.item,
      shell_profile_id: null, dialect_id: null, executable: null, executable_revision: null } });
    buttonByLabel(document.body, "Refresh PowerShell choice").click();
    await waitFor(() => !!checkbox()?.disabled);
    expect(f.post).toHaveBeenCalledOnce(); expect(checkbox().checked).toBe(false);
  });

  test.each(["linux", "macos", "filtered", "ordinary"])("the reopened wizard scopes the choice to the ordinary Windows Computer (%s)", async role => {
    const f = fixture(), snapshot = onboardingSnapshot();
    const win = role === "ordinary" || role === "filtered";
    const inspect = vi.fn(async () => ({ ...snapshot, state: "configured" as const, readinessState: "ready" as const,
      chatOnlyState: role === "filtered" ? "available" as const : "unavailable" as const,
      hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
      foundations: [...snapshot.foundations, { ...snapshot.foundations[0], required: true,
        pluginId: "ai.branespace.provider.computer.local_" + (win ? "windows" : role) }] }));
    mount(() => <OnboardingWizard operations={{ ...onboardingOperations({ inspectOnboarding: inspect }), windowsPowerShell: f.operations }}
      agenticHost={undefined} registryOperations={registryOperations()} relevanceAuthorizations={undefined} openRequest={1} />);
    await waitFor(() => inspect.mock.calls.length > 0 && document.body.textContent?.includes("Choose your workspace"));
    if (role === "ordinary") {
      await waitFor(() => !!checkbox()); expect(checkbox().checked).toBe(false);
      buttonByLabel(document.body, "Review setup permissions").click();
      await waitFor(() => document.body.textContent?.includes("Review permissions") && !!checkbox());
    } else {
      expect(checkbox()).toBeNull(); expect(f.get).not.toHaveBeenCalled();
    }
    expect(f.post).not.toHaveBeenCalled();
  });

  test("fresh Standard setup waits for Apply to mount the Computer, then offers the optional explicit choice", async () => {
    const f = fixture(), snapshot = onboardingSnapshot();
    let mounted = false;
    const inspect = vi.fn(async () => ({ ...snapshot, state: mounted ? "configured" as const : "needs_setup" as const,
      readinessState: mounted ? "ready" as const : "indeterminate" as const,
      hasDefaultPreset: mounted, hasDefaultEmbeddingPreset: mounted,
      foundations: [...snapshot.foundations, { ...snapshot.foundations[0], required: true, activated: mounted,
        runtimeLoaded: mounted, pluginId: "ai.branespace.provider.computer.local_windows" }] }));
    const apply = vi.fn(async () => { mounted = true; return { state: "configured" as const, completedSteps: [],
      inferencePresetId: "preset", embeddingPresetId: "embedding", restartRequired: false }; });
    mount(() => <OnboardingWizard operations={{ ...onboardingOperations({ inspectOnboarding: inspect, applyOnboarding: apply }), windowsPowerShell: f.operations }}
      agenticHost={undefined} registryOperations={registryOperations()} relevanceAuthorizations={undefined} />);
    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    for (const label of ["Next: Inference", "Next: Embeddings", "Next: Review"]) {
      await waitFor(() => !buttonByLabel(document.body, label).disabled);
      buttonByLabel(document.body, label).click();
      expect(f.get).not.toHaveBeenCalled(); expect(checkbox()).toBeNull();
    }
    buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => !!checkbox());
    expect(apply).toHaveBeenCalledOnce(); expect(checkbox().checked).toBe(false); expect(f.post).not.toHaveBeenCalled();
    checkbox().click(); buttonByLabel(document.body, "Save PowerShell choice").click();
    await waitFor(() => document.body.textContent?.includes("Windows PowerShell selected."));
    expect(f.post).toHaveBeenCalledExactlyOnceWith(route, expect.objectContaining({ body: {
      choice: "powershell", review_token: token, expected_revision: 0,
    } }));
  });
});
