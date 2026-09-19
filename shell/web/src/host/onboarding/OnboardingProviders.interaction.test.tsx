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
} from "../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingProviderPreparationResult,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import { OnboardingWizard } from "./OnboardingWizard";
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
  radioByValue,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "./onboarding.test.fixture";

describe("OnboardingWizard mixed-provider composition", () => {
  beforeEach(() => {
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

  test("shows provider-specific progress while models are being fetched", async () => {
    const discovery = deferred<ModelProviderAccountCatalog>();
    const accountModels = vi
      .fn<AgenticViewOperations["listProviderAccountModels"]>()
      .mockReturnValue(discovery.promise);
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => accountModels.mock.calls.length === 1);
    expect(
      host.querySelector<HTMLElement>(".onboarding__activity")?.textContent,
    ).toBe("Fetching inference models from OpenAI…");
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
      () => labeledControl(host, "Inference model ID").tagName === "SELECT",
    );
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
  });

  test("automatically renders provider-backed selectors on their visible steps", async () => {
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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => accountModels.mock.calls.length === 1);
    await waitFor(
      () => labeledControl(host, "Inference model ID").tagName === "SELECT",
    );
    expect(embeddingModels).not.toHaveBeenCalled();
    buttonByLabel(host, "Next: Embeddings").click();
    await waitFor(() => embeddingModels.mock.calls.length === 1);
    expect(labeledControl(host, "Inference model ID").tagName).toBe("SELECT");
    expect(labeledControl(host, "Embedding model ID").tagName).toBe("SELECT");
    expect(labeledValue(host, "Inference model ID")).toBe("gpt-5.6");
    expect(labeledValue(host, "Embedding model ID")).toBe(
      "pplx-embed-context-v1-4B",
    );
    const embeddingField = labeledControl(host, "Embedding model ID").closest(
      ".onboarding__model-field",
    );
    const embeddingDiscovery = embeddingField?.querySelector<HTMLButtonElement>(
      'button[aria-label="Fetch models from the selected provider"]',
    );
    if (embeddingDiscovery === null || embeddingDiscovery === undefined) {
      throw new Error("Missing compact embedding model discovery action.");
    }
    const descriptionId = embeddingDiscovery.getAttribute("aria-describedby");
    expect(descriptionId).not.toBeNull();
    expect(document.getElementById(descriptionId ?? "")?.textContent).toBe(
      "Fetch models from the selected provider",
    );
    expect(embeddingDiscovery.closest("label")).toBeNull();
    expect(
      embeddingField?.querySelector("label")?.nextElementSibling,
    ).toBe(embeddingDiscovery.closest(".onboarding__model-action"));
    expect(host.textContent).toContain("compatibility unconfirmed");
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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => accountModels.mock.calls.length === 1);

    expect(embeddingModels).not.toHaveBeenCalled();
    expect(labeledControl(host, "Inference model ID").tagName).toBe("SELECT");
    expect(host.textContent).not.toContain("HTTP 422");
  });

  test("labels static inference fallbacks when account discovery is unavailable", async () => {
    const accountModels = vi.fn<AgenticViewOperations["listProviderAccountModels"]>(
      async (providerId) => ({
        state: "unavailable",
        reason: "The provider account catalog is unavailable.",
        requestedProviderId: providerId,
        providerId: null,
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
        options: [{ modelId: "gpt-5.6", availability: "available" }],
      }),
    );
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
          })}
          agenticHost={agenticHost({
            listProviderAccountModels: accountModels,
            listModelOptions: staticModels,
          })}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => staticModels.mock.calls.length === 1);
    expect(labeledControl(host, "Inference model ID").tagName).toBe("SELECT");
    expect(host.textContent).toContain(
      "supported by adapter · account availability unconfirmed",
    );
    expect(host.textContent).toContain(
      "Showing adapter-supported models; account availability is unconfirmed.",
    );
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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelector(".onboarding")?.contains(document.activeElement));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() =>
      Array.from(host.querySelectorAll("button")).some(
        (button) =>
          button.getAttribute("aria-label") ===
          "Fetch models from the selected provider",
      ),
    );
    expect(accountModels).not.toHaveBeenCalled();
    const discovery = buttonByLabel(
      host,
      "Fetch models from the selected provider",
    );
    expect(discovery.closest(".onboarding__model-field")).not.toBeNull();
    expect(discovery.closest("label")).toBeNull();
    expect(
      discovery.closest(".onboarding__model-field")?.querySelector("label")
        ?.nextElementSibling,
    ).toBe(discovery.closest(".onboarding__model-action"));
    discovery.focus();
    await waitFor(
      () =>
        document.body.querySelector<HTMLElement>(
          '[role="tooltip"][aria-hidden="false"]',
        )?.textContent === "Fetch models from the selected provider",
    );
    setLabeledInput(host, "Inference API key", "not-a-real-key");
    discovery.click();

    await waitFor(() => prepareProvider.mock.calls.length === 1);
    expect(
      host.querySelector<HTMLElement>(".onboarding__activity")?.textContent,
    ).toBe("Preparing OpenAI for inference…");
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
    expect(labeledControl(host, "Inference model ID").tagName).toBe("SELECT");
    await waitFor(
      () =>
        buttonByLabel(
          host,
          "Fetch models from the selected provider",
        ).getAttribute(
          "aria-label",
        ) === "Fetch models from the selected provider",
    );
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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    expect(labeledValue(host, "Embedding Ollama base URL")).toBe(
      "http://127.0.0.1:11434",
    );

    radioByValue(host, "provider", "ollama").click();
    await waitFor(
      () => labeledValue(host, "Ollama base URL") === "http://127.0.0.1:11434",
    );
    expect(host.textContent).toContain(
      "Suggested local endpoint. Saving verifies it and loads available models.",
    );

    buttonByLabel(host, "Fetch models from the selected provider").click();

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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    radioByValue(host, "provider", "ollama").click();
    const prepare = buttonByLabel(
      host,
      "Fetch models from the selected provider",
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
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Next: Inference"));
    buttonByLabel(host, "Next: Inference").click();
    await waitFor(() => labeledControl(host, "Inference model ID").tagName === "SELECT");
    radioByValue(host, "provider", "ollama").click();

    await waitFor(() =>
      host.textContent?.includes(
        "Ollama reported no installed models with inference capability.",
      ),
    );
  });

  test("does not replace an existing Ollama connection with the suggestion", async () => {
    const host = document.createElement("div");
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    radioByValue(host, "provider", "ollama").click();

    await waitFor(() => host.textContent?.includes("Ollama base URL"));
    expect(labeledValue(host, "Ollama base URL")).toBe("");
    expect(
      labeledControl(host, "Ollama base URL").getAttribute("placeholder"),
    ).toBe("http://127.0.0.1:11434");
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
    const host = document.createElement("div");
    const onConfigured = vi.fn();
    document.body.append(host);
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
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host); buttonByLabel(host, "Finish setup").click();

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() => host.textContent?.includes("could not safely expand"));
    expect(host.textContent).toContain("Restart branespace serve as a recovery step");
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
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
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
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined as AgenticHostOperations | undefined}
          registryOperations={registryOperations()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host); buttonByLabel(host, "Finish setup").click();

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
