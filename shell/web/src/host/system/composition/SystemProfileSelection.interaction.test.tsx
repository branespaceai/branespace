import { describe, expect, test, vi } from "vitest";
import { profileValue } from "../profiles/configuration/profileTestControls";
import {
  buttonByLabel, clickButton, fetchMock, jsonResponse, onboardingOperations,
  readProjection, renderSystem, sequentialCompositionOptions,
  sequentialCompositionPreset, setupSystemSurfaceFixtures, waitFor,
} from "./systemSurfaceFixtures";

describe("saved Agent model selection", () => {
  setupSystemSurfaceFixtures();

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
});
