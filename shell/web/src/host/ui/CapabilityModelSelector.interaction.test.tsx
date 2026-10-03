import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { AgenticProviderCatalog, ModelOptionCatalog, ModelProviderAccountCatalog } from "../../contracts/agents/agentic";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { modelSelectorCapability, type CapabilityModelOptionsOperations } from "./CapabilityModelSelector";
import { SchemaFields } from "./SchemaFields";
import { ModuleSettingsForm } from "../system/modules/ModuleSettingsForm";
import type { PluginSettingsOperations } from "../../contracts/plugins/pluginSettings";

const disposers: (() => void)[] = [];
beforeEach(() => {
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(window, "scrollTo").mockImplementation(() => {});
});
afterEach(() => {
  disposers.splice(0).forEach(dispose => dispose());
  document.body.replaceChildren(); vi.unstubAllGlobals(); vi.restoreAllMocks();
});

function selector(capability: "model.infer" | "model.embed" = "model.infer"): Record<string, JsonValue> {
  return { type: "object", properties: { provider_id: { type: "string" }, model_id: { type: "string" } },
    required: ["provider_id", "model_id"], additionalProperties: false,
    "x-branespace-options": { kind: "capability-model-selector", capability, cardinality: "one" } };
}
function catalog(): AgenticProviderCatalog {
  return { runtimeStarted: true, lifecycleError: null, activationError: null, agentProviders: [], memoryRecallProviders: [], memoryObserveProviders: [],
    modelProviders: ["example.first", "example.second"].map(providerId => ({ providerId, providerPluginId: "example.inference", capabilityName: "model.infer", riskClass: "high" })),
    embeddingProviders: [{ providerId: "example.embed", providerPluginId: "example.embedding", capabilityName: "model.embed", riskClass: "high" }] };
}
function models(providerId = "example.first", capabilityName = "model.infer"): ModelOptionCatalog {
  return { state: "ready", reason: null, requestedProviderId: providerId, providerId,
    providerPluginId: capabilityName === "model.infer" ? "example.inference" : "example.embedding", capabilityName,
    providerClass: "local", dataEgressClass: "none", connectionTypeId: null, providerArtifactDigest: null,
    options: [{ modelId: "model.one", availability: "available" }, { modelId: "model:latest/32b", availability: "available" }, { modelId: "model.offline", availability: "unavailable" }] };
}
function operations(): CapabilityModelOptionsOperations {
  return { listProviders: vi.fn().mockResolvedValue(catalog()), listModelOptions: vi.fn().mockResolvedValue(models()),
    listProviderAccountModels: vi.fn().mockResolvedValue(accountModels()),
    listEmbeddingModelOptions: vi.fn().mockResolvedValue(models("example.embed", "model.embed")) };
}
function accountModels(): ModelProviderAccountCatalog {
  const { options: _options, ...identity } = models();
  return { ...identity, providerClass: "cloud_api", models: [
    { modelId: "new.account.model", classification: "account_available", ownedBy: null, createdAt: null },
  ] };
}
function mount(options: { operations?: CapabilityModelOptionsOperations; schema?: JsonValue; initial?: Record<string, JsonValue> } = {}) {
  const ops = options.operations ?? operations();
  const [values, setValues] = createSignal(options.initial ?? { choice: { provider_id: "example.first", model_id: "saved.model" }, unchanged: "keep" });
  const changed = vi.fn((value: Record<string, JsonValue>) => setValues(value));
  const host = document.createElement("div"); host.setAttribute("role", "dialog"); document.body.append(host);
  const dispose = render(() => <SchemaFields schema={options.schema ?? { type: "object", properties: { choice: selector() }, required: ["choice"] }}
    values={values()} modelOptions={ops} onChange={changed} />, host);
  disposers.push(dispose);
  return { host, values, changed, ops, dispose };
}
function button(host: HTMLElement, label: string) {
  const found = [...host.querySelectorAll<HTMLButtonElement>("button")].find(value => value.textContent?.trim() === label);
  expect(found).toBeDefined(); return found!;
}
async function choose(host: HTMLElement, ariaLabel: string, value: string) {
  const trigger = host.querySelector<HTMLButtonElement>(`button[aria-label="${ariaLabel}"]`)!;
  expect(trigger).not.toBeNull(); trigger.focus();
  if (trigger.classList.contains("br-combobox__trigger")) trigger.click();
  else trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
  await vi.waitFor(() => expect(host.querySelector(`[role="option"][data-value="${value}"]`)).not.toBeNull());
  const option = host.querySelector<HTMLElement>(`[role="option"][data-value="${value}"]`)!;
  option.focus(); option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await new Promise(resolve => setTimeout(resolve, 0));
}

test("recognizes only exact capability annotations and closed provider/model fields", () => {
  expect(modelSelectorCapability(selector())).toBe("model.infer");
  expect(modelSelectorCapability(selector("model.embed"))).toBe("model.embed");
  const invalid: Record<string, JsonValue>[] = [
    { ...selector(), additionalProperties: true },
    { ...selector(), required: ["provider_id"] },
    { ...selector(), "x-branespace-options": { kind: "capability-model-selector", capability: "agent.run", cardinality: "one" } },
    { ...selector(), "x-branespace-options": { kind: "capability-model-selector", capability: "model.infer", cardinality: "one", provider: "example.first" } },
  ];
  for (const field of invalid) expect(modelSelectorCapability(field)).toBeUndefined();
});

test("module provider choices use readable names and preserve exact stored identifiers", async () => {
  const ops = operations();
  const providers = ["openai", "ollama"].map(name => ({ providerId: `ai.branespace.provider.${name}.default`,
    providerPluginId: `ai.branespace.provider.${name}`, capabilityName: "model.infer" as const, riskClass: "high" }));
  vi.mocked(ops.listProviders).mockResolvedValue({ ...catalog(), modelProviders: providers });
  const state = mount({ operations: ops, initial: { choice: { provider_id: providers[0]!.providerId, model_id: "saved.model" } } });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  expect(state.host.querySelector('button[aria-label="Choice provider"]')!.textContent).toContain("OpenAI");
  expect(state.host.textContent).not.toContain("ai.branespace.provider.openai");
  await choose(state.host, "Choice provider", providers[1]!.providerId);
  expect(state.host.querySelector('button[aria-label="Choice provider"]')!.textContent).toContain("Ollama");
  expect(state.values().choice).toEqual({ provider_id: providers[1]!.providerId, model_id: "" });
  expect(ops.listProviderAccountModels).not.toHaveBeenCalled();
});

test("cloud discovery includes account models beyond suggestions without claiming compatibility", async () => {
  const ops = operations(); vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), providerClass: "cloud_api" });
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  expect(ops.listProviderAccountModels).not.toHaveBeenCalled();
  button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(ops.listProviderAccountModels).toHaveBeenCalledOnce());
  expect(state.changed).not.toHaveBeenCalled();
  state.host.querySelector<HTMLButtonElement>('button[aria-label="Show choice models"]')!.click();
  await vi.waitFor(() => expect(state.host.textContent).toContain("Account model · compatibility unconfirmed"));
  const option = state.host.querySelector<HTMLElement>('[role="option"][data-value="new.account.model"]')!;
  option.focus(); option.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
  await vi.waitFor(() => expect(state.values().choice).toEqual({ provider_id: "example.first", model_id: "new.account.model" }));
  expect(state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!.validationMessage).toBe("");
});

test("fetches only explicit capability options and never chooses a model implicitly", async () => {
  const state = mount();
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  expect(state.changed).not.toHaveBeenCalled(); expect(state.ops.listModelOptions).not.toHaveBeenCalled();
  expect(state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!.value).toBe("saved.model");
  button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  expect(state.ops.listModelOptions).toHaveBeenCalledWith("example.first", expect.objectContaining({ signal: expect.any(AbortSignal) }));
  expect(state.ops.listEmbeddingModelOptions).not.toHaveBeenCalled(); expect(state.changed).not.toHaveBeenCalled();
  expect(state.ops.listProviderAccountModels).not.toHaveBeenCalled();
  expect(state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!.validationMessage).toBe("");
  await choose(state.host, "Show choice models", "model.one");
  expect(state.values()).toEqual({ choice: { provider_id: "example.first", model_id: "model.one" }, unchanged: "keep" });
  expect(state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!.validationMessage).toBe("");
});

test("changing provider clears the old model and excludes providers of a different capability", async () => {
  const state = mount();
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  await choose(state.host, "Choice provider", "example.second");
  expect(state.values()).toEqual({ choice: { provider_id: "example.second", model_id: "" }, unchanged: "keep" });
  expect(state.host.querySelector('[role="option"][data-value="example.embed"]')).toBeNull();
  expect(state.ops.listModelOptions).not.toHaveBeenCalled();
});

test("nested arbitrary field names use the embedding seam while preserving neighboring values", async () => {
  const state = mount({ schema: { type: "object", properties: { indexing: { type: "object", properties: { target: selector("model.embed") } } } },
    initial: { indexing: { target: { provider_id: "example.embed", model_id: "model.one" }, retained: 7 }, unchanged: true } });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(state.ops.listEmbeddingModelOptions).toHaveBeenCalledOnce());
  expect(state.ops.listModelOptions).not.toHaveBeenCalled(); expect(state.changed).not.toHaveBeenCalled();
  expect(state.ops.listProviderAccountModels).not.toHaveBeenCalled();
  await choose(state.host, "Show target models", "model.one");
  expect(state.values()).toEqual({ indexing: { target: { provider_id: "example.embed", model_id: "model.one" }, retained: 7 }, unchanged: true });
});

test("late results from the previous provider cannot populate the new selection", async () => {
  const ops = operations(); let finish!: (value: ModelOptionCatalog) => void;
  vi.mocked(ops.listModelOptions).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  button(state.host, "Fetch models").click();
  const signal = vi.mocked(ops.listModelOptions).mock.calls[0]![1]!.signal!;
  await choose(state.host, "Choice provider", "example.second");
  expect(signal.aborted).toBe(true); finish(models());
  await new Promise(resolve => setTimeout(resolve, 0));
  expect(state.host.textContent).not.toContain("The saved model is unavailable");
  expect(state.values().choice).toEqual({ provider_id: "example.second", model_id: "" });
  expect(state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!.value).toBe("");
});

test("unavailable options preserve the saved selection and suppress provider diagnostics", async () => {
  const ops = operations(); vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), state: "unavailable", reason: "private diagnostic", options: [] });
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(state.host.textContent).toContain("Models could not be fetched"));
  expect(state.changed).not.toHaveBeenCalled(); expect(state.host.textContent).not.toContain("private diagnostic");
});

test("closing the form aborts the read and ignores its eventual result", async () => {
  const ops = operations(); let finish!: (value: ModelOptionCatalog) => void;
  vi.mocked(ops.listModelOptions).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  const signal = vi.mocked(ops.listModelOptions).mock.calls[0]![1]!.signal!; state.dispose();
  expect(signal.aborted).toBe(true); finish(models()); await new Promise(resolve => setTimeout(resolve, 0));
  expect(state.changed).not.toHaveBeenCalled();
});

test("the module form saves an explicitly chosen exact target with its current revision and other settings", async () => {
  const settings: PluginSettingsOperations = {
    listPluginSettings: vi.fn().mockResolvedValue({ snapshots: [{ pluginId: "example.consumer", revision: "current", settings: {
      purpose: { provider_id: "example.first", model_id: "saved.model" }, retained: { setting: true },
    } }] }),
    replacePluginSettings: vi.fn().mockImplementation(async request => ({ pluginId: "example.consumer", revision: "next", settings: request.settings })),
  };
  const controller = new AbortController(); const ops = operations();
  vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), providerClass: "cloud_api" });
  const host = document.createElement("div"); host.setAttribute("role", "dialog"); document.body.append(host);
  disposers.push(render(() => <ModuleSettingsForm pluginId="example.consumer" operations={settings} modelOptions={ops}
    signal={controller.signal} schema={{ type: "object", properties: { purpose: selector() }, required: ["purpose"] }} />, host));
  await vi.waitFor(() => expect(button(host, "Fetch models").disabled).toBe(false)); button(host, "Fetch models").click();
  await vi.waitFor(() => expect(ops.listProviderAccountModels).toHaveBeenCalledOnce());
  await choose(host, "Show purpose models", "new.account.model");
  button(host, "Save settings").click();
  await vi.waitFor(() => expect(settings.replacePluginSettings).toHaveBeenCalledOnce());
  expect(settings.replacePluginSettings).toHaveBeenCalledWith(expect.objectContaining({ pluginId: "example.consumer", expectedRevision: "current",
    settings: { purpose: { provider_id: "example.first", model_id: "new.account.model" }, retained: { setting: true } } }));
});

test("failed account discovery labels suggestions and preserves the exact saved model", async () => {
  const ops = operations(); vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), providerClass: "cloud_api" });
  vi.mocked(ops.listProviderAccountModels).mockRejectedValue(new Error("private diagnostic"));
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(state.host.textContent).toContain("Account models could not be fetched. Showing provider suggestions"));
  expect(state.changed).not.toHaveBeenCalled(); expect(state.host.textContent).not.toContain("private diagnostic");
  const input = state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!;
  expect(input.value).toBe("saved.model"); expect(input.validationMessage).toBe("");
  await choose(state.host, "Show choice models", "model.one");
  expect(state.values().choice).toEqual({ provider_id: "example.first", model_id: "model.one" });
});

test.each(["model.infer", "model.embed"] as const)("%s accepts a manual exact ID without discovery or model invocation", async capability => {
  const provider = capability === "model.infer" ? "example.first" : "example.embed";
  const state = mount({ schema: { type: "object", properties: { choice: selector(capability) } },
    initial: { choice: { provider_id: provider, model_id: "saved.model" } } });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  const input = state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!;
  input.focus(); input.value = "exact:new/model"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(state.values().choice).toEqual({ provider_id: provider, model_id: "exact:new/model" });
  expect(input.validationMessage).toBe("");
  expect(state.ops.listModelOptions).not.toHaveBeenCalled();
  expect(state.ops.listEmbeddingModelOptions).not.toHaveBeenCalled();
  expect(state.ops.listProviderAccountModels).not.toHaveBeenCalled();
});

test("typing an explicitly unavailable model does not bypass the provider evidence", async () => {
  const state = mount();
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false));
  const input = state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!;
  input.focus(); input.value = "model.offline"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(input.validationMessage).toContain("The saved model is unavailable");
  input.value = "other.exact.model"; input.dispatchEvent(new Event("input", { bubbles: true }));
  expect(input.validationMessage).toBe("");
});

test("typing filters the catalog while opening a saved selection shows all candidates", async () => {
  const ops = operations(); vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), providerClass: "cloud_api" });
  vi.mocked(ops.listProviderAccountModels).mockResolvedValue({ ...accountModels(), models: [
    { modelId: "alpha.model", classification: "account_available", ownedBy: null, createdAt: null },
    { modelId: "beta.model", classification: "account_available", ownedBy: null, createdAt: null },
  ] });
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(ops.listProviderAccountModels).toHaveBeenCalledOnce());
  state.host.querySelector<HTMLButtonElement>('button[aria-label="Show choice models"]')!.click();
  await vi.waitFor(() => expect(state.host.querySelector('[role="option"][data-value="beta.model"]')).not.toBeNull());
  const input = state.host.querySelector<HTMLInputElement>('input[aria-label="Choice model"]')!;
  input.focus(); input.value = "alpha"; input.dispatchEvent(new Event("input", { bubbles: true }));
  await vi.waitFor(() => {
    expect(state.host.querySelector('[role="option"][data-value="alpha.model"]')).not.toBeNull();
    expect(state.host.querySelector('[role="option"][data-value="beta.model"]')).toBeNull();
    expect(state.host.querySelector('[role="option"][data-value="alpha"]')).not.toBeNull();
  });
});

test.each(["provider change", "disposal"])("%s aborts account discovery and ignores late candidates", async action => {
  const ops = operations(); let finish!: (value: ModelProviderAccountCatalog) => void;
  vi.mocked(ops.listModelOptions).mockResolvedValue({ ...models(), providerClass: "cloud_api" });
  vi.mocked(ops.listProviderAccountModels).mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  const state = mount({ operations: ops });
  await vi.waitFor(() => expect(button(state.host, "Fetch models").disabled).toBe(false)); button(state.host, "Fetch models").click();
  await vi.waitFor(() => expect(ops.listProviderAccountModels).toHaveBeenCalledOnce());
  const signal = vi.mocked(ops.listProviderAccountModels).mock.calls[0]![1]!.signal!;
  if (action === "disposal") state.dispose(); else await choose(state.host, "Choice provider", "example.second");
  expect(signal.aborted).toBe(true); finish(accountModels()); await new Promise(resolve => setTimeout(resolve, 0));
  expect(state.host.textContent).not.toContain("new.account.model");
  expect(state.values().choice).toEqual(action === "disposal"
    ? { provider_id: "example.first", model_id: "saved.model" } : { provider_id: "example.second", model_id: "" });
});

test("unsupported annotation data remains in the document editor without dispatching any options request", () => {
  const state = mount({ schema: { type: "object", properties: { choice: { ...selector(), "x-branespace-options": {
    kind: "capability-model-selector", capability: "example.arbitrary", cardinality: "one",
  } } } } });
  expect(state.host.textContent).toContain("complete document editor");
  expect(state.ops.listProviders).not.toHaveBeenCalled(); expect(state.changed).not.toHaveBeenCalled();
});
