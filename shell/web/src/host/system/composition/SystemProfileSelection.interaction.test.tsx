import { describe, expect, test, vi } from "vitest";
import { chooseProfileOption, profileControl, profileOptions, profileValue } from "../profiles/configuration/profileTestControls";
import type { AgenticHostOperations } from "../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import {
  buttonByLabel, clickButton, fetchMock, jsonResponse, onboardingOperations,
  readProjection, renderSystem, sequentialCompositionOptions, finishProfileWizard,
  sequentialCompositionPreset, setupSystemSurfaceFixtures, waitFor,
  SEQUENTIAL_AGENT_PROVIDER_ID,
} from "./systemSurfaceFixtures";

describe("saved Agent model selection", () => {
  setupSystemSurfaceFixtures();

  test("creating a profile preserves an explicitly selected provider when compatible choices change", async () => {
    const otherProvider = "ai.fixture.local.inference";
    const base = sequentialCompositionOptions();
    const listOptions = vi.fn().mockResolvedValue(base);
    fetchMock.mockImplementation(async input => {
      const projection = readProjection(String(input));
      if (projection && typeof projection === "object" && "active_providers" in projection && Array.isArray(projection.active_providers)) {
        projection.active_providers = [...projection.active_providers, {
          provider_id: otherProvider, provider_plugin_id: "ai.fixture.local",
          capability_name: "model.infer", risk_class: "high", handler_registered: true,
        }];
      }
      return jsonResponse(projection);
    });
    const operations = onboardingOperations({ listSequentialCompositionOptions: listOptions });
    const { host } = renderSystem(undefined, undefined, operations);
    clickButton(host, "Profiles");
    await waitFor(() => !buttonByLabel(document, "Create profile").disabled);
    clickButton(host, "Create profile");
    document.querySelector<HTMLInputElement>('input[aria-label="Agent"]')!.click();
    chooseProfileOption(profileControl(document, "Agent provider"), SEQUENTIAL_AGENT_PROVIDER_ID);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    clickButton(document, "Next");
    const provider = profileControl(document, "Inference provider");
    chooseProfileOption(provider, otherProvider);
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 2 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(provider)).toBe(otherProvider);
    expect(profileValue(profileControl(document, "Autonomous inference model"))).toBe("");
    listOptions.mockResolvedValue({ ...base, modelOptions: [...base.modelOptions, {
      modelProviderId: otherProvider, modelId: "local-selected-model",
      modelProviderClass: "local_service", modelDataEgressClass: "local",
    }] });
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 3 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(provider)).toBe(otherProvider);
    expect(profileValue(profileControl(document, "Autonomous inference model"))).toBe("local-selected-model");
  });

  test("opening and refreshing an existing profile never substitutes a missing model", async () => {
    const preset = sequentialCompositionPreset();
    const options = sequentialCompositionOptions();
    const listOptions = vi.fn().mockResolvedValue({
      ...options,
      modelOptions: [{
        modelProviderId: "ai.branespace.provider.ollama.local",
        modelId: "catalog-first", modelProviderClass: "local_service",
        modelDataEgressClass: "local",
      }],
    });
    fetchMock.mockImplementation(async input => jsonResponse(readProjection(String(input))));
    const replacePreset = vi.fn();
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
      listSequentialCompositionOptions: listOptions,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
      replaceSequentialCompositionPreset: replacePreset,
    });
    const { host } = renderSystem(undefined, undefined, operations);
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    clickButton(host, `Edit ${preset.displayName}`);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    expect(listOptions).toHaveBeenLastCalledWith(expect.objectContaining({ exactModel: {
      modelProviderId: preset.modelProviderId, modelId: preset.modelId,
    } }));
    clickButton(document, "Next");
    const control = document.querySelector<HTMLInputElement>('input[aria-label="Autonomous inference model"]')!;
    expect(profileValue(control)).toContain(preset.modelId);
    expect(profileValue(control)).not.toContain("catalog-first");
    clickButton(document, "Next");
    expect(document.body.textContent).toContain("The selected inference model is not in the current compatible choices");
    expect(document.body.textContent).toContain("Agent & model");
    expect(replacePreset).not.toHaveBeenCalled();

    listOptions.mockResolvedValue(options);
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 2 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(control)).toContain(preset.modelId);
    clickButton(document, "Next");
    expect(document.querySelector('.profile-wizard__heading')?.textContent ?? document.body.textContent).toContain("Memory");
    expect(replacePreset).not.toHaveBeenCalled();
  });

  test("fetches account models, validates an explicit custom target, and retains it when discovery fails", async () => {
    const preset = { ...sequentialCompositionPreset(), modelId: "saved-account-model" };
    const base = sequentialCompositionOptions();
    const listOptions = vi.fn<OnboardingOperations["listSequentialCompositionOptions"]>()
      .mockImplementation(async input => ({ ...base, modelOptions: [{ ...base.modelOptions[0]!, modelId: input.exactModel?.modelId ?? "suggested-model" }] }));
    const identity = { state: "ready", requestedProviderId: preset.modelProviderId, providerId: preset.modelProviderId,
      providerPluginId: "fixture.model.plugin", capabilityName: "model.infer", providerClass: "cloud_api" };
    const listModelOptions = vi.fn().mockResolvedValue({ ...identity, options: [{ modelId: "suggested-model", availability: "available" }] });
    const listProviderAccountModels = vi.fn().mockResolvedValue({ ...identity, models: [
      { modelId: "account-new-model", classification: "adapter_supported" },
      { modelId: "unknown-account-model", classification: "account_available" },
    ] });
    const agenticHost = { bindAgenticView: () => ({ listModelOptions, listProviderAccountModels }) } as unknown as AgenticHostOperations;
    fetchMock.mockImplementation(async input => jsonResponse(readProjection(String(input))));
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
      listSequentialCompositionOptions: listOptions,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const { host } = renderSystem(undefined, undefined, operations, agenticHost);
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    clickButton(host, `Edit ${preset.displayName}`);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    expect(listProviderAccountModels).not.toHaveBeenCalled();
    clickButton(document, "Next");
    const control = document.querySelector<HTMLInputElement>('input[aria-label="Autonomous inference model"]')!;
    expect(profileValue(control)).toBe("saved-account-model");
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 2 && !buttonByLabel(document, "Next").disabled);
    expect(listProviderAccountModels).toHaveBeenCalledWith(preset.modelProviderId, { signal: expect.any(AbortSignal) });
    expect(profileOptions(control).map(item => item.dataset.value)).toContain("account-new-model");
    expect(profileOptions(control).find(item => item.dataset.value === "account-new-model")?.textContent).toContain("Adapter-supported · account availability unconfirmed");
    expect(profileOptions(control).find(item => item.dataset.value === "unknown-account-model")?.textContent).toContain("Account model · compatibility unconfirmed");
    control.value = "account-new-model";
    control.dispatchEvent(new Event("input", { bubbles: true }));
    control.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 3 && !buttonByLabel(document, "Next").disabled);
    expect(listOptions).toHaveBeenLastCalledWith(expect.objectContaining({ exactModel: {
      modelProviderId: preset.modelProviderId, modelId: "account-new-model",
    } }));

    control.value = "custom-provider-model";
    control.dispatchEvent(new Event("input", { bubbles: true }));
    listProviderAccountModels.mockRejectedValue(new Error("fixture account unavailable"));
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 4 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(control)).toBe("custom-provider-model");
    expect(document.body.textContent).toContain("Account models could not be fetched");
    expect(listOptions).toHaveBeenLastCalledWith(expect.objectContaining({ exactModel: {
      modelProviderId: preset.modelProviderId, modelId: "custom-provider-model",
    } }));
    clickButton(document, "Next");
    expect(document.querySelector('.profile-wizard__intro h3')?.textContent).toContain("Memory");
  });

  test.each(["supported", "unverified"] as const)("saves %s image tools through the existing profile mutation only after explicit compatibility consent", async compatibility => {
    const preset = sequentialCompositionPreset();
    const replacement = vi.fn().mockResolvedValue(preset);
    const listNativeToolOptions = vi.fn().mockResolvedValue({ options: [
      { capabilityName: "image.generate", providerId: "fixture.image", providerPluginId: "fixture.provider", modelId: "fixture-image-target", compatibility, checkScopeDigest: `sha256:${"a".repeat(64)}` },
    ], catalogDigest: `sha256:${"c".repeat(64)}`, nextCursor: null });
    const checkNativeToolCompatibility = vi.fn<NonNullable<OnboardingOperations["checkNativeToolCompatibility"]>>()
      .mockImplementation(async input => ({ operationId: input.operationId, state: "supported" }));
    fetchMock.mockImplementation(async input => jsonResponse(readProjection(String(input))));
    const operations = { ...onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
      listSequentialCompositionOptions: vi.fn().mockResolvedValue(sequentialCompositionOptions()),
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
      replaceSequentialCompositionPreset: replacement,
    }), listNativeToolOptions, checkNativeToolCompatibility };
    const { host } = renderSystem(undefined, undefined, operations);
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    clickButton(host, `Edit ${preset.displayName}`);
    await waitFor(() => !buttonByLabel(document, "Next").disabled);
    const editor = document.querySelector<HTMLElement>('[role="dialog"]')!;
    for (let index = 0; index < 4; index++) clickButton(editor, "Next");
    clickButton(editor, "Fetch image and Web tools");
    await waitFor(() => !buttonByLabel(editor, "Fetch image and Web tools").disabled);
    expect(profileValue(profileControl(editor, "Image generation"))).toBe("");
    chooseProfileOption(profileControl(editor, "Image generation"), JSON.stringify(["fixture.image", "fixture.provider", "fixture-image-target"]));
    if (compatibility === "unverified") {
      expect(replacement).not.toHaveBeenCalled();
      expect(checkNativeToolCompatibility).not.toHaveBeenCalled();
      expect(buttonByLabel(editor, "Go to profile step").disabled).toBe(true);
      clickButton(editor, "Check compatibility");
      await waitFor(() => !buttonByLabel(editor, "Go to profile step").disabled);
      expect(checkNativeToolCompatibility).toHaveBeenCalledOnce();
    }
    finishProfileWizard(editor).click();
    await waitFor(() => replacement.mock.calls.length === 1);
    expect(replacement).toHaveBeenCalledWith(expect.objectContaining({
      modelProviderId: preset.modelProviderId, modelId: preset.modelId,
      imageGenerationProviderId: "fixture.image", imageGenerationProviderPluginId: "fixture.provider", imageGenerationModelId: "fixture-image-target",
      webSearchProviderId: null, webSearchProviderPluginId: null, webSearchModelId: null,
    }));
  });
});
