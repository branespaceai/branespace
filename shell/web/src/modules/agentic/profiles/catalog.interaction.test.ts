import { routing } from "../interactionFixtures/routing.test.fixture";
import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { completedSubmission, completedSessionTurn } from "../interactionFixtures/sessions.test.fixture";
import { deferred, profileMenuItems, selectComposerProfile, waitFor, waitForElement, waitForToolPermissionRead, queryButton } from "../interactionFixtures/browser.test.fixture";
import { SEQUENTIAL_PRESET_ID, AGENT_PROVIDER, MODEL_PROVIDER, MODEL_ID, sequentialPresetV5, QWEN_SEQUENTIAL_PRESET_ID, QWEN_SEQUENTIAL_PRESET_REVISION, OLLAMA_MODEL_PROVIDER, OLLAMA_MODEL_PLUGIN, QWEN_MODEL_ID, authority, defaultModelOptions, AGENT_PLUGIN, PRESET_ID, defaultCatalog, preset, sequentialPresetV4, defaultSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
import { ACTIVE_GRANT_REVIEW } from "../../../../test-support/functionToolGrants";
import type { FunctionToolProfile } from "../../../contracts/functionTools/functionTools";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, renderAgenticWithoutCommands } = createWorkspaceFixture();

  test("does not label an indeterminate tool profile unavailable before or after its permission read", async () => {
    const tools = functionToolOperations();
    const permissionRead = deferred<typeof ACTIVE_GRANT_REVIEW>();
    tools.inspectFunctionToolGrants.mockReturnValueOnce(permissionRead.promise);
    const { host, operations } = await renderAgentic({
      functionTools: tools,
      sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] },
    });
    await waitFor(() => tools.inspectFunctionToolGrants.mock.calls.length === 1);
    const message = host.querySelector<HTMLElement>(".agentic-provider-message")!;
    const details = host.querySelector<HTMLDetailsElement>(".agentic-run-details")!;

    expect(message.textContent).toBe("");
    expect(message.hidden).toBe(true);
    expect(details.hidden).toBe(true);
    expect(profileMenuItems(host)[0]?.textContent).not.toContain("Unavailable");
    expect(host.textContent).toContain(`Model ${CONVERSATION_TOOL_PROFILE.modelId} · saved in profile`);

    permissionRead.resolve(ACTIVE_GRANT_REVIEW);
    await waitForToolPermissionRead(tools);
    expect(message.textContent).toBe("");
    expect(message.hidden).toBe(true);
    expect(details.hidden).toBe(true);
    expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
    expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
    expect(tools.submit).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test.each(["refresh", "switch"] as const)(
    "clears a real unavailable warning when %s selects an indeterminate tool profile", async (recovery) => {
      const tools = functionToolOperations();
      const unavailable = {
        ...CONVERSATION_TOOL_PROFILE,
        presetId: recovery === "switch" ? "unavailable-tool-profile" : CONVERSATION_TOOL_PROFILE.presetId,
        availability: "unavailable" as const,
        availabilityReason: "This profile's saved tool binding is unavailable.",
      };
      let profiles: readonly FunctionToolProfile[] = recovery === "switch"
        ? [unavailable, CONVERSATION_TOOL_PROFILE] : [unavailable];
      tools.listFunctionToolProfiles.mockImplementation(async () => ({
        presets: profiles, limit: 50, returnedCount: profiles.length, nextAfterPresetId: null,
      }));
      let invalidate: (() => void) | undefined;
      const { host, operations } = await renderAgentic({
        functionTools: tools,
        sequentialCatalog: { defaultPresetId: unavailable.presetId, presets: [] },
        subscribeCoreConfigurationInvalidation(listener) {
          invalidate = listener;
          return { dispose() {} };
        },
      });
      const notice = host.querySelector<HTMLElement>(".agentic-profile-issue")!;
      const details = host.querySelector<HTMLDetailsElement>(".agentic-run-details")!;
      expect(notice.textContent).toContain("Profile unavailable");
      expect(notice.querySelector("a")?.textContent).toBe("Settings → Profiles");
      expect(details.hidden).toBe(true);
      expect(profileMenuItems(host)[0]?.textContent).toBe(unavailable.displayName);
      expect(tools.inspectFunctionToolGrants).not.toHaveBeenCalled();
      const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
      goal.value = "Keep this unsent draft.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      expect(queryButton(host, "Send")?.disabled).toBe(true);

      if (recovery === "refresh") {
        profiles = [CONVERSATION_TOOL_PROFILE];
        invalidate!();
      } else {
        selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
      }
      await waitForToolPermissionRead(tools);
      await waitFor(() => !host.querySelector(".agentic-form")?.hasAttribute("aria-busy"));
      expect(host.querySelector(".agentic-profile-issue")).toBeNull();
      expect(details.hidden).toBe(true);
      expect(goal.value).toBe("Keep this unsent draft.");
      expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(CONVERSATION_TOOL_PROFILE.presetId);
      expect(profileMenuItems(host).find((item) => item.dataset.profileId === CONVERSATION_TOOL_PROFILE.presetId)?.textContent).not.toContain("Unavailable");
      expect(tools.inspectFunctionToolGrants).toHaveBeenCalledOnce();
      expect(tools.refreshFunctionToolCatalogs).not.toHaveBeenCalled();
      expect(tools.submit).not.toHaveBeenCalled();
      expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
      expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
    },
  );


  test.each(["listModelOnlyCompositionPresets", "listSequentialCompositionPresets"] as const)(
    "keeps healthy tool profiles usable when %s fails", async (method) => {
      const tools = functionToolOperations();
      const { host } = await renderAgentic({
        functionTools: tools,
        [method]: vi.fn().mockRejectedValue(new Error("Catalog unavailable")),
        sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [sequentialPresetV5()] },
      });
      await waitFor(() => host.textContent?.includes("Some profiles unavailable"));
      expect(profileMenuItems(host).some(option => option.dataset.profileId === CONVERSATION_TOOL_PROFILE.presetId)).toBe(true);
      selectComposerProfile(host, CONVERSATION_TOOL_PROFILE.presetId);
      const goal = host.querySelector<HTMLTextAreaElement>("textarea")!;
      goal.value = "Use the healthy profile.";
      goal.dispatchEvent(new Event("input", { bubbles: true }));
      await waitFor(() => queryButton(host, "Send")?.disabled === false);
      queryButton(host, "Send")!.click();
      await waitFor(() => tools.submit.mock.calls.length === 1);
      expect(tools.submit).toHaveBeenCalledWith(expect.objectContaining({
        presetId: CONVERSATION_TOOL_PROFILE.presetId,
      }));
    },
  );

  test("uses the exact default autonomous profile and submits its saved model", async () => {
    const submitModelOnlyRun = vi
      .fn<AgenticViewOperations["submitModelOnlyRun"]>()
      .mockResolvedValue(completedSubmission());
    const { host } = await renderAgentic({ submitModelOnlyRun });

    await waitFor(() => host.textContent?.includes("Agent profile — gpt-5.6"));
    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    expect(profile.value).toBe(SEQUENTIAL_PRESET_ID);
    expect(profile.textContent).toBe("Agent profile — gpt-5.6");
    await waitFor(() => host.querySelector(".agentic-form")?.hasAttribute("aria-busy") === false);
    const profileMessage = host.querySelector<HTMLElement>(".agentic-provider-message")!;
    expect(profileMessage.hidden).toBe(true);
    expect(profileMessage.textContent).toBe("");
    expect(profileMenuItems(host).map((option) => option.textContent)).toEqual([
      "Agent profile — gpt-5.6",
      "Agent profile — gpt-5.5",
      "Agent profile — gpt-4.1",
    ]);
    expect(profileMenuItems(host)[0]?.textContent).not.toContain("ai.branespace");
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

  test("uses only the saved Agent's matching local discovery and clears advice across providers", async () => {
    const small = sequentialPresetV5({
      presetId: QWEN_SEQUENTIAL_PRESET_ID, displayName: "Small Agent", modelId: "untagged",
      modelProviderId: "fixture.local", modelProviderPluginId: "fixture.provider",
    });
    const other = sequentialPresetV5({ modelId: small.modelId });
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>().mockResolvedValue({
      ...defaultModelOptions(), requestedProviderId: small.modelProviderId, providerId: small.modelProviderId,
      providerPluginId: small.modelProviderPluginId, providerClass: "local_runtime", dataEgressClass: "local_process",
      options: [{ modelId: small.modelId, availability: "available", modelAdvice: { parameterCount: 1e9, memoryFit: "unknown" } }],
    });
    const { host } = await renderAgentic({
      sequentialCatalog: { defaultPresetId: small.presetId, presets: [small, other] },
      listModelOptions,
    });
    const note = host.querySelector<HTMLElement>(".agentic-provider-message")!;
    await waitFor(() => !note.hidden);
    expect(note.textContent).toContain("This small model");
    expect(note.textContent).not.toContain("Memory fit is unknown");
    expect(host.textContent).toContain("Model untagged · saved in profile");
    expect(listModelOptions).toHaveBeenCalledOnce();
    selectComposerProfile(host, other.presetId);
    await waitFor(() => listModelOptions.mock.calls.length === 2 && !note.textContent && note.hidden === true);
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
              providerClass: "local_runtime",
              dataEgressClass: "local_process",
              connectionTypeId: "ai.branespace.provider.ollama.local",
              providerArtifactDigest: `sha256:${"9".repeat(64)}`,
              options: [{ modelId: QWEN_MODEL_ID, availability: "available", modelAdvice: { parameterCount: 27e9, memoryFit: "loaded" } }],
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

    expect(profileMenuItems(host).map((item) => item.textContent)).toEqual([
      "OpenAI tools",
      "local qwen3.8 27b mxfp8",
    ]);

    selectComposerProfile(host, qwenProfile.presetId);

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(host.querySelector(".agentic-provider-message")?.textContent).toBe("");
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
    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );

    expect(profileMenuItems(host).map((item) => item.dataset.profileId)).toEqual([
      standard.presetId,
      memoryOff.presetId,
    ]);
    selectComposerProfile(host, memoryOff.presetId);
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

    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    expect(profile.value).toBe(qwenProfile.presetId);
    expect(profileMenuItems(host)[0]?.textContent).toBe(
      "local qwen3.8 27b mxfp8",
    );
    queryButton(host, "Details")!.click();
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

    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    expect(profile.value).toBe(qwenProfile.presetId);
    expect(profileMenuItems(host)[0]?.textContent).toBe(qwenProfile.displayName);
    queryButton(host, "Details")!.click();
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

    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    expect(profile.value).toBe(retained.presetId);
    expect(profileMenuItems(host)[0]?.textContent).toBe(retained.displayName);
    queryButton(host, "Details")!.click();
    expect(host.textContent).toContain("Edit and save this older profile");
    expect(inspectModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test.each(["success", "failure"] as const)("transitions from empty setup guidance through refresh %s to a usable profile", async (refresh) => {
    let invalidate: (() => void) | undefined;
    const open = vi.fn();
    const list = vi.fn<NonNullable<AgenticViewOperations["listSequentialCompositionPresets"]>>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockResolvedValue(defaultSequentialCatalog());
    if (refresh === "failure") list.mockRejectedValueOnce(new Error("Catalog unavailable"));
    const { host, operations } = await renderAgentic({
      listSequentialCompositionPresets: list,
      onOpenProfiles: open,
      subscribeCoreConfigurationInvalidation(listener) {
        invalidate = listener;
        return { dispose() {} };
      },
    });

    await waitFor(() => host.textContent?.includes("No run profile selected"));
    const notice = host.querySelector<HTMLElement>(".agentic-profile-issue")!;
    expect(notice).not.toBeNull();
    expect(notice.textContent).toContain("System → Settings → Onboarding Wizard");
    expect(host.textContent).not.toContain("Choose a profile.");
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled).toBe(true);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(open).not.toHaveBeenCalled();
    const link = notice.querySelector<HTMLAnchorElement>('a[href="?settings=profiles"]')!;
    link.click();
    expect(open).toHaveBeenCalledWith(link);
    expect(list).toHaveBeenCalledOnce();

    invalidate?.();
    const notices = host.querySelector<HTMLElement>(".agentic-profile-load-notice")!;
    if (refresh === "failure") {
      await waitFor(() => queryButton(notices, "Retry")?.disabled === false);
      expect(notices.querySelector(".agentic-profile-issue")).toBeNull();
      expect(notices.querySelectorAll(".ui-alert")).toHaveLength(1);
      expect(queryButton(host, "Send")?.disabled).toBe(true);
      expect(list).toHaveBeenCalledTimes(2);
      queryButton(notices, "Retry")!.click();
    }
    await waitFor(() => host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled === false);
    expect(notices.hidden).toBe(true);
    expect(list).toHaveBeenCalledTimes(refresh === "failure" ? 3 : 2);
    expect(host.querySelector<HTMLTextAreaElement>("textarea")?.disabled).toBe(false);
    expect(host.querySelector(".agentic-profile-issue")).toBeNull();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("keeps a failed read distinct from an empty conversation catalog", async () => {
    const { host } = await renderAgentic({
      listSequentialCompositionPresets: vi.fn().mockRejectedValue(new Error("Unavailable")),
    });
    await waitFor(() => queryButton(host, "Retry") !== undefined);
    expect(host.textContent).not.toContain("Onboarding Wizard");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
  });

  test("keeps a router-only catalog distinct from an empty conversation catalog", async () => {
    const { host } = await renderAgentic({
      sequentialCatalog: { defaultPresetId: null, presets: [] }, routing: routing(),
    });
    await waitFor(() => host.textContent?.includes("No run profile selected"));
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.disabled).toBe(false);
    expect(host.textContent).not.toContain("Onboarding Wizard");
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
      host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value,
    ).toBe("");
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
  });

  test("explains lost trusted-session authority instead of claiming no profile exists", async () => {
    const { host } = await renderAgenticWithoutCommands();

    await waitFor(() => host.textContent?.includes("could not reattach"));
    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(profile.disabled).toBe(true);
    expect(profile.textContent).toBe("Trusted Shell session unavailable");
    expect(goal.disabled).toBe(true);
    expect(host.textContent).not.toContain(
      "No profile is selected implicitly when Core has no default",
    );
  });

  test.each(["unavailable", "indeterminate"] as const)("preserves an %s sequential default and explains why without substituting", async (availability) => {
    const inspect = vi.fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>();
    const defaultSequential = defaultSequentialCatalog().presets[0]!;
    const unavailable = {
      ...defaultSequential,
      availability,
      availabilityReason: "Configured model is not currently advertised.",
    } as const;
    const openProfiles = vi.fn();
    const { host, operations } = await renderAgentic({
      sequentialCatalog: {
        defaultPresetId: SEQUENTIAL_PRESET_ID,
        presets: [unavailable],
      },
      inspectModelOnlyRunAuthority: inspect,
      onOpenProfiles: openProfiles,
    });

    const notice = await waitForElement<HTMLElement>(host, ".agentic-profile-issue");
    expect(host.querySelectorAll(".agentic-profile-issue")).toHaveLength(1);
    expect(notice.querySelector("strong")?.textContent).toBe(
      availability === "indeterminate" ? "Couldn’t check this profile" : "Profile unavailable",
    );
    const details = queryButton(notice, "Details")!;
    expect(details.getAttribute("aria-expanded")).toBe("false");
    expect(host.textContent).not.toContain(unavailable.availabilityReason);
    details.click();
    expect(details.getAttribute("aria-expanded")).toBe("true");
    expect(host.textContent?.split(unavailable.availabilityReason)).toHaveLength(2);
    expect(host.querySelector<HTMLElement>(".agentic-provider-message")?.hidden).toBe(true);
    expect(host.querySelector<HTMLElement>(".agentic-run-details")?.hidden).toBe(true);

    const draft = host.querySelector<HTMLTextAreaElement>("textarea")!;
    draft.value = "Keep my draft.";
    draft.dispatchEvent(new Event("input", { bubbles: true }));
    const link = notice.querySelector<HTMLAnchorElement>("a")!;
    expect(link.textContent).toBe("Settings → Profiles");
    expect(new URL(link.href).searchParams.get("settings")).toBe("profiles");
    link.click();
    expect(openProfiles).toHaveBeenCalledExactlyOnceWith(link);
    expect(draft.value).toBe("Keep my draft.");
    expect(host.querySelector<HTMLButtonElement>(".agentic-profile-trigger")?.value).toBe(SEQUENTIAL_PRESET_ID);
    expect(queryButton(host, "Send")?.disabled).toBe(true);
    expect(inspect).not.toHaveBeenCalled();
    expect(operations.grantModelOnlyRunAuthority).not.toHaveBeenCalled();
    expect(operations.submitAgentSessionTurn).not.toHaveBeenCalled();
  });

  test("routes a rejected authority inspection to profile settings", async () => {
    const privateFailureText = "private-profile-binding-detail-must-not-render";
    const inspectModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["inspectModelOnlyRunAuthority"]>()
      .mockRejectedValue(
        new ApiClientError(privateFailureText, "http", 422),
      );
    const { host } = await renderAgentic({ inspectModelOnlyRunAuthority });

    await waitFor(() => host.textContent?.includes("Run profile needs repair"));

    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(host.querySelector(".agentic-profile-issue a")?.textContent).toBe("Settings → Profiles");
    queryButton(host, "Details")!.click();
    expect(host.textContent).toContain("Check the agent, model and tools");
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
      "Review this run profile in Settings → Profiles",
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
});
