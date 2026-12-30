import { render } from "solid-js/web";
import { GRANT_PROFILE } from "../../../../test-support/functionToolGrants";
import { CHOICES, OPTIONS, TOOL_OPTIONS } from "../../../../test-support/functionTools";
import type { ConnectionOperations } from "../../../contracts/connections/connections";
import type { RemoteToolOperations } from "../../../contracts/connections/remoteTools";
import type { FunctionToolGrantOperations } from "../../../contracts/functionTools/functionToolGrants";
import { OPTIONAL_CONTEXT_FUNCTION_TOOLS, TEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS, type FunctionToolProfileOperations } from "../../../contracts/functionTools/functionTools";
import { SystemSurface } from "./SystemSurface";
import { describe, expect, test, vi } from "vitest";
import { nativeModelRow, openNativeModels, chooseProfileOption, profileControl, profileOptions, profileStep, profileValue } from "../profiles/configuration/profileTestControls";
import type { AgenticHostOperations } from "../../../contracts/agents/agentic";
import type { OnboardingOperations } from "../../../contracts/onboarding/onboarding";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import {
  activeDisposers, buttonByLabel, clickButton, fetchMock, jsonResponse, onboardingOperations,
  readProjection, renderSystem, sequentialCompositionOptions, finishProfileWizard,
  sequentialCompositionPreset, setInputValue, setupSystemSurfaceFixtures, waitFor,
  COMPACTION_SELECTION, COMPUTER_SELECTION_ID, DIGEST, SEQUENTIAL_AGENT_PROVIDER_ID,
} from "./systemSurfaceFixtures";

describe("saved Agent model selection", () => {
  setupSystemSurfaceFixtures();

  test.each([
    { name: "text and files", contracts: ["model.infer.contextual_tools.v2"], mode: OPTIONAL_CONTEXT_FUNCTION_TOOLS },
    { name: "text only", contracts: ["model.infer.tools.v1"], mode: TEXT_FUNCTION_TOOLS },
    { name: "text-only engine", contracts: ["model.infer.tools.v1", "model.infer.contextual_tools.v2"], mode: TEXT_FUNCTION_TOOLS, textEngine: true },
    { name: "stale inventory", contracts: ["model.infer.v1"], mode: TEXT_FUNCTION_TOOLS, stale: true },
    { name: "truncated inventory", contracts: ["model.infer.v1"], mode: TEXT_FUNCTION_TOOLS, omitted: 1 },
    { name: "uncertain check", uncertain: true, contracts: ["model.infer.contextual_tools.v4"], mode: UNIFIED_FUNCTION_TOOLS },
    { name: "unified without native tools", contracts: ["model.infer.contextual_tools.v2", "model.infer.contextual_tools.v4"], mode: UNIFIED_FUNCTION_TOOLS },
    { name: "edit with native web and image", withNative: true, edit: true, delayed: true, contracts: ["model.infer.tools.v1", "model.infer.contextual_tools.v4"], mode: UNIFIED_FUNCTION_TOOLS },
    { name: "native web and image", withNative: true, contracts: ["model.infer.tools.v1", "model.infer.contextual_tools.v4"], mode: UNIFIED_FUNCTION_TOOLS },
    { name: "manual choice", contracts: ["model.infer.tools.v1", "model.infer.contextual_tools.v2"], mode: TEXT_FUNCTION_TOOLS, manual: true },
    { name: "no tool support", contracts: ["model.infer.v1"], mode: undefined },
  ])("an Agent offers matching tool checks without prelisted models ($name)", async ({ contracts, mode, manual, textEngine, stale, omitted = 0, withNative, delayed, edit, uncertain }) => {
    const unified = mode === UNIFIED_FUNCTION_TOOLS;
    const native = [
      { label: "Image generation", capabilityName: "image.generate", modelId: "image-one" },
      { label: "Web search", capabilityName: "web.search", modelId: "web-one" },
    ];
    const choices = sequentialCompositionOptions(), list = vi.fn().mockResolvedValue(choices);
    const review = vi.fn<NonNullable<OnboardingOperations["reviewFunctionModel"]>>().mockImplementation(async target =>
      ({ ...target, connectionId: "checked-route", scopeDigest: `sha256:${"7".repeat(64)}` }));
    const check = vi.fn<NonNullable<OnboardingOperations["checkFunctionModel"]>>().mockImplementation(async ({ operationId }) =>
      ({ operationId, state: uncertain ? "outcome_unknown" : "supported" }));
    const preset = sequentialCompositionPreset();
    const engine = textEngine ? [TEXT_FUNCTION_TOOLS] : [TEXT_FUNCTION_TOOLS, OPTIONAL_CONTEXT_FUNCTION_TOOLS, UNIFIED_FUNCTION_TOOLS];
    const sidecars = [...contracts, ...engine].map(contract_id => {
      const agent = contract_id.startsWith("agent.");
      return { contract_id, contract_digest: DIGEST, activated_manifest_digest: DIGEST, runtime_artifact_revision: COMPUTER_SELECTION_ID,
        capability_name: agent ? "agent.run" : "model.infer", provider_id: agent ? preset.agentProviderId : preset.modelProviderId,
        provider_plugin_id: agent ? preset.agentProviderPluginId : preset.modelProviderPluginId,
        steward_plugin_id: agent ? "ai.branespace.core.agent_runtime" : "ai.branespace.core.models" };
    });
    fetchMock.mockImplementation(async input => {
      const result = readProjection(String(input));
      return jsonResponse(String(input) === "/api/v1/plugins/runtime" ? { ...result as object, runtime_generation_id: stale ? CHOICES.hostGenerationId : choices.hostGenerationId,
        provider_contract_sidecars: sidecars, provider_contract_sidecar_count: sidecars.length + omitted, provider_contract_sidecar_omitted_count: omitted } : result);
    });
    const createPreset = vi.fn<OnboardingOperations["createSequentialCompositionPreset"]>();
    const operations = { ...onboardingOperations({ listSequentialCompositionOptions: list, createSequentialCompositionPreset: createPreset,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: edit ? [preset] : [] }) }),
      reviewFunctionModel: review, checkFunctionModel: check,
      listNativeToolOptions: vi.fn().mockResolvedValue({ catalogDigest: `sha256:${"a".repeat(64)}`, nextCursor: null,
        options: native.map(item => ({ ...item, providerId: "fixture.native", providerPluginId: "fixture.provider", compatibility: "supported" })) }) };
    const selectedModel = choices.modelOptions[0]!;
    let available = !delayed;
    const toolChoices = vi.fn().mockImplementation(async query => ({
      ...CHOICES, executionProfile: query.executionProfile, hostGenerationId: choices.hostGenerationId,
      agentOptions: engine.includes(query.executionProfile) ? [{ providerId: SEQUENTIAL_AGENT_PROVIDER_ID, providerPluginId: preset.agentProviderPluginId }] : [],
      modelOptions: available && check.mock.calls.length && query.executionProfile === mode ? [{ ...CHOICES.modelOptions[0]!,
        providerId: selectedModel.modelProviderId, providerPluginId: preset.modelProviderPluginId, modelId: selectedModel.modelId }] : [],
    }));
    const availableTools = vi.fn().mockResolvedValue({ ...OPTIONS, options: [TOOL_OPTIONS[0]!] });
    const profiles = { listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: [], nextAfterPresetId: null }),
      listFunctionToolCompositionOptions: toolChoices, listFunctionToolOptions: availableTools } as unknown as FunctionToolProfileOperations;
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      compositionPresets={operations} functionToolProfiles={profiles} />, host));
    clickButton(host, "Profiles");
    if (edit) {
      await waitFor(() => document.body.textContent?.includes(preset.displayName));
      clickButton(host, `Edit ${preset.displayName}`);
    } else {
      await waitFor(() => !buttonByLabel(document, "Create profile").disabled);
      clickButton(host, "Create profile");
      document.querySelector<HTMLInputElement>('input[aria-label="Agent"]')!.click();
      setInputValue(profileControl(document, "Profile name") as HTMLInputElement, "Checked local Agent");
      chooseProfileOption(profileControl(document, "Agent provider"), SEQUENTIAL_AGENT_PROVIDER_ID);
    }
    await waitFor(() => list.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    clickButton(document, "Next");
    await waitFor(() => document.querySelector('h3')?.textContent === "Agent & model" ||
      document.querySelector('[role="dialog"] h3')?.textContent === "Agent & model");
    const initial = profileControl(document, "Input support to check");
    expect(initial.closest(".profile-disclosure, [hidden]")).toBeNull();
    expect(profileOptions(initial)).toHaveLength(stale || omitted ? 4 : !mode ? 0 : textEngine ? 1 : contracts.length);
    initial.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    if (unified) expect(profileValue(initial)).toBe(UNIFIED_FUNCTION_TOOLS);
    if (manual) {
      chooseProfileOption(initial, TEXT_FUNCTION_TOOLS);
      clickButton(document, "Previous");
      clickButton(document, "Next");
      expect(profileValue(profileControl(document, "Input support to check"))).toBe(TEXT_FUNCTION_TOOLS);
    }
    if (!mode) expect(buttonByLabel(document, "Review model check").disabled).toBe(true);
    expect(review).not.toHaveBeenCalled();
    expect(check).not.toHaveBeenCalled();
    chooseProfileOption(profileControl(document, "Context compaction"), COMPACTION_SELECTION.compactionProviderId);
    profileStep(document, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    if (withNative) for (const { label, modelId } of native) {
      openNativeModels(document, label);
      await waitFor(() => !buttonByLabel(document, "Refresh models").disabled);
      chooseProfileOption(profileControl(document, label), JSON.stringify(["fixture.native", "fixture.provider", modelId]));
      clickButton(document, "Use model");
    }
    clickButton(document, "Browse tools");
    if (!mode) {
      await waitFor(() => document.body.textContent?.includes("don’t share a tool mode"));
      expect(document.body.textContent).not.toContain("Review model check");
      expect(review).not.toHaveBeenCalled();
      expect(check).not.toHaveBeenCalled();
      return;
    }
    await waitFor(() => document.body.textContent?.includes("Review model check"));
    expect(buttonByLabel(document, "Review model check").closest("[hidden]")).toBeNull();
    const inputs = () => profileControl(document, "Conversation inputs for tools");
    expect(profileValue(inputs())).toBe(mode);
    if (edit) {
      clickButton(document, "Review model check");
      await waitFor(() => document.body.textContent?.includes("Allow one model check"));
      chooseProfileOption(inputs(), TEXT_FUNCTION_TOOLS);
      await waitFor(() => document.body.textContent?.includes("Review model check") && !buttonByLabel(document, "Next").disabled);
      expect(document.body.textContent).not.toContain("Allow one model check");
      expect(check).not.toHaveBeenCalled();
      profileStep(document, "Agent & model").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      const input = profileControl(document, "Input support to check");
      expect(profileValue(input)).toBe(TEXT_FUNCTION_TOOLS);
      chooseProfileOption(input, UNIFIED_FUNCTION_TOOLS);
      profileStep(document, "Tools & connections").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      await waitFor(() => document.body.textContent?.includes("Review model check") && !buttonByLabel(document, "Next").disabled);
      expect(profileValue(inputs())).toBe(UNIFIED_FUNCTION_TOOLS);
      expect(toolChoices).toHaveBeenLastCalledWith(expect.objectContaining({ executionProfile: UNIFIED_FUNCTION_TOOLS }));
    }
    if (unified) expect(document.body.textContent).toContain("Unified tools, text and files");
    expect(review).toHaveBeenCalledTimes(edit ? 1 : 0);
    const selected = profileValue(profileControl(document, "Autonomous inference model"));
    expect(selected).toBeTruthy();
    clickButton(document, "Review model check");
    await waitFor(() => document.body.textContent?.includes("checked-route"));
    expect(document.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Tools & connections");
    expect(document.body.textContent).toContain("may charge");
    expect(review).toHaveBeenLastCalledWith(expect.objectContaining({ modelId: selected, contractId: mode === TEXT_FUNCTION_TOOLS ? "model.infer.tools.v1" : contracts.at(-1) }));
    expect(check).not.toHaveBeenCalled();
    if (uncertain) {
      clickButton(document, "Allow one model check");
      await waitFor(() => document.body.textContent?.includes("outcome is unknown"));
      expect(document.body.textContent).not.toContain("Review model check");
      expect(availableTools).not.toHaveBeenCalled();
      clickButton(document, "Refresh availability");
      await waitFor(() => availableTools.mock.calls.length === 1);
      expect(check).toHaveBeenCalledOnce();
      return;
    }
    let finishDiscovery!: (value: typeof choices) => void;
    list.mockImplementationOnce(() => new Promise(resolve => { finishDiscovery = resolve; }));
    clickButton(document, "Allow one model check");
    await waitFor(() => list.mock.calls.length === 2);
    expect(availableTools).not.toHaveBeenCalled();
    finishDiscovery(choices);
    if (delayed) {
      await waitFor(() => document.body.textContent?.includes("The model check succeeded"));
      expect(document.body.textContent).not.toContain("Review model check");
      expect(availableTools).not.toHaveBeenCalled();
      available = true;
      clickButton(document, "Refresh availability");
    }
    await waitFor(() => availableTools.mock.calls.length === 1);
    expect(availableTools).toHaveBeenCalledWith(expect.objectContaining({ executionProfile: mode, modelId: selected }));
    expect(document.body.textContent).not.toContain("Review model check");
    const tool = document.querySelector<HTMLInputElement>('[aria-label="Select tool Read notes"]')!;
    expect(tool.closest("[hidden]")).toBeNull();
    tool.click();
    expect(document.body.textContent).toContain("1 selected · 1 available");
    expect(document.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Tools & connections");
    expect(profileValue(profileControl(document, "Profile name"))).toBe(edit ? preset.displayName : "Checked local Agent");
    if (withNative) for (const { label, modelId } of native) expect(nativeModelRow(document, label).textContent).toContain(modelId);
    expect(check).toHaveBeenCalledOnce();
    expect(profileValue(profileControl(document, "Autonomous inference model"))).toBe(selected);
    expect(createPreset).not.toHaveBeenCalled();
  });

  test("an unavailable compatibility check belongs to Agent & model and can be retried with the draft intact", async () => {
    const preset = sequentialCompositionPreset();
    const listOptions = vi.fn<OnboardingOperations["listSequentialCompositionOptions"]>()
      .mockRejectedValueOnce(new ApiClientError("The local branespace node returned HTTP 503.", "http", 503))
      .mockResolvedValue(sequentialCompositionOptions());
    fetchMock.mockImplementation(async input => jsonResponse(readProjection(String(input))));
    const operations = onboardingOperations({
      listSequentialCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: preset.presetId, presets: [preset] }),
      listSequentialCompositionOptions: listOptions,
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: null, presets: [] }),
      replaceSequentialCompositionPreset: vi.fn(),
    });
    const { host } = renderSystem(undefined, undefined, operations);
    clickButton(host, "Profiles");
    await waitFor(() => document.body.textContent?.includes(preset.displayName));
    clickButton(host, `Edit ${preset.displayName}`);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    const editor = document.querySelector<HTMLElement>(".profile-wizard")!;
    expect(editor.querySelector("h3")?.textContent).toBe("Purpose");
    expect(editor.querySelector('[role="alert"]')).toBeNull();
    const name = editor.querySelector<HTMLInputElement>('[aria-label="Profile name"]')!;
    setInputValue(name, "Updated profile name");

    clickButton(editor, "Next");
    expect(editor.querySelector("h3")?.textContent).toBe("Agent & model");
    expect(editor.querySelector('[role="alert"]')?.textContent).toContain("couldn’t verify which models and resources");
    expect(editor.textContent).not.toContain("HTTP 503");
    expect(profileValue(profileControl(editor, "Autonomous inference model"))).toBe(preset.modelId);
    profileStep(editor, "Review").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    expect(buttonByLabel(editor, "Finish").disabled).toBe(true);
    profileStep(editor, "Agent & model").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    clickButton(editor, "Next");
    expect(editor.querySelector("h3")?.textContent).toBe("Agent & model");
    expect(listOptions).toHaveBeenCalledOnce();
    expect(editor.querySelectorAll('[role="alert"]')).toHaveLength(1);
    clickButton(editor, "Retry compatibility check");
    await waitFor(() => listOptions.mock.calls.length === 2 && !buttonByLabel(editor, "Next").disabled);
    expect(listOptions.mock.calls[1]![0].exactModel).toEqual({ modelProviderId: preset.modelProviderId, modelId: preset.modelId });
    expect(editor.querySelector('[role="alert"]')).toBeNull();
    expect(name.value).toBe("Updated profile name");
    clickButton(editor, "Next");
    expect(editor.querySelector("h3")?.textContent).toBe("Memory");
    expect(operations.replaceSequentialCompositionPreset).not.toHaveBeenCalled();
  });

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
    setInputValue(profileControl(document, "Profile name") as HTMLInputElement, "Local Agent");
    chooseProfileOption(profileControl(document, "Agent provider"), SEQUENTIAL_AGENT_PROVIDER_ID);
    await waitFor(() => listOptions.mock.calls.length === 1 && !buttonByLabel(document, "Next").disabled);
    clickButton(document, "Next");
    const provider = profileControl(document, "Inference provider");
    chooseProfileOption(provider, otherProvider);
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 2 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(provider)).toBe(otherProvider);
    expect(profileValue(profileControl(document, "Autonomous inference model"))).toBe("");
    const first = {
      modelProviderId: otherProvider, modelId: "local-selected-model",
      modelProviderClass: "local_runtime", modelDataEgressClass: "local_process",
      modelAdvice: { parameterCount: 6_000_000_000, memoryFit: "estimated" },
    };
    listOptions.mockResolvedValue({ ...base, modelOptions: [...base.modelOptions, first] });
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 3 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(provider)).toBe(otherProvider);
    const model = profileControl(document, "Autonomous inference model");
    expect(profileValue(model)).toBe(first.modelId);
    expect(document.body.textContent).toContain("estimated to fit in memory");
    const next = { ...first, modelId: "larger", modelAdvice: { parameterCount: 7e9, memoryFit: "accelerated" } };
    listOptions.mockResolvedValue({ ...base, modelOptions: [first, next] });
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 4 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(model)).toBe(next.modelId);
    expect(document.body.textContent).toContain("hardware acceleration");
    chooseProfileOption(profileControl(document, "Context compaction"), COMPACTION_SELECTION.compactionProviderId);
    clickButton(document, "Next");
    expect(document.querySelector(".profile-wizard__intro h3")?.textContent).toBe("Memory");
    clickButton(document, "Previous");
    listOptions.mockResolvedValue({ ...base, modelOptions: [first] });
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 5 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(model)).toBe(next.modelId);
    expect(document.body.textContent).not.toContain("hardware acceleration");
    chooseProfileOption(model, first.modelId);
    listOptions.mockResolvedValue({ ...base, modelOptions: [first, next] });
    clickButton(document, "Fetch models");
    await waitFor(() => listOptions.mock.calls.length === 6 && !buttonByLabel(document, "Next").disabled);
    expect(profileValue(model)).toBe(first.modelId);
    expect(listOptions.mock.calls[5]![0].exactModel).toEqual({ modelProviderId: otherProvider, modelId: first.modelId });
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
    expect(editor.textContent).not.toContain("hasn’t confirmed tools from apps");
    openNativeModels(editor);
    await waitFor(() => !buttonByLabel(editor, "Refresh models").disabled);
    expect(profileValue(profileControl(editor, "Image generation"))).toBe("");
    chooseProfileOption(profileControl(editor, "Image generation"), JSON.stringify(["fixture.image", "fixture.provider", "fixture-image-target"]));
    if (compatibility === "unverified") {
      expect(replacement).not.toHaveBeenCalled();
      expect(checkNativeToolCompatibility).not.toHaveBeenCalled();
      clickButton(editor, "Next");
      expect(editor.querySelector(".profile-wizard__progress")?.textContent).toContain("Tools & connections");
      clickButton(editor, "Check and use model");
      await waitFor(() => !buttonByLabel(editor, "Go to profile step").disabled);
      expect(checkNativeToolCompatibility).toHaveBeenCalledOnce();
    } else clickButton(editor, "Use model");
    finishProfileWizard(editor).click();
    await waitFor(() => replacement.mock.calls.length === 1);
    expect(replacement).toHaveBeenCalledWith(expect.objectContaining({
      modelProviderId: preset.modelProviderId, modelId: preset.modelId,
      imageGenerationProviderId: "fixture.image", imageGenerationProviderPluginId: "fixture.provider", imageGenerationModelId: "fixture-image-target",
      webSearchProviderId: null, webSearchProviderPluginId: null, webSearchModelId: null,
    }));
  });
});

describe("MCP connection and profile navigation", () => {
  setupSystemSurfaceFixtures();

  test.each([false, true])("routes a catalog blocker to its account and offers its tools to a profile when discovered (%s)", async discovered => {
    const sourceId = GRANT_PROFILE.functionToolBindings[0]!.sourceId;
    const connectionId = `conn_${"a".repeat(32)}`;
    const preset = { ...GRANT_PROFILE,
      functionToolBindings: GRANT_PROFILE.functionToolBindings.map(tool => ({ ...tool, connectionId })) };
    const profiles = { inspectFunctionToolProfile: vi.fn().mockResolvedValue(preset),
      listFunctionToolProfiles: vi.fn().mockResolvedValue({ presets: discovered ? [preset] : [], nextAfterPresetId: null }),
      listFunctionToolCompositionOptions: vi.fn().mockResolvedValue(CHOICES),
      listFunctionToolOptions: vi.fn().mockResolvedValue({ ...OPTIONS, options: [] }),
      replaceFunctionToolProfile: vi.fn(),
    } as unknown as FunctionToolProfileOperations;
    const connections = { listConnections: vi.fn().mockResolvedValue({ connections: [{ connectionId,
      displayName: "Exact saved account", connectionTypeId: "fixture.mcp", status: "active", settings: {}, secretRefs: {},
    }], defaults: [] }) } as unknown as ConnectionOperations;
    const remote = {
      listRemoteSources: vi.fn().mockResolvedValue({ sources: [{ sourceId, connectionId, connectionTypeId: "fixture.mcp",
        state: "active", revision: 1, authenticationClass: "none", publicName: "Exact MCP source" }], nextAfterSourceId: null }),
      inspectRemoteClientSelection: vi.fn().mockResolvedValue({ state: discovered ? "selected" : "unselected", revision: 1, clientId: "gateway" }),
      listRemoteClientOptions: vi.fn().mockResolvedValue({ options: discovered ? [{ clientId: "gateway", optionId: "gateway", publicName: "Test gateway" }] : [], selectionRevision: 1, expiresInSeconds: 60 }),
      inspectLatestRemoteCatalog: vi.fn().mockResolvedValue({ operation: discovered ? { sourceId, connectionId,
        operationId: "current", status: "observed", catalogAvailable: true, dispatchStatus: "started",
        acceptedCount: 4, expiresAtEpochMs: Date.now() + 300_000 } : null }),
      reviewRemoteCatalogAccess: vi.fn().mockResolvedValue({ sourceId, connectionId, selectionRevision: 1, expiresInSeconds: 60, grantStatus: "active" }),
      authorizeRemoteCatalog: vi.fn(), discoverRemoteCatalog: vi.fn(),
    };
    const grants = { refreshFunctionToolCatalogs: vi.fn(), inspectFunctionToolGrants: vi.fn(),
      authorizeFunctionToolGrants: vi.fn(), revokeFunctionToolGrant: vi.fn(),
      listRememberedToolConsents: vi.fn(), revokeRememberedToolConsent: vi.fn() } satisfies FunctionToolGrantOperations;
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <SystemSurface pluginLifecycle={undefined} pluginSettings={undefined}
      functionToolProfiles={profiles} functionToolGrants={grants} connections={connections}
      remoteTools={remote as unknown as RemoteToolOperations} sectionRequest={{ id: 1, section: "profiles", profileDetails: {
        presetId: GRANT_PROFILE.presetId, expectedRevision: GRANT_PROFILE.revision,
        computerAllowance: 3, delegationLifetimeSeconds: 420, catalogTarget: { sourceId, connectionId },
      } }} />, host));
    await waitFor(() => document.body.querySelector('[aria-label="Close connection details"]') !== null);
    expect(host.querySelector("#system-tab-connections")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Exact saved account");
    expect(remote.inspectRemoteClientSelection).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ sourceId, connectionId }));
    if (discovered) {
      await vi.waitFor(() => expect(buttonByLabel(document.body, "Choose tools").disabled).toBe(false));
      clickButton(document.body, "Choose tools");
      await waitFor(() => document.body.querySelector(".profile-wizard__intro")?.textContent?.includes("Tools for "));
      expect(document.body.querySelector('[aria-label="Go to profile step"]')).toBeNull();
      expect(document.body.textContent).toContain("Save and review permissions");
      expect(host.querySelector("#system-tab-profiles")?.getAttribute("aria-selected")).toBe("true");
      await waitFor(() => document.body.querySelector<HTMLInputElement>('.function-tool-connections tbody input')?.checked);
      await vi.waitFor(() => expect(buttonByLabel(document.body, "Cancel profile changes").disabled).toBe(false));
      clickButton(document.body, "Cancel profile changes");
      clickButton(document.body, "Close setup");
      await waitFor(() => document.body.querySelector('[aria-label="Close connection details"]') !== null);
      expect(host.querySelector("#system-tab-connections")?.getAttribute("aria-selected")).toBe("true");
      expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain("Exact saved account");
    }
    clickButton(document.body, "Close connection details");
    buttonByLabel(host, "Profiles").click();
    await Promise.resolve();
    expect(host.querySelector("#system-tab-profiles")?.getAttribute("aria-selected")).toBe("true");
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(profiles.inspectFunctionToolProfile).toHaveBeenCalledTimes(discovered ? 2 : 1);
    expect(profiles.replaceFunctionToolProfile).not.toHaveBeenCalled();
    for (const method of Object.values(grants)) expect(method).not.toHaveBeenCalled();
    if (!discovered) expect(remote.reviewRemoteCatalogAccess).not.toHaveBeenCalled();
    expect(remote.authorizeRemoteCatalog).not.toHaveBeenCalled();
    expect(remote.discoverRemoteCatalog).not.toHaveBeenCalled();
  });
});
