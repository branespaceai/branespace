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
const enable = () => Array.from(document.querySelectorAll<HTMLButtonElement>('[aria-label="Windows PowerShell setup"] button'))
  .find(button => button.textContent === "Enable computer commands");
function mount(component: () => import("solid-js").JSX.Element) {
  const root = document.createElement("div"); document.body.append(root);
  const dispose = render(component, root); activeDisposers.push(dispose);
  return () => { dispose(); root.remove(); };
}

describe("reviewed Windows PowerShell setup", () => {
  useOnboardingWizardTestSetup();

  test("skips without a write and enables or disables commands with one deliberate click", async () => {
    const f = fixture();
    const renderPanel = () => mount(() => <WindowsPowerShellSetup operations={f.operations} />);
    const close = renderPanel();
    await waitFor(() => !!enable());
    expect(document.body.textContent).toContain(f.item.executable);
    close(); expect(f.post).not.toHaveBeenCalled();
    const closeAgain = renderPanel(); await waitFor(() => !!enable());
    buttonByLabel(document.body, "Keep commands off").click();
    await waitFor(() => document.body.textContent?.includes("PowerShell commands are off."));
    expect(f.post).toHaveBeenLastCalledWith(route, expect.objectContaining({ body: { choice: "disabled", expected_revision: 0, review_token: token } }));
    enable()!.click(); enable()?.click();
    await waitFor(() => document.body.textContent?.includes("Computer commands are on."));
    expect(f.post).toHaveBeenLastCalledWith(route, expect.objectContaining({ body: { choice: "powershell", expected_revision: 1, review_token: token } }));
    closeAgain(); renderPanel();
    await waitFor(() => document.body.textContent?.includes("Turn off computer commands"));
    expect(f.post).toHaveBeenCalledTimes(2);
    buttonByLabel(document.body, "Turn off computer commands").click();
    await waitFor(() => document.body.textContent?.includes("PowerShell commands are off."));
    expect(f.post).toHaveBeenCalledTimes(3);
  });

  test("resource drift and uncertain saves require a fresh read and a new explicit decision", async () => {
    const f = fixture();
    mount(() => <WindowsPowerShellSetup operations={f.operations} />); await waitFor(() => !!enable());
    f.item.state = "stale"; f.item.review_token = "sha256:" + "4".repeat(64);
    enable()!.click();
    await waitFor(() => document.body.textContent?.includes("save could not be confirmed"));
    expect(enable()).toBeUndefined(); expect(f.post).toHaveBeenCalledOnce();
    buttonByLabel(document.body, "Refresh PowerShell choice").click();
    await waitFor(() => !!enable());
    expect(document.body.textContent).toContain("has changed"); expect(f.post).toHaveBeenCalledOnce();
    f.item.state = "unavailable";
    f.get.mockResolvedValueOnce({ schema_version: 1, selection: { ...f.item,
      shell_profile_id: null, dialect_id: null, executable: null, executable_revision: null } });
    buttonByLabel(document.body, "Refresh PowerShell choice").click();
    await waitFor(() => !!enable()?.disabled);
    expect(f.post).toHaveBeenCalledOnce();
  });

  test.each(["linux", "macos", "filtered", "legacy-filtered", "ordinary"])("the reopened wizard scopes the choice to the ordinary Windows Computer (%s)", async role => {
    const f = fixture(), snapshot = onboardingSnapshot();
    const win = role === "ordinary" || role.endsWith("filtered");
    const inspect = vi.fn(async () => ({ ...snapshot, state: "configured" as const, readinessState: "ready" as const,
      windowsSetupChoice: role === "filtered",
      chatOnlyState: role.endsWith("filtered") ? "available" as const : "unavailable" as const,
      hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
      foundations: [...snapshot.foundations, { ...snapshot.foundations[0], required: true,
        pluginId: "ai.branespace.provider.computer.local_" + (win ? "windows" : role) }] }));
    mount(() => <OnboardingWizard operations={{ ...onboardingOperations({ inspectOnboarding: inspect }), windowsPowerShell: f.operations }}
      agenticHost={undefined} registryOperations={registryOperations()} relevanceAuthorizations={undefined} openRequest={1} />);
    await waitFor(() => inspect.mock.calls.length > 0 && document.body.textContent?.includes("Choose your workspace"));
    if (role === "ordinary" || role === "filtered") {
      await waitFor(() => !!enable());
      buttonByLabel(document.body, "Review setup permissions").click();
      await waitFor(() => document.body.textContent?.includes("Review permissions") && !!enable());
    } else {
      expect(enable()).toBeUndefined(); expect(f.get).not.toHaveBeenCalled();
    }
    expect(f.post).not.toHaveBeenCalled();
  });

  test.each([false, true])("fresh Standard setup waits for Apply and offers the optional shell (filtered=%s)", async filtered => {
    const f = fixture(), snapshot = onboardingSnapshot();
    let mounted = false;
    const inspect = vi.fn(async () => ({ ...snapshot, state: mounted ? "configured" as const : "needs_setup" as const,
      readinessState: mounted ? "ready" as const : "indeterminate" as const,
      chatOnlyState: filtered ? "available" as const : "unavailable" as const, windowsSetupChoice: filtered,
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
      expect(f.get).not.toHaveBeenCalled(); expect(enable()).toBeUndefined();
    }
    buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => !!enable());
    expect(apply).toHaveBeenCalledOnce(); expect(f.post).not.toHaveBeenCalled();
    enable()!.click();
    await waitFor(() => document.body.textContent?.includes("Computer commands are on."));
    expect(f.post).toHaveBeenCalledExactlyOnceWith(route, expect.objectContaining({ body: {
      choice: "powershell", review_token: token, expected_revision: 0,
    } }));
  });
});
