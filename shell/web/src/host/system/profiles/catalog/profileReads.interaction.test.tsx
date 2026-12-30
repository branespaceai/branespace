import { afterEach, describe, expect, test, vi } from "vitest";
import { createRoot, createSignal } from "solid-js";
import { createSystemProfilesController } from "./systemProfilesController";
import type { AgenticHostOperations } from "../../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import { ApiClientError } from "../../../../bridge/transport/apiClient";
import { profileOptions, profileValue } from "../configuration/profileTestControls";
import { createFunctionToolProfilesController } from "../functionTools/functionToolProfilesController";
import { createRoutingProfilesController } from "../routing/routingProfilesController";
import type { FunctionToolProfileOperations } from "../../../../contracts/functionTools/functionTools";
import type { RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import {
  activeDisposers, buttonByLabel, clickButton, fetchMock, jsonResponse, onboardingOperations,
  readProjection, renderSystem, sequentialCompositionOptions,
  sequentialCompositionPreset, setupSystemSurfaceFixtures, waitFor,
} from "../../composition/systemSurfaceFixtures";

function delayed<T>(value: T, milliseconds: number, signal?: AbortSignal): Promise<T> {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(signal?.reason); };
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve(value);
    }, milliseconds);
    signal?.addEventListener("abort", abort, { once: true });
    if (signal?.aborted) abort();
  });
}

describe("Settings profile read deadlines", () => {
  setupSystemSurfaceFixtures();
  afterEach(() => vi.useRealTimers());

  test("reconnecting to saved profiles keeps the user's model override", async () => {
    const preset = sequentialCompositionPreset();
    const ops = onboardingOperations({
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
    });
    const [operations, reconnect] = createSignal<OnboardingOperations | undefined>(ops);
    const c = createRoot(dispose => {
      activeDisposers.push(dispose);
      return createSystemProfilesController({
        profiles: undefined, loading: false, error: undefined, agenticHost: undefined,
        get operations() { return operations(); },
      });
    });
    await waitFor(() => c.modelId() === preset.modelId);
    c.setModelId("manual-override");
    reconnect(undefined);
    expect(c.sequentialPresets()).toBeUndefined();
    reconnect(ops);
    await waitFor(() => c.sequentialPresets() !== undefined);
    expect(c.modelId()).toBe("manual-override");
  });

  test("new Agent refreshes suggestions within one local provider until the model is chosen or reviewed", async () => {
    const local = "fixture.local";
    const base = sequentialCompositionOptions();
    const other = { ...base.modelOptions[0]!, modelAdvice: { parameterCount: 70e9, memoryFit: "loaded" as const } };
    const option = (modelId: string, parameterCount: number) => ({
      modelProviderId: local, modelProviderClass: "local_runtime", modelDataEgressClass: "local_process", modelId,
      modelAdvice: { parameterCount, memoryFit: "estimated" as const },
    });
    const first = option("unknown:70b", 5e9), second = option("unlabelled", 7e9);
    const list = vi.fn<OnboardingOperations["listSequentialCompositionOptions"]>();
    const discover = (...rows: ReturnType<typeof option>[]) => list.mockResolvedValue({
      ...base, modelOptions: [other, { ...first, modelProviderId: "another-local", modelAdvice: other.modelAdvice }, ...rows],
    });
    const ops = onboardingOperations({ listSequentialCompositionOptions: list });
    const [operations, reconnect] = createSignal<OnboardingOperations | undefined>(ops);
    const c = createRoot(dispose => {
      activeDisposers.push(dispose);
      return createSystemProfilesController({
        profiles: undefined, loading: false, error: undefined, agenticHost: undefined,
        get operations() { return operations(); },
      });
    });
    c.setAgentProviderId(base.agentProviderId);
    c.setModelProviderId(local);
    discover(option("unknown:70b", 1e9));
    await c.discoverSequentialOptions(false);
    expect(c.modelProviderId()).toBe(local);
    expect(c.modelId()).toBe("");
    discover(first);
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(first.modelId);
    // The same operations object can return after a disconnect, before an old reply arrives.
    const stale = c.discoverSequentialOptions(false);
    reconnect(undefined);
    reconnect(ops);
    await stale;
    expect(list.mock.lastCall?.[0].signal?.aborted).toBe(true);
    expect(c.modelId()).toBe("");
    expect(c.agentModelHint()).toBe("");
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(first.modelId);
    list.mockRejectedValueOnce(new Error("Discovery unavailable"));
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe("");
    discover(first, second);
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(second.modelId);
    c.setModelId(`  ${second.modelId}  `);
    await c.discoverSequentialOptions(false);
    expect(list.mock.lastCall?.[0].exactModel).toEqual({ modelProviderId: local, modelId: second.modelId });
    expect(c.modelId()).toBe(second.modelId);
    expect(c.agentModelHint()).toContain("estimated");
    list.mockRejectedValueOnce(new Error("Discovery unavailable"));
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(second.modelId);
    discover(first);
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(second.modelId);
    expect(c.agentModelHint()).toBe("");
    c.resetAgentModel();
    await c.discoverSequentialOptions(false);
    c.keepAgentModel();
    discover(second);
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(first.modelId);
    c.setModelProviderId("");
    c.resetAgentModel();
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe("");
    c.setModelProviderId(other.modelProviderId);
    await c.discoverSequentialOptions(false);
    expect(c.modelId()).toBe(other.modelId);
    expect(c.agentModelHint()).toBe("");
    list.mockResolvedValue(base);
    await c.discoverSequentialOptions(false);
    expect(list.mock.lastCall?.[0].exactModel).toEqual({ modelProviderId: other.modelProviderId, modelId: other.modelId });
  });

  async function editor(accountDelay = 10_000, validationDelay = 12_000) {
    const preset = { ...sequentialCompositionPreset(), modelId: "saved-model" };
    const base = sequentialCompositionOptions();
    const options = { ...base, modelOptions: [{ ...base.modelOptions[0]!, modelId: preset.modelId }] };
    const listOptions = vi.fn<OnboardingOperations["listSequentialCompositionOptions"]>()
      .mockResolvedValueOnce(options)
      .mockImplementation(input => delayed(options, validationDelay, input.signal));
    const identity = { state: "ready", requestedProviderId: preset.modelProviderId, providerId: preset.modelProviderId,
      providerPluginId: "fixture.model.plugin", capabilityName: "model.infer", providerClass: "cloud_api" };
    const listModelOptions = vi.fn().mockResolvedValue({ ...identity, options: [] });
    const listProviderAccountModels = vi.fn((_providerId, input) => delayed({ ...identity,
      models: [{ modelId: "account-model", classification: "adapter_supported" }],
    }, accountDelay, input.signal));
    const agenticHost = { bindAgenticView: () => ({ listModelOptions, listProviderAccountModels }) } as unknown as AgenticHostOperations;
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
      listSequentialCompositionOptions: listOptions,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    });
    const result = renderSystem(undefined, undefined, operations, agenticHost);
    clickButton(result.host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    clickButton(result.host, `Edit ${preset.displayName}`);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    clickButton(document, "Next");
    return { ...result, preset, operations, listOptions, listProviderAccountModels,
      model: document.querySelector<HTMLInputElement>('input[aria-label="Autonomous inference model"]')! };
  }

  test("Fetch models waits for account discovery and compatibility without losing the saved selection", async () => {
    const context = await editor();
    vi.useFakeTimers();
    clickButton(document, "Fetch models");
    await vi.advanceTimersByTimeAsync(9_000);
    expect(buttonByLabel(document, "Fetch models").disabled).toBe(true);
    expect(document.body.textContent).not.toContain("cancelled");
    await vi.advanceTimersByTimeAsync(14_000);
    expect(buttonByLabel(document, "Fetch models").disabled).toBe(false);
    expect(profileOptions(context.model).map(item => item.dataset.value)).toContain("account-model");
    expect(profileValue(context.model)).toBe("saved-model");
    expect(context.listProviderAccountModels).toHaveBeenCalledOnce();
    expect(context.listOptions).toHaveBeenCalledTimes(2);
    clickButton(document, "Next");
    expect(document.querySelector('.profile-wizard__intro h3')?.textContent).toBe("Memory");
    expect(context.operations.replaceSequentialCompositionPreset).not.toHaveBeenCalled();
  });

  test("a Settings refresh can finish after eight seconds and keeps saved profiles visible", async () => {
    const preset = sequentialCompositionPreset();
    const catalog = { defaultPresetId: preset.presetId, presets: [preset] };
    const list = vi.fn<OnboardingOperations["listSequentialCompositionPresets"]>().mockResolvedValue(catalog);
    const { host } = renderSystem(undefined, undefined, onboardingOperations({ listSequentialCompositionPresets: list,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    }));
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    vi.useFakeTimers();
    list.mockImplementation(input => delayed(catalog, 10_000, input?.signal));
    fetchMock.mockImplementation((input, options) => delayed(jsonResponse(readProjection(String(input))), 10_000, options?.signal ?? undefined));
    clickButton(host, "Refresh system settings");
    await vi.advanceTimersByTimeAsync(9_000);
    expect(document.body.textContent).toContain(preset.displayName);
    expect(document.body.textContent).not.toContain("cancelled");
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(true);
    await vi.advanceTimersByTimeAsync(1_001);
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(false);
    expect(document.body.textContent).not.toContain("cancelled");
    expect(document.body.textContent).not.toContain("unavailable or invalid");
  });

  test("expired model discovery reports a timeout, preserves the draft and does not retry", async () => {
    const context = await editor(90_000);
    vi.useFakeTimers();
    clickButton(document, "Fetch models");
    await vi.advanceTimersByTimeAsync(60_001);
    expect(buttonByLabel(document, "Fetch models").disabled).toBe(false);
    expect(document.body.textContent).toContain("timed out. Try again.");
    expect(document.body.textContent).not.toContain("cancelled");
    expect(profileValue(context.model)).toBe("saved-model");
    expect(context.listOptions).toHaveBeenCalledOnce();
    expect(context.listProviderAccountModels).toHaveBeenCalledOnce();
    expect(context.operations.replaceSequentialCompositionPreset).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(context.listProviderAccountModels).toHaveBeenCalledOnce();
  });

  test.each([
    ["providers", "couldn’t load the installed providers"],
    ["profiles", "couldn’t load the saved profiles"],
  ])("a 503 refreshing %s identifies the failed read and keeps the saved row", async (source, message) => {
    const preset = sequentialCompositionPreset();
    const list = vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] });
    const { host } = renderSystem(undefined, undefined, onboardingOperations({
      listSequentialCompositionPresets: list,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    }));
    clickButton(host, "Profiles");
    await waitFor(() => host.textContent?.includes(preset.displayName));
    if (source === "providers") {
      fetchMock.mockImplementation(async input => String(input).endsWith("/api/v1/plugins/runtime")
        ? new Response(null, { status: 503 })
        : jsonResponse(readProjection(String(input))));
    } else {
      list.mockRejectedValueOnce(new ApiClientError("The local branespace node returned HTTP 503.", "http", 503));
    }
    await waitFor(() => !buttonByLabel(host, "Refresh profiles").disabled);
    clickButton(host, "Refresh profiles");
    await waitFor(() => host.textContent?.includes(message));
    expect(host.textContent).toContain(preset.displayName);
  });

  test("expired Settings reads report a timeout and keep the saved rows", async () => {
    const preset = sequentialCompositionPreset();
    const catalog = { defaultPresetId: preset.presetId, presets: [preset] };
    const list = vi.fn<OnboardingOperations["listSequentialCompositionPresets"]>().mockResolvedValue(catalog);
    const { host } = renderSystem(undefined, undefined, onboardingOperations({ listSequentialCompositionPresets: list,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
    }));
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    vi.useFakeTimers();
    list.mockImplementation(input => delayed(catalog, 90_000, input?.signal));
    fetchMock.mockImplementation((input, options) => delayed(jsonResponse(readProjection(String(input))), 90_000, options?.signal ?? undefined));
    clickButton(host, "Refresh system settings");
    await vi.advanceTimersByTimeAsync(20_001);
    expect(buttonByLabel(host, "Refresh system settings").disabled).toBe(false);
    expect(document.body.textContent).toContain("timed out. Try again.");
    expect(document.body.textContent).not.toContain("cancelled");
    expect(document.body.textContent).toContain(preset.displayName);
  });

  test("closing the Settings owner cancels discovery without applying late results", async () => {
    const context = await editor();
    vi.useFakeTimers();
    clickButton(document, "Fetch models");
    await vi.advanceTimersByTimeAsync(1);
    const signal = context.listProviderAccountModels.mock.calls[0]![1].signal as AbortSignal;
    context.dispose();
    expect(signal.aborted).toBe(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(document.body.textContent).not.toContain("cancelled");
    expect(document.body.textContent).not.toContain("timed out");
    expect(context.listOptions).toHaveBeenCalledOnce();
    expect(context.listProviderAccountModels).toHaveBeenCalledOnce();
  });

  test.each(["tools", "routing"])("%s profiles use the same catalog budget", async family => {
    vi.useFakeTimers();
    const list = vi.fn((input: { signal?: AbortSignal }) => delayed({
      presets: [], profiles: [], nextAfterPresetId: null, nextAfterProfileId: null,
    }, 10_000, input.signal));
    const controller = createRoot(dispose => {
      activeDisposers.push(dispose);
      return family === "tools"
        ? createFunctionToolProfilesController({ operations: { listFunctionToolProfiles: list } as unknown as FunctionToolProfileOperations })
        : createRoutingProfilesController({ operations: { listProfiles: list } as unknown as RoutingProfileOperations });
    });
    await vi.advanceTimersByTimeAsync(9_000);
    expect(controller.loading()).toBe(true);
    expect(controller.error()).toBeUndefined();
    await vi.advanceTimersByTimeAsync(1_001);
    expect(controller.loading()).toBe(false);
    expect(controller.error()).toBeUndefined();
    expect(controller.presets()).toEqual([]);
    expect(list).toHaveBeenCalledOnce();
  });
});
