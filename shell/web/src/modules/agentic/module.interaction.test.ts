import { SpatialRelevanceIndexingPending, SpatialRelevanceQueryError } from "../../contracts/spatial";
import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  Disposable,
  FrontendModuleContext,
  FrontendViewContext,
} from "../../composition/contracts";
import type {
  AgenticSpatialSurfaceV3,
  SpatialSemanticNavigationTarget,
  SpatialSemanticNeighborhood,
  SpatialSemanticNeighborhoodV2,
} from "../../contracts/spatial";
import type {
  AgenticHostOperations,
  AgenticRuntimeOperations,
  AgenticViewOperations,
  AgentSessionExecutionProfile,
  AgentSessionActivity,
  AgentSessionSummary,
  AgentSessionTurn,
  AgentSessionView,
  DurableModelOnlyAgentRunCatalog,
  ImportedLocalArtifact,
  LocalArtifactImportOutcome,
  ModelOnlyCompositionPreset,
  ModelOnlyCompositionPresetCatalog,
  ModelOnlyAgentRunSubmission,
  ModelOnlyRunAuthority,
  ModelOptionCatalog,
} from "../../contracts/agentic";
import type {
  SequentialCompositionPresetList,
  SequentialCompositionPresetV4,
  SequentialCompositionPresetV5,
} from "../../contracts/onboarding";
const pdfPreviewMocks = vi.hoisted(() => ({
  openLocalPdfPreview: vi.fn(),
}));
vi.mock("./pdfPreview", () => pdfPreviewMocks);

import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
} from "./descriptor";
import {
  createAgenticModule,
  type AgenticModuleBindings,
} from "./module";
import { ApiClientError } from "../../bridge/apiClient";
import { SequentialPresetCompatibilityError } from "../../bridge/onboardingClient";
import { CONVERSATION_TOOL_PROFILE, functionToolOperations, toolReview } from "../../../test-support/functionToolConversation";
import { CONTEXTUAL_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS } from "../../contracts/functionTools";
import { ACTIVE_GRANT_REVIEW, GRANT_REVIEW } from "../../../test-support/functionToolGrants";
import { FunctionToolCatalogReadinessError, FunctionToolProfileToolsChangedError } from "../../contracts/functionToolGrants";
import type { AgenticRunDefaults, AgenticRunDefaultsSnapshot, AgenticRunDefaultsSource } from "../../contracts/agenticRunDefaults";

const AGENT_PROVIDER = "ai.branespace.core.agentic_engine.agent_run";
const SEQUENTIAL_AGENT_PROVIDER =
  "ai.branespace.core.agentic_engine.agent_run.sequential_trusted_host";
const AGENT_PLUGIN = "ai.branespace.core.agentic_engine";
const MODEL_PROVIDER = "ai.branespace.provider.openai.default";
const MODEL_PLUGIN = "ai.branespace.provider.openai";
const MODEL_ID = "gpt-5.6";
const OLLAMA_MODEL_PROVIDER = "ai.branespace.provider.ollama.default";
const OLLAMA_MODEL_PLUGIN = "ai.branespace.provider.ollama";
const QWEN_MODEL_ID = "qwen3.8:27b-mxfp8";
const PRESET_ID = `preset_${"a".repeat(32)}`;
const SEQUENTIAL_PRESET_ID = `preset_${"d".repeat(32)}`;
const SEQUENTIAL_PRESET_REVISION = `rev_${"e".repeat(32)}`;
const QWEN_SEQUENTIAL_PRESET_ID = `preset_${"6".repeat(32)}`;
const QWEN_SEQUENTIAL_PRESET_REVISION = `rev_${"6".repeat(32)}`;
const SESSION_ID = "3aaaaaaa-0000-4000-8000-000000000003";
const disposers: Disposable[] = [];

describe("Agentic workspace interaction boundary", () => {
  afterEach(async () => {
    for (const disposable of disposers.splice(0).reverse()) {
      await disposable.dispose();
    }
    pdfPreviewMocks.openLocalPdfPreview.mockReset();
    document.body.replaceChildren();
    vi.useRealTimers();
  });

  test.each(["submit", "receipt"] as const)("known tool change from %s preserves the draft, opens exact tools edit and stops reconciliation polling", async phase => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(phase === "submit" ? new FunctionToolProfileToolsChangedError()
      : new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => { onSnapshot(emptySession()); });
    const open = vi.fn(async () => "cancelled" as const);
    vi.useFakeTimers();
    const rendering = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      onOpenFunctionToolProfileDetails: open,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host, operations } = await rendering;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this unsent draft.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Tools changed. Review this profile’s tools before sending.");
    if (phase === "submit") expect(host.textContent).toContain("Your message has not been sent.");
    expect(goal.value).toBe("Preserve this unsent draft.");
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    const reads = getAgentSession.mock.calls.length;
    const receipts = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(getAgentSession).toHaveBeenCalledTimes(reads);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(receipts);
    queryButton(host, "Review profile tools")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(open).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
      expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 16,
      delegationLifetimeSeconds: 1800, mode: "tools" });
    expect(goal.value).toBe("Preserve this unsent draft.");
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test.each(["submit", "receipt"] as const)("known tool change from an old %s cannot invalidate a repaired profile selected during the request", async phase => {
    const tools = functionToolOperations();
    const reply = deferred<never>();
    if (phase === "submit") tools.submit.mockReturnValue(reply.promise);
    else {
      tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
      tools.recoverSubmission.mockReturnValue(reply.promise);
    }
    let invalidate!: (preferred?: string) => void;
    vi.useFakeTimers();
    const rendering = renderAgentic({ functionTools: tools,
      subscribeCoreConfigurationInvalidation(listener) { invalidate = listener; return { dispose() {} }; },
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await rendering;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep my draft after repair.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    const repaired = { ...CONVERSATION_TOOL_PROFILE, revision: "rev_" + "b".repeat(32), displayName: "Repaired tool profile" };
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [repaired], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...ACTIVE_GRANT_REVIEW, presetRevision: repaired.revision });
    invalidate(repaired.presetId);
    await vi.advanceTimersByTimeAsync(0);
    expect(host.textContent).toContain("Repaired tool profile");
    reply.reject(new FunctionToolProfileToolsChangedError());
    await vi.advanceTimersByTimeAsync(0);
    expect(goal.value).toBe("Keep my draft after repair.");
    expect(goal.disabled).toBe(false);
    expect(host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    expect(host.textContent).not.toContain("Tools changed. Review this profile’s tools before sending.");
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.decideInitial).not.toHaveBeenCalled();
  });

  test("uses the shared Agent default when that profile has selected tools", async () => {
    const tools = functionToolOperations();
    const profile = CONVERSATION_TOOL_PROFILE;
    const { host } = await renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: profile.presetId, presets: [] } });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    expect(select.value).toBe(profile.presetId);
    await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length > 0);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision,
    }));
  });

  test("typing remains available and Send shares the profile permission check already in progress", async () => {
    const tools = functionToolOperations();
    const passive = deferred<typeof ACTIVE_GRANT_REVIEW>();
    tools.inspectFunctionToolGrants.mockReturnValueOnce(passive.promise);
    tools.submit.mockRejectedValue(new Error("Fixture stops after inspecting the submitted request"));
    const { host } = await renderAgentic({ functionTools: tools,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length === 1);
    expect(goal.disabled).toBe(false);
    const details = host.querySelector<HTMLDetailsElement>(".agentic-run-details")!;
    expect(details.hidden).toBe(true);
    goal.value = "Write while permissions are being checked.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(false);
    send.click();
    await waitFor(() => goal.disabled);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(goal.disabled).toBe(true);
    expect(details.hidden).toBe(true);
    passive.resolve(ACTIVE_GRANT_REVIEW);
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    expect(details.hidden).toBe(true);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: CONVERSATION_TOOL_PROFILE.presetId,
      goalTextBlocks: ["Write while permissions are being checked."],
    }));
  });

  test.each([
    [CONTEXTUAL_FUNCTION_TOOLS, true],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, true],
    [OPTIONAL_CONTEXT_FUNCTION_TOOLS, false],
  ] as const)("sends with exact file Profile %s and attached=%s", async (executionProfile, attached) => {
    const tools = functionToolOperations();
    const profile = { ...CONVERSATION_TOOL_PROFILE, executionProfile } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [profile], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue({
      ...ACTIVE_GRANT_REVIEW,
      requirements: ACTIVE_GRANT_REVIEW.requirements.map((item, index) => index !== 0 ? item : {
        ...item, grant: { ...item.grant, authorityScopeSchemaId: executionProfile === OPTIONAL_CONTEXT_FUNCTION_TOOLS
          ? "model.infer.contextual_tools.authority_scope.v2" : "model.infer.contextual_tools.authority_scope.v1" },
      }),
    });
    tools.submit.mockRejectedValue(new Error("Synthetic stop after inspecting the submitted request"));
    const file = new File(["Synthetic context"], "context.txt", { type: "text/plain" });
    const imported = completedArtifactImport(file);
    const importLocalArtifact = vi.fn(async () => imported);
    const { host } = await renderAgentic({ functionTools: tools, importLocalArtifact });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = profile.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Read the attached context.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(executionProfile === CONTEXTUAL_FUNCTION_TOOLS);
    expect(host.querySelector(".agentic-attachment-status")?.textContent).not.toContain("does not support attachments");
    const input = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.disabled).toBe(false);
    if (attached) {
      Object.defineProperty(input, "files", { configurable: true, value: [file] });
      input.dispatchEvent(new Event("change", { bubbles: true }));
      await waitFor(() => importLocalArtifact.mock.calls.length === 1 && !send.disabled);
    }
    send.click();
    await waitFor(() => tools.submit.mock.calls.length === 1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, presetRevision: profile.revision,
      goalTextBlocks: ["Read the attached context."],
      attachments: attached ? [imported.artifact] : [], attachmentEgressConfirmed: attached,
    }));
  });

  test("selects an opt-in tool Profile and submits its fixed model through canonical turn approval", async () => {
    const tools = functionToolOperations();
    const profile = CONVERSATION_TOOL_PROFILE;
    const completed = completedSessionTurn(["Use the selected tool."], completedSubmission());
    const turn: AgentSessionTurn = {
      ...completed, state: "running", revision: 1, outputMessageId: null,
      outputTextBlocks: [], terminalAt: null,
      selection: { ...completed.selection, presetId: profile.presetId, presetRevision: profile.revision, modelId: profile.modelId },
    };
    let durable = emptySession();
    tools.submit.mockImplementation(async () => {
      durable = sessionWithTurn(durable, turn);
      return { turn, duplicate: false };
    });
    const review = toolReview();
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let publish: ((view: AgentSessionView) => void) | undefined;
    const { host, operations } = await renderAgentic({
      functionTools: tools,
      getAgentSession: vi.fn(async () => durable),
      streamAgentSession: vi.fn(async ({onSnapshot, signal}) => {
        publish = onSnapshot;
        await waitForAbort(signal);
      }),
    });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    expect(select.value).toBe(SEQUENTIAL_PRESET_ID);
    expect([...select.options].find(item => item.value === profile.presetId)?.textContent).not.toContain("Check permissions");
    const legacyQueries = vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length;
    const accountQueries = vi.mocked(operations.listProviderAccountModels!).mock.calls.length;
    select.value = profile.presetId;
    select.dispatchEvent(new Event("change", {bubbles: true}));
    await waitForToolPermissionRead(tools);
    expect(host.querySelector<HTMLInputElement>('input[type="file"]')!.disabled).toBe(true);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledWith(expect.objectContaining({
      presetId: profile.presetId, expectedRevision: profile.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800,
    }));
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(legacyQueries);
    expect(operations.listProviderAccountModels).toHaveBeenCalledTimes(accountQueries);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Use the selected tool.";
    goal.dispatchEvent(new Event("input", {bubbles: true}));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => !send.disabled);
    send.click();
    await waitFor(() => tools.observeInitial.mock.calls.length > 0);
    expect(tools.submit).toHaveBeenCalledTimes(1);
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      sessionId: SESSION_ID, presetId: profile.presetId, presetRevision: profile.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800, goalTextBlocks: [goal.value || "Use the selected tool."],
    }));
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    await waitFor(() => !panel.hidden);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(panel.querySelector("script")).toBeNull();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    [...panel.querySelectorAll("button")].find(button => button.textContent === "Approve")!.click();
    await waitFor(() => panel.hidden === true);
    expect(tools.decideInitial).toHaveBeenCalledWith(expect.objectContaining({
      sessionId: SESSION_ID, turnId: turn.turnId, reviewId: review.reviewId, decision: "approve",
    }));
    await waitFor(() => publish !== undefined);
    durable = sessionWithTurn(durable, {...turn, state: "completed", revision: 3, outputMessageId: completed.outputMessageId, outputTextBlocks: ["The tool completed."], terminalAt: completed.terminalAt});
    publish!(durable);
    await waitFor(() => host.textContent?.includes("The tool completed."));
    expect(tools.forgetTurn).toHaveBeenCalledWith({sessionId: SESSION_ID, turnId: turn.turnId});
  });

  test("typed-read Profile readiness expires on changed saved defaults and rejects incomplete permission reviews", async () => {
    const tools = functionToolOperations();
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [{ ...CONVERSATION_TOOL_PROFILE,
      functionToolBindings: CONVERSATION_TOOL_PROFILE.functionToolBindings.map((tool) => ({ ...tool, sourceClass: "typed_capability", effectClass: "read_only" })),
    }], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockResolvedValue(GRANT_REVIEW);
    const defaults = runDefaultsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host, operations } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source,
      onOpenFunctionToolProfileDetails: vi.fn(async () => "closed" as const) });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", {bubbles: true}));
    await waitFor(() => host.textContent?.includes("4 permissions need review"));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Run with these tools.";
    goal.dispatchEvent(new Event("input", {bubbles: true}));
    expect(send.disabled).toBe(true);
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    tools.inspectFunctionToolGrants.mockResolvedValue(ACTIVE_GRANT_REVIEW);
    queryButton(host, "Review permissions")!.click();
    await waitFor(() => !send.disabled);
    defaults.publish({ computerAllowance: 8, delegationLifetimeSeconds: 1800, responseOperators: null });
    expect(send.disabled).toBe(false);
    expect(host.querySelector<HTMLDetailsElement>(".agentic-run-details")!.hidden).toBe(true);
    await waitForToolPermissionRead(tools);
    expect(send.disabled).toBe(false);
    tools.inspectFunctionToolGrants.mockResolvedValue({...ACTIVE_GRANT_REVIEW, computerAllowance: 8, requirements: []});
    expect(send.disabled).toBe(false);
    send.click();
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("tool Profile Send preflight has a separate budget, preserves the goal and fences duplicate sends", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Expired catalog"));
    const { host, operations } = await renderAgentic({ functionTools: tools });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this message until accepted.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    expect(send.disabled).toBe(false);
    expect(host.textContent).not.toContain("No permission action needed");
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    let ready!: () => void;
    tools.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { ready = resolve; }));
    let finishSubmit!: () => void;
    tools.submit.mockReturnValueOnce(new Promise((_resolve, reject) => { finishSubmit = () => reject(new Error("Fixture ends after request inspection")); }));
    vi.useFakeTimers();
    send.click();
    expect(goal.disabled).toBe(true);
    expect(select.disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    await vi.advanceTimersByTimeAsync(50_000);
    expect(tools.submit).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs.mock.calls[0]![0].signal?.aborted).toBe(false);
    ready();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
      presetId: CONVERSATION_TOOL_PROFILE.presetId, presetRevision: CONVERSATION_TOOL_PROFILE.revision,
      computerAllowance: 16, delegationLifetimeSeconds: 1800, goalTextBlocks: ["Keep this message until accepted."],
    }));
    await vi.advanceTimersByTimeAsync(44_000);
    expect(tools.submit.mock.calls[0]![0].signal?.aborted).toBe(false);
    finishSubmit();
    await vi.advanceTimersByTimeAsync(0);
    expect(goal.value).toBe("Keep this message until accepted.");
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("a tool permission block exposes only the exact profile review action", async () => {
    const tools = functionToolOperations();
    const defaults = runDefaultsFixture({ computerAllowance: 8, delegationLifetimeSeconds: 600, responseOperators: ["fixture.filter"] });
    tools.inspectFunctionToolGrants.mockResolvedValue({ ...GRANT_REVIEW, computerAllowance: 8, delegationLifetimeSeconds: 600 });
    const openProfile = vi.fn(), openSettings = vi.fn();
    const { host } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source,
      onOpenFunctionToolProfileDetails: openProfile, onOpenAgenticSettings: openSettings });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => host.textContent?.includes("4 permissions need review"));
    const permissionArea = host.querySelector(".agentic-function-profile")!;
    expect(permissionArea.querySelectorAll("input, textarea")).toHaveLength(0);
    expect(permissionArea.textContent).not.toContain("Response filters");
    expect(permissionArea.textContent).not.toContain("Settings →");
    queryButton(host, "Review permissions")!.click();
    expect(openProfile).toHaveBeenCalledExactlyOnceWith({ presetId: CONVERSATION_TOOL_PROFILE.presetId,
      expectedRevision: CONVERSATION_TOOL_PROFILE.revision, computerAllowance: 8, delegationLifetimeSeconds: 600 });
    expect(queryButton(host, "Run settings")!.hidden).toBe(true);
    expect(openSettings).not.toHaveBeenCalled();
    expect(defaults.refresh).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("tool Profile Send refreshes saved defaults before capturing exact limits and ordered filters", async () => {
    const tools = functionToolOperations();
    tools.inspectFunctionToolGrants.mockImplementation(async (query) => ({ ...ACTIVE_GRANT_REVIEW,
      computerAllowance: query.computerAllowance, delegationLifetimeSeconds: query.delegationLifetimeSeconds }));
    tools.submit.mockRejectedValue(new Error("Fixture ends after inspecting submitted defaults"));
    const defaults = runDefaultsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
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
    const defaults = runDefaultsFixture();
    const openSettings = vi.fn();
    const { host } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source, onOpenAgenticSettings: openSettings });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => host.textContent?.includes("Run settings are unavailable"));
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Wait for my saved settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(host.querySelector<HTMLButtonElement>(".agentic-run-action")!.disabled).toBe(true);
    queryButton(host, "Run settings")!.click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(tools.inspectFunctionToolGrants).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("tool Profile saved defaults changing during catalog preparation fence the pending Send", async () => {
    const tools = functionToolOperations();
    const defaults = runDefaultsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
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
    const defaults = runDefaultsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host, operations } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this message while checking settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    let finish: (() => void) | undefined;
    if (state === "failure") defaults.refresh.mockRejectedValueOnce(new Error("Fixture settings read failed"));
    else defaults.refresh.mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve(defaults.source.getSnapshot()!); }));
    host.querySelector<HTMLButtonElement>(".agentic-run-action")!.click();
    expect(goal.disabled).toBe(true);
    expect(select.disabled).toBe(true);
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    await Promise.resolve();
    expect(defaults.refresh).toHaveBeenCalledOnce();
    if (state === "cancel") queryButton(host, "Cancel settings check")!.click();
    if (state === "profile") {
      select.value = SEQUENTIAL_PRESET_ID;
      select.dispatchEvent(new Event("change", { bubbles: true }));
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
    expect(host.textContent).not.toContain("Locked pending reconciliation");
  });

  test.each(["filters", "empty_filters", "read_failure"] as const)("ordinary Profile %s offers direct settings recovery without submitting", async (failure) => {
    const defaults = runDefaultsFixture({ computerAllowance: 8, delegationLifetimeSeconds: 600,
      responseOperators: failure === "filters" ? ["fixture.filter"] : failure === "empty_filters" ? [] : null });
    if (failure === "read_failure") defaults.refresh.mockRejectedValueOnce(new Error("Fixture settings unavailable"));
    const openSettings = vi.fn();
    const { host, operations } = await renderAgentic({ runDefaults: defaults.source, onOpenAgenticSettings: openSettings });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this message until I review settings.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => !send.disabled);
    send.click();
    await waitFor(() => queryButton(host, "Open Agentic Engine settings") !== undefined);
    queryButton(host, "Open Agentic Engine settings")!.click();
    expect(openSettings).toHaveBeenCalledOnce();
    expect(goal.value).toBe("Keep this message until I review settings.");
    expect(host.textContent).toContain(failure === "read_failure" ? "Run settings could not be checked" : "This profile does not support response filters");
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("Locked pending reconciliation");
  });

  test("tool Profile settings check times out without waiting for an abort-ignoring settings source", async () => {
    const tools = functionToolOperations();
    const defaults = runDefaultsFixture({ computerAllowance: 16, delegationLifetimeSeconds: 1800, responseOperators: null });
    const { host } = await renderAgentic({ functionTools: tools, runDefaults: defaults.source });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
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

  test.each(["catalog", "permissions", "cancel", "profile"])("tool Profile %s preflight failure never submits or locks the message as uncertain", async (failure) => {
    const tools = functionToolOperations();
    if (failure === "permissions") tools.listFunctionToolProfiles.mockResolvedValue({ presets: [{ ...CONVERSATION_TOOL_PROFILE,
      functionToolBindings: CONVERSATION_TOOL_PROFILE.functionToolBindings.map((tool) => ({ ...tool, sourceClass: "typed_capability", effectClass: "read_only" })),
    }], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockRejectedValueOnce(new Error("Expired catalog"));
    const { host, operations } = await renderAgentic({ functionTools: tools });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = CONVERSATION_TOOL_PROFILE.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Preserve this goal.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    let finish!: () => void;
    if (failure === "catalog") tools.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("outcome_unknown", "fixture-key"));
    else if (failure === "permissions") tools.inspectFunctionToolGrants.mockResolvedValueOnce(GRANT_REVIEW);
    else tools.refreshFunctionToolCatalogs.mockReturnValueOnce(new Promise<void>((resolve) => { finish = resolve; }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    send.click();
    if (failure === "cancel") queryButton(host, "Cancel tool check")!.click();
    if (failure === "profile") {
      select.value = SEQUENTIAL_PRESET_ID;
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    if (finish) { finish(); await Promise.resolve(); await Promise.resolve(); }
    expect(goal.value).toBe("Preserve this goal.");
    expect(goal.disabled).toBe(false);
    expect(host.textContent).not.toContain("Locked pending reconciliation");
    expect(host.textContent).not.toContain("acceptance response was uncertain");
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    expect(tools.refreshFunctionToolCatalogs).toHaveBeenCalledOnce();
    if (failure === "catalog") expect(host.textContent).toContain("The tool refresh result is unknown");
  });

  test("contextual tool Profile preflight failure preserves imported attachments", async () => {
    const tools = functionToolOperations();
    const profile = { ...CONVERSATION_TOOL_PROFILE, executionProfile: CONTEXTUAL_FUNCTION_TOOLS } as const;
    tools.listFunctionToolProfiles.mockResolvedValue({ presets: [profile], limit: 50, returnedCount: 1, nextAfterPresetId: null });
    tools.inspectFunctionToolGrants.mockRejectedValue(new Error("Expired catalog"));
    tools.refreshFunctionToolCatalogs.mockRejectedValueOnce(new FunctionToolCatalogReadinessError("authorization_required"));
    const file = new File(["Synthetic context"], "context.txt", { type: "text/plain" });
    const imported = completedArtifactImport(file);
    const importLocalArtifact = vi.fn(async () => imported);
    const { host } = await renderAgentic({ functionTools: tools, importLocalArtifact });
    const select = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
    select.value = profile.presetId;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    await waitForToolPermissionRead(tools);
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Read the attached context.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    const fileInput = host.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(fileInput, "files", { configurable: true, value: [file] });
    fileInput.dispatchEvent(new Event("change", { bubbles: true }));
    const send = host.querySelector<HTMLButtonElement>(".agentic-run-action")!;
    await waitFor(() => importLocalArtifact.mock.calls.length === 1 && !send.disabled);
    send.click();
    await waitFor(() => host.textContent?.includes("Your message has not been sent"));
    expect(goal.value).toBe("Read the attached context.");
    expect(host.textContent).toContain("context.txt");
    expect(importLocalArtifact).toHaveBeenCalledOnce();
    expect(tools.submit).not.toHaveBeenCalled();
  });

  test("shows shared loading indicators until the initial conversation and complete profile chain settle", async () => {
    const sessionQuery = deferred<AgentSessionView>();
    const presetQuery = deferred<ModelOnlyCompositionPresetCatalog>();
    const authorityQuery = deferred<ModelOnlyRunAuthority>();
    const getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(() => sessionQuery.promise);
    const listModelOnlyCompositionPresets = vi.fn<
      AgenticViewOperations["listModelOnlyCompositionPresets"]
    >(() => presetQuery.promise);
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >(() => authorityQuery.promise);
    const { host } = await renderAgentic({
      awaitReady: false,
      getAgentSession,
      listModelOnlyCompositionPresets,
      inspectModelOnlyRunAuthority,
    });

    const sessionLoading = await waitForElement<HTMLElement>(
      host,
      ".agentic-session-loading",
    );
    const profileLoading = await waitForElement<HTMLElement>(
      host,
      ".agentic-profile-loading",
    );
    for (const indicator of [sessionLoading, profileLoading]) {
      expect(indicator.hidden).toBe(false);
      expect(indicator.classList.contains("ui-loading-indicator--circular")).toBe(
        true,
      );
      expect(indicator.getAttribute("role")).toBe("status");
      expect(indicator.getAttribute("aria-live")).toBe("polite");
      expect(indicator.getAttribute("aria-atomic")).toBe("true");
      expect(
        indicator
          .querySelector(".ui-loading-indicator__graphic")
          ?.getAttribute("aria-hidden"),
      ).toBe("true");
    }
    expect(sessionLoading.textContent).toBe("Loading conversation…");
    expect(profileLoading.textContent).toBe("Loading profiles…");
    expect(host.querySelector(".agentic-reader")?.getAttribute("aria-busy")).toBe(
      "true",
    );
    expect(host.querySelector(".agentic-form")?.getAttribute("aria-busy")).toBe(
      "true",
    );
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
        ?.disabled,
    ).toBe(true);
    expect(host.querySelector(".agentic-field--model")).toBeNull();

    sessionQuery.resolve(emptySession());
    await waitFor(() => sessionLoading.hidden === true);
    expect(
      host.querySelector<HTMLElement>(".agentic-session-status")?.hidden,
    ).toBe(false);
    expect(host.querySelector(".agentic-reader")?.hasAttribute("aria-busy")).toBe(
      false,
    );

    presetQuery.resolve(defaultCatalog());
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 1);
    expect(profileLoading.hidden).toBe(false);
    expect(profileLoading.textContent).toContain("authorization");
    authorityQuery.resolve(authority("inspect", "active"));
    await waitFor(() => profileLoading.hidden === true);
    expect(host.querySelector(".agentic-form")?.hasAttribute("aria-busy")).toBe(
      false,
    );
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
        ?.disabled,
    ).toBe(false);
    expect(host.querySelector(".agentic-field--model")).toBeNull();
  });

  test("does not let an older profile refresh hide the current loading indicator", async () => {
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const subscribeCoreConfigurationInvalidation = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeCoreConfigurationInvalidation"]>
    >((listener) => {
      invalidate = listener;
      return { dispose: vi.fn() };
    });
    const olderRefresh = deferred<ModelOnlyCompositionPresetCatalog>();
    const currentRefresh = deferred<ModelOnlyCompositionPresetCatalog>();
    const listModelOnlyCompositionPresets = vi
      .fn<AgenticViewOperations["listModelOnlyCompositionPresets"]>()
      .mockResolvedValueOnce(defaultCatalog())
      .mockImplementationOnce(() => olderRefresh.promise)
      .mockImplementationOnce(() => currentRefresh.promise);
    const { host } = await renderAgentic({
      listModelOnlyCompositionPresets,
      subscribeCoreConfigurationInvalidation,
    });
    const profileLoading = await waitForElement<HTMLElement>(
      host,
      ".agentic-profile-loading",
    );
    expect(profileLoading.hidden).toBe(true);

    invalidate?.();
    await waitFor(() => listModelOnlyCompositionPresets.mock.calls.length === 2);
    invalidate?.();
    await waitFor(() => listModelOnlyCompositionPresets.mock.calls.length === 3);
    expect(profileLoading.hidden).toBe(false);

    olderRefresh.resolve(defaultCatalog());
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(profileLoading.hidden).toBe(false);
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
        ?.disabled,
    ).toBe(true);

    currentRefresh.resolve(defaultCatalog());
    await waitFor(() => profileLoading.hidden === true);
  });

  test("does not let an older conversation query hide a newer conversation loader", async () => {
    const olderQuery = deferred<AgentSessionView>();
    const currentQuery = deferred<AgentSessionView>();
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockImplementationOnce(() => olderQuery.promise)
      .mockImplementationOnce(() => currentQuery.promise);
    const { host, controller } = await renderAgentic({ getAgentSession });
    const sessionLoading = await waitForElement<HTMLElement>(
      host,
      ".agentic-session-loading",
    );
    expect(sessionLoading.hidden).toBe(false);

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    olderQuery.resolve(emptySession());
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(sessionLoading.hidden).toBe(false);

    currentQuery.resolve(emptySession());
    await waitFor(() => sessionLoading.hidden === true);
  });

  test("selects the profile compiled by onboarding after Core configuration changes", async () => {
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const subscribeCoreConfigurationInvalidation = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeCoreConfigurationInvalidation"]>
    >((listener) => {
      invalidate = listener;
      return { dispose: vi.fn() };
    });
    const existingProfile = sequentialPresetV5();
    const configuredProfile = sequentialPresetV5({
      presetId: QWEN_SEQUENTIAL_PRESET_ID,
      revision: QWEN_SEQUENTIAL_PRESET_REVISION,
      displayName: "local qwen3.8 27b mxfp8",
      modelProviderId: OLLAMA_MODEL_PROVIDER,
      modelProviderPluginId: OLLAMA_MODEL_PLUGIN,
      modelId: QWEN_MODEL_ID,
    });
    const { host, operations } = await renderAgentic({
      subscribeCoreConfigurationInvalidation,
      sequentialCatalog: {
        defaultPresetId: existingProfile.presetId,
        presets: [existingProfile],
      },
    });
    const listPresets = vi.mocked(operations.listModelOnlyCompositionPresets);
    const listSequentialPresets = vi.mocked(
      operations.listSequentialCompositionPresets!,
    );
    expect(listPresets).toHaveBeenCalledTimes(1);
    expect(listSequentialPresets).toHaveBeenCalledTimes(1);
    listPresets.mockResolvedValueOnce(defaultCatalog());
    listSequentialPresets.mockResolvedValueOnce({
      defaultPresetId: configuredProfile.presetId,
      presets: [existingProfile, configuredProfile],
    });

    invalidate?.(configuredProfile.presetId);

    await waitFor(() => listPresets.mock.calls.length === 2);
    await waitFor(() => listSequentialPresets.mock.calls.length === 2);
    await waitFor(
      () =>
        host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
          ?.value === configuredProfile.presetId,
    );
    expect(host.textContent).toContain("local qwen3.8 27b mxfp8");
    await waitFor(
      () =>
        vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.length === 2,
    );
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith(
      expect.objectContaining({
        selection: expect.objectContaining({
          modelProviderId: OLLAMA_MODEL_PROVIDER,
          modelId: QWEN_MODEL_ID,
        }),
      }),
    );
    expect(subscribeCoreConfigurationInvalidation).toHaveBeenCalledTimes(1);
  });

  test("does not guess between autonomous variants for an ambiguous companion preference", async () => {
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const subscribeCoreConfigurationInvalidation = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeCoreConfigurationInvalidation"]>
    >((listener) => {
      invalidate = listener;
      return { dispose: vi.fn() };
    });
    const firstProfile = sequentialPresetV5({ displayName: "Initial profile" });
    const secondProfile = sequentialPresetV5({
      presetId: `preset_${"7".repeat(32)}`,
      revision: `rev_${"7".repeat(32)}`,
      displayName: "Memory-off variant",
    });
    const { host, operations } = await renderAgentic({
      subscribeCoreConfigurationInvalidation,
      sequentialCatalog: {
        defaultPresetId: firstProfile.presetId,
        presets: [firstProfile],
      },
    });
    const listPresets = vi.mocked(operations.listModelOnlyCompositionPresets);
    const listSequentialPresets = vi.mocked(
      operations.listSequentialCompositionPresets!,
    );
    const inspectAuthority = vi.mocked(operations.inspectModelOnlyRunAuthority);
    expect(inspectAuthority).toHaveBeenCalledTimes(1);
    listPresets.mockResolvedValueOnce(defaultCatalog());
    listSequentialPresets.mockResolvedValueOnce({
      defaultPresetId: null,
      presets: [firstProfile, secondProfile],
    });

    invalidate?.(PRESET_ID);

    await waitFor(() => listSequentialPresets.mock.calls.length === 2);
    await waitFor(
      () =>
        host.querySelector<HTMLSelectElement>(".agentic-field--profile select")
          ?.value === "",
    );
    expect(inspectAuthority).toHaveBeenCalledTimes(1);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("renders minimal messages and exposes exact copy and response-fork actions", async () => {
    const response = [
      "## Result\n\n- durable\n- inspectable\n\nInline math: $E = mc^2$",
      "```typescript\nconst owner: string = \"Core\";\n```",
    ];
    const turn = {
      ...completedSessionTurn(["**Keep this as plain user text.**"], completedSubmission()),
      outputTextBlocks: response,
    };
    const onForkResponse = vi.fn<
      NonNullable<AgenticModuleBindings["onForkResponse"]>
    >(async () => undefined);
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), turn),
        onForkResponse,
      });

      const assistant = await waitForElement<HTMLElement>(
        host,
        ".agentic-session-message--assistant",
      );
      const user = await waitForElement<HTMLElement>(
        host,
        ".agentic-session-message--user",
      );
      expect(assistant.querySelector(".agentic-session-message__header")).toBeNull();
      expect(assistant.querySelector("details.agentic-session-message__details")).toBeNull();
      expect(assistant.querySelector(".agentic-markdown h2")?.textContent).toBe(
        "Result",
      );
      expect(assistant.querySelector(".katex")).not.toBeNull();
      expect(assistant.querySelector("pre code.hljs")).not.toBeNull();
      expect(user.querySelector("strong")).toBeNull();
      expect(user.textContent).toContain("**Keep this as plain user text.**");

      const copy = await waitForElement<HTMLButtonElement>(
        assistant,
        'button[aria-label="Copy response"]',
      );
      copy.click();
      await waitFor(() => copy.dataset.state === "done");
      expect(clipboardWrite).toHaveBeenCalledWith(response.join("\n\n"));
      expect(copy.dataset.state).toBe("done");

      const fork = await waitForElement<HTMLButtonElement>(
        assistant,
        'button[aria-label="Start a new conversation from this response"]',
      );
      fork.click();
      await waitFor(() => fork.dataset.state === "done");
      expect(onForkResponse).toHaveBeenCalledWith({
        sourceViewId: "2aaaaaaa-0000-0000-8000-000000000002",
        sourceSessionId: SESSION_ID,
        sourceTurnId: turn.turnId,
        responseText: response.join("\n\n"),
      });
      expect(fork.dataset.state).toBe("done");
    } finally {
      if (clipboardDescriptor === undefined) {
        Reflect.deleteProperty(navigator, "clipboard");
      } else {
        Object.defineProperty(navigator, "clipboard", clipboardDescriptor);
      }
    }
  });

  test.each([
    undefined, CONVERSATION_TOOL_PROFILE.executionProfile, CONTEXTUAL_FUNCTION_TOOLS,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  ].flatMap(executionProfile =>
    (["approve", "deny"] as const).map(decision => ({ executionProfile, decision })),
  ))("presents one model-planned computer command and sends $decision once for $executionProfile",
    async ({ executionProfile, decision }) => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Print the finished summary."], completedSubmission()),
      state: "running",
      executionProfile,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningSession = sessionWithTurn(emptySession(), runningTurn);
    const getApproval = vi
      .fn<
        NonNullable<
          AgenticViewOperations["getAgentSessionComputerOperationApproval"]
        >
      >()
      .mockResolvedValueOnce(pendingComputerOperationApproval())
      .mockResolvedValue({ state: "none", operation: null });
    const decide = vi.fn<
      NonNullable<AgenticViewOperations["decideAgentSessionComputerOperation"]>
    >(async ({ approvalId }) => ({
      approvalId, state: decision === "approve" ? "approved" : "denied",
    }));
    const tools = functionToolOperations();
    const { host } = await renderAgentic({
      functionTools: tools,
      durableSession: runningSession,
      getAgentSessionComputerOperationApproval: getApproval,
      decideAgentSessionComputerOperation: decide,
    });

    const panel = await waitForElement<HTMLElement>(
      host,
      ".agentic-operation-approval-dock > .agentic-operation-approval:not([hidden])",
    );
    expect(host.querySelector(".agentic-session-status")?.textContent)
      .toBe("Waiting for approval.");
    expect(panel.closest(".agentic-reader")).toBeNull();
    expect(panel.parentElement?.classList).toContain(
      "agentic-operation-approval-dock",
    );
    expect(panel.closest("form")).toBeNull();
    expect(panel.getAttribute("role")).toBe("alertdialog");
    expect(panel.getAttribute("aria-live")).toBe("assertive");
    expect(panel.getAttribute("aria-atomic")).toBe("true");
    expect(panel.getAttribute("aria-labelledby")).toBeTruthy();
    expect(panel.getAttribute("aria-describedby")).toBeTruthy();
    expect(panel.tabIndex).toBe(-1);
    expect(document.activeElement).toBe(panel);
    expect(panel.textContent).toContain("Allow this computer operation?");
    expect(panel.textContent).toContain(
      '"/usr/bin/env" "lp" "-d" "HP30138B534DD6" "summary.pdf"',
    );
    expect(panel.textContent).toContain("approval applies once");
    const facts = panel.querySelector<HTMLElement>(
      ".agentic-operation-approval__facts",
    );
    expect(facts?.tabIndex).toBe(0);
    expect(facts?.getAttribute("aria-label")).toBe(
      "Exact computer operation details",
    );

    const approve = queryButton(panel, "Approve once");
    expect(approve).not.toBe(document.activeElement);
    expect(approve?.classList.contains("ui-action--primary")).toBe(true);
    expect(queryButton(panel, "Deny")?.classList.contains("ui-action")).toBe(true);
    const choice = decision === "approve" ? approve : queryButton(panel, "Deny");
    choice?.click();
    choice?.click();
    await waitFor(() => decide.mock.calls.length === 1);
    expect(decide).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: runningTurn.turnId,
      approvalId: "7aaaaaaa-0000-4000-8000-000000000007",
      decision,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => panel.hidden === true);
    expect(document.activeElement).toBe(
      host.querySelector(".agentic-history"),
    );
    expect(decide).toHaveBeenCalledOnce();
    expect(tools.decideOperation).not.toHaveBeenCalled();
    expect(host.textContent).toContain(decision === "approve"
      ? "Approved once. The agent is continuing" : "Operation denied.");
  });

  test("keeps an arriving approval above full spatial mode without adding it to spatial content", async () => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      state: "running",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const approval = deferred<
      Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      >
    >();
    const { host, getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), runningTurn),
      getAgentSessionComputerOperationApproval: vi.fn(() => approval.promise),
    });
    const surface = getSpatialSurface();
    const spatialRoot = document.createElement("div");
    spatialRoot.className = "spatial-enhancement spatial-enhancement--full";
    host.querySelector(".agentic-spatial-outlet")?.append(spatialRoot);
    surface.readerRoot.hidden = true;
    surface.readerRoot.inert = true;
    surface.readerRoot.setAttribute("aria-hidden", "true");
    surface.composerRoot.hidden = true;
    surface.composerRoot.inert = true;
    surface.composerRoot.setAttribute("aria-hidden", "true");

    approval.resolve(pendingComputerOperationApproval());

    const panel = await waitForElement<HTMLElement>(
      host,
      ".agentic-operation-approval-dock > .agentic-operation-approval:not([hidden])",
    );
    expect(spatialRoot.classList).toContain("spatial-enhancement--full");
    expect(surface.readerRoot.hidden).toBe(true);
    expect(surface.readerRoot.inert).toBe(true);
    expect(surface.composerRoot.hidden).toBe(true);
    expect(surface.composerRoot.inert).toBe(true);
    expect(panel.closest(".agentic-reader, .agentic-composer")).toBeNull();
    expect(surface.getItems().every((item) => item.element !== panel)).toBe(true);
    expect(panel.hidden).toBe(false);
    expect(document.activeElement).toBe(panel);
  });

  test.each([
    undefined, CONVERSATION_TOOL_PROFILE.executionProfile, CONTEXTUAL_FUNCTION_TOOLS,
    OPTIONAL_CONTEXT_FUNCTION_TOOLS,
  ])("keeps native approval while inactive and clears it at terminal state for %s",
    async executionProfile => {
    const runningTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      state: "running",
      executionProfile,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const approval = deferred<
      Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      >
    >();
    const attention = vi.fn<
      NonNullable<
        AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
      >
    >();
    const getApproval = vi.fn(() => approval.promise);
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let streamSignal: AbortSignal | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publishSnapshot = onSnapshot;
      streamSignal = signal;
      await waitForAbort(signal);
    });
    const { host, controller } = await renderAgentic({
      functionTools: functionToolOperations(),
      durableSession: sessionWithTurn(emptySession(), runningTurn),
      getAgentSessionComputerOperationApproval: getApproval,
      streamAgentSession,
      onComputerOperationApprovalAttentionChange: attention,
    });
    await waitFor(() => getApproval.mock.calls.length === 1);
    await waitFor(() => publishSnapshot !== undefined);
    await controller.deactivate?.();
    expect(streamSignal?.aborted).toBe(false);

    approval.resolve(pendingComputerOperationApproval());
    await waitFor(() => attention.mock.calls.some(([, pending]) => pending));

    const panel = host.querySelector<HTMLElement>(
      ".agentic-operation-approval:not([hidden])",
    );
    expect(host.querySelector(".agentic-workspace")?.getAttribute("aria-hidden"))
      .toBe("true");
    expect(panel).not.toBeNull();
    expect(document.activeElement).not.toBe(panel);
    expect(attention).toHaveBeenCalledWith(
      "2aaaaaaa-0000-0000-8000-000000000002",
      true,
    );

    await controller.activate?.();
    await waitFor(() => document.activeElement === panel);
    expect(panel?.textContent).toContain("Allow this computer operation?");

    publishSnapshot?.(sessionWithTurn(emptySession(), runningTurn));
    expect(host.querySelector(".agentic-session-status")?.textContent)
      .toBe("Waiting for approval.");
    await controller.deactivate?.();
    const terminalTurn = {
      ...completedSessionTurn(["Use the computer."], completedSubmission()),
      executionProfile,
    };
    publishSnapshot?.(sessionWithTurn(emptySession(), terminalTurn));
    await waitFor(() =>
      attention.mock.calls.some(([, pending]) => pending === false),
    );
    expect(panel?.hidden).toBe(true);
    const approvalPollCount = getApproval.mock.calls.length;
    await new Promise((resolve) => window.setTimeout(resolve, 550));
    expect(getApproval).toHaveBeenCalledTimes(approvalPollCount);
  });

  test("does not mutate or reannounce an unchanged pending approval on every poll", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const operation = pendingComputerOperationApproval();
      let approvalResult: Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      > = operation;
      const getApproval = vi.fn(async () => approvalResult);
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), runningTurn),
        getAgentSessionComputerOperationApproval: getApproval,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel).not.toBeNull();
      expect(getApproval).toHaveBeenCalledTimes(1);
      const mutations: MutationRecord[] = [];
      const observer = new MutationObserver((records) => mutations.push(...records));
      observer.observe(panel!, {
        attributes: true,
        characterData: true,
        childList: true,
        subtree: true,
      });

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();

      expect(getApproval).toHaveBeenCalledTimes(2);
      expect(mutations).toHaveLength(0);
      expect(document.activeElement).toBe(panel);

      approvalResult = { state: "outcome_unknown", operation: null };
      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();
      expect(panel?.textContent).toContain(
        "Core cannot currently prove the approval state",
      );
      expect(mutations.length).toBeGreaterThan(0);
      mutations.length = 0;

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();
      expect(mutations).toHaveLength(0);
      observer.disconnect();
    } finally {
      vi.useRealTimers();
    }
  });

  test("surfaces an unavailable approval channel and recovers the exact operation", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      let approvalResult: Awaited<
        ReturnType<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >
      > = { state: "unavailable", operation: null };
      const getApproval = vi.fn(async () => approvalResult);
      const decide = vi.fn<
        NonNullable<AgenticViewOperations["decideAgentSessionComputerOperation"]>
      >();
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), runningTurn),
        getAgentSessionComputerOperationApproval: getApproval,
        decideAgentSessionComputerOperation: decide,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel).not.toBeNull();
      expect(panel?.textContent).toContain(
        "Computer-operation approval unavailable",
      );
      expect(panel?.textContent).toContain("No decision was submitted");
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__facts",
      )?.hidden)
        .toBe(true);
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__actions",
      )?.hidden)
        .toBe(true);
      expect(queryButton(panel!, "Approve once")?.disabled).toBe(true);
      expect(queryButton(panel!, "Deny")?.disabled).toBe(true);
      expect(document.activeElement).toBe(panel);
      expect(attention.mock.calls.at(-1)).toEqual([
        "2aaaaaaa-0000-0000-8000-000000000002",
        true,
      ]);
      expect(decide).not.toHaveBeenCalled();

      approvalResult = pendingComputerOperationApproval();
      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();

      expect(getApproval).toHaveBeenCalledTimes(2);
      expect(panel?.textContent).toContain("Allow this computer operation?");
      expect(panel?.textContent).toContain('"/usr/bin/env"');
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__facts",
      )?.hidden)
        .toBe(false);
      expect(panel?.querySelector<HTMLElement>(
        ".agentic-operation-approval__actions",
      )?.hidden)
        .toBe(false);
      expect(queryButton(panel!, "Approve once")?.disabled).toBe(false);
      expect(queryButton(panel!, "Deny")?.disabled).toBe(false);
      expect(attention.mock.calls.filter(([, pending]) => pending)).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  test("surfaces an initial approval query failure without leaking it and clears on none", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const getApproval = vi
        .fn<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >()
        .mockRejectedValueOnce(
          new TypeError("approval transport req_private_detail failed"),
        )
        .mockResolvedValue({ state: "none", operation: null });
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(), runningTurn),
        getAgentSessionComputerOperationApproval: getApproval,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel?.textContent).toContain(
        "Computer-operation approval unavailable",
      );
      expect(panel?.textContent).not.toContain("req_private_detail");
      expect(attention.mock.calls.at(-1)?.[1]).toBe(true);

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();

      expect(getApproval).toHaveBeenCalledTimes(2);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden)
        .toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });

  test("retries a failed inactive session fence and stops approval polling at terminal truth", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(["Use the computer."], completedSubmission()),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const runningSession = sessionWithTurn(emptySession(), runningTurn);
      const terminalSession = sessionWithTurn(
        emptySession(),
        completedSessionTurn(["Use the computer."], completedSubmission()),
      );
      const getAgentSession = vi
        .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
        .mockResolvedValueOnce(runningSession)
        .mockRejectedValueOnce(new TypeError("session fence unavailable"))
        .mockResolvedValue(terminalSession);
      const getApproval = vi.fn(async () => pendingComputerOperationApproval());
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      const { host, controller } = await renderAgentic({
        awaitReady: false,
        durableSession: runningSession,
        getAgentSession,
        getAgentSessionComputerOperationApproval: getApproval,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(getApproval).toHaveBeenCalledTimes(1);
      expect(host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      )).not.toBeNull();

      await controller.deactivate?.();
      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(2);

      await vi.advanceTimersByTimeAsync(5_000);
      await flushMicrotasks();
      expect(getAgentSession).toHaveBeenCalledTimes(3);
      expect(attention.mock.calls.at(-1)).toEqual([
        "2aaaaaaa-0000-0000-8000-000000000002",
        false,
      ]);
      expect(host.querySelector<HTMLElement>(".agentic-operation-approval")?.hidden)
        .toBe(true);
      const approvalPollCount = getApproval.mock.calls.length;

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(approvalPollCount);
    } finally {
      vi.useRealTimers();
    }
  });

  test("terminal turn truth fences a stale active summary and late approval query", async () => {
    vi.useFakeTimers();
    try {
      const runningTurn: AgentSessionTurn = {
        ...completedSessionTurn(
          ["Use the conversation context."],
          completedSubmission(),
        ),
        state: "running",
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        reason: "Core started durable turn execution.",
        terminalAt: null,
      };
      const runningSession = sessionWithTurn(emptySession(), runningTurn);
      const failedTurn: AgentSessionTurn = {
        ...runningTurn,
        state: "failed",
        revision: 5,
        agentRunInvocationId: null,
        jobId: null,
        runId: null,
        moveId: null,
        reasonCode: "conversation_context_unavailable",
        reason: "The bounded conversation context is unavailable.",
        latestEventSequence: 43,
        updatedAt: "2026-08-22T10:01:03.000Z",
        startedAt: null,
        terminalAt: "2026-08-22T10:01:03.000Z",
      };
      const terminalTurnWithStaleSummary: AgentSessionView = {
        ...runningSession,
        summary: runningSession.summary,
        turns: [failedTurn],
      };
      const lateApproval = deferred<
        Awaited<
          ReturnType<
            NonNullable<
              AgenticViewOperations["getAgentSessionComputerOperationApproval"]
            >
          >
        >
      >();
      const getApproval = vi
        .fn<
          NonNullable<
            AgenticViewOperations["getAgentSessionComputerOperationApproval"]
          >
        >()
        .mockResolvedValueOnce({ state: "unavailable", operation: null })
        .mockImplementationOnce(() => lateApproval.promise);
      const attention = vi.fn<
        NonNullable<
          AgenticModuleBindings["onComputerOperationApprovalAttentionChange"]
        >
      >();
      let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
      const streamAgentSession = vi.fn<
        NonNullable<AgenticViewOperations["streamAgentSession"]>
      >(async ({ onSnapshot, signal }) => {
        publishSnapshot = onSnapshot;
        await waitForAbort(signal);
      });
      const { host } = await renderAgentic({
        awaitReady: false,
        durableSession: runningSession,
        getAgentSessionComputerOperationApproval: getApproval,
        streamAgentSession,
        onComputerOperationApprovalAttentionChange: attention,
      });
      await flushMicrotasks();
      await vi.advanceTimersByTimeAsync(0);
      await flushMicrotasks();

      const panel = host.querySelector<HTMLElement>(
        ".agentic-operation-approval:not([hidden])",
      );
      expect(panel?.textContent).toContain(
        "Computer-operation approval unavailable",
      );
      expect(attention.mock.calls.at(-1)?.[1]).toBe(true);
      expect(publishSnapshot).toBeDefined();

      await vi.advanceTimersByTimeAsync(500);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(2);

      publishSnapshot?.(terminalTurnWithStaleSummary);
      await flushMicrotasks();

      expect(host.textContent).toContain(
        "The bounded conversation context is unavailable.",
      );
      expect(panel?.hidden).toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).toBe(false);

      lateApproval.reject(new TypeError("late approval query failed"));
      await flushMicrotasks();
      expect(panel?.hidden).toBe(true);
      expect(attention.mock.calls.at(-1)?.[1]).toBe(false);

      await vi.advanceTimersByTimeAsync(1_000);
      await flushMicrotasks();
      expect(getApproval).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  test("reopens, prints through trusted browser chrome, and explicitly reuses a durable generated PDF", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a one-page PDF about John von Neumann."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"6".repeat(32)}`,
      versionId: `brane_${"7".repeat(32)}`,
      contentObjectId: "b".repeat(64),
      displayName: "john-von-neumann.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 4,
    } as const;
    const artifactSelector: ImportedLocalArtifact = {
      artifactId: artifact.artifactId,
      versionId: artifact.versionId,
      contentObjectId: artifact.contentObjectId,
      displayName: artifact.displayName,
      mediaType: artifact.mediaType,
      contentSizeBytes: artifact.contentSizeBytes,
    };
    const turn: AgentSessionTurn = {
      ...baseTurn,
      outputArtifacts: [artifact],
    };
    const content = new Blob(["%PDF-1.7"], { type: "application/pdf" });
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const replace = vi.fn();
    const close = vi.fn();
    const focus = vi.fn();
    const print = vi.fn();
    let loadListener: (() => void) | undefined;
    const previewWindow = {
      opener: window,
      close,
      focus,
      print,
      addEventListener: vi.fn((event: string, listener: () => void) => {
        if (event === "load") loadListener = listener;
      }),
      location: { replace },
    } as unknown as Window;
    const open = vi.spyOn(window, "open").mockReturnValue(previewWindow);
    const createObjectURL = vi
      .spyOn(URL, "createObjectURL")
      .mockReturnValue("blob:generated-pdf");
    const renderPdfPage = vi.fn(async (_options: unknown) => ({
      cssWidth: 612,
      cssHeight: 792,
      pixelWidth: 612,
      pixelHeight: 792,
    }));
    const destroyPdf = vi.fn(async () => undefined);
    pdfPreviewMocks.openLocalPdfPreview.mockResolvedValue({
      pageCount: 2,
      renderPage: renderPdfPage,
      destroy: destroyPdf,
    });

    try {
      const { host, operations } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionArtifactContent: getContent,
      });

      expect(host.textContent).toContain("Files created");
      expect(host.textContent).toContain("john-von-neumann.pdf");
      expect(host.textContent).toContain("application/pdf");

      queryButton(host, "Preview")?.click();
      await waitFor(() => getContent.mock.calls.length === 1);
      const dialog = host.querySelector<HTMLDialogElement>(
        ".agentic-artifact-dialog",
      );
      await waitFor(() => dialog?.open === true);
      expect(open).not.toHaveBeenCalled();
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact,
        }),
      );
      expect(createObjectURL).toHaveBeenCalledWith(content);
      const pdf = dialog?.querySelector<HTMLElement>(
        ".agentic-artifact-dialog__pdf",
      );
      await waitFor(() => pdf?.hidden === false);
      expect(pdf?.hidden).toBe(false);
      expect(pdf?.tagName).toBe("SECTION");
      expect(pdf?.querySelector("iframe, object, embed")).toBeNull();
      expect(pdfPreviewMocks.openLocalPdfPreview).toHaveBeenCalledWith(
        content,
        expect.objectContaining({ signal: expect.any(AbortSignal) }),
      );
      expect(renderPdfPage).toHaveBeenCalledWith(
        expect.objectContaining({
          pageNumber: 1,
          canvas: expect.any(HTMLCanvasElement),
          signal: expect.any(AbortSignal),
        }),
      );
      expect(pdf?.querySelector(".agentic-artifact-dialog__pdf-page")?.textContent)
        .toBe("Page 1 / 2");
      const previous = queryButton(pdf!, "Previous");
      const next = queryButton(pdf!, "Next");
      expect(previous?.disabled).toBe(true);
      expect(next?.disabled).toBe(false);
      next?.click();
      await waitFor(() => renderPdfPage.mock.calls.length === 2);
      expect(renderPdfPage.mock.calls[1]?.[0]).toEqual(
        expect.objectContaining({ pageNumber: 2 }),
      );
      expect(pdf?.querySelector(".agentic-artifact-dialog__pdf-page")?.textContent)
        .toBe("Page 2 / 2");
      const canvas = pdf?.querySelector<HTMLCanvasElement>(
        ".agentic-artifact-dialog__pdf-canvas",
      );
      expect(canvas?.getAttribute("role")).toBe("img");
      expect(canvas?.getAttribute("aria-label")).toBe(
        "Rendered PDF page 2 of 2 from john-von-neumann.pdf",
      );
      expect(queryButton(dialog!, "Download")?.disabled).toBe(false);
      expect(replace).not.toHaveBeenCalled();
      expect(close).not.toHaveBeenCalled();

      queryButton(host, "Print…")?.click();
      await waitFor(() => getContent.mock.calls.length === 2);
      expect(open).toHaveBeenCalledTimes(1);
      expect(open).toHaveBeenCalledWith("", "_blank");
      expect(previewWindow.opener).toBeNull();
      expect(queryButton(host, "Print…")?.dataset.uiTooltip).toContain(
        "Printing occurs only after you confirm it",
      );
      expect(print).not.toHaveBeenCalled();
      loadListener?.();
      expect(focus).toHaveBeenCalledTimes(1);
      expect(print).toHaveBeenCalledTimes(1);

      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const exclude = queryArtifactContextButton(
        host,
        "Don’t use in next prompt",
      );
      expect(exclude?.dataset.uiTooltip).toContain(
        "remains stored in this conversation",
      );
      expect(exclude?.textContent).toBe("");
      expect(exclude?.querySelector("svg")?.getAttribute("stroke")).toBe(
        "currentColor",
      );
      expect(exclude?.getAttribute("aria-pressed")).toBe("true");
      expect(
        vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.at(-1)?.[0]
          .selection.executionProfile,
      ).toBe(
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
      );

      exclude?.focus();
      exclude?.click();
      await waitFor(
        () => queryArtifactContextButton(host, "Use in next prompt") !== null,
      );
      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const attachmentStatus = host.querySelector<HTMLElement>(
        ".agentic-attachment-status",
      );
      expect(attachmentStatus?.dataset.visible).toBe("false");
      expect(attachmentStatus?.textContent).toBe(
        "File excluded from the next prompt.",
      );
      expect(document.activeElement).toBe(
        queryArtifactContextButton(host, "Use in next prompt"),
      );
      await waitFor(
        () =>
          vi.mocked(operations.inspectModelOnlyRunAuthority).mock.calls.at(-1)?.[0]
            .selection.executionProfile ===
          "agent.run.sequential.conversation_tools_trusted_host.v4",
      );
      queryArtifactContextButton(host, "Use in next prompt")?.click();
      await waitFor(
        () =>
          queryArtifactContextButton(host, "Don’t use in next prompt") !==
          null,
      );
      expect(host.querySelector(".agentic-attachment-item")).toBeNull();
      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Make the background black and the text white.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await waitFor(
        () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
      );
      expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith({
        sessionId: SESSION_ID,
        presetId: PRESET_ID,
        presetRevision: `rev_${"b".repeat(32)}`,
        sequentialPresetId: SEQUENTIAL_PRESET_ID,
        sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
        modelId: MODEL_ID,
        goalTextBlocks: ["Make the background black and the text white."],
        attachments: [artifactSelector],
        attachmentEgressConfirmed: true,
        signal: expect.any(AbortSignal),
      });
    } finally {
      open.mockRestore();
      createObjectURL.mockRestore();
    }
  });

  test("shows durable raster thumbnails and opens an exact image in a downloadable dialog", async () => {
    const baseTurn = completedSessionTurn(
      ["Inspect these images."],
      completedSubmission(),
    );
    const input = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      displayName: "reference.png",
      mediaType: "image/png",
      contentSizeBytes: 5,
    } as const;
    const output = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      displayName: "result.webp",
      mediaType: "image/webp",
      contentSizeBytes: 6,
    } as const;
    const turn: AgentSessionTurn = {
      ...baseTurn,
      attachments: [input],
      attachmentEgressConfirmed: true,
      outputArtifacts: [output],
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) =>
      new Blob(
        [artifact.versionId === input.versionId ? "input" : "output"],
        { type: artifact.mediaType },
      ),
    );
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const linkClick = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), turn),
        getAgentSessionArtifactContent: getContent,
      });

      await waitFor(() => getContent.mock.calls.length === 2);
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact: input,
        }),
      );
      expect(getContent).toHaveBeenCalledWith(
        expect.objectContaining({
          sessionId: SESSION_ID,
          turnId: turn.turnId,
          artifact: output,
        }),
      );
      expect(
        host.querySelectorAll<HTMLImageElement>(
          ".agentic-artifact-preview__image:not([hidden])",
        ),
      ).toHaveLength(2);

      const inputPreview = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: reference.png"]',
      );
      inputPreview?.focus();
      inputPreview?.click();
      const dialog = host.querySelector<HTMLDialogElement>(
        ".agentic-artifact-dialog",
      );
      await waitFor(() => dialog?.open === true);
      expect(dialog?.querySelector("h3")?.textContent).toBe("reference.png");
      expect(
        dialog?.querySelector<HTMLImageElement>(".agentic-artifact-dialog__image")
          ?.alt,
      ).toBe("reference.png");
      expect(dialog?.textContent).toContain("image/png");

      const download = queryButton(dialog!, "Download");
      download?.focus();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(
        dialog?.querySelector<HTMLElement>('.ui-tooltip[aria-hidden="false"]')
          ?.textContent,
      ).toBe("Download this exact file");
      download?.click();
      expect(linkClick).toHaveBeenCalledTimes(1);
      queryButton(host, "Refresh")?.click();
      await waitFor(() => {
        const candidate = host.querySelector<HTMLButtonElement>(
          'button[aria-label="Preview file: reference.png"]',
        );
        return candidate !== null && candidate !== inputPreview;
      });
      const replacementPreview = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: reference.png"]',
      );
      expect(inputPreview?.isConnected).toBe(false);
      queryButton(dialog!, "Close")?.click();
      expect(dialog?.open).toBe(false);
      expect(document.activeElement).toBe(replacementPreview);
      expect(getContent).toHaveBeenCalledTimes(2);
    } finally {
      linkClick.mockRestore();
    }
  });

  test("gives every conversation action a shared keyboard-accessible tooltip", async () => {
    const baseTurn = completedSessionTurn(["Create a PDF."], completedSubmission());
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      displayName: "result.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 4,
    } as const;
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
    });
    const actions = Array.from(
      host.querySelectorAll<HTMLButtonElement>(
        ".agentic-history button",
      ),
    );
    expect(actions.length).toBeGreaterThanOrEqual(5);
    for (const action of actions) {
      const label = action.dataset.uiTooltip;
      expect(label).toBeTruthy();
      expect(action.title).toBe("");
      action.focus();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(action.getAttribute("aria-describedby")).toBeTruthy();
      const tooltip = document.body.querySelector<HTMLElement>(
        '.ui-tooltip[aria-hidden="false"]',
      );
      expect(tooltip?.textContent).toBe(label);
      document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    }
  });

  test("ignores a stale image decode failure after switching to a newer preview", async () => {
    const baseTurn = completedSessionTurn(
      ["Create two artifacts."],
      completedSubmission(),
    );
    const imageArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      displayName: "preview.png",
      mediaType: "image/png",
      contentSizeBytes: 5,
    } as const;
    const textArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"f".repeat(32)}`,
      versionId: `brane_${"0".repeat(32)}`,
      contentObjectId: "8".repeat(64),
      displayName: "preview.html",
      mediaType: "text/html",
      contentSizeBytes: 11,
    } as const;
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [imageArtifact, textArtifact],
      }),
      getAgentSessionArtifactContent: vi.fn(async ({ artifact }) =>
        new Blob(
          [artifact.versionId === imageArtifact.versionId ? "image" : "<b>safe</b>"],
          { type: artifact.mediaType },
        ),
      ),
    });

    host.querySelector<HTMLButtonElement>(
      'button[aria-label="Preview file: preview.png"]',
    )?.click();
    const dialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-artifact-dialog[open]",
    );
    const image = dialog.querySelector<HTMLImageElement>(
      ".agentic-artifact-dialog__image",
    );
    await waitFor(() => image?.hidden === false);
    const staleError = image?.onerror;

    host.querySelector<HTMLButtonElement>(
      'button[aria-label="Preview file: preview.html"]',
    )?.click();
    await waitFor(
      () =>
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text")
          ?.textContent === "<b>safe</b>",
    );
    staleError?.call(image!, new Event("error"));

    expect(
      dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
        ?.hidden,
    ).toBe(false);
    expect(
      dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__fallback")
        ?.hidden,
    ).toBe(true);
  });

  test("renders active generated formats only as inert source text", async () => {
    const baseTurn = completedSessionTurn(
      ["Create an HTML artifact."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      displayName: "interactive.html",
      mediaType: "text/html",
      contentSizeBytes: 32,
    } as const;
    const source = "<script>window.hacked = true</script>\n<img src=x onerror=alert(1)>";
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => new Blob([source], { type: "text/html" }));
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
      getAgentSessionArtifactContent: getContent,
    });

    const card = host.querySelector<HTMLElement>(".agentic-output-artifact");
    expect(card?.querySelector(".agentic-artifact-preview")?.textContent).toBe(
      "HTML",
    );
    expect(queryButton(card!, "Download")).toBeDefined();
    queryButton(card!, "Preview")?.click();
    await waitFor(() => getContent.mock.calls.length === 1);
    const dialog = host.querySelector<HTMLDialogElement>(
      ".agentic-artifact-dialog",
    );
    await waitFor(
      () =>
        dialog?.querySelector<HTMLElement>(
          ".agentic-artifact-dialog__text",
        )?.textContent === source,
    );
    expect(dialog?.querySelector("script")).toBeNull();
    expect(
      dialog?.querySelector("img:not(.agentic-artifact-dialog__image)"),
    ).toBeNull();
    expect(
      dialog?.querySelector<HTMLImageElement>(".agentic-artifact-dialog__image")
        ?.hidden,
    ).toBe(true);
    expect(
      dialog?.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
        ?.hidden,
    ).toBe(false);
    const textViewport = dialog?.querySelector<HTMLElement>(
      ".agentic-artifact-dialog__text-viewport",
    );
    expect(textViewport?.tabIndex).toBe(0);
    expect(textViewport?.getAttribute("aria-label")).toContain("Scroll");
  });

  test("highlights and copies source while browsing unique conversation files", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a small source bundle."],
      completedSubmission(),
    );
    const sourceArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      displayName: "HELLO.CPP",
      mediaType: "text/x-c",
      contentSizeBytes: 31,
    } as const;
    const notesArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      displayName: "README.TXT",
      mediaType: "text/plain",
      contentSizeBytes: 18,
    } as const;
    const pdfArtifact = {
      position: 3,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      displayName: "manual.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 8,
    } as const;
    const source = "#include <iostream>\nint main() { return 0; }";
    const notes = "Build with BCC 5.02";
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) => {
      if (artifact.versionId === sourceArtifact.versionId) {
        return new Blob([source], { type: artifact.mediaType });
      }
      if (artifact.versionId === notesArtifact.versionId) {
        return new Blob([notes], { type: artifact.mediaType });
      }
      return new Blob(["%PDF-1.7"], { type: artifact.mediaType });
    });
    const renderPdfPage = vi.fn(async () => ({
      cssWidth: 612,
      cssHeight: 792,
      pixelWidth: 612,
      pixelHeight: 792,
    }));
    pdfPreviewMocks.openLocalPdfPreview.mockResolvedValue({
      pageCount: 2,
      renderPage: renderPdfPage,
      destroy: vi.fn(async () => undefined),
    });
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [sourceArtifact, notesArtifact, pdfArtifact],
        }),
        getAgentSessionArtifactContent: getContent,
      });

      const opener = host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: HELLO.CPP"]',
      );
      opener?.focus();
      opener?.click();
      const dialog = await waitForElement<HTMLDialogElement>(
        host,
        ".agentic-artifact-dialog[open]",
      );
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(
            ".agentic-artifact-dialog__text",
          )?.textContent === source,
      );
      const sourceCode = dialog.querySelector<HTMLElement>(
        ".agentic-artifact-dialog__text",
      );
      expect(sourceCode?.classList.contains("hljs")).toBe(true);
      expect(sourceCode?.classList.contains("language-cpp")).toBe(true);
      expect(sourceCode?.querySelector(".hljs-keyword")).not.toBeNull();
      expect(dialog.textContent).toContain("C++");
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 1 / 3");
      const previousFile = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Previous file"]',
      );
      const nextFile = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Next file"]',
      );
      expect(previousFile?.disabled).toBe(true);
      expect(nextFile?.disabled).toBe(false);

      const copy = dialog.querySelector<HTMLButtonElement>(
        'button[aria-label="Copy text preview from HELLO.CPP"]',
      );
      const textFrame = sourceCode?.closest(
        ".agentic-artifact-dialog__text-frame",
      );
      const textViewport = sourceCode?.closest(
        ".agentic-artifact-dialog__text-viewport",
      );
      expect(copy?.hidden).toBe(false);
      expect(textViewport?.parentElement).toBe(textFrame);
      expect(sourceCode?.parentElement).toBe(textViewport);
      expect(copy?.parentElement).toBe(textFrame);
      expect(
        copy?.closest(".agentic-artifact-dialog__text-viewport"),
      ).toBeNull();
      expect(copy?.classList.contains("ui-action")).toBe(true);
      expect(copy?.dataset.uiTooltip).toBe(
        "Copy text preview from HELLO.CPP",
      );
      expect(copy?.querySelector("svg")?.getAttribute("aria-hidden")).toBe(
        "true",
      );
      copy?.click();
      await waitFor(() => copy?.dataset.state === "done");
      expect(clipboardWrite).toHaveBeenCalledWith(source);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toBe("Copied the file preview text.");

      nextFile?.focus();
      nextFile?.click();
      await waitFor(() => dialog.querySelector("h3")?.textContent === "README.TXT");
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(
            ".agentic-artifact-dialog__text",
          )?.textContent === notes,
      );
      expect(
        dialog
          .querySelector(".agentic-artifact-dialog__text")
          ?.classList.contains("hljs"),
      ).toBe(false);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 2 / 3");

      nextFile?.focus();
      nextFile?.click();
      await waitFor(() => dialog.querySelector("h3")?.textContent === "manual.pdf");
      await waitFor(
        () =>
          dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__pdf")
            ?.hidden === false,
      );
      expect(
        dialog.querySelector<HTMLButtonElement>(
          ".agentic-artifact-dialog__copy",
        )?.hidden,
      ).toBe(true);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__file-position")
          ?.textContent,
      ).toBe("File 3 / 3");
      expect(nextFile?.disabled).toBe(true);
      expect(previousFile?.disabled).toBe(false);
      expect(document.activeElement).toBe(previousFile);
      expect(
        dialog.querySelector<HTMLButtonElement>(
          ".agentic-artifact-dialog__pdf-navigation",
        )?.getAttribute("aria-label"),
      ).not.toBe("Previous file");
      expect(renderPdfPage).toHaveBeenCalledWith(
        expect.objectContaining({ pageNumber: 1 }),
      );

      queryButton(dialog, "Close")?.click();
      expect(document.activeElement).toBe(opener);
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });

  test("does not apply stale clipboard feedback after file navigation", async () => {
    const baseTurn = completedSessionTurn(
      ["Create text and binary files."],
      completedSubmission(),
    );
    const textArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      displayName: "notes.md",
      mediaType: "text/markdown",
      contentSizeBytes: 7,
    } as const;
    const binaryArtifact = {
      position: 2,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      displayName: "payload.bin",
      mediaType: "application/octet-stream",
      contentSizeBytes: 3,
    } as const;
    const clipboard = deferred<void>();
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: vi.fn(() => clipboard.promise) },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [textArtifact, binaryArtifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async ({ artifact }) =>
          artifact.versionId === textArtifact.versionId
            ? new Blob(["# Notes"], { type: artifact.mediaType })
            : new Blob([new Uint8Array([0, 1, 2])], {
                type: artifact.mediaType,
              }),
        ),
      });
      host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: notes.md"]',
      )?.click();
      const dialog = await waitForElement<HTMLDialogElement>(
        host,
        ".agentic-artifact-dialog[open]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy text preview from notes.md"]',
      );
      copy.click();
      await waitFor(() => copy.dataset.state === "working");
      dialog
        .querySelector<HTMLButtonElement>('button[aria-label="Next file"]')
        ?.click();
      await waitFor(() => dialog.querySelector("h3")?.textContent === "payload.bin");
      clipboard.resolve();
      await clipboard.promise;
      await new Promise((resolve) => window.setTimeout(resolve, 0));

      expect(copy.hidden).toBe(true);
      expect(copy.dataset.state).toBeUndefined();
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toBe("");
      expect(dialog.textContent).toContain(
        "No inline preview is available for this format.",
      );
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });

  test("keeps legacy text copying inside the modal and restores focus", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a text file."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      displayName: "legacy.txt",
      mediaType: "text/plain",
      contentSizeBytes: 6,
    } as const;
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    const execCommandDescriptor = Object.getOwnPropertyDescriptor(
      document,
      "execCommand",
    );
    Reflect.deleteProperty(navigator, "clipboard");
    let dialog: HTMLDialogElement | undefined;
    const execCommand = vi.fn(() => {
      const field = dialog?.querySelector<HTMLTextAreaElement>("textarea");
      return field?.value === "legacy";
    });
    Object.defineProperty(document, "execCommand", {
      configurable: true,
      value: execCommand,
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const rendered = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () =>
          new Blob(["legacy"], { type: artifact.mediaType }),
        ),
      });
      rendered.host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: legacy.txt"]',
      )?.click();
      dialog = await waitForElement<HTMLDialogElement>(
        rendered.host,
        ".agentic-artifact-dialog[open]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy text preview from legacy.txt"]',
      );
      await waitFor(() => copy.disabled === false);
      copy.focus();
      copy.click();
      await waitFor(() => copy.dataset.state === "done");

      expect(execCommand).toHaveBeenCalledWith("copy");
      expect(document.activeElement).toBe(copy);
      expect(dialog.querySelector("textarea")).toBeNull();
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
      restoreProperty(document, "execCommand", execCommandDescriptor);
    }
  });

  test("copies only the honestly labeled bounded text when a preview is truncated", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a long log."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      displayName: "long.log",
      mediaType: "text/plain",
      contentSizeBytes: 40_000,
    } as const;
    const lines = Array.from({ length: 4_002 }, (_, index) => `line ${index + 1}`);
    const source = lines.join("\n");
    const visiblePreview = lines.slice(0, 4_000).join("\n");
    const clipboardWrite = vi.fn(async (_text: string) => undefined);
    const clipboardDescriptor = Object.getOwnPropertyDescriptor(
      navigator,
      "clipboard",
    );
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: clipboardWrite },
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);

    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () =>
          new Blob([source], { type: artifact.mediaType }),
        ),
      });
      host.querySelector<HTMLButtonElement>(
        'button[aria-label="Preview file: long.log"]',
      )?.click();
      const dialog = await waitForElement<HTMLDialogElement>(
        host,
        ".agentic-artifact-dialog[open]",
      );
      const copy = await waitForElement<HTMLButtonElement>(
        dialog,
        'button[aria-label="Copy visible preview text from long.log"]',
      );
      await waitFor(() => copy.disabled === false);
      expect(copy.dataset.uiTooltip).toContain(
        "the full file is not loaded in this preview",
      );
      expect(
        dialog.querySelector(".agentic-artifact-dialog__text")?.textContent,
      ).toBe(visiblePreview);
      copy.click();
      await waitFor(() => copy.dataset.state === "done");

      expect(clipboardWrite).toHaveBeenCalledWith(visiblePreview);
      expect(
        dialog.querySelector(".agentic-artifact-dialog__copy-status")
          ?.textContent,
      ).toContain("visible preview text");
    } finally {
      restoreProperty(navigator, "clipboard", clipboardDescriptor);
    }
  });

  test("keeps exact download available when a claimed PDF fails its mismatch gate", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a PDF."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      displayName: "mismatched.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 20,
    } as const;
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: [artifact],
      }),
      getAgentSessionArtifactContent: vi.fn(async () =>
        new Blob(["<html>not PDF</html>"], { type: "application/pdf" }),
      ),
    });

    queryButton(host, "Preview")?.click();
    const dialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-artifact-dialog[open]",
    );
    await waitFor(() =>
      dialog.textContent?.includes("does not contain a recognizable PDF"),
    );
    expect(pdfPreviewMocks.openLocalPdfPreview).not.toHaveBeenCalled();
    expect(queryButton(dialog, "Download")?.disabled).toBe(false);
    expect(dialog.querySelector("iframe, object, embed")).toBeNull();
  });

  test("offers exact download from the preview panel for an unsupported binary", async () => {
    const baseTurn = completedSessionTurn(
      ["Create a binary artifact."],
      completedSubmission(),
    );
    const artifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: baseTurn.turnId,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      displayName: "payload.bin",
      mediaType: "application/octet-stream",
      contentSizeBytes: 3,
    } as const;
    const content = new Blob([new Uint8Array([0, 1, 2])], {
      type: artifact.mediaType,
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const linkClick = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), {
          ...baseTurn,
          outputArtifacts: [artifact],
        }),
        getAgentSessionArtifactContent: vi.fn(async () => content),
      });

      queryButton(host, "Preview")?.click();
      const dialog = await waitForElement<HTMLDialogElement>(
        host,
        ".agentic-artifact-dialog[open]",
      );
      await waitFor(() => queryButton(dialog, "Download")?.disabled === false);
      expect(dialog.textContent).toContain(
        "No inline preview is available for this format.",
      );
      expect(
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__fallback")
          ?.hidden,
      ).toBe(false);
      expect(
        dialog.querySelector<HTMLIFrameElement>(".agentic-artifact-dialog__pdf")
          ?.hidden,
      ).toBe(true);
      expect(
        dialog.querySelector<HTMLElement>(".agentic-artifact-dialog__text-frame")
          ?.hidden,
      ).toBe(true);
      queryButton(dialog, "Download")?.click();
      expect(linkClick).toHaveBeenCalledTimes(1);
    } finally {
      linkClick.mockRestore();
    }
  });

  test("publishes spatial metadata only for durable message content", async () => {
    const completed = completedSessionTurn(
      ["A durable user message."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const pending = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
    });

    expect(
      pending.host.querySelector<HTMLElement>(
        ".agentic-session-message--user",
      )?.dataset.spatialId,
    ).toBe(running.submittedMessageId);
    expect(
      pending.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();

    await disposeRenderedAgenticViews();
    document.body.replaceChildren();
    const unreadable = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...completed,
        outputTextBlocks: ["  "],
      }),
    });
    expect(
      unreadable.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();

    await disposeRenderedAgenticViews();
    document.body.replaceChildren();
    const durable = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), completed),
    });
    expect(
      durable.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBe(completed.outputMessageId);
  });

  test("does not expose a relevance query focus for an empty conversation", async () => {
    const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: emptySession(),
      querySpatialSemanticNeighborhood: query,
    });
    const surface = getSpatialSurface();
    expect(surface.getSemanticFocus?.()).toBeUndefined();
    expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
    expect(query).not.toHaveBeenCalled();
  });

  test("advances the whole-conversation semantic fence when a new turn completes", async () => {
    const first = completedSessionTurn(
      ["A durable first topic."],
      completedSubmission(),
    );
    const secondRunning: AgentSessionTurn = {
      ...first,
      turnId: "4bbbbbbb-0000-4000-8000-000000000004",
      submittedMessageId: "5bbbbbbb-0000-4000-8000-000000000005",
      outputMessageId: null,
      submittedTextBlocks: ["A second topic is running."],
      outputTextBlocks: [],
      state: "running",
      revision: 2,
      latestEventSequence: first.latestEventSequence + 8,
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const secondCompleted: AgentSessionTurn = {
      ...secondRunning,
      outputMessageId: "6bbbbbbb-0000-4000-8000-000000000006",
      outputTextBlocks: ["The second topic completed."],
      state: "completed",
      revision: 3,
      latestEventSequence: first.latestEventSequence + 10,
      reasonCode: "completed",
      reason: "The bounded model call completed.",
      terminalAt: "2026-08-22T10:02:02.000Z",
    };
    const viewWithTurns = (
      turns: readonly AgentSessionTurn[],
    ): AgentSessionView => {
      const latest = turns.at(-1)!;
      const active = latest.state === "running" ? latest : undefined;
      return {
        summary: {
          ...emptySession().summary,
          title: turns[0]?.submittedTextBlocks[0] ?? "Conversation",
          updatedAt: latest.updatedAt,
          turnCount: turns.length,
          latestTurnId: latest.turnId,
          latestTurnState: latest.state,
          activeTurnId: active?.turnId ?? null,
          activeTurnState: active === undefined ? null : "running",
        },
        turns,
        hasMore: false,
        nextCursor: null,
      };
    };
    let publish: ((snapshot: AgentSessionView) => void) | undefined;
    const stream = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publish = onSnapshot;
      await waitForAbort(signal);
    });
    const { getSpatialSurface } = await renderAgentic({
      durableSession: viewWithTurns([first]),
      streamAgentSession: stream,
    });
    const surface = getSpatialSurface();
    await waitFor(() => publish !== undefined);

    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      conversationRevision: first.latestEventSequence,
    });

    publish?.(viewWithTurns([first, secondRunning]));
    await waitFor(() => surface.getItems().some(
      (item) => item.braneId === secondRunning.submittedMessageId,
    ));
    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      conversationRevision: first.latestEventSequence,
    });

    publish?.(viewWithTurns([first, secondCompleted]));
    await waitFor(() =>
      surface.getSemanticFocus?.()?.conversationRevision ===
        secondCompleted.latestEventSequence
    );
    expect(surface.getSemanticFocus?.()).toEqual({
      sessionId: SESSION_ID,
      sourceTitle: first.submittedTextBlocks[0],
      conversationRevision: secondCompleted.latestEventSequence,
    });
  });

  test("resolves bounded message presentations for exact current user and image-only assistant messages", async () => {
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        readonly root = null;
        readonly rootMargin = "";
        readonly thresholds: readonly number[] = [];
        disconnect(): void {}
        observe(): void {}
        takeRecords(): readonly IntersectionObserverEntry[] { return []; }
        unobserve(): void {}
      },
    );
    const base = completedSessionTurn([], completedSubmission());
    const userContent = new Blob(["user"], { type: "image/png" });
    const assistantContent = new Blob(["answer"], { type: "image/webp" });
    const unsafeContent = new Blob(["<svg/>"], { type: "image/svg+xml" });
    const parameterizedContent = new Blob(["png"], {
      type: "image/png; charset=binary",
    });
    const userImage: ImportedLocalArtifact & { readonly position: number } = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      contentSizeBytes: userContent.size,
      displayName: "question.png",
      mediaType: userContent.type,
    };
    const unsafeImage: ImportedLocalArtifact & { readonly position: number } = {
      position: 2,
      artifactId: `brane_${"3".repeat(32)}`,
      versionId: `brane_${"4".repeat(32)}`,
      contentObjectId: "2".repeat(64),
      contentSizeBytes: unsafeContent.size,
      displayName: "unsafe.svg",
      mediaType: unsafeContent.type,
    };
    const parameterizedImage: ImportedLocalArtifact & {
      readonly position: number;
    } = {
      position: 3,
      artifactId: `brane_${"b".repeat(32)}`,
      versionId: `brane_${"c".repeat(32)}`,
      contentObjectId: "6".repeat(64),
      contentSizeBytes: parameterizedContent.size,
      displayName: "parameterized.png",
      mediaType: parameterizedContent.type,
    };
    const assistantImage = {
      position: 1,
      artifactId: `brane_${"5".repeat(32)}`,
      versionId: `brane_${"6".repeat(32)}`,
      contentObjectId: "3".repeat(64),
      contentSizeBytes: assistantContent.size,
      displayName: "answer.webp",
      mediaType: assistantContent.type,
      sessionId: SESSION_ID,
      turnId: base.turnId,
    };
    const turn: AgentSessionTurn = {
      ...base,
      submittedTextBlocks: [],
      attachments: [userImage, unsafeImage, parameterizedImage],
      outputTextBlocks: [],
      outputArtifacts: [assistantImage],
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async ({ artifact }) =>
      artifact.versionId === userImage.versionId
        ? userContent
        : assistantContent,
    );
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => turn);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const items = surface.getItems();
    const user = items.find((item) => item.braneId === turn.submittedMessageId);
    const assistant = items.find(
      (item) => item.braneId === turn.outputMessageId,
    );

    expect(surface.apiVersion).toBe(3);
    expect(user?.target).toBeDefined();
    expect(assistant?.target).toBeDefined();
    const userPresentation = await surface.resolveMessagePresentation({
      target: user!.target!,
      sourceRevision: user!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
    });
    const assistantPresentation = await surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
      maxItems: 1,
    });

    expect(userPresentation).toEqual({
      files: [userImage, unsafeImage, parameterizedImage].map((artifact) => ({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
      })),
      media: [
        {
          versionId: userImage.versionId,
          displayName: userImage.displayName,
          mediaType: userImage.mediaType,
          contentSizeBytes: userImage.contentSizeBytes,
          content: userContent,
        },
      ],
    });
    expect(assistantPresentation).toEqual({
      files: [
        {
          versionId: assistantImage.versionId,
          displayName: assistantImage.displayName,
          mediaType: assistantImage.mediaType,
        },
      ],
      media: [
        {
          versionId: assistantImage.versionId,
          displayName: assistantImage.displayName,
          mediaType: assistantImage.mediaType,
          contentSizeBytes: assistantImage.contentSizeBytes,
          content: assistantContent,
        },
      ],
    });
    expect(userPresentation.media[0]).not.toHaveProperty("contentObjectId");
    expect(getTurn).toHaveBeenCalledTimes(2);
    expect(getContent).toHaveBeenNthCalledWith(1, {
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      artifact: userImage,
      signal: expect.any(AbortSignal),
    });
    expect(getContent).toHaveBeenNthCalledWith(2, {
      sessionId: SESSION_ID,
      turnId: turn.turnId,
      artifact: assistantImage,
      signal: expect.any(AbortSignal),
    });
  });

  test("releases six safe raster previews from one exact assistant message", async () => {
    const base = completedSessionTurn(
      ["Create six reference images."],
      completedSubmission(),
    );
    const content = new Blob(["image"], { type: "image/png" });
    const versionCharacters = ["a", "b", "c", "d", "e", "f"] as const;
    const images = versionCharacters.map((character, index) => ({
      position: index + 1,
      artifactId: `brane_${String(index + 1).repeat(32)}`,
      versionId: `brane_${character.repeat(32)}`,
      contentObjectId: String(index + 1).repeat(64),
      contentSizeBytes: content.size,
      displayName: `reference-${index + 1}.png`,
      mediaType: content.type,
      sessionId: SESSION_ID,
      turnId: base.turnId,
    }));
    const turn: AgentSessionTurn = {
      ...base,
      outputArtifacts: images,
    };
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: vi.fn(async () => turn),
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const assistant = surface.getItems().find(
      (item) => item.braneId === turn.outputMessageId,
    );

    const presentation = await surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 12 * 1024 * 1024,
    });

    expect(presentation.files).toHaveLength(6);
    expect(presentation.media).toHaveLength(6);
    expect(presentation.media.map((item) => item.displayName)).toEqual(
      images.map((image) => image.displayName),
    );
    expect(getContent).toHaveBeenCalledTimes(6);
  });

  test("re-reads exact current descriptor-only assistant output without reading file bytes", async () => {
    const base = completedSessionTurn(["Create a report."], completedSubmission());
    const report = {
      position: 1,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      contentSizeBytes: 2_048,
      displayName: "report.pdf",
      mediaType: "application/pdf",
      sessionId: SESSION_ID,
      turnId: base.turnId,
    };
    const turn: AgentSessionTurn = {
      ...base,
      outputTextBlocks: [],
      outputArtifacts: [report],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => turn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    const assistant = surface.getItems().find(
      (item) => item.braneId === turn.outputMessageId,
    );

    await expect(surface.resolveMessagePresentation({
      target: assistant!.target!,
      sourceRevision: assistant!.sourceRevision,
      maxContentBytes: 0,
      maxItems: 0,
    })).resolves.toEqual({
      files: [{
        versionId: report.versionId,
        displayName: report.displayName,
        mediaType: report.mediaType,
      }],
      media: [],
    });
    expect(getTurn).toHaveBeenCalledOnce();
    expect(getContent).not.toHaveBeenCalled();
  });

  test("excludes inherited current-user attachments before an exact turn read", async () => {
    const base = completedSessionTurn(["First message."], completedSubmission());
    const attachment: ImportedLocalArtifact & { readonly position: number } = {
      position: 1,
      artifactId: `brane_${"f".repeat(32)}`,
      versionId: `brane_${"1".repeat(32)}`,
      contentObjectId: "8".repeat(64),
      contentSizeBytes: 512,
      displayName: "context.pdf",
      mediaType: "application/pdf",
    };
    const first: AgentSessionTurn = {
      ...base,
      attachments: [attachment],
    };
    const second: AgentSessionTurn = {
      ...base,
      turnId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedMessageId: "8aaaaaaa-0000-4000-8000-000000000008",
      outputMessageId: "9aaaaaaa-0000-4000-8000-000000000009",
      submittedTextBlocks: ["Follow-up message."],
      attachments: [attachment],
      acceptedEventSequence: first.acceptedEventSequence + 10,
      latestEventSequence: first.latestEventSequence + 10,
      createdAt: "2026-08-22T10:02:00.000Z",
      updatedAt: "2026-08-22T10:02:02.000Z",
      startedAt: "2026-08-22T10:02:01.000Z",
      terminalAt: "2026-08-22T10:02:02.000Z",
    };
    const empty = emptySession();
    const view: AgentSessionView = {
      summary: {
        ...empty.summary,
        title: "First message.",
        updatedAt: second.updatedAt,
        turnCount: 2,
        latestTurnId: second.turnId,
        latestTurnState: second.state,
      },
      turns: [first, second],
      hasMore: false,
      nextCursor: null,
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => second);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: view,
      getAgentSessionTurn: getTurn,
    });
    const surface = getSpatialSurface();
    const laterUser = surface.getItems().find(
      (item) => item.braneId === second.submittedMessageId,
    );

    await expect(surface.resolveMessagePresentation({
      target: laterUser!.target!,
      sourceRevision: laterUser!.sourceRevision,
      maxContentBytes: 0,
      maxItems: 0,
    })).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).not.toHaveBeenCalled();
  });

  test("fences current message media by the exact turn revision as output arrives", async () => {
    const initialTurn = completedSessionTurn(
      ["Create an image."],
      completedSubmission(),
    );
    const initialSession = sessionWithTurn(emptySession(), initialTurn);
    const content = new Blob(["later-image"], { type: "image/png" });
    const image = {
      position: 1,
      artifactId: `brane_${"9".repeat(32)}`,
      versionId: `brane_${"a".repeat(32)}`,
      contentObjectId: "5".repeat(64),
      contentSizeBytes: content.size,
      displayName: "later.png",
      mediaType: content.type,
      sessionId: SESSION_ID,
      turnId: initialTurn.turnId,
    };
    const revisedTurn: AgentSessionTurn = {
      ...initialTurn,
      revision: initialTurn.revision + 1,
      outputArtifacts: [image],
      latestEventSequence: initialTurn.latestEventSequence + 1,
      updatedAt: "2026-08-22T10:01:03.000Z",
    };
    let exactTurn = initialTurn;
    let publish: ((snapshot: AgentSessionView) => void) | undefined;
    const stream = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publish = onSnapshot;
      await waitForAbort(signal);
    });
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: initialSession,
      streamAgentSession: stream,
      getAgentSessionTurn: vi.fn(async () => exactTurn),
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(() => publish !== undefined);
    const initialItem = surface
      .getItems()
      .find((item) => item.braneId === initialTurn.outputMessageId)!;

    expect(initialItem.sourceRevision).toBe(initialTurn.revision);
    await expect(
      surface.resolveMessagePresentation({
        target: initialItem.target!,
        sourceRevision: initialItem.sourceRevision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getContent).not.toHaveBeenCalled();

    exactTurn = revisedTurn;
    publish?.(sessionWithTurn(emptySession(), revisedTurn));
    await waitFor(
      () =>
        surface
          .getItems()
          .find((item) => item.braneId === revisedTurn.outputMessageId)
          ?.sourceRevision === revisedTurn.revision,
    );
    const revisedItem = surface
      .getItems()
      .find((item) => item.braneId === revisedTurn.outputMessageId)!;
    await expect(
      surface.resolveMessagePresentation({
        target: revisedItem.target!,
        sourceRevision: revisedItem.sourceRevision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({
      files: [
        {
          versionId: image.versionId,
          displayName: image.displayName,
          mediaType: image.mediaType,
        },
      ],
      media: [
        {
          versionId: image.versionId,
          displayName: image.displayName,
          mediaType: image.mediaType,
          contentSizeBytes: image.contentSizeBytes,
          content,
        },
      ],
    });
    const contentReadsAtCurrentRevision = getContent.mock.calls.length;
    expect(contentReadsAtCurrentRevision).toBeGreaterThanOrEqual(1);
    await expect(
      surface.resolveMessagePresentation({
        target: revisedItem.target!,
        sourceRevision: initialTurn.revision,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getContent).toHaveBeenCalledTimes(contentReadsAtCurrentRevision);
  });

  test("resolves bounded related assistant presentations only through the current exact neighborhood target and watermark", async () => {
    const focusTurn = completedSessionTurn(
      ["Find the earlier diagram."],
      completedSubmission(),
    );
    const relatedSessionId = "3bbbbbbb-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const content = new Blob(["related"], { type: "image/jpeg" });
    const image = {
      position: 7,
      artifactId: `brane_${"7".repeat(32)}`,
      versionId: `brane_${"8".repeat(32)}`,
      contentObjectId: "4".repeat(64),
      contentSizeBytes: content.size,
      displayName: "related.jpg",
      mediaType: content.type,
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    };
    const descriptorOnlyOutputs = Array.from({ length: 6 }, (_, index) => ({
      position: index + 1,
      artifactId: `brane_${String(index + 10).padStart(32, "0")}`,
      versionId: `brane_${String(index + 20).padStart(32, "0")}`,
      contentObjectId: String(index + 1).repeat(64),
      contentSizeBytes: 1,
      displayName: `related-${index + 1}.pdf`,
      mediaType: "application/pdf",
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    }));
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      outputArtifacts: [
        ...descriptorOnlyOutputs,
        image,
        { ...image, position: 8 },
      ],
    };
    const sourceWatermark = 41;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.outputMessageId!,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "assistant",
          title: "Assistant",
          summary: "The earlier diagram.",
          createdAt: exactTurn.updatedAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );
    const target = {
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    };
    const expectedFiles = [image, ...descriptorOnlyOutputs.slice(0, 5)].map(
      (artifact) => ({
        versionId: artifact.versionId,
        displayName: artifact.displayName,
        mediaType: artifact.mediaType,
      }),
    );

    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark: sourceWatermark - 1,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).not.toHaveBeenCalled();

    const presentation = await surface.resolveMessagePresentation({
      target,
      sourceWatermark,
      maxContentBytes: 12 * 1024 * 1024,
    });
    expect(presentation).toEqual({
      files: expectedFiles,
      media: [
        {
          versionId: image.versionId,
          displayName: image.displayName,
          mediaType: image.mediaType,
          contentSizeBytes: image.contentSizeBytes,
          content,
        },
      ],
    });
    expect(presentation.files).toHaveLength(6);
    for (const file of presentation.files) {
      expect(file).not.toHaveProperty("artifactId");
      expect(file).not.toHaveProperty("contentObjectId");
      expect(file).not.toHaveProperty("contentSizeBytes");
      expect(file).not.toHaveProperty("content");
    }
    expect(getTurn).toHaveBeenCalledTimes(1);
    expect(getTurn).toHaveBeenCalledWith({
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      signal: expect.any(AbortSignal),
    });
    expect(getContent).toHaveBeenCalledTimes(1);
    expect(getContent).toHaveBeenCalledWith({
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      artifact: image,
      signal: expect.any(AbortSignal),
    });
  });

  test("excludes inherited cross-session user attachments from message presentations", async () => {
    const focusTurn = completedSessionTurn(
      ["Find the earlier image."],
      completedSubmission(),
    );
    const relatedSessionId = "3ddddddd-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4ddddddd-0000-4000-8000-000000000004",
      "5ddddddd-0000-4000-8000-000000000005",
      "6ddddddd-0000-4000-8000-000000000006",
    );
    const content = new Blob(["inherited"], { type: "image/png" });
    const inheritedImage: ImportedLocalArtifact & {
      readonly position: number;
    } = {
      position: 1,
      artifactId: `brane_${"d".repeat(32)}`,
      versionId: `brane_${"e".repeat(32)}`,
      contentObjectId: "7".repeat(64),
      contentSizeBytes: content.size,
      displayName: "earlier.png",
      mediaType: content.type,
    };
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      attachments: [inheritedImage],
    };
    const sourceWatermark = 44;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.submittedMessageId,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "user",
          title: "You",
          summary: "A later message retaining earlier context.",
          createdAt: exactTurn.createdAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >(async () => content);
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    await expect(
      surface.resolveMessagePresentation({
        target: {
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          messageBraneId: exactTurn.submittedMessageId,
        },
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(getTurn).not.toHaveBeenCalled();
    expect(getContent).not.toHaveBeenCalled();
  });

  test("discards cross-session presentation descriptors when their projection becomes stale", async () => {
    const focusTurn = completedSessionTurn(["Find media."], completedSubmission());
    const relatedSessionId = "3ccccccc-0000-4000-8000-000000000003";
    const relatedTurn = completedTurnForSession(
      relatedSessionId,
      "4ccccccc-0000-4000-8000-000000000004",
      "5ccccccc-0000-4000-8000-000000000005",
      "6ccccccc-0000-4000-8000-000000000006",
    );
    const file = {
      position: 1,
      artifactId: `brane_${"1".repeat(32)}`,
      versionId: `brane_${"2".repeat(32)}`,
      contentObjectId: "1".repeat(64),
      contentSizeBytes: 4,
      displayName: "related.txt",
      mediaType: "text/plain",
      sessionId: relatedSessionId,
      turnId: relatedTurn.turnId,
    };
    const exactTurn: AgentSessionTurn = {
      ...relatedTurn,
      outputArtifacts: [file],
    };
    const sourceWatermark = 51;
    const projection: SpatialSemanticNeighborhood = {
      ...semanticNeighborhood(SESSION_ID, sourceWatermark),
      state: "ready",
      focusTurnId: focusTurn.turnId,
      nodes: [
        {
          braneId: exactTurn.outputMessageId!,
          sessionId: relatedSessionId,
          turnId: exactTurn.turnId,
          role: "assistant",
          title: "Assistant",
          summary: "Related response.",
          createdAt: exactTurn.updatedAt,
          sourceEventSequence: exactTurn.latestEventSequence,
          isFocus: false,
        },
      ],
    };
    let invalidate:
      | ((observation: "changed" | "unavailable" | "recovered") => void)
      | undefined;
    const getTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    const getContent = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionArtifactContent"]>
    >();
    const { getSpatialSurface } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), focusTurn),
      querySpatialSemanticNeighborhood: vi.fn(async () => projection),
      getAgentSessionTurn: getTurn,
      getAgentSessionArtifactContent: getContent,
      subscribeSpatialCandidateCorpusInvalidation(listener) {
        invalidate = listener;
        return { dispose: () => (invalidate = undefined) };
      },
    });
    const surface = getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );
    const target = {
      sessionId: relatedSessionId,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    };

    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({
      files: [
        {
          versionId: file.versionId,
          displayName: file.displayName,
          mediaType: file.mediaType,
        },
      ],
      media: [],
    });
    expect(getTurn).toHaveBeenCalledTimes(1);
    expect(getContent).not.toHaveBeenCalled();

    getTurn.mockImplementationOnce(async () => {
      invalidate?.("unavailable");
      return exactTurn;
    });
    await expect(
      surface.resolveMessagePresentation({
        target,
        sourceWatermark,
        maxContentBytes: 12 * 1024 * 1024,
      }),
    ).resolves.toEqual({ files: [], media: [] });
    expect(surface.getSemanticNeighborhoodFreshness()).toBe("degraded");
    expect(getTurn).toHaveBeenCalledTimes(2);
    expect(getContent).not.toHaveBeenCalled();
  });

  test("materializes an exact semantic target omitted from the bounded 20-page transcript", async () => {
    const ordinaryTurn = completedTurnForSession(
      SESSION_ID,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const exactTurn: AgentSessionTurn = {
      ...completedTurnForSession(
        SESSION_ID,
        "4ccccccc-0000-4000-8000-000000000004",
        "5ccccccc-0000-4000-8000-000000000005",
        "6ccccccc-0000-4000-8000-000000000006",
      ),
      submittedTextBlocks: ["Find the exact bounded-away turn."],
      outputTextBlocks: ["This exact turn was outside the ordinary page window."],
      acceptedEventSequence: 2_501,
      latestEventSequence: 2_502,
    };
    const boundedSession: AgentSessionView = {
      ...sessionWithTurn(emptySession(), ordinaryTurn),
      summary: {
        ...sessionWithTurn(emptySession(), ordinaryTurn).summary,
        turnCount: 2_501,
      },
      hasMore: true,
      nextCursor: 2_000,
    };
    const getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ afterSequence }) => ({
      summary: boundedSession.summary,
      turns: afterSequence === undefined ? [ordinaryTurn] : [],
      hasMore: true,
      nextCursor: (afterSequence ?? 0) + 100,
    }));
    const getAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSessionTurn"]>
    >(async () => exactTurn);
    let navigate:
      | ((target: SpatialSemanticNavigationTarget) => void | Promise<void>)
      | undefined;
    const subscribeSemanticNavigationTargets = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeSemanticNavigationTargets"]>
    >((_viewId, listener) => {
      navigate = listener;
      return { dispose: () => (navigate = undefined) };
    });
    const { host } = await renderAgentic({
      durableSession: boundedSession,
      getAgentSession,
      getAgentSessionTurn,
      subscribeSemanticNavigationTargets,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 20);
    expect(
      host.querySelector(`[data-spatial-id="${exactTurn.outputMessageId}"]`),
    ).toBeNull();
    expect(navigate).toBeDefined();

    await navigate?.({
      sessionId: SESSION_ID,
      turnId: exactTurn.turnId,
      messageBraneId: exactTurn.outputMessageId!,
    });

    const exactMessage = await waitForElement<HTMLElement>(
      host,
      `[data-spatial-id="${exactTurn.outputMessageId}"]`,
    );
    expect(exactMessage.dataset.spatialTurnId).toBe(exactTurn.turnId);
    expect(exactMessage.textContent).toContain(
      "This exact turn was outside the ordinary page window.",
    );
    expect(getAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: exactTurn.turnId,
      signal: expect.any(AbortSignal),
    });
    expect(subscribeSemanticNavigationTargets).toHaveBeenCalledWith(
      "2aaaaaaa-0000-0000-8000-000000000002",
      expect.any(Function),
    );
  });

  test("refreshes session A's semantic neighborhood when session B completes without reloading A", async () => {
    const sessionA = sessionWithTurn(
      emptySessionFor(SESSION_ID),
      completedTurnForSession(
        SESSION_ID,
        "4aaaaaaa-0000-4000-8000-000000000004",
        "5aaaaaaa-0000-4000-8000-000000000005",
        "6aaaaaaa-0000-4000-8000-000000000006",
      ),
    );
    const sessionBId = "3bbbbbbb-0000-4000-8000-000000000003";
    const completedB = completedTurnForSession(
      sessionBId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const runningB: AgentSessionTurn = {
      ...completedB,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const sessionBRunning = sessionWithTurn(
      emptySessionFor(sessionBId),
      runningB,
    );
    const sessionBCompleted = sessionWithTurn(
      emptySessionFor(sessionBId),
      completedB,
    );
    const getSessionA = vi.fn(async () => sessionA);
    const querySessionA = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(SESSION_ID, 1));
    let publishSessionB: ((snapshot: AgentSessionView) => void) | undefined;
    const streamSessionB = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, signal }) => {
      publishSessionB = onSnapshot;
      await waitForAbort(signal);
    });
    const operationsA = testSessionOperations(sessionA, {
      getAgentSession: getSessionA,
      querySpatialSemanticNeighborhood: querySessionA,
    });
    const operationsB = testSessionOperations(sessionBRunning, {
      streamAgentSession: streamSessionB,
      querySpatialSemanticNeighborhood: vi.fn(async () =>
        semanticNeighborhood(sessionBId, 1),
      ),
    });
    const viewAId = "2aaaaaaa-0000-4000-8000-000000000002";
    const viewBId = "2bbbbbbb-0000-4000-8000-000000000002";
    const commands = testHostOperations(
      [sessionA.summary, sessionBRunning.summary],
      new Map([
        [viewAId, operationsA],
        [viewBId, operationsB],
      ]),
    );
    const moduleRuntime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    }).activate(moduleContext());
    disposers.push(moduleRuntime);

    const controllerA = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      viewContext(
        { schemaVersion: 1, sessionId: SESSION_ID },
        viewAId,
      ),
    );
    const controllerB = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      viewContext(
        { schemaVersion: 1, sessionId: sessionBId },
        viewBId,
      ),
    );
    disposers.push(controllerA, controllerB);
    const hostA = document.createElement("div");
    const hostB = document.createElement("div");
    document.body.append(hostA, hostB);
    const mountedA = await controllerA.mount(
      hostA,
      viewContext({ schemaVersion: 1, sessionId: SESSION_ID }, viewAId),
    );
    const mountedB = await controllerB.mount(
      hostB,
      viewContext({ schemaVersion: 1, sessionId: sessionBId }, viewBId),
    );
    if (mountedA !== undefined) disposers.push(mountedA);
    if (mountedB !== undefined) disposers.push(mountedB);
    await controllerA.activate?.();
    await controllerB.activate?.();

    await waitFor(() => querySessionA.mock.calls.length === 1);
    await waitFor(() => publishSessionB !== undefined);
    expect(getSessionA).toHaveBeenCalledTimes(1);

    publishSessionB?.(sessionBCompleted);

    await waitFor(() => querySessionA.mock.calls.length === 2);
    expect(getSessionA).toHaveBeenCalledTimes(1);
    expect(querySessionA.mock.calls[1]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(querySessionA.mock.calls[1]?.[0]).not.toHaveProperty("focusTurnId");
  });

  test("defers the initial semantic neighborhood until required profile loading settles", async () => {
    const catalog = deferred<ModelOnlyCompositionPresetCatalog>();
    const durableSession = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(SESSION_ID, 1));

    const { host, getSpatialSurface } = await renderAgentic({
      awaitReady: false,
      durableSession,
      listModelOnlyCompositionPresets: () => catalog.promise,
      querySpatialSemanticNeighborhood: query,
    });

    await waitFor(
      () =>
        host.querySelector<HTMLElement>(".agentic-session-loading")?.hidden ===
        true,
    );
    expect(host.textContent).toContain("Find related work.");
    expect(query).not.toHaveBeenCalled();
    expect(getSpatialSurface().getSemanticNeighborhoodFreshness()).toBe("refreshing");
    expect(getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();

    catalog.resolve(defaultCatalog());
    await waitFor(() => query.mock.calls.length === 1);
    expect(query.mock.calls[0]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(query.mock.calls[0]?.[0]).not.toHaveProperty("focusTurnId");
  });

  test("loads and appends the next exact semantic page without reranking it", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 1, "a", "cursor-page-2", 0.2),
      )
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 2, "b", null, 0.99),
      );
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    await expect(surface.loadMoreSemanticNeighborhood?.()).resolves.toBe(true);

    expect(query).toHaveBeenCalledTimes(2);
    expect(query.mock.calls[0]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      pageSize: 24,
    });
    expect(query.mock.calls[1]?.[0]).toMatchObject({
      focusSessionId: SESSION_ID,
      cursor: "cursor-page-2",
    });
    expect(query.mock.calls[1]?.[0]).not.toHaveProperty("pageSize");
    const merged = surface.getSemanticNeighborhood();
    expect(merged?.schemaId).toBe("spatial.semantic_neighborhood.v2");
    expect(merged?.edges.map((edge) => [edge.rank, edge.score])).toEqual([
      [1, 0.2],
      [2, 0.99],
    ]);
    expect(merged?.nodes).toHaveLength(3);
    expect(
      merged?.schemaId === "spatial.semantic_neighborhood.v2"
        ? merged.nextCursor
        : undefined,
    ).toBeNull();
    expect(surface.getSemanticNeighborhoodFreshness()).toBe("current");
  });

  test("degrades and discards continuation authority when a cursor fails", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Find related work."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(
        pagedSemanticNeighborhood(SESSION_ID, 1, "a", "cursor-page-2", 0.9),
      )
      .mockRejectedValueOnce(
        new ApiClientError("semantic cursor expired", "http", 409),
      );
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(
      () => surface.getSemanticNeighborhoodFreshness() === "current",
    );

    await expect(surface.loadMoreSemanticNeighborhood?.()).resolves.toBe(false);

    expect(surface.getSemanticNeighborhoodFreshness()).toBe("degraded");
    const retained = surface.getSemanticNeighborhood();
    expect(retained?.edges.map((edge) => edge.rank)).toEqual([1]);
    expect(
      retained?.schemaId === "spatial.semantic_neighborhood.v2"
        ? retained.nextCursor
        : undefined,
    ).toBeNull();
    await Promise.resolve();
    expect(query).toHaveBeenCalledTimes(2);
  });

  test("refetches active semantics from the bounded host corpus while a background view stays inactive", async () => {
    const sessionA = sessionWithTurn(
      emptySessionFor(SESSION_ID),
      completedTurnForSession(
        SESSION_ID,
        "4aaaaaaa-0000-4000-8000-000000000004",
        "5aaaaaaa-0000-4000-8000-000000000005",
        "6aaaaaaa-0000-4000-8000-000000000006",
      ),
    );
    const sessionBId = "3bbbbbbb-0000-4000-8000-000000000003";
    const completedB = completedTurnForSession(
      sessionBId,
      "4bbbbbbb-0000-4000-8000-000000000004",
      "5bbbbbbb-0000-4000-8000-000000000005",
      "6bbbbbbb-0000-4000-8000-000000000006",
    );
    const runningB: AgentSessionTurn = {
      ...completedTurnForSession(
        sessionBId,
        "4ccccccc-0000-4000-8000-000000000004",
        "5ccccccc-0000-4000-8000-000000000005",
        "6ccccccc-0000-4000-8000-000000000006",
      ),
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const sessionBActiveTurn = sessionWithTurn(
      emptySessionFor(sessionBId),
      runningB,
    );
    const sessionBRunning: AgentSessionView = {
      ...sessionBActiveTurn,
      summary: { ...sessionBActiveTurn.summary, turnCount: 2 },
      turns: [completedB, runningB],
    };
    const pendingSessionAQuery = deferred<SpatialSemanticNeighborhood>();
    let sessionAQueryCount = 0;
    const querySessionA = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(() => {
      const call = ++sessionAQueryCount;
      if (call === 3) return pendingSessionAQuery.promise;
      return Promise.resolve(semanticNeighborhood(SESSION_ID, call));
    });
    const querySessionB = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(async () => semanticNeighborhood(sessionBId, 1));
    let streamSessionBSignal: AbortSignal | undefined;
    const streamSessionB = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => {
      streamSessionBSignal = signal;
      await waitForAbort(signal);
    });
    const viewAId = "2aaaaaaa-0000-4000-8000-000000000002";
    const viewBId = "2bbbbbbb-0000-4000-8000-000000000002";
    const commands = testHostOperations(
      [sessionA.summary, sessionBRunning.summary],
      new Map([
        [
          viewAId,
          testSessionOperations(sessionA, {
            querySpatialSemanticNeighborhood: querySessionA,
          }),
        ],
        [
          viewBId,
          testSessionOperations(sessionBRunning, {
            streamAgentSession: streamSessionB,
            querySpatialSemanticNeighborhood: querySessionB,
          }),
        ],
      ]),
    );
    let invalidateCorpus:
      | ((observation: "changed" | "unavailable" | "recovered") => void)
      | undefined;
    const moduleRuntime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
      subscribeSpatialCandidateCorpusInvalidation(listener) {
        invalidateCorpus = listener;
        return { dispose: () => (invalidateCorpus = undefined) };
      },
    }).activate(moduleContext());
    disposers.push(moduleRuntime);

    const contextA = viewContext(
      { schemaVersion: 1, sessionId: SESSION_ID },
      viewAId,
    );
    const contextB = viewContext(
      { schemaVersion: 1, sessionId: sessionBId },
      viewBId,
    );
    let spatialSurfaceA: AgenticSpatialSurfaceV3 | undefined;
    let spatialSurfaceB: AgenticSpatialSurfaceV3 | undefined;
    contextA.extensions.createOutlet = (descriptor) => {
      spatialSurfaceA = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
      return { dispose() {} };
    };
    contextB.extensions.createOutlet = (descriptor) => {
      spatialSurfaceB = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
      return { dispose() {} };
    };
    const controllerA = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      contextA,
    );
    const controllerB = await moduleRuntime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      contextB,
    );
    disposers.push(controllerA, controllerB);
    const hostA = document.createElement("div");
    const hostB = document.createElement("div");
    document.body.append(hostA, hostB);
    const mountedA = await controllerA.mount(hostA, contextA);
    const mountedB = await controllerB.mount(hostB, contextB);
    if (mountedA !== undefined) disposers.push(mountedA);
    if (mountedB !== undefined) disposers.push(mountedB);
    await controllerA.activate?.();
    await controllerB.deactivate?.();

    await waitFor(() => querySessionA.mock.calls.length === 1);
    expect(querySessionB).not.toHaveBeenCalled();
    expect(streamSessionB).not.toHaveBeenCalled();
    expect(streamSessionBSignal).toBeUndefined();
    expect(spatialSurfaceB?.getSemanticNeighborhoodFreshness()).toBe(
      "unavailable",
    );
    expect(spatialSurfaceB?.getSemanticNeighborhood()).toBeNull();

    invalidateCorpus?.("changed");

    await waitFor(() => querySessionA.mock.calls.length === 2);
    expect(spatialSurfaceB?.getSemanticNeighborhoodFreshness()).toBe(
      "unavailable",
    );
    expect(querySessionB).not.toHaveBeenCalled();
    expect(streamSessionB).not.toHaveBeenCalled();

    invalidateCorpus?.("changed");
    await waitFor(() => querySessionA.mock.calls.length === 3);
    await controllerA.deactivate?.();
    await controllerB.activate?.();
    await waitFor(() => streamSessionB.mock.calls.length === 1);
    expect(querySessionB).not.toHaveBeenCalled();
    expect(spatialSurfaceA?.getSemanticNeighborhoodFreshness()).toBe(
      "degraded",
    );

    pendingSessionAQuery.resolve(semanticNeighborhood(SESSION_ID, 99));

    await waitFor(() => querySessionB.mock.calls.length === 1);
    await waitFor(
      () => spatialSurfaceB?.getSemanticNeighborhoodFreshness() === "current",
    );
    expect(spatialSurfaceA?.getSemanticNeighborhood()?.sourceWatermark).toBe(2);
    expect(spatialSurfaceB?.getSemanticNeighborhood()?.focusSessionId).toBe(
      sessionBId,
    );
  });

  test("coalesces activation refreshes and keeps the last valid semantic projection on failure", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const secondQuery = deferred<SpatialSemanticNeighborhood>();
    let secondSignal: AbortSignal | undefined;
    const query = vi.fn<
      NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
    >(({ signal }) => {
      const call = query.mock.calls.length;
      if (call === 1) return Promise.resolve(semanticNeighborhood(SESSION_ID, 1));
      if (call === 2) {
        secondSignal = signal;
        signal?.addEventListener(
          "abort",
          () => secondQuery.reject(new DOMException("Aborted", "AbortError")),
          { once: true },
        );
        return secondQuery.promise;
      }
      if (call === 3) return Promise.resolve(semanticNeighborhood(SESSION_ID, 3));
      return Promise.reject(new ApiClientError("offline", "network"));
    });
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark ===
        1,
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("current");

    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await waitFor(() => query.mock.calls.length === 2);
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("refreshing");
    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await Promise.resolve();
    expect(query).toHaveBeenCalledTimes(2);
    expect(secondSignal?.aborted).toBe(false);
    secondQuery.resolve(semanticNeighborhood(SESSION_ID, 2));
    await waitFor(() => query.mock.calls.length === 3);

    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark ===
        3,
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("current");

    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await waitFor(() => query.mock.calls.length === 4);
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "degraded",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(3);
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");
  });

  test("does not retry an unavailable semantic query automatically", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockRejectedValue(
        new ApiClientError("provider unavailable", "http", 503),
      );

    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
    });

    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "unavailable",
    );
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBe("unavailable");
    expect(rendered.getSpatialSurface().getSemanticNeighborhood()).toBeNull();
  });

  test.each([
    [new ApiClientError("Snapshot changed", "http", 409), undefined],
    [new SpatialRelevanceQueryError("no_routes", "No configured sources"), undefined],
    [new ApiClientError("Permission needed", "http", 403), "permission_needed"],
    [new SpatialRelevanceQueryError("indexing_needs_attention", "Indexing paused"), "indexing_needs_attention"],
  ] as const)("distinguishes semantic read outcomes: %s", async (failure, problem) => {
    const query = vi.fn().mockRejectedValueOnce(failure)
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 2));
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(),
        completedSessionTurn(["Find related work."], completedSubmission())),
      querySpatialSemanticNeighborhood: query,
    });
    const surface = rendered.getSpatialSurface();
    await waitFor(() => query.mock.calls.length === 1 &&
      surface.getSemanticNeighborhoodFreshness() === "unavailable");
    expect(surface.getSemanticNeighborhoodProblem?.()).toBe(problem);
    await rendered.controller.deactivate?.();
    await rendered.controller.activate?.();
    await waitFor(() => surface.getSemanticNeighborhoodFreshness() === "current");
    expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
  });

  test("keeps semantic indexing quiet and loading until results arrive", async () => {
    vi.useFakeTimers();
    try {
      const query = vi.fn().mockRejectedValueOnce(new SpatialRelevanceIndexingPending())
        .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 1));
      const rendered = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(),
          completedSessionTurn(["Find related work."], completedSubmission())),
        querySpatialSemanticNeighborhood: query,
      });
      await vi.advanceTimersByTimeAsync(100);
      const surface = rendered.getSpatialSurface();
      expect(query).toHaveBeenCalledTimes(1);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("refreshing");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
      await vi.advanceTimersByTimeAsync(2_000);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("current");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBeUndefined();
    } finally { vi.useRealTimers(); }
  });

  test("settles a timed-out semantic read instead of leaving loading stuck", async () => {
    vi.useFakeTimers();
    try {
      const query = vi.fn<NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>>(
        ({ signal }) => new Promise((_, reject) => {
          signal?.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")));
        }),
      );
      const rendered = await renderAgentic({
        awaitReady: false,
        durableSession: sessionWithTurn(emptySession(),
          completedSessionTurn(["Find related work."], completedSubmission())),
        querySpatialSemanticNeighborhood: query,
      });
      await vi.advanceTimersByTimeAsync(100);
      const surface = rendered.getSpatialSurface();
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("refreshing");
      await vi.advanceTimersByTimeAsync(20_000);
      expect(query).toHaveBeenCalledTimes(1);
      expect(surface.getSemanticNeighborhoodFreshness()).toBe("unavailable");
      expect(surface.getSemanticNeighborhoodProblem?.()).toBe("unavailable");
    } finally { vi.useRealTimers(); }
  });

  test("degrades immediately on corpus monitor loss and becomes current only after recovery query", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Durable focus."], completedSubmission()),
    );
    const query = vi
      .fn<
        NonNullable<AgenticViewOperations["querySpatialSemanticNeighborhood"]>
      >()
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 41))
      .mockResolvedValueOnce(semanticNeighborhood(SESSION_ID, 42));
    let observeCorpus:
      | ((observation: "changed" | "unavailable" | "recovered") => void)
      | undefined;
    const rendered = await renderAgentic({
      durableSession: durable,
      querySpatialSemanticNeighborhood: query,
      subscribeSpatialCandidateCorpusInvalidation(listener) {
        observeCorpus = listener;
        return { dispose: () => (observeCorpus = undefined) };
      },
    });
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "current",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(41);

    observeCorpus?.("unavailable");

    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();

    // A local invalidation cannot manufacture recovery while the canonical
    // observation boundary is still unavailable.
    observeCorpus?.("changed");
    expect(query).toHaveBeenCalledTimes(1);
    expect(rendered.getSpatialSurface().getSemanticNeighborhoodProblem?.()).toBeUndefined();
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhoodFreshness(),
    ).toBe("degraded");

    observeCorpus?.("recovered");

    await waitFor(() => query.mock.calls.length === 2);
    await waitFor(
      () =>
        rendered.getSpatialSurface().getSemanticNeighborhoodFreshness() ===
        "current",
    );
    expect(
      rendered.getSpatialSurface().getSemanticNeighborhood()?.sourceWatermark,
    ).toBe(42);
  });

  test("uses the exact default autonomous profile and submits its saved model", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const { host } = await renderAgentic({ submitModelOnlyRun });

    await waitFor(() => host.textContent?.includes("Agent profile — gpt-5.6"));
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(profile.value).toBe(SEQUENTIAL_PRESET_ID);
    expect(Array.from(profile.options).map((option) => option.textContent)).toEqual([
      "Choose a saved run profile",
      "Agent profile — gpt-5.6 · gpt-5.6 · Default",
      "Agent profile — gpt-5.5 · gpt-5.5",
      "Agent profile — gpt-4.1 · gpt-4.1",
    ]);
    expect(profile.options[1]?.textContent).not.toContain("ai.branespace");
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.textContent).toContain("Model gpt-5.6 · saved in profile");
    expect(host.querySelector<HTMLDetailsElement>("details")?.open).toBe(false);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Inspect this bounded task.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun).toHaveBeenCalledWith({
      intent: {
        agentProviderId: AGENT_PROVIDER,
        modelProviderId: MODEL_PROVIDER,
        modelId: MODEL_ID,
        goal: "Inspect this bounded task.",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("real model output"));
    expect(host.textContent).toContain("job-1");
  });

  test("shows and submits a newly created local Qwen autonomous profile exactly", async () => {
    const openAiProfile = sequentialPresetV5({
      displayName: "OpenAI tools",
    });
    const qwenProfile = sequentialPresetV5({
      presetId: QWEN_SEQUENTIAL_PRESET_ID,
      revision: QWEN_SEQUENTIAL_PRESET_REVISION,
      displayName: "local qwen3.8 27b mxfp8",
      modelProviderId: OLLAMA_MODEL_PROVIDER,
      modelProviderPluginId: OLLAMA_MODEL_PLUGIN,
      modelId: QWEN_MODEL_ID,
      memoryMode: "disabled",
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
    });
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId, selection.executionProfile),
    );
    const submitAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
    >(async (submission) => ({
      turn: completedSessionTurn(
        submission.goalTextBlocks,
        completedSubmission(),
      ),
      duplicate: false,
    }));
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>(
      async (providerId) =>
        providerId === OLLAMA_MODEL_PROVIDER
          ? {
              state: "ready",
              reason: null,
              requestedProviderId: OLLAMA_MODEL_PROVIDER,
              providerId: OLLAMA_MODEL_PROVIDER,
              providerPluginId: OLLAMA_MODEL_PLUGIN,
              capabilityName: "model.infer",
              providerClass: "local_process",
              dataEgressClass: "local_machine",
              connectionTypeId: "ai.branespace.provider.ollama.local",
              providerArtifactDigest: `sha256:${"9".repeat(64)}`,
              options: [{ modelId: QWEN_MODEL_ID, availability: "available" }],
            }
          : defaultModelOptions(),
    );
    const { host } = await renderAgentic({
      sequentialCatalog: {
        defaultPresetId: openAiProfile.presetId,
        presets: [openAiProfile, qwenProfile],
      },
      inspectModelOnlyRunAuthority,
      listModelOptions,
      submitAgentSessionTurn,
    });

    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(Array.from(profile.options).map((item) => item.textContent)).toEqual([
      "Choose a saved run profile",
      "OpenAI tools · gpt-5.6 · Default",
      "local qwen3.8 27b mxfp8 · qwen3.8:27b-mxfp8",
    ]);

    profile.value = qwenProfile.presetId;
    profile.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({
        agentProviderId: qwenProfile.agentProviderId,
        expectedAgentProviderPluginId: qwenProfile.agentProviderPluginId,
        modelProviderId: OLLAMA_MODEL_PROVIDER,
        expectedModelProviderPluginId: OLLAMA_MODEL_PLUGIN,
        modelId: QWEN_MODEL_ID,
        conversationAuthorityAgentProviderId: AGENT_PROVIDER,
        expectedConversationAuthorityAgentProviderPluginId: AGENT_PLUGIN,
      }),
      signal: expect.any(AbortSignal),
    });
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(listModelOptions).toHaveBeenLastCalledWith(
      OLLAMA_MODEL_PROVIDER,
      expect.objectContaining({ signal: expect.any(AbortSignal) }),
    );

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Check tomorrow's weather.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 1);
    expect(submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: PRESET_ID,
        presetRevision: defaultCatalog().presets[0]?.revision,
        sequentialPresetId: QWEN_SEQUENTIAL_PRESET_ID,
        sequentialPresetRevision: QWEN_SEQUENTIAL_PRESET_REVISION,
        modelId: QWEN_MODEL_ID,
      }),
    );
  });

  test("keeps same-model autonomous variants distinct through selection and submission", async () => {
    const standard = sequentialPresetV5({
      displayName: "Standard autonomous",
    });
    const memoryOff = sequentialPresetV5({
      presetId: `preset_${"7".repeat(32)}`,
      revision: `rev_${"7".repeat(32)}`,
      displayName: "Weather recovery - Memory off",
      memoryMode: "disabled",
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
    });
    const submitAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
    >(async (submission) => ({
      turn: completedSessionTurn(
        submission.goalTextBlocks,
        completedSubmission(),
      ),
      duplicate: false,
    }));
    const { host } = await renderAgentic({
      sequentialCatalog: {
        defaultPresetId: standard.presetId,
        presets: [standard, memoryOff],
      },
      submitAgentSessionTurn,
    });
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );

    expect(Array.from(profile.options).map((item) => item.value)).toEqual([
      "",
      standard.presetId,
      memoryOff.presetId,
    ]);
    profile.value = memoryOff.presetId;
    profile.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => profile.value === memoryOff.presetId);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the exact Memory-off variant.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 1);
    expect(submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        sequentialPresetId: memoryOff.presetId,
        sequentialPresetRevision: memoryOff.revision,
        modelId: MODEL_ID,
      }),
    );
  });

  test("shows a sequential profile without a companion but never inspects or substitutes it", async () => {
    const qwenProfile = sequentialPresetV5({
      presetId: QWEN_SEQUENTIAL_PRESET_ID,
      revision: QWEN_SEQUENTIAL_PRESET_REVISION,
      displayName: "local qwen3.8 27b mxfp8",
      modelProviderId: OLLAMA_MODEL_PROVIDER,
      modelProviderPluginId: OLLAMA_MODEL_PLUGIN,
      modelId: QWEN_MODEL_ID,
    });
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >();
    const submitAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
    >();
    const { host } = await renderAgentic({
      catalog: {
        defaultPresetId: PRESET_ID,
        presets: [
          preset({
            displayName: "Unrelated internal companion",
            agentProviderPluginId: "ai.branespace.other.agent",
          }),
        ],
      },
      sequentialCatalog: {
        defaultPresetId: qwenProfile.presetId,
        presets: [qwenProfile],
      },
      inspectModelOnlyRunAuthority,
      submitAgentSessionTurn,
    });

    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(profile.value).toBe(qwenProfile.presetId);
    expect(profile.options[1]?.textContent).toBe(
      "local qwen3.8 27b mxfp8 · qwen3.8:27b-mxfp8 · Default · Unavailable",
    );
    expect(host.textContent).toContain(
      "no unambiguous conversation-authority Agent companion",
    );
    expect(host.textContent).not.toContain("Unrelated internal companion");
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(queryButton(host, "Authorize this profile")?.hidden).toBe(true);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "This must remain local and fail closed.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Send")?.click();
    expect(submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("fails closed when same-plugin companion Agent identities are ambiguous", async () => {
    const qwenProfile = sequentialPresetV5({
      presetId: QWEN_SEQUENTIAL_PRESET_ID,
      revision: QWEN_SEQUENTIAL_PRESET_REVISION,
      displayName: "local qwen3.8 27b mxfp8",
      modelProviderId: OLLAMA_MODEL_PROVIDER,
      modelProviderPluginId: OLLAMA_MODEL_PLUGIN,
      modelId: QWEN_MODEL_ID,
    });
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >();
    const { host } = await renderAgentic({
      catalog: {
        defaultPresetId: null,
        presets: [
          preset({
            presetId: `preset_${"1".repeat(32)}`,
            agentProviderId: "ai.branespace.core.agentic_engine.agent_run.first",
          }),
          preset({
            presetId: `preset_${"2".repeat(32)}`,
            revision: `rev_${"2".repeat(32)}`,
            agentProviderId: "ai.branespace.core.agentic_engine.agent_run.second",
          }),
        ],
      },
      sequentialCatalog: {
        defaultPresetId: qwenProfile.presetId,
        presets: [qwenProfile],
      },
      inspectModelOnlyRunAuthority,
    });

    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(profile.value).toBe(qwenProfile.presetId);
    expect(profile.options[1]?.textContent).toContain("Unavailable");
    expect(host.textContent).toContain(
      "no unambiguous conversation-authority Agent companion",
    );
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("forces a historical v4 autonomous profile unavailable even if advertised available", async () => {
    const retained = sequentialPresetV4({
      displayName: "Retained autonomous profile",
    });
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >();
    const { host } = await renderAgentic({
      sequentialCatalog: {
        defaultPresetId: retained.presetId,
        presets: [retained],
      },
      inspectModelOnlyRunAuthority,
    });

    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(profile.value).toBe(retained.presetId);
    expect(profile.options[1]?.textContent).toContain("Unavailable");
    expect(host.textContent).toContain(
      "historical autonomous profile can be inspected",
    );
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("submits with plain Enter while preserving modified Enter and the centered send icon", async () => {
    const pending = deferred<ModelOnlyAgentRunSubmission>();
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockReturnValue(pending.promise);
    const { host } = await renderAgentic({ submitModelOnlyRun });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Submit from the keyboard.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const send = queryButton(host, "Send");
    const sendIcon = send?.querySelector(".agentic-run-action__icon");
    expect(send?.getAttribute("aria-label")).toBe("Send message");
    expect(sendIcon).not.toBeNull();

    for (const variant of [
      { shiftKey: true },
      { ctrlKey: true },
      { altKey: true },
      { metaKey: true },
      { isComposing: true },
    ] satisfies readonly KeyboardEventInit[]) {
      const event = new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
        ...variant,
      });
      expect(goal.dispatchEvent(event)).toBe(true);
      expect(event.defaultPrevented).toBe(false);
    }
    expect(submitModelOnlyRun).not.toHaveBeenCalled();

    const enter = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true,
    });
    expect(goal.dispatchEvent(enter)).toBe(false);
    expect(enter.defaultPrevented).toBe(true);
    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(queryButton(host, "Sending…")?.getAttribute("aria-label")).toBe(
      "Sending…",
    );
    expect(send?.querySelector(".agentic-run-action__icon")).toBe(sendIcon);

    goal.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);

    pending.resolve(completedSubmission());
    await waitFor(() => host.textContent?.includes("real model output"));
    expect(queryButton(host, "Send")?.getAttribute("aria-label")).toBe(
      "Send message",
    );
    expect(send?.querySelector(".agentic-run-action__icon")).toBe(sendIcon);
  });

  test("reconstructs a running session after mount and its completed output after reopening", async () => {
    const completed = completedSessionTurn(
      ["Finish this while the browser is closed."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      agentRunInvocationId: null,
      jobId: null,
      runId: null,
      moveId: null,
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const runningView = sessionWithTurn(emptySession(), running);
    const first = await renderAgentic({ durableSession: runningView });

    await waitFor(() => first.host.textContent?.includes("Working…"));
    expect(first.host.textContent).not.toContain("safe to close or refresh this Shell");
    await disposeRenderedAgenticViews();
    document.body.replaceChildren();

    const completedView = sessionWithTurn(emptySession(), completed);
    const reopened = await renderAgentic({ durableSession: completedView });

    await waitFor(() => reopened.host.textContent?.includes("real model output"));
    expect(
      reopened.host.querySelector(".agentic-session-status")?.textContent,
    ).toBe("");
    expect(reopened.host.textContent).toContain("Finish this while the browser is closed.");
    expect(reopened.host.textContent).toContain("completed");
  });

  test.each([
    "queued",
    "running",
    "cancellation_requested",
    "cancelled",
    "completed",
    "failed",
    "outcome_unknown",
  ] as const)("renders the exact durable %s state on the assistant turn", async (state) => {
    const base = completedSessionTurn(
      ["Durable state projection."],
      completedSubmission(),
    );
    const active =
      state === "queued" ||
      state === "running" ||
      state === "cancellation_requested";
    const turn: AgentSessionTurn = {
      ...base,
      state,
      outputMessageId: state === "completed" ? base.outputMessageId : null,
      outputTextBlocks: state === "completed" ? base.outputTextBlocks : [],
      reasonCode: state,
      reason: `${state} without private provider detail`,
      startedAt: state === "queued" ? null : base.startedAt,
      terminalAt: active ? null : base.terminalAt,
    };

    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
    });

    const marker = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--assistant .agentic-session-turn-state",
    );
    expect(marker?.dataset.state).toBe(state);
    expect(marker?.getAttribute("aria-label")).toBe(`Turn state: ${state}`);
    expect(marker?.querySelector(".agentic-session-turn-state__value")?.textContent).toBe(
      state,
    );
    expect(marker?.textContent).not.toContain(turn.reason);
  });

  test.each([
    "cancellation_requested", "cancelled", "completed", "failed", "outcome_unknown",
  ] as const)("replaces complete output snapshots atomically and suppresses them after %s", async (state) => {
    const completed = completedSessionTurn(["A complete answer preview."], completedSubmission());
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      terminalAt: null,
    };
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(
      async ({ onSnapshot, onActivity, signal }) => {
        emitSnapshot = onSnapshot;
        emitActivity = onActivity;
        await waitForAbort(signal);
      },
    );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running), streamAgentSession,
    });
    await waitFor(() => emitActivity !== undefined);
    const preview = (sequence: number, blocks: readonly string[]) => emitActivity?.({
      ...sessionActivity(running.turnId, sequence, ""),
      kind: "output_text_snapshot", sourceClass: "core", payload: { text_blocks: blocks },
    });
    preview(2, ["First complete answer."]);
    expect(host.querySelector(".agentic-session-live-output")?.textContent).toBe("First complete answer.");
    preview(3, ["Replacement answer.", "Second block."]);
    preview(3, ["Duplicate must not replace."]);
    preview(1, ["Older must not replace."]);
    emitActivity?.({
      ...sessionActivity(running.turnId, 4, ""),
      kind: "output_text_delta", sourceClass: "model", payload: { text: "Late delta." },
    });
    expect(host.querySelector(".agentic-session-live-output")?.textContent)
      .toBe("Replacement answer.\n\nSecond block.");
    const assistant = host.querySelector<HTMLElement>(".agentic-session-message--assistant");
    expect(assistant?.dataset.spatialId).toBeUndefined();
    expect(assistant?.querySelectorAll(".agentic-session-message__actions button")).toHaveLength(0);
    expect(assistant?.textContent).toContain("Finishing…");
    emitSnapshot?.(sessionWithTurn(emptySession(), { ...running, revision: 3 }));
    expect(host.querySelector(".agentic-session-message--assistant small")?.textContent).toBe("Finishing…");
    const stopped: AgentSessionTurn = {
      ...running, state, revision: 4,
      terminalAt: state === "cancellation_requested" ? null : completed.terminalAt,
      outputMessageId: state === "completed" ? completed.outputMessageId : null,
      outputTextBlocks: state === "completed" ? ["Canonical final answer."] : [],
    };
    emitSnapshot?.(sessionWithTurn(emptySession(), stopped));
    preview(5, ["Late snapshot must not revive."]);
    emitSnapshot?.(sessionWithTurn(emptySession(), running));
    preview(6, ["Stale running state must not revive."]);
    expect(host.querySelector(".agentic-session-live-output")).toBeNull();
    expect(host.textContent).not.toContain("Replacement answer.");
    expect(host.textContent).not.toContain("Finishing…");
    expect(host.textContent).not.toContain("must not revive");
    expect(host.querySelector(".agentic-live-output-announcer")?.textContent).toBe("");
    if (state === "completed") {
      expect(host.textContent).toContain("Canonical final answer.");
      expect(host.querySelector<HTMLElement>(".agentic-session-message--assistant")?.dataset.spatialId)
        .toBe(completed.outputMessageId);
    }
  });

  test("applies streamed Core lifecycle snapshots without making the browser own the run", async () => {
    const completed = completedSessionTurn(
      ["Keep working while this projection reconnects."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    let streamSignal: AbortSignal | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity, signal }) => {
      emitSnapshot = onSnapshot;
      emitActivity = onActivity;
      streamSignal = signal;
      await waitForAbort(signal);
    });
    const cancelAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>
    >();
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
      cancelAgentSessionTurn,
    });

    await waitFor(() => streamAgentSession.mock.calls.length === 1);
    expect(rendered.host.textContent).toContain("Working…");
    const runningUser = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--user",
    );
    const runningAssistant = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-message--assistant",
    );
    expect(runningUser?.dataset.spatialId).toBe(running.submittedMessageId);
    expect(runningAssistant?.dataset.spatialId).toBeUndefined();
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 1,
      timestamp: "2026-08-23T10:00:00.000Z",
      kind: "reasoning_summary",
      sourceClass: "agent",
      payload: { summary: "Inspecting the bounded request." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 2,
      timestamp: "2026-08-23T10:00:00.100Z",
      kind: "tool_started",
      sourceClass: "tool",
      payload: {
        tool_name: "Search",
        summary: "Searching approved context.",
        arguments: ["private tool argument"],
        result: "private tool result",
        prompt: "private model prompt",
      },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 3,
      timestamp: "2026-08-23T10:00:00.200Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: "A real streamed fragment." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 4,
      timestamp: "2026-08-23T10:00:00.300Z",
      kind: "tool_progress",
      sourceClass: "tool",
      payload: { tool_name: "Search", summary: "Read 1 result." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 5,
      timestamp: "2026-08-23T10:00:00.400Z",
      kind: "tool_progress",
      sourceClass: "tool",
      payload: { tool_name: "Search", summary: "Read 2 results." },
    });
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 3,
      timestamp: "2026-08-23T10:00:00.200Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: "A real streamed fragment." },
    });

    await waitFor(() =>
      rendered.host.textContent?.includes("A real streamed fragment."),
    );
    expect(rendered.host.textContent).toContain("Inspecting the bounded request.");
    expect(
      rendered.host.querySelector('[data-activity-kind="reasoning_summary"]')
        ?.textContent,
    ).toContain("Reasoning summaryInspecting the bounded request.");
    expect(
      rendered.host.querySelector('[data-activity-kind="tool_started"]')
        ?.textContent,
    ).toContain("Search · StartedSearching approved context.");
    const progress = rendered.host.querySelectorAll(
      '[data-activity-kind="tool_progress"]',
    );
    expect(progress).toHaveLength(2);
    expect(progress[0]?.textContent).toContain("Search · WorkingRead 1 result.");
    expect(progress[1]?.textContent).toContain("Search · WorkingRead 2 results.");
    expect(rendered.host.textContent).not.toContain("private tool argument");
    expect(rendered.host.textContent).not.toContain("private tool result");
    expect(rendered.host.textContent).not.toContain("private model prompt");
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 6,
      timestamp: "2026-08-23T10:00:00.500Z",
      kind: "output_text_delta",
      sourceClass: "model",
      payload: { text: " Another streamed fragment." },
    });
    const activeProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    );
    expect(activeProgress?.open).toBe(true);
    expect(
      activeProgress?.querySelector(".agentic-session-turn-state__value")
        ?.textContent,
    ).toBe("running");
    expect(activeProgress?.querySelector("summary")?.textContent).toContain(
      "4 updates",
    );
    expect(
      activeProgress
        ?.querySelector(".agentic-session-activity")
        ?.hasAttribute("aria-live"),
    ).toBe(false);
    expect(
      rendered.host
        .querySelector(".agentic-session-live-output")
        ?.hasAttribute("aria-live"),
    ).toBe(false);
    const activityAnnouncer = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-status",
    )!;
    const outputAnnouncer = rendered.host.querySelector<HTMLElement>(
      ".agentic-live-output-announcer",
    )!;
    expect(activityAnnouncer.textContent).toBe("Read 2 results.");
    expect(activityAnnouncer.getAttribute("role")).toBe("status");
    expect(outputAnnouncer.textContent).toBe(" Another streamed fragment.");

    activeProgress!.open = false;
    activeProgress!.dispatchEvent(new Event("toggle"));
    const focusedSummary = activeProgress!.querySelector<HTMLElement>("summary")!;
    focusedSummary.focus();
    expect(document.activeElement).toBe(focusedSummary);
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 7,
      timestamp: "2026-08-23T10:00:00.600Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Continuing bounded work." },
    });
    const replacedProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    const replacedSummary = replacedProgress.querySelector<HTMLElement>("summary")!;
    expect(replacedProgress.open).toBe(false);
    expect(replacedSummary).not.toBe(focusedSummary);
    expect(document.activeElement).toBe(replacedSummary);
    expect(activityAnnouncer.textContent).toBe("Continuing bounded work.");
    expect(activityAnnouncer.textContent).not.toContain("Read 2 results.");
    expect(outputAnnouncer.textContent).toBe(" Another streamed fragment.");

    const reopenedActiveProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    reopenedActiveProgress.open = true;
    reopenedActiveProgress.dispatchEvent(new Event("toggle"));
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      sequence: 8,
      timestamp: "2026-08-23T10:00:00.700Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Preparing the final response." },
    });
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).toBe("Preparing the final response.");
    expect(activityAnnouncer.textContent).toBe("Preparing the final response.");
    expect(
      rendered.host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      )?.open,
    ).toBe(true);
    expect(
      rendered.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBeUndefined();
    expect(
      rendered.host.textContent?.match(/A real streamed fragment\./g),
    ).toHaveLength(1);
    emitSnapshot?.(
      sessionWithTurn(emptySession(), {
        ...completed,
        outputTextBlocks: ["  "],
      }),
    );
    await waitFor(
      () =>
        rendered.host.querySelector<HTMLElement>(
          ".agentic-session-message--assistant",
        )?.dataset.spatialId === undefined,
    );
    emitSnapshot?.(sessionWithTurn(emptySession(), completed));

    await waitFor(() => rendered.host.textContent?.includes("real model output"));
    expect(rendered.host.textContent).toContain("Inspecting the bounded request.");
    expect(
      rendered.host.querySelector(".agentic-live-activity--settled"),
    ).not.toBeNull();
    const settledProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    expect(settledProgress.open).toBe(false);
    expect(
      settledProgress.querySelector(".agentic-session-turn-state__value")
        ?.textContent,
    ).toBe("completed");
    expect(rendered.host.textContent).not.toContain("A real streamed fragment.");
    expect(rendered.host.textContent).toContain(
      "Keep working while this projection reconnects.",
    );
    expect(
      rendered.host.querySelector<HTMLElement>(
        ".agentic-session-message--assistant",
      )?.dataset.spatialId,
    ).toBe(completed.outputMessageId);

    const durableTerminalStatus = rendered.host.querySelector<HTMLElement>(
      ".agentic-session-status",
    )?.textContent;
    emitActivity?.({
      sessionId: SESSION_ID,
      turnId: completed.turnId,
      sequence: 9,
      timestamp: "2026-08-23T10:00:00.800Z",
      kind: "status",
      sourceClass: "agent",
      payload: { message: "Retained terminal activity." },
    });
    expect(rendered.host.textContent).toContain("Retained terminal activity.");
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).toBe(durableTerminalStatus);
    expect(
      rendered.host.querySelector<HTMLElement>(".agentic-session-status")
        ?.textContent,
    ).not.toBe("Retained terminal activity.");
    expect(activityAnnouncer.textContent).toBe(durableTerminalStatus);
    expect(outputAnnouncer.textContent).toBe("");

    const retainedProgress = rendered.host.querySelector<HTMLDetailsElement>(
      "details.agentic-live-activity",
    )!;
    retainedProgress.open = true;
    retainedProgress.dispatchEvent(new Event("toggle"));
    emitSnapshot?.(
      sessionWithTurn(emptySession(), {
        ...completed,
        revision: completed.revision + 1,
      }),
    );
    expect(
      rendered.host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      )?.open,
    ).toBe(true);

    await rendered.controller.deactivate?.();
    expect(streamSignal?.aborted).toBe(true);
    expect(cancelAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("follows live conversation growth until the reader deliberately scrolls away", async () => {
    const completed = completedSessionTurn(
      ["Keep the newest work visible."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity, signal }) => {
      emitSnapshot = onSnapshot;
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), running),
        streamAgentSession,
      });
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      let clientHeight = 400;
      let scrollTop = 600;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = value;
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);

      scrollHeight = 1_200;
      emitActivity?.(sessionActivity(running.turnId, 1, "First live update."));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_200);

      scrollTop = 200;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_400;
      emitActivity?.(sessionActivity(running.turnId, 2, "Second live update."));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(200);

      scrollTop = scrollHeight - clientHeight;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_600;
      emitActivity?.(sessionActivity(running.turnId, 3, "Third live update."));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_600);

      scrollHeight = 1_800;
      emitSnapshot?.(sessionWithTurn(emptySession(), completed));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_800);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });

  test("does not mistake a delayed programmatic scroll event for a deliberate scroll during rapid live growth", async () => {
    const completed = completedSessionTurn(
      ["Keep rapid progress visible."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onActivity, signal }) => {
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({
        durableSession: sessionWithTurn(emptySession(), running),
        streamAgentSession,
      });
      await waitFor(() => streamAgentSession.mock.calls.length === 1);
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      const clientHeight = 400;
      let scrollTop = 600;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = Math.min(value, scrollHeight - clientHeight);
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);

      scrollHeight = 1_200;
      emitActivity?.(sessionActivity(running.turnId, 1, "First rapid update."));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(800);

      // The browser has not yet delivered the event caused by the preceding
      // programmatic scroll. More streamed content arrives first.
      scrollHeight = 1_600;
      emitActivity?.(sessionActivity(running.turnId, 2, "Second rapid update."));
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_200);

      // A genuinely different scroll position remains explicit user intent.
      scrollTop = 300;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_800;
      emitActivity?.(sessionActivity(running.turnId, 3, "Third rapid update."));
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(300);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });

  test("a new send resumes following but never overrides a later deliberate scroll", async () => {
    const submission = deferred<{
      readonly turn: AgentSessionTurn;
      readonly duplicate: boolean;
    }>();
    const submitAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
    >(() => submission.promise);
    const frames: FrameRequestCallback[] = [];
    const requestAnimationFrame = vi
      .spyOn(window, "requestAnimationFrame")
      .mockImplementation((callback) => {
        frames.push(callback);
        return frames.length;
      });
    const cancelAnimationFrame = vi
      .spyOn(window, "cancelAnimationFrame")
      .mockImplementation(() => undefined);
    try {
      const { host } = await renderAgentic({ submitAgentSessionTurn });
      const reader = host.querySelector<HTMLElement>(".agentic-reader")!;
      let scrollHeight = 1_000;
      const clientHeight = 400;
      let scrollTop = 100;
      Object.defineProperties(reader, {
        scrollHeight: { configurable: true, get: () => scrollHeight },
        clientHeight: { configurable: true, get: () => clientHeight },
        scrollTop: {
          configurable: true,
          get: () => scrollTop,
          set: (value: number) => {
            scrollTop = value;
          },
        },
      });
      reader.dispatchEvent(new Event("scroll"));
      flushAnimationFrames(frames);
      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Start a new turn.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(1_000);

      scrollTop = 100;
      reader.dispatchEvent(new Event("scroll"));
      scrollHeight = 1_200;
      const turn = completedSessionTurn(
        ["Start a new turn."],
        completedSubmission(),
      );
      submission.resolve({ turn, duplicate: false });
      await flushMicrotasks();
      flushAnimationFrames(frames);
      expect(scrollTop).toBe(100);
    } finally {
      requestAnimationFrame.mockRestore();
      cancelAnimationFrame.mockRestore();
    }
  });

  test("retains the newest 512 distinct safe activity items without rendering private payload fields", async () => {
    const completed = completedSessionTurn(
      ["Exercise the bounded activity projection."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    let emitActivity: ((activity: AgentSessionActivity) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onActivity, signal }) => {
      emitActivity = onActivity;
      await waitForAbort(signal);
    });
    const rendered = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
    });

    await waitFor(() => streamAgentSession.mock.calls.length === 1);
    for (let sequence = 1; sequence <= 512; sequence += 1) {
      emitActivity?.({
        sessionId: SESSION_ID,
        turnId: running.turnId,
        sequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "status",
        sourceClass: "agent",
        payload: {
          message: `Safe progress ${sequence.toString().padStart(4, "0")}.`,
          prompt: "private prompt must stay hidden",
          result: "private result must stay hidden",
        },
      });
    }
    for (const sequence of [513, 514]) {
      emitActivity?.({
        sessionId: SESSION_ID,
        turnId: running.turnId,
        sequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "status",
        sourceClass: "agent",
        payload: { message: "Repeated but distinct safe update." },
      });
    }

    const items = rendered.host.querySelectorAll(
      ".agentic-session-activity__item",
    );
    expect(items).toHaveLength(512);
    expect(rendered.host.textContent).not.toContain("Safe progress 0001.");
    expect(rendered.host.textContent).not.toContain("Safe progress 0002.");
    expect(rendered.host.textContent).toContain("Safe progress 0003.");
    expect(
      Array.from(items).filter((item) =>
        item.textContent?.includes("Repeated but distinct safe update."),
      ),
    ).toHaveLength(2);
    expect(rendered.host.textContent).not.toContain(
      "private prompt must stay hidden",
    );
    expect(rendered.host.textContent).not.toContain(
      "private result must stay hidden",
    );

    await rendered.controller.deactivate?.();
  }, 10_000);

  test("replays retained terminal activity once after load and explicit refresh without polling", async () => {
    const completed = completedSessionTurn(
      ["Reload retained process history."],
      completedSubmission(),
    );
    const durable = sessionWithTurn(emptySession(), completed);
    const getAgentSession = vi.fn(async () => durable);
    let replaySequence = 0;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ onSnapshot, onActivity }) => {
      replaySequence += 1;
      onSnapshot(durable);
      onActivity?.({
        sessionId: SESSION_ID,
        turnId: completed.turnId,
        sequence: replaySequence,
        timestamp: "2026-08-23T10:00:00.000Z",
        kind: "reasoning_summary",
        sourceClass: "agent",
        payload: { summary: `Retained process update ${replaySequence}.` },
      });
    });
    vi.useFakeTimers();
    try {
      const rendered = renderAgentic({
        durableSession: durable,
        getAgentSession,
        streamAgentSession,
      });
      await vi.advanceTimersByTimeAsync(250);
      const { host, controller } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession.mock.calls[0]?.[0].activityAfterByTurn).toEqual(
        {},
      );
      expect(host.textContent).toContain("Retained process update 1.");
      const replayed = host.querySelector<HTMLDetailsElement>(
        "details.agentic-live-activity",
      );
      expect(replayed?.classList.contains("agentic-live-activity--settled")).toBe(
        true,
      );
      expect(replayed?.open).toBe(false);
      expect(
        host.querySelector(".agentic-live-output-announcer")?.textContent,
      ).toBe("");

      await vi.advanceTimersByTimeAsync(30_000);
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      queryButton(host, "Refresh")?.click();
      await vi.advanceTimersByTimeAsync(250);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession.mock.calls[1]?.[0].activityAfterByTurn).toEqual({
        [completed.turnId]: 1,
      });
      expect(host.textContent).toContain("Retained process update 2.");
      expect(
        host.querySelector<HTMLDetailsElement>("details.agentic-live-activity")
          ?.open,
      ).toBe(false);

      await vi.advanceTimersByTimeAsync(30_000);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(streamAgentSession).toHaveBeenCalledTimes(2);

      await controller.deactivate?.();
    } finally {
      vi.useRealTimers();
    }
  });

  test("refreshes an idle view only when its catalog-fenced session revision advances", async () => {
    const initial = emptySession();
    const advanced = {
      ...initial,
      summary: {
        ...initial.summary,
        title: "Advanced durable session",
        revision: initial.summary.revision + 1,
      },
    };
    let current = initial;
    let observeSummary:
      | ((summary: AgentSessionSummary | undefined) => void)
      | undefined;
    const getAgentSession = vi.fn(async () => current);
    const subscribeAgentSessionSummary = vi.fn<
      NonNullable<AgenticModuleBindings["subscribeAgentSessionSummary"]>
    >((_sessionId, listener) => {
      observeSummary = listener;
      return { dispose: () => (observeSummary = undefined) };
    });
    await renderAgentic({
      getAgentSession,
      subscribeAgentSessionSummary,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 1);
    expect(subscribeAgentSessionSummary).toHaveBeenCalledWith(
      SESSION_ID,
      expect.any(Function),
    );

    observeSummary?.(initial.summary);
    observeSummary?.({
      ...initial.summary,
      sessionId: "4bbbbbbb-0000-4000-8000-000000000004",
      revision: initial.summary.revision + 10,
    });
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(1);

    current = advanced;
    observeSummary?.(advanced.summary);
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    await new Promise((resolve) => window.setTimeout(resolve, 0));

    observeSummary?.(advanced.summary);
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(2);
  });

  test("requests exact durable turn cancellation and preserves its pending outcome", async () => {
    const completed = completedSessionTurn(
      ["Stop only this exact turn."],
      completedSubmission(),
    );
    const running: AgentSessionTurn = {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    };
    const cancellationRequested: AgentSessionTurn = {
      ...running,
      state: "cancellation_requested",
      revision: 3,
      reasonCode: "cancellation_requested",
      reason: "Cancellation was requested; the provider outcome is pending.",
    };
    const cancelAgentSessionTurn = vi.fn<
      NonNullable<AgenticViewOperations["cancelAgentSessionTurn"]>
    >(async () => ({ turn: cancellationRequested, duplicate: false }));
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => waitForAbort(signal));
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), running),
      streamAgentSession,
      cancelAgentSessionTurn,
    });

    await waitFor(() => queryButton(host, "Stop") !== undefined);
    queryButton(host, "Stop")?.click();

    await waitFor(() => cancelAgentSessionTurn.mock.calls.length === 1);
    expect(cancelAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      turnId: running.turnId,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Stopping when safe…"));
    expect(queryButton(host, "Stopping when safe…")?.disabled).toBe(true);
  });

  test("does not duplicate the initial Core session read during the mount activation handshake", async () => {
    const getAgentSession = vi.fn(async () => emptySession());
    const { controller } = await renderAgentic({ getAgentSession });

    await waitFor(() => getAgentSession.mock.calls.length === 1);
    await controller.activate?.();
    await Promise.resolve();
    expect(getAgentSession).toHaveBeenCalledTimes(1);

    await controller.deactivate?.();
    await controller.activate?.();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    expect(getAgentSession).toHaveBeenCalledTimes(2);
  });

  test("does not cold-load profiles for a restored background view before activation", async () => {
    const listModelOnlyCompositionPresets = vi.fn(async () => defaultCatalog());
    const listSequentialCompositionPresets = vi.fn(async () =>
      defaultSequentialCatalog(),
    );
    const operations = testSessionOperations(emptySession(), {
      listModelOnlyCompositionPresets,
      listSequentialCompositionPresets,
    });
    const viewId = "2aaaaaaa-0000-0000-8000-000000000002";
    const commands = testHostOperations(
      [emptySession().summary],
      new Map([[viewId, operations]]),
    );
    const runtime = await createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    }).activate(moduleContext());
    disposers.push(runtime);
    const context = viewContext(
      { schemaVersion: 1, sessionId: SESSION_ID },
      viewId,
    );
    const controller = await runtime.createView(
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      context,
    );
    disposers.push(controller);
    const host = document.createElement("div");
    document.body.append(host);
    const mounted = await controller.mount(host, context);
    if (mounted !== undefined) disposers.push(mounted);

    await Promise.resolve();
    expect(listModelOnlyCompositionPresets).not.toHaveBeenCalled();
    expect(listSequentialCompositionPresets).not.toHaveBeenCalled();

    await controller.activate?.();
    await waitFor(() => listModelOnlyCompositionPresets.mock.calls.length === 1);
    expect(listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
  });

  test("explains how to recover when Core returns a newer run-profile format", async () => {
    const { host } = await renderAgentic({
      awaitReady: false,
      listSequentialCompositionPresets: vi.fn(async () => {
        throw new SequentialPresetCompatibilityError();
      }),
    });

    await waitFor(() =>
      host.textContent?.includes(
        "Core uses a newer run-profile format than this Shell supports",
      ),
    );
    expect(host.textContent).toContain("Restart Branespace");
    expect(host.textContent).toContain("open a fresh Shell URL");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("rejects an Agentic browser view that is not bound to one exact Core session", async () => {
    const commands: AgenticHostOperations = {
      sessionWorkspace: {
        waitForAgentSessionCorpusRevision: vi.fn(),
        listAgentSessions: vi.fn(),
        createAgentSession: vi.fn(),
        renameAgentSession: vi.fn(),
        archiveAgentSession: vi.fn(),
        restoreAgentSession: vi.fn(),
        deleteAgentSessionPermanently: vi.fn(),
      },
      bindAgenticView: vi.fn(() => ({} as AgenticViewOperations)),
    };
    const module = createAgenticModule({
      runtime: { listProviders: vi.fn() },
      commands,
    });
    const runtime = await module.activate(moduleContext());
    disposers.push(runtime);

    expect(() =>
      runtime.createView(
        AGENTIC_WORKSPACE_CONTRIBUTION_ID,
        viewContext({ schemaVersion: 1 }),
      ),
    ).toThrow("session binding is invalid");
    expect(commands.bindAgenticView).not.toHaveBeenCalled();
  });

  test("uses the saved model even when the adapter advertises alternatives and exposes no model selector", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>().mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId, selection.executionProfile),
    );
    const { host, operations } = await renderAgentic({ submitModelOnlyRun, inspectModelOnlyRunAuthority });
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector(".agentic-model-message")?.textContent).not.toContain("this run only");
    expect(operations.listModelOptions).toHaveBeenCalledOnce();
    expect(operations.listProviderAccountModels).toHaveBeenCalledOnce();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use this saved profile's model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe(MODEL_ID);
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({
        agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
        expectedAgentProviderPluginId: AGENT_PLUGIN,
        modelProviderId: MODEL_PROVIDER,
        expectedModelProviderPluginId: MODEL_PLUGIN,
        modelId: MODEL_ID,
        executionProfile: "agent.run.sequential.conversation_tools_trusted_host.v4",
        conversationAuthorityAgentProviderId: AGENT_PROVIDER,
      }), signal: expect.any(AbortSignal),
    });
    expect(defaultCatalog().presets[0]?.modelId).toBe(MODEL_ID);
  });

  test.each(["recommended", "adapter_supported"] as const)("uses the saved model marked %s in the live account catalog without exposing alternatives", async (classification) => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>();
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: [
        {
          modelId: "gpt-5.6",
          classification,
          ownedBy: "openai",
          createdAt: 3,
        },
        {
          modelId: "gpt-4.1",
          classification: "adapter_supported" as const,
          ownedBy: "openai",
          createdAt: 2,
        },
        {
          modelId: "text-embedding-3-small",
          classification: "account_available" as const,
          ownedBy: "openai",
          createdAt: 1,
        },
      ],
    }));
    const { host, operations } = await renderAgentic({
      submitModelOnlyRun,
      listModelOptions,
      listProviderAccountModels,
      inspectModelOnlyRunAuthority: vi.fn(
        async ({ selection }) =>
          authority(
            "inspect",
            "active",
            selection.modelId,
            selection.executionProfile,
          ),
      ),
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector<HTMLElement>(".agentic-model-message")?.hidden).toBe(true);
    expect(listModelOptions).not.toHaveBeenCalled();
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledWith({
      selection: expect.objectContaining({ modelId: MODEL_ID }), signal: expect.any(AbortSignal),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the saved account-visible model.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(submitModelOnlyRun.mock.calls[0]?.[0].intent.modelId).toBe(MODEL_ID);
    expect(defaultCatalog().presets[0]?.modelId).toBe("gpt-5.6");
  });

  test("preserves the draft and new profile's saved model when an older account catalog finishes late", async () => {
    type AccountCatalog = Awaited<ReturnType<AgenticViewOperations["listProviderAccountModels"]>>;
    const first = sequentialPresetV5();
    const second = sequentialPresetV5({ presetId: `preset_${"8".repeat(32)}`, revision: `rev_${"8".repeat(32)}`, modelId: "gpt-5.5" });
    const catalog = (modelIds: readonly string[]): AccountCatalog => ({
      state: "ready", reason: null, requestedProviderId: MODEL_PROVIDER, providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN, capabilityName: "model.infer", providerClass: "cloud_api",
      dataEgressClass: "external_provider", connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: modelIds.map((modelId) => ({ modelId, classification: "recommended", ownedBy: "openai", createdAt: 1 })),
    });
    const older = deferred<AccountCatalog>();
    const listProviderAccountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockResolvedValueOnce(catalog([first.modelId, second.modelId]))
      .mockReturnValueOnce(older.promise)
      .mockResolvedValueOnce(catalog([second.modelId]));
    let invalidate: ((preferredPresetId?: string) => void) | undefined;
    const { host, operations } = await renderAgentic({
      sequentialCatalog: { defaultPresetId: first.presetId, presets: [first, second] }, listProviderAccountModels,
      subscribeCoreConfigurationInvalidation: (listener) => { invalidate = listener; return { dispose: vi.fn() }; },
    });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "Keep this draft across the profile refresh.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    invalidate?.(first.presetId);
    await waitFor(() => listProviderAccountModels.mock.calls.length === 2);
    invalidate?.(second.presetId);
    await waitFor(() => listProviderAccountModels.mock.calls.length === 3 &&
      host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
    older.resolve(catalog([]));
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(host.querySelector<HTMLSelectElement>(".agentic-field--profile select")?.value).toBe(second.presetId);
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.querySelector<HTMLElement>(".agentic-model-message")?.hidden).toBe(true);
    expect(goal.value).toBe("Keep this draft across the profile refresh.");
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(operations.inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: expect.objectContaining({ modelId: second.modelId }), signal: expect.any(AbortSignal),
    });
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    queryButton(host, "Send")?.click();
    await waitFor(() => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(expect.objectContaining({
      sequentialPresetId: second.presetId, modelId: second.modelId,
      goalTextBlocks: ["Keep this draft across the profile refresh."],
    }));
  });

  test("never submits a saved model absent from the authoritative account catalog", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority(
          "inspect",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
    );
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: [
        {
          modelId: "gpt-5.5",
          classification: "recommended" as const,
          ownedBy: "openai",
          createdAt: 3,
        },
      ],
    }));
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
      listProviderAccountModels,
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    const message = host.querySelector<HTMLElement>(".agentic-model-message")!;
    expect(message.hidden).toBe(false);
    expect(message.textContent).toBe("This profile’s saved model is unavailable for this account. Choose another profile or edit it in Settings → Profiles.");
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep my draft until I repair the saved profile.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    queryButton(host, "Send")?.click();
    await Promise.resolve();
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(goal.value).toBe("Keep my draft until I repair the saved profile.");
  });

  test.each(["account_available", "empty"] as const)("blocks the saved model for an %s account catalog without substituting", async (state) => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const listProviderAccountModels = vi.fn(async () => ({
      state: "ready" as const,
      reason: null,
      requestedProviderId: MODEL_PROVIDER,
      providerId: MODEL_PROVIDER,
      providerPluginId: MODEL_PLUGIN,
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"d".repeat(64)}`,
      models: state === "empty" ? [] : [
        {
          modelId: MODEL_ID,
          classification: "account_available" as const,
          ownedBy: "openai",
          createdAt: 1,
        },
        { modelId: "gpt-5.5", classification: "adapter_supported" as const, ownedBy: "openai", createdAt: 2 },
      ],
    }));
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>();
    const inspectModelOnlyRunAuthority = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      listProviderAccountModels, listModelOptions, inspectModelOnlyRunAuthority,
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    const message = host.querySelector<HTMLElement>(".agentic-model-message")!;
    expect(message.hidden).toBe(false);
    expect(message.textContent).toContain("saved model is unavailable for this account");
    expect(message.textContent).toContain("Choose another profile or edit it in Settings → Profiles");
    expect(listProviderAccountModels).toHaveBeenCalledOnce();
    expect(listModelOptions).not.toHaveBeenCalled();
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "This must not run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
  });

  test("requires explicit authorization and moves its durable active state out of the prompt", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const grantModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>()
      .mockImplementation(async ({ selection }) =>
        authority(
          "grant",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      );
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
        authority(
          "inspect",
          "missing",
          selection.modelId,
          selection.executionProfile,
        ),
      ),
      grantModelOnlyRunAuthority,
    });

    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    const authorityPrompt = await waitForElement<HTMLDetailsElement>(
      host,
      ".agentic-run-details",
    );
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-authority-dialog",
    );
    expect(profile.closest(".agentic-session-bar")).toBeNull();
    expect(profile.closest(".agentic-composer")).not.toBeNull();
    const composerEnd = profile.closest(".agentic-composer-footer__end");
    expect(composerEnd).not.toBeNull();
    expect(Array.from(composerEnd?.querySelectorAll("select") ?? [])).toEqual([
      profile,
    ]);
    expect(authorityPrompt.hidden).toBe(false);
    expect(authorityPrompt.open).toBe(true);
    expect(manageAuthority.hidden).toBe(true);
    expect(authorityDialog.open).toBe(false);
    expect(authorityPrompt.querySelector("summary")?.textContent).toBe(
      "Authorization required",
    );
    expect(authorityPrompt.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );
    expect(authorityPrompt.textContent).toContain(
      "Each grant persists independently until revoked",
    );
    expect(host.textContent).not.toContain("Profile & authorization");
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(goal.rows).toBe(2);
    goal.value = "Wait until I explicitly run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Send")?.disabled).toBe(true);

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(host.textContent).toContain(
      "Every grant required by this exact autonomous profile is active",
    );
    expect(authorityPrompt.hidden).toBe(true);
    expect(authorityPrompt.open).toBe(false);
    expect(manageAuthority.hidden).toBe(false);
    expect(manageAuthority.getAttribute("aria-haspopup")).toBe("dialog");
    expect(authorityDialog.open).toBe(false);

    manageAuthority.click();
    expect(authorityDialog.open).toBe(true);
    expect(
      host.querySelector<HTMLButtonElement>(
        'button[data-authority-grant-kind="conversation_history"]',
      )?.hidden,
    ).toBe(false);
    expect(authorityDialog.textContent).toContain(
      "Each grant is independent. Revoking one leaves the other grants active.",
    );
  });

  test("revokes only conversation-history authority through an explicit safe action", async () => {
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockImplementation(async ({ selection }) =>
        historyRevokedAuthority(
          selection.modelId,
          selection.executionProfile,
        ),
      );
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      revokeModelOnlyRunAuthority,
    });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      'button[data-authority-grant-kind="conversation_history"]',
    );
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-authority-dialog",
    );
    await waitFor(() => revoke.hidden === false);
    manageAuthority.click();
    expect(authorityDialog.open).toBe(true);
    revoke.click();

    await waitFor(() => revokeModelOnlyRunAuthority.mock.calls.length === 1);
    expect(
      revokeModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile,
    ).toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    await waitFor(
      () => queryButton(host, "Authorize this profile")?.hidden === false,
    );
    expect(
      host.querySelector(
        'button[data-authority-grant-kind="conversation_history"]',
      ),
    ).toBeNull();
    expect(manageAuthority.hidden).toBe(false);
    expect(authorityDialog.open).toBe(false);
    expect(
      host.querySelector<HTMLDetailsElement>(".agentic-run-details")?.open,
    ).toBe(true);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Authorization required");
    expect(host.textContent).toContain("Leaf model is active");
    expect(host.textContent).toContain(
      "Conversation context is revoked",
    );
  });

  test("selects the complete current native-tool authority from the sequential preset", async () => {
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      toolAuthority("inspect", selection.executionProfile, {
        leaf_model: "active",
        conversation_history: "active",
        memory_retention: "active",
        memory_embedding: "active",
        image_generation: "active",
        web_search: "active",
      }),
    );
    const { host } = await renderAgentic({
      sequentialCatalog: toolSequentialCatalog(),
      inspectModelOnlyRunAuthority,
    });

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 1);
    expect(inspectModelOnlyRunAuthority).toHaveBeenLastCalledWith({
      selection: {
        agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
        expectedAgentProviderPluginId: AGENT_PLUGIN,
        modelProviderId: MODEL_PROVIDER,
        expectedModelProviderPluginId: MODEL_PLUGIN,
        modelId: MODEL_ID,
        executionProfile:
          "agent.run.sequential.conversation_tools_trusted_host.v4",
        conversationAuthorityAgentProviderId: AGENT_PROVIDER,
        expectedConversationAuthorityAgentProviderPluginId: AGENT_PLUGIN,
        memoryMode: "bound",
        memoryPluginId: "ai.branespace.memory",
        memoryRecallProviderId: "ai.branespace.memory.recall",
        memoryObserveProviderId: "ai.branespace.memory.observe",
        memoryScopeId: "default",
        imageGenerationProviderId: "ai.branespace.provider.openai.image",
        imageGenerationProviderPluginId: MODEL_PLUGIN,
        imageGenerationModelId: "gpt-image-1",
        webSearchProviderId: "ai.branespace.provider.openai.web_search",
        webSearchProviderPluginId: MODEL_PLUGIN,
        webSearchModelId: "gpt-5.6",
      },
      signal: expect.any(AbortSignal),
    });
    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [new File(["context"], "context.txt", { type: "text/plain" })],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(
      inspectModelOnlyRunAuthority.mock.calls[1]?.[0].selection,
    ).toMatchObject({
      agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
      executionProfile:
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
      conversationAuthorityAgentProviderId: AGENT_PROVIDER,
      expectedConversationAuthorityAgentProviderPluginId: AGENT_PLUGIN,
      memoryMode: "bound",
      memoryPluginId: "ai.branespace.memory",
      memoryRecallProviderId: "ai.branespace.memory.recall",
      memoryObserveProviderId: "ai.branespace.memory.observe",
      memoryScopeId: "default",
      imageGenerationProviderId: "ai.branespace.provider.openai.image",
      webSearchProviderId: "ai.branespace.provider.openai.web_search",
    });
    const authorityPrompt = await waitForElement<HTMLDetailsElement>(
      host,
      ".agentic-run-details",
    );
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-authority-dialog",
    );
    expect(authorityPrompt.hidden).toBe(true);
    expect(manageAuthority.hidden).toBe(false);
    expect(host.textContent).toContain(
      "image-generation requests and results",
    );
    expect(host.textContent).toContain("bounded Memory processing");
    expect(host.textContent).toContain("Web-search queries and results");
    manageAuthority.click();
    expect(authorityDialog.open).toBe(true);
    expect(
      authorityDialog.querySelectorAll(".agentic-authority-grant-row"),
    ).toHaveLength(6);
    expect(
      Array.from(
        authorityDialog.querySelectorAll<HTMLButtonElement>(
          "button[data-authority-grant-kind]",
        ),
      ).map((button) => button.dataset.authorityGrantKind),
    ).toEqual([
      "conversation_history",
      "memory_retention",
      "memory_embedding",
      "image_generation",
      "web_search",
    ]);
    expect(authorityDialog.textContent).toContain("Memory retention");
    expect(authorityDialog.textContent).toContain("Memory embedding");
    expect(
      queryButton(host, "Revoke conversation-context access")?.hidden,
    ).toBe(true);
  });

  test("keeps partial native-tool grants manageable while offering one full-profile grant", async () => {
    const partial = {
      leaf_model: "active",
      conversation_history: "active",
      memory_retention: "active",
      memory_embedding: "active",
      image_generation: "active",
      web_search: "revoked",
    } as const;
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      toolAuthority("inspect", selection.executionProfile, partial),
    );
    const grantModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["grantModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      toolAuthority("grant", selection.executionProfile, {
        leaf_model: "active",
        conversation_history: "active",
        memory_retention: "active",
        memory_embedding: "active",
        image_generation: "active",
        web_search: "active",
      }),
    );
    const revokeModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["revokeModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      toolAuthority("revoke", selection.executionProfile, {
        leaf_model: "active",
        conversation_history: "active",
        memory_retention: "active",
        memory_embedding: "revoked",
        image_generation: "active",
        web_search: "active",
      }),
    );
    const { host } = await renderAgentic({
      sequentialCatalog: toolSequentialCatalog(),
      inspectModelOnlyRunAuthority,
      grantModelOnlyRunAuthority,
      revokeModelOnlyRunAuthority,
    });

    const authorize = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-actions button:first-child",
    );
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = await waitForElement<HTMLDialogElement>(
      host,
      ".agentic-authority-dialog",
    );
    await waitFor(() => authorize.hidden === false);
    expect(manageAuthority.hidden).toBe(false);
    expect(
      host.querySelector(".agentic-composer .agentic-authority-grant-list"),
    ).toBeNull();
    expect(
      authorityDialog.querySelector(".agentic-authority-grant-list"),
    ).not.toBeNull();

    authorize.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    expect(grantModelOnlyRunAuthority.mock.calls[0]?.[0]).toEqual({
      selection: expect.objectContaining({
        executionProfile:
          "agent.run.sequential.conversation_tools_trusted_host.v4",
        imageGenerationProviderId: "ai.branespace.provider.openai.image",
        webSearchProviderId: "ai.branespace.provider.openai.web_search",
      }),
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => authorize.hidden === true);

    manageAuthority.click();
    const revokeMemoryEmbedding = await waitForElement<HTMLButtonElement>(
      authorityDialog,
      'button[data-authority-grant-kind="memory_embedding"]',
    );
    revokeMemoryEmbedding.click();
    await waitFor(() => revokeModelOnlyRunAuthority.mock.calls.length === 1);
    expect(revokeModelOnlyRunAuthority.mock.calls[0]?.[0]).toEqual({
      selection: expect.objectContaining({
        executionProfile:
          "agent.run.sequential.conversation_tools_trusted_host.v4",
      }),
      grantKind: "memory_embedding",
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => authorize.hidden === false);
    expect(manageAuthority.hidden).toBe(false);
    expect(authorityDialog.open).toBe(false);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("does not retry an ambiguous authority grant when Core is unavailable during reconciliation", async () => {
    const privateGrantFailure = "private-grant-transport-detail";
    const privateInspectionFailure = "private-core-proxy-detail";
    const submitModelOnlyRun = vi.fn<AgenticViewOperations["submitModelOnlyRun"]>();
    const grantModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["grantModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateGrantFailure, "network"));
    const inspectModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockResolvedValueOnce(authority("inspect", "missing"))
      .mockRejectedValueOnce(
        new ApiClientError(privateInspectionFailure, "http", 502),
      );
    const { host } = await renderAgentic({
      submitModelOnlyRun,
      inspectModelOnlyRunAuthority,
      grantModelOnlyRunAuthority,
    });

    const authorize = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-actions button:first-child",
    );
    await waitFor(() => authorize.hidden === false);
    authorize.click();

    await waitFor(() =>
      host.textContent?.includes("Branespace is unavailable or restarting"),
    );
    expect(grantModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(authorize.hidden).toBe(true);
    expect(host.textContent).toContain("The command outcome remains unknown");
    expect(host.textContent).toContain("The command was not retried");
    expect(host.textContent).toContain(
      "Start or restart Branespace, then open the fresh trusted Shell URL it prints",
    );
    expect(host.textContent).not.toContain(privateGrantFailure);
    expect(host.textContent).not.toContain(privateInspectionFailure);
  });

  test("reconciles one ambiguous history revoke without exposing private failure text", async () => {
    const privateFailureText = "credential-and-private-history-must-not-render";
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateFailureText, "network"));
    const inspectModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockImplementationOnce(async ({ selection }) =>
        authority(
          "inspect",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      )
      .mockImplementationOnce(async ({ selection }) =>
        historyRevokedAuthority(
          selection.modelId,
          selection.executionProfile,
        ),
      );
    const { host } = await renderAgentic({
      inspectModelOnlyRunAuthority,
      revokeModelOnlyRunAuthority,
    });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      'button[data-authority-grant-kind="conversation_history"]',
    );
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain(
      "current state was reconciled after an uncertain response",
    );
    expect(host.textContent).not.toContain(privateFailureText);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("fails a rejected history revoke visibly without exposing private failure text", async () => {
    const privateFailureText = "secret-provider-payload-must-not-render";
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateFailureText, "http", 409));
    const { host } = await renderAgentic({ revokeModelOnlyRunAuthority });

    const revoke = await waitForElement<HTMLButtonElement>(
      host,
      'button[data-authority-grant-kind="conversation_history"]',
    );
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => host.textContent?.includes("HTTP 409") === true);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("Core rejected the command");
    expect(host.textContent).not.toContain(privateFailureText);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("reinspects conjunctive history authority across both attachment-profile transitions", async () => {
    const importedFile = new File(["bounded context"], "context.txt", {
      type: "text/plain",
    });
    const inspectModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["inspectModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      authority(
        "inspect",
        "missing",
        selection.modelId,
        selection.executionProfile,
      ),
    );
    const grantModelOnlyRunAuthority = vi.fn<
      AgenticViewOperations["grantModelOnlyRunAuthority"]
    >(async ({ selection }) =>
      authority(
        "grant",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    );
    const { host } = await renderAgentic({
      inspectModelOnlyRunAuthority,
      grantModelOnlyRunAuthority,
      importLocalArtifact: vi.fn(async ({ input }) =>
        completedArtifactImport(input.content),
      ),
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the bounded conversation.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    expect(inspectModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile)
      .toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    expect(host.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );
    expect(queryButton(host, "Send")?.disabled).toBe(true);

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(inspectModelOnlyRunAuthority.mock.calls[1]?.[0].selection).toMatchObject({
      agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
      expectedAgentProviderPluginId: AGENT_PLUGIN,
      modelProviderId: MODEL_PROVIDER,
      expectedModelProviderPluginId: MODEL_PLUGIN,
      modelId: MODEL_ID,
      executionProfile:
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5",
      conversationAuthorityAgentProviderId: AGENT_PROVIDER,
    });
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
    expect(host.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );

    queryButton(host, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 2);
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    host.querySelector<HTMLButtonElement>(".agentic-attachment-remove")?.click();
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 3);
    expect(inspectModelOnlyRunAuthority.mock.calls[2]?.[0].selection.executionProfile)
      .toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(host, "Authorize this profile")?.hidden === false);
  });

  test("does not select a profile by ordering when Core has no default", async () => {
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const { host } = await renderAgentic({
      catalog: { defaultPresetId: null, presets: [preset()] },
      sequentialCatalog: {
        ...defaultSequentialCatalog(),
        defaultPresetId: null,
      },
      inspectModelOnlyRunAuthority: inspect,
    });

    await waitFor(() => host.textContent?.includes("No run profile selected"));
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")?.value,
    ).toBe("");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
  });

  test("explains lost trusted-session authority instead of claiming no profile exists", async () => {
    const { host } = await renderAgenticWithoutCommands();

    await waitFor(() => host.textContent?.includes("could not reattach"));
    const profile = await waitForElement<HTMLSelectElement>(
      host,
      ".agentic-field--profile select",
    );
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(profile.disabled).toBe(true);
    expect(profile.options[0]?.textContent).toBe("Trusted Shell session unavailable");
    expect(goal.disabled).toBe(true);
    expect(host.textContent).not.toContain(
      "No profile is selected implicitly when Core has no default",
    );
  });

  test("preserves an unavailable default and explains why without substituting", async () => {
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const defaultSequential = defaultSequentialCatalog().presets[0]!;
    const unavailable = {
      ...defaultSequential,
      availability: "unavailable",
      availabilityReason: "Configured model is not currently advertised.",
    } as const;
    const { host } = await renderAgentic({
      sequentialCatalog: {
        defaultPresetId: SEQUENTIAL_PRESET_ID,
        presets: [unavailable],
      },
      inspectModelOnlyRunAuthority: inspect,
    });

    await waitFor(() =>
      host.textContent?.includes("Configured model is not currently advertised."),
    );
    expect(
      host.querySelector<HTMLSelectElement>(".agentic-field--profile select")?.value,
    ).toBe(SEQUENTIAL_PRESET_ID);
    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
    expect(host.textContent).toContain("Profile unavailable");
    expect(host.textContent).toContain("Run profile unavailable");
    expect(host.textContent).toContain(
      "This is a profile-binding problem, not an authorization decision.",
    );
    expect(host.textContent).not.toContain(
      "Core requires an explicit decision for this exact profile",
    );
    expect(queryButton(host, "Authorize this profile")?.hidden).toBe(true);
  });

  test("routes a rejected exact authority inspection to onboarding profile repair", async () => {
    const privateFailureText = "private-profile-binding-detail-must-not-render";
    const inspectModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockRejectedValue(
        new ApiClientError(privateFailureText, "http", 422),
      );
    const { host } = await renderAgentic({ inspectModelOnlyRunAuthority });

    await waitFor(() => host.textContent?.includes("Run profile needs repair"));

    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.textContent).toContain("System → Profiles");
    expect(host.textContent).toContain("choose the intended current bindings");
    expect(host.textContent).not.toContain(
      "The Core projection is unavailable or invalid",
    );
    expect(host.textContent).not.toContain(
      "Core could not inspect authorization",
    );
    expect(host.textContent).not.toContain(privateFailureText);
    expect(queryButton(host, "Authorize this profile")?.hidden).toBe(true);
    const send = queryButton(host, "Send");
    expect(send?.disabled).toBe(true);
    expect(send?.dataset.uiTooltip).toBe(
      "Review this run profile in System → Profiles",
    );
  });

  test("uses an unavailable model-only preset solely as the authority companion identity", async () => {
    const inspectModelOnlyRunAuthority = vi.fn(
      async ({ selection }: Parameters<AgenticViewOperations["inspectModelOnlyRunAuthority"]>[0]) =>
        authority("inspect", "active", selection.modelId),
    );
    const unavailable = preset({
      availability: "unavailable",
      availabilityReason: "The selected model is unavailable from the exact provider.",
    });
    const { host } = await renderAgentic({
      catalog: { defaultPresetId: PRESET_ID, presets: [unavailable] },
      inspectModelOnlyRunAuthority,
    });

    expect(host.querySelector(".agentic-field--model")).toBeNull();
    expect(host.textContent).not.toContain(
      "The selected model is unavailable from the exact provider.",
    );
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 1);
    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledWith({
      selection: expect.objectContaining({
        conversationAuthorityAgentProviderId: AGENT_PROVIDER,
        modelId: MODEL_ID,
      }),
      signal: expect.any(AbortSignal),
    });
  });

  test("shows the shared loading indicator for a pending local artifact import and hides it when settled", async () => {
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const pendingImport = deferred<LocalArtifactImportOutcome>();
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(() => pendingImport.promise);
    const { host } = await renderAgentic({ importLocalArtifact });
    const indicator = host.querySelector<HTMLElement>(
      ".agentic-attachment-loading",
    );
    expect(indicator?.hidden).toBe(true);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => importLocalArtifact.mock.calls.length === 1);
    expect(indicator?.hidden).toBe(false);
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.classList.contains("ui-loading-indicator--circular")).toBe(
      true,
    );
    expect(indicator?.textContent).toContain("Importing workspace.png");
    expect(
      indicator
        ?.querySelector(".ui-loading-indicator__graphic")
        ?.getAttribute("aria-hidden"),
    ).toBe("true");

    pendingImport.resolve(completedArtifactImport(importedFile));
    await waitFor(() => indicator?.hidden === true);
    expect(host.textContent).toContain("1 file was stored locally");
  });

  test("imports selected files and submits exact durable selectors under persistent context authority", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const objectUrls = mockObjectUrls();
    disposers.push(objectUrls.disposable);
    const importLocalArtifact = vi
      .fn<AgenticViewOperations["importLocalArtifact"]>()
      .mockResolvedValue(completedArtifactImport(importedFile));
    const { host, operations } = await renderAgentic({
      importLocalArtifact,
      submitModelOnlyRun,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Inspect the selected image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    const attachments = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(attachments, "files", {
      configurable: true,
      value: [importedFile],
    });
    attachments.dispatchEvent(new Event("change", { bubbles: true }));

    await waitFor(() => importLocalArtifact.mock.calls.length === 1);
    expect(importLocalArtifact).toHaveBeenCalledWith({
      input: {
        content: importedFile,
        displayName: "workspace.png",
        mediaType: "image/png",
      },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("1 file was stored locally"));
    expect(host.textContent).toContain("workspace.png");
    expect(objectUrls.create).toHaveBeenCalledWith(importedFile);
    const preview = host.querySelector<HTMLImageElement>(
      ".agentic-attachment-preview__image",
    );
    expect(preview?.getAttribute("src")).toBe("blob:workspace-preview");
    expect(
      preview?.closest<HTMLElement>(".agentic-attachment-item")?.dataset
        .uiTooltip,
    )
      .toContain("image/png");
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    expect(host.querySelector(".agentic-attachment-consent__input")).toBeNull();
    queryButton(host, "Send")?.click();

    await waitFor(() => submitModelOnlyRun.mock.calls.length === 1);
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith({
      sessionId: SESSION_ID,
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      sequentialPresetId: SEQUENTIAL_PRESET_ID,
      sequentialPresetRevision: SEQUENTIAL_PRESET_REVISION,
      modelId: MODEL_ID,
      goalTextBlocks: ["Inspect the selected image."],
      attachments: [completedArtifactImport(importedFile).artifact],
      attachmentEgressConfirmed: true,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
    expect(objectUrls.revoke).toHaveBeenCalledWith("blob:workspace-preview");
    expect(host.textContent).toContain("workspace.png");
    expect(
      host.querySelector<HTMLElement>(".agentic-turn-attachment")?.dataset
        .uiTooltip,
    ).toBeUndefined();
  });

  test.each(["completed", "failed", "cancelled", "outcome_unknown"] as const)(
    "defers next-message authorization after an attached submission until the turn is %s",
    async (terminalState) => {
      const file = new File(["bounded example"], "example.txt", { type: "text/plain" });
      const imported = completedArtifactImport(file).artifact;
      if (imported === null) throw new TypeError("Expected imported artifact.");
      const completed: AgentSessionTurn = {
        ...completedSessionTurn(["Inspect this example."], completedSubmission()),
        attachments: [{ ...imported, position: 1 }],
        attachmentEgressConfirmed: true,
      };
      const running: AgentSessionTurn = {
        ...completed,
        state: "running",
        revision: 2,
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "dispatch_started",
        terminalAt: null,
      };
      const inspectModelOnlyRunAuthority = vi.fn<
        AgenticViewOperations["inspectModelOnlyRunAuthority"]
      >(async ({ selection }) => authority(
        "inspect",
        selection.executionProfile === "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
          ? "active" : "missing",
        selection.modelId,
        selection.executionProfile,
      ));
      const submitAgentSessionTurn = vi.fn<
        NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>
      >(async () => ({ turn: running, duplicate: false }));
      let emitSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
      const { host, operations } = await renderAgentic({
        inspectModelOnlyRunAuthority,
        submitAgentSessionTurn,
        streamAgentSession: async ({ onSnapshot, signal }) => {
          emitSnapshot = onSnapshot;
          await waitForAbort(signal);
        },
      });
      const attachments = await waitForElement<HTMLInputElement>(host, 'input[type="file"]');
      Object.defineProperty(attachments, "files", { configurable: true, value: [file] });
      attachments.dispatchEvent(new Event("change", { bubbles: true }));
      const goal = await waitForElement<HTMLTextAreaElement>(host, ".agentic-field--goal textarea");
      goal.value = "Inspect this example.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);

      queryButton(host, "Send")?.click();
      await waitFor(() => host.querySelector(".agentic-attachment-item") === null);
      await waitFor(() => host.textContent?.includes("Working…"));
      const prompt = await waitForElement<HTMLDetailsElement>(host, ".agentic-run-details");
      expect(prompt.hidden).toBe(true);
      expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
      expect(queryButton(host, "Send")?.disabled).toBe(true);

      const terminal: AgentSessionTurn = terminalState === "completed" ? completed : {
        ...completed,
        state: terminalState,
        outputMessageId: null,
        outputTextBlocks: [],
        reasonCode: "bound_model_failed",
      };
      emitSnapshot?.(sessionWithTurn(emptySession(), terminal));
      await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 3);
      await waitFor(() => host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden === true);
      expect(inspectModelOnlyRunAuthority.mock.calls[2]?.[0].selection.executionProfile)
        .toBe(terminalState === "completed"
          ? "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
          : "agent.run.sequential.conversation_tools_trusted_host.v4");
      expect(prompt.hidden).toBe(terminalState === "completed");
      expect(queryButton(host, "Authorize this profile")?.hidden).toBe(terminalState === "completed");
      goal.value = "Start a separate next message.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      expect(queryButton(host, "Send")?.disabled).toBe(terminalState !== "completed");
      expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
      expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    },
  );

  test("reuses completed input attachments from transcript controls and resets a next-turn exclusion", async () => {
    const importedFile = new File(["local image bytes"], "workspace.png", {
      type: "image/png",
    });
    const imported = completedArtifactImport(importedFile).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const priorTurn: AgentSessionTurn = {
      ...completedSessionTurn(["Inspect this image."], completedSubmission()),
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
      outputArtifacts: [
        {
          ...imported,
          position: 1,
          sessionId: SESSION_ID,
          turnId: "4aaaaaaa-0000-4000-8000-000000000004",
        },
      ],
    };
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockImplementation(async (submission) => {
        const callNumber = submitAgentSessionTurn.mock.calls.length;
        return {
          turn: {
            ...completedSessionTurn(
              submission.goalTextBlocks,
              completedSubmission(),
            ),
            turnId: `${callNumber}aaaaaaa-0000-4000-8000-000000000004`,
            submittedMessageId: `${callNumber}aaaaaaa-0000-4000-8000-000000000005`,
            outputMessageId: `${callNumber}aaaaaaa-0000-4000-8000-000000000006`,
            attachments: (submission.attachments ?? []).map(
              (attachment, index) => ({
                ...attachment,
                position: index + 1,
              }),
            ),
            attachmentEgressConfirmed:
              submission.attachmentEgressConfirmed ?? false,
          },
          duplicate: false,
        };
      });
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), priorTurn),
      submitAgentSessionTurn,
    });

    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".agentic-attachment-status")?.dataset
        .visible,
    ).toBe("false");
    expect(host.querySelector(".agentic-turn-attachment")?.textContent).toContain(
      "workspace.png",
    );
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    queryArtifactContextButton(host, "Don’t use in next prompt")?.click();
    await waitFor(
      () => queryArtifactContextButton(host, "Use in next prompt") !== undefined,
    );

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Describe it without resending the file.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 1);
    expect(submitAgentSessionTurn.mock.calls[0]?.[0]).toEqual(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );

    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    goal.value = "Now revise the original image.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => submitAgentSessionTurn.mock.calls.length === 2);
    expect(submitAgentSessionTurn.mock.calls[1]?.[0]).toEqual(
      expect.objectContaining({
        attachments: [imported],
        attachmentEgressConfirmed: true,
      }),
    );
    await waitFor(
      () => host.querySelectorAll(".agentic-turn-attachment").length === 1,
    );
  });

  test("toggles context from a failed first appearance when a later completed turn makes the exact version eligible", async () => {
    const imported = completedArtifactImport(
      new File(["retry bytes"], "retry.txt", { type: "text/plain" }),
    ).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const first: AgentSessionTurn = {
      ...completedSessionTurn(["Try this file."], completedSubmission()),
      turnId: "7aaaaaaa-0000-4000-8000-000000000007",
      submittedMessageId: "7aaaaaaa-0000-4000-8000-000000000008",
      state: "failed",
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "bound_model_failed",
      reason: "The first attempt failed.",
    };
    const completed: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Try the same exact version again."],
        completedSubmission(),
      ),
      turnId: "8aaaaaaa-0000-4000-8000-000000000008",
      submittedMessageId: "8aaaaaaa-0000-4000-8000-000000000009",
      outputMessageId: "8aaaaaaa-0000-4000-8000-000000000010",
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
    };
    const latest = sessionWithTurn(emptySession(), completed);
    const durableSession: AgentSessionView = {
      ...latest,
      summary: { ...latest.summary, turnCount: 2 },
      turns: [first, completed],
    };
    const { host, operations } = await renderAgentic({ durableSession });

    const userMessages = host.querySelectorAll(
      ".agentic-session-message--user",
    );
    expect(
      userMessages[0]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(1);
    expect(
      userMessages[1]?.querySelectorAll(".agentic-turn-attachment"),
    ).toHaveLength(0);
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Don’t use in next prompt") !==
        undefined,
    );
    queryArtifactContextButton(host, "Don’t use in next prompt")?.click();
    await waitFor(
      () =>
        queryArtifactContextButton(host, "Use in next prompt") !== undefined,
    );
    expect(host.querySelectorAll(".agentic-turn-attachment")).toHaveLength(1);
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Continue without the retry file.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );
  });

  test("deduplicates exact completed versions and admits only the newest bounded file context", async () => {
    const baseTurn = completedSessionTurn(
      ["Create several files."],
      completedSubmission(),
    );
    const artifacts = Array.from({ length: 10 }, (_, offset) => {
      const index = offset + 1;
      return {
        position: index,
        sessionId: SESSION_ID,
        turnId: baseTurn.turnId,
        artifactId: `brane_${String(index).padStart(32, "0")}`,
        versionId: `brane_${String(index + 10).padStart(32, "0")}`,
        contentObjectId: String(index % 10).repeat(64),
        displayName: `file-${index}.bin`,
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      } as const;
    });
    const turn: AgentSessionTurn = {
      ...baseTurn,
      attachments: [{ ...artifacts[0]!, position: 1 }],
      outputArtifacts: artifacts,
    };
    const { host, operations } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), turn),
    });

    expect(host.querySelector(".agentic-attachment-item")).toBeNull();
    expect(host.textContent).not.toContain("bounded next-turn context omitted");
    expect(
      queryArtifactContextButton(host, "Use in next prompt", "file-1.bin"),
    ).toBeUndefined();
    queryArtifactContextButton(
      host,
      "Don’t use in next prompt",
      "file-10.bin",
    )?.click();
    await waitFor(
      () =>
        queryArtifactContextButton(
          host,
          "Use in next prompt",
          "file-10.bin",
        ) !== undefined,
    );
    expect(
      host.querySelector<HTMLElement>(".agentic-attachment-status")?.dataset
        .visible,
    ).toBe("false");
    expect(host.textContent).not.toContain("bounded next-turn context omitted");
    expect(
      queryArtifactContextButton(host, "Use in next prompt", "file-1.bin"),
    ).toBeUndefined();
    queryArtifactContextButton(
      host,
      "Use in next prompt",
      "file-10.bin",
    )?.click();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use the bounded files.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(
      vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]?.[0].attachments?.map(
        (artifact) => artifact.versionId,
      ),
    ).toEqual(artifacts.slice(2).map((artifact) => artifact.versionId));
  });

  test("keeps arbitrary pending files selectable and gives them priority over completed context bounds", async () => {
    const baseTurn = completedSessionTurn(
      ["Create bounded context."],
      completedSubmission(),
    );
    const completedArtifacts = Array.from({ length: 8 }, (_, offset) => {
      const index = offset + 1;
      return {
        position: index,
        sessionId: SESSION_ID,
        turnId: baseTurn.turnId,
        artifactId: `brane_${String(index + 30).padStart(32, "0")}`,
        versionId: `brane_${String(index + 40).padStart(32, "0")}`,
        contentObjectId: String((index + 1) % 10).repeat(64),
        displayName: `completed-${index}.bin`,
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      } as const;
    });
    const pendingArtifacts: readonly ImportedLocalArtifact[] = [
      {
        artifactId: `brane_${"a".repeat(32)}`,
        versionId: `brane_${"b".repeat(32)}`,
        contentObjectId: "d".repeat(64),
        displayName: "pending-a.bin",
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      },
      {
        artifactId: `brane_${"c".repeat(32)}`,
        versionId: `brane_${"d".repeat(32)}`,
        contentObjectId: "e".repeat(64),
        displayName: "pending-b.bin",
        mediaType: "application/octet-stream",
        contentSizeBytes: 2 * 1024 * 1024,
      },
    ];
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(async ({ input }) => {
      const artifact = pendingArtifacts.find(
        (candidate) => candidate.displayName === input.displayName,
      );
      if (artifact === undefined) throw new TypeError("Unexpected test file.");
      return {
        resultState: "completed",
        resultReason: "stored",
        artifactId: artifact.artifactId,
        artifact,
      };
    });
    const { host, operations } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), {
        ...baseTurn,
        outputArtifacts: completedArtifacts,
      }),
      importLocalArtifact,
    });
    const input = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    expect(input.hasAttribute("accept")).toBe(false);
    Object.defineProperty(input, "files", {
      configurable: true,
      value: [
        new File(["a"], "pending-a.bin", {
          type: "application/octet-stream",
        }),
        new File(["b"], "pending-b.bin", {
          type: "application/octet-stream",
        }),
      ],
    });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => importLocalArtifact.mock.calls.length === 2);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Use pending files first.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(
      vi.mocked(operations.submitAgentSessionTurn!).mock.calls[0]?.[0].attachments?.map(
        (artifact) => artifact.versionId,
      ),
    ).toEqual([
      ...pendingArtifacts.map((artifact) => artifact.versionId),
      ...completedArtifacts.slice(2).map((artifact) => artifact.versionId),
    ]);
  });

  test("fails closed for automatic artifact context when a 2,001-turn session exceeds bounded pagination", async () => {
    const summary = {
      ...emptySession().summary,
      turnCount: 2_001,
    };
    const template = completedSessionTurn([], completedSubmission());
    const oldArtifact = {
      position: 1,
      sessionId: SESSION_ID,
      turnId: "turn-1",
      artifactId: `brane_${"8".repeat(32)}`,
      versionId: `brane_${"9".repeat(32)}`,
      contentObjectId: "c".repeat(64),
      displayName: "old-prefix-file.pdf",
      mediaType: "application/pdf",
      contentSizeBytes: 1,
    } as const;
    const getAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["getAgentSession"]>
    >(async ({ afterSequence }) => {
      const start = afterSequence ?? 0;
      const turns = Array.from({ length: 100 }, (_, offset) => {
        const sequence = start + offset + 1;
        return {
          ...template,
          turnId: `turn-${sequence}`,
          submittedMessageId: `submitted-${sequence}`,
          outputMessageId: `output-${sequence}`,
          submittedTextBlocks: [],
          outputTextBlocks: [],
          outputArtifacts: sequence === 1 ? [oldArtifact] : [],
          acceptedEventSequence: sequence,
          latestEventSequence: sequence,
        } satisfies AgentSessionTurn;
      });
      return {
        summary,
        turns,
        hasMore: true,
        nextCursor: start + 100,
      };
    });
    const pendingFile = new File(["pending"], "pending-only.png", {
      type: "image/png",
    });
    const pendingArtifact = completedArtifactImport(pendingFile).artifact;
    if (pendingArtifact === null) {
      throw new TypeError("Expected pending artifact.");
    }
    const importLocalArtifact = vi.fn<
      AgenticViewOperations["importLocalArtifact"]
    >(async () => ({
      resultState: "completed",
      resultReason: "stored",
      artifactId: pendingArtifact.artifactId,
      artifact: pendingArtifact,
    }));
    const { host, operations } = await renderAgentic({
      durableSession: { summary, turns: [], hasMore: true, nextCursor: null },
      getAgentSession,
      importLocalArtifact,
    });

    await waitFor(() => getAgentSession.mock.calls.length === 20);
    expect(host.textContent).toContain(
      "bounded session read could not prove the newest eligible versions",
    );
    expect(host.textContent).toContain(
      "no prior conversation files will be sent",
    );
    expect(
      queryArtifactContextButton(
        host,
        "Don’t use in next prompt",
        oldArtifact.displayName,
      ),
    ).toBeUndefined();
    expect(
      queryArtifactContextButton(
        host,
        "Use in next prompt",
        oldArtifact.displayName,
      ),
    ).toBeUndefined();

    const input = await waitForElement<HTMLInputElement>(
      host,
      'input[type="file"]',
    );
    Object.defineProperty(input, "files", {
      configurable: true,
      value: [pendingFile],
    });
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await waitFor(() => importLocalArtifact.mock.calls.length === 1);

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Continue without unproved prior files.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [pendingArtifact],
        attachmentEgressConfirmed: true,
      }),
    );
  });

  test("never selects completed artifacts from an archived session", async () => {
    const imported = completedArtifactImport(
      new File(["archived"], "archived.png", { type: "image/png" }),
    ).artifact;
    if (imported === null) throw new TypeError("Expected imported artifact.");
    const turn: AgentSessionTurn = {
      ...completedSessionTurn(["Archived input."], completedSubmission()),
      attachments: [{ ...imported, position: 1 }],
      attachmentEgressConfirmed: true,
    };
    const view = sessionWithTurn(emptySession(), turn);
    const archivedView: AgentSessionView = {
      ...view,
      summary: { ...view.summary, archived: true },
    };
    const { host, operations } = await renderAgentic({
      durableSession: archivedView,
    });

    expect(
      host.querySelector("button[data-artifact-context-action]"),
    ).toBeNull();
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Do not reuse archived material.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(
      () => vi.mocked(operations.submitAgentSessionTurn!).mock.calls.length === 1,
    );
    expect(operations.submitAgentSessionTurn).toHaveBeenCalledWith(
      expect.objectContaining({
        attachments: [],
        attachmentEgressConfirmed: false,
      }),
    );
  });

  test("locks the view after an uncertain run outcome and never submits twice", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue({
        state: "outcome_unknown",
        attemptId: "attempt-unknown",
        result: null,
      });
    const { host } = await renderAgentic({ submitModelOnlyRun });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Do not retry this effect.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes("acceptance response was uncertain"));
    const locked = queryButton(host, "Locked pending reconciliation");
    expect(locked?.disabled).toBe(true);
    host.querySelector("form")?.dispatchEvent(
      new SubmitEvent("submit", { bubbles: true, cancelable: true }),
    );
    await Promise.resolve();
    expect(submitModelOnlyRun).toHaveBeenCalledTimes(1);
  });

  test("keeps a trailing-space message editable after a local pre-dispatch failure", async () => {
    const priorTurn = completedSessionTurn(
      ["Thank you. You did an awesome job."],
      completedSubmission(),
    );
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError(
          "Agent session goal block is invalid.",
          "invalid_request",
        ),
      );
    const { host } = await renderAgentic({
      durableSession: sessionWithTurn(emptySession(), priorTurn),
      submitAgentSessionTurn,
    });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    const message = "The C++ is one of the greatest programming languages. ";
    goal.value = message;
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    queryButton(host, "Send")?.click();

    await waitFor(() =>
      host.textContent?.includes(
        "The message could not be prepared locally, so nothing was sent.",
      ),
    );
    expect(goal.value).toBe(message);
    expect(goal.disabled).toBe(false);
    expect(queryButton(host, "Send")?.disabled).toBe(false);
    expect(host.textContent).not.toContain("acceptance response was uncertain");
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    expect(
      host.querySelector(".agentic-result-card .agentic-facts")?.textContent,
    ).toBe("");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
  });

  test("does not present prior turn identifiers as facts for an uncertain message", async () => {
    const priorTurn = completedSessionTurn(
      ["Thank you. You did an awesome job."],
      completedSubmission(),
    );
    const priorSession = sessionWithTurn(emptySession(), priorTurn);
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(priorSession);
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(new ApiClientError("lost response", "network"));
    const { host } = await renderAgentic({
      durableSession: priorSession,
      getAgentSession,
      submitAgentSessionTurn,
    });
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Reconcile this message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);

    queryButton(host, "Send")?.click();

    await waitFor(() =>
      host.textContent?.includes(
        "acceptance response was uncertain and no new turn is yet visible",
      ),
    );
    expect(
      host.querySelector(".agentic-result-card .agentic-notice--warning"),
    ).not.toBeNull();
    expect(getAgentSession.mock.calls.length).toBeGreaterThanOrEqual(2);
    expect(
      host.querySelector(".agentic-result-card .agentic-facts")?.textContent,
    ).toBe("");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
  });

  test("keeps unknown function-tool acceptance locked when recovery is pending and another tab adds a canonical turn", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockResolvedValue(null);
    const unrelated = completedSessionTurn(["Message from another tab."], completedSubmission());
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "My original message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    visible = sessionWithTurn(emptySession(), unrelated);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(host.textContent).toContain("Message from another tab.");
    expect(goal.value).toBe("My original message.");
    expect(goal.disabled).toBe(true);
    expect(queryButton(host, "Locked pending reconciliation")?.disabled).toBe(true);
    expect(tools.recoverSubmission.mock.calls.length).toBeGreaterThan(1);
    expect(tools.observeInitial).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("resumes unknown function-tool acceptance only after its exact queued receipt is recovered", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    let visible = emptySession();
    let receiptAvailable = false;
    tools.recoverSubmission.mockImplementation(async () => {
      if (!receiptAvailable) return null;
      visible = sessionWithTurn(emptySession(), turn);
      return { turn, duplicate: true };
    });
    const review = toolReview("recovered-initial-review");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot, signal }) => {
      onSnapshot(visible);
      if (visible.summary.activeTurnId !== null) await waitForAbort(signal);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host, operations } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(queryButton(host, "Locked pending reconciliation")?.disabled).toBe(true);
    expect(goal.value).toBe("hi");
    expect(tools.observeInitial).not.toHaveBeenCalled();
    receiptAvailable = true;
    await vi.advanceTimersByTimeAsync(1_500);
    expect(tools.recoverSubmission).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, signal: expect.any(AbortSignal) }));
    expect(tools.observeInitial).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, turnId: turn.turnId }));
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    const recoveredCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(recoveredCount);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
  });

  test.each(["queued", "failed"] as const)("displays the canonical %s turn while exact receipt recovery for unknown function-tool acceptance is still pending", async (state) => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn(state);
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    tools.recoverSubmission.mockImplementation(() => receipt.promise);
    const review = toolReview("receipt-after-canonical-turn");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    visible = sessionWithTurn(emptySession(), turn);
    await vi.advanceTimersByTimeAsync(1_500);
    expect(getAgentSession.mock.calls.length).toBeGreaterThan(2);
    expect(host.textContent).toContain("1 exchange");
    expect(host.querySelectorAll(`[data-turn-id="${turn.turnId}"]`).length).toBeGreaterThan(0);
    expect(goal.value).toBe("hi");
    expect(queryButton(host, "Locked pending reconciliation")?.disabled).toBe(true);
    expect(tools.observeInitial).not.toHaveBeenCalled();
    receipt.resolve({ turn, duplicate: true });
    await vi.advanceTimersByTimeAsync(750);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    if (state === "queued") {
      const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
      expect(panel.hidden).toBe(false);
      expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
      expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    } else {
      expect(host.textContent).toContain(turn.reason);
      expect(goal.disabled).toBe(false);
      expect(queryButton(host, "Send")).toBeDefined();
      expect(tools.observeInitial).not.toHaveBeenCalled();
    }
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("retains an exact receipt for unknown function-tool acceptance when it arrives after the recovery read deadline", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    tools.recoverSubmission.mockResolvedValue(null)
      .mockResolvedValueOnce(null)
      .mockImplementationOnce(() => receipt.promise);
    const review = toolReview("receipt-after-read-deadline");
    tools.observeInitial.mockResolvedValueOnce({
      revision: 1, state: "prepared", jobId: null, runId: null,
      toolPresenterReady: false, review,
    });
    let visible = emptySession();
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => visible);
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot, signal }) => {
      onSnapshot(visible);
      if (visible.summary.activeTurnId !== null) await waitForAbort(signal);
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(750);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(2);
    const signal = tools.recoverSubmission.mock.calls[1]![0].signal!;
    expect(signal.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(8_000);
    expect(signal.aborted).toBe(true);
    expect(goal.value).toBe("hi");
    expect(tools.observeInitial).not.toHaveBeenCalled();
    visible = sessionWithTurn(emptySession(), turn);
    receipt.resolve({ turn, duplicate: true });
    await vi.advanceTimersByTimeAsync(750);
    const panel = host.querySelector<HTMLElement>(".agentic-tool-consent")!;
    expect(panel.hidden).toBe(false);
    expect(panel.querySelector("pre")?.textContent).toBe(review.rendering);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    expect(tools.observeInitial).toHaveBeenCalledWith(expect.objectContaining({ sessionId: SESSION_ID, turnId: turn.turnId }));
    expect(goal.value).toBe("");
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(2);
    expect(tools.observeInitial.mock.calls.map(([request]) => request.afterRevision)).toEqual([0, 1]);
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test.each([
    { failedReads: 0, queuedReceipt: false },
    { failedReads: 2, queuedReceipt: false },
    { failedReads: 0, queuedReceipt: true },
  ])("reconciles unknown function-tool acceptance after an empty closing stream (failed reads: $failedReads, queued receipt: $queuedReceipt)", async ({ failedReads, queuedReceipt }) => {
    const profile = CONVERSATION_TOOL_PROFILE;
    const failedTurn = functionToolSessionTurn("failed");
    const terminal = sessionWithTurn(emptySession(), failedTurn);
    let visible = emptySession();
    let readCount = 0;
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>(async () => {
      readCount += 1;
      if (readCount <= 3) return emptySession();
      if (readCount <= 3 + failedReads) throw new ApiClientError("Temporarily unavailable", "network");
      visible = terminal;
      return visible;
    });
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(visible);
    });
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    tools.recoverSubmission.mockImplementation(async () =>
      visible.summary.latestTurnId === failedTurn.turnId
        ? { turn: queuedReceipt ? functionToolSessionTurn("queued") : failedTurn, duplicate: true }
        : null);
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: profile.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(streamAgentSession).toHaveBeenCalled();
    expect(getAgentSession).toHaveBeenCalledTimes(2);
    expect(queryButton(host, "Locked pending reconciliation")?.disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(4_500);
    expect(host.textContent).toContain(failedTurn.reason);
    expect(host.textContent).toContain("1 exchange");
    expect(host.querySelectorAll(`[data-turn-id="${failedTurn.turnId}"]`).length).toBeGreaterThan(0);
    expect(goal.disabled).toBe(false);
    expect(goal.value).toBe("");
    expect(queryButton(host, "Locked pending reconciliation")).toBeUndefined();
    expect(queryButton(host, "Send")).toBeDefined();
    expect(host.textContent).not.toContain("no new turn is yet visible");
    expect(tools.submit).toHaveBeenCalledOnce();
    expect(tools.recoverSubmission).toHaveBeenCalled();
    expect(tools.observeInitial).not.toHaveBeenCalled();
    const settledReadCount = getAgentSession.mock.calls.length;
    const settledStreamCount = streamAgentSession.mock.calls.length;
    const settledRecoveryCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(getAgentSession).toHaveBeenCalledTimes(settledReadCount);
    expect(streamAgentSession).toHaveBeenCalledTimes(settledStreamCount);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(settledRecoveryCount);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("stops unknown function-tool acceptance recovery polls when the view is disposed", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(emptySession());
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(1_500);
    expect(getAgentSession.mock.calls.length).toBeGreaterThan(2);
    expect(queryButton(host, "Locked pending reconciliation")?.disabled).toBe(true);
    expect(tools.recoverSubmission).toHaveBeenCalled();
    await disposeRenderedAgenticViews();
    const stoppedReadCount = getAgentSession.mock.calls.length;
    const stoppedStreamCount = streamAgentSession.mock.calls.length;
    const stoppedRecoveryCount = tools.recoverSubmission.mock.calls.length;
    await vi.advanceTimersByTimeAsync(5_000);
    expect(getAgentSession).toHaveBeenCalledTimes(stoppedReadCount);
    expect(streamAgentSession).toHaveBeenCalledTimes(stoppedStreamCount);
    expect(tools.recoverSubmission).toHaveBeenCalledTimes(stoppedRecoveryCount);
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("aborts unknown function-tool acceptance recovery on disposal and ignores a late queued receipt", async () => {
    const tools = functionToolOperations();
    tools.submit.mockRejectedValue(new ApiClientError("Acceptance response lost", "network"));
    const turn = functionToolSessionTurn("queued");
    const receipt = deferred<{ turn: AgentSessionTurn; duplicate: boolean } | null>();
    tools.recoverSubmission.mockImplementation(() => receipt.promise);
    const getAgentSession = vi.fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValue(emptySession());
    const streamAgentSession = vi.fn<NonNullable<AgenticViewOperations["streamAgentSession"]>>(async ({ onSnapshot }) => {
      onSnapshot(emptySession());
    });
    vi.useFakeTimers();
    const pending = renderAgentic({ functionTools: tools, getAgentSession, streamAgentSession,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] } });
    await vi.advanceTimersByTimeAsync(250);
    const { host } = await pending;
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = "hi";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    const signal = tools.recoverSubmission.mock.calls[0]![0].signal!;
    expect(signal.aborted).toBe(false);
    const disposing = disposeRenderedAgenticViews();
    await vi.advanceTimersByTimeAsync(0);
    expect(signal.aborted).toBe(true);
    receipt.resolve({ turn, duplicate: true });
    await disposing;
    await vi.advanceTimersByTimeAsync(3_000);
    expect(tools.recoverSubmission).toHaveBeenCalledOnce();
    expect(tools.observeInitial).not.toHaveBeenCalled();
    expect(tools.decideInitial).not.toHaveBeenCalled();
    expect(tools.submit).toHaveBeenCalledOnce();
  });

  test("reconciles a confirmed acceptance without presenting it as uncertain", async () => {
    const acceptedTurn = completedSessionTurn(
      ["Keep the accepted message."],
      completedSubmission(),
    );
    const acceptedSession = sessionWithTurn(emptySession(), acceptedTurn);
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockResolvedValue(acceptedSession);
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted projection unavailable", "invalid_json", 202),
      );
    const { host } = await renderAgentic({
      getAgentSession,
      submitAgentSessionTurn,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the accepted message.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();

    await waitFor(() => host.textContent?.includes("Keep the accepted message."));
    expect(host.textContent).not.toContain("acceptance response was uncertain");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    expect(getAgentSession.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  test("keeps a newer terminal stream snapshot after an older reconciliation read fails", async () => {
    const failedTurn: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Keep the durable terminal result."],
        completedSubmission(),
      ),
      state: "failed",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "agent_run_failed",
      reason: "The Agent Run did not complete successfully.",
    };
    const failedSession = sessionWithTurn(emptySession(), failedTurn);
    let rejectReconciliation: ((reason?: unknown) => void) | undefined;
    const reconciliation = new Promise<AgentSessionView>((_resolve, reject) => {
      rejectReconciliation = reject;
    });
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockImplementationOnce(() => reconciliation);
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async (options) => {
      publishSnapshot = options.onSnapshot;
      await waitForAbort(options.signal);
    });
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted response lost", "network"),
      );
    const { host } = await renderAgentic({
      getAgentSession,
      streamAgentSession,
      submitAgentSessionTurn,
    });

    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    goal.value = "Keep the durable terminal result.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    await waitFor(() => queryButton(host, "Send")?.disabled === false);
    queryButton(host, "Send")?.click();
    await waitFor(() => getAgentSession.mock.calls.length === 2);
    await waitFor(() => publishSnapshot !== undefined);

    publishSnapshot?.(failedSession);
    await waitFor(() =>
      host.textContent?.includes("The Agent Run did not complete successfully."),
    );
    rejectReconciliation?.(new ApiClientError("offline", "network"));

    await waitFor(() => goal.disabled === false);
    expect(
      host.querySelector(".agentic-session-status")?.textContent,
    ).toBe("");
    expect(host.textContent).not.toContain("Reconnecting…");
    expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
  });

  test("cancels a scheduled recovery poll when a half-open stream resumes", async () => {
    const failedTurn: AgentSessionTurn = {
      ...completedSessionTurn(
        ["Recover this durable conversation."],
        completedSubmission(),
      ),
      state: "failed",
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "agent_run_failed",
      reason: "The Agent Run did not complete successfully.",
    };
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(emptySession())
      .mockRejectedValueOnce(new ApiClientError("offline", "network"));
    let publishSnapshot: ((snapshot: AgentSessionView) => void) | undefined;
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async (options) => {
      publishSnapshot = options.onSnapshot;
      await waitForAbort(options.signal);
    });
    const submitAgentSessionTurn = vi
      .fn<NonNullable<AgenticViewOperations["submitAgentSessionTurn"]>>()
      .mockRejectedValue(
        new ApiClientError("accepted response lost", "network"),
      );
    const clearTimeout = vi.spyOn(window, "clearTimeout");
    try {
      const { host } = await renderAgentic({
        getAgentSession,
        streamAgentSession,
        submitAgentSessionTurn,
      });

      const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
      goal.value = "Recover this durable conversation.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")?.click();
      await waitFor(
        () => queryButton(host, "Locked pending reconciliation") !== undefined,
      );
      await waitFor(() => publishSnapshot !== undefined);
      expect(host.textContent).toContain("Reconnecting…");
      const clearCountBeforeSnapshot = clearTimeout.mock.calls.length;

      publishSnapshot?.(sessionWithTurn(emptySession(), failedTurn));

      await waitFor(() => goal.disabled === false);
      expect(clearTimeout.mock.calls.length).toBeGreaterThan(
        clearCountBeforeSnapshot,
      );
      expect(host.textContent).not.toContain("Reconnecting…");
      expect(submitAgentSessionTurn).toHaveBeenCalledTimes(1);
    } finally {
      clearTimeout.mockRestore();
    }
  });

  test("retries a failed active durable read at the 750 ms fallback cadence", async () => {
    const completed = completedSessionTurn(
      ["Preserve the last-known durable state."],
      completedSubmission(),
    );
    const selectedSession = sessionWithTurn(emptySession(), {
      ...completed,
      state: "running",
      revision: 2,
      outputMessageId: null,
      outputTextBlocks: [],
      reasonCode: "dispatch_started",
      reason: "Core started durable turn execution.",
      terminalAt: null,
    });
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(selectedSession)
      .mockRejectedValueOnce(new ApiClientError("offline", "network"))
      .mockResolvedValue(selectedSession);
    const streamAgentSession = vi.fn<
      NonNullable<AgenticViewOperations["streamAgentSession"]>
    >(async ({ signal }) => waitForAbort(signal));
    vi.useFakeTimers();
    try {
      const rendered = renderAgentic({
        getAgentSession,
        streamAgentSession,
      });
      await vi.advanceTimersByTimeAsync(250);
      const { host } = await rendered;
      expect(getAgentSession).toHaveBeenCalledTimes(1);
      expect(streamAgentSession).toHaveBeenCalledTimes(1);

      host.querySelector<HTMLButtonElement>(
        ".agentic-history-card button",
      )?.click();
      await vi.advanceTimersByTimeAsync(0);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      expect(host.textContent).toContain("Reconnecting…");

      await vi.advanceTimersByTimeAsync(749);
      expect(getAgentSession).toHaveBeenCalledTimes(2);
      await vi.advanceTimersByTimeAsync(1);
      expect(getAgentSession).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  test("keeps the last conversation visible while a background sync reconnects", async () => {
    const durable = sessionWithTurn(
      emptySession(),
      completedSessionTurn(["Already durable."], completedSubmission()),
    );
    const getAgentSession = vi
      .fn<NonNullable<AgenticViewOperations["getAgentSession"]>>()
      .mockResolvedValueOnce(durable)
      .mockRejectedValue(new ApiClientError("offline", "network"));
    const { host } = await renderAgentic({ getAgentSession });
    await waitFor(() => host.textContent?.includes("Already durable."));

    host.querySelector<HTMLButtonElement>(".agentic-history-card button")?.click();
    await waitFor(() => host.textContent?.includes("Reconnecting…"));

    expect(host.textContent).toContain("Already durable.");
    expect(host.textContent).not.toContain("Syncing conversation");
    expect(host.textContent).not.toContain("bounded Core query");
  });
});

function runDefaultsFixture(initial?: AgenticRunDefaults) {
  let snapshot: AgenticRunDefaultsSnapshot | undefined = initial ? { revision: 1, defaults: initial } : undefined;
  const listeners = new Set<() => void>();
  const refresh = vi.fn<AgenticRunDefaultsSource["refresh"]>(async () => {
    if (!snapshot) throw new Error("Fixture settings unavailable");
    return snapshot;
  });
  const source: AgenticRunDefaultsSource = {
    getSnapshot: () => snapshot,
    refresh,
    subscribe(listener) { listeners.add(listener); return { dispose() { listeners.delete(listener); } }; },
  };
  return { source, refresh, publish(defaults: AgenticRunDefaults | undefined) {
    snapshot = defaults ? { revision: (snapshot?.revision ?? 0) + 1, defaults } : undefined;
    for (const listener of listeners) listener();
    return snapshot;
  } };
}

interface RenderOptions {
  readonly functionTools?: AgenticViewOperations["functionTools"];
  readonly runDefaults?: AgenticRunDefaultsSource;
  readonly onOpenFunctionToolProfileDetails?: AgenticModuleBindings["onOpenFunctionToolProfileDetails"];
  readonly onOpenAgenticSettings?: AgenticModuleBindings["onOpenAgenticSettings"];
  readonly awaitReady?: boolean;
  readonly catalog?: ModelOnlyCompositionPresetCatalog;
  readonly sequentialCatalog?: SequentialCompositionPresetList;
  readonly listModelOnlyCompositionPresets?: AgenticViewOperations["listModelOnlyCompositionPresets"];
  readonly listSequentialCompositionPresets?: AgenticViewOperations["listSequentialCompositionPresets"];
  readonly durableSession?: AgentSessionView;
  readonly importLocalArtifact?: AgenticViewOperations["importLocalArtifact"];
  readonly submitModelOnlyRun?: AgenticViewOperations["submitModelOnlyRun"];
  readonly inspectModelOnlyRunAuthority?: AgenticViewOperations["inspectModelOnlyRunAuthority"];
  readonly grantModelOnlyRunAuthority?: AgenticViewOperations["grantModelOnlyRunAuthority"];
  readonly revokeModelOnlyRunAuthority?: AgenticViewOperations["revokeModelOnlyRunAuthority"];
  readonly listModelOptions?: AgenticViewOperations["listModelOptions"];
  readonly listProviderAccountModels?: AgenticViewOperations["listProviderAccountModels"];
  readonly cancelAgentSessionTurn?: AgenticViewOperations["cancelAgentSessionTurn"];
  readonly streamAgentSession?: AgenticViewOperations["streamAgentSession"];
  readonly getAgentSession?: AgenticViewOperations["getAgentSession"];
  readonly getAgentSessionTurn?: AgenticViewOperations["getAgentSessionTurn"];
  readonly getAgentSessionArtifactContent?: AgenticViewOperations["getAgentSessionArtifactContent"];
  readonly submitAgentSessionTurn?: AgenticViewOperations["submitAgentSessionTurn"];
  readonly getAgentSessionComputerOperationApproval?: AgenticViewOperations["getAgentSessionComputerOperationApproval"];
  readonly decideAgentSessionComputerOperation?: AgenticViewOperations["decideAgentSessionComputerOperation"];
  readonly querySpatialSemanticNeighborhood?: AgenticViewOperations["querySpatialSemanticNeighborhood"];
  readonly onForkResponse?: AgenticModuleBindings["onForkResponse"];
  readonly subscribeAgentSessionSummary?: AgenticModuleBindings["subscribeAgentSessionSummary"];
  readonly subscribeCoreConfigurationInvalidation?: AgenticModuleBindings["subscribeCoreConfigurationInvalidation"];
  readonly subscribeSpatialCandidateCorpusInvalidation?: AgenticModuleBindings["subscribeSpatialCandidateCorpusInvalidation"];
  readonly subscribeSemanticNavigationTargets?: AgenticModuleBindings["subscribeSemanticNavigationTargets"];
  readonly onComputerOperationApprovalAttentionChange?: AgenticModuleBindings["onComputerOperationApprovalAttentionChange"];
}

async function renderAgentic(options: RenderOptions = {}) {
  let durableSession = options.durableSession ?? emptySession();
  const submitLegacy =
    options.submitModelOnlyRun ?? vi.fn(async () => completedSubmission());
  const operations: AgenticViewOperations = {
    functionTools: options.functionTools,
    importLocalArtifact:
      options.importLocalArtifact ??
      vi.fn(async ({ input }) => completedArtifactImport(input.content)),
    listModelOnlyCompositionPresets:
      options.listModelOnlyCompositionPresets ??
      vi.fn(async () => options.catalog ?? defaultCatalog()),
    listSequentialCompositionPresets:
      options.listSequentialCompositionPresets ??
      vi.fn(async () => options.sequentialCatalog ?? defaultSequentialCatalog()),
    inspectModelOnlyRunAuthority:
      options.inspectModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        authority(
          "inspect",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      ),
    grantModelOnlyRunAuthority:
      options.grantModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        authority(
          "grant",
          "active",
          selection.modelId,
          selection.executionProfile,
        ),
      ),
    revokeModelOnlyRunAuthority:
      options.revokeModelOnlyRunAuthority ??
      vi.fn(async ({ selection }) =>
        historyRevokedAuthority(selection.modelId, selection.executionProfile),
      ),
    listModelOptions:
      options.listModelOptions ?? vi.fn(async () => defaultModelOptions()),
    listProviderAccountModels:
      options.listProviderAccountModels ??
      vi.fn(async (providerId) => ({
        state: "unavailable" as const,
        reason: "model provider account catalog unavailable.",
        requestedProviderId: providerId,
        providerId: null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        models: [],
      })),
    listEmbeddingModelOptions: vi.fn(),
    submitModelOnlyRun: submitLegacy,
    listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
    listAgentSessions: vi.fn(async () => ({
      sessions: [durableSession.summary],
    })),
    createAgentSession: vi.fn(async () => ({
      session: durableSession.summary,
      duplicate: false,
    })),
    getAgentSession:
      options.getAgentSession ?? vi.fn(async () => durableSession),
    getAgentSessionTurn: options.getAgentSessionTurn,
    getAgentSessionArtifactContent:
      options.getAgentSessionArtifactContent,
    submitAgentSessionTurn: options.submitAgentSessionTurn ?? vi.fn(async (submission) => {
      const legacy = await submitLegacy({
        intent: {
          agentProviderId: AGENT_PROVIDER,
          modelProviderId: MODEL_PROVIDER,
          modelId: submission.modelId ?? MODEL_ID,
          goal: submission.goalTextBlocks.join("\n"),
        },
        signal: submission.signal,
      });
      if (legacy.state === "outcome_unknown") {
        throw new Error("lost durable acceptance response");
      }
      const turn = {
        ...completedSessionTurn(submission.goalTextBlocks, legacy),
        attachments: (submission.attachments ?? []).map(
          (attachment: ImportedLocalArtifact, index: number) => ({
          ...attachment,
          position: index + 1,
          }),
        ),
        attachmentEgressConfirmed: submission.attachmentEgressConfirmed ?? false,
      };
      durableSession = sessionWithTurn(durableSession, turn);
      return { turn, duplicate: false };
    }),
    getAgentSessionComputerOperationApproval:
      options.getAgentSessionComputerOperationApproval,
    decideAgentSessionComputerOperation:
      options.decideAgentSessionComputerOperation,
    cancelAgentSessionTurn: options.cancelAgentSessionTurn,
    streamAgentSession: options.streamAgentSession,
    querySpatialSemanticNeighborhood:
      options.querySpatialSemanticNeighborhood,
  };
  const commands: AgenticHostOperations = {
    sessionWorkspace: {
      waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
        revision: afterRevision,
        changed: false,
      }),
      listAgentSessions: async () => ({ sessions: [durableSession.summary] }),
      createAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
      renameAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
      archiveAgentSession: async () => ({
        session: { ...durableSession.summary, archived: true },
        duplicate: false,
      }),
      restoreAgentSession: async () => ({
        session: durableSession.summary,
        duplicate: false,
      }),
      deleteAgentSessionPermanently: async ({ sessionId }) => ({
        sessionId,
        deleted: true,
        duplicate: false,
        contentCleanupPending: false,
      }),
    },
    bindAgenticView: vi.fn(() => operations),
  };
  const runtime: AgenticRuntimeOperations = {
    listProviders: vi.fn(),
  };
  const module = createAgenticModule({
    runtime,
    commands,
    runDefaults: options.runDefaults,
    onOpenFunctionToolProfileDetails: options.onOpenFunctionToolProfileDetails,
    onOpenAgenticSettings: options.onOpenAgenticSettings,
    onForkResponse: options.onForkResponse,
    subscribeAgentSessionSummary: options.subscribeAgentSessionSummary,
    subscribeCoreConfigurationInvalidation:
      options.subscribeCoreConfigurationInvalidation,
    subscribeSpatialCandidateCorpusInvalidation:
      options.subscribeSpatialCandidateCorpusInvalidation,
    subscribeSemanticNavigationTargets:
      options.subscribeSemanticNavigationTargets,
    onComputerOperationApprovalAttentionChange:
      options.onComputerOperationApprovalAttentionChange,
  });
  const moduleRuntime = await module.activate(moduleContext());
  disposers.push(moduleRuntime);
  let spatialSurface: AgenticSpatialSurfaceV3 | undefined;
  const context = viewContext();
  context.extensions.createOutlet = (descriptor) => {
    spatialSurface = descriptor.getSnapshot() as AgenticSpatialSurfaceV3;
    return { dispose() {} };
  };
  const controller = await moduleRuntime.createView(
    AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    context,
  );
  disposers.push(controller);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, context);
  if (mounted !== undefined) disposers.push(mounted);
  await controller.activate?.();
  if (options.awaitReady !== false) {
    await waitFor(
      () =>
        host.querySelector<HTMLElement>(".agentic-profile-loading")?.hidden ===
          true,
    );
  }
  return {
    host,
    operations,
    controller,
    getSpatialSurface() {
      if (spatialSurface === undefined) {
        throw new Error("Agentic spatial surface was not mounted.");
      }
      return spatialSurface;
    },
  };
}

async function disposeRenderedAgenticViews(): Promise<void> {
  for (const disposable of disposers.splice(0).reverse()) {
    await disposable.dispose();
  }
}

async function renderAgenticWithoutCommands() {
  const runtime: AgenticRuntimeOperations = { listProviders: vi.fn() };
  const module = createAgenticModule({ runtime, commands: undefined });
  const moduleRuntime = await module.activate(moduleContext());
  disposers.push(moduleRuntime);
  const controller = await moduleRuntime.createView(
    AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    viewContext(),
  );
  disposers.push(controller);
  const host = document.createElement("div");
  document.body.append(host);
  const mounted = await controller.mount(host, viewContext());
  if (mounted !== undefined) disposers.push(mounted);
  await controller.activate?.();
  return { host };
}

function defaultCatalog(): ModelOnlyCompositionPresetCatalog {
  return { defaultPresetId: PRESET_ID, presets: [preset()] };
}

function defaultSequentialCatalog(): SequentialCompositionPresetList {
  const candidate = (
    presetId: string,
    revision: string,
    modelId: string,
  ) => ({
    family: "agent.run.composition_preset.sequential_trusted_host.v5" as const,
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4" as const,
    presetId,
    displayName: `Agent profile — ${modelId}`,
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId,
    memoryMode: "disabled" as const,
    memoryPluginId: null,
    memoryRecallProviderId: null,
    memoryObserveProviderId: null,
    memoryScopeId: null,
    computerSelectionId: `sha256:${"a".repeat(64)}`,
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    revision,
    availability: "available" as const,
    availabilityReason: null,
  });
  return {
    defaultPresetId: SEQUENTIAL_PRESET_ID,
    presets: [
      candidate(SEQUENTIAL_PRESET_ID, SEQUENTIAL_PRESET_REVISION, MODEL_ID),
      candidate(`preset_${"5".repeat(32)}`, `rev_${"5".repeat(32)}`, "gpt-5.5"),
      candidate(`preset_${"4".repeat(32)}`, `rev_${"4".repeat(32)}`, "gpt-4.1"),
    ],
  };
}

function toolSequentialCatalog(): SequentialCompositionPresetList {
  const candidate = sequentialPresetV5({
    memoryMode: "bound",
    memoryPluginId: "ai.branespace.memory",
    memoryRecallProviderId: "ai.branespace.memory.recall",
    memoryObserveProviderId: "ai.branespace.memory.observe",
    memoryScopeId: "default",
    imageGenerationProviderId: "ai.branespace.provider.openai.image",
    imageGenerationProviderPluginId: MODEL_PLUGIN,
    imageGenerationModelId: "gpt-image-1",
    webSearchProviderId: "ai.branespace.provider.openai.web_search",
    webSearchProviderPluginId: MODEL_PLUGIN,
    webSearchModelId: "gpt-5.6",
  });
  return {
    defaultPresetId: candidate.presetId,
    presets: [candidate],
  };
}

function sequentialPresetV5(
  overrides: Partial<SequentialCompositionPresetV5> = {},
): SequentialCompositionPresetV5 {
  const current = defaultSequentialCatalog().presets[0];
  if (
    current === undefined ||
    current.family !== "agent.run.composition_preset.sequential_trusted_host.v5"
  ) {
    throw new Error("Expected a current autonomous profile fixture.");
  }
  return {
    ...current,
    family: "agent.run.composition_preset.sequential_trusted_host.v5",
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4",
    imageGenerationProviderId: null,
    imageGenerationProviderPluginId: null,
    imageGenerationModelId: null,
    webSearchProviderId: null,
    webSearchProviderPluginId: null,
    webSearchModelId: null,
    ...overrides,
  };
}

function sequentialPresetV4(
  overrides: Partial<SequentialCompositionPresetV4> = {},
): SequentialCompositionPresetV4 {
  const current = sequentialPresetV5();
  return {
    presetId: current.presetId,
    displayName: current.displayName,
    agentProviderId: current.agentProviderId,
    agentProviderPluginId: current.agentProviderPluginId,
    modelProviderId: current.modelProviderId,
    modelProviderPluginId: current.modelProviderPluginId,
    modelId: current.modelId,
    memoryMode: current.memoryMode,
    memoryPluginId: current.memoryPluginId,
    memoryRecallProviderId: current.memoryRecallProviderId,
    memoryObserveProviderId: current.memoryObserveProviderId,
    memoryScopeId: current.memoryScopeId,
    family: "agent.run.composition_preset.sequential_trusted_host.v4",
    executionProfile:
      "agent.run.sequential.conversation_tools_trusted_host.v4",
    computerResourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
    imageGenerationProviderId: current.imageGenerationProviderId,
    imageGenerationProviderPluginId:
      current.imageGenerationProviderPluginId,
    imageGenerationModelId: current.imageGenerationModelId,
    webSearchProviderId: current.webSearchProviderId,
    webSearchProviderPluginId: current.webSearchProviderPluginId,
    webSearchModelId: current.webSearchModelId,
    revision: current.revision,
    availability: current.availability,
    availabilityReason: current.availabilityReason,
    ...overrides,
  };
}

function preset(
  overrides: Partial<ModelOnlyCompositionPreset> = {},
): ModelOnlyCompositionPreset {
  return {
    presetId: PRESET_ID,
    displayName: "OpenAI inference — gpt-5.6",
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId: MODEL_ID,
    revision: `rev_${"b".repeat(32)}`,
    availability: "available",
    availabilityReason: null,
    ...overrides,
  };
}

function authority(
  operation: ModelOnlyRunAuthority["operation"],
  state: ModelOnlyRunAuthority["state"],
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  return {
    operation,
    state,
    reason: `authority is ${state}`,
    agentProviderId: AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai",
    callerPluginId: AGENT_PLUGIN,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile,
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants: [
      {
        kind: "leaf_model",
        state,
        authorityScopeSchemaId: "model.infer.authority_scope.v1",
        authorityScopeDigest: `sha256:${"2".repeat(64)}`,
      },
      {
        kind: "conversation_history",
        state,
        authorityScopeSchemaId:
          "agent.run.conversation_context_egress_authority_scope.v2",
        authorityScopeDigest: `sha256:${"3".repeat(64)}`,
      },
    ],
    conjunctionActive: state === "active",
    alreadyGranted: false,
    reactivated: false,
    grantFound: state === "revoked",
    alreadyRevoked: false,
  };
}

function historyRevokedAuthority(
  modelId = MODEL_ID,
  executionProfile: AgentSessionExecutionProfile =
    "agent.run.single_move.conversation_history.model_only.v1",
): ModelOnlyRunAuthority {
  const value = authority("revoke", "revoked", modelId, executionProfile);
  return {
    ...value,
    requiredGrants: [
      { ...value.requiredGrants[0]!, state: "active" },
      { ...value.requiredGrants[1]!, state: "revoked" },
    ],
    conjunctionActive: false,
  };
}

function toolAuthority(
  operation: ModelOnlyRunAuthority["operation"],
  executionProfile: AgentSessionExecutionProfile,
  states: Readonly<
    Record<
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
      "active" | "missing" | "revoked"
    >
  >,
): ModelOnlyRunAuthority {
  const grant = (
    kind:
      | "leaf_model"
      | "conversation_history"
      | "memory_retention"
      | "memory_embedding"
      | "image_generation"
      | "web_search",
    callerPluginId: string,
    capabilityName:
      | "model.infer"
      | "model.embed"
      | "image.generate"
      | "web.search",
    authorityScopeSchemaId:
      | "model.infer.authority_scope.v1"
      | "model.embed.authority_scope.v1"
      | "agent.run.conversation_context_egress_authority_scope.v2"
      | "image.generate.authority_scope.v1"
      | "image.generate.authority_scope.v2"
      | "web.search.authority_scope.v1",
    providerId: string,
    providerPluginId: string,
    modelId: string,
    digestCharacter: string,
  ) => ({
    kind,
    state: states[kind],
    authorityScopeSchemaId,
    authorityScopeDigest: `sha256:${digestCharacter.repeat(64)}`,
    callerPluginId,
    capabilityName,
    riskClass: "high" as const,
    providerId,
    providerPluginId,
    modelId,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
  });
  const requiredGrants = [
    grant(
      "leaf_model",
      AGENT_PLUGIN,
      "model.infer",
      "model.infer.authority_scope.v1",
      MODEL_PROVIDER,
      MODEL_PLUGIN,
      MODEL_ID,
      "2",
    ),
    grant(
      "conversation_history",
      AGENT_PLUGIN,
      "model.infer",
      "agent.run.conversation_context_egress_authority_scope.v2",
      MODEL_PROVIDER,
      MODEL_PLUGIN,
      MODEL_ID,
      "3",
    ),
    grant(
      "memory_retention",
      "ai.branespace.memory",
      "model.infer",
      "model.infer.authority_scope.v1",
      "ai.branespace.provider.openai.memory-retention",
      MODEL_PLUGIN,
      MODEL_ID,
      "6",
    ),
    grant(
      "memory_embedding",
      "ai.branespace.memory",
      "model.embed",
      "model.embed.authority_scope.v1",
      "ai.branespace.provider.openai.embedding",
      MODEL_PLUGIN,
      "text-embedding-3-small",
      "7",
    ),
    grant(
      "image_generation",
      AGENT_PLUGIN,
      "image.generate",
      executionProfile ===
        "agent.run.sequential.conversation_tools_trusted_host.v3" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v3" ||
      executionProfile ===
        "agent.run.sequential.conversation_tools_trusted_host.v4" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v4" ||
      executionProfile ===
        "agent.run.sequential.conversation_contextual_tools_trusted_host.v5"
        ? "image.generate.authority_scope.v2"
        : "image.generate.authority_scope.v1",
      "ai.branespace.provider.openai.image",
      MODEL_PLUGIN,
      "gpt-image-1",
      "4",
    ),
    grant(
      "web_search",
      AGENT_PLUGIN,
      "web.search",
      "web.search.authority_scope.v1",
      "ai.branespace.provider.openai.web_search",
      MODEL_PLUGIN,
      "gpt-5.6",
      "5",
    ),
  ];
  const conjunctionActive = requiredGrants.every(
    (candidate) => candidate.state === "active",
  );
  return {
    operation,
    state: conjunctionActive
      ? "active"
      : requiredGrants.some((candidate) => candidate.state === "missing")
        ? "missing"
        : "revoked",
    reason: "tool authority",
    agentProviderId: SEQUENTIAL_AGENT_PROVIDER,
    agentProviderPluginId: AGENT_PLUGIN,
    modelProviderId: MODEL_PROVIDER,
    modelProviderPluginId: MODEL_PLUGIN,
    modelId: MODEL_ID,
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    callerPluginId: AGENT_PLUGIN,
    capabilityName: "model.infer",
    riskClass: "high",
    executionProfile,
    bindingDigest: `sha256:${"1".repeat(64)}`,
    requiredGrants,
    conjunctionActive,
    alreadyGranted: false,
    reactivated: false,
    grantFound: operation === "revoke",
    alreadyRevoked: false,
  };
}

function defaultModelOptions(): ModelOptionCatalog {
  return {
    state: "ready",
    reason: null,
    requestedProviderId: MODEL_PROVIDER,
    providerId: MODEL_PROVIDER,
    providerPluginId: MODEL_PLUGIN,
    capabilityName: "model.infer",
    providerClass: "cloud_api",
    dataEgressClass: "external_provider",
    connectionTypeId: "ai.branespace.provider.openai.connection.account",
    providerArtifactDigest: `sha256:${"c".repeat(64)}`,
    options: [
      { modelId: "gpt-5.6", availability: "available" },
      { modelId: "gpt-5.5", availability: "available" },
    ],
  };
}

function moduleContext(): FrontendModuleContext {
  const disposable = () => ({ dispose() {} });
  return {
    moduleId: AGENTIC_FRONTEND_MODULE_ID,
    abortSignal: new AbortController().signal,
    extensions: { contribute: disposable },
    presentations: { register: disposable, decorate: disposable },
    uiCommands: { register: disposable },
  };
}

function viewContext(
  state: unknown = { schemaVersion: 1, sessionId: SESSION_ID },
  viewId = "2aaaaaaa-0000-0000-8000-000000000002",
): FrontendViewContext {
  return {
    view: {
      id: viewId,
      moduleId: AGENTIC_FRONTEND_MODULE_ID,
      contributionId: AGENTIC_WORKSPACE_CONTRIBUTION_ID,
      hostId: "ai.branespace.shell.native",
      title: "Agentic",
      state,
      createdAt: 1,
    },
    abortSignal: new AbortController().signal,
    extensions: { createOutlet: () => ({ dispose() {} }) },
    setTitle() {},
  };
}

function testHostOperations(
  sessions: readonly AgentSessionSummary[],
  operationsByViewId: ReadonlyMap<string, AgenticViewOperations>,
): AgenticHostOperations {
  const fallback = sessions[0];
  if (fallback === undefined) throw new TypeError("Expected a test session.");
  return {
    sessionWorkspace: {
      waitForAgentSessionCorpusRevision: async ({ afterRevision }) => ({
        revision: afterRevision,
        changed: false,
      }),
      listAgentSessions: async () => ({ sessions }),
      createAgentSession: async () => ({ session: fallback, duplicate: false }),
      renameAgentSession: async ({ sessionId }) => ({
        session: sessions.find((session) => session.sessionId === sessionId) ?? fallback,
        duplicate: false,
      }),
      archiveAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: true,
        },
        duplicate: false,
      }),
      restoreAgentSession: async ({ sessionId }) => ({
        session: {
          ...(sessions.find((session) => session.sessionId === sessionId) ?? fallback),
          archived: false,
        },
        duplicate: false,
      }),
      deleteAgentSessionPermanently: async ({ sessionId }) => ({
        sessionId,
        deleted: true,
        duplicate: false,
        contentCleanupPending: false,
      }),
    },
    bindAgenticView({ viewId }) {
      const operations = operationsByViewId.get(viewId);
      if (operations === undefined) {
        throw new TypeError(`Missing Agentic operations for ${viewId}.`);
      }
      return operations;
    },
  };
}

function testSessionOperations(
  session: AgentSessionView,
  overrides: Partial<AgenticViewOperations> = {},
): AgenticViewOperations {
  return {
    importLocalArtifact: vi.fn(async ({ input }) =>
      completedArtifactImport(input.content),
    ),
    listModelOnlyCompositionPresets: vi.fn(async () => defaultCatalog()),
    listSequentialCompositionPresets: vi.fn(async () =>
      defaultSequentialCatalog(),
    ),
    inspectModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "inspect",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    grantModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "grant",
        "active",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    revokeModelOnlyRunAuthority: vi.fn(async ({ selection }) =>
      authority(
        "revoke",
        "revoked",
        selection.modelId,
        selection.executionProfile,
      ),
    ),
    listModelOptions: vi.fn(async () => defaultModelOptions()),
    listProviderAccountModels: vi.fn(async (providerId) => ({
      state: "unavailable" as const,
      reason: "model provider account catalog unavailable.",
      requestedProviderId: providerId,
      providerId: null,
      providerPluginId: null,
      capabilityName: null,
      providerClass: null,
      dataEgressClass: null,
      connectionTypeId: null,
      providerArtifactDigest: null,
      models: [],
    })),
    listEmbeddingModelOptions: vi.fn(),
    submitModelOnlyRun: vi.fn(async () => completedSubmission()),
    listDurableModelOnlyRuns: vi.fn(async () => emptyHistory()),
    getAgentSession: vi.fn(async () => session),
    submitAgentSessionTurn: vi.fn(async () => {
      throw new Error("Unexpected Agentic turn submission in projection test.");
    }),
    ...overrides,
  };
}

function emptySession(): AgentSessionView {
  return {
    summary: {
      sessionId: SESSION_ID,
      title: "New session",
      createdAt: "2026-08-22T10:00:00.000Z",
      updatedAt: "2026-08-22T10:00:00.000Z",
      turnCount: 0,
      latestTurnId: null,
      latestTurnState: null,
      activeTurnId: null,
      activeTurnState: null,
      archived: false,
      revision: 1,
    },
    turns: [],
    hasMore: false,
    nextCursor: null,
  };
}

function emptySessionFor(sessionId: string): AgentSessionView {
  const view = emptySession();
  return {
    ...view,
    summary: { ...view.summary, sessionId },
  };
}

function completedTurnForSession(
  sessionId: string,
  turnId: string,
  submittedMessageId: string,
  outputMessageId: string,
): AgentSessionTurn {
  return {
    ...completedSessionTurn(["John von Neumann"], completedSubmission()),
    sessionId,
    turnId,
    submittedMessageId,
    outputMessageId,
  };
}

function completedSessionTurn(
  submittedTextBlocks: readonly string[],
  submission: ModelOnlyAgentRunSubmission,
): AgentSessionTurn {
  if (submission.state !== "received") {
    throw new TypeError("Expected a completed test submission.");
  }
  const result = submission.result;
  return {
    turnId: "4aaaaaaa-0000-4000-8000-000000000004",
    sessionId: SESSION_ID,
    state: result.resultState === "completed" ? "completed" : "failed",
    revision: 3,
    selection: {
      presetId: PRESET_ID,
      presetRevision: `rev_${"b".repeat(32)}`,
      presetDisplayName: "OpenAI inference — gpt-5.6",
      agentProviderId: AGENT_PROVIDER,
      agentProviderPluginId: AGENT_PLUGIN,
      modelProviderId: MODEL_PROVIDER,
      modelProviderPluginId: MODEL_PLUGIN,
      modelId: MODEL_ID,
    },
    submittedMessageId: "5aaaaaaa-0000-4000-8000-000000000005",
    submittedTextBlocks,
    submittedContentError: null,
    attachments: [],
    attachmentEgressConfirmed: false,
    outputMessageId: "6aaaaaaa-0000-4000-8000-000000000006",
    outputTextBlocks: result.output ?? [],
    outputContentError: null,
    outputArtifacts: [],
    outputArtifactsError: null,
    agentRunInvocationId: result.agentRunInvocationId,
    jobId: result.jobId,
    runId: result.runId,
    moveId: result.moveId,
    reasonCode: result.resultState,
    reason: result.resultReason,
    providerFailureCode: null,
    acceptedEventSequence: 40,
    latestEventSequence: 42,
    createdAt: "2026-08-22T10:01:00.000Z",
    updatedAt: "2026-08-22T10:01:02.000Z",
    startedAt: "2026-08-22T10:01:01.000Z",
    terminalAt: "2026-08-22T10:01:02.000Z",
  };
}

function functionToolSessionTurn(state: "queued" | "failed"): AgentSessionTurn {
  const profile = CONVERSATION_TOOL_PROFILE;
  return {
    ...completedSessionTurn(["hi"], completedSubmission()),
    state,
    executionProfile: profile.executionProfile,
    selection: {
      presetId: profile.presetId, presetRevision: profile.revision,
      presetDisplayName: profile.displayName, agentProviderId: profile.agentProviderId,
      agentProviderPluginId: profile.agentProviderPluginId, modelProviderId: profile.modelProviderId,
      modelProviderPluginId: profile.modelProviderPluginId, modelId: profile.modelId,
    },
    agentRunInvocationId: null, jobId: null, runId: null, moveId: null,
    outputMessageId: null, outputTextBlocks: [], startedAt: null,
    revision: state === "queued" ? 1 : 3,
    terminalAt: state === "queued" ? null : "2026-08-22T10:01:02.000Z",
    reasonCode: state === "queued" ? "accepted" : "function_tool_initial_unavailable",
    reason: state === "queued" ? "Accepted for preparation." : "The function-tool Run could not start. Review its Profile and permissions.",
  };
}

function sessionWithTurn(
  view: AgentSessionView,
  turn: AgentSessionTurn,
): AgentSessionView {
  const active =
    turn.state === "queued" ||
    turn.state === "running" ||
    turn.state === "cancellation_requested";
  return {
    summary: {
      ...view.summary,
      title: turn.submittedTextBlocks[0] ?? view.summary.title,
      updatedAt: turn.updatedAt,
      turnCount: 1,
      latestTurnId: turn.turnId,
      latestTurnState: turn.state,
      activeTurnId: active ? turn.turnId : null,
      activeTurnState: active ? turn.state : null,
    },
    turns: [turn],
    hasMore: false,
    nextCursor: null,
  };
}

async function waitForAbort(signal: AbortSignal | undefined): Promise<void> {
  if (signal === undefined || signal.aborted) return;
  await new Promise<void>((resolve) =>
    signal.addEventListener("abort", () => resolve(), { once: true }),
  );
}

function emptyHistory(): DurableModelOnlyAgentRunCatalog {
  return { runs: [], scannedThroughSequence: 0, historyTruncated: false };
}

function completedSubmission(): ModelOnlyAgentRunSubmission {
  return {
    state: "received",
    attemptId: "attempt-1",
    result: {
      resultState: "completed",
      resultReason: "agent run completed.",
      invocationState: "succeeded",
      invocationReason: "agent run completed.",
      agentRunInvocationId: "agent-invocation-1",
      jobId: "job-1",
      runId: "run-1",
      moveId: "move-1",
      childModelInvocationId: "model-invocation-1",
      traceEventId: "trace-event-1",
      traceEventSequence: 42,
      output: ["real model output"],
    },
  };
}

function pendingComputerOperationApproval(): Awaited<
  ReturnType<
    NonNullable<
      AgenticViewOperations["getAgentSessionComputerOperationApproval"]
    >
  >
> {
  return {
    state: "pending",
    operation: {
      approvalId: "7aaaaaaa-0000-4000-8000-000000000007",
      executable: "/usr/bin/env",
      arguments: ["lp", "-d", "HP30138B534DD6", "summary.pdf"],
      cwd: "/tmp/branespace-work/outputs",
      resourceReference: "aaaaaaaa-0000-4000-8000-00000000000a",
      principalClass: "current_user",
      fingerprint: "aaaaaaaaaaaaaaaa",
      expiresAt: "2026-08-27T10:05:00Z",
    },
  };
}

function sessionActivity(
  turnId: string,
  sequence: number,
  message: string,
): AgentSessionActivity {
  return {
    sessionId: SESSION_ID,
    turnId,
    sequence,
    timestamp: "2026-08-23T10:00:00.000Z",
    kind: "status",
    sourceClass: "agent",
    payload: { message },
  };
}

function flushAnimationFrames(frames: FrameRequestCallback[]): void {
  for (const callback of frames.splice(0)) callback(0);
}

function completedArtifactImport(content: Blob): LocalArtifactImportOutcome {
  return {
    resultState: "completed",
    resultReason: "artifact import completed.",
    artifactId: `brane_${"e".repeat(32)}`,
    artifact: {
      artifactId: `brane_${"e".repeat(32)}`,
      versionId: `brane_${"f".repeat(32)}`,
      contentObjectId: "a".repeat(64),
      contentSizeBytes: content.size,
      displayName: content instanceof File ? content.name : "artifact.bin",
      mediaType: content.type || "application/octet-stream",
    },
  };
}

function semanticNeighborhood(
  sessionId: string,
  sourceWatermark: number,
): SpatialSemanticNeighborhood {
  return {
    schemaId: "spatial.semantic_neighborhood.v1",
    state: "empty",
    focusSessionId: sessionId,
    focusTurnId: null,
    sourceWatermark,
    providerId: "ai.branespace.spatial.local_lexical.default",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "relevance.query",
    truncated: false,
    nodes: [],
    edges: [],
  };
}

function pagedSemanticNeighborhood(
  sessionId: string,
  rank: number,
  targetSuffix: string,
  nextCursor: string | null,
  score: number,
): SpatialSemanticNeighborhoodV2 {
  const focusBraneId = `brane_${"1".repeat(32)}`;
  const targetBraneId = `brane_${targetSuffix.repeat(32)}`;
  return {
    schemaId: "spatial.semantic_neighborhood.v2",
    state: "ready",
    focusSessionId: sessionId,
    focusTurnId: null,
    sourceWatermark: 71,
    conversationWatermark: 71,
    providerId: "ai.branespace.spatial.local_lexical.neighborhood_v2",
    providerPluginId: "ai.branespace.spatial.local_lexical",
    providerCapabilityName: "relevance.query",
    candidateSnapshotTruncated: false,
    nextCursor,
    nodes: [
      {
        braneId: focusBraneId,
        sessionId,
        turnId: "7aaaaaaa-0000-4000-8000-000000000007",
        role: "assistant",
        title: "Focus response",
        summary: "One exact message from the active conversation.",
        createdAt: "2026-08-31T19:00:00.000Z",
        sourceEventSequence: 70,
        isFocus: true,
      },
      {
        braneId: targetBraneId,
        sessionId: `${targetSuffix.repeat(8)}-0000-4000-8000-000000000008`,
        turnId: `${targetSuffix.repeat(8)}-0000-4000-8000-000000000009`,
        role: "assistant",
        title: `Related response ${targetSuffix}`,
        summary: "One exact result from the provider-authored order.",
        createdAt: "2026-08-30T19:00:00.000Z",
        sourceEventSequence: 69 - rank,
        isFocus: false,
      },
    ],
    edges: [
      {
        sourceBraneId: focusBraneId,
        targetBraneId,
        kind: "semantic_similarity",
        score,
        rank,
      },
    ],
  };
}

async function waitForToolPermissionRead(tools: ReturnType<typeof functionToolOperations>): Promise<void> {
  await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length > 0);
  await tools.inspectFunctionToolGrants.mock.results.at(-1)!.value.catch(() => undefined);
  await Promise.resolve();
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  resolve(value: T): void;
  reject(reason?: unknown): void;
} {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((onResolve, onReject) => {
    resolve = onResolve;
    reject = onReject;
  });
  return { promise, resolve, reject };
}

function mockObjectUrls() {
  const createDescriptor = Object.getOwnPropertyDescriptor(URL, "createObjectURL");
  const revokeDescriptor = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL");
  const create = vi.fn(() => "blob:workspace-preview");
  const revoke = vi.fn();
  Object.defineProperty(URL, "createObjectURL", { configurable: true, value: create });
  Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revoke });
  return {
    create,
    revoke,
    disposable: {
      dispose() {
        restoreProperty(URL, "createObjectURL", createDescriptor);
        restoreProperty(URL, "revokeObjectURL", revokeDescriptor);
      },
    },
  };
}

function restoreProperty(
  target: object,
  key: PropertyKey,
  descriptor: PropertyDescriptor | undefined,
): void {
  if (descriptor === undefined) {
    Reflect.deleteProperty(target, key);
    return;
  }
  Object.defineProperty(target, key, descriptor);
}

function queryButton(root: ParentNode, label: string) {
  return Array.from(root.querySelectorAll("button")).find(
    (button) => button.textContent?.trim() === label,
  );
}

function queryArtifactContextButton(
  root: ParentNode,
  label: string,
  displayName?: string,
) {
  return Array.from(
    root.querySelectorAll<HTMLButtonElement>(
      "button[data-artifact-context-action]",
    ),
  ).find((button) => {
    const accessibleLabel = button.getAttribute("aria-label");
    return displayName === undefined
      ? accessibleLabel?.startsWith(`${label}: `)
      : accessibleLabel === `${label}: ${displayName}`;
  });
}

async function waitForElement<T extends Element>(
  root: ParentNode,
  selector: string,
): Promise<T> {
  await waitFor(() => root.querySelector(selector) !== null);
  const value = root.querySelector<T>(selector);
  if (value === null) throw new Error(`Missing ${selector}.`);
  return value;
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
  throw new Error("Timed out waiting for Agentic workspace state.");
}

async function flushMicrotasks(): Promise<void> {
  for (let attempt = 0; attempt < 8; attempt += 1) {
    await Promise.resolve();
  }
}
