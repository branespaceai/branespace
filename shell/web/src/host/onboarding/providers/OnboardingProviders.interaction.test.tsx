import { render } from "solid-js/web";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import type {
  AgenticHostOperations,
  AgenticViewOperations,
  ModelProviderAccountCatalog,
} from "../../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingProviderPreparationResult,
  OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";
import { OnboardingWizard } from "../wizard/OnboardingWizard";
import {
  activeDisposers,
  advanceWizard,
  agenticHost,
  buttonByLabel,
  deferred,
  jsonResponse,
  labeledControl,
  labeledValue,
  onboardingOperations,
  onboardingSnapshot,
  pluginProjection,
  selectInferenceOnly,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "../wizard/onboarding.test.fixture";

describe("OnboardingWizard mixed-provider composition", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    document.body.replaceChildren();
    vi.stubGlobal(
      "fetch",
      vi.fn<typeof fetch>(async (input) =>
        jsonResponse(pluginProjection(String(input))),
      ),
    );
  });

  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) dispose();
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("shows progress only in the fetching provider's button and clears it after success or failure", async () => {
    const discovery = deferred<ModelProviderAccountCatalog>();
    const accountModels = vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockReturnValue(discovery.promise);
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          openRequest={1}
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot, state: "configured", hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
              suggestedInferenceProviderKey: null, suggestedEmbeddingProviderKey: null,
              defaultInference: { presetId: "chat", providerKey: chat.providerKey, providerId: chat.modelProviderId!,
                providerPluginId: chat.pluginId, modelId: chat.suggestedModelIds[0]! },
              defaultEmbedding: { presetId: "vectors", providerKey: vectors.providerKey, providerId: vectors.embeddingProviderId!,
                providerPluginId: vectors.pluginId, modelId: vectors.suggestedEmbeddingModelIds[0]! },
            }),
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
            listEmbeddingModelOptions: embeddingModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
            listEmbeddingModelOptions: embeddingModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const snapshot = onboardingSnapshot();
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot,
              providers: snapshot.providers.map((provider) => ({ ...provider, suggestedModelIds: [] })),
            }),
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
            listModelOptions: staticModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding,
            prepareProvider,
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding,
            prepareProvider,
          })}
          agenticHost={agenticHost({})}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
        options: [{ modelId: "llama3.2", availability: "available" }],
      }),
    );
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding,
            prepareProvider,
          })}
          agenticHost={agenticHost({ listModelOptions })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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

  test("explains an empty Ollama inference catalog instead of showing a blank field", async () => {
    const listModelOptions = vi.fn<AgenticViewOperations["listModelOptions"]>(
      async (providerId) => ({
        state: "ready",
        reason: null,
        requestedProviderId: providerId,
        providerId,
        providerPluginId:
          providerId === "ai.branespace.provider.ollama.local"
            ? "ai.branespace.provider.ollama"
            : "ai.branespace.provider.openai",
        capabilityName: "model.infer",
        providerClass:
          providerId === "ai.branespace.provider.ollama.local"
            ? "local_runtime"
            : "cloud_api",
        dataEgressClass:
          providerId === "ai.branespace.provider.ollama.local"
            ? "local_process"
            : "external_provider",
        connectionTypeId:
          providerId === "ai.branespace.provider.ollama.local"
            ? "ai.branespace.provider.ollama.connection.runtime"
            : "ai.branespace.provider.openai.connection.account",
        providerArtifactDigest: `sha256:${"e".repeat(64)}`,
        options:
          providerId === "ai.branespace.provider.ollama.local"
            ? []
            : [{ modelId: "gpt-5.6", availability: "available" }],
      }),
    );
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
          })}
          agenticHost={agenticHost({ listModelOptions })}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => host.querySelector(".onboarding__viewport")?.getAttribute("aria-busy") === "false");
    selectInferenceOnly(host, "ollama");

    await waitFor(() =>
      host.textContent?.includes(
        "Ollama reported no installed models with inference capability.",
      ),
    );
  });

  test("does not replace an existing Ollama connection with the suggestion", async () => {
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
    });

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
    const container = document.createElement("div");
    const onConfigured = vi.fn();
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding,
            applyOnboarding,
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          onConfigured={onConfigured}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
    });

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
    const container = document.createElement("div");
    document.body.append(container);
    const host = document.body;
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined as AgenticHostOperations | undefined}
          registryOperations={registryOperations()}
        />
      ),
      container,
    );
    activeDisposers.push(() => {
      disposeSolid();
      container.remove();
    });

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
