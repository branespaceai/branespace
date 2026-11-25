import { describe, expect, test, vi } from "vitest";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import { UUID } from "../../../../test-support/functionTools";
import { receiptPage, receiptTurn } from "../../../../test-support/functionToolReceipts";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { FunctionToolProfileToolsChangedError } from "../../../contracts/functionTools/functionToolGrants";
import { CONTEXTUAL_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS, type FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
import { queryButton, selectComposerProfile, waitFor, deferred } from "../interactionFixtures/browser.test.fixture";
import { emptySession, functionToolSessionTurn, sessionWithTurn } from "../interactionFixtures/sessions.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import type { SelectableSequentialProfile } from "./catalog";
import { failedNativeTools, nativeToolRecovery } from "./nativeToolRecovery";

const original = {
  ...CONVERSATION_TOOL_PROFILE, displayName: "Research", modelId: "chat-model", executionProfile: UNIFIED_FUNCTION_TOOLS,
  imageGenerationProviderId: "images", imageGenerationProviderPluginId: "image-plugin", imageGenerationModelId: "image-model",
  webSearchProviderId: "search", webSearchProviderPluginId: "search-plugin", webSearchModelId: "search-model",
} satisfies FunctionToolProfile;
const alternative = {
  ...original, presetId: `preset_${"d".repeat(32)}`, displayName: "Illustrated research", imageGenerationModelId: "another-image-model",
};
const prompt = "Find the forecast and illustrate it.";
type Read = NonNullable<AgenticViewOperations["readSavedNativeTools"]>;
const supported: Read = async selections => selections.map(binding => ({ ...binding, compatibility: "supported" }));

function choice(preset: FunctionToolProfile): SelectableSequentialProfile {
  return { preset, availability: preset.availability, availabilityReason: preset.availabilityReason, companion: undefined };
}

function catalog() {
  const tools = functionToolOperations();
  tools.listFunctionToolProfiles.mockResolvedValue({ presets: [original, alternative], limit: 50, returnedCount: 2, nextAfterPresetId: null });
  const [model, ...otherRequirements] = ACTIVE_GRANT_REVIEW.requirements;
  const native = [
    ["native_image_generation", "image.generate", "image.generate.authority_scope.v2", "image_generation"],
    ["native_web_search", "web.search", "web.search.authority_scope.v1", "web_search"],
  ] as const;
  const requirements = [
    { ...model!, grant: { ...model!.grant, authorityScopeSchemaId: "model.infer.contextual_tools.authority_scope.v4" } },
    ...otherRequirements,
    ...native.map(([role, capabilityName, authorityScopeSchemaId, effectClass], index) => ({
      ...model!, role, effectClass, requirementId: UUID(String(5 + index)),
      grant: { ...model!.grant, capabilityName, authorityScopeSchemaId, riskClass: "high" as const },
    })),
  ];
  tools.inspectFunctionToolGrants.mockImplementation(async ({ presetId }) => ({
    ...ACTIVE_GRANT_REVIEW, presetId, requirements: presetId === original.presetId ? requirements :
      requirements.map(item => ({ ...item, grantStatus: "missing", grantRevision: null })),
  }));
  return { functionTools: tools, sequentialCatalog: { defaultPresetId: original.presetId, presets: [] } };
}

describe("Native tool recovery in chat", () => {
  const { renderAgentic } = createWorkspaceFixture();

  test.each(["", "A newer draft"])("uses the recorded failure to offer a switch and keeps the draft (%j)", async draft => {
    const { functionTools, sequentialCatalog } = catalog();
    const turn = {
      ...functionToolSessionTurn("failed"), executionProfile: original.executionProfile, submittedTextBlocks: [prompt], reasonCode: "function_tool_run_failed",
      agentRunInvocationId: receiptTurn.agentRunInvocationId, jobId: receiptTurn.jobId, runId: receiptTurn.runId,
      selection: { ...functionToolSessionTurn("failed").selection, presetDisplayName: original.displayName, modelId: original.modelId },
    };
    const view = sessionWithTurn(emptySession(), turn);
    const receipts = deferred<typeof receiptPage>();
    functionTools.getTurnReceipts.mockReturnValue(receipts.promise);
    const { host, operations } = await renderAgentic({ functionTools, sequentialCatalog, readSavedNativeTools: supported,
      getAgentSession: async () => view });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = draft;
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(host, "Switch to Illustrated research")).toBeUndefined();
    await waitFor(() => !!host.querySelector("[data-tool-failure-message]"));
    const historyCard = host.querySelector(".agentic-session-message--assistant");
    receipts.resolve({ ...receiptPage, sessionId: turn.sessionId, turnId: turn.turnId, state: "failed", revision: turn.revision,
      executionProfile: turn.executionProfile!, runClassification: "failed", knownAttemptCount: 0, knownUnsuccessfulCount: 0,
      completedWithToolLimitations: false, items: [], nativeToolActivity: [
        { kind: "web_search", succeeded: 1, unsuccessful: 0, unresolved: 0 },
        { kind: "image_generation", succeeded: 0, unsuccessful: 1, unresolved: 0 },
      ] });
    await waitFor(() => !!queryButton(host, "Switch to Illustrated research"));
    expect(host.querySelector(".agentic-session-message--assistant")).toBe(historyCard);
    expect(historyCard?.textContent).toContain("“Research” couldn’t complete image generation");
    const notice = host.querySelector(".agentic-native-tool-notice")!;
    expect(notice.textContent).toContain("with image-model on this attempt");
    expect(notice.textContent).toContain("for image generation and web search?");
    expect(host.querySelector(".agentic-profile-trigger")?.textContent).toContain("Research");
    queryButton(host, "Switch to Illustrated research")!.click();
    await waitFor(() => host.querySelector(".agentic-profile-trigger")?.textContent?.includes("Illustrated research"));
    await waitFor(() => host.textContent?.includes("6 permissions need review"));
    expect(goal.value).toBe(draft || prompt);
    expect(host.contains(notice)).toBe(false);
    expect(functionTools.submit).not.toHaveBeenCalled();
    expect(functionTools.decideInitial).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("first checks delivery, then offers a switch only after the original request is definitively rejected", async () => {
    const { functionTools, sequentialCatalog } = catalog();
    functionTools.submit.mockRejectedValue(new ApiClientError("Lost acknowledgement", "network"));
    const receipt = deferred<never>();
    functionTools.recoverSubmission.mockReturnValue(receipt.promise);
    const read = vi.fn<Read>(async (selections, signal) => supported(
      selections.filter(item => item.modelId !== original.imageGenerationModelId), signal));
    const { host, operations } = await renderAgentic({ functionTools, sequentialCatalog, readSavedNativeTools: read });
    const goal = host.querySelector<HTMLTextAreaElement>(".agentic-field--goal textarea")!;
    goal.value = prompt;
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    queryButton(host, "Send")!.click();
    await waitFor(() => functionTools.recoverSubmission.mock.calls.length > 0);
    expect(host.textContent).toContain("Checking whether your message was received");
    expect(read).not.toHaveBeenCalled();
    expect(queryButton(host, "Switch to Illustrated research")).toBeUndefined();
    const catalogRefreshes = functionTools.refreshFunctionToolCatalogs.mock.calls.length;
    receipt.reject(new FunctionToolProfileToolsChangedError());
    await waitFor(() => !!queryButton(host, "Switch to Illustrated research"));
    expect(host.textContent).toContain("“Research” can’t use image generation with its current image-model setup.");
    queryButton(host, "Switch to Illustrated research")!.click();
    expect(goal.value).toBe(prompt);
    expect(functionTools.submit).toHaveBeenCalledOnce();
    expect(functionTools.refreshFunctionToolCatalogs).toHaveBeenCalledTimes(catalogRefreshes);
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("identifies unverified support and links to Profiles when no replacement is confirmed", async () => {
    const { functionTools, sequentialCatalog } = catalog();
    functionTools.inspectFunctionToolGrants.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    const onOpenProfiles = vi.fn();
    const { host } = await renderAgentic({ functionTools, sequentialCatalog, onOpenProfiles,
      readSavedNativeTools: async selections => selections.map(item => ({
        ...item, compatibility: item.capabilityName === "web.search" ? "supported" : "unverified",
      })) });
    await waitFor(() => !!host.querySelector(".agentic-native-tool-notice a"));
    const notice = host.querySelector(".agentic-native-tool-notice")!;
    expect(notice.textContent).toContain("Branespace hasn’t verified image generation with image-model");
    expect(notice.querySelector("button")).toBeNull();
    const link = notice.querySelector("a")!;
    link.click();
    expect(onOpenProfiles).toHaveBeenCalledExactlyOnceWith(link);
    expect(functionTools.submit).not.toHaveBeenCalled();
  });

  test("explains a known tool setup problem before sending and drops a suggestion when the selection changes", async () => {
    const { functionTools, sequentialCatalog } = catalog();
    functionTools.inspectFunctionToolGrants.mockRejectedValue(new FunctionToolProfileToolsChangedError());
    const answer = deferred<Awaited<ReturnType<Read>>>();
    const read = vi.fn<Read>(async (selections, signal) => {
      if (selections.some(item => item.modelId === original.imageGenerationModelId)) {
        return supported(selections.filter(item => item.capabilityName === "web.search"), signal);
      }
      return answer.promise;
    });
    const { host } = await renderAgentic({ functionTools, sequentialCatalog, readSavedNativeTools: read });
    await waitFor(() => read.mock.calls.length === 2);
    expect(host.querySelector(".agentic-native-tool-notice")?.textContent).toContain("with its current image-model setup");
    const checked = read.mock.calls[1]!;
    selectComposerProfile(host, alternative.presetId);
    answer.resolve(await supported(...checked));
    await waitFor(() => host.querySelector(".agentic-profile-trigger")?.textContent?.includes(alternative.displayName));
    expect(queryButton(host, "Switch to Illustrated research")).toBeUndefined();
    expect(host.textContent).not.toContain("with its current image-model setup");
    expect(functionTools.submit).not.toHaveBeenCalled();
  });

  test("suggests only a saved profile with current support for both tools and the draft's file mode", async () => {
    const source = choice(original);
    const read: Read = async (selections, signal) => {
      const options = await supported(selections, signal);
      return options.flatMap(item => item.modelId === "image-model" ? [] :
        [{ ...item, compatibility: item.modelId === "untested" ? "unverified" : "supported" }]);
    };
    const rejected: FunctionToolProfile[] = [
      { ...alternative, imageGenerationModelId: original.imageGenerationModelId },
      { ...alternative, imageGenerationModelId: "untested" },
      { ...alternative, webSearchModelId: null },
      { ...alternative, executionProfile: CONTEXTUAL_FUNCTION_TOOLS },
      { ...alternative, status: "deleted" as const },
    ];
    const unrelated = rejected.map(choice);
    const signal = new AbortController().signal;
    const result = await nativeToolRecovery(source, unrelated, read, signal, false, []);
    expect(result?.candidate).toBeUndefined();
    expect(result?.message).toContain("“Research” can’t use image generation with its current image-model setup.");
    expect(result?.message).toContain("No other saved profile could be confirmed");
    const match = await nativeToolRecovery(source, [...unrelated, choice(alternative)], read, signal, false, []);
    expect(match?.candidate?.preset).toBe(alternative);
    const textOnly = choice({ ...alternative, executionProfile: TEXT_FUNCTION_TOOLS });
    expect((await nativeToolRecovery(source, [textOnly], read, signal, true, []))?.candidate).toBeUndefined();
    expect(await nativeToolRecovery(source, [choice(alternative)], supported, signal, false, [])).toBeUndefined();
  });

  test("uncertain outcomes and unrelated failures give no basis for a capability diagnosis", () => {
    const failed = functionToolSessionTurn("failed");
    expect(failedNativeTools({ ...failed, state: "outcome_unknown", reasonCode: "image_generation_failed" })).toEqual([]);
    expect(failedNativeTools({ ...failed, reasonCode: "bound_model_failed", providerFailureCode: "rate_or_quota_limited" }, ["image.generate"])).toEqual([]);
    expect(failedNativeTools({ ...failed, reasonCode: "function_tool_run_failed" })).toEqual([]);
    expect(failedNativeTools({ ...failed, reasonCode: "web_search_failed" })).toEqual(["web.search"]);
  });
});
