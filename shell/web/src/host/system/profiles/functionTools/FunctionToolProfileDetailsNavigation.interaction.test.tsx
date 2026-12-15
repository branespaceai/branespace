import { openNativeModels } from "../configuration/profileTestControls";
import { DialogWindow } from "@brane-uikit";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";
import { GRANT_PROFILE, GRANT_REVIEW } from "../../../../../test-support/functionToolGrants";
import { CHOICES, OPTIONS, PRESET_ID, REVISION, TOOL_OPTIONS, UUID, fixtureProfile } from "../../../../../test-support/functionTools";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError, type FunctionToolGrantOperations, type FunctionToolGrantRequirement } from "../../../../contracts/functionTools/functionToolGrants";
import { UNIFIED_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, type FunctionToolProfile, type FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { FunctionToolProfileDetailsNavigationRequest } from "../../../../contracts/functionTools/profileNavigation";
import type { RunRequestControlsSource } from "../../../../contracts/agents/runRequestControls";
import type { NativeToolOption, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import { FunctionToolProfileDetailsNavigation } from "./FunctionToolProfileDetailsNavigation";
import { COMPACTION_CATALOG, COMPACTION_SELECTION } from "./functionToolProfileEditor.test.fixture";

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
    listFunctionToolCompositionOptions: vi.fn<FunctionToolProfileOperations["listFunctionToolCompositionOptions"]>()
      .mockImplementation(async ({ executionProfile }) => ({ ...CHOICES, executionProfile })),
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
  const nativeToolOperations = {
    reviewFunctionModel: vi.fn<NonNullable<OnboardingOperations["reviewFunctionModel"]>>()
      .mockImplementation(async input => ({ ...input, connectionId: UUID("1"), scopeDigest: `sha256:${"a".repeat(64)}` })),
    checkFunctionModel: vi.fn<NonNullable<OnboardingOperations["checkFunctionModel"]>>()
      .mockImplementation(async input => ({ operationId: input.operationId, state: "supported" })),
    listNativeToolOptions: vi.fn().mockResolvedValue({ options: [], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null }),
    checkNativeToolCompatibility: vi.fn<NonNullable<OnboardingOperations["checkNativeToolCompatibility"]>>()
      .mockImplementation(async input => ({ operationId: input.operationId, state: "supported" })),
  };
  const [request, setRequest] = createSignal<FunctionToolProfileDetailsNavigationRequest | undefined>(
    options.request === null ? undefined : options.request ?? REQUEST,
  );
  const [currentOperations, setOperations] = createSignal<FunctionToolProfileOperations | undefined>(
    options.operationsAvailable === false ? undefined : operations,
  );
  const onClose = vi.fn(() => setRequest(undefined));
  const onSaved = vi.fn();
  const onReviewFinished = vi.fn();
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
  const openConnectionTools = vi.fn();
  const parentEscape = vi.fn();
  const mount = document.createElement("div");
  document.body.append(mount);
  const content = () => (
    <FunctionToolProfileDetailsNavigation request={request()} operations={currentOperations()}
      grants={grants} defaultPresetId={PRESET_ID} onClose={onClose}
      nativeToolOperations={nativeToolOperations}
      providers={{ ...COMPACTION_CATALOG, modelProviders: CHOICES.modelOptions.map(p =>
        ({ providerId: p.providerId, providerPluginId: p.providerPluginId, capabilityName: "model.infer", riskClass: "high" })) }}
      onSaved={onSaved} onReviewFinished={onReviewFinished} onInspectSaved={onInspectSaved}
      runControls={runControls} onOpenRunControls={openSettings} onOpenConnectionTools={openConnectionTools} />
  );
  disposers.push(render(() => options.modalParent ? (
    <DialogWindow title="Settings fixture" onClose={parentEscape}>{content()}</DialogWindow>
  ) : content(), mount));
  return { host: document.body, mount, operations, grants, nativeToolOperations, onClose, onSaved, onReviewFinished, onInspectSaved, parentEscape, setRequest, setOperations, runControls, openSettings, openConnectionTools };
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

function reviewedSelection(saved: FunctionToolProfile, modelScope: string) {
  const model = GRANT_REVIEW.requirements[0]!;
  const requirements: FunctionToolGrantRequirement[] = [
    { ...model, grant: { ...model.grant, authorityScopeSchemaId: modelScope } },
    GRANT_REVIEW.requirements[1]!,
    { ...model, requirementId: UUID("c"), role: "context_compaction", destination: COMPACTION_SELECTION.compactionProviderId,
      grant: { ...model.grant, riskClass: "high", capabilityName: "context.compact",
        authorityScopeSchemaId: "context.compact.authority_scope.v1", authorityScopeDigest: `sha256:${"c".repeat(64)}` },
      effectClass: "private_context_retention", dataEgressClass: "none" },
    { ...model, requirementId: UUID("d"), role: "compaction_summary",
      grant: { ...model.grant, callerPluginId: COMPACTION_SELECTION.compactionProviderPluginId, riskClass: "high",
        authorityScopeSchemaId: "model.infer.authority_scope.v1", authorityScopeDigest: `sha256:${"d".repeat(64)}` } },
    ...GRANT_REVIEW.requirements.slice(2).map(item => ({ ...item, toolBindingId: saved.functionToolBindings[0]!.bindingId })),
  ];
  return { ...GRANT_REVIEW, presetRevision: saved.revision, computerAllowance: 3, delegationLifetimeSeconds: 420, requirements };
}

describe("conversation navigation to exact tool profile details", () => {
  test("file setup drafts Text and files for the selected profile and waits for Save", async () => {
    const tool = { ...TOOL_OPTIONS[0]!, ordinal: 1 };
    const profile = fixtureProfile({ executionProfile: TEXT_FUNCTION_TOOLS, ...COMPACTION_SELECTION, functionToolBindings: [tool] });
    const saved: FunctionToolProfile = { ...profile, executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS, revision: `rev_${"f".repeat(32)}`,
      functionToolBindings: [{ ...tool, bindingId: UUID("c") }] };
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "file-input" } },
      inspection: Promise.resolve(profile) });
    current.operations.listFunctionToolOptions.mockResolvedValue({
      ...OPTIONS, modelContractId: "model.infer.contextual_tools.v2", presetId: profile.presetId,
      presetRevision: profile.revision, options: [{ ...tool, bindingId: UUID("c") }],
    });
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    current.grants.inspectFunctionToolGrants.mockResolvedValue(reviewedSelection(saved, "model.infer.contextual_tools.authority_scope.v2"));
    await vi.waitFor(() => expect(current.operations.listFunctionToolCompositionOptions).toHaveBeenCalledWith(
      expect.objectContaining({ executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS })));
    const support = button(current.host, "Function-tool input support");
    expect(support.closest('[role="dialog"]')?.getAttribute("data-size")).toBe("medium");
    expect(support.closest<HTMLElement>("section")?.hidden).toBe(false);
    expect(support.textContent).toContain("Text and files");
    expect(current.host.querySelector(".profile-wizard__intro")?.textContent)
      .toContain(`Save “${profile.displayName}” with Text and files, review its permissions, then retry your request.`);
    const help = document.getElementById(support.getAttribute("aria-describedby")!);
    expect(help?.textContent).toContain("the selected file and the model");
    expect(help?.parentElement).toBe(support.parentElement);
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalled());
    await vi.waitFor(() => expect(button(current.host, "Review changes").disabled).toBe(false));
    button(current.host, "Review changes").click();
    expect(current.host.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Review");
    const save = button(current.host, "Save and review permissions");
    await vi.waitFor(() => expect(save.disabled).toBe(false));
    save.click();
    await vi.waitFor(() => expect(current.onSaved).toHaveBeenCalledExactlyOnceWith(saved));
    expect(current.operations.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision, executionProfile: OPTIONAL_CONTEXT_FUNCTION_TOOLS,
      modelId: profile.modelId, agentProviderId: profile.agentProviderId, modelProviderId: profile.modelProviderId,
      snapshotId: OPTIONS.snapshotId, bindingIds: [UUID("c")],
    }));
    await vi.waitFor(() => expect(current.grants.inspectFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision })));
    await vi.waitFor(() => expect(button(current.host, "Allow 6 permissions").disabled).toBe(false));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("file setup needs a compatible model before it can advance", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [] });
    const current = fixture({ inspection: Promise.resolve(profile),
      request: { ...REQUEST, target: { ...REQUEST.target, mode: "file-input" } } });
    current.operations.listFunctionToolCompositionOptions.mockImplementation(async ({ executionProfile }) => ({
      ...CHOICES, executionProfile, modelOptions: [],
    }));
    await vi.waitFor(() => expect(current.host.textContent).toContain("Choose a compatible engine and model to enable file inspection."));
    button(current.host, "Review changes").click();
    expect(current.host.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Enable file inspection");
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("keeps review and allow in the fixed dialog footer, then emphasizes return after confirmation", async () => {
    const current = fixture();
    await vi.waitFor(() => expect(current.host.querySelector(".profile-details")).not.toBeNull());
    const review = button(current.host, "Review current permissions");
    expect(review.closest(".br-dialog-window__footer")).not.toBeNull();
    expect(review.closest(".br-dialog-window__body")).toBeNull();
    expect(review.dataset.variant).toBe("primary");
    expect(button(current.host, "Profile details").getAttribute("aria-expanded")).toBe("false");
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    review.click();
    await vi.waitFor(() => expect(current.host.querySelector(".function-tool-grants__allow")).not.toBeNull());
    const allow = button(current.host, "Allow 4 permissions");
    expect(allow.closest(".br-dialog-window__footer")).not.toBeNull();
    expect(allow.dataset.variant).toBe("primary");
    expect(document.activeElement?.textContent).toBe("Confirm this profile’s access");
    expect(current.host.querySelector('li[aria-current="step"]')?.textContent).toContain("Allow permissions");
    const receipt = deferred<unknown>();
    current.grants.authorizeFunctionToolGrants.mockReturnValueOnce(receipt.promise);
    allow.click();
    await vi.waitFor(() => expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce());
    expect(allow.disabled).toBe(true);
    expect(allow.getAttribute("aria-busy")).toBe("true");
    expect(allow.querySelector<HTMLElement>(".ui-async-button__spinner")!.hidden).toBe(false);
    expect(button(current.host, "Back to conversation").disabled).toBe(true);
    receipt.resolve({ presetId: PRESET_ID, presetRevision: REVISION, operation: "authorize_all", duplicate: false });
    await vi.waitFor(() => expect(button(current.host, "Back to conversation").dataset.variant).toBe("primary"));
    expect(current.host.querySelector('li[aria-current="step"]')?.textContent).toContain("Done");
    expect(current.host.querySelector(".function-tool-grants__allow")).toBeNull();
    expect(document.activeElement).toBe(button(current.host, "Back to conversation"));
    expect(current.onClose).not.toHaveBeenCalled();
    button(current.host, "Back to conversation").click();
    expect(current.onClose).toHaveBeenCalledOnce();
  });

  test("keeps an uncertain grant outcome and its recovery in the footer without claiming completion", async () => {
    const current = fixture();
    await vi.waitFor(() => expect(current.host.querySelector(".profile-details")).not.toBeNull());
    button(current.host, "Review current permissions").click();
    await vi.waitFor(() => expect(current.host.querySelector(".function-tool-grants__allow")).not.toBeNull());
    current.grants.authorizeFunctionToolGrants.mockRejectedValueOnce(new Error("lost response"));
    button(current.host, "Allow 4 permissions").click();
    await vi.waitFor(() => expect(current.host.querySelector(".br-dialog-window__footer")?.textContent).toContain("could not be confirmed"));
    expect(current.host.querySelector('li[aria-current="step"]')?.textContent).not.toContain("Done");
    expect(button(current.host, "Review current permissions").dataset.variant).toBe("primary");
    expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledOnce();
  });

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
    await vi.waitFor(() => expect(current.host.textContent).toContain("Tools or their model provider changed."));
    button(current.host, "Review profile tools").click();
    await vi.waitFor(() => expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections"));
    expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledTimes(2);
    expect(current.operations.inspectFunctionToolProfile.mock.calls.every(([request]) => request.presetId === PRESET_ID)).toBe(true);
    expect(current.operations.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("an explicit recovery save refreshes the model observation while preserving unchanged selections", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    const snapshotId = UUID("e");
    const bindingId = UUID("d");
    current.operations.listFunctionToolOptions.mockResolvedValue({ ...OPTIONS, snapshotId,
      presetId: profile.presetId, presetRevision: profile.revision, options: [{ ...TOOL_OPTIONS[0]!, bindingId }] });
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    current.grants.inspectFunctionToolGrants.mockResolvedValue(reviewedSelection(saved, "model.infer.tools.authority_scope.v1"));
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click();
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.onSaved).toHaveBeenCalledExactlyOnceWith(saved));
    expect(current.operations.listFunctionToolOptions).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      modelProviderId: profile.modelProviderId, modelId: profile.modelId, presetId: profile.presetId, presetRevision: profile.revision,
    }));
    expect(current.operations.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision, snapshotId, bindingIds: [bindingId],
      modelProviderId: profile.modelProviderId, modelProviderPluginId: profile.modelProviderPluginId, modelId: profile.modelId,
    }));
    expect(current.operations.createFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.onClose).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(button(current.host, "Allow 6 permissions").disabled).toBe(false));
    expect(current.grants.inspectFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision }));
    expect(current.grants.refreshFunctionToolCatalogs).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedRevision: saved.revision }));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    current.grants.authorizeFunctionToolGrants.mockResolvedValue({ presetId: saved.presetId, presetRevision: saved.revision, operation: "authorize_all", duplicate: false });
    button(current.host, "Allow 6 permissions").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Access allowed"));
    expect(current.grants.authorizeFunctionToolGrants).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ presetId: saved.presetId, expectedPresetRevision: saved.revision }));
    expect(current.onReviewFinished).not.toHaveBeenCalled();
    button(current.host, "Back to conversation").click();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.onReviewFinished).toHaveBeenCalledOnce();
  });

  test("a post-save tool block reopens tools for the newly saved revision", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    current.grants.inspectFunctionToolGrants.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click(); button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Tools or their model provider changed."));
    expect(current.onClose).not.toHaveBeenCalled();
    current.operations.inspectFunctionToolProfile.mockResolvedValue(saved);
    button(current.host, "Review profile tools").click();
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenLastCalledWith(expect.objectContaining({ presetRevision: saved.revision })));
    expect(current.host.textContent).not.toContain("changed since it was selected");
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    await vi.waitFor(() => expect(button(current.host, "Cancel").disabled).toBe(false));
    button(current.host, "Cancel").click(); button(current.host, "Close setup").click();
    expect(current.onReviewFinished).toHaveBeenCalledOnce();
  });

  test.each(["unknown save", "closed", "authority replaced"] as const)("%s cannot continue into permissions from a late repair save", async scenario => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    const pending = deferred<{ preset: FunctionToolProfile; changed: boolean }>();
    current.operations.replaceFunctionToolProfile.mockReturnValue(pending.promise);
    await vi.waitFor(() => expect(button(current.host, "Next").disabled).toBe(false));
    button(current.host, "Next").click(); button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.operations.replaceFunctionToolProfile).toHaveBeenCalledOnce());
    if (scenario === "unknown save") pending.reject(new Error("Lost save response"));
    else {
      if (scenario === "closed") current.setRequest(undefined); else current.setOperations(undefined);
      pending.resolve({ preset: saved, changed: true });
    }
    await flush();
    expect(current.onSaved).not.toHaveBeenCalled();
    expect(current.grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(current.grants.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
    expect(current.host.textContent).not.toContain("Profile changes saved.");
    if (scenario === "unknown save") expect(current.host.textContent).toContain("Core may have saved this change.");
  });

  test("a missing saved model can be checked in Tools before saving the exact inputs", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, executionProfile: UNIFIED_FUNCTION_TOOLS,
      functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }] });
    const current = fixture({ inspection: Promise.resolve(profile) });
    current.operations.listFunctionToolCompositionOptions.mockResolvedValueOnce({
      ...CHOICES, executionProfile: profile.executionProfile, modelOptions: [],
    });
    current.grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    await vi.waitFor(() => button(current.host, "Review current permissions").click());
    await vi.waitFor(() => button(current.host, "Review profile tools").click());
    await vi.waitFor(() => button(current.host, "Review model check").click());
    await vi.waitFor(() => expect(current.host.textContent).toContain("The provider may charge for this check."));
    expect(current.nativeToolOperations.checkFunctionModel).not.toHaveBeenCalled();
    button(current.host, "Allow one model check").click();
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    expect(current.nativeToolOperations.checkFunctionModel).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      providerId: profile.modelProviderId, providerPluginId: profile.modelProviderPluginId, modelId: profile.modelId,
      contractId: "model.infer.contextual_tools.v4", allowBillableCheck: true,
    }));
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    const saved = { ...profile, revision: `rev_${"b".repeat(32)}` };
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    button(current.host, "Next").click();
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.onSaved).toHaveBeenCalledExactlyOnceWith(saved));
    expect(current.grants.inspectFunctionToolGrants).toHaveBeenLastCalledWith(expect.objectContaining({ expectedRevision: saved.revision }));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("provider-change recovery shows each saved model needing review and checks only on approval", async () => {
    const profile = fixtureProfile({ ...COMPACTION_SELECTION, functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }],
      imageGenerationProviderId: "image-provider", imageGenerationProviderPluginId: "image-plugin", imageGenerationModelId: "image-model",
      webSearchProviderId: "search-provider", webSearchProviderPluginId: "search-plugin", webSearchModelId: "search-model" });
    const current = fixture({ inspection: Promise.resolve(profile) });
    const choices: NativeToolOption[] = [
      { capabilityName: "image.generate", providerId: "image-provider", providerPluginId: "image-plugin", modelId: "image-model", compatibility: "unverified", checkScopeDigest: `sha256:${"a".repeat(64)}` },
      { capabilityName: "web.search", providerId: "search-provider", providerPluginId: "search-plugin", modelId: "search-model", compatibility: "unverified", checkScopeDigest: `sha256:${"b".repeat(64)}` },
    ];
    current.nativeToolOperations.listNativeToolOptions.mockResolvedValue({ options: choices, catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
    const saved = { ...profile, revision: `rev_${"f".repeat(32)}` };
    current.operations.replaceFunctionToolProfile.mockResolvedValue({ preset: saved, changed: true });
    await vi.waitFor(() => expect(current.host.querySelector(".profile-details")).not.toBeNull());
    current.grants.inspectFunctionToolGrants.mockRejectedValueOnce(new FunctionToolProfileToolsChangedError());
    button(current.host, "Review current permissions").click();
    await vi.waitFor(() => expect(current.host.textContent).toContain("Tools or their model provider changed."));
    button(current.host, "Review profile tools").click();
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    expect(current.nativeToolOperations.listNativeToolOptions).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      selections: choices.map(({ capabilityName, providerId, providerPluginId, modelId }) => ({ capabilityName, providerId, providerPluginId, modelId })),
    }));
    expect(current.nativeToolOperations.checkNativeToolCompatibility).not.toHaveBeenCalled();
    expect(button(current.host, "Cancel").disabled).toBe(false);
    button(current.host, "Next").click();
    expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections");
    expect(current.host.textContent).toContain("Review model");
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.host.textContent).toContain("Image generation needs a model review for image-model");
    button(current.host, "Review tool model").click();
    await vi.waitFor(() => expect(button(current.host, "Browse provider models").disabled).toBe(false));
    openNativeModels(current.host, "Web search");
    expect(current.host.querySelectorAll('[aria-label$=" compatibility"]')).toHaveLength(2);
    expect(current.nativeToolOperations.listNativeToolOptions).toHaveBeenCalledOnce();
    expect(current.nativeToolOperations.checkNativeToolCompatibility).not.toHaveBeenCalled();
    for (const label of ["Image generation compatibility", "Web search compatibility"]) {
      expect(button(current.host, "Cancel").disabled).toBe(false);
      button(current.host, "Next").click();
      expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections");
      const panel = current.host.querySelector<HTMLElement>(`[aria-label="${label}"]`)!;
      button(panel, "Check and use model").click();
      await vi.waitFor(() => expect(current.host.querySelector(`[aria-label="${label}"]`)).toBeNull());
    }
    expect(current.nativeToolOperations.checkNativeToolCompatibility).toHaveBeenCalledTimes(2);
    for (const [index, choice] of choices.entries()) {
      expect(current.nativeToolOperations.checkNativeToolCompatibility.mock.calls[index]![0]).toEqual(expect.objectContaining({
        capabilityName: choice.capabilityName, providerId: choice.providerId, providerPluginId: choice.providerPluginId,
        modelId: choice.modelId, expectedScopeDigest: choice.checkScopeDigest, allowBillableCheck: true,
      }));
    }
    button(current.host, "Next").click();
    button(current.host, "Save and review permissions").click();
    await vi.waitFor(() => expect(current.onSaved).toHaveBeenCalledExactlyOnceWith(saved));
    expect(current.operations.replaceFunctionToolProfile).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision, snapshotId: OPTIONS.snapshotId,
      imageGenerationProviderId: profile.imageGenerationProviderId, imageGenerationProviderPluginId: profile.imageGenerationProviderPluginId,
      imageGenerationModelId: profile.imageGenerationModelId, webSearchProviderId: profile.webSearchProviderId,
      webSearchProviderPluginId: profile.webSearchProviderPluginId, webSearchModelId: profile.webSearchModelId,
    }));
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
  });

  test("failed native discovery leaves recovery cancellable without changing or saving the profile", async () => {
    const profile = fixtureProfile({ functionToolBindings: [{ ...TOOL_OPTIONS[0]!, ordinal: 1 }],
      imageGenerationProviderId: "image-provider", imageGenerationProviderPluginId: "image-plugin", imageGenerationModelId: "image-model" });
    const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, mode: "tools" } }, inspection: Promise.resolve(profile) });
    current.nativeToolOperations.listNativeToolOptions.mockRejectedValue(new Error("discovery unavailable"));
    await vi.waitFor(() => expect(current.operations.listFunctionToolOptions).toHaveBeenCalledOnce());
    openNativeModels(current.host);
    await vi.waitFor(() => expect(current.host.textContent).toContain("Models could not be loaded"));
    expect(button(current.host, "Previous").disabled).toBe(false);
    expect(button(current.host, "Cancel").disabled).toBe(false);
    button(current.host, "Next").click();
    expect(current.host.querySelector('.profile-wizard__progress')?.textContent).toContain("Tools & connections");
    button(current.host, "Cancel").click();
    button(document.body, "Close setup").click();
    expect(current.onClose).toHaveBeenCalledOnce();
    expect(current.operations.replaceFunctionToolProfile).not.toHaveBeenCalled();
    expect(current.nativeToolOperations.checkNativeToolCompatibility).not.toHaveBeenCalled();
    expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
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
    const selected = [...current.host.querySelectorAll(".function-tool-selected-details .function-tool-selected > li")];
    expect(selected).toHaveLength(3);
    expect(selected[0]!.textContent).toContain("Needs review");
    expect(selected[1]!.textContent).not.toContain("Needs review");
    expect(selected[2]!.textContent).not.toContain("Needs review");
    const changed = current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 1"]')!;
    expect(changed.checked).toBe(false);
    expect(current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 2"]')!.checked).toBe(true);
    expect(current.host.querySelector<HTMLInputElement>('input[aria-label="Select tool Tool 3"]')!.checked).toBe(true);
    const updated = selected[0]!.querySelector<HTMLButtonElement>('button[aria-label="Use updated Tool 1"]')!;
    expect(updated.disabled).toBe(false);
    expect(selected[1]!.querySelector('button[aria-label^="Use updated"]')).toBeNull();
    updated.click();
    expect(changed.checked).toBe(true);
    expect(current.host.querySelectorAll(".function-tool-selected-details .function-tool-selected > li")).toHaveLength(3);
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


test.each(["exact", "stale-profile", "wrong-source", "stale-read", "wrong-account", "null-binding"])("catalog navigation %s preserves exact profile and connection identity", async (kind) => {
  const target = { sourceId: GRANT_PROFILE.functionToolBindings[0]!.sourceId, connectionId: "conn_" + "a".repeat(32) };
  const profile = { ...GRANT_PROFILE, functionToolBindings: GRANT_PROFILE.functionToolBindings.map(tool => ({ ...tool, connectionId: target.connectionId })) };
  const pending = deferred<FunctionToolProfile>();
  const current = fixture({ request: { ...REQUEST, target: { ...REQUEST.target, catalogTarget: kind === "wrong-source" ? { ...target, sourceId: "different-source" } : target } }, inspection: pending.promise });
  if (kind === "stale-read") current.setRequest(undefined);
  pending.resolve(kind === "stale-profile" ? { ...profile, revision: "rev_" + "b".repeat(32) }
    : kind === "wrong-account" || kind === "null-binding" ? { ...profile, functionToolBindings: profile.functionToolBindings.map(tool => ({ ...tool,
      connectionId: kind === "null-binding" ? null : "conn_" + "b".repeat(32) })) } : profile);
  await flush();
  if (kind === "exact") expect(current.openConnectionTools).toHaveBeenCalledExactlyOnceWith(target);
  else expect(current.openConnectionTools).not.toHaveBeenCalled();
  expectNavigationOnly(current);
});

test.each([false, true])("permission dialog rereads the exact profile before connection setup, changed=%s", async (changed) => {
  const target = { sourceId: GRANT_PROFILE.functionToolBindings[0]!.sourceId, connectionId: "conn_" + "a".repeat(32) };
  const profile = { ...GRANT_PROFILE, functionToolBindings: GRANT_PROFILE.functionToolBindings.map(tool => ({ ...tool, connectionId: target.connectionId })) };
  const current = fixture({ inspection: Promise.resolve(profile) });
  await vi.waitFor(() => expect(current.host.querySelector(".profile-details")).not.toBeNull());
  current.grants.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("authorization_required", undefined, target));
  button(current.host, "Review current permissions").click();
  await vi.waitFor(() => expect(current.host.textContent).toContain("Open connection setup"));
  if (changed) current.operations.inspectFunctionToolProfile.mockResolvedValueOnce({ ...GRANT_PROFILE, revision: "rev_" + "b".repeat(32) });
  button(current.host, "Open connection setup").click();
  await flush();
  expect(current.operations.inspectFunctionToolProfile).toHaveBeenCalledTimes(2);
  if (changed) {
    expect(current.openConnectionTools).not.toHaveBeenCalled();
    expect(current.host.textContent).toContain("This profile changed.");
  } else expect(current.openConnectionTools).toHaveBeenCalledExactlyOnceWith(target);
  expect(current.grants.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
  expect(current.grants.inspectFunctionToolGrants).not.toHaveBeenCalled();
  expect(current.grants.authorizeFunctionToolGrants).not.toHaveBeenCalled();
});
