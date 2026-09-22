import { DialogWindow } from "@brane-uikit";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../../../test-support/functionToolGrants";
import { CHOICES, OPTIONS, PRESET_ID, REVISION, TOOL_OPTIONS, fixtureProfile } from "../../../../../test-support/functionTools";
import { FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations } from "../../../../contracts/functionTools/functionToolGrants";
import type { FunctionToolProfile, FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import { FunctionToolProfileDetailsNavigation } from "./FunctionToolProfileDetailsNavigation";

const REQUEST: FunctionToolProfileDetailsNavigationRequest = {
  id: 1,
  target: { presetId: PRESET_ID, expectedRevision: REVISION, computerAllowance: 3, delegationLifetimeSeconds: 420 },
};
const disposers: (() => void)[] = [];
afterEach(() => {
  disposers.splice(0).forEach((dispose) => dispose());
  document.body.replaceChildren();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function fixture(options: {
  readonly request?: FunctionToolProfileDetailsNavigationRequest | null;
  readonly inspection?: Promise<FunctionToolProfile>;
  readonly operationsAvailable?: boolean;
  readonly modalParent?: boolean;
} = {}) {
  const operations = {
    inspectFunctionToolProfile: vi.fn<FunctionToolProfileOperations["inspectFunctionToolProfile"]>()
      .mockImplementation(() => options.inspection ?? Promise.resolve(GRANT_PROFILE)),
    listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: [], limit: 50, returnedCount: 0, nextAfterPresetId: null }),
    listFunctionToolLeafDependents: vi.fn(),
    createFunctionToolProfile: vi.fn(),
    replaceFunctionToolProfile: vi.fn(),
    deleteFunctionToolProfile: vi.fn(),
    listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
    listFunctionToolOptions: vi.fn().mockImplementation(async (query) => ({
      ...OPTIONS, presetId: query.presetId, presetRevision: query.presetRevision,
      options: [TOOL_OPTIONS[0]],
    })),
  } satisfies FunctionToolProfileOperations;
  const grants = {
    refreshFunctionToolCatalogs: vi.fn().mockResolvedValue(undefined),
    inspectFunctionToolGrants: vi.fn().mockResolvedValue({
      ...GRANT_REVIEW,
      computerAllowance: REQUEST.target.computerAllowance,
      delegationLifetimeSeconds: REQUEST.target.delegationLifetimeSeconds,
    }),
    authorizeFunctionToolGrants: vi.fn(),
    revokeFunctionToolGrant: vi.fn(),
    listRememberedToolConsents: vi.fn().mockResolvedValue({ approvals: [], nextCursor: null }),
    revokeRememberedToolConsent: vi.fn(),
  } satisfies FunctionToolGrantOperations;
  const [request, setRequest] = createSignal<FunctionToolProfileDetailsNavigationRequest | undefined>(
    options.request === null ? undefined : options.request ?? REQUEST,
  );
  const [currentOperations, setOperations] = createSignal<FunctionToolProfileOperations | undefined>(
    options.operationsAvailable === false ? undefined : operations,
  );
  const onClose = vi.fn(() => setRequest(undefined));
  const onSaved = vi.fn();
  const onInspectSaved = vi.fn();
  const savedDefaults = { revision: 1, policyRevision: 1, selectionRevision: 1, controls: {
    computerAllowance: 3, delegationLifetimeSeconds: 420, responseOperators: null,
  } };
  const runControls = {
    getSnapshot: () => savedDefaults,
    refresh: vi.fn().mockResolvedValue(savedDefaults),
    subscribe: () => ({ dispose() {} }),
  } satisfies RunRequestControlsSource;
  const openSettings = vi.fn();
  const parentEscape = vi.fn();
  const mount = document.createElement("div");
  document.body.append(mount);
  const content = () => (
    <FunctionToolProfileDetailsNavigation request={request()} operations={currentOperations()}
      grants={grants} defaultPresetId={PRESET_ID} onClose={onClose}
      onSaved={onSaved} onInspectSaved={onInspectSaved}
      runControls={runControls} onOpenRunControls={openSettings} />
  );
  disposers.push(render(() => options.modalParent ? (
    <DialogWindow title="Settings fixture" onClose={parentEscape}>{content()}</DialogWindow>
  ) : content(), mount));
  return { host: document.body, mount, operations, grants, onClose, onSaved, onInspectSaved, parentEscape, setRequest, setOperations, runControls, openSettings };
}

function button(host: HTMLElement, name: string) {
  const result = [...host.querySelectorAll<HTMLButtonElement>("button")].find(
    (item) => (item.getAttribute("aria-label") ?? item.textContent?.trim()) === name,
  );
  if (!result) throw new Error(`Button missing: ${name}`);
  return result;
}

function expectNavigationOnly({ operations, grants }: ReturnType<typeof fixture>) {
  for (const [name, operation] of Object.entries(operations)) {
    if (name !== "inspectFunctionToolProfile") expect(operation, name).not.toHaveBeenCalled();
  }
  for (const [name, operation] of Object.entries(grants)) {
    expect(operation, name).not.toHaveBeenCalled();
  }
}

const flush = async () => {
  for (let index = 0; index < 6; index += 1) await Promise.resolve();
};

describe("conversation navigation to exact tool profile details", () => {
  test("opens exact profile details with configured limits above the former hard ceilings", async () => {
    const current = fixture({ request: { ...REQUEST, target: {
      ...REQUEST.target, computerAllowance: 42, delegationLifetimeSeconds: 7200,
    } } });
    await vi.waitFor(() => expect(current.host.textContent).toContain("Selected tools · 1"));
    expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledExactlyOnceWith({ presetId: PRESET_ID, signal: expect.any(AbortSignal) });
    expectNavigationOnly(current);
  });
  test("tools recovery opens the exact profile at Tools and preserves its draft without saving", async () => {
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } } });
    await vi.waitFor(() => expect(current.host.querySelector(".function-tool-editor")).not.toBeNull());
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    const activeStep = current.host.querySelector('.profile-wizard__progress');
    expect(activeStep?.textContent).toContain("Tools & connections");
    expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledExactlyOnceWith({ presetId: PRESET_ID, signal: expect.any(AbortSignal) });
    expect(current.operations.listFunctionToolOptions).toHaveBeenCalledWith(expect.objectContaining({ presetId: PRESET_ID, presetRevision: REVISION }));
    expect(current.host.querySelector<HTMLInputElement>('input[aria-label="Profile name"]')?.value).toBe(GRANT_PROFILE.displayName);
    expect(current.host.textContent).toContain("Remote lookup");
    expect(current.host.textContent).toContain("Not checked yet");
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.operations.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(current.grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    button(current.host, "Cancel").click();
    button(document.body, "Close setup").click();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.onSaved).not.toHaveBeenCalled();
  });

  test("tools recovery rejects revision drift before mounting the editor", async () => {
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } },
      inspection: Promise.resolve({ ...GRANT_PROFILE, revision: `rev_${"f".repeat(32)}` }) });
    await vi.waitFor(() => expect(current.host.textContent).toContain("changed since it was selected"));
    expect(current.host.querySelector(".function-tool-editor")).toBeNull();
    expectNavigationOnly(current);
  });

  test("a Details recovery action rereads the same exact profile before opening Tools", async () => {
    const current = fixture();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Selected tools · 1"));
    current.grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    button(current.host, "Review current permissions").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Tools changed."));
    button(current.host, "Review profile tools").click();
    await vi.waitFor(() => expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections"));
    expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledTimes(2);
    expect(current.operations.inspectFunctionToolProfile.mock.calls.every(([request]) => request.presetId === PRESET_ID)).toBe(true);
    expect(current.operations.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("an explicit recovery save returns the same updated profile through the existing callback", async () => {
    const profile = fixtureProfile({ functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Finish").click();
    await vi.waitFor(() => expect(current.onSaved).toHaveBeenCalledExactlyOnceWith(saved));
    expect(current.operations.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: profile.presetId, expectedRevision: profile.revision, bindingIds: [TOOL_OPTIONS[0]!.bindingId] }));
    expect(current.operations.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(current.grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
  });

  test("a changed definition keeps three selections and leaves only that tool for explicit review", async () => {
    const tools = ["3", "4", "5"].map((digit, index) => ({ ...TOOL_OPTIONS[0]!,
      bindingId: `${digit.repeat(8)}-${digit.repeat(4)}-4${digit.repeat(3)}-8${digit.repeat(3)}-${digit.repeat(12)}`,
      selectionKey: `sha256:${digit.repeat(64)}`, publicName: `Tool ${index + 1}`,
    }));
    const profile = fixtureProfile({ functionToolBindings: tools.map((tool, index) => ({ ...tool, ordinal: index + 1 })) });
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    current.operations.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, presetId: profile.presetId, presetRevision: profile.revision,
      options: [{ ...tools[0]!, bindingId: "66666666-6666-4666-8666-666666666666", reviewDigest: `sha256:${"6".repeat(64)}`, publicDescription: "Updated description." }, tools[1]!, tools[2]!],
    });
    await vi.waitFor(() => expect(current.host.textContent).toContain("Needs review"));
    const selected = [...current.host.querySelectorAll(".function-tool-selected > li")];
    expect(selected).toHaveLength(3);
    expect(selected[0]!.textContent).toContain("Needs review");
    expect(selected[1]!.textContent).not.toContain("Needs review");
    expect(selected[2]!.textContent).not.toContain("Needs review");
    const changed = current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 1"]')!;
    expect(changed.checked).toBe(false);
    expect(current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 2"]')!.checked).toBe(true);
    expect(current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 3"]')!.checked).toBe(true);
    changed.click();
    expect(current.host.querySelectorAll(".function-tool-selected > li")).toHaveLength(3);
    expect(current.host.textContent).not.toContain("Needs review");
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("does no work without a navigation request", async () => {
    const current = fixture({ request: null });
    await flush();
    expect(current.operations.inspectFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.host.querySelector(".profile-subdialog")).toBeNull();
    expectNavigationOnly(current);
  });

  test("opens profile details above a Kobalte Settings modal", async () => {
    const current = fixture({ modalParent: true });
    await vi.waitFor(() => expect(current.host.textContent).toContain("Selected tools · 1"));
    const details = current.host.querySelector(".profile-subdialog");
    expect(details?.getAttribute("aria-modal")).toBe("true");
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(2);
    expect(document.body.contains(details)).toBe(true);
    expectNavigationOnly(current);
  });

  test("consumes Escape during a permission mutation and closes exactly once after it settles", async () => {
    const current = fixture({ modalParent: true });
    await vi.waitFor(() => expect(current.host.textContent).toContain("Selected tools · 1"));
    button(current.host, "Review current permissions").click();
    await vi.waitFor(() => expect(button(current.host, "Allow 4 permissions").disabled).toBe(false));
    const mutation = deferred<void>();
    current.grants.authorizeFunctionToolGrants.mockReturnValueOnce(mutation.promise);
    button(current.host, "Allow 4 permissions").click();
    await vi.waitFor(() => expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce());
    try {
      expect(button(current.host, "Back to conversation").disabled).toBe(true);
      const escape = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
      current.host.querySelector(".profile-subdialog")!.dispatchEvent(escape);
      expect(escape.defaultPrevented).toBe(true);
      expect(current.parentEscape).not.toHaveBeenCalled();
      expect(current.onClose).not.toHaveBeenCalled();
      expect(current.host.querySelector(".profile-details")).not.toBeNull();
    } finally {
      mutation.resolve();
      await flush();
    }
    expect(button(current.host, "Back to conversation").disabled).toBe(false);
    current.host.querySelector(".profile-subdialog")!.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }),
    );
    expect(current.parentEscape).not.toHaveBeenCalled();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.host.querySelector(".profile-details")).toBeNull();
    expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

  test("opens an exact profile absent from the grid using saved module limits without duplicate controls", async () => {
    const current = fixture();
    const { host: _host, operations, grants, onClose } = current;
    await vi.waitFor(() => expect(document.body.textContent).toContain("Selected tools · 1"));
    expect(operations.inspectFunctionToolProfile).toHaveBeenCalledExactlyOnceWith({
      presetId: PRESET_ID, signal: expect.any(AbortSignal),
    });
    expect(document.body.textContent).toContain(GRANT_PROFILE.displayName);
    expect(document.body.textContent).toContain(PRESET_ID);
    expect(document.body.textContent).toContain(REVISION);
    expect(document.body.textContent).toContain("Remote lookup");
    expect(document.body.querySelector(".profile-details")).not.toBeNull();
    expect(document.body.querySelector('[aria-label="Profile permissions"]')).not.toBeNull();
    expect(document.body.querySelectorAll('input[type="number"]')).toHaveLength(0);
    button(document.body, "Run controls").click();
    expect(current.openSettings).toHaveBeenCalledOnce();
    expectNavigationOnly(current);

    button(document.body, "Review current permissions").click();
    await vi.waitFor(() => expect(grants.inspectFunctionToolGrants).toHaveBeenCalledOnce());
    expect(grants.refreshFunctionToolCatalogs).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ presetId: PRESET_ID, expectedRevision: REVISION }),
    );
    expect(grants.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining(REQUEST.target));
    expect(current.runControls.refresh).toHaveBeenCalled();
    expect(grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(grants.revokeFunctionToolGrant).not.toHaveBeenCalled();
    button(document.body, "Back to conversation").click();
    expect(onClose).toHaveBeenCalledOnce();
    expect(document.body.querySelector(".profile-details")).toBeNull();
  });

  test.each([
    ["deleted", { status: "deleted", deletedAt: "2026-09-13T10:00:00Z" }, "no longer active"],
    ["another identity", { presetId: `preset_${"3".repeat(32)}` }, "could not be verified"],
    ["another revision", { revision: `rev_${"3".repeat(32)}` }, "changed since it was selected"],
  ] as const)("rejects a profile with %s instead of opening a different permission target", async (_name, changes, message) => {
    const current = fixture({ inspection: Promise.resolve({ ...GRANT_PROFILE, ...changes }) });
    await vi.waitFor(() => expect(current.host.querySelector('[role="alert"]')?.textContent).toContain(message));
    expect(current.host.querySelector(".profile-details")).toBeNull();
    expectNavigationOnly(current);
    button(current.host, "Back to conversation").click();
    expect(current.onClose).toHaveBeenCalledOnce();
  });

  test("reports read failure without exposing raw diagnostics and allows return", async () => {
    const response = deferred<FunctionToolProfile>();
    const current = fixture({ inspection: response.promise });
    response.reject(new Error("private diagnostic: fixture-token-and-home-path"));
    await vi.waitFor(() => expect(current.host.querySelector('[role="alert"]')).not.toBeNull());
    expect(current.host.textContent).not.toContain("fixture-token-and-home-path");
    expect(current.host.querySelector(".profile-details")).toBeNull();
    expectNavigationOnly(current);
    button(current.host, "Back to conversation").click();
    expect(current.onClose).toHaveBeenCalledOnce();
  });

  test("bounds an unresponsive read and ignores its eventual response", async () => {
    vi.useFakeTimers();
    const response = deferred<FunctionToolProfile>();
    const current = fixture({ inspection: response.promise });
    expect(current.host.textContent).toContain("Opening the selected profile");
    await vi.advanceTimersByTimeAsync(8_001);
    expect(current.operations.inspectFunctionToolProfile.mock.calls[0]![0].signal?.aborted).toBe(true);
    expect(current.host.querySelector('[role="alert"]')).not.toBeNull();
    expect(current.host.textContent).not.toContain("Opening the selected profile");
    expect(button(current.host, "Back to conversation").disabled).toBe(false);
    response.resolve(GRANT_PROFILE);
    await flush();
    expect(current.host.querySelector(".profile-details")).toBeNull();
    expectNavigationOnly(current);
  });

  test.each(["resolve", "reject"] as const)("a stale %s cannot replace a newer profile target", async (completion) => {
    const first = deferred<FunctionToolProfile>();
    const second = { ...GRANT_PROFILE, presetId: `preset_${"5".repeat(32)}`, displayName: "Second selected profile" };
    const current = fixture({ inspection: first.promise });
    current.operations.inspectFunctionToolProfile.mockResolvedValueOnce(second);
    current.setRequest({ id: 2, target: {
      ...REQUEST.target, presetId: second.presetId, computerAllowance: 5, delegationLifetimeSeconds: 900,
    } });
    await vi.waitFor(() => expect(current.host.textContent).toContain(second.displayName));
    expect(current.operations.inspectFunctionToolProfile.mock.calls[0]![0].signal?.aborted).toBe(true);
    if (completion === "resolve") first.resolve(GRANT_PROFILE);
    else first.reject(new Error("Stale unavailable response"));
    await flush();
    expect(current.host.textContent).toContain(second.displayName);
    // Navigation metadata cannot override the shared module settings.
    expect(current.host.querySelectorAll('input[type="number"]')).toHaveLength(0);
    expect(current.runControls.getSnapshot()?.controls.computerAllowance).toBe(3);
    expect(current.host.textContent).not.toContain(GRANT_PROFILE.displayName);
    expect(current.host.querySelector('[role="alert"]')).toBeNull();
    expectNavigationOnly(current);
  });

  test("closing a pending read aborts it and a late result cannot reopen details", async () => {
    const response = deferred<FunctionToolProfile>();
    const current = fixture({ inspection: response.promise });
    button(current.host, "Back to conversation").click();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.operations.inspectFunctionToolProfile.mock.calls[0]![0].signal?.aborted).toBe(true);
    response.resolve(GRANT_PROFILE);
    await flush();
    expect(current.host.querySelector(".profile-details")).toBeNull();
    expect(current.host.textContent).not.toContain("Back to conversation");
    expectNavigationOnly(current);
  });

  test("keeps an unavailable connection recoverable without issuing a profile command", async () => {
    const current = fixture({ operationsAvailable: false });
    expect(current.host.querySelector('[role="alert"]')?.textContent).toContain("Reconnect");
    expect(current.operations.inspectFunctionToolProfile).not.toHaveBeenCalled();
    expectNavigationOnly(current);
    current.setOperations(current.operations);
    await vi.waitFor(() => expect(current.host.textContent).toContain("Selected tools · 1"));
    expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledOnce();
    expect(current.host.querySelector('[role="alert"]')).toBeNull();
    expectNavigationOnly(current);
  });
});
