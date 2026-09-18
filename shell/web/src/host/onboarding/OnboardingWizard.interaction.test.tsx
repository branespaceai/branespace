import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  AgenticHostOperations,
  AgenticViewOperations,
  ModelProviderAccountCatalog,
} from "../../contracts/agents/agentic";
import type {
  PluginRegistryList,
  PluginRegistryOperations,
} from "../../contracts/plugins/pluginRegistry";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingProviderPreparationResult,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import { OnboardingWizard } from "./OnboardingWizard";

const DIGEST = `sha256:${"a".repeat(64)}`;
const PLUGIN_IDS = [
  "ai.branespace.core.models",
  "ai.branespace.core.agent_runtime",
  "ai.branespace.core.agentic_engine",
  "ai.branespace.provider.openai",
  "ai.branespace.provider.ollama",
] as const;
const activeDisposers: Array<() => void> = [];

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

  test.each(["configured", "needs_setup", "unavailable"] as const)(
    "waits for a confirmed setup decision before opening for %s",
    async (state) => {
      const inspection = deferred<OnboardingSnapshot>();
      const configured: OnboardingSnapshot = {
        ...onboardingSnapshot(), state: "configured", readinessState: "ready",
        hasDefaultPreset: true, hasDefaultEmbeddingPreset: true,
      };
      const inspectOnboarding = vi.fn<OnboardingOperations["inspectOnboarding"]>()
        .mockReturnValueOnce(inspection.promise)
        .mockResolvedValue(configured);
      const host = document.createElement("div");
      document.body.append(host);
      activeDisposers.push(render(() => (
        <OnboardingWizard
          operations={onboardingOperations({ inspectOnboarding })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
        />
      ), host));

      await waitFor(() => inspectOnboarding.mock.calls.length === 1);
      const dialog = host.querySelector<HTMLDialogElement>(".onboarding")!;
      expect(dialog.hidden).toBe(true);
      expect(dialog.open).toBe(false);

      if (state === "unavailable") {
        inspection.reject(new Error("Setup status is unavailable."));
        await waitFor(() => host.querySelector("[data-onboarding-status-unavailable]") !== null);
        expect(dialog.hidden).toBe(true);
        expect(dialog.open).toBe(false);
        buttonByLabel(host, "Retry setup check").click();
        await waitFor(() => inspectOnboarding.mock.calls.length === 2);
        await waitFor(() => host.querySelector("[data-onboarding-status-unavailable]") === null);
        expect(dialog.hidden).toBe(true);
      } else {
        inspection.resolve(state === "configured" ? configured : onboardingSnapshot());
        await inspection.promise;
        await waitFor(() => host.querySelector(".onboarding__activity") === null);
        expect(dialog.hidden).toBe(state === "configured");
        expect(dialog.open).toBe(state === "needs_setup");
      }
    },
  );

  test.each(["configured", "needs_setup"] as const)("an explicit setup request stays open after loading %s", async (state) => {
    const inspection = deferred<OnboardingSnapshot>();
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn(() => inspection.promise),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={1}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(
      () =>
        host.querySelector<HTMLElement>(".onboarding__activity")?.textContent ===
        "Loading onboarding state from Core…",
    );
    expect(
      host
        .querySelector<HTMLElement>(".onboarding__activity")
        ?.classList.contains("ui-loading-indicator--linear"),
    ).toBe(true);
    expect(
      host.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");

    inspection.resolve({ ...onboardingSnapshot(), state, readinessState: "ready" });
    await waitFor(() => host.textContent?.includes("Next: Inference"));
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(
      host.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
    expect(host.querySelector<HTMLDialogElement>(".onboarding")?.open).toBe(true);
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

  test("gates provider setup, then permits an explicit session-only local-source path", async () => {
    const operations = onboardingOperations({
      inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()),
    });
    let resolveRegistryList: ((value: PluginRegistryList) => void) | undefined;
    const pendingRegistryList = new Promise<PluginRegistryList>((resolve) => {
      resolveRegistryList = resolve;
    });
    const registries = {
      ...registryOperations(),
      listPluginRegistries: vi.fn().mockReturnValue(pendingRegistryList),
      probePluginRegistry: vi.fn(),
    } satisfies PluginRegistryOperations;
    const emptyRegistryList: PluginRegistryList = {
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Browsing only.",
        sources: [],
      };
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined}
          registryOperations={registries}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Choose a plugin registry"));
    await waitFor(() => registries.listPluginRegistries.mock.calls.length === 1);
    expect(host.textContent).toContain("Add or enable at least one checked");
    expect(host.textContent).not.toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    buttonByLabel(host, "Continue with local plugin sources only").click();
    await waitFor(() => host.textContent?.includes("Inference provider"));
    expect(host.textContent).toContain("Initial default only");
    expect(host.textContent).toContain("switch providers later");
    expect(host.textContent).toContain("does not contact a registry");
    expect(host.textContent).toContain("never acquires a plugin");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    resolveRegistryList?.(emptyRegistryList);
    await waitFor(() => host.textContent?.includes("https://registry.branespace.ai"));
    expect(host.textContent).toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();
  });

  test("compiles OpenAI inference and Ollama embeddings as independent defaults", async () => {
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValue(onboardingSnapshot());
    const applyResult: OnboardingApplyResult = {
      state: "configured",
      completedSteps: [
        "connection:ai.branespace.provider.openai.connection.account",
        "inference_preset:preset_00000000000000000000000000000001",
        "embedding_preset:embed_preset_00000000000000000000000000000001",
      ],
      inferencePresetId: "preset_00000000000000000000000000000001",
      embeddingPresetId:
        "embed_preset_00000000000000000000000000000001",
      restartRequired: false,
    };
    const application = deferred<OnboardingApplyResult>();
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockReturnValue(application.promise);
    const operations = onboardingOperations({
      inspectOnboarding,
      applyOnboarding,
    });
    const onConfigured = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={operations}
          agenticHost={undefined as AgenticHostOperations | undefined}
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

    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(
      host.querySelector<HTMLElement>(".onboarding__activity")?.textContent,
    ).toBe("Core is validating and applying the onboarding plan…");
    expect(buttonByLabel(host, "Close").disabled).toBe(true);
    expect(applyOnboarding).toHaveBeenCalledWith({
      inference: {
        providerKey: "openai",
        modelId: "gpt-5.6",
        settings: {},
        secretValues: {},
      },
      embedding: {
        providerKey: "ollama",
        modelId: "pplx-embed-context-v1-4B",
        settings: {},
        secretValues: {},
      },
      signal: expect.any(AbortSignal),
    });
    application.resolve(applyResult);
    await waitFor(() =>
      host.textContent?.includes(
        "Inference and embedding defaults are compiled and ready",
      ),
    );
    expect(host.querySelector(".onboarding__activity")).toBeNull();
    expect(host.textContent).toContain(
      "Inference and embedding defaults are compiled and ready",
    );
    await waitFor(() => onConfigured.mock.calls.length === 1);
    expect(onConfigured).toHaveBeenCalledOnce();
    expect(onConfigured).toHaveBeenCalledWith(applyResult);
  });

  test("keeps a typed application rejection visible after authoritative state becomes configured", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "ready",
    };
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(onboardingSnapshot())
      .mockResolvedValueOnce(configured);
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockRejectedValue(
        new OnboardingCommandRejectedError("runtime_composition_unavailable", [
          "inference_preset:preset_00000000000000000000000000000001",
        ]),
      );
    const host = document.createElement("div");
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
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.textContent?.includes("Embedding provider"));
    const onboardingDialog = host.querySelector<HTMLDialogElement>(
      "dialog.onboarding",
    );
    if (onboardingDialog === null) throw new Error("Missing onboarding dialog.");
    onboardingDialog.close = vi.fn(() => {
      onboardingDialog.removeAttribute("open");
      queueMicrotask(() => onboardingDialog.dispatchEvent(new Event("close")));
    });
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host);
    buttonByLabel(host, "Finish setup").click();

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() =>
      host.textContent?.includes(
        "Core could not assemble the default Agent profile",
      ),
    );
    await Promise.resolve();
    expect(applyOnboarding).toHaveBeenCalledOnce();
    expect(onboardingDialog.hidden).toBe(false);
    expect(onboardingDialog.open).toBe(true);
    expect(host.textContent).not.toContain("inference_preset:preset_");
  });

  test("presents a discovered agentic engine as included in setup, not as an unresolved prerequisite", async () => {
    const snapshot = onboardingSnapshot();
    const foundations = snapshot.foundations.map((foundation) =>
      foundation.pluginId === "ai.branespace.core.agentic_engine"
        ? {
            ...foundation,
            installed: false,
            enabled: false,
            activated: false,
            runtimeLoaded: false,
          }
        : foundation,
    );
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot,
              foundations,
            }),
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
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host);

    const status = Array.from(
      host.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toContain("Agentic engine: included in setup");
    expect(status?.classList.contains("is-planned")).toBe(true);
    expect(status?.classList.contains("is-ready")).toBe(false);
    expect(host.textContent).not.toContain("Agentic engine: setup required");
    expect(buttonByLabel(host, "Finish setup").disabled).toBe(false);
  });

  test("keeps a genuinely missing agentic engine source visually distinct", async () => {
    const snapshot = onboardingSnapshot();
    const foundations = snapshot.foundations.map((foundation) =>
      foundation.pluginId === "ai.branespace.core.agentic_engine"
        ? {
            ...foundation,
            sourceDiscovered: false,
            installed: false,
            enabled: false,
            activated: false,
            runtimeLoaded: false,
          }
        : foundation,
    );
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue({
              ...snapshot,
              foundations,
            }),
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
    setLabeledInput(host, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(host, 2);

    await waitFor(() =>
      host.textContent?.includes(
        "Add the missing plugin source before continuing: ai.branespace.core.agentic_engine.",
      ),
    );

    const status = Array.from(
      host.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toContain("Agentic engine: source missing");
    expect(status?.classList.contains("is-missing")).toBe(true);
    expect(status?.classList.contains("is-planned")).toBe(false);
  });

  test("restores both durable default model selections after a fresh mount", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "ready",
      defaultInference: {
        presetId: "preset_00000000000000000000000000000001",
        providerKey: "openai",
        providerId: "ai.branespace.provider.openai.default",
        providerPluginId: "ai.branespace.provider.openai",
        modelId: "gpt-5.5",
      },
      defaultEmbedding: {
        presetId: "embed_preset_00000000000000000000000000000001",
        providerKey: "ollama",
        providerId: "ai.branespace.provider.ollama.embedding",
        providerPluginId: "ai.branespace.provider.ollama",
        modelId: "pplx-embed-context-v1-4B",
      },
    };
    const host = document.createElement("div");
    document.body.append(host);
    const [openRequest, setOpenRequest] = createSignal<number>();
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(configured),
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={openRequest()}
        />
      ),
      host,
    );
    activeDisposers.push(() => {
      disposeSolid();
      host.remove();
    });

    await waitFor(() => host.querySelector<HTMLElement>(".onboarding")?.hidden === true);
    setOpenRequest(1);
    await waitFor(() => host.textContent?.includes("Embedding model ID"));
    expect(host.querySelector<HTMLElement>(".onboarding")?.hidden).toBe(false);
    expect(host.textContent).toContain("Onboarding Wizard");

    expect(labeledValue(host, "Inference model ID")).toBe("gpt-5.5");
    expect(labeledValue(host, "Embedding model ID")).toBe(
      "pplx-embed-context-v1-4B",
    );
  });

  test("keeps configured setup visible when immutable plugin drift requires repair", async () => {
    const configured: OnboardingSnapshot = {
      ...onboardingSnapshot(),
      state: "configured",
      hasDefaultPreset: true,
      hasDefaultEmbeddingPreset: true,
      readinessState: "repair_required",
      readinessBlockers: [
        {
          pluginId: "ai.branespace.core.agentic_engine",
          phase: "activation",
          code: "activation_runtime_artifact_drift",
        },
      ],
      restartRequired: false,
    };
    const host = document.createElement("div");
    document.body.append(host);
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: vi.fn().mockResolvedValue(configured),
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

    await waitFor(() => host.textContent?.includes("new plugin release"));
    expect(host.querySelector<HTMLElement>(".onboarding")?.hidden).toBe(false);
    expect(host.textContent).toContain("restarting or reauthorizing cannot repair");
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

function onboardingOperations(
  overrides: Partial<OnboardingOperations>,
): OnboardingOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    inspectOnboarding: overrides.inspectOnboarding ?? unexpected,
    prepareProvider: overrides.prepareProvider ?? unexpected,
    applyOnboarding: overrides.applyOnboarding ?? unexpected,
    onboardConnection: overrides.onboardConnection ?? vi.fn(),
    listCompositionPresets: vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createCompositionPreset: overrides.createCompositionPreset ?? unexpected,
    setDefaultCompositionPreset:
      overrides.setDefaultCompositionPreset ?? unexpected,
    replaceCompositionPreset: unexpected,
    deleteCompositionPreset: unexpected,
    clearDefaultCompositionPreset: unexpected,
    listSequentialCompositionPresets: vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createSequentialCompositionPreset: unexpected,
    setDefaultSequentialCompositionPreset: unexpected,
    replaceSequentialCompositionPreset: unexpected,
    deleteSequentialCompositionPreset: unexpected,
    clearDefaultSequentialCompositionPreset: unexpected,
    listSequentialCompositionOptions: unexpected,
    listEmbeddingTargetPresets: vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createEmbeddingTargetPreset:
      overrides.createEmbeddingTargetPreset ?? unexpected,
    setDefaultEmbeddingTargetPreset:
      overrides.setDefaultEmbeddingTargetPreset ?? unexpected,
    replaceEmbeddingTargetPreset: unexpected,
    deleteEmbeddingTargetPreset: unexpected,
    clearDefaultEmbeddingTargetPreset: unexpected,
  };
}

function registryOperations(): PluginRegistryOperations {
  const unexpected = vi.fn(() =>
    Promise.reject(new Error("unexpected registry operation")),
  );
  return {
    listPluginRegistries: vi.fn().mockResolvedValue({
      recommended: {
        kind: "official",
        displayName: "Official Branespace Registry",
        baseUrl: "https://registry.branespace.ai",
        allowInsecureHttp: false,
      },
      acquisitionAvailable: false,
      acquisitionUnavailableReason: "Browsing only.",
      sources: [
        {
          sourceId: "registry_source_00000000000000000000000000000001",
          kind: "official",
          registryId: "ai.branespace.registry.official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          apiBaseUrl: "https://registry.branespace.ai/api/registry/v1",
          protocolVersion: "1.0",
          anonymousAccess: true,
          enabled: true,
          priority: 0,
          allowInsecureHttp: false,
          identityDigest: DIGEST,
          revision: "rev_00000000000000000000000000000001",
          status: "active",
          createdAt: "2026-08-20T00:00:00.000Z",
          updatedAt: "2026-08-20T00:00:00.000Z",
          deletedAt: null,
          acquisitionReady: false,
          acquisitionAvailable: false,
          acquisitionUnavailableReason: "Browsing only.",
          trustedKeys: [],
        },
      ],
    }),
    inspectPluginRegistry: unexpected,
    probePluginRegistry: unexpected,
    addPluginRegistry: unexpected,
    updatePluginRegistry: unexpected,
    deletePluginRegistry: unexpected,
    listPluginRegistryCatalog: unexpected,
  };
}

function onboardingSnapshot(
  options: {
    openAiDefaultConnectionAvailable?: boolean;
    ollamaDefaultConnectionAvailable?: boolean;
  } = {},
): OnboardingSnapshot {
  const status = (
    pluginId: string,
    label: string,
    readinessRequirement: "source" | "runtime" = "runtime",
  ) => ({
    pluginId,
    label,
    required: true,
    readinessRequirement,
    sourceDiscovered: true,
    installed: true,
    enabled: true,
    activated: true,
    runtimeLoaded: true,
  });
  return {
    state: "needs_setup",
    hasDefaultPreset: false,
    hasDefaultEmbeddingPreset: false,
    defaultInference: null,
    defaultEmbedding: null,
    readinessState: "indeterminate",
    readinessBlockers: [],
    restartRequired: false,
    agentPluginId: "ai.branespace.core.agentic_engine",
    agentProviderId: "ai.branespace.core.agentic_engine.agent_run",
    ollamaCliAvailable: true,
    ollamaDownloadUrl: "https://ollama.com/download",
    foundations: [
      status("ai.branespace.core.models", "Core model contracts", "source"),
      status(
        "ai.branespace.core.agent_runtime",
        "Core agent runtime contracts",
        "source",
      ),
      status("ai.branespace.core.agentic_engine", "Agentic engine"),
    ],
    providers: [
      {
        ...status("ai.branespace.provider.openai", "OpenAI"),
        providerKey: "openai",
        kind: "cloud",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.openai.default",
        embeddingProviderId: "ai.branespace.provider.openai.embedding",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        requiredSecretNames: ["api_key"],
        suggestedModelIds: ["gpt-5.6", "gpt-5.5"],
        suggestedEmbeddingModelIds: ["text-embedding-3-small"],
        suggestedBaseUrl: null,
        connectionConfigured:
          options.openAiDefaultConnectionAvailable !== false,
        defaultConnectionAvailable:
          options.openAiDefaultConnectionAvailable !== false,
      },
      {
        ...status("ai.branespace.provider.ollama", "Ollama"),
        providerKey: "ollama",
        kind: "local",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.ollama.local",
        embeddingProviderId: "ai.branespace.provider.ollama.embedding",
        connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
        requiredSecretNames: [],
        suggestedModelIds: [],
        suggestedEmbeddingModelIds: [],
        suggestedBaseUrl: "http://127.0.0.1:11434",
        connectionConfigured:
          options.ollamaDefaultConnectionAvailable !== false,
        defaultConnectionAvailable:
          options.ollamaDefaultConnectionAvailable !== false,
      },
    ],
  };
}

function labeledValue(root: ParentNode, label: string): string {
  return labeledControl(root, label).value;
}

function labeledControl(
  root: ParentNode,
  label: string,
): HTMLInputElement | HTMLSelectElement {
  const wrapper = Array.from(root.querySelectorAll("label")).find((candidate) =>
    candidate.textContent?.includes(label),
  );
  const control = wrapper?.querySelector<HTMLInputElement | HTMLSelectElement>(
    "input, select",
  );
  if (control === null || control === undefined) {
    throw new Error(`Missing control: ${label}`);
  }
  return control;
}

function agenticHost(
  overrides: Partial<AgenticViewOperations>,
): AgenticHostOperations {
  const unavailable = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  const view = {
    importLocalArtifact: unavailable,
    listModelOnlyCompositionPresets: unavailable,
    inspectModelOnlyRunAuthority: unavailable,
    grantModelOnlyRunAuthority: unavailable,
    revokeModelOnlyRunAuthority: unavailable,
    listModelOptions:
      overrides.listModelOptions ??
      vi.fn(async (providerId) => ({
        state: "ready" as const,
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
      })),
    listProviderAccountModels:
      overrides.listProviderAccountModels ?? unavailable,
    listEmbeddingModelOptions:
      overrides.listEmbeddingModelOptions ??
      vi.fn(async () => ({
        state: "unavailable" as const,
        reason: "not configured",
        requestedProviderId: "ai.branespace.provider.ollama.embedding",
        providerId: null,
        providerPluginId: null,
        capabilityName: null,
        providerClass: null,
        dataEgressClass: null,
        connectionTypeId: null,
        providerArtifactDigest: null,
        options: [],
      })),
    submitModelOnlyRun: unavailable,
    listDurableModelOnlyRuns: unavailable,
  } as AgenticViewOperations;
  return {
    sessionWorkspace: {
      waitForAgentSessionCorpusRevision: vi.fn(),
      listAgentSessions: vi.fn(),
      createAgentSession: vi.fn(),
      renameAgentSession: vi.fn(),
      archiveAgentSession: vi.fn(),
      restoreAgentSession: vi.fn(),
      deleteAgentSessionPermanently: vi.fn(),
    },
    bindAgenticView: () => view,
  };
}

function pluginProjection(path: string): unknown {
  if (path === "/api/v1/plugins") {
    return {
      app_home: "/not-rendered",
      source_roots: ["/not-rendered"],
      source_discovered_count: PLUGIN_IDS.length,
      source_error_count: 0,
      source_conflict_count: 0,
      source_errors: [],
      source_conflicts: [],
      lifecycle_record_count: PLUGIN_IDS.length,
      lifecycle_error: null,
      activation_error: null,
      entries: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        name: pluginId,
        version: "1.0.0",
        source_discovered: true,
        manifest_path: "/not-rendered/plugin.json",
        source_version: "1.0.0",
        source_manifest_digest: DIGEST,
        installed: true,
        lifecycle_version: "1.0.0",
        lifecycle_state: "enabled",
        enabled: true,
        activated: true,
        runtime_loaded: true,
      })),
    };
  }
  if (path === "/api/v1/plugins/preflight") {
    return {
      entries: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        name: pluginId,
        lifecycle_state: "enabled",
        lifecycle_version: "1.0.0",
        preflight_state: "ready",
        manifest_version: "1.0.0",
        manifest_path: "/not-rendered/plugin.json",
        blockers: [],
      })),
    };
  }
  if (path === "/api/v1/plugins/runtime") {
    return {
      runtime_generation_id: "10000000-0000-4000-8000-000000000001",
      started: true,
      activated_plugin_count: PLUGIN_IDS.length,
      activated_plugin_omitted_count: 0,
      plugin_results: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        state: "loaded",
        detail: "Plugin runtime loaded.",
        provider_ids: [],
        provider_handler_ids: [],
      })),
      activated_plugins: PLUGIN_IDS.map((pluginId) => ({
        plugin_id: pluginId,
        manifest_digest: DIGEST,
        runtime_artifact_revision: null,
      })),
    };
  }
  throw new Error(`Unexpected Core projection request: ${path}`);
}

function setLabeledInput(root: ParentNode, label: string, value: string): void {
  const wrapper = Array.from(root.querySelectorAll("label")).find((candidate) =>
    candidate.textContent?.includes(label),
  );
  const input = wrapper?.querySelector("input");
  if (input === null || input === undefined) throw new Error(`Missing input: ${label}`);
  input.value = value;
  input.dispatchEvent(new Event("input", { bubbles: true }));
}
function advanceWizard(root: ParentNode, count = 3): void {
  const labels = ["Next: Inference", "Next: Embeddings", "Next: Review"];
  for (const label of labels.slice(0, count)) buttonByLabel(root, label).click();
}
function buttonByLabel(root: ParentNode, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll("button")).find(
    (candidate) =>
      candidate.textContent?.trim() === label ||
      candidate.getAttribute("aria-label") === label,
  );
  if (button === undefined) throw new Error(`Missing button: ${label}`);
  return button;
}
function radioByValue(
  root: ParentNode,
  name: string,
  value: string,
): HTMLInputElement {
  const radio = root.querySelector<HTMLInputElement>(
    `input[type="radio"][name="${name}"][value="${value}"]`,
  );
  if (radio === null) throw new Error(`Missing radio: ${name}=${value}`);
  return radio;
}
function jsonResponse(value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T | PromiseLike<T>) => void;
  readonly reject: (reason?: unknown) => void;
} {
  let resolve!: (value: T | PromiseLike<T>) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((settle, fail) => {
    resolve = settle;
    reject = fail;
  });
  return { promise, resolve, reject };
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 75; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for onboarding interaction state.");
}
