import { render } from "solid-js/web";
import { OllamaSetupPanel, ProviderSetupTable } from "./ProviderSetupTable";
import {
  describe,
  onTestFinished,
  expect,
  test,
  vi,
} from "vitest";

import type {
  AgenticViewOperations,
  ModelProviderAccountCatalog,
} from "../../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingProviderPreparationResult,
  OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";
import {
  advanceWizard,
  agenticHost,
  buttonByLabel,
  deferred,
  inferenceSelection,
  labeledControl,
  runtimeStatus,
  labeledValue,
  mountWizard,
  onboardingOperations,
  onboardingSnapshot,
  selectInferenceOnly,
  setLabeledInput,
  useOnboardingWizardTestSetup,
  waitFor,
} from "../wizard/onboarding.test.fixture";

describe("OnboardingWizard mixed-provider composition", () => {
  useOnboardingWizardTestSetup();

  const available = { modelId: "local", availability: "available",
    modelAdvice: { parameterCount: 6_000_000_000, memoryFit: "estimated" } } as const;
  const small = { ...available, modelId: "compact", modelAdvice: { parameterCount: 1_000_000_000, memoryFit: "loaded" } } as const;

  test("ranks available Agent models by size, using acceleration to break ties", () => {
    const base = onboardingSnapshot();
    const local = { ...base.providers[1]!, providerKey: "another-runtime", suggestedModelIds: ["unverified"] };
    const selection = inferenceSelection({ ...base, providers: [local] });
    const key = local.providerKey;
    selection.toggle(key, true);
    expect(selection.draft(key).modelId).toBe("");
    const accelerated = { ...available, modelId: "accelerated", modelAdvice: { parameterCount: 4_000_000_000, memoryFit: "accelerated" } } as const;
    const loaded = { ...available, modelId: "loaded", modelAdvice: { parameterCount: 9_000_000_000, memoryFit: "loaded" } } as const;
    selection.applyOptions(key, [accelerated, available]);
    expect(selection.draft(key).modelId).toBe(available.modelId);
    selection.applyOptions(key, [available, loaded, accelerated]);
    expect(selection.draft(key).modelId).toBe(loaded.modelId);
    const peer = { ...accelerated, modelAdvice: { ...accelerated.modelAdvice, parameterCount: loaded.modelAdvice.parameterCount } };
    selection.applyOptions(key, [loaded, peer, { ...peer, modelId: "tie" }]);
    expect(selection.draft(key).modelId).toBe(peer.modelId);
    selection.applyOptions(key, [available, loaded, { ...peer, availability: "unavailable" }]);
    expect(selection.draft(key).modelId).toBe(loaded.modelId);
    selection.applyOptions(key, [
      { modelId: "qwen3:4b-instruct", availability: "available" },
      { ...available, modelAdvice: { parameterCount: null, memoryFit: "loaded" } },
      { ...loaded, modelAdvice: { ...loaded.modelAdvice, memoryFit: "tight" } },
      { ...accelerated, modelAdvice: { ...accelerated.modelAdvice, memoryFit: "unknown" } },
      { ...small, modelAdvice: { parameterCount: 3_000_000_000, memoryFit: "accelerated" } },
    ]);
    expect(selection.draft(key).modelId).toBe("");
    selection.applyOptions(key, [available]);
    selection.patch(key, { settings: { base_url: "http://other.example" } });
    expect(selection.draft(key).modelId).toBe("");
    expect(selection.draft(key).options).toHaveLength(0);
    selection.applyOptions(key, [available]);
    selection.setField(key, "secret:api_key", "test-token");
    expect(selection.draft(key).modelId).toBe("");
  });

  test("offers existing discovery before review and keeps other addresses out of local downloads", () => {
    const snapshot = onboardingSnapshot({ ollamaDefaultConnectionAvailable: false });
    const selection = inferenceSelection(snapshot);
    selection.toggle("ollama", true);
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const discover = vi.fn((key: string) => selection.applyOptions(key, [available]));
    const dispose = render(() => <ProviderSetupTable selection={selection} snapshot={snapshot}
      busy={false} discoveryDisabled={() => false} discover={discover} runtimeSetup={runtimeSetup} />, document.body);
    onTestFinished(dispose);
    buttonByLabel(document, "Set up local Ollama").click();
    const panel = document.querySelector(".onboarding__runtime-setup")!;
    expect(panel.textContent).toMatch(/start Ollama.*Fetch models/i);
    expect(discover).not.toHaveBeenCalled();
    selection.patch("ollama", { settings: { base_url: "HTTP://127.0.0.1:11434/" } });
    buttonByLabel(document, "Fetch inference models from Ollama").click();
    expect(discover).toHaveBeenCalledExactlyOnceWith("ollama");
    const download = () => labeledValue(panel, "Local inference model to download");
    expect(download()).toBe(available.modelId);
    expect(buttonByLabel(panel, "Check and review setup").disabled).toBe(false);
    selection.setField("ollama", "modelId", available.modelId);
    for (const address of ["http://[::1]:11434", "http://localhost:11434", "http://127.0.0.1:11435",
      "http://127.0.0.1:11434/proxy", "http://other.example", "invalid"]) {
      selection.patch("ollama", { settings: { base_url: address } });
      expect(download()).toBe("");
      expect(selection.draft("ollama").modelId).toBe(available.modelId);
    }
    expect(discover).toHaveBeenCalledOnce();
    expect(runtimeSetup.review).not.toHaveBeenCalled();
    expect(runtimeSetup.approve).not.toHaveBeenCalled();
  });

  test("shows guidance only for the selected Agent model and keeps manual, saved and verified choices", () => {
    const snapshot = onboardingSnapshot({ ollamaDefaultConnectionAvailable: true });
    const provider = snapshot.providers.find(p => p.providerKey === "ollama")!;
    const large = available;
    const tight = { ...large, modelId: "tight", modelAdvice: { ...large.modelAdvice, memoryFit: "tight" } } as const;
    const selection = inferenceSelection(snapshot);
    selection.toggle("ollama", true);
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <ProviderSetupTable selection={selection} snapshot={snapshot}
      busy={false} discoveryDisabled={() => false} discover={() => undefined} runtimeSetup={runtimeSetup} />, document.body);
    onTestFinished(dispose);
    selection.applyOptions("ollama", [small, { ...large, availability: "unavailable" }]);
    expect(selection.draft("ollama").modelId).toBe("");
    expect(document.body.textContent).toContain("Choose a model");
    expect(document.body.textContent).toContain("limited Agent");
    expect(document.body.textContent).not.toContain("This small model");
    buttonByLabel(document, "Set up local Ollama").click();
    const suggestedDownload = () => labeledControl(document, "Local inference model to download").value;
    expect(suggestedDownload()).toBe("");
    selection.applyOptions("ollama", [small, tight, large]);
    expect(selection.draft("ollama").modelId).toBe(large.modelId);
    // The saved connection's address is unknown until explicitly configured.
    expect(suggestedDownload()).toBe("");
    selection.patch("ollama", { settings: { base_url: "http://127.0.0.1:11434" } });
    selection.applyOptions("ollama", [small, tight, large]);
    expect(suggestedDownload()).toBe(large.modelId);
    expect(document.body.textContent).toContain("Suggested for Agent");
    expect(document.body.textContent).toContain("6B parameters");
    expect(document.body.textContent).toContain("estimated");
    selection.setField("ollama", "modelId", small.modelId);
    selection.applyOptions("ollama", [large, small, tight]);
    expect(selection.draft("ollama").modelId).toBe(small.modelId);
    expect(suggestedDownload()).toBe(small.modelId);
    expect(document.body.textContent).toContain("1B parameters");
    expect(document.body.textContent?.match(/This small model may/g)).toHaveLength(1);
    setLabeledInput(document, "Local inference model to download", tight.modelId);
    expect(document.body.textContent).toContain("Memory may be tight");
    expect(document.body.textContent).toContain("This small model may");
    buttonByLabel(document, `Use ${large.modelId}`).click();
    expect(document.body.textContent).toContain("6B parameters");
    expect(document.body.textContent).not.toContain("1B parameters");
    expect(selection.draft("ollama").modelId).toBe(large.modelId);
    expect(selection.modelChosen("ollama")).toBe(true);
    selection.applyOptions("ollama", [{ ...large, modelAdvice: { ...large.modelAdvice, memoryFit: "unknown" } }]);
    expect(document.body.textContent).toContain("Memory fit is unknown");
    expect(suggestedDownload()).toBe(tight.modelId);
    expect(runtimeSetup.review).not.toHaveBeenCalled();
    selection.useVerifiedModel("ollama", tight.modelId);
    selection.applyOptions("ollama", [large, tight]);
    expect(selection.draft("ollama").modelId).toBe(tight.modelId);
    selection.setField("ollama", "modelId", "custom-variant");
    selection.applyOptions("ollama", [large, tight]);
    expect(selection.draft("ollama").modelId).toBe("custom-variant");
    expect(document.body.textContent).toContain("No size or memory estimate");
    expect(buttonByLabel(document, `Use ${large.modelId}`).disabled).toBe(false);
    selection.setField("ollama", "modelId", tight.modelId);
    selection.patch("ollama", { settings: { base_url: "http://other.example" } });
    expect(selection.modelHint("ollama")).toBe("");
    expect(selection.draft("ollama").modelId).toBe(tight.modelId);
    for (const { modelId } of [small, tight]) {
      const saved = inferenceSelection({ ...snapshot, defaultInference: { providerKey: "ollama", presetId: "prior",
        providerId: provider.modelProviderId!, providerPluginId: provider.pluginId, modelId } });
      saved.applyOptions("ollama", [large, tight]);
      expect(saved.draft("ollama").modelId).toBe(modelId);
    }
    const chat = inferenceSelection(snapshot);
    chat.applyOptions("ollama", [small, large], true);
    expect(chat.draft("ollama").modelId).toBe(small.modelId);
    const blank = inferenceSelection(snapshot);
    blank.patch("ollama", { manualModel: true });
    blank.applyOptions("ollama", [small]);
    expect(blank.draft("ollama").modelId).toBe("");
    blank.applyOptions("ollama", [small, large]);
    expect(blank.draft("ollama").modelId).toBe("");
    blank.patch("ollama", { manualModel: false });
    blank.applyOptions("ollama", [small, large]);
    expect(blank.draft("ollama").modelId).toBe(large.modelId);
    blank.patch("ollama", { manualModel: true });
    blank.applyOptions("ollama", [small]);
    expect(blank.draft("ollama").modelId).toBe(large.modelId);
    blank.setField("ollama", "modelId", "");
    blank.applyOptions("ollama", [small], true);
    expect(blank.modelChosen("ollama")).toBe(false);
    blank.applyOptions("ollama", [small, large]);
    expect(blank.draft("ollama").modelId).toBe("");
    blank.setField("ollama", "modelId", "custom:trial");
    blank.applyOptions("ollama", [large]);
    expect(blank.draft("ollama").modelId).toBe("custom:trial");
  });

  test.each(["automatic", "manual", "failed lookup"])("rechecks the %s Chat model on switching to Full setup", async source => {
    const snapshot = { ...onboardingSnapshot(), windowsSetupChoice: true, chatOnlyState: "available" as const };
    const failed = source === "failed lookup";
    const listModelOptions = vi.fn().mockResolvedValueOnce({ state: "ready", options: failed ? [available] : [small] })
      .mockResolvedValue({ state: "unavailable", options: [] });
    const host = mountWizard({
      operations: onboardingOperations({ inspectOnboarding: vi.fn().mockResolvedValue(snapshot) }),
      agenticHost: agenticHost({ listModelOptions }),
    });
    await waitFor(() => host.textContent?.includes("Chat only"));
    buttonByLabel(host, "Chat only").click();
    buttonByLabel(host, "Next: Inference").click();
    const ollama = [...host.querySelectorAll("label")].find(label => label.textContent?.trim() === "Ollama")!;
    ollama.querySelector("input")!.click();
    await waitFor(() => labeledValue(host, "Inference model ID") === (failed ? available : small).modelId);
    expect(host.textContent).not.toContain("This small model");
    if (failed) {
      buttonByLabel(host, "Fetch inference models from Ollama").click();
      await waitFor(() => host.textContent?.includes("Ollama model discovery is unavailable"));
    }
    if (source === "manual") {
      buttonByLabel(host, "Enter model ID manually").click();
      setLabeledInput(host, "Inference model ID", "");
      setLabeledInput(host, "Inference model ID", small.modelId);
    }
    buttonByLabel(host, "Back").click();
    buttonByLabel(host, "Full setup").click();
    buttonByLabel(host, "Next: Inference").click();
    expect(labeledValue(host, "Inference model ID")).toBe(source === "manual" ? small.modelId : "");
    expect(host.textContent?.includes("This small model may")).toBe(source === "manual");
    expect(listModelOptions).toHaveBeenCalledTimes(failed ? 2 : 1);
  });

  test("leaves Chat download empty without a provider suggestion", () => {
    const snapshot = onboardingSnapshot();
    const selection = inferenceSelection(snapshot);
    selection.toggle("ollama", true);
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <ProviderSetupTable single selection={selection} snapshot={snapshot}
      busy={false} discoveryDisabled={() => false} discover={() => undefined} runtimeSetup={runtimeSetup} />, document.body);
    onTestFinished(dispose);
    buttonByLabel(document, "Set up local Ollama").click();
    expect(labeledControl(document, "Local inference model to download").value).toBe("");
  });

  test.each(["missing", "installed", "ready"] as const)("reviews model download sizes when Ollama is %s", async runtime => {
    const review = runtimeStatus("review");
    const plan = { ...review.plan!, runtime_state: runtime, inference_ready: runtime === "ready",
      inference_bytes: runtime === "ready" ? 0 : 1048576 };
    const operations = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn().mockResolvedValue({ ...review, plan }), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel={plan.inference_model} embeddingModel={plan.embedding_model}
      prepare={vi.fn().mockResolvedValue(true)} useModels={vi.fn()} />, document.body);
    try {
      buttonByLabel(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("Install or prepare Ollama and models"));
      const prefix = runtime === "installed" ? "possible download · " : "";
      expect(document.body.textContent).toContain(`Inference: ${plan.inference_model} · ${prefix}${runtime === "ready" ? "already available" : "1.0 MiB"}`);
      expect(document.body.textContent).toContain(`Embeddings: ${plan.embedding_model} · ${prefix}size unavailable`);
      expect(operations.approve).not.toHaveBeenCalled();
    } finally { dispose(); }
  });

  test("drops expired suggestions and withholds an old review after editing a model", async () => {
    const operations = { inspect: vi.fn().mockResolvedValueOnce(runtimeStatus("review")).mockResolvedValue(runtimeStatus("review_expired")),
      review: vi.fn().mockRejectedValue(new Error("offline")), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      agentModels={[{ ...small, modelId: "qwen3:0.6b" }]} inferenceModel="qwen3:4b" embeddingModel="qwen3-embedding:0.6b"
      prepare={vi.fn().mockResolvedValue(true)} useModels={vi.fn()} />, document.body);
    const field = "Local inference model to download";
    try {
      await waitFor(() => labeledControl(document, field).value === "qwen3:0.6b");
      buttonByLabel(document, "Refresh setup status").click();
      await waitFor(() => labeledControl(document, field).value === "qwen3:4b");
      expect(document.body.textContent).not.toContain("This small model may");
      operations.inspect.mockResolvedValue(runtimeStatus("review"));
      buttonByLabel(document, "Refresh setup status").click();
      await waitFor(() => labeledControl(document, field).value === "qwen3:0.6b");
      expect(document.body.textContent).toContain("This small model may");
      setLabeledInput(document, field, "qwen3:4b");
      expect(document.body.textContent).not.toContain("This small model may");
      expect(document.body.textContent).not.toContain("Install or prepare Ollama and models");
      buttonByLabel(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("Ollama could not be checked"));
      setLabeledInput(document, field, "qwen3:0.6b");
      expect(document.body.textContent).not.toContain("Install or prepare Ollama and models");
      expect(operations.approve).not.toHaveBeenCalled();
    } finally { dispose(); }
  });

  test("shows progress only in the fetching provider's button and clears it after success or failure", async () => {
    const discovery = deferred<ModelProviderAccountCatalog>();
    const accountModels = vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockReturnValue(discovery.promise);
    const host = mountWizard({
      operations: onboardingOperations(),
      agenticHost: agenticHost({ listProviderAccountModels: accountModels }),
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    expect(accountModels).not.toHaveBeenCalled();
    buttonByLabel(host, "Fetch inference models from OpenAI").click();
    await waitFor(() => accountModels.mock.calls.length === 1);
    const fetchButton = buttonByLabel(host, "Fetch inference models from OpenAI");
    expect(fetchButton.textContent?.trim()).toBe("Fetch models");
    expect(fetchButton.getAttribute("aria-busy")).toBe("true");
    expect(fetchButton.disabled).toBe(true);
    expect(fetchButton.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");

    discovery.resolve({
      state: "ready",
      reason: null,
      requestedProviderId: "ai.branespace.provider.openai.default",
      providerId: "ai.branespace.provider.openai.default",
      providerPluginId: "ai.branespace.provider.openai",
      capabilityName: "model.infer",
      providerClass: "cloud_api",
      dataEgressClass: "external_provider",
      connectionTypeId: "ai.branespace.provider.openai.connection.account",
      providerArtifactDigest: `sha256:${"b".repeat(64)}`,
      models: [
        {
          modelId: "gpt-5.6",
          classification: "recommended",
          ownedBy: "openai",
          createdAt: 1,
        },
      ],
    });
    await waitFor(
      () => fetchButton.getAttribute("aria-busy") === "false",
    );
    expect(fetchButton.querySelector(".ui-async-button__spinner")).toBeNull();
    expect(fetchButton.disabled).toBe(false);
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");

    host.querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
    await waitFor(() => !fetchButton.disabled);
    const ollamaButton = buttonByLabel(host, "Fetch inference models from Ollama");
    const retry = deferred<ModelProviderAccountCatalog>();
    accountModels.mockReturnValueOnce(retry.promise);
    fetchButton.click();
    expect(fetchButton.getAttribute("aria-busy")).toBe("true");
    expect(fetchButton.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(ollamaButton.getAttribute("aria-busy")).toBe("false");
    expect(ollamaButton.querySelector(".ui-async-button__spinner")).toBeNull();
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    fetchButton.click();
    expect(accountModels.mock.calls.filter(([id]) => id === "ai.branespace.provider.openai.default")).toHaveLength(2);
    expect(accountModels.mock.calls.filter(([id]) => id === "ai.branespace.provider.ollama.local")).toHaveLength(1);
    retry.reject(new Error("Account catalog unavailable."));
    await waitFor(() => !fetchButton.disabled);
    expect(host.textContent).toContain("Check your connection settings and credentials for OpenAI");
    expect(fetchButton.getAttribute("aria-busy")).toBe("false");
    expect(fetchButton.querySelector(".ui-async-button__spinner")).toBeNull();
  });

  test("automatically renders saved provider-backed selectors on their visible steps", async () => {
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"b".repeat(64)}`,
        models: [
          {
            modelId: "gpt-5.6",
            classification: "recommended",
            ownedBy: "openai",
            createdAt: 2,
          },
          {
            modelId: "gpt-5.5",
            classification: "adapter_supported",
            ownedBy: "openai",
            createdAt: 1,
          },
          {
            modelId: "text-embedding-3-small",
            classification: "account_available",
            ownedBy: "openai",
            createdAt: 1,
          },
        ],
      }),
    );
    const embeddingModels = vi.fn<AgenticViewOperations["listEmbeddingModelOptions"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.ollama",
        capabilityName: "model.embed",
        providerClass: "local_runtime",
        dataEgressClass: "local_process",
        connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
        providerArtifactDigest: `sha256:${"c".repeat(64)}`,
        options: [
          {
            modelId: "pplx-embed-context-v1-4B",
            availability: "available",
            vectorSpaceDigest: `sha256:${"d".repeat(64)}`,
            dimensions: 4_096,
          },
        ],
      }),
    );
    const snapshot = onboardingSnapshot();
    const chat = snapshot.providers[0]!, vectors = snapshot.providers[1]!;
    const host = mountWizard({
      openRequest: 1,
      operations: onboardingOperations({
        inspectOnboarding: vi.fn().mockResolvedValue({
          ...snapshot, state: "configured", hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
          suggestedInferenceProviderKey: null, suggestedEmbeddingProviderKey: null,
          defaultInference: { presetId: "chat", providerKey: chat.providerKey, providerId: chat.modelProviderId!,
            providerPluginId: chat.pluginId, modelId: chat.suggestedModelIds[0]! },
          defaultEmbedding: { presetId: "vectors", providerKey: vectors.providerKey, providerId: vectors.embeddingProviderId!,
            providerPluginId: vectors.pluginId, modelId: vectors.suggestedEmbeddingModelIds[0]! },
        }),
      }),
      agenticHost: agenticHost({
        listProviderAccountModels: accountModels,
        listEmbeddingModelOptions: embeddingModels,
      }),
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => accountModels.mock.calls.length === 1);
    await waitFor(
      () => host.querySelector(".onboarding__viewport")?.getAttribute("aria-busy") === "false",
    );
    expect(embeddingModels).not.toHaveBeenCalled();
    buttonByLabel(host, "Next: Embeddings").click();
    await waitFor(() => embeddingModels.mock.calls.length === 1);
    expect(labeledControl(host, "Inference model ID").getAttribute("role")).toBe("combobox");
    expect(labeledControl(host, "Embedding model ID").getAttribute("role")).toBe("combobox");
    expect(labeledValue(host, "Inference model ID")).toBe("gpt-5.6");
    expect(labeledValue(host, "Embedding model ID")).toBe(
      "pplx-embed-context-v1-4B",
    );
    const embeddingField = labeledControl(host, "Embedding model ID").closest(
      ".onboarding__provider-model",
    );
    const embeddingDiscovery = embeddingField?.querySelector<HTMLButtonElement>(
      'button[aria-label="Fetch embedding models from Ollama"]',
    );
    if (embeddingDiscovery === null || embeddingDiscovery === undefined) {
      throw new Error("Missing compact embedding model discovery action.");
    }
    expect(embeddingDiscovery.textContent?.trim()).toBe("Fetch models");
    expect(embeddingDiscovery.closest("label")).toBeNull();
    expect(embeddingField?.contains(embeddingDiscovery)).toBe(true);
    buttonByLabel(host, "Back").click();
    buttonByLabel(host, "Show inference models").click();
    expect(host.textContent).toContain("compatibility unconfirmed");
    const unconfirmed = [...host.querySelectorAll('[role="option"]')]
      .find((option) => option.textContent?.includes("compatibility unconfirmed"));
    expect(unconfirmed).toBeDefined();
    expect(unconfirmed?.getAttribute("aria-disabled")).not.toBe("true");
  });

  test("does not leak hidden embedding discovery failures into inference", async () => {
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"b".repeat(64)}`,
        models: [
          {
            modelId: "gpt-5.6-sol",
            classification: "recommended",
            ownedBy: "openai",
            createdAt: 1,
          },
        ],
      }),
    );
    const embeddingModels = vi
      .fn<AgenticViewOperations["listEmbeddingModelOptions"]>()
      .mockRejectedValue(
        new Error("The local branespace node returned HTTP 422."),
      );
    const host = mountWizard({
      operations: onboardingOperations(),
      agenticHost: agenticHost({
        listProviderAccountModels: accountModels,
        listEmbeddingModelOptions: embeddingModels,
      }),
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    buttonByLabel(host, "Fetch inference models from OpenAI").click();
    await waitFor(() => accountModels.mock.calls.length === 1);

    expect(embeddingModels).not.toHaveBeenCalled();
    expect(labeledControl(host, "Inference model ID").getAttribute("role")).toBe("combobox");
    expect(host.textContent).not.toContain("HTTP 422");
  });

  const catalogResults = ["suggestions", "no suggestions", "empty account"] as const;
  test.each(catalogResults)("explains inference model discovery with %s", async (scenario) => {
    const accountReady = scenario === "empty account";
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(
      async (providerId) => ({
        state: accountReady ? "ready" : "unavailable",
        reason: accountReady ? null : "The provider account catalog is unavailable.",
        requestedProviderId: providerId,
        providerId: accountReady ? providerId : null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        models: [],
      }),
    );
    const staticModels = vi.fn<AgenticViewOperations["listModelOptions"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"e".repeat(64)}`,
        options: scenario === "suggestions" ? [{ modelId: "gpt-5.6", availability: "available" }] : [],
      }),
    );
    const snapshot = onboardingSnapshot();
    const host = mountWizard({
      operations: onboardingOperations({
        inspectOnboarding: vi.fn().mockResolvedValue({
          ...snapshot,
          providers: snapshot.providers.map((provider) => ({ ...provider, suggestedModelIds: [] })),
        }),
      }),
      agenticHost: agenticHost({
        listProviderAccountModels: accountModels,
        listModelOptions: staticModels,
      }),
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    buttonByLabel(host, "Fetch inference models from OpenAI").click();
    await waitFor(() => !!host.querySelector(".onboarding__notice[role=status]"));
    expect(labeledControl(host, "Inference model ID").getAttribute("role")).toBe("combobox");
    const notice = host.querySelector(".onboarding__notice[role=status]")!.textContent;
    if (accountReady) {
      expect(staticModels).not.toHaveBeenCalled();
      expect(notice).toContain("OpenAI returned no models for this account");
    } else {
      expect(staticModels).toHaveBeenCalledOnce();
      expect(notice).toContain("Check your connection settings and credentials for OpenAI");
    }
    if (scenario === "suggestions") {
      expect(notice).toContain("Account access to the suggested models is unconfirmed");
      buttonByLabel(host, "Show inference models").click();
      expect(host.textContent).toContain("supported by adapter · account availability unconfirmed");
    } else {
      expect(notice).toContain("Enter model ID manually");
      expect(notice).not.toContain("suggested models");
    }
    expect(host.textContent).not.toContain("Setup could not continue");
  });

  test("prepares a first cloud provider before loading its account models", async () => {
    const withoutOpenAiConnection = onboardingSnapshot({
      openAiDefaultConnectionAvailable: false,
    });
    const withOpenAiConnection = onboardingSnapshot();
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(withoutOpenAiConnection)
      .mockResolvedValue(withOpenAiConnection);
    const preparation = deferred<OnboardingProviderPreparationResult>();
    const prepareProvider = vi
      .fn<OnboardingOperations["prepareProvider"]>()
      .mockReturnValue(preparation.promise);
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass: "cloud_api",
        dataEgressClass: "external_provider",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"b".repeat(64)}`,
        models: [
          {
            modelId: "gpt-5.6",
            classification: "recommended",
            ownedBy: "openai",
            createdAt: 1,
          },
        ],
      }),
    );
    const host = mountWizard({
      operations: onboardingOperations({ inspectOnboarding, prepareProvider }),
      agenticHost: agenticHost({ listProviderAccountModels: accountModels }),
    });

    await waitFor(() => host.querySelector(".onboarding")?.contains(document.activeElement));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() =>
      Array.from(host.querySelectorAll("button")).some(
        (button) =>
          button.getAttribute("aria-label") ===
          "Fetch embedding models from Ollama",
      ),
    );
    expect(accountModels).not.toHaveBeenCalled();
    const discovery = buttonByLabel(host, "Fetch inference models from OpenAI");
    expect(discovery.closest(".onboarding__provider-model")).not.toBeNull();
    expect(discovery.closest("label")).toBeNull();
    setLabeledInput(host, "Inference API key", "not-a-real-key");
    discovery.click();

    await waitFor(() => prepareProvider.mock.calls.length === 1);
    expect(discovery.getAttribute("aria-busy")).toBe("true");
    expect(discovery.querySelector(".ui-async-button__spinner")).not.toBeNull();
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(buttonByLabel(host, "Close").disabled).toBe(true);
    preparation.resolve({
      state: "prepared",
      providerKey: "openai",
      completedSteps: [],
      restartRequired: false,
    });
    await waitFor(() => accountModels.mock.calls.length === 1);
    expect(prepareProvider).toHaveBeenCalledWith({
      providerKey: "openai",
      settings: {},
      secretValues: { api_key: "not-a-real-key" },
    });
    expect(prepareProvider.mock.invocationCallOrder[0]).toBeLessThan(
      accountModels.mock.invocationCallOrder[0] ?? Number.MAX_SAFE_INTEGER,
    );
    expect(labeledControl(host, "Inference model ID").getAttribute("role")).toBe("combobox");
    await waitFor(() => buttonByLabel(host, "Fetch inference models from OpenAI").getAttribute("aria-busy") === "false");
    const preparedDiscovery = buttonByLabel(host, "Fetch inference models from OpenAI");
    expect(preparedDiscovery.textContent?.trim()).toBe("Fetch models");
    expect(preparedDiscovery.querySelector(".ui-async-button__spinner")).toBeNull();
    expect(host.textContent).not.toContain("not-a-real-key");
  });

  test("prefills the standard loopback URL for a new Ollama connection", async () => {
    const withoutConnections = onboardingSnapshot({
      openAiDefaultConnectionAvailable: false,
      ollamaDefaultConnectionAvailable: false,
    });
    const withOllamaConnection = onboardingSnapshot({
      openAiDefaultConnectionAvailable: false,
    });
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(withoutConnections)
      .mockResolvedValue(withOllamaConnection);
    const prepareProvider = vi
      .fn<OnboardingOperations["prepareProvider"]>()
      .mockResolvedValue({
        state: "prepared",
        providerKey: "ollama",
        completedSteps: [],
        restartRequired: false,
      });
    const host = mountWizard({
      operations: onboardingOperations({ inspectOnboarding, prepareProvider }),
      agenticHost: agenticHost({}),
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    const embedding = host.querySelector('[aria-label="Ollama embedding options"]')!;
    expect(labeledValue(embedding, "Ollama base URL")).toBe("http://127.0.0.1:11434");

    selectInferenceOnly(host, "ollama");
    await waitFor(
      () => labeledValue(host, "Ollama base URL") === "http://127.0.0.1:11434",
    );
    expect(labeledControl(host, "Ollama base URL").required).toBe(false);

    buttonByLabel(host, "Fetch inference models from Ollama").click();

    await waitFor(() => prepareProvider.mock.calls.length === 1);
    expect(prepareProvider).toHaveBeenCalledWith({
      providerKey: "ollama",
      settings: { base_url: "http://127.0.0.1:11434" },
      secretValues: {},
    });
  });

  test("prepares a fresh Ollama runtime and discovers models without restart", async () => {
    const base = onboardingSnapshot({
      ollamaDefaultConnectionAvailable: false,
    });
    const fresh: OnboardingSnapshot = {
      ...base,
      providers: base.providers.map((provider) =>
        provider.providerKey === "ollama"
          ? {
              ...provider,
              installed: false,
              enabled: false,
              activated: false,
              runtimeLoaded: false,
            }
          : provider,
      ),
    };
    const prepared: OnboardingSnapshot = {
      ...fresh,
      restartRequired: false,
      providers: fresh.providers.map((provider) =>
        provider.providerKey === "ollama"
          ? {
              ...provider,
              installed: true,
              enabled: true,
              activated: true,
              runtimeLoaded: true,
              connectionConfigured: true,
              defaultConnectionAvailable: true,
            }
          : provider,
      ),
    };
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(fresh)
      .mockResolvedValue(prepared);
    const prepareProvider = vi
      .fn<OnboardingOperations["prepareProvider"]>()
      .mockResolvedValue({
        state: "prepared",
        providerKey: "ollama",
        completedSteps: [
          "plugin:ai.branespace.provider.ollama:activated",
        ],
        restartRequired: false,
      });
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId: "ai.branespace.provider.ollama",
        capabilityName: "model.infer",
        providerClass: "local_runtime",
        dataEgressClass: "local_process",
        connectionTypeId:
          "ai.branespace.provider.ollama.connection.runtime",
        providerArtifactDigest: `sha256:${"e".repeat(64)}`,
        options: [{ ...available, modelId: "llama3.2" }],
      }),
    );
    const host = mountWizard({
      operations: onboardingOperations({ inspectOnboarding, prepareProvider }),
      agenticHost: agenticHost({ listModelOptions }),
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    selectInferenceOnly(host, "ollama");
    const prepare = buttonByLabel(
      host,
      "Fetch inference models from Ollama",
    );
    expect(prepare.disabled).toBe(false);
    prepare.click();

    await waitFor(() => prepareProvider.mock.calls.length === 1);
    await waitFor(() =>
      listModelOptions.mock.calls.some(
        ([providerId]) =>
          providerId === "ai.branespace.provider.ollama.local",
      ),
    );
    expect(prepareProvider).toHaveBeenCalledWith({
      providerKey: "ollama",
      settings: { base_url: "http://127.0.0.1:11434" },
      secretValues: {},
    });
    expect(host.textContent).not.toContain("restart branespace serve");
    expect(listModelOptions).toHaveBeenCalledWith(
      "ai.branespace.provider.ollama.local",
      expect.anything(),
    );
    expect(labeledValue(host, "Inference model ID")).toBe("llama3.2");
  });

  test.each(["account", "fallback", "refresh", "failed refresh"])("clears stale suggestions and explains the Ollama %s result", async source => {
    const id = "ai.branespace.provider.ollama.local";
    const local = {
      state: "ready", reason: null, requestedProviderId: id, providerId: id,
      providerPluginId: "ai.branespace.provider.ollama", capabilityName: "model.infer", providerClass: "local_runtime",
      dataEgressClass: "local_process", connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
      providerArtifactDigest: `sha256:${"e".repeat(64)}`,
    } as const;
    const listModelOptions = vi.fn().mockResolvedValue({ ...local, options: [] });
    const refresh = source.endsWith("refresh");
    if (refresh) listModelOptions.mockResolvedValueOnce({ ...local, options: [available] });
    if (source === "failed refresh") listModelOptions.mockResolvedValueOnce({ state: "unavailable", options: [] });
    const host = mountWizard({
      operations: onboardingOperations(),
      agenticHost: agenticHost({ listModelOptions, listProviderAccountModels: source === "account"
        ? vi.fn().mockResolvedValue({ ...local, models: [] }) : undefined }),
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => host.querySelector(".onboarding__viewport")?.getAttribute("aria-busy") === "false");
    selectInferenceOnly(host, "ollama");

    if (refresh) {
      await waitFor(() => labeledValue(host, "Inference model ID") === available.modelId);
      buttonByLabel(host, "Fetch inference models from Ollama").click();
    }
    await waitFor(() => host.textContent?.includes(source === "failed refresh" ? "Ollama model discovery is unavailable"
      : "Ollama reported no installed models with inference capability."));
    expect(listModelOptions).toHaveBeenCalledTimes(source === "account" ? 0 : refresh ? 2 : 1);
    expect(labeledValue(host, "Inference model ID")).toBe("");
    const step = host.querySelector('[aria-labelledby="onboarding-step-inference"]:not([hidden])')!;
    expect(step.textContent).toContain("Fetch models");
    expect(step.textContent).toContain("start Ollama");
    expect(step.textContent).not.toContain("Set up local Ollama");
    buttonByLabel(host, "Next: Embeddings").click();
    expect(step.hasAttribute("hidden")).toBe(false);
    expect(step.textContent).toContain("Choose an exact inference model before continuing.");
  });

  test("does not replace an existing Ollama connection with the suggestion", async () => {
    const host = mountWizard({ operations: onboardingOperations() });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    selectInferenceOnly(host, "ollama");

    await waitFor(() => host.textContent?.includes("Ollama base URL"));
    expect(labeledValue(host, "Ollama base URL")).toBe("");
    expect(labeledControl(host, "Ollama base URL").getAttribute("placeholder")).toBe("Default: http://127.0.0.1:11434");
    expect(host.textContent).toContain("Unchanged settings reuse the saved connection.");
  });

  test("shows explicit restart recovery only when bounded expansion is unavailable", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "repair_required",
      readinessBlockers: [
        {
          pluginId: "ai.branespace.core.agentic_engine",
          phase: "runtime",
          code: "runtime_not_loaded",
        },
      ],
      restartRequired: true,
    };
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(onboardingSnapshot())
      .mockResolvedValueOnce(configured);
    const applyResult: OnboardingApplyResult = {
      state: "configured",
      completedSteps: [],
      inferencePresetId: "preset_00000000000000000000000000000001",
      embeddingPresetId:
        "embed_preset_00000000000000000000000000000001",
      restartRequired: true,
    };
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockResolvedValue(applyResult);
    const onConfigured = vi.fn();
    const host = mountWizard({
      operations: onboardingOperations({ inspectOnboarding, applyOnboarding }),
      onConfigured,
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host); buttonByLabel(host, "Save and review permissions").click();

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("selected providers could not be loaded"));
    expect(host.textContent).toContain("Restart Branespace, then review setup before continuing");
    expect(host.textContent).toContain("Inference provider");
    expect(buttonByLabel(host, "Close").disabled).toBe(false);
    expect(onConfigured).toHaveBeenCalledOnce();
    expect(onConfigured).toHaveBeenCalledWith(applyResult);
  });

  test("blocks a missing required cloud key before calling Core", async () => {
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>();
    const operations = onboardingOperations({
      inspectOnboarding: vi
        .fn<OnboardingOperations["inspectOnboarding"]>()
        .mockResolvedValue(
          onboardingSnapshot({ openAiDefaultConnectionAvailable: false }),
        ),
      applyOnboarding,
    });
    const host = mountWizard({ operations });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host, 2);

    await waitFor(() =>
      host.textContent?.includes("Inference API key is required for OpenAI."),
    );
    expect(applyOnboarding).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain(
      "Core is validating and applying the compiled onboarding plan",
    );
  });

  test("refetches ambiguous application state without replaying the command", async () => {
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValue(onboardingSnapshot());
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockRejectedValue(new Error("Onboarding outcome is unknown."));
    const operations = onboardingOperations({
      inspectOnboarding,
      applyOnboarding,
    });
    const host = mountWizard({ operations });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host); buttonByLabel(host, "Save and review permissions").click();

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() =>
      host.textContent?.includes("Onboarding outcome is unknown."),
    );
    expect(applyOnboarding).toHaveBeenCalledTimes(1);
    expect(host.textContent).not.toContain(
      "Core is validating and applying the compiled onboarding plan",
    );
  });
});
