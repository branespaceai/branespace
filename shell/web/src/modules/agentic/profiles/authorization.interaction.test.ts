import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import type { AgenticViewOperations } from "../../../contracts/agents/agentic";
import { authority, historyRevokedAuthority, toolAuthority, toolSequentialCatalog, SEQUENTIAL_AGENT_PROVIDER, AGENT_PLUGIN, MODEL_PROVIDER, MODEL_PLUGIN, MODEL_ID, AGENT_PROVIDER } from "../interactionFixtures/profiles.test.fixture";
import { waitFor, queryButton, waitForElement } from "../interactionFixtures/browser.test.fixture";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { completedArtifactImport } from "../interactionFixtures/sessions.test.fixture";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();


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

    await waitFor(() => queryButton(document.body, "Authorize this profile")?.hidden === false);
    const profile = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-profile-trigger",
    );
    expect(document.body.querySelector(".agentic-field--model")).toBeNull();
    const authorityPrompt = await waitForElement<HTMLDetailsElement>(
      host,
      ".agentic-run-details",
    );
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = () => document.querySelector<HTMLDivElement>(".agentic-authority-dialog");
    expect(profile.closest(".agentic-session-bar")).toBeNull();
    expect(profile.closest(".agentic-composer")).not.toBeNull();
    const composerStart = profile.closest(".agentic-composer-footer__start");
    expect(composerStart).not.toBeNull();
    expect(Array.from(composerStart?.querySelectorAll(".agentic-profile-trigger") ?? [])).toEqual([
      profile,
    ]);
    expect(authorityPrompt.hidden).toBe(false);
    expect(authorityPrompt.open).toBe(true);
    expect(manageAuthority.hidden).toBe(true);
    expect((authorityDialog()?.isConnected ?? false)).toBe(false);
    expect(authorityPrompt.querySelector("summary")?.textContent).toBe(
      "Authorization required",
    );
    expect(authorityPrompt.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );
    expect(authorityPrompt.textContent).toContain(
      "Each grant persists independently until revoked",
    );
    expect(document.body.textContent).not.toContain("Profile & authorization");
    const goal = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    expect(goal.rows).toBe(2);
    goal.value = "Wait until I explicitly run.";
    goal.dispatchEvent(new Event("input", { bubbles: true }));
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);

    queryButton(document.body, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(document.body, "Send")?.disabled === false);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain(
      "Every grant required by this exact autonomous profile is active",
    );
    expect(authorityPrompt.hidden).toBe(true);
    expect(authorityPrompt.open).toBe(false);
    expect(manageAuthority.hidden).toBe(false);
    expect(manageAuthority.getAttribute("aria-haspopup")).toBe("dialog");
    expect((authorityDialog()?.isConnected ?? false)).toBe(false);

    manageAuthority.click();
    expect((authorityDialog()?.isConnected ?? false)).toBe(true);
    expect(
      document.body.querySelector<HTMLButtonElement>(
        'button[data-authority-grant-kind="conversation_history"]',
      )?.hidden,
    ).toBe(false);
    expect(authorityDialog()?.textContent).toContain(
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

    const openManager = await waitForElement<HTMLButtonElement>(host, ".agentic-authority-management-action");
    await waitFor(() => !openManager.hidden);
    openManager.click();
    const revoke = await waitForElement<HTMLButtonElement>(document.body,
      'button[data-authority-grant-kind="conversation_history"]');
    const manageAuthority = await waitForElement<HTMLButtonElement>(
      host,
      ".agentic-authority-management-action",
    );
    const authorityDialog = () => document.querySelector<HTMLDivElement>(".agentic-authority-dialog");
    await waitFor(() => revoke.hidden === false);
    manageAuthority.click();
    expect((authorityDialog()?.isConnected ?? false)).toBe(true);
    revoke.click();

    await waitFor(() => revokeModelOnlyRunAuthority.mock.calls.length === 1);
    expect(
      revokeModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile,
    ).toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    await waitFor(
      () => queryButton(document.body, "Authorize this profile")?.hidden === false,
    );
    expect(
      document.body.querySelector(
        'button[data-authority-grant-kind="conversation_history"]',
      ),
    ).toBeNull();
    expect(manageAuthority.hidden).toBe(false);
    expect((authorityDialog()?.isConnected ?? false)).toBe(false);
    expect(
      document.body.querySelector<HTMLDetailsElement>(".agentic-run-details")?.open ?? false,
    ).toBe(true);
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("Authorization required");
    expect(document.body.textContent).toContain("Leaf model is active");
    expect(document.body.textContent).toContain(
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
    const authorityDialog = () => document.querySelector<HTMLDivElement>(".agentic-authority-dialog");
    expect(authorityPrompt.hidden).toBe(true);
    expect(manageAuthority.hidden).toBe(false);
    expect(document.body.textContent).toContain(
      "image-generation requests and results",
    );
    expect(document.body.textContent).toContain("bounded Memory processing");
    expect(document.body.textContent).toContain("Web-search queries and results");
    manageAuthority.click();
    expect((authorityDialog()?.isConnected ?? false)).toBe(true);
    expect(
      authorityDialog()!.querySelectorAll(".agentic-authority-grant-row"),
    ).toHaveLength(6);
    expect(
      Array.from(
        authorityDialog()!.querySelectorAll<HTMLButtonElement>(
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
    expect(authorityDialog()?.textContent).toContain("Memory retention");
    expect(authorityDialog()?.textContent).toContain("Memory embedding");
    expect(
      queryButton(document.body, "Revoke conversation-context access")?.hidden,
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
    const authorityDialog = () => document.querySelector<HTMLDivElement>(".agentic-authority-dialog");
    await waitFor(() => authorize.hidden === false);
    expect(manageAuthority.hidden).toBe(false);
    expect(
      document.body.querySelector(".agentic-composer .agentic-authority-grant-list"),
    ).toBeNull();
    expect(authorityDialog()).toBeNull();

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
      authorityDialog()!,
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
    expect((authorityDialog()?.isConnected ?? false)).toBe(false);
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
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
      document.body.textContent?.includes("Branespace is unavailable or restarting"),
    );
    expect(grantModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(inspectModelOnlyRunAuthority).toHaveBeenCalledTimes(2);
    expect(submitModelOnlyRun).not.toHaveBeenCalled();
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
    expect(authorize.hidden).toBe(true);
    expect(document.body.textContent).toContain("The command outcome remains unknown");
    expect(document.body.textContent).toContain("The command was not retried");
    expect(document.body.textContent).toContain(
      "Start or restart Branespace, then open the fresh trusted Shell URL it prints",
    );
    expect(document.body.textContent).not.toContain(privateGrantFailure);
    expect(document.body.textContent).not.toContain(privateInspectionFailure);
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

    const openManager = await waitForElement<HTMLButtonElement>(host, ".agentic-authority-management-action");
    await waitFor(() => !openManager.hidden);
    openManager.click();
    const revoke = await waitForElement<HTMLButtonElement>(document.body,
      'button[data-authority-grant-kind="conversation_history"]');
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 2);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain(
      "current state was reconciled after an uncertain response",
    );
    expect(document.body.textContent).not.toContain(privateFailureText);
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
  });

  test("fails a rejected history revoke visibly without exposing private failure text", async () => {
    const privateFailureText = "secret-provider-payload-must-not-render";
    const revokeModelOnlyRunAuthority = vi
      .fn<AgenticViewOperations["revokeModelOnlyRunAuthority"]>()
      .mockRejectedValueOnce(new ApiClientError(privateFailureText, "http", 409));
    const { host } = await renderAgentic({ revokeModelOnlyRunAuthority });

    const openManager = await waitForElement<HTMLButtonElement>(host, ".agentic-authority-management-action");
    await waitFor(() => !openManager.hidden);
    openManager.click();
    const revoke = await waitForElement<HTMLButtonElement>(document.body,
      'button[data-authority-grant-kind="conversation_history"]');
    await waitFor(() => revoke.hidden === false);
    revoke.click();

    await waitFor(() => document.body.textContent?.includes("HTTP 409") === true);
    expect(revokeModelOnlyRunAuthority).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain("Core rejected the command");
    expect(document.body.textContent).not.toContain(privateFailureText);
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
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
    await waitFor(() => queryButton(document.body, "Authorize this profile")?.hidden === false);
    expect(inspectModelOnlyRunAuthority.mock.calls[0]?.[0].selection.executionProfile)
      .toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    expect(document.body.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);

    queryButton(document.body, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 1);
    await waitFor(() => queryButton(document.body, "Send")?.disabled === false);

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
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(document.body, "Authorize this profile")?.hidden === false);
    expect(document.body.textContent).toContain(
      "complete exact set required by the selected autonomous profile",
    );

    queryButton(document.body, "Authorize this profile")?.click();
    await waitFor(() => grantModelOnlyRunAuthority.mock.calls.length === 2);
    await waitFor(() => queryButton(document.body, "Send")?.disabled === false);

    document.body.querySelector<HTMLButtonElement>(".agentic-attachment-remove")?.click();
    await waitFor(() => inspectModelOnlyRunAuthority.mock.calls.length === 3);
    expect(inspectModelOnlyRunAuthority.mock.calls[2]?.[0].selection.executionProfile)
      .toBe("agent.run.sequential.conversation_tools_trusted_host.v4");
    expect(queryButton(document.body, "Send")?.disabled).toBe(true);
    await waitFor(() => queryButton(document.body, "Authorize this profile")?.hidden === false);
  });
});
