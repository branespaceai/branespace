import { createRoot, createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  permissionReviewAction,
  useOnboardingWizardTestSetup,
  activeDisposers,
  agenticHost,
  advanceWizard,
  buttonByLabel,
  deferred,
  DIGEST,
  selectInferenceOnly,
  labeledValue,
  onboardingOperations,
  onboardingSnapshot,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "./onboarding.test.fixture";
import { OnboardingCommandRejectedError } from "../../../bridge/onboarding/onboardingClient";
import type { AgenticHostOperations, AgenticViewOperations } from "../../../contracts/agents/agentic";
import type {
  OnboardingApplyResult,
  OnboardingOperations,
  OnboardingSnapshot,
} from "../../../contracts/onboarding/onboarding";
import type {
  PluginRegistryList,
  PluginRegistryOperations,
} from "../../../contracts/plugins/pluginRegistry";
import { OnboardingWizard } from "./OnboardingWizard";
import { createProviderSelection } from "../providers/providerSelection";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";

describe("OnboardingWizard mixed-provider composition", () => {
  useOnboardingWizardTestSetup();

  test("keeps personal mode independent of engine and explicitly opens managed join", async () => {
    const list = vi.fn(async () => []);
    const managed = { list } as unknown as ManagedContextOperations;
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <OnboardingWizard openRequest={1}
      operations={onboardingOperations({ inspectOnboarding: vi.fn().mockResolvedValue(onboardingSnapshot()) })}
      agenticHost={agenticHost({})} registryOperations={registryOperations()} managedContexts={managed} />, host));
    await waitFor(() => document.body.textContent?.includes("Choose your workspace"));
    expect(document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Personal"]')?.checked).toBe(true);
    expect(document.body.textContent).toContain("No braneID account is needed.");
    expect(document.body.textContent).toContain("Personal uses this Core’s selected database.");
    expect(document.body.textContent).not.toContain("local SQLite"); expect(list).not.toHaveBeenCalled();
    document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Join managed workspace"]')!.click();
    await waitFor(() => document.body.textContent?.includes("Choose configuration file…"));
    expect(list).toHaveBeenCalledOnce(); expect(document.body.textContent).toContain("Joining does not upload Personal conversations.");
    buttonByLabel(document.body, "Connection requirements").click();
    expect(document.body.textContent).toContain("ask your administrator to enroll it before sending messages");
    buttonByLabel(document.body, "Continue personal Core setup").click();
    expect(document.querySelector<HTMLInputElement>('input[type="radio"][aria-label="Personal"]')?.checked).toBe(true);
    expect(document.body.textContent).not.toContain("Choose configuration file…");
  });

  test.each(["configured", "repair_required", "indeterminate", "restart_required", "needs_setup", "unavailable"] as const)(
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
        inspection.resolve(state === "needs_setup" ? onboardingSnapshot() : {
          ...configured,
          readinessState: state === "indeterminate" ? "indeterminate" :
            state === "configured" ? "ready" : "repair_required",
          restartRequired: state === "restart_required",
        });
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
    const finishButton = buttonByLabel(document.body, "Save and review permissions");
    finishButton.click();

    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.textContent?.trim()).toBe("Save and review permissions");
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
    await waitFor(() => document.querySelector("#onboarding-step-permissions")?.textContent === "Review permissions");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    await waitFor(() => onConfigured.mock.calls.length === 1);
    expect(finishButton.isConnected).toBe(false);
    expect(permissionReviewAction()?.textContent?.trim()).not.toBe("Finish setup");
    expect(document.body.querySelector(".onboarding__viewport")?.getAttribute("aria-busy")).toBe("false");
    expect(onConfigured).toHaveBeenCalledOnce();
    expect(onConfigured).toHaveBeenCalledWith(applyResult);
  });

  test.each([
    ["runtime_composition_unavailable", "Core could not assemble the default Agent profile"],
    ["runtime_restart_required", "load its activated release"],
  ])("keeps %s visible after authoritative state becomes configured", async (failureCode, explanation) => {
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
    const finishButton = buttonByLabel(document.body, "Save and review permissions");
    finishButton.click();
    await waitFor(() => applyOnboarding.mock.calls.length === 1);
    expect(finishButton.getAttribute("aria-busy")).toBe("true");
    expect(finishButton.querySelector<HTMLElement>(".ui-async-button__spinner")?.hidden).toBe(false);
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    application.reject(new OnboardingCommandRejectedError(failureCode, [
      "inference_preset:preset_00000000000000000000000000000001",
    ]));

    await waitFor(() => inspectOnboarding.mock.calls.length === 2);
    await waitFor(() =>
      document.body.textContent?.includes(
        explanation,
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
    expect(buttonByLabel(document.body, "Save and review permissions").disabled).toBe(false);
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

  function savedSnapshot(): OnboardingSnapshot {
    return {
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
  }

  test("restores both durable default model selections after a fresh mount", async () => {
    const configured = savedSnapshot();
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

  test("explicit setup still explains immutable plugin drift that requires repair", async () => {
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
    const repair = vi.fn();
    const inspect = vi.fn().mockResolvedValueOnce(configured).mockResolvedValue({
      ...configured, readinessState: "ready", readinessBlockers: [],
    });
    const disposeSolid = render(
      () => (
        <OnboardingWizard
          operations={onboardingOperations({
            inspectOnboarding: inspect,
          })}
          agenticHost={undefined}
          registryOperations={registryOperations()}
          openRequest={1}
          onOpenPluginRepair={repair}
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
    buttonByLabel(document.body, "Review Agentic engine").click();
    expect(repair).toHaveBeenCalledWith("ai.branespace.core.agentic_engine");
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
    buttonByLabel(document.body, "Check setup again").click();
    await waitFor(() => !document.body.textContent?.includes("Setup needs attention"));
    expect(inspect).toHaveBeenCalledTimes(2);
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
  });

  test("reopening reads current defaults and ignores an older inspection response", async () => {
    const pending = deferred<OnboardingSnapshot>();
    const current: OnboardingSnapshot = {
      ...onboardingSnapshot(), state: "configured", readinessState: "ready",
      defaultInference: { presetId: "preset", providerKey: "openai",
        providerId: "ai.branespace.provider.openai.default",
        providerPluginId: "ai.branespace.provider.openai", modelId: "account-selected-model" },
    };
    const inspect = vi.fn().mockReturnValueOnce(pending.promise).mockResolvedValue(current);
    const [open, setOpen] = createSignal<number>();
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => <OnboardingWizard
      operations={onboardingOperations({ inspectOnboarding: inspect })}
      agenticHost={undefined} registryOperations={registryOperations()} openRequest={open()} />, host));
    await waitFor(() => inspect.mock.calls.length === 1);
    setOpen(1);
    await waitFor(() => inspect.mock.calls.length === 2 && document.body.textContent?.includes("Inference model ID"));
    expect(labeledValue(document.body, "Inference model ID")).toBe("account-selected-model");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    pending.resolve(onboardingSnapshot());
    await new Promise(resolve => setTimeout(resolve, 0));
    expect(labeledValue(document.body, "Inference model ID")).toBe("account-selected-model");
    expect(document.body.querySelector(".onboarding__activity")).toBeNull();
    expect(document.body.querySelector(".onboarding")).not.toBeNull();
  });

  test("reopening requires fresh inspection and a deliberate replacement for an unavailable role", async () => {
    const saved = savedSnapshot();
    const { providerId, providerPluginId, providerKey, modelId } = saved.defaultInference!;
    const pending = deferred<OnboardingSnapshot>();
    const inspect = vi.fn<OnboardingOperations["inspectOnboarding"]>()
      .mockResolvedValueOnce(saved).mockReturnValueOnce(pending.promise)
      .mockRejectedValueOnce(new Error("Core status offline"));
    const lookup = vi.fn<AgenticViewOperations["listProviderAccountModels"]>().mockResolvedValue({
      state: "ready", reason: null, requestedProviderId: providerId, providerId, providerPluginId,
      capabilityName: "model.infer", providerClass: "cloud_api", dataEgressClass: "external_provider",
      connectionTypeId: saved.providers.find(item => item.providerKey === providerKey)!.connectionTypeId,
      providerArtifactDigest: DIGEST,
      models: [{ modelId, classification: "recommended", ownedBy: null, createdAt: null }],
    });
    const [request, setRequest] = createSignal(1);
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => <OnboardingWizard openRequest={request()}
      operations={onboardingOperations({ inspectOnboarding: inspect })}
      agenticHost={agenticHost({ listProviderAccountModels: lookup })}
      registryOperations={registryOperations()} />, host));

    const body = document.body;
    async function reopenAfterLookup(visit: number) {
      await waitFor(() => lookup.mock.calls.length === 1 && !buttonByLabel(body, "Close").disabled);
      expect(lookup.mock.calls[0]?.[0]).toBe(providerId);
      buttonByLabel(body, "Close").click();
      buttonByLabel(body, "Close setup").click();
      await waitFor(() => !body.querySelector(".onboarding"));
      expect(lookup).toHaveBeenCalledOnce();
      lookup.mockClear();
      setRequest(visit);
      await waitFor(() => inspect.mock.calls.length === visit);
    }

    await waitFor(() => body.textContent?.includes("Inference model ID"));
    advanceWizard(body, 1);
    await reopenAfterLookup(2);
    advanceWizard(body, 1);
    expect(body.textContent).toContain("Core onboarding state is still loading.");
    expect(lookup).not.toHaveBeenCalled();

    pending.resolve({
      ...saved, readinessState: "repair_required",
      defaultInference: { ...saved.defaultInference!, providerKey: null, providerId: "ai.example.custom.default",
        providerPluginId: "ai.example.custom", modelId: "custom-saved-model" },
    });
    await waitFor(() => body.textContent?.includes("Saved inference provider is unavailable"));
    advanceWizard(body, 1);
    expect(body.textContent).toContain("ai.example.custom.default");
    expect(body.textContent).toContain("custom-saved-model");
    expect(body.querySelector('input[name="inference-providers"]:checked')).toBeNull();
    buttonByLabel(body, "Next: Embeddings").click();
    expect(body.textContent).toContain("Saved inference selection is unavailable.");
    expect(lookup).not.toHaveBeenCalled();
    selectInferenceOnly(body, providerKey!);
    await reopenAfterLookup(3);
    await waitFor(() => body.textContent?.includes("Core status offline"));
    advanceWizard(body, 1);
    expect(body.textContent).toContain("Core status offline");
    expect(lookup).not.toHaveBeenCalled();
  });

  test("refresh retains valid choices and clears credentials and options when the owner changes", () => {
    const initial = onboardingSnapshot({ openAiDefaultConnectionAvailable: false });
    const [current, setCurrent] = createSignal(initial);
    const selection = createRoot(dispose => {
      activeDisposers.push(dispose);
      return createProviderSelection(current, "inference");
    });
    selection.hydrate(initial);
    selection.toggle("ollama", true);
    selection.setField("openai", "secret:api_key", "stale-owner-secret");
    selection.patch("openai", { savedSettings: { organization_id: "org-old" },
      options: [{ modelId: "gpt-5.6", availability: "available" }] });
    selection.reconcileSnapshot(initial);
    expect(selection.selectedKeys()).toEqual(["openai", "ollama"]);
    expect(selection.secretValues("openai")).toEqual({ api_key: "stale-owner-secret" });

    const changed = { ...initial, providers: initial.providers.map(item =>
      item.providerKey === "openai" ? { ...item, pluginId: "ai.example.replaced_owner" } : item) };
    selection.reconcileSnapshot(changed);
    setCurrent(changed);
    expect(selection.selectedKeys()).toEqual(["ollama"]);
    expect(selection.defaultKey()).toBe("ollama");
    expect(selection.secretValues("openai")).toEqual({});
    expect(selection.draft("openai").savedSettings).toEqual({});
    expect(selection.draft("openai").options).toEqual([]);
  });
});
