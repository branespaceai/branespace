import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, expect, vi } from "vitest";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import { runControlsFixture, SEQUENTIAL_PRESET_ID } from "../interactionFixtures/profiles.test.fixture";
import { selectComposerProfile, waitForToolPermissionRead, waitFor, queryButton } from "../interactionFixtures/browser.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();


  test("tool Profile Send refreshes saved defaults before capturing exact limits and ordered filters", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockImplementation(async (query) => ({ ...ACTIVE_GRANT_REVIEW,
      computerAllowance: query.computerAllowance, delegationLifetimeSeconds: query.delegationLifetimeSeconds }));
    tools.submit.mockRejectedValue(new Error("Fixture ends after inspecting submitted defaults"));
    const defaults = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runControls: defaults.source });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Use my current saved defaults.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const operators = ["fixture.second", "fixture.first", "fixture.second"];
    defaults.refresh.mockImplementationOnce(async () => defaults.publish({ computerAllowance: 8,
      delegationLifetimeSeconds: 600, responseOperators: operators })!);
    host.querySelector<HTMLButtonElement>(".agentic-run-action")!.click();
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(defaults.refresh).toHaveBeenCalledOnce();
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: CONVERSATION_TOOL_PROFILE.presetId, presetRevision: CONVERSATION_TOOL_PROFILE.revision,
      computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: operators,
      goalTextBlocks: ["Use my current saved defaults."],
    }));
    operators.push("fixture.later");
    expect(tools.submit.mock.calls[0]![0].responseOperators).toEqual(["fixture.second", "fixture.first", "fixture.second"]);
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  });

  test("tool Profile missing saved defaults block Send and offer settings recovery without fallback", async () => {
    const tools = functionToolOperations();
    const defaults = runControlsFixture();
    const openSettings = vi.fn();
    const { host } = await renderAgentic({ functionTools: tools, runControls: defaults.source, onOpenRunControls: openSettings });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitFor(() => host.textContent?.includes("Run controls are unavailable"));
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Wait for my saved settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.querySelector<HTMLButtonElement>(".agentic-run-action")!.disabled).toBe(true);
    queryButton(host, "Run controls")!.click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(tools.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("tool Profile saved defaults changing during catalog preparation fence the pending Send", async () => {
    const tools = functionToolOperations();
    const defaults = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runControls: defaults.source });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    let finish!: () => void;
    tools.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this unsent if my defaults change.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    host.querySelector<HTMLButtonElement>(".agentic-run-action")!.click();
    await waitFor(() => tools.refreshFunctionToolCatalogs.mock.calls.length === 1);
    defaults.publish({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: ["fixture.new"] });
    await waitFor(() => !goal.disabled);
    expect(host.textContent).toContain("Your message has not been sent");
    expect(goal.value).toBe("Keep this unsent if my defaults change.");
    expect(tools.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(true);
    finish();
    await Promise.resolve(); await Promise.resolve();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  });

  test.each(["failure", "cancel", "profile"] as const)("tool Profile saved-default read %s preserves the message without catalog discovery or submission", async (state) => {
    const tools = functionToolOperations();
    const defaults = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    let invalidate!: (preferred?: string) => void;
    const { host, operations } = await renderAgentic({ functionTools: tools, runControls: defaults.source,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; },
    });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this message while checking settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    let finish: (() => void) | undefined;
    if (state === "failure") defaults.refresh.mockRejectedValueOnce(new Error("Fixture settings read failed"));
    else defaults.refresh.mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve(defaults.source.getSnapshot()!); }));
    host.querySelector<HTMLButtonElement>(".agentic-run-action")!.click();
    expect(goal.disabled).toBe(true);
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await waitFor(() => defaults.refresh.mock.calls.length > 0);
    expect(defaults.refresh).toHaveBeenCalledOnce();
    if (state === "cancel") {
      const cancel = queryButton(host, "Cancel controls check")!;
      expect(cancel.closest(".agentic-composer-footer__end")).not.toBeNull();
      expect(cancel.querySelector(".br-icon")).not.toBeNull();
      expect(host.querySelector<HTMLButtonElement>(".agentic-run-action")?.hidden).toBe(true);
      cancel.click();
    }
    if (state === "profile") {
      invalidate(SEQUENTIAL_PRESET_ID);
    }
    await waitFor(() => !goal.disabled);
    expect(host.textContent).toContain("Your message has not been sent");
    expect(goal.value).toBe("Preserve this message while checking settings.");
    if (state !== "failure") expect(defaults.refresh.mock.calls[0]![0]?.signal?.aborted).toBe(true);
    finish?.();
    await Promise.resolve(); await Promise.resolve();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("Checking delivery");
  });

  test("ordinary Profile settings read failure offers direct settings recovery without submitting", async () => {
    const defaults = runControlsFixture({ computerAllowance: 8, delegationLifetimeSeconds: 600,
      responseOperators: null });
    defaults.refresh.mockRejectedValueOnce(new Error("Fixture settings unavailable"));
    const openSettings = vi.fn();
    const { host, operations } = await renderAgentic({ runControls: defaults.source, onOpenRunControls: openSettings });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this message until I review settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => !send.disabled);
    send.click();
    await waitFor(() => queryButton(host, "Open Run controls") !== undefined);
    queryButton(host, "Open Run controls")!.click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(goal.value).toBe("Keep this message until I review settings.");
    expect(host.textContent).toContain("Run controls could not be checked");
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("Checking delivery");
  });


  test.each([{ providers: [] as string[] }, { providers: ["fixture.second", "fixture.first", "fixture.second"] }])("ordinary Profile captures selected filters without a function-tool Profile", async ({ providers }) => {
    const defaults = runControlsFixture({ computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: providers });
    const { host, operations } = await renderAgentic({ runControls: defaults.source });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Filter an ordinary response."; goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => !send.disabled); send.click();
    await waitFor(() => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(expect.objectContaining({ runControls: {
      computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: [...providers],
    } }));
    providers.push("fixture.later");
    expect(vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]![0].runControls!.responseOperators).not.toContain("fixture.later");
  });

  test("tool Profile settings check times out without waiting for an abort-ignoring settings source", async () => {
    const tools = functionToolOperations();
    const defaults = runControlsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runControls: defaults.source });
    selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this message through settings timeout.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    let finish!: () => void;
    defaults.refresh.mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve(defaults.source.getSnapshot()!); }));
    vi.useFakeTimers();
    host.querySelector<HTMLButtonElement>(".agentic-run-action")!.click();
    await vi.advanceTimersByTimeAsync(14_999);
    expect(goal.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(1);
    expect(goal.disabled).toBe(false);
    expect(defaults.refresh.mock.calls[0]![0]?.signal?.aborted).toBe(true);
    expect(host.textContent).toContain("Your message has not been sent");
    expect(goal.value).toBe("Keep this message through settings timeout.");
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });
});
