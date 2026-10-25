import { chooseProfileOption, profileValue } from "../profiles/configuration/profileTestControls";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import {
  COMPUTER_SELECTION_ID,
  COMPACTION_SELECTION,
  SEQUENTIAL_AGENT_PROVIDER_ID,
  buttonByLabel,
  clickButton,
  compositionPreset,
  deferred,
  finishProfileWizard,
  legacyV4SequentialCompositionPreset,
  nativeToolSequentialCompositionPreset,
  onboardingOperations,
  renderSystem,
  sequentialCompositionOptions,
  sequentialCompositionPreset,
  setInputValue,
  setupSystemSurfaceFixtures,
  waitFor,
  waitForElement,
  waitForRunProviderSelection,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test("creates an Agentic profile and preserves a failed post-create refresh", async () => {
    const onRunProfilesChanged = vi.fn();
    const refreshMessage =
      "Change saved, but profiles could not be refreshed. Refresh profiles to inspect the saved state.";
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockRejectedValueOnce(new Error("Fixture read unavailable"));
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockResolvedValue(compositionPreset());
    const setDefaultCompositionPreset = vi
      .fn<OnboardingOperations["setDefaultCompositionPreset"]>()
      .mockResolvedValue(undefined);
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      setDefaultCompositionPreset,
      listEmbeddingTargetPresets: vi
        .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
        .mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    clickButton(host, "Profiles");
    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    const modelInput = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Inference model ID"]',
    );
    setInputValue(modelInput, "gpt-5.5");
    const nameInput = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    const familyPicker = await waitForElement<HTMLFieldSetElement>(
      host,
      ".profile-type-cards",
    );
    expect(
      Array.from(
        familyPicker.closest("form")?.querySelectorAll(
          'input[aria-label="Profile name"], .profile-type-cards',
        ) ?? [],
      ),
    ).toEqual([nameInput, familyPicker]);
    setInputValue(nameInput, "Research preset");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => setDefaultCompositionPreset.mock.calls.length === 1);
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(() => document.body.textContent?.includes(refreshMessage));
    const refreshAlerts = Array.from(
      document.body.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).filter((candidate) => candidate.textContent === refreshMessage);
    expect(refreshAlerts).toHaveLength(1);
    expect(refreshAlerts[0]?.closest('[role="dialog"]')).toBeNull();
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(createCompositionPreset).toHaveBeenCalledWith({
      ...COMPACTION_SELECTION,
      displayName: "Research preset",
      agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.example.provider.model.default",
      modelProviderPluginId: "ai.example.provider.model",
      modelId: "gpt-5.5",
      signal: expect.any(AbortSignal),
    });
    expect(setDefaultCompositionPreset).toHaveBeenCalledWith({
      presetId: "preset_00000000000000000000000000000001",
      expectedRevision: "rev_00000000000000000000000000000001",
      signal: expect.any(AbortSignal),
    });
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
    expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    expect(nameInput.value).toBe("");
  });

  test("keeps a run-profile validation failure inside its open editor dialog", async () => {
    const onRunProfilesChanged = vi.fn();
    const validationMessage = "That profile name is already in use.";
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValue({ defaultPresetId: null, presets: [] });
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockRejectedValueOnce(
        new ApiClientError(validationMessage, "http", 422),
      );
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      listEmbeddingTargetPresets: vi
        .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
        .mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    clickButton(host, "Profiles");
    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      ),
      "gpt-5.5",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      ),
      "Duplicate profile",
    );
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    const alert = await waitForElement<HTMLElement>(editor, '[role="alert"]');
    expect(alert.textContent).toBe(validationMessage);
    expect(alert.closest('[role="dialog"]')).toBe(editor);
    expect(
      Array.from(document.body.querySelectorAll('[role="alert"]')).filter(
        (candidate) => candidate.textContent === validationMessage,
      ),
    ).toEqual([alert]);
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
  });

  test.each([
    [
      "definitive",
      422,
      "The created profile could not be selected as the default.",
    ],
    [
      "ambiguous",
      503,
      "Composition preset default outcome is unknown; refetch before another command.",
    ],
  ] as const)(
    "invalidates a confirmed Agentic creation after its %s default-write failure",
    async (_outcome, status, failureMessage) => {
      const onRunProfilesChanged = vi.fn();
      const created = compositionPreset();
      const reconciliationPending = deferred<
        Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
      >();
      const listCompositionPresets = vi
        .fn<OnboardingOperations["listCompositionPresets"]>()
        .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
        .mockImplementationOnce(() => reconciliationPending.promise);
      const createCompositionPreset = vi
        .fn<OnboardingOperations["createCompositionPreset"]>()
        .mockResolvedValue(created);
      const setDefaultCompositionPreset = vi
        .fn<OnboardingOperations["setDefaultCompositionPreset"]>()
        .mockRejectedValueOnce(
          new ApiClientError(failureMessage, "http", status),
        );
      const operations = onboardingOperations({
        listCompositionPresets,
        createCompositionPreset,
        setDefaultCompositionPreset,
        listEmbeddingTargetPresets: vi
          .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
          .mockResolvedValue({ defaultPresetId: null, presets: [] }),
      });
      const { host } = renderSystem(
        undefined,
        undefined,
        operations,
        undefined,
        undefined,
        onRunProfilesChanged,
      );

      clickButton(host, "Profiles");
      await waitFor(() => listCompositionPresets.mock.calls.length === 1);
      await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
      clickButton(host, "Create profile");
      await waitForRunProviderSelection(host);
      const modelInput = await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      );
      setInputValue(modelInput, "gpt-5.5");
      const nameInput = await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      );
      setInputValue(nameInput, "OpenAI research");
      const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
      finishProfileWizard(editor).click();

      await waitFor(() => setDefaultCompositionPreset.mock.calls.length === 1);
      await waitFor(() => listCompositionPresets.mock.calls.length === 2);
      expect(onRunProfilesChanged).not.toHaveBeenCalled();
      reconciliationPending.resolve({
        defaultPresetId: null,
        presets: [created],
      });
      await waitFor(() => onRunProfilesChanged.mock.calls.length === 1);
      await waitFor(() => document.body.textContent?.includes(failureMessage));
      expect(document.body.textContent).toContain("OpenAI research");
      expect(createCompositionPreset).toHaveBeenCalledTimes(1);
      expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
        setDefaultCompositionPreset.mock.invocationCallOrder[0]!,
      );
      expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
        listCompositionPresets.mock.invocationCallOrder[1]!,
      );
      await Promise.resolve();
      expect(createCompositionPreset).toHaveBeenCalledTimes(1);
      expect(setDefaultCompositionPreset).toHaveBeenCalledTimes(1);
      expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    },
  );

  test("identifies and deletes only the selected broken run profile after confirmation", async () => {
    const healthy = compositionPreset();
    const broken = {
      ...compositionPreset(),
      presetId: "preset_00000000000000000000000000000002",
      displayName: "Old broken profile",
      modelId: "retired-model",
      revision: "rev_00000000000000000000000000000002",
      availability: "unavailable" as const,
      availabilityReason: "The saved provider model is no longer available.",
    };
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({
        defaultPresetId: healthy.presetId,
        presets: [healthy, broken],
      })
      .mockResolvedValue({
        defaultPresetId: healthy.presetId,
        presets: [healthy],
      });
    const deleteCompositionPreset = vi
      .fn<OnboardingOperations["deleteCompositionPreset"]>()
      .mockResolvedValue(undefined);
    const operations = onboardingOperations({
      listCompositionPresets,
      deleteCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    const healthyRow = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${healthy.presetId}"]`,
    );
    const brokenRow = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${broken.presetId}"]`,
    );
    expect(healthyRow?.textContent).toContain("OpenAI research");
    expect(healthyRow?.querySelector(".profile-default-badge")?.textContent).toBe("Default");
    expect(brokenRow?.textContent).toContain("Old broken profile");
    expect(brokenRow?.textContent).toContain("Unavailable");

    clickButton(host, "Delete Old broken profile");
    expect(document.body.textContent).toContain("Delete Old broken profile?");
    expect(document.body.textContent).toContain("Durable history is preserved");
    clickButton(host, "Cancel");
    expect(deleteCompositionPreset).not.toHaveBeenCalled();

    clickButton(host, "Delete Old broken profile");
    clickButton(host, "Delete profile");

    await waitFor(() => deleteCompositionPreset.mock.calls.length === 1);
    expect(deleteCompositionPreset).toHaveBeenCalledWith({
      presetId: broken.presetId,
      expectedRevision: broken.revision,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(
      () =>
        document.body.querySelector(`[data-profile-id="${broken.presetId}"]`) === null,
    );
    expect(
      document.body.querySelector(`[data-profile-id="${healthy.presetId}"]`),
    ).not.toBeNull();
  });

  test("edits the selected run profile with its exact Core revision", async () => {
    const original = compositionPreset();
    const updated = {
      ...original,
      displayName: "Primary research",
      modelId: "gpt-5.6",
      revision: "rev_00000000000000000000000000000003",
    };
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({
        defaultPresetId: original.presetId,
        presets: [original],
      })
      .mockResolvedValue({
        defaultPresetId: updated.presetId,
        presets: [updated],
      });
    const replaceCompositionPreset = vi
      .fn<OnboardingOperations["replaceCompositionPreset"]>()
      .mockResolvedValue(updated);
    const operations = onboardingOperations({
      listCompositionPresets,
      replaceCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    await waitForElement(
      host,
      `[data-profile-id="${original.presetId}"]`,
    );
    clickButton(host, "Edit OpenAI research");
    await waitForRunProviderSelection(host);
    const name = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    const model = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Inference model ID"]',
    );
    expect(name.value).toBe("OpenAI research");
    expect(model.value).toBe("gpt-5.5");
    setInputValue(name, "Primary research");
    setInputValue(model, "gpt-5.6");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => replaceCompositionPreset.mock.calls.length === 1);
    expect(replaceCompositionPreset).toHaveBeenCalledWith({
      ...COMPACTION_SELECTION,
      presetId: original.presetId,
      expectedRevision: original.revision,
      displayName: "Primary research",
      agentProviderId: original.agentProviderId,
      agentProviderPluginId: original.agentProviderPluginId,
      modelProviderId: original.modelProviderId,
      modelProviderPluginId: original.modelProviderPluginId,
      modelId: "gpt-5.6",
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    await waitFor(() => document.body.textContent?.includes("Primary research"));
  });

  test("creates a durable autonomous profile from Core-compatible capability options", async () => {
    const created = sequentialCompositionPreset();
    const onRunProfilesChanged = vi.fn();
    const defaultWritePending = deferred<void>();
    const refreshPending = deferred<
      Awaited<
        ReturnType<OnboardingOperations["listSequentialCompositionPresets"]>
      >
    >();
    const listSequentialCompositionPresets = vi
      .fn<OnboardingOperations["listSequentialCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockImplementationOnce(() => refreshPending.promise);
    const listSequentialCompositionOptions = vi
      .fn<OnboardingOperations["listSequentialCompositionOptions"]>()
      .mockResolvedValue({
        hostGenerationId: "00000000-0000-4000-8000-000000000001",
        agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
        modelOptions: [
          {
            modelProviderId: "ai.example.provider.model.default",
            modelId: "gpt-5.6",
            modelProviderClass: "remote_service",
            modelDataEgressClass: "external",
          },
        ],
        memoryDisabledAvailable: true,
        memoryBoundOptions: [],
        computerOptions: [
          {
            computerSelectionId: COMPUTER_SELECTION_ID,
            resourceReference: "00000000-0000-4000-8000-000000000002",
            descriptor: {
              display_label: "This Mac",
              platform_family: "macos",
              architecture: "arm64",
            },
          },
        ],
      });
    const createSequentialCompositionPreset = vi
      .fn<OnboardingOperations["createSequentialCompositionPreset"]>()
      .mockResolvedValue(created);
    const setDefaultSequentialCompositionPreset = vi
      .fn<OnboardingOperations["setDefaultSequentialCompositionPreset"]>()
      .mockImplementationOnce(() => defaultWritePending.promise);
    const operations = onboardingOperations({
      listCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
      listSequentialCompositionPresets,
      listSequentialCompositionOptions,
      createSequentialCompositionPreset,
      setDefaultSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
    expect(listSequentialCompositionOptions).not.toHaveBeenCalled();
    clickButton(host, "Create profile");
    const sequentialFamily = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Agent"]',
    );
    sequentialFamily.click();
    expect(listSequentialCompositionOptions).not.toHaveBeenCalled();
    const agentProvider = await waitForElement<HTMLButtonElement>(
      host,
      'button[aria-label="Agent provider"]',
    );
    chooseProfileOption(agentProvider, SEQUENTIAL_AGENT_PROVIDER_ID);
    await waitFor(() => listSequentialCompositionOptions.mock.calls.length === 1);
    expect(document.body.textContent).toContain("This Mac");
    const name = await waitForElement<HTMLInputElement>(
      host,
      'input[aria-label="Profile name"]',
    );
    setInputValue(name, "Research workstation");
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(editor).click();

    await waitFor(() => setDefaultSequentialCompositionPreset.mock.calls.length === 1);
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
    expect(listSequentialCompositionPresets).toHaveBeenCalledTimes(1);
    defaultWritePending.resolve();
    await waitFor(() => onRunProfilesChanged.mock.calls.length === 1);
    await waitFor(() => listSequentialCompositionPresets.mock.calls.length === 2);
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
    expect(onRunProfilesChanged.mock.invocationCallOrder[0]!).toBeGreaterThan(
      setDefaultSequentialCompositionPreset.mock.invocationCallOrder[0]!,
    );
    expect(buttonByLabel(editor, "Finish").getAttribute("aria-busy")).toBe("true");
    expect(buttonByLabel(editor, "Finish").querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(editor.querySelector(".ui-loading-indicator")).toBeNull();
    expect(editor.querySelector(".profile-editor-form")?.getAttribute(
      "aria-busy",
    )).toBe("true");
    expect(
      document.body.querySelector(
        '#system-panel-profiles:not([hidden]) .profiles-agenda > .ui-loading-indicator',
      ),
    ).toBeNull();
    expect(createSequentialCompositionPreset).toHaveBeenCalledWith({
      ...COMPACTION_SELECTION,
      displayName: "Research workstation",
      agentProviderId: SEQUENTIAL_AGENT_PROVIDER_ID,
      agentProviderPluginId: "ai.branespace.core.agentic_engine",
      modelProviderId: "ai.example.provider.model.default",
      modelProviderPluginId: "ai.example.provider.model",
      modelId: "gpt-5.6",
      memoryMode: "disabled",
      memoryPluginId: null,
      memoryRecallProviderId: null,
      memoryObserveProviderId: null,
      memoryScopeId: null,
      computerResourceReference: "00000000-0000-4000-8000-000000000002",
      imageGenerationProviderId: null,
      imageGenerationProviderPluginId: null,
      imageGenerationModelId: null,
      webSearchProviderId: null,
      webSearchProviderPluginId: null,
      webSearchModelId: null,
      signal: expect.any(AbortSignal),
    });
    refreshPending.resolve({
      defaultPresetId: created.presetId,
      presets: [created],
    });
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
    expect(document.body.textContent).toContain("Research workstation");
    expect(onRunProfilesChanged).toHaveBeenCalledTimes(1);
  });

  test("edits a current autonomous profile while preserving native-tool bindings", async () => {
    const preset = nativeToolSequentialCompositionPreset();
    const replaceSequentialCompositionPreset = vi.fn<
      OnboardingOperations["replaceSequentialCompositionPreset"]
    >().mockResolvedValue(preset);
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: preset.presetId,
        presets: [preset],
      }),
      listSequentialCompositionOptions: vi
        .fn()
        .mockResolvedValue(sequentialCompositionOptions()),
      replaceSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const row = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${preset.presetId}"]`,
    );

    expect(row.textContent).not.toContain("managed");
    clickButton(row, `Edit ${preset.displayName}`);
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    await waitFor(() => editor.textContent?.includes("This Mac"));
    finishProfileWizard(editor).click();

    await waitFor(() => replaceSequentialCompositionPreset.mock.calls.length === 1);
    expect(replaceSequentialCompositionPreset).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        computerResourceReference:
          "00000000-0000-4000-8000-000000000002",
        imageGenerationProviderId: preset.imageGenerationProviderId,
        imageGenerationProviderPluginId:
          preset.imageGenerationProviderPluginId,
        imageGenerationModelId: preset.imageGenerationModelId,
        webSearchProviderId: preset.webSearchProviderId,
        webSearchProviderPluginId: preset.webSearchProviderPluginId,
        webSearchModelId: preset.webSearchModelId,
      }),
    );
  });

  test("requires an explicit computer choice when repairing a stale v4 profile", async () => {
    const preset = legacyV4SequentialCompositionPreset();
    const current = nativeToolSequentialCompositionPreset();
    const replaceSequentialCompositionPreset = vi
      .fn<OnboardingOperations["replaceSequentialCompositionPreset"]>()
      .mockResolvedValue({ ...current, presetId: preset.presetId });
    const options = sequentialCompositionOptions();
    const alternateSelectionId = `sha256:${"c".repeat(64)}`;
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [preset],
      }),
      listSequentialCompositionOptions: vi.fn().mockResolvedValue({
        ...options,
        computerOptions: [
          ...options.computerOptions,
          {
            ...options.computerOptions[0]!,
            computerSelectionId: alternateSelectionId,
            resourceReference: "00000000-0000-4000-8000-000000000003",
            descriptor: {
              ...options.computerOptions[0]!.descriptor,
              display_label: "Other Mac",
            },
          },
        ],
      }),
      replaceSequentialCompositionPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const row = await waitForElement<HTMLElement>(
      host,
      `[data-profile-id="${preset.presetId}"]`,
    );
    expect(
      row.querySelector(`[aria-label="Edit ${preset.displayName}"]`),
    ).not.toBeNull();
    expect(
      row.querySelector(`[aria-label="Make default ${preset.displayName}"]`),
    ).toBeNull();
    clickButton(row, `Edit ${preset.displayName}`);
    const editor = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    const computer = await waitForElement<HTMLButtonElement>(
      editor,
      'button[aria-label="Computer resource"]',
    );
    expect(profileValue(computer)).toBe("");
    expect(finishProfileWizard(editor).disabled).toBe(true);

    chooseProfileOption(computer, alternateSelectionId);
    expect(finishProfileWizard(editor).disabled).toBe(false);
    finishProfileWizard(editor).click();

    await waitFor(() => replaceSequentialCompositionPreset.mock.calls.length === 1);
    expect(replaceSequentialCompositionPreset).toHaveBeenCalledWith(
      expect.objectContaining({
        presetId: preset.presetId,
        expectedRevision: preset.revision,
        computerResourceReference:
          "00000000-0000-4000-8000-000000000003",
        imageGenerationProviderId: preset.imageGenerationProviderId,
        webSearchProviderId: preset.webSearchProviderId,
      }),
    );
  });
});
