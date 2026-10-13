import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type { OnboardingOperations, OnboardingSnapshot } from "../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../contracts/plugins/pluginRegistry";
import { OnboardingCommandRejectedError } from "../../bridge/onboarding/onboardingClient";
import { OnboardingWizard } from "./OnboardingWizard";

const SECRET = "qualification-secret-canary";

describe("OnboardingWizard transient secret custody", () => {
  beforeEach(() => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    document.body.replaceChildren();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.replaceChildren();
  });

  test("keeps secret drafts when closing is cancelled, then clears them on confirmed close", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [openRequest, setOpenRequest] = createSignal<number>();
    const dispose = render(
      () => (
        <OnboardingWizard
          operations={operations()}
          agenticHost={undefined}
          registryOperations={registries()}
          openRequest={openRequest()}
        />
      ),
      host,
    );

    await openInferenceStep(document.body);
    setInput(password(document.body), SECRET);
    expect(password(document.body).value).toBe(SECRET);
    textButton(document.body, "Close").click();
    expect(password(document.body).value).toBe(SECRET);
    textButton(document.body, "Continue setup").click();
    expect(password(document.body).value).toBe(SECRET);
    expect(Boolean(dialog())).toBe(true);
    textButton(document.body, "Close").click();
    textButton(document.body, "Close setup").click();
    expect(Boolean(dialog())).toBe(false);
    expect(document.body.querySelector('input[type="password"]')).toBeNull();
    setOpenRequest(1);
    await waitFor(() => Boolean(dialog()));
    await openInferenceStep(document.body);

    expect(password(document.body).value).toBe("");
    expect(document.body.textContent).not.toContain(SECRET);
    dispose();
  });

  test("keeps selected provider drafts independent and clears secrets on deselection", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(
      () => (
        <OnboardingWizard
          operations={operations()}
          agenticHost={undefined}
          registryOperations={registries()}
        />
      ),
      host,
    );

    await openInferenceStep(document.body);
    setInput(password(document.body), SECRET);
    textButton(document.body, "Next: Embeddings").click();
    document.body.querySelector<HTMLInputElement>('input[name="embedding-providers"][value="openai"]')!.click();
    expect(password(document.body).value).toBe(SECRET);

    textButton(document.body, "Back").click();
    setInput(password(document.body), SECRET);
    document.body.querySelector<HTMLInputElement>('input[name="inference-providers"][value="openai"]')!.click();
    document.body.querySelector<HTMLInputElement>('input[name="inference-providers"][value="openai"]')!.click();
    expect(password(document.body).value).toBe("");
    expect(document.body.textContent).not.toContain(SECRET);
    dispose();
  });

  test.each([
    ["untrusted error", () => new Error(`Provider reflected ${SECRET}.`), "Onboarding operation failed without disclosing provider details."],
    ["definite vault precondition", () => Object.assign(new OnboardingCommandRejectedError("secret_backend_precondition_unavailable", []), { message: `Native diagnostic reflected ${SECRET}.` }), "OS credential storage is unavailable. Check the native credential service on the computer running Branespace."],
    ["generic vault failure", () => new OnboardingCommandRejectedError("onboarding_rejected", []), "Onboarding operation failed without disclosing provider details."],
  ])("clears the reactive field before %s settles", async (_kind, failure, explanation) => {
    let rejectPreparation: ((reason: Error) => void) | undefined;
    const pending = new Promise<never>((_resolve, reject) => {
      rejectPreparation = reject;
    });
    const prepareProvider = vi
      .fn<OnboardingOperations["prepareProvider"]>()
      .mockReturnValue(pending);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(
      () => (
        <OnboardingWizard
          operations={operations({ prepareProvider }, false)}
          agenticHost={undefined}
          registryOperations={registries()}
        />
      ),
      host,
    );

    await openInferenceStep(document.body);
    setInput(password(document.body), SECRET);
    const prepare = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Fetch inference models from OpenAI"]',
    );
    if (prepare === null) throw new Error("missing provider preparation button");
    prepare.click();
    await waitFor(() => prepareProvider.mock.calls.length === 1);

    expect(password(document.body).value).toBe("");
    expect(prepareProvider.mock.calls[0]?.[0].secretValues).toEqual({
      api_key: SECRET,
    });
    rejectPreparation?.(failure());
    await waitFor(() =>
      document.body.textContent?.includes(
        explanation,
      ),
    );
    expect(password(document.body).value).toBe("");
    expect(password(document.body).getAttribute("aria-invalid")).toBe("false");
    expect(prepareProvider).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).not.toContain(SECRET);
    expect(document.body.querySelector(".br-dialog-window__footer")?.textContent)
      .toContain(explanation);
    const currentPrepareButton = () => document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Fetch inference models from OpenAI"]',
    )!;
    await waitFor(() => !currentPrepareButton().disabled);
    currentPrepareButton().click();
    expect(password(document.body).getAttribute("aria-invalid")).toBe("true");
    expect(prepareProvider).toHaveBeenCalledTimes(1);
    dispose();
  });

  test("clears both role secrets before an ambiguous apply can settle", async () => {
    let rejectApply: ((reason: Error) => void) | undefined;
    const pending = new Promise<never>((_resolve, reject) => {
      rejectApply = reject;
    });
    const applyOnboarding = vi
      .fn<OnboardingOperations["applyOnboarding"]>()
      .mockReturnValue(pending);
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(
      () => (
        <OnboardingWizard
          operations={operations({ applyOnboarding })}
          agenticHost={undefined}
          registryOperations={registries()}
        />
      ),
      host,
    );

    await openInferenceStep(document.body);
    setInput(password(document.body), SECRET);
    textButton(document.body, "Next: Embeddings").click();
    textButton(document.body, "Next: Review").click();
    textButton(document.body, "Save and review permissions").click();
    await waitFor(() => applyOnboarding.mock.calls.length === 1);

    expect(password(document.body).value).toBe("");
    expect(applyOnboarding.mock.calls[0]?.[0].inference.secretValues).toEqual({
      api_key: SECRET,
    });
    rejectApply?.(new Error("Onboarding outcome is unknown."));
    await waitFor(() => document.body.textContent?.includes("outcome is unknown"));
    expect(applyOnboarding).toHaveBeenCalledTimes(1);
    expect(password(document.body).value).toBe("");
    expect(document.body.textContent).not.toContain(SECRET);
    dispose();
  });
});

async function openInferenceStep(root: ParentNode): Promise<void> {
  await waitFor(() => root.textContent?.includes("Choose a plugin source"));
  const registry = root.querySelector<HTMLElement>('[aria-labelledby="onboarding-step-registry"]');
  if (registry && !registry.hidden) {
    textButton(root, "Next: Inference").click();
  }
  await waitFor(() => root.textContent?.includes("Inference API key"));
}

function operations(
  overrides: Partial<OnboardingOperations> = {},
  defaultConnectionAvailable = true,
): OnboardingOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    inspectOnboarding:
      overrides.inspectOnboarding ??
      vi.fn().mockResolvedValue(snapshot(defaultConnectionAvailable)),
    prepareProvider: overrides.prepareProvider ?? unexpected,
    applyOnboarding: overrides.applyOnboarding ?? unexpected,
    onboardConnection: unexpected,
    listCompositionPresets: vi.fn().mockResolvedValue({
      defaultPresetId: null,
      presets: [],
    }),
    createCompositionPreset: unexpected,
    setDefaultCompositionPreset: unexpected,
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
    createEmbeddingTargetPreset: unexpected,
    setDefaultEmbeddingTargetPreset: unexpected,
    replaceEmbeddingTargetPreset: unexpected,
    deleteEmbeddingTargetPreset: unexpected,
    clearDefaultEmbeddingTargetPreset: unexpected,
  };
}

function registries(): PluginRegistryOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected registry operation")));
  return {
    listPluginRegistries: vi.fn().mockResolvedValue({
      recommended: {
        kind: "official",
        displayName: "Official branespace Registry",
        baseUrl: "https://registry.branespace.ai",
        allowInsecureHttp: false,
      },
      acquisitionAvailable: false,
      acquisitionUnavailableReason: "Metadata browsing only.",
      sources: [
        {
          sourceId: "registry_source_00000000000000000000000000000001",
          kind: "official",
          registryId: "ai.branespace.registry.official",
          displayName: "Official branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          apiBaseUrl: "https://registry.branespace.ai/api/registry/v1",
          protocolVersion: "1.0",
          anonymousAccess: true,
          enabled: true,
          priority: 0,
          allowInsecureHttp: false,
          identityDigest: `sha256:${"a".repeat(64)}`,
          revision: "rev_00000000000000000000000000000001",
          status: "active",
          createdAt: "2026-08-25T00:00:00.000Z",
          updatedAt: "2026-08-25T00:00:00.000Z",
          deletedAt: null,
          acquisitionReady: false,
          acquisitionAvailable: false,
          acquisitionUnavailableReason: "Metadata browsing only.",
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

function snapshot(defaultConnectionAvailable: boolean): OnboardingSnapshot {
  const plugin = (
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
      plugin("ai.branespace.core.models", "Models", "source"),
      plugin("ai.branespace.core.agent_runtime", "Agent runtime", "source"),
      plugin("ai.branespace.core.spatial_semantics", "Spatial", "source"),
      plugin("ai.branespace.core.agentic_engine", "Agentic engine"),
      plugin("ai.branespace.spatial.local_lexical", "Local spatial"),
    ],
    providers: [
      {
        ...plugin("ai.branespace.provider.openai", "OpenAI"),
        providerKey: "openai",
        kind: "cloud",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.openai.default",
        embeddingProviderId: "ai.branespace.provider.openai.embedding",
        connectionTypeId: "ai.branespace.provider.openai.connection.account",
        requiredSecretNames: ["api_key"],
        suggestedModelIds: ["gpt-5.6"],
        suggestedEmbeddingModelIds: ["text-embedding-3-small"],
        suggestedBaseUrl: null,
        connectionConfigured: defaultConnectionAvailable,
        defaultConnectionAvailable,
      },
      {
        ...plugin("ai.branespace.provider.ollama", "Ollama"),
        providerKey: "ollama",
        kind: "local",
        supportState: "supported",
        modelProviderId: "ai.branespace.provider.ollama.local",
        embeddingProviderId: "ai.branespace.provider.ollama.embedding",
        connectionTypeId: "ai.branespace.provider.ollama.connection.runtime",
        requiredSecretNames: [],
        suggestedModelIds: ["local-inference"],
        suggestedEmbeddingModelIds: ["local-embedding"],
        suggestedBaseUrl: "http://127.0.0.1:11434",
        connectionConfigured: true,
        defaultConnectionAvailable: true,
      },
      {
        ...plugin("ai.branespace.provider.anthropic", "Anthropic"),
        providerKey: "anthropic",
        kind: "cloud",
        supportState: "contract_only",
        modelProviderId: null,
        embeddingProviderId: null,
        connectionTypeId: "ai.branespace.provider.anthropic.connection.account",
        requiredSecretNames: ["api_key"],
        suggestedModelIds: [],
        suggestedEmbeddingModelIds: [],
        suggestedBaseUrl: null,
        connectionConfigured: false,
        defaultConnectionAvailable: false,
      },
    ],
  };
}

function password(root: ParentNode): HTMLInputElement {
  const found = root.querySelector<HTMLInputElement>('input[type="password"]');
  if (found === null) throw new Error("missing password input");
  return found;
}

function dialog(): HTMLDivElement | null {
  const found = document.querySelector<HTMLDivElement>('[role="dialog"].onboarding');
  return found;
}

function textButton(root: ParentNode, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll<HTMLButtonElement>("button")).find(
    (candidate) => candidate.textContent?.replace(/\s+/gu, " ").trim() === label
      || candidate.getAttribute("aria-label") === label,
  );
  if (found === undefined) throw new Error(`missing button: ${label}`);
  return found;
}

function setInput(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new InputEvent("input", { bubbles: true, data: value }));
}

async function waitFor(predicate: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    if (predicate()) return;
    await new Promise((resolve) => window.setTimeout(resolve, 0));
  }
  throw new Error("condition was not met");
}
