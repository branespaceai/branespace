import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { ManagedRuntimeReconciliationPendingError } from "../../../bridge/authority/stableShellAuthority";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { AgenticHostOperations, ModelOptionCatalog } from "../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import type { ManagedRuntimeReconciler, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
import type { PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import {
  DIGEST,
  PLUGIN_ID,
  buttonByLabel,
  clickButton,
  compositionPreset,
  deferred,
  embeddingPresetList,
  fetchMock,
  finishProfileWizard,
  jsonResponse,
  lifecycleOperations,
  onboardingOperations,
  profileCategorySelect,
  readProjection,
  renderSystem,
  selectProfileCategory,
  setInputValue,
  settingsList,
  settingsSnapshot,
  setupSystemSurfaceFixtures,
  waitFor,
  waitForElement,
  waitForRunProviderSelection,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test("shows profile catalog progress until all initial profile data settles", async () => {
    const runtimeGate = deferred<void>();
    fetchMock.mockImplementation(async (input) => {
      if (String(input).includes("/api/v1/plugins/runtime")) {
        await runtimeGate.promise;
      }
      return jsonResponse(readProjection(String(input)));
    });
    const compositionPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
    >();
    const sequentialPending = deferred<
      Awaited<
        ReturnType<OnboardingOperations["listSequentialCompositionPresets"]>
      >
    >();
    const embeddingPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listEmbeddingTargetPresets"]>>
    >();
    const operations = onboardingOperations({
      listCompositionPresets: vi.fn(() => compositionPending.promise),
      listSequentialCompositionPresets: vi.fn(
        () => sequentialPending.promise,
      ),
      listEmbeddingTargetPresets: vi.fn(() => embeddingPending.promise),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    clickButton(host, "Profiles");
    const profiles = host.querySelector<HTMLElement>(
      '#system-panel-profiles:not([hidden]) .profiles-agenda',
    );
    await waitFor(
      () =>
        profiles?.textContent?.includes("Loading profile catalogs from Core…"),
    );
    const indicator = profiles?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(profiles?.getAttribute("aria-busy")).toBe("true");
    expect(profileCategorySelect(host).options[0]?.textContent).toBe(
      "Run profiles · …",
    );
    expect(profiles?.textContent).not.toContain("No run profiles yet");

    compositionPending.resolve({ defaultPresetId: null, presets: [] });
    sequentialPending.resolve({ defaultPresetId: null, presets: [] });
    embeddingPending.resolve({ defaultPresetId: null, presets: [] });
    await Promise.resolve();
    expect(profiles?.getAttribute("aria-busy")).toBe("true");

    runtimeGate.resolve();
    await waitFor(() => profiles?.getAttribute("aria-busy") === "false");

    expect(profiles?.querySelector(".ui-loading-indicator")).toBeNull();
    expect(profileCategorySelect(host).options[0]?.textContent).toBe(
      "Run profiles · 0",
    );
    expect(profiles?.textContent).toContain("No run profiles yet");
  });

  test("shows accessible progress while discovering provider model options", async () => {
    const pendingCatalog = deferred<ModelOptionCatalog>();
    const listModelOptions = vi.fn(() => pendingCatalog.promise);
    const agenticHost: AgenticHostOperations = {
      sessionWorkspace: {} as AgenticHostOperations["sessionWorkspace"],
      bindAgenticView: () =>
        ({ listModelOptions }) as unknown as ReturnType<
          AgenticHostOperations["bindAgenticView"]
        >,
    };
    const operations = onboardingOperations({
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      agenticHost,
    );

    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitFor(() => !buttonByLabel(host, "Load available models").disabled);
    clickButton(host, "Load available models");

    await waitFor(() => listModelOptions.mock.calls.length === 1);
    const profiles = host.querySelector<HTMLElement>(
      '#system-panel-profiles:not([hidden]) .profiles-agenda',
    );
    const editor = profiles?.querySelector<HTMLFormElement>(
      ".profile-editor-form",
    );
    const indicator = editor?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe("Loading compatible choices…");
    expect(indicator?.getAttribute("aria-live")).toBe("polite");
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(editor?.getAttribute("aria-busy")).toBe("true");

    pendingCatalog.resolve({
      state: "ready",
      reason: null,
      requestedProviderId: "ai.branespace.provider.openai.default",
      providerId: "ai.branespace.provider.openai.default",
      providerPluginId: "ai.branespace.provider.openai",
      capabilityName: "model.infer",
      providerClass: "remote_service",
      dataEgressClass: "external",
      connectionTypeId: "openai-api-key",
      providerArtifactDigest: DIGEST,
      options: [{ modelId: "gpt-5.6", availability: "available" }],
    });
    await waitFor(() => editor?.getAttribute("aria-busy") === "false");

    expect(editor?.querySelector(".ui-loading-indicator")).toBeNull();
    expect(
      host.querySelector<HTMLSelectElement>(
        'select[aria-label="Inference model ID"]',
      )?.value,
    ).toBe("gpt-5.6");
  });

  test.each(["run", "embedding"] as const)("preserves the selected %s model when refreshing its catalog", async (kind) => {
    const read = vi.fn(async (providerId: string) => ({
      state: "ready", reason: null, requestedProviderId: providerId,
      providerId, providerPluginId: "ai.branespace.provider.openai",
      capabilityName: kind === "run" ? "model.infer" : "model.embed",
      providerClass: "remote_service", dataEgressClass: "external",
      connectionTypeId: "openai-api-key", providerArtifactDigest: DIGEST,
      options: [{ modelId: "catalog-first", availability: "available", dimensions: 1536, vectorSpaceDigest: DIGEST }],
    }));
    const agenticHost: AgenticHostOperations = {
      sessionWorkspace: {} as AgenticHostOperations["sessionWorkspace"],
      bindAgenticView: () => ({ listModelOptions: read, listEmbeddingModelOptions: read }) as unknown as ReturnType<AgenticHostOperations["bindAgenticView"]>,
    };
    const { host } = renderSystem(undefined, undefined, onboardingOperations({}), agenticHost);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    if (kind === "embedding") selectProfileCategory(host, "embedding");
    clickButton(host, kind === "run" ? "Create profile" : "Create embedding target");
    const label = kind === "run" ? "Inference model ID" : "Embedding model ID";
    setInputValue(await waitForElement<HTMLInputElement>(host, `input[aria-label="${label}"]`), "chosen-model");
    clickButton(host, kind === "run" ? "Load available models" : "Discover models");
    await waitFor(() => read.mock.calls.length === 1);
    const select = await waitForElement<HTMLSelectElement>(host, `select[aria-label="${label}"]`);
    expect(select.value).toBe("chosen-model");
    expect(select.selectedOptions[0]?.textContent).toContain("Not in the latest list");
    expect([...select.options].some((item) => item.value === "catalog-first")).toBe(true);
  });

  test("keeps profile creation progress inside the owning editor dialog", async () => {
    const created = compositionPreset();
    const refreshPending = deferred<
      Awaited<ReturnType<OnboardingOperations["listCompositionPresets"]>>
    >();
    const listCompositionPresets = vi
      .fn<OnboardingOperations["listCompositionPresets"]>()
      .mockResolvedValueOnce({ defaultPresetId: null, presets: [] })
      .mockImplementationOnce(() => refreshPending.promise);
    const createCompositionPreset = vi
      .fn<OnboardingOperations["createCompositionPreset"]>()
      .mockResolvedValue(created);
    const operations = onboardingOperations({
      listCompositionPresets,
      createCompositionPreset,
      setDefaultCompositionPreset: vi.fn().mockResolvedValue(undefined),
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
        defaultPresetId: null,
        presets: [],
      }),
    });
    const { host } = renderSystem(undefined, undefined, operations);

    await waitFor(() => listCompositionPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(host, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitForRunProviderSelection(host);
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Inference model ID"]',
      ),
      "gpt-5.6-terra",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        host,
        'input[aria-label="Profile name"]',
      ),
      "Visible progress",
    );
    const dialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    finishProfileWizard(dialog).click();

    await waitFor(() => listCompositionPresets.mock.calls.length === 2);
    const editor = dialog.querySelector<HTMLFormElement>(
      ".profile-editor-form",
    );
    const indicator = editor?.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe(
      "Saving profile…",
    );
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(editor?.getAttribute("aria-busy")).toBe("true");
    expect(
      host.querySelector(
        '#system-panel-profiles:not([hidden]) .profiles-agenda > .ui-loading-indicator',
      ),
    ).toBeNull();

    refreshPending.resolve({
      defaultPresetId: created.presetId,
      presets: [created],
    });
    await waitFor(() => host.querySelector('[role="dialog"]') === null);
    expect(createCompositionPreset).toHaveBeenCalledTimes(1);
  });

  test("fences a projection refresh already in flight when the managed hold begins", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const result = {
      operation: "install" as const,
      pluginId: PLUGIN_ID,
      version: "1.1.0",
      state: "installed",
      activated: null,
      alreadyApplied: false,
      manifestDigest: null,
      runtimeArtifactRevision: null,
      runtimeReconciliation: "managed_reconnect" as const,
      failureCode: null,
      failureDetail: null,
    };
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockResolvedValue(result);
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      await installPlugin(request.options);
      throw new ManagedRuntimeReconciliationPendingError("not ready");
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );
    await waitFor(() => host.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Open details");
    await Promise.resolve();

    const stalePlugins = readProjection("/api/v1/plugins", {
      updatePending: true,
    }) as { entries: Array<{ name: string }> };
    stalePlugins.entries[0]!.name = "Stale refresh result";
    const refreshGate = deferred<Response>();
    let delayedRefreshStarted = false;
    fetchMock.mockImplementation(async (input) => {
      const path = String(input);
      if (path === "/api/v1/plugins" && !delayedRefreshStarted) {
        delayedRefreshStarted = true;
        return refreshGate.promise;
      }
      return jsonResponse(readProjection(path, { updatePending: true }));
    });
    const replace = buttonByLabel(host, "Replace release");
    const invokeReplace = (
      replace as HTMLButtonElement & { $$click?: () => void }
    ).$$click;
    expect(invokeReplace).toBeTypeOf("function");
    buttonByLabel(host, "Refresh system settings").click();
    await waitFor(() => delayedRefreshStarted);
    invokeReplace?.();
    await waitFor(() => reconcile.mock.calls.length === 1);
    refreshGate.resolve(jsonResponse(stalePlugins));
    await waitFor(() => host.textContent?.includes("Retry runtime verification"));
    await Promise.resolve();
    expect(host.textContent).toContain("Example plugin");
    expect(host.textContent).not.toContain("Stale refresh result");
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("refreshes lifecycle identity after a coordinated definite conflict", async () => {
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi
      .fn<PluginLifecycleOperations["installPlugin"]>()
      .mockRejectedValue(
        new ApiClientError("Plugin lifecycle identity conflict.", "http", 409),
      );
    const reconcile = vi.fn<ManagedRuntimeReconciler>(async (request) => {
      if (request.kind !== "mutation") {
        throw new Error("unexpected verification retry");
      }
      return {
        result: await installPlugin(request.options),
        responseLost: false,
        resolution: "verified",
      };
    });
    const { host } = renderSystem(
      undefined,
      lifecycleOperations({ installPlugin }),
      undefined,
      undefined,
      undefined,
      undefined,
      reconcile,
    );

    await waitFor(() => host.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    clickButton(host, "Plugins");
    clickButton(host, "Actions and details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      host.textContent?.includes("newer plugin lifecycle identity"),
    );
    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(false);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();
  });

  test("replaces the complete settings document against the current revision", async () => {
    const listPluginSettings = vi.fn<
      PluginSettingsOperations["listPluginSettings"]
    >().mockResolvedValue(settingsList(settingsSnapshot("revision-1", "safe")));
    const replacePluginSettings = vi.fn<
      PluginSettingsOperations["replacePluginSettings"]
    >().mockResolvedValue(settingsSnapshot("revision-2", "fast"));
    const operations = { listPluginSettings, replacePluginSettings };
    const { host } = renderSystem(operations);

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    setInputValue(editor, '{"mode":"fast","nested":{"enabled":true}}');
    clickButton(host, "Save current revision");

    await waitFor(() => replacePluginSettings.mock.calls.length === 1);
    expect(replacePluginSettings).toHaveBeenCalledWith({
      pluginId: PLUGIN_ID,
      expectedRevision: "revision-1",
      settings: { mode: "fast", nested: { enabled: true } },
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => host.textContent?.includes("Settings saved"));
    expect(editor.value).toContain('"mode": "fast"');
    expect(host.textContent).toContain("revision-2");
  });

  test("refreshes a conflicting revision while preserving the draft and never auto-retries", async () => {
    const listPluginSettings = vi
      .fn<PluginSettingsOperations["listPluginSettings"]>()
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-1", "safe")))
      .mockResolvedValueOnce(settingsList(settingsSnapshot("revision-2", "remote")));
    const replacePluginSettings = vi
      .fn<PluginSettingsOperations["replacePluginSettings"]>()
      .mockRejectedValueOnce(
        new ApiClientError("Core returned a revision conflict.", "http", 409),
      );
    const { host } = renderSystem({ listPluginSettings, replacePluginSettings });

    await waitFor(() => listPluginSettings.mock.calls.length === 1);
    clickButton(host, "Settings");
    const editor = await waitForElement<HTMLTextAreaElement>(host, "textarea");
    await waitFor(() => editor.value.includes('"safe"'));
    const localDraft = '{"mode":"mine"}';
    setInputValue(editor, localDraft);
    clickButton(host, "Save current revision");

    await waitFor(() => listPluginSettings.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("newer settings revision"));
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
    expect(editor.value).toBe(localDraft);
    expect(host.textContent).toContain("revision-2");
    await Promise.resolve();
    expect(replacePluginSettings).toHaveBeenCalledTimes(1);
  });

  test("reconciles an ambiguous embedding-default write without replaying it", async () => {
    const onRunProfilesChanged = vi.fn();
    const listEmbeddingTargetPresets = vi
      .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
      .mockResolvedValue(embeddingPresetList());
    const setDefaultEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["setDefaultEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(
        new ApiClientError(
          "Embedding preset default outcome is unknown; refetch before another command.",
          "http",
          503,
        ),
      );
    const operations = onboardingOperations({
      listEmbeddingTargetPresets,
      setDefaultEmbeddingTargetPreset,
    });
    const { host } = renderSystem(
      undefined,
      undefined,
      operations,
      undefined,
      undefined,
      onRunProfilesChanged,
    );

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    selectProfileCategory(host, "embedding");
    await waitFor(() => host.textContent?.includes("Organization embeddings"));
    clickButton(host, "Set default");

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("outcome is unknown"));
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledWith({
      presetId: "embed_preset_00000000000000000000000000000001",
      expectedRevision: "rev_00000000000000000000000000000001",
      signal: expect.any(AbortSignal),
    });
    expect(onRunProfilesChanged).not.toHaveBeenCalled();
    await Promise.resolve();
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
  });

  test("keeps embedding mutation feedback in its owning dialog and clears stale feedback", async () => {
    const panelMessage = "The embedding default could not be changed.";
    const createMessage = "That embedding target name is already in use.";
    const editMessage = "That embedding target revision is no longer current.";
    const deleteMessage = "That embedding target cannot be deleted.";
    const refreshMessage =
      "Change saved, but profiles could not be refreshed. Refresh profiles to inspect the saved state.";
    const listEmbeddingTargetPresets = vi
      .fn<OnboardingOperations["listEmbeddingTargetPresets"]>()
      .mockResolvedValue(embeddingPresetList());
    const setDefaultEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["setDefaultEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(panelMessage, "http", 422));
    const createEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["createEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(createMessage, "http", 422));
    const replaceEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["replaceEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(editMessage, "http", 409));
    const deleteEmbeddingTargetPreset = vi
      .fn<OnboardingOperations["deleteEmbeddingTargetPreset"]>()
      .mockRejectedValueOnce(new ApiClientError(deleteMessage, "http", 422));
    const operations = onboardingOperations({
      listEmbeddingTargetPresets,
      setDefaultEmbeddingTargetPreset,
      createEmbeddingTargetPreset,
      replaceEmbeddingTargetPreset,
      deleteEmbeddingTargetPreset,
    });
    const { host } = renderSystem(undefined, undefined, operations);

    const alertsWithMessage = (message: string) =>
      Array.from(host.querySelectorAll<HTMLElement>('[role="alert"]')).filter(
        (candidate) => candidate.textContent === message,
      );

    async function expectOwnedDialogAlert(
      dialog: HTMLElement,
      message: string,
    ): Promise<void> {
      const alert = await waitForElement<HTMLElement>(dialog, '[role="alert"]');
      expect(alert.textContent).toBe(message);
      expect(alert.closest('[role="dialog"]')).toBe(dialog);
      expect(alertsWithMessage(message)).toEqual([alert]);
    }

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    clickButton(host, "Profiles");
    selectProfileCategory(host, "embedding");
    await waitFor(() => host.textContent?.includes("Organization embeddings"));
    await waitFor(() => !buttonByLabel(host, "Create embedding target").disabled);

    clickButton(host, "Set default");
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => alertsWithMessage(panelMessage).length === 1);
    const panelAlert = alertsWithMessage(panelMessage)[0];
    expect(panelAlert.textContent).toBe(panelMessage);
    expect(panelAlert.closest('[role="dialog"]')).toBeNull();

    clickButton(host, "Create embedding target");
    const createDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    await waitFor(() => !host.textContent?.includes(panelMessage));
    expect(createDialog.querySelector('[role="alert"]')).toBeNull();
    setInputValue(
      await waitForElement<HTMLInputElement>(
        createDialog,
        'input[aria-label="Embedding model ID"]',
      ),
      "org-embed-v2",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        createDialog,
        'input[aria-label="Embedding preset name"]',
      ),
      "Duplicate embeddings",
    );
    finishProfileWizard(createDialog).click();

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 3);
    await expectOwnedDialogAlert(createDialog, createMessage);
    clickButton(createDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        !host.textContent?.includes(createMessage),
    );

    await waitFor(
      () => !buttonByLabel(host, "Edit Organization embeddings").disabled,
    );
    clickButton(host, "Edit Organization embeddings");
    const editDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    expect(editDialog.querySelector('[role="alert"]')).toBeNull();
    finishProfileWizard(editDialog).click();

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 4);
    await expectOwnedDialogAlert(editDialog, editMessage);
    clickButton(editDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        !host.textContent?.includes(editMessage),
    );

    clickButton(host, "Delete Organization embeddings");
    const deleteDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    expect(deleteDialog.querySelector('[role="alert"]')).toBeNull();
    clickButton(deleteDialog, "Delete target");

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 5);
    await expectOwnedDialogAlert(deleteDialog, deleteMessage);
    clickButton(deleteDialog, "Cancel");
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        alertsWithMessage(deleteMessage).length === 0,
    );

    listEmbeddingTargetPresets.mockRejectedValueOnce(new Error("Fixture read unavailable"));
    createEmbeddingTargetPreset.mockResolvedValueOnce(
      embeddingPresetList().presets[0]!,
    );
    clickButton(host, "Create embedding target");
    const successfulCreateDialog = await waitForElement<HTMLElement>(
      host,
      '[role="dialog"]',
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        successfulCreateDialog,
        'input[aria-label="Embedding model ID"]',
      ),
      "org-embed-v2",
    );
    setInputValue(
      await waitForElement<HTMLInputElement>(
        successfulCreateDialog,
        'input[aria-label="Embedding preset name"]',
      ),
      "New embeddings",
    );
    finishProfileWizard(successfulCreateDialog).click();
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 6);
    await waitFor(
      () =>
        host.querySelector('[role="dialog"]') === null &&
        alertsWithMessage(refreshMessage).length === 1,
    );
    expect(
      alertsWithMessage(refreshMessage)[0]?.closest('[role="dialog"]'),
    ).toBeNull();
    expect(createEmbeddingTargetPreset).toHaveBeenCalledTimes(2);
    expect(setDefaultEmbeddingTargetPreset).toHaveBeenCalledTimes(2);
    expect(replaceEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
    expect(deleteEmbeddingTargetPreset).toHaveBeenCalledTimes(1);
  });
});
