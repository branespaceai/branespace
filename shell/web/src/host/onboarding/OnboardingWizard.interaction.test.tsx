import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  activeDisposers,
  advanceWizard,
  buttonByLabel,
  deferred,
  jsonResponse,
  labeledValue,
  onboardingOperations,
  onboardingSnapshot,
  pluginProjection,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "./onboarding.test.fixture";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import type { AgenticHostOperations } from "../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../contracts/onboarding/onboarding";
import type {
  PluginRegistryList,
  PluginRegistryOperations,
} from "../../contracts/plugins/pluginRegistry";
import { OnboardingWizard } from "./OnboardingWizard";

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
      expect(document.querySelector(".onboarding")).toBeNull();

      if (state === "unavailable") {
        inspection.reject(new Error("Setup status is unavailable."));
        await waitFor(() => document.body.querySelector("[data-onboarding-status-unavailable]") !== null);
        expect(document.querySelector(".onboarding")).toBeNull();
        buttonByLabel(document.body, "Retry setup check").click();
        await waitFor(() => inspectOnboarding.mock.calls.length === 2);
        await waitFor(() => document.body.querySelector("[data-onboarding-status-unavailable]") === null);
        expect(document.querySelector(".onboarding")).toBeNull();
      } else {
        inspection.resolve(state === "configured" ? configured : onboardingSnapshot());
        await inspection.promise;
        await waitFor(() => document.body.querySelector(".onboarding__activity") === null);
        expect(document.querySelector(".onboarding") !== null).toBe(state === "needs_setup");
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
        document.body.querySelector<HTMLElement>(".onboarding__activity")?.textContent ===
        "Loading onboarding state from Core…",
    );
    expect(
      document.body
        .querySelector<HTMLElement>(".onboarding__activity")
        ?.classList.contains("ui-loading-indicator--linear"),
    ).toBe(true);
    expect(
      document.body.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");

    inspection.resolve({ ...onboardingSnapshot(), state, readinessState: "ready" });
    await waitFor(() => document.body.textContent?.includes("Next: Inference"));
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(
      document.body.querySelector<HTMLElement>(".onboarding__viewport")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
    expect(document.body.querySelector<HTMLDivElement>(".onboarding")?.hasAttribute("data-expanded") ?? false).toBe(true);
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

    await waitFor(() => document.body.textContent?.includes("Choose a plugin registry"));
    await waitFor(() => registries.listPluginRegistries.mock.calls.length === 1);
    expect(document.body.textContent).not.toContain("Add or enable at least one checked");
    expect(document.body.textContent).not.toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    buttonByLabel(document.body, "Continue with local plugin sources only").click();
    await waitFor(() => document.body.textContent?.includes("Inference provider"));
    expect(document.body.textContent).toContain("choose an initial default");
    expect(document.body.textContent).toContain("switch providers later");
    expect(document.body.textContent).toContain("does not contact a registry");
    expect(document.body.textContent).toContain("never acquires a plugin");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();

    resolveRegistryList?.(emptyRegistryList);
    await waitFor(() => document.body.textContent?.includes("https://registry.branespace.ai"));
    expect(document.body.textContent).toContain("Inference provider");
    expect(registries.probePluginRegistry).not.toHaveBeenCalled();
  });

  test("compiles OpenAI inference and Ollama embeddings as independent defaults", async () => {
    const reinspection = deferred<OnboardingSnapshot>();
    const inspectOnboarding = vi
      .fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(onboardingSnapshot())
      .mockReturnValueOnce(reinspection.promise);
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

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);
    const finishButton = buttonByLabel(document.body, "Finish setup");
    finishButton.click();

    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.textContent?.trim()).toBe("Finish setup");
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.disabled).toBe(true);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("true");
    expect(buttonByLabel(document.body, "Close").disabled).toBe(true);
    finishButton.click();
    expect(applyOnboarding).toHaveBeenCalledOnce();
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
    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.disabled).toBe(true);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    reinspection.resolve(onboardingSnapshot());
    await waitFor(() =>
      document.body.textContent?.includes(
        "Selected providers and model profiles are ready",
      ),
    );
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.textContent).toContain(
      "Selected providers and model profiles are ready",
    );
    await waitFor(() => onConfigured.mock.calls.length === 1);
    await waitFor(() => finishButton.getAttribute("aria-busy") === "false");
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(true);
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("false");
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
    const application = deferred<OnboardingApplyResult>();
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockReturnValue(application.promise);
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

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    const onboardingDialog = document.body.querySelector<HTMLDivElement>(
      '[role="dialog"].onboarding',
    );
    if (onboardingDialog === null) throw new Error("Missing onboarding dialog.");
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);
    const finishButton = buttonByLabel(document.body, "Finish setup");
    finishButton.click();
    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    application.reject(new OnboardingCommandRejectedError("runtime_composition_unavailable", [
      "inference_preset:preset_00000000000000000000000000000001",
    ]));

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() =>
      document.body.textContent?.includes(
        "Core could not assemble the default Agent profile",
      ),
    );
    await Promise.resolve();
    await waitFor(() => finishButton.getAttribute("aria-busy") === "false");
    expect(finishButton.disabled).toBe(false);
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(true);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("false");
    expect(applyOnboarding).toHaveBeenCalledOnce();
    expect(onboardingDialog.isConnected).toBe(true);
    expect(onboardingDialog.isConnected).toBe(true);
    expect(document.body.textContent).not.toContain("inference_preset:preset_");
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

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body);

    const status = Array.from(
      document.body.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toBe("Agentic engine");
    const tooltip = document.getElementById(status!.getAttribute("aria-describedby")!);
    expect(tooltip?.textContent).toBe("Agentic engine: included in setup");
    expect(tooltip?.dataset.glass).toBe("true");
    await waitFor(() => document.activeElement?.id === "onboarding-title");
    status!.focus();
    await waitFor(() => tooltip?.getAttribute("aria-hidden") === "false");
    expect(status?.classList.contains("is-planned")).toBe(true);
    expect(status?.classList.contains("is-ready")).toBe(false);
    expect(document.body.textContent).not.toContain("Agentic engine: setup required");
    expect(buttonByLabel(document.body, "Finish setup").disabled).toBe(false);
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

    await waitFor(() => document.body.textContent?.includes("Embedding provider"));
    setLabeledInput(document.body, "Embedding model ID", "pplx-embed-context-v1-4B");
    advanceWizard(document.body, 2);

    await waitFor(() =>
      document.body.textContent?.includes(
        "Add the missing plugin source before continuing: ai.branespace.core.agentic_engine.",
      ),
    );

    const status = Array.from(
      document.body.querySelectorAll<HTMLElement>(".onboarding__status"),
    ).find((candidate) => candidate.textContent?.includes("Agentic engine"));
    expect(status?.textContent).toBe("Agentic engine");
    expect(document.getElementById(status!.getAttribute("aria-describedby")!)?.textContent)
      .toBe("Agentic engine: source missing");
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

    await waitFor(() => document.body.querySelector(".onboarding") === null);
    setOpenRequest(1);
    await waitFor(() => document.body.textContent?.includes("Embedding model ID"));
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    expect(document.body.textContent).toContain("branespace.ai setup - onboarding Wizard");

    expect(labeledValue(document.body, "Inference model ID")).toBe("gpt-5.5");
    expect(labeledValue(document.body, "Embedding model ID")).toBe(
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

    await waitFor(() => document.body.textContent?.includes("new plugin release"));
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    expect(document.body.textContent).toContain("restarting or reauthorizing cannot repair");
  });
});
