import { createWorkspaceFixture } from "../interactionFixtures/workspace.test.fixture";
import { describe, test, vi, expect } from "vitest";
import { deferred, waitForElement, waitFor, queryButton } from "../interactionFixtures/browser.test.fixture";
import type { AgentSessionView, ModelOnlyCompositionPresetCatalog, ModelOnlyRunAuthority, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { emptySession } from "../interactionFixtures/sessions.test.fixture";
import { defaultCatalog, authority, sequentialPresetV5, QWEN_SEQUENTIAL_PRESET_ID, QWEN_SEQUENTIAL_PRESET_REVISION, OLLAMA_MODEL_PROVIDER, OLLAMA_MODEL_PLUGIN, QWEN_MODEL_ID, PRESET_ID } from "../interactionFixtures/profiles.test.fixture";
import type { AgenticModuleBindings } from "../workspace/module";
describe("Agentic workspace interaction boundary", () => {
  const { renderAgentic } = createWorkspaceFixture();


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
});
