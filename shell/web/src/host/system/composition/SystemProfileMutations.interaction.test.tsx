import { profileOptions, profileValue } from "../profiles/configuration/profileTestControls";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";
import { ManagedRuntimeReconciliationPendingError } from "../../../bridge/governance/authority/stableShellAuthority";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import type { AgenticHostOperations, ModelOptionCatalog } from "../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import type { ManagedRuntimeReconciler, PluginLifecycleOperations } from "../../../contracts/plugins/pluginLifecycle";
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
  readProjection,
  renderSystem,
  selectProfileCategory,
  setInputValue,
  setupSystemSurfaceFixtures,
  waitFor,
  waitForElement,
  waitForRunProviderSelection,
} from "./systemSurfaceFixtures";

describe("SystemSurface Core projection boundary", () => {
  setupSystemSurfaceFixtures();

  test("keeps the plugin dialog usable after Core refuses a change during agent activity", async () => {
    const message = "Plugins can only be installed, updated, enabled, disabled, or activated when there is no agentic activity. Please try again after all agents finish.";
    fetchMock.mockImplementation(async (input) =>
      jsonResponse(readProjection(String(input), { updatePending: true })),
    );
    const installPlugin = vi.fn<PluginLifecycleOperations["installPlugin"]>()
      .mockRejectedValue(new ApiClientError(message, "http", 422));
    const { host } = renderSystem(undefined, lifecycleOperations({ installPlugin }));
    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Open details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");
    await waitFor(() => document.body.textContent?.includes(message));
    const alert = [...document.querySelectorAll('[role="alert"]')]
      .find((node) => node.textContent?.includes(message));
    expect(alert?.closest('[role="dialog"]')).toBeTruthy();
    expect(buttonByLabel(document.body, "Replace release").disabled).toBe(false);
    expect(document.body.textContent).not.toContain("newer plugin lifecycle identity");
    expect(document.body.textContent).not.toContain("unconfirmed outcome");
    await Promise.resolve();
    expect(installPlugin).toHaveBeenCalledOnce();
    clickButton(document, "Replace release");
    await waitFor(() => installPlugin.mock.calls.length === 2);
  });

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
    const profiles = document.querySelector<HTMLElement>(
      '#system-panel-profiles:not([hidden]) .profiles-agenda',
    );
    expect(buttonByLabel(host, "Refresh profiles").getAttribute("aria-busy")).toBe("true");
    expect(buttonByLabel(host, "Refresh profiles").querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(profiles?.getAttribute("aria-busy")).toBe("true");
    expect(host.querySelector(".profile-inventory__count")?.textContent).toBe(
      "Run profiles: 0",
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
    expect(host.querySelector(".profile-inventory__count")?.textContent).toBe(
      "Run profiles: 0",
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
    await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
    clickButton(host, "Create profile");
    await waitFor(() => !buttonByLabel(document.body, "Fetch models").disabled);
    clickButton(host, "Fetch models");

    await waitFor(() => listModelOptions.mock.calls.length === 1);
    const editor = document.querySelector<HTMLFormElement>(".profile-editor-form");
    const fetchButton = buttonByLabel(host, "Fetch models");
    expect(fetchButton.getAttribute("aria-busy")).toBe("true");
    expect(fetchButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(editor?.querySelector(".ui-loading-indicator")).toBeNull();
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
      document.body.querySelector<HTMLInputElement>(
        'input[aria-label="Inference model ID"]',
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
    await waitFor(() => !buttonByLabel(document.body, "Create profile").disabled);
    if (kind === "embedding") selectProfileCategory(host, "embedding");
    clickButton(host, kind === "run" ? "Create profile" : "Create embedding target");
    const label = kind === "run" ? "Inference model ID" : "Embedding model ID";
    setInputValue(await waitForElement<HTMLInputElement>(host, `input[aria-label="${label}"]`), "chosen-model");
    clickButton(host, kind === "run" ? "Fetch models" : "Fetch models");
    await waitFor(() => read.mock.calls.length === 1);
    const control = await waitForElement<HTMLInputElement>(host, `input[aria-label="${label}"]`);
    expect(profileValue(control)).toBe("chosen-model");
    const options = profileOptions(control);
    expect(options.some(item => item.dataset.value === "chosen-model")).toBe(true);
    expect(options.some(item => item.dataset.value === "catalog-first")).toBe(true);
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
    const finish = buttonByLabel(editor!, "Finish");
    expect(finish.getAttribute("aria-busy")).toBe("true");
    expect(finish.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(editor?.querySelector(".ui-loading-indicator")).toBeNull();
    expect(editor?.getAttribute("aria-busy")).toBe("true");
    expect(
      document.body.querySelector(
        '#system-panel-profiles:not([hidden]) .profiles-agenda > .ui-loading-indicator',
      ),
    ).toBeNull();

    refreshPending.resolve({
      defaultPresetId: created.presetId,
      presets: [created],
    });
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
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
    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    clickButton(host, "Plugins");
    clickButton(host, "Open details for Example plugin");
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
    const replace = buttonByLabel(document.body, "Replace release");
    const invokeReplace = (
      replace as HTMLButtonElement & { $$click?: () => void }
    ).$$click;
    expect(invokeReplace).toBeTypeOf("function");
    buttonByLabel(document.body, "Refresh system settings").click();
    await waitFor(() => delayedRefreshStarted);
    invokeReplace?.();
    await waitFor(() => reconcile.mock.calls.length === 1);
    refreshGate.resolve(jsonResponse(stalePlugins));
    await waitFor(() => document.body.textContent?.includes("Retry runtime verification"));
    await Promise.resolve();
    expect(document.body.textContent).toContain("Example plugin");
    expect(document.body.textContent).not.toContain("Stale refresh result");
    expect(buttonByLabel(document.body, "Refresh system settings").disabled).toBe(true);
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

    await waitFor(() => document.body.textContent?.includes("Example plugin"));
    const initialFetchCount = fetchMock.mock.calls.length;
    clickButton(host, "Plugins");
    clickButton(host, "Open details for Example plugin");
    await Promise.resolve();
    clickButton(document, "Replace release");

    await waitFor(() =>
      document.body.textContent?.includes("newer plugin lifecycle identity"),
    );
    await waitFor(() => fetchMock.mock.calls.length === initialFetchCount + 5);
    expect(buttonByLabel(document.body, "Refresh system settings").disabled).toBe(false);
    expect(reconcile).toHaveBeenCalledOnce();
    expect(installPlugin).toHaveBeenCalledOnce();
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

    clickButton(host, "Profiles");
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    selectProfileCategory(host, "embedding");
    await waitFor(() => document.body.textContent?.includes("Organization embeddings"));
    clickButton(host, "Make default Organization embeddings");

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => document.body.textContent?.includes("outcome is unknown"));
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
      Array.from(document.body.querySelectorAll<HTMLElement>('[role="alert"]')).filter(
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

    clickButton(host, "Profiles");
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 1);
    selectProfileCategory(host, "embedding");
    await waitFor(() => document.body.textContent?.includes("Organization embeddings"));
    await waitFor(() => !buttonByLabel(document.body, "Create embedding target").disabled);

    clickButton(host, "Make default Organization embeddings");
    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 2);
    await waitFor(() => alertsWithMessage(panelMessage).length === 1);
    const panelAlert = alertsWithMessage(panelMessage)[0];
    expect(panelAlert.textContent).toBe(panelMessage);
    expect(panelAlert.closest('[role="dialog"]')).toBeNull();

    clickButton(host, "Create embedding target");
    const createDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    await waitFor(() => !document.body.textContent?.includes(panelMessage));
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
    clickButton(document.body, "Close setup");
    await waitFor(
      () =>
        document.body.querySelector('[role="dialog"]') === null &&
        !document.body.textContent?.includes(createMessage),
    );

    await waitFor(
      () => !buttonByLabel(document.body, "Edit Organization embeddings").disabled,
    );
    clickButton(host, "Edit Organization embeddings");
    const editDialog = await waitForElement<HTMLElement>(host, '[role="dialog"]');
    expect(editDialog.querySelector('[role="alert"]')).toBeNull();
    finishProfileWizard(editDialog).click();

    await waitFor(() => listEmbeddingTargetPresets.mock.calls.length === 4);
    await expectOwnedDialogAlert(editDialog, editMessage);
    clickButton(editDialog, "Cancel");
    clickButton(document.body, "Close setup");
    await waitFor(
      () =>
        document.body.querySelector('[role="dialog"]') === null &&
        !document.body.textContent?.includes(editMessage),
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
        document.body.querySelector('[role="dialog"]') === null &&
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
        document.body.querySelector('[role="dialog"]') === null &&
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
