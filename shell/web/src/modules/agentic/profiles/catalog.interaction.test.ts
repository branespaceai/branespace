import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { completedSubmission, completedSessionTurn } from "../interactionFixtures/sessions.test.fixture";
import { waitFor, waitForElement, queryButton } from "../interactionFixtures/browser.test.fixture";
import { SEQUENTIAL_PRESET_ID, AGENT_PROVIDER, MODEL_PROVIDER, MODEL_ID, sequentialPresetV5, QWEN_SEQUENTIAL_PRESET_ID, QWEN_SEQUENTIAL_PRESET_REVISION, OLLAMA_MODEL_PROVIDER, OLLAMA_MODEL_PLUGIN, QWEN_MODEL_ID, authority, defaultModelOptions, AGENT_PLUGIN, PRESET_ID, defaultCatalog, preset, sequentialPresetV4, defaultSequentialCatalog } from "../interactionFixtures/profiles.test.fixture";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { functionToolOperations, CONVERSATION_TOOL_PROFILE } from "../../../../test-support/functionToolConversation";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic, renderAgenticWithoutCommands } = createWorkspaceFixture();


  test.each(["listModelOnlyCompositionPresets", "listSequentialCompositionPresets"] as const)(
    "keeps healthy tool profiles usable when %s fails", async (method) => {
      const tools = functionToolOperations();
      const { host } = await renderAgentic({
        functionTools: tools,
        [method]: vi.fn().mockRejectedValue(new Error("Catalog unavailable")),
        sequentialCatalog: { defaultPresetId: CONVERSATION_TOOL_PROFILE.presetId, presets: [] },
      });
      await waitFor(() => host.textContent?.includes("Some profiles unavailable"));
      const profile = host.querySelector<HTMLSelectElement>(".agentic-field--profile select")!;
      expect([...profile.options].some(option => option.value === CONVERSATION_TOOL_PROFILE.presetId)).toBe(true);
      profile.value = CONVERSATION_TOOL_PROFILE.presetId;
      profile.dispatchEvent(new Event("change", { bubbles: true }));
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
});
