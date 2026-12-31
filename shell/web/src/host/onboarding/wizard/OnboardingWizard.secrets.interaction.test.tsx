import { createRoot, createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, onTestFinished, test, vi } from "vitest";

import type { OnboardingOperations, OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import type { PluginRegistryOperations } from "../../../contracts/plugins/pluginRegistry";
import { OnboardingCommandRejectedError } from "../../../bridge/onboarding/onboardingClient";
import { OnboardingWizard } from "./OnboardingWizard";
import { OllamaSetupPanel, ProviderSetupTable } from "../providers/ProviderSetupTable";
import { createProviderSelection } from "../providers/providerSelection";
import {
  agenticHost,
  appliedOnboardingSnapshot,
  buttonByLabel as textButton,
  chooseLocalInference,
  deferred,
  inferenceSelection,
  labeledControl,
  runtimeStatus,
  onboardingOperations,
  onboardingPlugin,
  onboardingSnapshot,
  registryOperations,
  setLabeledInput,
  waitFor,
} from "./onboarding.test.fixture";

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
    ["untrusted error", () => new Error(`Provider reflected ${SECRET}.`), "Branespace could not confirm the provider connection."],
    ["definite vault precondition", () => Object.assign(new OnboardingCommandRejectedError("secret_backend_precondition_unavailable", []), { message: `Native diagnostic reflected ${SECRET}.` }), "OS credential storage is unavailable. Ensure the native credential service or OS keyring is running and unlocked on the computer running Branespace."],
    ["missing required credentials", () => new OnboardingCommandRejectedError("provider_credentials_required", []), "Enter the required credentials for this provider."],
    ["plugin replacement", () => Object.assign(new OnboardingCommandRejectedError("plugin_release_review_required", []), { message: SECRET }), "Review and apply the replacement in Plugins"],
    ["generic failure", () => new OnboardingCommandRejectedError("onboarding_rejected", []), "Branespace could not confirm the provider connection."],
    ["unrecognized code", () => new OnboardingCommandRejectedError(SECRET, []), "Branespace could not confirm the provider connection."],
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
    setLabeledInput(document, "Organization ID", "org-retry");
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
    expect(labeledControl(document, "Organization ID").value).toBe("org-retry");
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

  test.each([[8, "reuse"], [13, "fetch"], [13, "apply"]] as const)("retains connection fields after Fetch models (budget %s, credential %s)", async (budget, credential) => {
    let configured = false;
    const value = (): OnboardingSnapshot => {
      const base = snapshot(true);
      return { ...base, providers: [{ ...base.providers[0]!,
        defaultConnectionAvailable: configured, connectionConfigured: configured,
        connectionSettingsSchema: { type: "object", properties: {
          organization_id: { type: "string", title: "Organization ID" },
          web_search_action_budget: { type: "integer", title: "Web search action budget", default: 8, minimum: 1, maximum: 32 },
        } },
      }, ...base.providers.slice(1)] };
    };
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>(async () => {
      configured = true;
      return { state: "prepared", providerKey: "openai", completedSteps: [], restartRequired: false };
    });
    const applyOnboarding = vi.fn<OnboardingOperations["applyOnboarding"]>().mockResolvedValue({
      state: "configured", completedSteps: [], inferencePresetId: "inference", embeddingPresetId: "embedding", restartRequired: false,
    });
    const dispose = render(() => <OnboardingWizard operations={operations({
      inspectOnboarding: vi.fn(async () => applyOnboarding.mock.calls.length ? appliedOnboardingSnapshot(value(), "inference") : value()),
      prepareProvider, applyOnboarding,
    })} agenticHost={agenticHost({})} registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      expect(labeledControl(document, "Web search action budget").value).toBe("8");
      setLabeledInput(document, "Web search action budget", String(budget));
      setLabeledInput(document, "Organization ID", "org-fixture");
      setInput(password(document), SECRET);
      const fetchModels = () => textButton(document, "Fetch inference models from OpenAI");
      fetchModels().click();
      await waitFor(() => prepareProvider.mock.calls.length === 1 && !fetchModels().disabled);
      expect(prepareProvider.mock.calls[0]?.[0]).toEqual({ providerKey: "openai",
        settings: { organization_id: "org-fixture", web_search_action_budget: budget }, secretValues: { api_key: SECRET } });
      expect(labeledControl(document, "Web search action budget").value).toBe(String(budget));
      expect(labeledControl(document, "Organization ID").value).toBe("org-fixture");
      expect(password(document).value).toBe("");
      fetchModels().click();
      await waitFor(() => !fetchModels().disabled);
      expect(prepareProvider).toHaveBeenCalledOnce();
      expect(password(document).getAttribute("aria-invalid")).toBe("false");
      // Editing requires a credential again; reverting the edit reuses the saved connection.
      setLabeledInput(document, "Web search action budget", String(budget + 1));
      fetchModels().click();
      expect(password(document).getAttribute("aria-invalid")).toBe("true");
      setLabeledInput(document, "Web search action budget", String(budget));
      expect(password(document).getAttribute("aria-invalid")).toBe("false");
      if (credential !== "reuse") setInput(password(document), "replacement-key-canary");
      if (credential === "fetch") {
        fetchModels().click();
        await waitFor(() => prepareProvider.mock.calls.length === 2 && !fetchModels().disabled);
        expect(prepareProvider.mock.calls[1]?.[0]).toMatchObject({
          settings: { organization_id: "org-fixture", web_search_action_budget: budget },
          secretValues: { api_key: "replacement-key-canary" },
        });
      }
      textButton(document, "Next: Embeddings").click();
      await waitFor(() => !textButton(document, "Next: Review").disabled);
      textButton(document, "Next: Review").click();
      textButton(document, "Save and review permissions").click();
      await waitFor(() => applyOnboarding.mock.calls.length === 1);
      expect(applyOnboarding.mock.calls[0]?.[0].inference).toMatchObject(credential === "apply" ? {
        settings: { organization_id: "org-fixture", web_search_action_budget: budget },
        secretValues: { api_key: "replacement-key-canary" },
      } : { settings: {}, secretValues: {} });
      expect(prepareProvider).toHaveBeenCalledTimes(credential === "fetch" ? 2 : 1);
      await waitFor(() => document.querySelector("#onboarding-step-permissions")?.textContent === "Review permissions");
      expect(labeledControl(document, "Web search action budget").value).toBe(String(budget));
    } finally { dispose(); }
  });

  test("tracks acknowledged settings separately from newer edits, including nested and false values", () => {
    const value = snapshot(true);
    const selection = inferenceSelection(value);
    expect(selection.settings("openai")).toEqual({}); // Existing saved values are unknown to this form.
    const submitted = { zero: 0, enabled: false, nested: { targets: ["a", "b"], label: "first" } };
    selection.patch("openai", { settings: submitted });
    selection.patch("openai", { settings: { ...submitted, zero: 1 } });
    selection.acknowledgeSettings("openai", submitted);
    expect(selection.pendingSettings("openai")).toEqual({ ...submitted, zero: 1 });
    selection.patch("openai", { settings: {
      nested: { label: "first", targets: ["a", "b"] }, enabled: false, zero: 0,
    } });
    expect(selection.pendingSettings("openai")).toEqual({});
    selection.hydrate(value);
    expect(selection.settings("openai")).toEqual(submitted);
    expect(selection.pendingSettings("openai")).toEqual({});
    selection.patch("openai", { settings: { ...submitted, nested: { ...submitted.nested, targets: ["b", "a"] } } });
    expect(selection.pendingSettings("openai")).toEqual(selection.settings("openai"));
  });

  test("keeps an independent embedding draft pending when inference replaces their shared saved connection", async () => {
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>().mockResolvedValue({
      state: "prepared", providerKey: "openai", completedSteps: [], restartRequired: false,
    });
    const dispose = render(() => <OnboardingWizard operations={operations({ prepareProvider })}
      agenticHost={undefined} registryOperations={registries()} />, document.body);
    const toggle = (role: string, key: string) =>
      document.querySelector<HTMLInputElement>(`input[name="${role}-providers"][value="${key}"]`)!.click();
    const fields = (role: string) => document.querySelector(`[aria-label="OpenAI ${role} options"]`)!;
    try {
      await openInferenceStep(document.body);
      chooseLocalInference(document, "local-inference");
      toggle("inference", "openai");
      textButton(document, "Next: Embeddings").click();
      toggle("embedding", "openai");
      toggle("embedding", "ollama");
      setLabeledInput(fields("embedding"), "Organization ID", "org-embedding");
      setInput(password(fields("embedding")), SECRET);
      textButton(document, "Fetch embedding models from OpenAI").click();
      await waitFor(() => prepareProvider.mock.calls.length === 1 && !textButton(document, "Back").disabled);
      textButton(document, "Back").click();
      toggle("inference", "openai");
      toggle("inference", "ollama");
      setLabeledInput(fields("inference"), "Organization ID", "org-inference");
      setInput(password(fields("inference")), SECRET);
      textButton(document, "Fetch inference models from OpenAI").click();
      await waitFor(() => prepareProvider.mock.calls.length === 2 && !textButton(document, "Back").disabled);
      toggle("inference", "ollama");
      toggle("inference", "openai");
      textButton(document, "Next: Embeddings").click();
      expect(labeledControl(fields("embedding"), "Organization ID").value).toBe("org-embedding");
      expect(textButton(document, "Fetch embedding models from OpenAI").disabled).toBe(false);
      textButton(document, "Fetch embedding models from OpenAI").click();
      expect(password(fields("embedding")).getAttribute("aria-invalid")).toBe("true");
      expect(prepareProvider).toHaveBeenCalledTimes(2);
    } finally { dispose(); }
  });

  test("requires all credentials when replacing an existing connection with no visible settings", () => {
    const base = snapshot(true);
    const value = { ...base, providers: [{ ...base.providers[0]!, connectionSecretRequirements: {
      api_key: { displayName: "API key", required: true }, client_secret: { displayName: "Client secret", required: true },
    } }] };
    const selection = inferenceSelection(value);
    selection.setField("openai", "secret:api_key", SECRET);
    expect(selection.validate("openai", true)).toContain("Client secret is required");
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

  test("submits declared connection fields and every secret separately from settings", async () => {
    const base = snapshot(false);
    const value: OnboardingSnapshot = { ...base, providers: [{ ...base.providers[0]!,
      connectionSettingsSchema: { type: "object", required: ["endpoint"], properties: {
        endpoint: { type: "string", title: "Endpoint" },
        cache: { type: "boolean", title: "Cache results", description: "Reuse previous results." },
      } },
      connectionSecretRequirements: {
        api_key: { displayName: "API key", required: true },
        service_account_json: { displayName: "Service account JSON", required: true },
      },
    }, ...base.providers.slice(1)] };
    const prepareProvider = vi.fn().mockRejectedValue(new Error("synthetic failure"));
    const dispose = render(() => <OnboardingWizard operations={operations({
      inspectOnboarding: vi.fn().mockResolvedValue(value), prepareProvider,
    }, false)} agenticHost={undefined} registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      const label = [...document.querySelectorAll("label")].find((item) => item.textContent?.includes("Endpoint"))!;
      setInput(document.getElementById(label.htmlFor) as HTMLInputElement, "https://example.openai.azure.com");
      const secrets = [...document.querySelectorAll<HTMLInputElement>('input[type="password"]')];
      expect(secrets.map(input => input.labels?.[0]?.textContent?.trim())).toEqual(["API key *", "Service account JSON *"]);
      document.querySelector<HTMLButtonElement>('[aria-label="About Cache results"]')!.click();
      expect(document.querySelector<HTMLInputElement>('[aria-label="Cache results"]')!.checked).toBe(false);
      setInput(secrets[0]!, SECRET);
      setInput(secrets[1]!, '{"fixture":"private"}');
      textButton(document, "Fetch inference models from OpenAI").click();
      await waitFor(() => prepareProvider.mock.calls.length === 1);
      expect(prepareProvider).toHaveBeenCalledWith({ providerKey: "openai",
        settings: { endpoint: "https://example.openai.azure.com" },
        secretValues: { api_key: SECRET, service_account_json: '{"fixture":"private"}' },
      });
      expect(secrets.every((input) => input.value === "")).toBe(true);
      expect(document.body.textContent).not.toContain(SECRET);
    } finally { dispose(); }
  });

  test.each(["cloud", "local"] as const)("manual %s model entry works without a catalogue and preserves explicit unavailable facts", async (kind) => {
    const base = snapshot(true);
    const value: OnboardingSnapshot = { ...base, providers: [{ ...base.providers[0]!, kind, suggestedModelIds: [] }] };
    const selection = inferenceSelection(value);
    const dispose = render(() => <ProviderSetupTable selection={selection} snapshot={value}
      busy={false} discoveryDisabled={() => false} discover={() => undefined} />, document.body);
    try {
      const picker = document.querySelector<HTMLElement>(".onboarding__model-combobox [role=combobox]")!;
      const manual = textButton(document, "Enter model ID manually");
      picker.focus();
      manual.focus();
      expect(selection.error("openai", "modelId")).toBeUndefined();
      manual.blur();
      expect(selection.error("openai", "modelId")).toContain("Choose an exact inference model");
      manual.click();
      const input = document.querySelector<HTMLInputElement>(".onboarding__model-combobox input")!;
      setInput(input, "my-deployment");
      selection.applyOptions("openai", []);
      expect(selection.validate("openai")).toBeUndefined();
      expect(selection.draft("openai").modelId).toBe("my-deployment");
      selection.applyOptions("openai", [{ modelId: "my-deployment", availability: "unavailable" }]);
      expect(selection.validate("openai")).toContain("confirmed compatible");
    } finally { dispose(); }
  });

  test.each([["", true], [SECRET, true], [SECRET, false]] as const)("local catalog discovery keeps its optional key in provider preparation (%s, catalog %s)", async (apiKey, catalogAvailable) => {
    const base = snapshot(false);
    let configured = false;
    const value = (): OnboardingSnapshot => ({ ...base, providers: [{ ...base.providers[0]!,
      providerKey: "vllm", label: "vLLM", kind: "local", pluginId: "ai.branespace.provider.vllm",
      modelProviderId: "ai.branespace.provider.vllm.local", embeddingProviderId: "ai.branespace.provider.vllm.embedding",
      connectionTypeId: "ai.branespace.provider.vllm.connection.runtime", requiredSecretNames: [],
      suggestedModelIds: [], suggestedEmbeddingModelIds: [], suggestedBaseUrl: "http://127.0.0.1:8000",
      connectionSettingsSchema: { type: "object", required: ["base_url"], properties: {
        base_url: { type: "string", title: "vLLM base URL", default: "http://127.0.0.1:8000" },
        authentication_required: { type: "boolean", title: "Authenticate with API key", default: Boolean(apiKey) },
      } },
      connectionSecretRequirements: { api_key: { displayName: "API key", required: false } },
      connectionConfigured: configured, defaultConnectionAvailable: configured,
    }] });
    const prepareProvider = vi.fn<OnboardingOperations["prepareProvider"]>(async () => {
      configured = true;
      return { state: "prepared", providerKey: "vllm", completedSteps: [], restartRequired: false };
    });
    const accountModels = vi.fn().mockResolvedValue({
      state: "ready", reason: null, requestedProviderId: "ai.branespace.provider.vllm.local",
      providerId: "ai.branespace.provider.vllm.local", providerPluginId: "ai.branespace.provider.vllm",
      capabilityName: "model.infer", providerClass: "local_runtime", dataEgressClass: "local_process",
      connectionTypeId: "ai.branespace.provider.vllm.connection.runtime", providerArtifactDigest: `sha256:${"b".repeat(64)}`,
      models: [{ modelId: "served-chat", classification: "account_available", ownedBy: null, createdAt: null }],
    });
    if (!catalogAvailable) accountModels.mockRejectedValueOnce(new Error("No catalog facet."));
    const modelOptions = vi.fn().mockResolvedValue({ state: "ready", reason: null,
      requestedProviderId: "ai.branespace.provider.vllm.local", providerId: "ai.branespace.provider.vllm.local",
      providerPluginId: "ai.branespace.provider.vllm", capabilityName: "model.infer",
      providerClass: "local_runtime", dataEgressClass: "local_process",
      connectionTypeId: "ai.branespace.provider.vllm.connection.runtime", providerArtifactDigest: `sha256:${"b".repeat(64)}`,
      options: [{ modelId: "served-chat", availability: "available" }],
    });
    const dispose = render(() => <OnboardingWizard operations={operations({
      inspectOnboarding: vi.fn(async () => value()), prepareProvider,
    })} agenticHost={agenticHost({ listProviderAccountModels: accountModels, listModelOptions: modelOptions })}
      registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      expect(password(document).required).toBe(false);
      if (apiKey) setInput(password(document), apiKey);
      textButton(document, "Fetch inference models from vLLM").click();
      await waitFor(() => accountModels.mock.calls.length === 1);
      expect(prepareProvider).toHaveBeenCalledWith({ providerKey: "vllm",
        settings: { base_url: "http://127.0.0.1:8000", authentication_required: Boolean(apiKey) }, secretValues: apiKey ? { api_key: apiKey } : {},
      });
      expect(accountModels).toHaveBeenCalledWith("ai.branespace.provider.vllm.local", { signal: expect.any(AbortSignal) });
      await waitFor(() => !textButton(document, "Fetch inference models from vLLM").disabled);
      expect(document.querySelector<HTMLInputElement>(".onboarding__model-combobox input")?.value).toBe("");
      textButton(document, "Show inference models").click();
      const option = [...document.querySelectorAll<HTMLElement>('[role="option"]')]
        .find((item) => item.textContent?.includes("served-chat"))!;
      if (catalogAvailable) expect(option.textContent).toContain("compatibility unconfirmed");
      option.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
      option.click();
      await waitFor(() => document.querySelector<HTMLInputElement>(".onboarding__model-combobox input")?.value === "served-chat");
      if (catalogAvailable) expect(modelOptions).not.toHaveBeenCalled();
      else expect(modelOptions).toHaveBeenCalledWith("ai.branespace.provider.vllm.local", { signal: expect.any(AbortSignal) });
      expect(password(document).value).toBe("");
      expect(document.body.textContent).not.toContain(SECRET);
      expect(document.body.textContent).not.toContain("Check and review setup");
      expect(document.querySelector<HTMLInputElement>(".onboarding__model-combobox input")?.value).toBe("served-chat");
      textButton(document, "Next: Embeddings").click();
      expect(document.body.textContent).toContain("Choose embeddings");
    } finally { dispose(); }
  });

  test("uses the verified local models through provider refresh, review and save on a fresh install", async () => {
    const base = onboardingSnapshot({ openAiDefaultConnectionAvailable: false, ollamaDefaultConnectionAvailable: false });
    const fresh = { ...base, ollamaCliAvailable: false, suggestedEmbeddingProviderKey: "openai",
      providers: base.providers.map(p => p.providerKey === "ollama" ? { ...p, suggestedEmbeddingModelIds: [] } : p) };
    const connected = { ...fresh, providers: fresh.providers.map(p => p.providerKey === "ollama"
      ? { ...p, defaultConnectionAvailable: true, runtimeLoaded: true } : p) };
    const model = "nomic-embed-text:v1.5";
    const status = runtimeStatus("review");
    const review = { ...status, plan: { ...status.plan!, inference_model: "qwen3:4b-instruct", embedding_model: model,
      runtime_state: "installed" as const, runtime_path: "/Applications/Ollama.app/Contents/Resources/ollama",
      release_version: "", asset_name: "", asset_url: "", asset_sha256: "", asset_bytes: 0 } };
    const ready = { ...review, state: "ready" as const };
    const runtimeSetup = { inspect: vi.fn().mockResolvedValueOnce(runtimeStatus("idle")).mockResolvedValue(ready),
      review: vi.fn().mockResolvedValue(review), approve: vi.fn().mockResolvedValue(ready), cancel: vi.fn() };
    const inspectOnboarding = vi.fn().mockResolvedValueOnce(fresh).mockResolvedValueOnce(connected);
    const prepareProvider = vi.fn().mockResolvedValue({ restartRequired: false });
    const applyOnboarding = vi.fn().mockResolvedValue({ inferencePresetId: "chat", embeddingPresetId: "search", restartRequired: false });
    const ops = operations({ inspectOnboarding, prepareProvider, applyOnboarding, runtimeSetup });
    const dispose = render(() => <OnboardingWizard operations={ops} agenticHost={undefined}
      registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      const choice = (name: string, value: string) => document.querySelector<HTMLInputElement>(`input[name="${name}"][value="${value}"]`)!;
      const step = document.querySelector('[aria-labelledby="onboarding-step-inference"]:not([hidden])')!;
      expect(step.textContent).toMatch(/Set up local Ollama.*Check and review setup.*no cloud API key.*Deselect/i);
      choice("inference-providers", "ollama").click();
      expect(step.textContent).not.toContain("couldn’t find the Ollama command");
      expect(textButton(step, "Set up local Ollama").getAttribute("aria-expanded")).toBe("true");
      textButton(document, "Next: Embeddings").click();
      expect(step.querySelector('[aria-label="Ollama inference options"] .onboarding__provider-model .br-error')?.textContent)
        .toContain("Check and review setup");
      expect(prepareProvider).not.toHaveBeenCalled();
      expect(runtimeSetup.review).not.toHaveBeenCalled();
      expect(runtimeSetup.approve).not.toHaveBeenCalled();
      const field = "Local embedding model to download";
      const inference = "Local inference model to download";
      expect(labeledControl(document, inference).value).toBe("");
      const panel = step.querySelector(".onboarding__runtime-setup")!;
      const library = panel.querySelector('a[href="https://ollama.com/library"][rel~="noreferrer"]');
      expect(library?.textContent).toContain("Browse Ollama");
      expect(panel.textContent).toContain("Enter both model IDs to check setup, even if Ollama is stopped");
      expect([...panel.querySelectorAll("button")].some(button => button.textContent === "Check and review setup")).toBe(false);
      expect(labeledControl(document, field).value).toBe("qwen3-embedding:0.6b");
      setLabeledInput(document, inference, "qwen3:0.6b");
      expect(step.textContent).not.toContain("This small model");
      setLabeledInput(document, inference, "qwen3:4b-instruct");
      expect(step.textContent).not.toContain("This small model");
      setLabeledInput(document, field, model);
      textButton(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("Install or prepare Ollama and models"));
      expect(runtimeSetup.review).toHaveBeenCalledWith(expect.objectContaining({ inferenceModel: "qwen3:4b-instruct", embeddingModel: model }));
      expect(step.textContent).toContain("Ollama is installed");
      expect(step.textContent).toContain("may be stopped");
      expect(runtimeSetup.approve).not.toHaveBeenCalled();
      textButton(document, "Install or prepare Ollama and models").click();
      await waitFor(() => document.body.textContent?.includes("Use these models"));
      expect(step.textContent).not.toContain("may be stopped");
      textButton(document, "Use these models").click();
      await waitFor(() => inspectOnboarding.mock.calls.length > 1 && !textButton(document, "Next: Embeddings").disabled);
      expect(labeledControl(document, field).value).toBe(model);
      expect(step.textContent).not.toContain("This small model");
      expect(choice("inference-default", "ollama").checked).toBe(true);
      expect(choice("inference-providers", "openai").checked).toBe(false);
      textButton(document, "Next: Embeddings").click();
      expect(choice("embedding-default", "ollama").checked).toBe(true);
      expect(choice("embedding-providers", "openai").checked).toBe(false);
      textButton(document, "Next: Review").click();
      expect(document.querySelector(".onboarding__review-table")?.textContent).toContain(`Ollama (${model})`);
      const local = connected.providers.find(p => p.providerKey === "ollama")!;
      inspectOnboarding.mockResolvedValue({
        ...appliedOnboardingSnapshot(connected), suggestedEmbeddingProviderKey: "ollama",
        defaultInference: { presetId: "chat", providerKey: "ollama", providerId: local.modelProviderId,
          providerPluginId: local.pluginId, modelId: "qwen3:4b-instruct" },
        defaultEmbedding: { presetId: "search", providerKey: "ollama", providerId: local.embeddingProviderId,
          providerPluginId: local.pluginId, modelId: model },
      });
      textButton(document, "Save and review permissions").click();
      await waitFor(() => document.body.textContent?.includes("Both saved models match"));
      expect(applyOnboarding).toHaveBeenCalledOnce();
      expect(applyOnboarding).toHaveBeenCalledWith(expect.objectContaining({
        inference: expect.objectContaining({ providerKey: "ollama", modelId: "qwen3:4b-instruct" }),
        embedding: { providerKey: "ollama", modelId: model, settings: {}, secretValues: {} },
      }));
      expect(prepareProvider.mock.calls.every(([input]) => input.providerKey === "ollama")).toBe(true);
      expect(runtimeSetup.approve).toHaveBeenCalledOnce();
    } finally { dispose(); }
  });

  test.each(["saved", "radio", "edited", "reselected", "credential", "fetch"])("keeps a %s embedding choice when using verified local models", source => {
    const base = onboardingSnapshot(), cloud = base.providers[0]!;
    const current = { ...base, suggestedEmbeddingProviderKey: "openai", hasDefaultEmbeddingPreset: source === "saved",
      defaultEmbedding: source !== "saved" ? null : { presetId: "prior", providerKey: cloud.providerKey,
        providerId: cloud.embeddingProviderId!, providerPluginId: cloud.pluginId, modelId: "saved-embedding" } };
    createRoot(dispose => {
      onTestFinished(dispose);
      const selection = createProviderSelection(() => current, "embedding");
      selection.hydrate(current);
      if (source === "radio") selection.setDefault("openai");
      if (source === "edited") selection.setField("openai", "modelId", "custom-embedding");
      if (source === "credential") { selection.setField("openai", "secret:api_key", SECRET); selection.clearSecret("openai"); }
      if (source === "fetch") selection.keepProvider("openai");
      if (source === "reselected") { selection.toggle("openai", false); selection.toggle("openai", true); }
      selection.useVerifiedModel("ollama", "local-model");
      expect(selection.defaultKey()).toBe("openai");
      expect(selection.selectedKeys()).toEqual(["openai", "ollama"]);
      expect(selection.draft("ollama").modelId).toBe("local-model");
    });
  });

  test("explains a saved Ollama address, failed discovery and a manually repeated chat ID before and after Review", async () => {
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const applyOnboarding = vi.fn().mockRejectedValue(new OnboardingCommandRejectedError("runtime_composition_unavailable", []));
    const initial = { ...snapshot(true), ollamaCliAvailable: false };
    const local = initial.providers[1]!;
    const saved = { providerKey: "ollama", providerPluginId: local.pluginId, modelId: "qwen3:0.6b" };
    const inspectOnboarding = vi.fn().mockResolvedValueOnce(initial).mockResolvedValue({
      ...appliedOnboardingSnapshot(initial), readinessState: "repair_required",
      defaultInference: { ...saved, providerId: local.modelProviderId, presetId: "chat" },
      defaultEmbedding: { ...saved, providerId: local.embeddingProviderId, presetId: "embedding" },
    });
    const host = agenticHost({ listModelOptions: vi.fn().mockResolvedValue({ state: "unavailable", options: [] }) });
    const dispose = render(() => <OnboardingWizard operations={operations({ inspectOnboarding, runtimeSetup, applyOnboarding })}
      agenticHost={host} registryOperations={registries()} />, document.body);
    try {
      const active = () => document.querySelector('.onboarding__panel:not([hidden])')!;
      const manual = (role: string) => {
        textButton(active(), "Enter model ID manually").click();
        setLabeledInput(active(), role + " model ID", "qwen3:0.6b");
      };
      await openInferenceStep(document.body);
      active().querySelector<HTMLInputElement>('input[name="inference-providers"][value="openai"]')!.click();
      active().querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
      await waitFor(() => !textButton(active(), "Enter model ID manually").disabled);
      textButton(active(), "Fetch inference models from Ollama").click();
      await waitFor(() => document.body.textContent?.includes("Ollama model discovery is unavailable"));
      expect(document.body.textContent).toMatch(/Ollama model discovery is unavailable\.[^.]*Check and review setup/);
      manual("Inference");
      const guidance = active().textContent;
      textButton(document, "Next: Embeddings").click();
      textButton(active(), "Fetch embedding models from Ollama").click();
      await waitFor(() => document.body.textContent?.includes("Ollama embedding model discovery is unavailable"));
      manual("Embedding");
      const embedding = active().textContent;
      textButton(document, "Next: Review").click();
      textButton(document, "Save and review permissions").click();
      await waitFor(() => document.body.textContent?.includes("Core could not assemble"));
      expect(guidance).toContain("Entering a model ID does not install");
      expect(guidance).not.toContain("This small model");
      expect(embedding).not.toContain("This small model");
      expect(document.body.textContent).toContain("Some settings may already be saved");
      expect(embedding).toContain("Connection saved");
      for (const step of [embedding, active().textContent]) {
        expect(step).toContain("Check that it supports embeddings");
        expect(step).toContain("Set up local Ollama");
      }
      textButton(document, "Back").click();
      expect(labeledControl(active(), "Embedding model ID").value).toBe("qwen3:0.6b");
      expect(runtimeSetup.approve).not.toHaveBeenCalled();
      expect(applyOnboarding).toHaveBeenCalledOnce();
    } finally { dispose(); }
  });

  test("offers a route from embedding-only Ollama back to setup after an unrelated Review failure", async () => {
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const applyOnboarding = vi.fn().mockRejectedValue(new OnboardingCommandRejectedError("runtime_composition_unavailable", []));
    const ops = operations({ runtimeSetup, applyOnboarding });
    const dispose = render(() => <OnboardingWizard operations={ops} agenticHost={undefined}
      registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      textButton(document, "Next: Embeddings").click();
      const active = () => document.querySelector('.onboarding__panel:not([hidden])')!;
      expect(active().textContent).toContain("Set up local Ollama");
      expect(active().textContent).toContain("For embeddings only");
      textButton(document, "Next: Review").click();
      textButton(document, "Save and review permissions").click();
      await waitFor(() => document.body.textContent?.includes("Core could not assemble"));
      expect(active().textContent).toContain("Set up local Ollama");
      expect(active().textContent).not.toContain("Ollama is missing");
      textButton(document, "Back").click();
      textButton(document, "Back").click();
      active().querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
      textButton(active(), "Set up local Ollama").click();
      expect(labeledControl(active(), "Local inference model to download").value).toBe("local-inference");
      expect(textButton(active(), "Check and review setup").disabled).toBe(false);
      active().querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
      expect(active().querySelector<HTMLInputElement>('input[name="inference-default"][value="openai"]')!.checked).toBe(true);
      textButton(document, "Next: Embeddings").click();
      expect(active().querySelector<HTMLInputElement>('input[name="embedding-default"][value="ollama"]')!.checked).toBe(true);
      expect(runtimeSetup.review).not.toHaveBeenCalled();
      expect(runtimeSetup.approve).not.toHaveBeenCalled();
      expect(applyOnboarding).toHaveBeenCalledOnce();
    } finally { dispose(); }
  });

  test("Ollama setup offers explicit release repair and preserves the connection on a fresh review", async () => {
    const openRepair = vi.fn();
    const pluginId = snapshot(true).providers.find(p => p.providerKey === "ollama")!.pluginId;
    const failure = new OnboardingCommandRejectedError("plugin_release_review_required", [], [pluginId]);
    const prepareProvider = vi.fn().mockRejectedValueOnce(Object.assign(failure, { message: SECRET }))
      .mockResolvedValue({ restartRequired: false });
    const runtimeSetup = { inspect: vi.fn().mockResolvedValue(runtimeStatus("review")),
      review: vi.fn().mockResolvedValue(runtimeStatus("review")), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <OnboardingWizard operations={operations({ prepareProvider, runtimeSetup })}
      onOpenPluginRepair={openRepair} agenticHost={undefined} registryOperations={registries()} />, document.body);
    try {
      await openInferenceStep(document.body);
      document.querySelector<HTMLInputElement>('input[name="inference-providers"][value="ollama"]')!.click();
      textButton(document, "Set up local Ollama").click();
      await waitFor(() => document.body.textContent?.includes("Install or prepare Ollama and models"));
      textButton(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("Review Ollama"));
      expect(document.body.textContent).not.toContain(SECRET);
      expect(document.body.textContent).not.toContain("Ollama could not be checked");
      expect(document.body.textContent).not.toContain("Install or prepare Ollama and models");
      expect(openRepair).not.toHaveBeenCalled();
      textButton(document, "Review Ollama").click();
      expect(openRepair).toHaveBeenCalledWith(pluginId);
      expect(runtimeSetup.review).not.toHaveBeenCalled();
      textButton(document, "Check and review setup").click();
      await waitFor(() => runtimeSetup.review.mock.calls.length === 1);
      await waitFor(() => document.body.textContent?.includes("Install or prepare Ollama and models"));
      expect(document.body.textContent).not.toContain("Review Ollama");
      expect(prepareProvider).toHaveBeenCalledWith({ providerKey: "ollama", settings: {}, secretValues: {} });
      expect(runtimeSetup.approve).not.toHaveBeenCalled();
    } finally { dispose(); }
  });
});

async function openInferenceStep(root: ParentNode): Promise<void> {
  await waitFor(() => root.textContent?.includes("Choose a plugin source"));
  const registry = root.querySelector<HTMLElement>('[aria-labelledby="onboarding-step-registry"]');
  if (registry && !registry.hidden) {
    textButton(root, "Next: Inference").click();
  }
  await waitFor(() => !!root.querySelector('[aria-labelledby="onboarding-step-inference"]:not([hidden]) input[type="password"]'));
}

function operations(
  overrides: Partial<OnboardingOperations> = {},
  defaultConnectionAvailable = true,
): OnboardingOperations {
  return {
    ...onboardingOperations({
      ...overrides,
      inspectOnboarding: overrides.inspectOnboarding ??
        vi.fn().mockResolvedValue(snapshot(defaultConnectionAvailable)),
      onboardConnection: vi.fn(() => Promise.reject(new Error("unexpected operation"))),
    }),
    runtimeSetup: overrides.runtimeSetup,
  };
}

function registries(): PluginRegistryOperations {
  return registryOperations({
    displayName: "Official branespace Registry",
    acquisitionUnavailableReason: "Metadata browsing only.",
    timestamp: "2026-08-25T00:00:00.000Z",
  });
}

function snapshot(defaultConnectionAvailable: boolean): OnboardingSnapshot {
  const { providers: [openai, ollama], suggestedInferenceProviderKey: _inference,
    suggestedEmbeddingProviderKey: _embedding, ...base } = onboardingSnapshot({
    openAiDefaultConnectionAvailable: defaultConnectionAvailable,
  });
  return {
    ...base,
    foundations: [
      onboardingPlugin("ai.branespace.core.models", "Models", "source"),
      onboardingPlugin("ai.branespace.core.agent_runtime", "Agent runtime", "source"),
      onboardingPlugin("ai.branespace.core.spatial_semantics", "Spatial", "source"),
      onboardingPlugin("ai.branespace.core.agentic_engine", "Agentic engine"),
      onboardingPlugin("ai.branespace.spatial.local_lexical", "Local spatial"),
    ],
    providers: [
      { ...openai, suggestedModelIds: ["gpt-5.6"] },
      {
        ...ollama,
        suggestedModelIds: ["local-inference"],
        suggestedEmbeddingModelIds: ["local-embedding"],
      },
      {
        ...onboardingPlugin("ai.branespace.provider.anthropic", "Anthropic"),
        providerKey: "anthropic",
        kind: "cloud",
        supportState: "contract_only",
        modelProviderId: null,
        embeddingProviderId: null,
        connectionTypeId: "ai.branespace.provider.anthropic.connection.account",
        requiredSecretNames: ["api_key"],
        connectionSettingsSchema: { type: "object", properties: { organization_id: { type: "string", title: "Organization ID" } } },
        connectionSecretRequirements: { api_key: { displayName: "API key", required: true } },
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

function setInput(input: HTMLInputElement, value: string): void {
  const setter = Object.getOwnPropertyDescriptor(
    HTMLInputElement.prototype,
    "value",
  )?.set;
  setter?.call(input, value);
  input.dispatchEvent(new InputEvent("input", { bubbles: true, data: value }));
}

describe("Ollama setup review and recovery", () => {
  afterEach(() => document.body.replaceChildren());

  test("reopening restores the reviewed models without overwriting an edit made during inspection", async () => {
    const pending = deferred<ReturnType<typeof runtimeStatus>>();
    const operations = { inspect: vi.fn().mockReturnValue(pending.promise), review: vi.fn(), approve: vi.fn(), cancel: vi.fn() };
    const useModels = vi.fn();
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="initial" embeddingModel="initial" prepare={vi.fn()} useModels={useModels} />, document.body);
    try {
      await waitFor(() => operations.inspect.mock.calls.length === 1);
      setLabeledInput(document, "Local inference model to download", "custom:latest");
      const ready = runtimeStatus("ready");
      pending.resolve({ ...ready, plan: { ...ready.plan!, embedding_model: "nomic-embed-text:v1.5" } });
      await waitFor(() => document.body.textContent?.includes("The model choices changed"));
      expect(document.body.textContent).not.toContain("Use these models");
      expect(labeledControl(document, "Local inference model to download").value).toBe("custom:latest");
      expect(labeledControl(document, "Local embedding model to download").value).toBe("nomic-embed-text:v1.5");
      expect(useModels).not.toHaveBeenCalled();
    } finally { dispose(); }
  });

  test.each(["resolve", "reject"] as const)("late initial inspection cannot replace a newer review (%s)", async (settlement) => {
    const pending = deferred<ReturnType<typeof runtimeStatus>>();
    const operations = { inspect: vi.fn().mockReturnValue(pending.promise),
      review: vi.fn().mockResolvedValue(runtimeStatus("review")), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={vi.fn().mockResolvedValue(true)} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => operations.inspect.mock.calls.length === 1);
      textButton(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("Install or prepare Ollama and models"));
      if (settlement === "resolve") pending.resolve(runtimeStatus("idle"));
      else pending.reject(new Error("stale inspection failure"));
      await new Promise(resolve => window.setTimeout(resolve, 0));
      expect(document.body.textContent).toContain("Install or prepare Ollama and models");
      expect(document.body.textContent).not.toContain("Setup status is unavailable");
      expect(textButton(document, "Check and review setup").disabled).toBe(false);
    } finally { dispose(); }
  });

  test("an older status response cannot overwrite cancellation", async () => {
    const pending = deferred<ReturnType<typeof runtimeStatus>>();
    const operations = { inspect: vi.fn().mockResolvedValueOnce(runtimeStatus("running")).mockReturnValue(pending.promise),
      review: vi.fn(), approve: vi.fn(), cancel: vi.fn().mockResolvedValue(runtimeStatus("cancelling")) };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={vi.fn()} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => document.body.textContent?.includes("Cancel setup"));
      expect(document.querySelector('[role="progressbar"]')?.hasAttribute("data-indeterminate")).toBe(true);
      textButton(document, "Refresh setup status").click();
      await waitFor(() => operations.inspect.mock.calls.length === 2);
      textButton(document, "Cancel setup").click();
      await waitFor(() => document.body.textContent?.includes("Stopping…"));
      pending.resolve(runtimeStatus("running"));
      await new Promise(resolve => window.setTimeout(resolve, 0));
      expect(document.body.textContent).toContain("Stopping…");
      expect(operations.cancel).toHaveBeenCalledOnce();
    } finally { dispose(); }
  });

  test("closing during provider preparation does not start a setup review", async () => {
    const pending = deferred<boolean>();
    const prepare = vi.fn().mockReturnValue(pending.promise);
    const operations = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn().mockResolvedValue(runtimeStatus("review")), approve: vi.fn(), cancel: vi.fn() };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={prepare} useModels={vi.fn()} />, document.body);
    await waitFor(() => operations.inspect.mock.calls.length === 1);
    textButton(document, "Check and review setup").click();
    await waitFor(() => prepare.mock.calls.length === 1);
    dispose();
    pending.resolve(true);
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(operations.review).not.toHaveBeenCalled();
  });

  test("mount only inspects; review and exact approval start setup once", async () => {
    const review = runtimeStatus("review");
    const running = { ...runtimeStatus("running"), progress: { stage: "pulling", model: "qwen3:0.6b", completed_bytes: 10, total_bytes: 100 } };
    const operations = { inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")), review: vi.fn().mockResolvedValue(review), approve: vi.fn().mockResolvedValue(running), cancel: vi.fn() };
    const prepare = vi.fn().mockResolvedValue(true), useModels = vi.fn();
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={prepare} useModels={useModels} />, document.body);
    try {
      await waitFor(() => operations.inspect.mock.calls.length === 1);
      expect(prepare).not.toHaveBeenCalled(); expect(operations.approve).not.toHaveBeenCalled();
      textButton(document, "Check and review setup").click();
      await waitFor(() => operations.review.mock.calls.length === 1 && document.body.textContent?.includes("Computer: Fixture Mac"));
      expect(prepare).toHaveBeenCalledOnce(); expect(operations.approve).not.toHaveBeenCalled();
      expect(document.body.textContent).toContain("https://github.com/ollama/ollama/releases/download/v1.2.3/Ollama-darwin.zip");
      expect(document.body.textContent).not.toContain("may be stopped");
      textButton(document, "Install or prepare Ollama and models").click();
      await waitFor(() => document.body.textContent?.includes("Downloading model"));
      const bar = () => document.querySelector('[role="progressbar"]');
      expect(bar()?.textContent).toContain("10% · 10 B of 100 B");
      operations.inspect.mockRejectedValueOnce(new Error("offline"));
      textButton(document, "Refresh setup status").click();
      await waitFor(() => document.body.textContent?.includes("Setup status is unavailable"));
      expect(bar()).toBeNull();
      expect(textButton(document, "Check and review setup").disabled).toBe(true);
      for (const [completed_bytes, total_bytes, label] of [
        [20, 100, "Current download · 20% · 20 B of 100 B"],
        [10, 0, null], [0, 1048576, "Current download · 0% · 0 B of 1.0 MiB"], [101, 100, null],
      ] as const) {
        operations.inspect.mockResolvedValue({ ...running, progress: { ...running.progress, completed_bytes, total_bytes } });
        textButton(document, "Refresh setup status").click();
        await waitFor(() => bar()?.getAttribute("aria-valuetext") === label && !document.body.textContent?.includes("Setup status is unavailable"));
        if (label) expect(bar()?.textContent).toContain(label);
        else expect(bar()?.textContent).not.toContain("%");
      }
      expect(operations.approve).toHaveBeenCalledWith(expect.objectContaining({ operationId: review.operation_id, planDigest: review.plan_digest, acknowledgeInterrupted: false }));
      operations.inspect.mockResolvedValue(runtimeStatus("ready"));
      textButton(document, "Refresh setup status").click();
      await waitFor(() => document.body.textContent?.includes("Use these models"));
      setLabeledInput(document, "Local embedding model to download", "unreviewed");
      expect(document.body.textContent).not.toContain("Use these models");
      expect(useModels).not.toHaveBeenCalled();
      setLabeledInput(document, "Local embedding model to download", "qwen3-embedding:0.6b");
      textButton(document, "Use these models").click();
      expect(useModels).toHaveBeenCalledWith("qwen3:0.6b", "qwen3-embedding:0.6b");
      expect(labeledControl(document, "Local embedding model to download").value).toBe("qwen3-embedding:0.6b");
      expect(operations.approve).toHaveBeenCalledOnce();
    } finally { dispose(); }
  });

  test("lost response never retries; interrupted recovery needs acknowledgement", async () => {
    const operations = { inspect: vi.fn().mockResolvedValue(runtimeStatus("review")),
      review: vi.fn().mockResolvedValue({ ...runtimeStatus("review"), interrupted_previous: true }),
      approve: vi.fn().mockRejectedValue(new Error("network lost")), cancel: vi.fn() };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={vi.fn().mockResolvedValue(true)} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => document.body.textContent?.includes("Install or prepare"));
      textButton(document, "Install or prepare Ollama and models").click();
      await waitFor(() => document.body.textContent?.includes("response was lost"));
      operations.inspect.mockResolvedValue(runtimeStatus("outcome_unknown"));
      textButton(document, "Refresh setup status").click();
      await waitFor(() => document.body.textContent?.includes("Setup stopped without a confirmed result"));
      expect(operations.approve).toHaveBeenCalledOnce();
      textButton(document, "Check and review setup").click();
      await waitFor(() => document.body.textContent?.includes("I checked the previous operation"));
      expect(textButton(document, "Install or prepare Ollama and models").disabled).toBe(true);
    } finally { dispose(); }
  });

  test("reopened operation can be cancelled without repeating setup", async () => {
    const operations = { inspect: vi.fn().mockResolvedValue(runtimeStatus("running")), review: vi.fn(), approve: vi.fn(), cancel: vi.fn().mockResolvedValue(runtimeStatus("cancelling")) };
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b" prepare={vi.fn()} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => document.body.textContent?.includes("Cancel setup"));
      textButton(document, "Cancel setup").click();
      await waitFor(() => document.body.textContent?.includes("Stopping…"));
      expect(operations.cancel).toHaveBeenCalledOnce(); expect(operations.approve).not.toHaveBeenCalled();
      expect(document.body.textContent).toContain("does not undo an installation");
    } finally { dispose(); }
  });

  test("a damaged installation offers repair guidance instead of reuse or approval", async () => {
    const status = runtimeStatus("review");
    const inspect = vi.fn().mockResolvedValue({ ...status, plan: { ...status.plan!, runtime_state: "needs_attention",
      release_version: "", asset_name: "", asset_url: "", asset_sha256: "", asset_bytes: 0 } });
    const dispose = render(() => <OllamaSetupPanel operations={{ inspect, review: vi.fn(), approve: vi.fn(), cancel: vi.fn() }}
      disabled={false} cliAvailable={false} inferenceModel="qwen3:0.6b" embeddingModel="qwen3-embedding:0.6b"
      prepare={vi.fn()} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => document.body.textContent?.includes("Install or repair Ollama"));
      expect(document.body.textContent).not.toMatch(/Use existing Ollama|may be stopped|Install or prepare Ollama/);
    } finally { dispose(); }
  });

  test("reviews the model shown at click time and normalizes bare names to :latest", async () => {
    const operations = {
      inspect: vi.fn().mockResolvedValue(runtimeStatus("idle")),
      review: vi.fn().mockResolvedValue(runtimeStatus("review")),
      approve: vi.fn(),
      cancel: vi.fn(),
    };
    const [suggestion, setSuggestion] = createSignal(" gemma4:e2b ");
    const dispose = render(() => <OllamaSetupPanel operations={operations} disabled={false} cliAvailable={false}
      inferenceModel={suggestion()} embeddingModel=" embeddinggemma " prepare={vi.fn().mockResolvedValue(true)} useModels={vi.fn()} />, document.body);
    try {
      await waitFor(() => operations.inspect.mock.calls.length === 1);
      textButton(document, "Check and review setup").click();
      setSuggestion("late-change");
      await waitFor(() => operations.review.mock.calls.length === 1);
      expect(operations.review).toHaveBeenCalledWith({
        inferenceModel: "gemma4:e2b",
        embeddingModel: "embeddinggemma:latest",
        signal: expect.any(AbortSignal),
      });
    } finally { dispose(); }
  });
});
