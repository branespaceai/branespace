import { render } from "solid-js/web";
import { waitForDialogCleanup } from "../../../../test-support/dialogCleanup";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { OnboardingOperations, OnboardingSnapshot, CompositionPreset } from "../../../contracts/onboarding/onboarding";
import type { AgenticHostOperations, AgenticViewOperations } from "../../../contracts/agents/agentic";
import { ApiClientError } from "../../../bridge/transport/apiClient";
import { OnboardingCommandRejectedError } from "../../../bridge/onboarding/onboardingClient";
import { OnboardingWizard } from "../wizard/OnboardingWizard";
import {
  advanceWizard, buttonByLabel, labeledControl, onboardingOperations, onboardingSnapshot,
  agenticHost, deferred, registryOperations, selectEmbeddingOnly, setLabeledInput, waitFor,
} from "../wizard/onboarding.test.fixture";

const disposers: Array<() => void> = [];
beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
afterEach(async () => {
  disposers.splice(0).forEach((dispose) => dispose());
  await waitForDialogCleanup();
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function state(options: Parameters<typeof onboardingSnapshot>[0] = {}): OnboardingSnapshot {
  const snapshot = onboardingSnapshot(options);
  return { ...snapshot, providers: snapshot.providers.map((item) => item.providerKey === "ollama"
    ? { ...item, suggestedModelIds: ["llama3.2"], suggestedEmbeddingModelIds: ["nomic-embed-text"] } : item) };
}

const result = {
  state: "configured" as const, completedSteps: [], inferencePresetId: "default-profile",
  embeddingPresetId: "embedding-profile", restartRequired: false,
};

async function mount(snapshot = state(), overrides: Partial<OnboardingOperations> = {}, hostOperations?: AgenticHostOperations) {
  const operations = onboardingOperations({ inspectOnboarding: vi.fn().mockResolvedValue(snapshot), ...overrides });
  const host = document.createElement("div"); document.body.append(host);
  const configured = vi.fn();
  disposers.push(render(() => <OnboardingWizard operations={operations} agenticHost={hostOperations}
    registryOperations={registryOperations()} onConfigured={configured}
    openRequest={snapshot.state === "configured" ? 1 : undefined} />, host));
  await waitFor(() => document.body.textContent?.includes("Next: Inference"));
  advanceWizard(document.body, 1);
  return { host: document.body, operations, configured };
}

function choice(host: ParentNode, key: string) {
  const checkbox = host.querySelector<HTMLInputElement>(`input[name="inference-providers"][value="${key}"]`);
  if (!checkbox) throw new Error(`Missing provider ${key}`);
  return checkbox;
}
function row(host: ParentNode, label: string) {
  return host.querySelector<HTMLElement>(`[role="group"][aria-label="${label} inference options"]`)!;
}
function nextToReview(_host: ParentNode) {
  buttonByLabel(document.body, "Next: Embeddings").click();
  buttonByLabel(document.body, "Next: Review").click();
}
const savedExtra: CompositionPreset = {
  presetId: "existing-openai", displayName: "OpenAI", agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
  agentProviderPluginId: "ai.branespace.core.agentic_engine", modelProviderId: "ai.branespace.provider.openai.default",
  modelProviderPluginId: "ai.branespace.provider.openai", modelId: "gpt-5.6", revision: "r1",
  availability: "available", availabilityReason: null,
};
const savedPrimary: CompositionPreset = {
  ...savedExtra, presetId: result.inferencePresetId,
  compactionProviderId: "ai.branespace.context.compaction.default",
  compactionProviderPluginId: "ai.branespace.context.compaction",
};

describe("inference provider table", () => {
  test("requires a choice when the provider account catalog lists native tools before language models", async () => {
    const snapshot = state();
    const cloud = snapshot.providers[0]!;
    const providerId = "ai.branespace.provider.xai.default";
    const provider = { ...cloud, providerKey: "xai", pluginId: "ai.branespace.provider.xai", modelProviderId: providerId,
      label: "xAI", embeddingProviderId: null, suggestedModelIds: [], suggestedEmbeddingModelIds: [],
      connectionTypeId: "ai.branespace.provider.xai.connection.account" };
    const account = vi.fn<AgenticViewOperations["listProviderAccountModels"]>().mockResolvedValue({
      state: "ready", reason: null, requestedProviderId: providerId, providerId, providerPluginId: provider.pluginId,
      capabilityName: "model.infer", providerClass: "cloud_api", dataEgressClass: "external_provider",
      connectionTypeId: provider.connectionTypeId, providerArtifactDigest: `sha256:${"a".repeat(64)}`,
      models: [
        { modelId: "fixture-image", classification: "adapter_supported", ownedBy: null, createdAt: null },
        { modelId: "fixture-chat", classification: "account_available", ownedBy: null, createdAt: null },
      ],
    });
    const { host } = await mount({ ...snapshot, suggestedInferenceProviderKey: provider.providerKey, providers: [provider, snapshot.providers[1]!] }, {},
      agenticHost({ listProviderAccountModels: account }));
    expect(account).not.toHaveBeenCalled();
    buttonByLabel(host, "Fetch inference models from xAI").click();
    await waitFor(() => account.mock.calls.length === 1 && !buttonByLabel(host, "Fetch inference models from xAI").disabled);
    expect(labeledControl(host, "Inference model ID").value).toBe("");
    buttonByLabel(host, "Show inference models").click();
    const options = Array.from(host.querySelectorAll<HTMLElement>('[role="option"]'));
    expect(options.find((item) => item.textContent?.startsWith("fixture-image"))?.textContent).toContain("inference compatibility unconfirmed");
    const chat = options.find((item) => item.textContent?.startsWith("fixture-chat"))!;
    chat.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    chat.click();
    await waitFor(() => labeledControl(host, "Inference model ID").value === "fixture-chat");
  });

  test("offers catalog providers only for their advertised roles and renders optional local authentication", async () => {
    const snapshot = state();
    const labels = { deepseek: "DeepSeek", groq: "Groq", lmstudio: "LM Studio", mistral: "Mistral AI", openrouter: "OpenRouter", xai: "xAI" };
    const added = Object.entries(labels).map(([key, label]) => {
      const local = key === "lmstudio";
      const template = snapshot.providers.find((item) => item.providerKey === (local ? "ollama" : "openai"))!;
      const pluginId = `ai.branespace.provider.${key}`;
      return {
        ...template, providerKey: key, pluginId, label, suggestedModelIds: [], suggestedEmbeddingModelIds: [],
        modelProviderId: pluginId + (local ? ".local" : ".default"),
        embeddingProviderId: local || key === "mistral" ? pluginId + ".embedding" : null,
        connectionTypeId: pluginId + (local ? ".connection.runtime" : ".connection.account"),
        connectionSecretRequirements: { api_key: { displayName: local ? "API token" : "API key", required: !local } },
        connectionSettingsSchema: local ? { type: "object", properties: {
          base_url: { type: "string", title: "LM Studio server URL", default: "http://127.0.0.1:1234" },
        } } : template.connectionSettingsSchema,
        suggestedBaseUrl: local ? "http://127.0.0.1:1234" : null,
        connectionConfigured: false, defaultConnectionAvailable: false,
      };
    });
    const { host, operations } = await mount({ ...snapshot, providers: [...snapshot.providers, ...added] });
    for (const key of Object.keys(labels)) {
      expect(choice(host, key).disabled).toBe(false);
      expect(choice(host, key).checked).toBe(false);
    }
    choice(host, "lmstudio").click();
    expect(labeledControl(row(host, "LM Studio"), "Inference API token").required).toBe(false);
    expect(labeledControl(row(host, "LM Studio"), "LM Studio server URL").value).toBe("http://127.0.0.1:1234");
    choice(host, "lmstudio").click();
    choice(host, "mistral").click();
    expect(labeledControl(row(host, "Mistral AI"), "Inference API key").required).toBe(true);
    choice(host, "mistral").click();
    buttonByLabel(host, "Next: Embeddings").click();
    for (const item of added) {
      const checkbox = host.querySelector<HTMLInputElement>(`input[name="embedding-providers"][value="${item.providerKey}"]`)!;
      expect(checkbox.disabled).toBe(item.embeddingProviderId === null);
      if (item.embeddingProviderId === null) expect(checkbox.closest("tr")!.textContent).toContain("Inference only");
    }
    expect(operations.prepareProvider).not.toHaveBeenCalled();
  });

  test("explains known plugin drift before asking for or submitting credentials", async () => {
    const snapshot = state({ openAiDefaultConnectionAvailable: false });
    const { host, operations } = await mount({
      ...snapshot, state: "configured", readinessState: "repair_required",
      readinessBlockers: [{ pluginId: "ai.branespace.provider.openai", phase: "activation", code: "activation_runtime_artifact_drift" }],
    });
    const fetch = buttonByLabel(document.body, "Fetch inference models from OpenAI");
    fetch.click();
    expect(row(host, "OpenAI").textContent).not.toContain("API key is required");
    expect(document.body.querySelector(".br-dialog-window__footer")?.textContent)
      .toContain("OpenAI plugin needs repair before models can be fetched");
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    fetch.click();
    expect(operations.prepareProvider).not.toHaveBeenCalled();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("test-only-secret");
    expect(document.body.textContent).not.toContain("test-only-secret");
  });

  test("retains independent drafts through selection, collapse, and default changes", async () => {
    const { host } = await mount();
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    choice(host, "ollama").click();
    setLabeledInput(row(host, "Ollama"), "Ollama base URL", "http://localhost:11435");
    buttonByLabel(document.body, "Collapse OpenAI options").click();
    expect(row(host, "OpenAI").closest("tr")?.hidden).toBe(true);
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    buttonByLabel(document.body, "Expand OpenAI options").click();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("test-only-secret");
    expect(labeledControl(row(host, "Ollama"), "Ollama base URL").value).toBe("http://localhost:11435");
    expect(choice(host, "openai").checked && choice(host, "ollama").checked).toBe(true);
    choice(host, "openai").click(); choice(host, "openai").click();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("");
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe("ollama");
  });

  test("completes cloud-only Anthropic -> OpenAI -> Anthropic reselection with OpenAI embeddings and Ollama absent", async () => {
    const base = state({ openAiDefaultConnectionAvailable: false, ollamaDefaultConnectionAvailable: false });
    const openaiTemplate = base.providers.find((item) => item.providerKey === "openai")!;
    const anthropicProvider = {
      ...openaiTemplate,
      providerKey: "anthropic",
      pluginId: "ai.branespace.provider.anthropic",
      label: "Anthropic",
      modelProviderId: "ai.branespace.provider.anthropic.default",
      embeddingProviderId: null,
      suggestedModelIds: ["claude-sonnet-4-6"],
      suggestedEmbeddingModelIds: [],
      connectionTypeId: "ai.branespace.provider.anthropic.connection.account",
      connectionConfigured: false,
      defaultConnectionAvailable: false,
    };
    let latest: OnboardingSnapshot = {
      ...base,
      ollamaCliAvailable: false,
      providers: [anthropicProvider, ...base.providers],
    };
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>(async ({ providerKey }) => {
      latest = {
        ...latest,
        providers: latest.providers.map((item) =>
          item.providerKey === providerKey
            ? { ...item, connectionConfigured: true, defaultConnectionAvailable: true, runtimeLoaded: true }
            : item,
        ),
      };
      return { state: "prepared", providerKey, completedSteps: [], restartRequired: false };
    });
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>().mockResolvedValue(result);
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>().mockResolvedValue(savedExtra);
    const { host, configured } = await mount(latest, {
      inspectOnboarding: vi.fn(async () => latest),
      prepareProvider,
      applyOnboarding,
      createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({
        defaultPresetId: savedPrimary.presetId,
        presets: [{
          ...savedPrimary,
          modelProviderId: "ai.branespace.provider.anthropic.default",
          modelProviderPluginId: "ai.branespace.provider.anthropic",
          modelId: "claude-sonnet-4-6",
        }],
      }),
    });
    // Select Anthropic as default (A), then switch default to OpenAI (B), then reselect Anthropic as default (A).
    choice(host, "anthropic").click();
    setLabeledInput(row(host, "Anthropic"), "Inference API key", "fixture-only-anthropic-key");
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "fixture-only-openai-key");
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="anthropic"]')!.click();
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe("anthropic");
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="openai"]')!.click();
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe("openai");
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="anthropic"]')!.click();
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe("anthropic");
    expect(choice(host, "ollama").checked).toBe(false);

    buttonByLabel(document.body, "Next: Embeddings").click();
    selectEmbeddingOnly(host, "openai");
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector(".onboarding__review-table")?.textContent).toContain("claude-sonnet-4-6");
    expect(document.body.querySelector(".onboarding__review-table")?.textContent).toContain("text-embedding-3-small");
    buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);

    expect(prepareProvider).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ providerKey: "openai", secretValues: { api_key: "fixture-only-openai-key" } }),
    );
    expect(prepareProvider).not.toHaveBeenCalledWith(expect.objectContaining({ providerKey: "ollama" }));
    expect(applyOnboarding).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      inference: {
        providerKey: "anthropic",
        modelId: "claude-sonnet-4-6",
        settings: {},
        secretValues: { api_key: "fixture-only-anthropic-key" },
      },
      embedding: { providerKey: "openai", modelId: "text-embedding-3-small", settings: {}, secretValues: {} },
    }));
    expect(createCompositionPreset).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      modelProviderId: "ai.branespace.provider.openai.default",
      modelProviderPluginId: "ai.branespace.provider.openai",
      modelId: "gpt-5.6",
    }));
    expect(document.body.textContent).not.toContain("fixture-only-anthropic-key");
    expect(document.body.textContent).not.toContain("fixture-only-openai-key");
  });

  test("shows inline required and URL errors and opens collapsed invalid rows", async () => {
    const { host, operations } = await mount(state({ openAiDefaultConnectionAvailable: false, ollamaDefaultConnectionAvailable: false }));
    choice(host, "ollama").click();
    setLabeledInput(row(host, "Ollama"), "Ollama base URL", "file:///tmp/models");
    buttonByLabel(document.body, "Collapse OpenAI options").click();
    buttonByLabel(document.body, "Next: Embeddings").click();
    const key = labeledControl(row(host, "OpenAI"), "Inference API key");
    expect(key.required).toBe(true);
    expect(key.getAttribute("aria-invalid")).toBe("true");
    expect(row(host, "OpenAI").closest("tr")?.hidden).toBe(false);
    expect(row(host, "OpenAI").textContent).toContain("API key is required");
    expect(row(host, "Ollama").textContent).toContain("HTTP or HTTPS URL");
    expect(document.body.textContent).not.toContain("Required for this provider");
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    setLabeledInput(row(host, "Ollama"), "Ollama base URL", "http://127.0.0.1:11434");
    expect(key.getAttribute("aria-invalid")).toBe("false");
    buttonByLabel(document.body, "Next: Embeddings").click();
    expect(document.body.querySelector('[aria-labelledby="onboarding-step-embedding"]')?.hasAttribute("hidden")).toBe(false);
    expect(operations.prepareProvider).not.toHaveBeenCalled();
  });

  test("requires a selection and moves the initial default when it is unchecked", async () => {
    const { host } = await mount();
    choice(host, "ollama").click(); choice(host, "openai").click();
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe("ollama");
    choice(host, "ollama").click(); buttonByLabel(document.body, "Next: Embeddings").click();
    expect(document.body.textContent).toContain("Select at least one inference provider.");
  });

  test("selects an exact model through the UIKit popup mounted inside the dialog", async () => {
    const { host: _host } = await mount();
    buttonByLabel(document.body, "Show inference models").click();
    await waitFor(() => Boolean(document.body.querySelector('[role="option"]')));
    const option = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]'))
      .find((item) => item.textContent?.startsWith("gpt-5.5"))!;
    expect(option.closest('[role="dialog"]')).not.toBeNull();
    option.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    option.dispatchEvent(new MouseEvent("pointerup", { bubbles: true }));
    option.click();
    await waitFor(() => labeledControl(document.body, "Inference model ID").value === "gpt-5.5");
    expect(document.body.querySelector(".onboarding__review-table")?.textContent).toContain("gpt-5.5");
  });

  test("saves every checked provider and exact profile, applying defaults once", async () => {
    let latest = state({ openAiDefaultConnectionAvailable: false });
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>(async () => {
      latest = state();
      return { state: "prepared", providerKey: "openai", completedSteps: [], restartRequired: false };
    });
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>().mockResolvedValue(result);
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>().mockResolvedValue(savedExtra);
    const { host, configured } = await mount(latest, {
      inspectOnboarding: vi.fn(async () => latest), prepareProvider, applyOnboarding, createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: savedPrimary.presetId, presets: [{
        ...savedPrimary, modelProviderId: "ai.branespace.provider.ollama.local",
        modelProviderPluginId: "ai.branespace.provider.ollama", modelId: "llama3.2",
      }] }),
    });
    choice(host, "ollama").click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    buttonByLabel(document.body, "Next: Embeddings").click();
    selectEmbeddingOnly(host, "openai");
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector(".onboarding__review-table")?.textContent).toContain("llama3.2");
    buttonByLabel(document.body, "All selected providers").click();
    expect(document.body.querySelector('table[aria-label="All selected providers"]')?.textContent).toContain("gpt-5.6");
    buttonByLabel(document.body, "Save and review permissions").click();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("");
    await waitFor(() => configured.mock.calls.length === 1);
    expect(prepareProvider).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ providerKey: "openai", secretValues: { api_key: "test-only-secret" } }));
    expect(applyOnboarding).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      inference: { providerKey: "ollama", modelId: "llama3.2", settings: {}, secretValues: {} },
      embedding: { providerKey: "openai", modelId: "text-embedding-3-small", settings: {}, secretValues: {} },
    }));
    expect(createCompositionPreset).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      modelId: "gpt-5.6", modelProviderId: savedExtra.modelProviderId,
      compactionProviderId: savedPrimary.compactionProviderId,
      compactionProviderPluginId: savedPrimary.compactionProviderPluginId,
    }));
    expect(prepareProvider.mock.invocationCallOrder[0]).toBeLessThan(applyOnboarding.mock.invocationCallOrder[0]!);
    expect(applyOnboarding.mock.invocationCallOrder[0]).toBeLessThan(createCompositionPreset.mock.invocationCallOrder[0]!);
  });

  test("gives the additional Ollama profile the compactor from the exact saved primary profile", async () => {
    const snapshot = state();
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>().mockResolvedValue({
      ...savedPrimary, presetId: "additional-ollama", modelProviderId: "ai.branespace.provider.ollama.local",
      modelProviderPluginId: "ai.branespace.provider.ollama", modelId: "gemma4:latest",
    });
    const { host, operations, configured } = await mount({ ...snapshot, providers: snapshot.providers.map((provider) =>
      provider.providerKey === "ollama" ? { ...provider, suggestedModelIds: ["gemma4:latest"] } : provider) }, {
      applyOnboarding: vi.fn().mockResolvedValue(result), createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: "another-profile", presets: [
        { ...savedPrimary, presetId: "another-profile", compactionProviderId: "another.compactor", compactionProviderPluginId: "another.plugin" },
        savedPrimary,
      ] }),
    });
    choice(host, "ollama").click();
    nextToReview(host); buttonByLabel(host, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(createCompositionPreset).toHaveBeenCalledExactlyOnceWith({
      displayName: "Ollama — gemma4:latest",
      agentProviderId: savedPrimary.agentProviderId, agentProviderPluginId: savedPrimary.agentProviderPluginId,
      modelProviderId: "ai.branespace.provider.ollama.local", modelProviderPluginId: "ai.branespace.provider.ollama",
      modelId: "gemma4:latest", compactionProviderId: savedPrimary.compactionProviderId,
      compactionProviderPluginId: savedPrimary.compactionProviderPluginId, signal: expect.any(AbortSignal),
    });
    expect(operations.setDefaultCompositionPreset).not.toHaveBeenCalled();
    expect(operations.replaceCompositionPreset).not.toHaveBeenCalled();
  });

  test.each([
    ["missing primary", []],
    ["missing compactor", [{ ...savedPrimary, compactionProviderId: null }]],
    ["missing compactor plugin", [{ ...savedPrimary, compactionProviderPluginId: null }]],
  ])("does not create an incomplete additional profile with %s", async (_reason, presets) => {
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>().mockResolvedValue(savedExtra);
    const { host, configured } = await mount(state(), {
      applyOnboarding: vi.fn().mockResolvedValue(result), createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: savedPrimary.presetId, presets }),
    });
    choice(host, "ollama").click();
    nextToReview(host); buttonByLabel(host, "Save and review permissions").click();
    await waitFor(() => host.textContent?.includes("Initial defaults were saved"));
    expect(host.textContent).toContain("The saved primary profile's context compaction configuration could not be confirmed.");
    expect(createCompositionPreset).not.toHaveBeenCalled();
    expect(configured).not.toHaveBeenCalled();
  });

  test("reuses an existing exact additional profile without replacing its chosen compactor", async () => {
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>();
    const { host, operations, configured } = await mount(state(), {
      applyOnboarding: vi.fn().mockResolvedValue(result), createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: "default-profile", presets: [{
        ...savedExtra, compactionProviderId: "chosen.compactor", compactionProviderPluginId: "chosen.plugin",
      }] }),
    });
    choice(host, "ollama").click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    nextToReview(host); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(createCompositionPreset).not.toHaveBeenCalled();
    expect(operations.replaceCompositionPreset).not.toHaveBeenCalled();
    expect(operations.setDefaultCompositionPreset).not.toHaveBeenCalled();
  });

  test("stops after an uncertain additional connection outcome without leaking or retrying secrets", async () => {
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>().mockRejectedValue(new Error("reflected test-only-secret"));
    const { host, operations, configured } = await mount(state({ openAiDefaultConnectionAvailable: false }), { prepareProvider });
    choice(host, "ollama").click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    nextToReview(host); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => document.body.textContent?.includes("Branespace could not confirm the setup changes."));
    expect(document.body.textContent).not.toContain("test-only-secret");
    expect(prepareProvider).toHaveBeenCalledOnce();
    expect(operations.applyOnboarding).not.toHaveBeenCalled();
    expect(configured).not.toHaveBeenCalled();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("");
  });

  test("reports partial completion when an additional profile write fails", async () => {
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>().mockResolvedValue(result);
    const createCompositionPreset = vi.fn<OnboardingOperations["createCompositionPreset"]>()
      .mockRejectedValue(new Error("Onboarding outcome is unknown."));
    const { host, configured } = await mount(state(), { applyOnboarding, createCompositionPreset,
      listCompositionPresets: vi.fn().mockResolvedValue({ defaultPresetId: savedPrimary.presetId, presets: [savedPrimary] }),
    });
    choice(host, "ollama").click();
    nextToReview(host); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => document.body.textContent?.includes("Initial defaults were saved"));
    expect(document.body.textContent).toContain("outcome is unknown");
    expect(document.body.querySelector('[role="dialog"]')?.hasAttribute("data-expanded") ?? false).toBe(true);
    expect(applyOnboarding).toHaveBeenCalledOnce();
    expect(createCompositionPreset).toHaveBeenCalledOnce();
    expect(configured).not.toHaveBeenCalled();
  });

  test("keeps providers without a shipped inference runtime unselectable", async () => {
    const snapshot = state();
    const { host } = await mount({ ...snapshot, providers: [...snapshot.providers, {
      ...snapshot.providers[0]!, label: "Anthropic", providerKey: "anthropic",
      modelProviderId: null, supportState: "contract_only", runtimeLoaded: false,
    }] });
    expect(choice(host, "anthropic").disabled).toBe(true);
    choice(host, "anthropic").click();
    expect(choice(host, "anthropic").checked).toBe(false);
    expect(document.body.textContent).toContain("Runtime not shipped");
  });

  test.each([
    ["google", "gemini", "Google Gemini"],
    ["anthropic", "anthropic", "Anthropic"],
  ])("saves supported %s inference with independent Ollama embeddings", async (key, plugin, label) => {
    const snapshot = state();
    const modelId = `${plugin}-fixture-model`;
    const { host, operations, configured } = await mount({
      ...snapshot,
      providers: [...snapshot.providers, {
        ...snapshot.providers[0]!, providerKey: key, label,
        pluginId: `ai.branespace.provider.${plugin}`,
        modelProviderId: `ai.branespace.provider.${plugin}.default`,
        embeddingProviderId: null,
        connectionTypeId: `ai.branespace.provider.${plugin}.connection.account`,
        suggestedModelIds: [modelId], suggestedEmbeddingModelIds: [],
        defaultConnectionAvailable: false, connectionConfigured: false,
      }],
    }, { applyOnboarding: vi.fn().mockResolvedValue(result) });

    expect(choice(host, key).disabled).toBe(false);
    choice(host, key).click(); choice(host, "openai").click();
    setLabeledInput(row(host, label), "Inference API key", "fixture-only-key");
    expect(document.body.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe(key);
    buttonByLabel(document.body, "Next: Embeddings").click();
    expect(embeddingChoice(host, key).disabled).toBe(true);
    expect(embeddingChoice(host, "ollama").checked).toBe(true);
    buttonByLabel(document.body, "Next: Review").click();
    const defaults = document.body.querySelector('table[aria-label="Default models"]')!;
    expect(defaults.textContent).toContain(`${label} (${modelId})Cloud egress`);
    expect(defaults.textContent).toContain("Ollama (nomic-embed-text)Local path");
    expect(operations.applyOnboarding).not.toHaveBeenCalled();
    buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(operations.applyOnboarding).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      inference: { providerKey: key, modelId, settings: {}, secretValues: { api_key: "fixture-only-key" } },
      embedding: { providerKey: "ollama", modelId: "nomic-embed-text", settings: {}, secretValues: {} },
    }));
    expect(operations.prepareProvider).not.toHaveBeenCalled();
    expect(operations.createEmbeddingTargetPreset).not.toHaveBeenCalled();
    expect(document.body.textContent).not.toContain("fixture-only-key");
  });

  test("preserves restart recovery guidance after preparing a provider with a secret", async () => {
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>().mockResolvedValue({
      state: "prepared", providerKey: "openai", completedSteps: [], restartRequired: true,
    });
    const { host, operations } = await mount(state({ openAiDefaultConnectionAvailable: false }), { prepareProvider });
    choice(host, "ollama").click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    nextToReview(host); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => document.body.textContent?.includes("Restart Branespace"));
    expect(document.body.textContent).not.toContain("test-only-secret");
    expect(operations.applyOnboarding).not.toHaveBeenCalled();
    expect(prepareProvider).toHaveBeenCalledOnce();
  });

  test.each([undefined, null, "missing"])("uses a shipped fallback only for legacy snapshots (%s)", async (suggestedInferenceProviderKey) => {
    const snapshot = state(), local = snapshot.providers.find((item) => item.kind === "local")!;
    const { host } = await mount({ ...snapshot, suggestedInferenceProviderKey, providers: [local] });
    expect(choice(host, local.providerKey).checked).toBe(suggestedInferenceProviderKey === undefined);
    expect(host.querySelector<HTMLInputElement>('input[name="inference-default"]:checked')?.value).toBe(suggestedInferenceProviderKey === undefined ? local.providerKey : undefined);
  });
});

function embeddingChoice(host: ParentNode, key: string) {
  return host.querySelector<HTMLInputElement>(`input[name="embedding-providers"][value="${key}"]`)!;
}
function embeddingRow(host: ParentNode, label: string) {
  return host.querySelector<HTMLElement>(`[role="group"][aria-label="${label} embedding options"]`)!;
}
const savedEmbedding = {
  presetId: "existing-embedding", displayName: "OpenAI embeddings",
  embeddingProviderId: "ai.branespace.provider.openai.embedding",
  embeddingProviderPluginId: "ai.branespace.provider.openai", embeddingModelId: "text-embedding-3-small",
  revision: "r1", availability: "available" as const, availabilityReason: null, resolvedVectorSpaceDigest: null,
};

describe("embedding provider table", () => {
  test("reviews only the two defaults first and expands all selected providers with inline model names", async () => {
    const { host } = await mount();
    choice(host, "ollama").click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-default"][value="ollama"]')!.click();
    buttonByLabel(document.body, "Next: Embeddings").click();
    embeddingChoice(host, "openai").click();
    document.body.querySelector<HTMLInputElement>('input[name="embedding-default"][value="openai"]')!.click();
    buttonByLabel(document.body, "Next: Review").click();

    const defaults = document.body.querySelector<HTMLTableElement>('table[aria-label="Default models"]')!;
    expect(defaults.rows).toHaveLength(2);
    expect(defaults.rows[0]?.textContent).toBe("Default inference modelOllama (llama3.2)Local path");
    expect(defaults.rows[1]?.textContent).toBe("Default embedding modelOpenAI (text-embedding-3-small)Cloud egress");
    const toggle = buttonByLabel(document.body, "All selected providers");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.body.querySelector('table[aria-label="All selected providers"]')).toBeNull();
    toggle.click();
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    const all = document.body.querySelector<HTMLTableElement>('table[aria-label="All selected providers"]')!;
    expect(all.rows).toHaveLength(4);
    expect(Array.from(all.rows, (row) => row.textContent)).toEqual([
      "InferenceOpenAI (gpt-5.6)Cloud egress", "InferenceOllama (llama3.2)Local path",
      "EmbeddingsOpenAI (text-embedding-3-small)Cloud egress", "EmbeddingsOllama (nomic-embed-text)Local path",
    ]);
    toggle.click();
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(document.body.querySelector('table[aria-label="All selected providers"]')).toBeNull();
    expect(defaults.rows).toHaveLength(2);

    buttonByLabel(document.body, "Back").click();
    document.body.querySelector<HTMLInputElement>('input[name="embedding-default"][value="ollama"]')!.click();
    buttonByLabel(document.body, "Next: Review").click();
    expect(defaults.rows[1]?.textContent).toBe("Default embedding modelOllama (nomic-embed-text)Local path");
  });

  test.each(["Inference", "Embedding"])("outside clicks leave the %s model picker closed without changing the model or closing onboarding", async (role) => {
    const { host: _host } = await mount();
    await waitFor(() => document.activeElement?.id === "onboarding-title");
    if (role === "Embedding") buttonByLabel(document.body, "Next: Embeddings").click();
    const input = labeledControl(document.body, `${role} model ID`);
    const selectedModel = input.value;
    const dialog = document.body.querySelector<HTMLDivElement>('[role="dialog"].onboarding')!;
    const heading = document.body.querySelector<HTMLElement>(`#onboarding-step-${role.toLowerCase()}`)!;

    for (const target of [heading, dialog]) {
      buttonByLabel(document.body, `Show ${role.toLowerCase()} models`).click();
      expect(input.getAttribute("aria-expanded")).toBe("true");
      // Kobalte installs its outside pointer listener on the next turn.
      await new Promise((resolve) => setTimeout(resolve, 0));
      target.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, cancelable: true }));
      input.blur(); // jsdom does not move focus when a non-focusable surface is clicked.
      target.click();
      await new Promise((resolve) => setTimeout(resolve, 30));
      expect(input.getAttribute("aria-expanded")).toBe("false");
      expect(document.activeElement).not.toBe(input);
      expect(input.value).toBe(selectedModel);
      expect(dialog.isConnected).toBe(true);
      expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
    }
  });

  test.each(["Inference", "Embedding"])("moving focus out of the %s model picker keeps focus on the new control", async (role) => {
    const { host: _host } = await mount();
    await waitFor(() => document.activeElement?.id === "onboarding-title");
    if (role === "Embedding") buttonByLabel(document.body, "Next: Embeddings").click();
    buttonByLabel(document.body, `Show ${role.toLowerCase()} models`).click();
    const input = labeledControl(document.body, `${role} model ID`);
    const nextControl = buttonByLabel(document.body, "About onboarding");
    nextControl.focus();
    await new Promise((resolve) => setTimeout(resolve, 30));
    expect(input.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(nextControl);
  });

  test.each(["Inference", "Embedding"])("Escape closes the %s model picker before requesting wizard closure", async (role) => {
    const { host: _host } = await mount();
    if (role === "Embedding") buttonByLabel(document.body, "Next: Embeddings").click();
    buttonByLabel(document.body, `Show ${role.toLowerCase()} models`).click();
    const input = labeledControl(document.body, `${role} model ID`);
    expect(input.getAttribute("aria-expanded")).toBe("true");
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(input.getAttribute("aria-expanded")).toBe("false");
    expect(document.body.querySelector('[role="alertdialog"]')).toBeNull();
    expect(document.body.querySelector<HTMLDivElement>('[role="dialog"].onboarding')?.hasAttribute("data-expanded") ?? false).toBe(true);
    input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    expect(document.body.querySelector('[role="alertdialog"]')).not.toBeNull();
  });

  test("keeps independent model choices, one default, and expandable rows with shared connections", async () => {
    const initial = state();
    const { host } = await mount({ ...initial, providers: initial.providers.map((provider) => provider.providerKey === "openai"
      ? { ...provider, suggestedEmbeddingModelIds: ["text-embedding-3-small", "text-embedding-3-large"] } : provider) });
    buttonByLabel(document.body, "Next: Embeddings").click();
    embeddingChoice(host, "openai").click();
    expect(embeddingRow(host, "OpenAI").textContent).toContain("Connection from inference");
    expect(embeddingRow(host, "OpenAI").querySelector('input[type="password"]')).toBeNull();
    buttonByLabel(embeddingRow(host, "OpenAI"), "Show embedding models").click();
    await waitFor(() => Boolean(document.body.querySelector('[role="option"]')));
    const option = Array.from(document.body.querySelectorAll<HTMLElement>('[role="option"]'))
      .find((item) => item.textContent?.startsWith("text-embedding-3-large"))!;
    expect(option.closest('[role="dialog"]')).not.toBeNull();
    option.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    option.dispatchEvent(new MouseEvent("pointerup", { bubbles: true })); option.click();
    await waitFor(() => labeledControl(embeddingRow(host, "OpenAI"), "Embedding model ID").value === "text-embedding-3-large");
    buttonByLabel(document.body, "Collapse OpenAI embedding options").click();
    expect(embeddingRow(host, "OpenAI").closest("tr")?.hidden).toBe(true);
    document.body.querySelector<HTMLInputElement>('input[name="embedding-default"][value="openai"]')!.click();
    buttonByLabel(document.body, "Expand OpenAI embedding options").click();
    expect(labeledControl(embeddingRow(host, "OpenAI"), "Embedding model ID").value).toBe("text-embedding-3-large");
    expect(labeledControl(embeddingRow(host, "Ollama"), "Embedding model ID").value).toBe("nomic-embed-text");
    expect(document.body.querySelectorAll('input[name="embedding-default"]:checked')).toHaveLength(1);
    embeddingChoice(host, "openai").click();
    expect(document.body.querySelector<HTMLInputElement>('input[name="embedding-default"]:checked')?.value).toBe("ollama");
    embeddingChoice(host, "ollama").click(); buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.textContent).toContain("Select at least one embedding provider.");
  });

  test("validates embedding-only credentials inline and expands the invalid row", async () => {
    const { host, operations } = await mount(state({ openAiDefaultConnectionAvailable: false }));
    choice(host, "ollama").click(); choice(host, "openai").click();
    buttonByLabel(document.body, "Next: Embeddings").click();
    selectEmbeddingOnly(host, "openai");
    const key = labeledControl(embeddingRow(host, "OpenAI"), "Embedding API key");
    expect(key.required).toBe(true);
    buttonByLabel(document.body, "Collapse OpenAI embedding options").click();
    buttonByLabel(document.body, "Next: Review").click();
    expect(key.getAttribute("aria-invalid")).toBe("true");
    expect(embeddingRow(host, "OpenAI").closest("tr")?.hidden).toBe(false);
    expect(embeddingRow(host, "OpenAI").textContent).toContain("Embedding API key is required");
    expect(embeddingRow(host, "OpenAI").textContent).not.toContain("Optional");
    setLabeledInput(embeddingRow(host, "OpenAI"), "Embedding API key", "test-only-secret");
    expect(key.getAttribute("aria-invalid")).toBe("false");
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector('[aria-labelledby="onboarding-step-review"]')?.hasAttribute("hidden")).toBe(false);
    expect(operations.prepareProvider).not.toHaveBeenCalled();
  });

  test("validates an independent embedding endpoint before sending it to Core", async () => {
    const { host, operations } = await mount(state({ ollamaDefaultConnectionAvailable: false }));
    buttonByLabel(document.body, "Next: Embeddings").click();
    setLabeledInput(embeddingRow(host, "Ollama"), "Ollama base URL", "file:///tmp/models");
    buttonByLabel(document.body, "Fetch embedding models from Ollama").click();
    expect(embeddingRow(host, "Ollama").textContent).toContain("HTTP or HTTPS URL");
    expect(operations.prepareProvider).not.toHaveBeenCalled();
  });

  test("saves an additional embedding profile while applying both initial defaults once", async () => {
    const createEmbeddingTargetPreset = vi.fn<OnboardingOperations["createEmbeddingTargetPreset"]>().mockResolvedValue(savedEmbedding);
    const { host, operations, configured } = await mount(state(), {
      applyOnboarding: vi.fn().mockResolvedValue(result), createEmbeddingTargetPreset,
    });
    buttonByLabel(document.body, "Next: Embeddings").click(); embeddingChoice(host, "openai").click();
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector(".onboarding__review-table")?.textContent).toContain("Default embedding modelOllama (nomic-embed-text)");
    buttonByLabel(document.body, "All selected providers").click();
    expect(document.body.querySelector('table[aria-label="All selected providers"]')?.textContent)
      .toContain("OpenAI (text-embedding-3-small)");
    buttonByLabel(document.body, "Save and review permissions").click(); await waitFor(() => configured.mock.calls.length === 1);
    expect(operations.applyOnboarding).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      inference: { providerKey: "openai", modelId: "gpt-5.6", settings: {}, secretValues: {} },
      embedding: { providerKey: "ollama", modelId: "nomic-embed-text", settings: {}, secretValues: {} },
    }));
    expect(createEmbeddingTargetPreset).toHaveBeenCalledExactlyOnceWith({
      displayName: "OpenAI — text-embedding-3-small", embeddingProviderId: savedEmbedding.embeddingProviderId,
      embeddingProviderPluginId: savedEmbedding.embeddingProviderPluginId, embeddingModelId: savedEmbedding.embeddingModelId,
      signal: expect.any(AbortSignal),
    });
    expect(operations.prepareProvider).not.toHaveBeenCalled();
    expect(operations.createCompositionPreset).not.toHaveBeenCalled();
    expect(operations.setDefaultEmbeddingTargetPreset).not.toHaveBeenCalled();
  });

  test("prepares an embedding-only provider once and saves its exact model", async () => {
    const { host, operations, configured } = await mount(state({ openAiDefaultConnectionAvailable: false }), {
      prepareProvider: vi.fn().mockResolvedValue({ state: "prepared", providerKey: "openai", completedSteps: [], restartRequired: false }),
      applyOnboarding: vi.fn().mockResolvedValue(result), createEmbeddingTargetPreset: vi.fn().mockResolvedValue(savedEmbedding),
    });
    choice(host, "ollama").click(); choice(host, "openai").click();
    buttonByLabel(document.body, "Next: Embeddings").click(); embeddingChoice(host, "openai").click();
    setLabeledInput(embeddingRow(host, "OpenAI"), "Embedding API key", "test-only-secret");
    buttonByLabel(document.body, "Next: Review").click(); buttonByLabel(document.body, "Save and review permissions").click();
    expect(labeledControl(embeddingRow(host, "OpenAI"), "Embedding API key").value).toBe("");
    await waitFor(() => configured.mock.calls.length === 1);
    expect(operations.prepareProvider).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
      providerKey: "openai", secretValues: { api_key: "test-only-secret" },
    }));
    expect(operations.applyOnboarding).toHaveBeenCalledOnce();
    expect(operations.createEmbeddingTargetPreset).toHaveBeenCalledOnce();
    expect(operations.createCompositionPreset).not.toHaveBeenCalled();
  });

  test("reuses an existing exact embedding profile without changing its default", async () => {
    const { host, operations, configured } = await mount(state(), {
      applyOnboarding: vi.fn().mockResolvedValue(result),
      listEmbeddingTargetPresets: vi.fn().mockResolvedValue({ defaultPresetId: "embedding-profile", presets: [savedEmbedding] }),
    });
    buttonByLabel(document.body, "Next: Embeddings").click(); embeddingChoice(host, "openai").click();
    buttonByLabel(document.body, "Next: Review").click(); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(operations.createEmbeddingTargetPreset).not.toHaveBeenCalled();
    expect(operations.setDefaultEmbeddingTargetPreset).not.toHaveBeenCalled();
  });

  test("reports an uncertain additional embedding save without retrying the defaults", async () => {
    const { host, operations, configured } = await mount(state(), {
      applyOnboarding: vi.fn().mockResolvedValue(result),
      createEmbeddingTargetPreset: vi.fn().mockRejectedValue(new Error("Onboarding outcome is unknown.")),
    });
    buttonByLabel(document.body, "Next: Embeddings").click(); embeddingChoice(host, "openai").click();
    buttonByLabel(document.body, "Next: Review").click(); buttonByLabel(document.body, "Save and review permissions").click();
    await waitFor(() => document.body.textContent?.includes("Initial defaults were saved"));
    expect(document.body.textContent).toContain("outcome is unknown");
    expect(operations.applyOnboarding).toHaveBeenCalledOnce();
    expect(operations.createEmbeddingTargetPreset).toHaveBeenCalledOnce();
    expect(configured).not.toHaveBeenCalled();
  });
});

type EmbeddingCatalog = Awaited<ReturnType<AgenticViewOperations["listEmbeddingModelOptions"]>>;
function embeddingCatalog(key: string, modelId: string): EmbeddingCatalog {
  const providerId = `ai.branespace.provider.${key}.embedding`;
  return {
    state: "ready", reason: null, requestedProviderId: providerId, providerId,
    providerPluginId: `ai.branespace.provider.${key}`, capabilityName: "model.embed",
    providerClass: key === "ollama" ? "local_runtime" : "cloud_api",
    dataEgressClass: key === "ollama" ? "local_process" : "external_provider",
    connectionTypeId: `ai.branespace.provider.${key}.connection.runtime`, providerArtifactDigest: `sha256:${"e".repeat(64)}`,
    options: [{ modelId, availability: "available", dimensions: 768, vectorSpaceDigest: `sha256:${"d".repeat(64)}` }],
  };
}

describe("embedding model discovery", () => {
  test("shows preparation progress in the embedding row and points to the shared connection after failure", async () => {
    const preparation = deferred<Awaited<ReturnType<OnboardingOperations["prepareProvider"]>>>();
    const { host, operations } = await mount(state({ openAiDefaultConnectionAvailable: false }), {
      prepareProvider: vi.fn().mockReturnValue(preparation.promise),
    });
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "test-only-secret");
    buttonByLabel(document.body, "Next: Embeddings").click(); selectEmbeddingOnly(host, "openai");
    const fetch = buttonByLabel(document.body, "Fetch embedding models from OpenAI");
    fetch.click();
    expect(fetch.getAttribute("aria-busy")).toBe("true");
    expect(fetch.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("");
    preparation.reject(new Error("reflected test-only-secret"));
    await waitFor(() => !fetch.disabled);
    expect(document.body.textContent).not.toContain("test-only-secret");
    expect(document.body.textContent).toContain("Branespace could not confirm the provider connection.");
    fetch.click();
    expect(document.body.textContent).toContain("Review the Inference step before continuing");
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector('[aria-labelledby="onboarding-step-embedding"]')?.hasAttribute("hidden")).toBe(false);
    expect(operations.prepareProvider).toHaveBeenCalledOnce();
  });

  test("fetches independent catalogs with a spinner only in the active row and clears it on failure", async () => {
    const local = deferred<EmbeddingCatalog>(); const cloud = deferred<EmbeddingCatalog>();
    const listEmbeddingModelOptions = vi.fn<AgenticViewOperations["listEmbeddingModelOptions"]>()
      .mockReturnValueOnce(local.promise).mockReturnValueOnce(cloud.promise)
      .mockRejectedValueOnce(new Error("Embedding catalog unavailable."));
    const { host } = await mount(state(), {}, agenticHost({ listEmbeddingModelOptions }));
    await waitFor(() => !buttonByLabel(document.body, "Next: Embeddings").disabled);
    buttonByLabel(document.body, "Next: Embeddings").click();
    expect(listEmbeddingModelOptions).not.toHaveBeenCalled();
    buttonByLabel(host, "Fetch embedding models from Ollama").click();
    await waitFor(() => listEmbeddingModelOptions.mock.calls.length === 1);
    const localButton = buttonByLabel(document.body, "Fetch embedding models from Ollama");
    expect(localButton.getAttribute("aria-busy")).toBe("true");
    expect(localButton.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(buttonByLabel(document.body, "Fetch inference models from OpenAI").getAttribute("aria-busy")).toBe("false");
    local.resolve(embeddingCatalog("ollama", "nomic-embed-text"));
    await waitFor(() => !localButton.disabled);
    embeddingChoice(host, "openai").click();
    await waitFor(() => listEmbeddingModelOptions.mock.calls.length === 2);
    const cloudButton = buttonByLabel(document.body, "Fetch embedding models from OpenAI");
    expect(cloudButton.getAttribute("aria-busy")).toBe("true");
    expect(localButton.querySelector(".ui-async-button__spinner")).toBeNull();
    cloud.resolve(embeddingCatalog("openai", "text-embedding-3-small"));
    await waitFor(() => !cloudButton.disabled);
    expect(labeledControl(embeddingRow(host, "Ollama"), "Embedding model ID").value).toBe("nomic-embed-text");
    expect(labeledControl(embeddingRow(host, "OpenAI"), "Embedding model ID").value).toBe("text-embedding-3-small");
    expect(listEmbeddingModelOptions.mock.calls.map(([id]) => id)).toEqual([
      "ai.branespace.provider.ollama.embedding", "ai.branespace.provider.openai.embedding",
    ]);
    expect(document.body.querySelector(".onboarding__vector-space")).toBeNull();
    const about = buttonByLabel(document.body, "About embedding models for Ollama");
    about.focus();
    const tooltip = document.getElementById(about.getAttribute("aria-describedby")!);
    expect(tooltip?.textContent).toContain("Selected vector space: sha256:");
    cloudButton.click();
    await waitFor(() => document.body.textContent?.includes("Embedding catalog unavailable."));
    expect(cloudButton.getAttribute("aria-busy")).toBe("false");
    expect(cloudButton.querySelector(".ui-async-button__spinner")).toBeNull();
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(listEmbeddingModelOptions).toHaveBeenCalledTimes(3);
  });

  test("blocks a stale local model when the fetched catalog has no installed embedding models", async () => {
    const listEmbeddingModelOptions = vi.fn<AgenticViewOperations["listEmbeddingModelOptions"]>()
      .mockResolvedValue({ ...embeddingCatalog("ollama", "unused"), options: [] });
    const { host } = await mount(state(), {}, agenticHost({ listEmbeddingModelOptions }));
    await waitFor(() => !buttonByLabel(document.body, "Next: Embeddings").disabled);
    buttonByLabel(document.body, "Next: Embeddings").click();
    buttonByLabel(host, "Fetch embedding models from Ollama").click();
    await waitFor(() => !buttonByLabel(document.body, "Next: Review").disabled);
    expect(document.body.textContent).toContain("Install an embedding model, then fetch models again.");
    buttonByLabel(document.body, "Next: Review").click();
    expect(document.body.querySelector('[aria-labelledby="onboarding-step-embedding"]')?.hasAttribute("hidden")).toBe(false);
    expect(embeddingRow(host, "Ollama").textContent).toContain("confirmed compatible with this provider");
    expect(labeledControl(embeddingRow(host, "Ollama"), "Embedding model ID").getAttribute("aria-invalid")).toBe("true");
  });

  test("completes OpenAI inference and embedding onboarding with real schema defaults without demanding the API key twice", async () => {
    let openAiSaved = false;
    const openAiSchema = {
      type: "object",
      additionalProperties: false,
      properties: {
        organization_id: { type: "string", title: "Organization ID" },
        web_search_action_budget: { type: "integer", minimum: 1, maximum: 32, default: 8, title: "Web search action budget", description: "Requested searches per invocation." },
        reasoning_effort: { type: "string", title: "Reasoning effort", enum: ["default", "none", "minimal", "low", "medium", "high", "xhigh", "max"], default: "default" },
      },
      required: [],
    };
    const currentSnapshot = (): OnboardingSnapshot => {
      const base = onboardingSnapshot({ openAiDefaultConnectionAvailable: openAiSaved, ollamaDefaultConnectionAvailable: false });
      return {
        ...base, ollamaCliAvailable: false, suggestedEmbeddingProviderKey: base.suggestedInferenceProviderKey,
        providers: base.providers.map((item) => item.providerKey === "openai"
          ? { ...item, connectionSettingsSchema: openAiSchema, runtimeLoaded: openAiSaved, suggestedModelIds: ["gpt-5.6", "gpt-5.5"], suggestedEmbeddingModelIds: ["text-embedding-3-small"] }
          : { ...item, runtimeLoaded: false, suggestedModelIds: [], suggestedEmbeddingModelIds: [] }),
      };
    };
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>(async (input) => {
      expect(input.secretValues).toEqual({ api_key: "sk-live-secret-canary" });
      expect(input.settings).toEqual({ web_search_action_budget: 8, reasoning_effort: "default" });
      openAiSaved = true;
      return { state: "prepared", providerKey: input.providerKey, completedSteps: ["connection:conn_openai"], restartRequired: false };
    });
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>(async (input) => {
      expect(input).toMatchObject({
        inference: { providerKey: "openai", modelId: "gpt-6.2-astra", settings: {}, secretValues: {} },
        embedding: { providerKey: "openai", modelId: "text-embedding-3-small", settings: {}, secretValues: {} },
      });
      return result;
    });
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(async (providerId) => ({
      state: "ready", reason: null, requestedProviderId: providerId, providerId,
      providerPluginId: "ai.branespace.provider.openai", capabilityName: "model.infer",
      providerClass: "cloud_api", dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account", providerArtifactDigest: `sha256:${"b".repeat(64)}`,
      models: [{ modelId: "gpt-6.2-astra", classification: "recommended", ownedBy: "openai", createdAt: 1 }],
    }));
    const listEmbeddingModelOptions = vi.fn<AgenticViewOperations["listEmbeddingModelOptions"]>(async () =>
      embeddingCatalog("openai", "text-embedding-3-small"));
    const { host, configured } = await mount(currentSnapshot(), {
      inspectOnboarding: vi.fn(async () => currentSnapshot()),
      prepareProvider,
      applyOnboarding,
    }, agenticHost({ listProviderAccountModels: accountModels, listEmbeddingModelOptions }));

    setLabeledInput(row(host, "OpenAI"), "Inference API key", "sk-live-secret-canary");
    buttonByLabel(host, "Fetch inference models from OpenAI").click();
    await waitFor(() => accountModels.mock.calls.length === 1 && !buttonByLabel(host, "Fetch inference models from OpenAI").disabled);
    expect(labeledControl(row(host, "OpenAI"), "Inference model ID").value).toBe("gpt-6.2-astra");
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").getAttribute("placeholder")).toContain("reuse the saved credential");
    const help = buttonByLabel(row(host, "OpenAI"), "About Web search action budget");
    expect(document.getElementById(help.getAttribute("aria-describedby")!)?.textContent).toBe("Requested searches per invocation.");
    expect(row(host, "OpenAI").textContent).not.toContain("API key is required");

    buttonByLabel(host, "Next: Embeddings").click();
    expect(listEmbeddingModelOptions).not.toHaveBeenCalled();
    buttonByLabel(host, "Fetch embedding models from OpenAI").click();
    await waitFor(() => listEmbeddingModelOptions.mock.calls.length === 1);
    expect(embeddingChoice(host, "openai").checked).toBe(true);
    expect(embeddingChoice(host, "ollama").checked).toBe(false);
    expect(embeddingRow(host, "OpenAI").textContent).toContain("Connection from inference");
    expect(host.textContent).not.toContain("API key is required");

    await waitFor(() => !buttonByLabel(host, "Next: Review").disabled);
    buttonByLabel(host, "Next: Review").click();
    expect(host.textContent).toContain("gpt-6.2-astra");
    expect(host.textContent).toContain("text-embedding-3-small");
    buttonByLabel(host, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(host.textContent).not.toContain("sk-live-secret-canary");
  });

  test("acknowledges committed connections on partial apply failure and surfaces closed rejection and HTTP status reasons", async () => {
    let openAiSaved = false;
    const openAiSchema = {
      type: "object",
      properties: {
        organization_id: { type: "string", title: "Organization ID" },
        web_search_action_budget: { type: "integer", default: 8, title: "Web search action budget" },
        reasoning_effort: { type: "string", enum: ["default", "low", "high"], default: "default", title: "Reasoning effort" },
      },
    };
    const currentSnapshot = (): OnboardingSnapshot => {
      const base = onboardingSnapshot({ openAiDefaultConnectionAvailable: openAiSaved, ollamaDefaultConnectionAvailable: false });
      return {
        ...base, ollamaCliAvailable: false, suggestedEmbeddingProviderKey: base.suggestedInferenceProviderKey,
        providers: base.providers.map((item) => item.providerKey === "openai"
          ? { ...item, connectionSettingsSchema: openAiSchema }
          : { ...item, suggestedModelIds: [], suggestedEmbeddingModelIds: [] }),
      };
    };
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>()
      .mockImplementationOnce(async () => {
        openAiSaved = true;
        throw new OnboardingCommandRejectedError("managed_sequential_preset_unavailable", ["connection:conn_openai"], []);
      })
      .mockRejectedValueOnce(new ApiClientError("The local branespace node returned HTTP 503.", "http", 503))
      .mockRejectedValueOnce(new ApiClientError("The local branespace node returned HTTP 401.", "http", 401))
      .mockResolvedValueOnce(result);
    const { host, configured } = await mount(currentSnapshot(), {
      inspectOnboarding: vi.fn(async () => currentSnapshot()),
      applyOnboarding,
    });
    setLabeledInput(row(host, "OpenAI"), "Inference API key", "sk-partial-apply-canary");
    buttonByLabel(host, "Next: Embeddings").click();
    buttonByLabel(host, "Next: Review").click();

    const save = () => buttonByLabel(host, "Save and review permissions");
    save().click();
    await waitFor(() => host.textContent?.includes("The default Agent profile was customized or could not be updated automatically."));
    expect(host.textContent).not.toContain("sk-partial-apply-canary");
    expect(save().disabled).toBe(false);

    save().click();
    await waitFor(() => host.textContent?.includes("Onboarding outcome is unknown. Check the saved setup before submitting another change."));
    expect(save().disabled).toBe(false);

    save().click();
    await waitFor(() => host.textContent?.includes("Browser command authority expired or was replaced."));
    expect(save().disabled).toBe(false);

    save().click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(applyOnboarding.mock.calls[1]?.[0].inference).toMatchObject({ settings: {}, secretValues: {} });
  });

  test("adopts an embedding draft secret into the shared connection when the same provider is later checked on inference", async () => {
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>().mockResolvedValue(result);
    const { host, configured } = await mount(state({ openAiDefaultConnectionAvailable: false }), { applyOnboarding });
    choice(host, "ollama").click();
    choice(host, "openai").click();
    buttonByLabel(host, "Next: Embeddings").click();
    selectEmbeddingOnly(host, "openai");
    setLabeledInput(embeddingRow(host, "OpenAI"), "Embedding API key", "sk-adopted-secret");

    buttonByLabel(host, "Back").click();
    choice(host, "openai").click();
    choice(host, "ollama").click();
    expect(labeledControl(row(host, "OpenAI"), "Inference API key").value).toBe("sk-adopted-secret");
    buttonByLabel(host, "Next: Embeddings").click();
    expect(embeddingRow(host, "OpenAI").textContent).toContain("Connection from inference");
    buttonByLabel(host, "Next: Review").click();
    buttonByLabel(host, "Save and review permissions").click();
    await waitFor(() => configured.mock.calls.length === 1);
    expect(applyOnboarding).toHaveBeenCalledWith(expect.objectContaining({
      inference: expect.objectContaining({ providerKey: "openai", secretValues: { api_key: "sk-adopted-secret" } }),
    }));
  });
});
