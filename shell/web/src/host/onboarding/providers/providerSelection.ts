import { createMemo, createSignal, type Accessor } from "solid-js";
import type { ModelOption } from "../../../contracts/agents/agentic";
import type { OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";
import { schemaDefaults, schemaValuesIssue } from "../../ui/SchemaFields";

export type ProviderRole = "inference" | "embedding";
export type ProviderField = "connection" | "modelId" | `secret:${string}`;
export interface ProviderModelOption extends ModelOption {
  dimensions?: number | null;
  vectorSpaceDigest?: string | null;
}
export interface ProviderDraft {
  settings: Record<string, JsonValue>;
  savedSettings: Readonly<Record<string, JsonValue>>;
  secrets: Record<string, string>;
  modelId: string;
  manualModel: boolean;
  options: readonly ProviderModelOption[];
  expanded: boolean;
  checkedFields: readonly ProviderField[];
}

const emptyDraft = (): ProviderDraft => ({
  settings: {}, savedSettings: {}, secrets: {}, modelId: "", manualModel: false, options: [],
  expanded: true, checkedFields: [],
});

/** Transient form state only; connections and profiles are persisted by Core. */
export function createProviderSelection(snapshot: Accessor<OnboardingSnapshot | undefined>, role: ProviderRole,
  sharedConnections?: { selected: (key: string) => boolean }) {
  const preferred = role === "inference" ? "openai" : "ollama";
  const label = role === "inference" ? "Inference" : "Embedding";
  const [selectedKeys, setSelectedKeys] = createSignal<readonly string[]>([preferred]);
  const [defaultKey, setDefaultKey] = createSignal(preferred);
  let hydrated = false;
  const [drafts, setDrafts] = createSignal<Record<string, ProviderDraft>>({});
  const providers = createMemo(() => (snapshot()?.providers ?? [])
    .filter((provider) => selectedKeys().includes(provider.providerKey)));
  const provider = (key: string) => snapshot()?.providers.find((item) => item.providerKey === key);
  const draft = (key: string): ProviderDraft => drafts()[key] ?? emptyDraft();
  const patch = (key: string, update: Partial<ProviderDraft>) =>
    setDrafts((current) => ({ ...current, [key]: { ...draft(key), ...update } }));
  const selected = (key: string) => selectedKeys().includes(key);
  const sharesConnection = (key: string) => sharedConnections?.selected(key) === true;
  const providerId = (item: OnboardingSnapshot["providers"][number]) =>
    role === "inference" ? item.modelProviderId : item.embeddingProviderId;
  const suggestions = (item: OnboardingSnapshot["providers"][number]) =>
    role === "inference" ? item.suggestedModelIds : item.suggestedEmbeddingModelIds;
  const settings = (key: string) => draft(key).settings;
  const secretValues = (key: string) => Object.fromEntries(Object.entries(draft(key).secrets).filter(([, value]) => value !== ""));
  // New credentials create a replacement connection, so include its full settings.
  const pendingSettings = (key: string) => provider(key)?.defaultConnectionAvailable &&
    !Object.keys(secretValues(key)).length && sameJson(settings(key), draft(key).savedSettings) ? {} : settings(key);
  const requiresConnection = (key: string) => !provider(key)?.defaultConnectionAvailable ||
    Object.keys(secretValues(key)).length > 0 || Object.keys(pendingSettings(key)).length > 0;

  function hydrate(next: OnboardingSnapshot) {
    const saved = role === "inference" ? next.defaultInference : next.defaultEmbedding;
    const savedProvider = next.providers.find((item) => item.supportState === "supported" && providerId(item) !== null && item.providerKey === saved?.providerKey &&
      providerId(item) === saved.providerId && item.pluginId === saved.providerPluginId);
    if (savedProvider && saved) {
      setDefaultKey(savedProvider.providerKey);
      if (!selected(savedProvider.providerKey)) setSelectedKeys((keys) => [...keys, savedProvider.providerKey]);
    }
    for (const item of next.providers) {
      const key = item.providerKey;
      patch(key, {
        modelId: savedProvider?.providerKey === key ? saved!.modelId :
          draft(key).modelId || suggestions(item)[0] || "",
        settings: Object.keys(draft(key).settings).length ? draft(key).settings :
          item.defaultConnectionAvailable ? {} : schemaDefaults(item.connectionSettingsSchema),
      });
    }
    // The initial selection follows the durable default, not the built-in suggestion.
    if (!hydrated) {
      const available = next.providers.filter((item) => item.supportState === "supported" && providerId(item) !== null);
      const initial = savedProvider ?? available.find((item) => item.providerKey === preferred) ?? available[0];
      setSelectedKeys(initial ? [initial.providerKey] : []);
      setDefaultKey(initial?.providerKey ?? "");
    }
    hydrated = true;
  }

  function toggle(key: string, checked: boolean) {
    const item = provider(key);
    if (!item || item.supportState !== "supported" || !providerId(item)) return;
    if (checked) {
      if (!selected(key)) setSelectedKeys((keys) => [...keys, key]);
      patch(key, { expanded: true });
      if (!selected(defaultKey())) setDefaultKey(key);
    } else {
      setSelectedKeys((keys) => keys.filter((candidate) => candidate !== key));
      patch(key, { secrets: {}, checkedFields: [] });
      if (defaultKey() === key) setDefaultKey(selectedKeys()[0] ?? "");
    }
  }

  function chooseOne(key: string) {
    const item = provider(key);
    if (!item || item.supportState !== "supported" || !providerId(item)) return;
    for (const previous of selectedKeys()) if (previous !== key) toggle(previous, false);
    toggle(key, true);
    setDefaultKey(key);
  }

  function fieldIssue(key: string, field: ProviderField): string | undefined {
    const item = provider(key);
    if (!item) return "This provider is unavailable.";
    const row = draft(key);
    if (field !== "modelId" && sharesConnection(key)) return undefined;
    if (field.startsWith("secret:")) {
      const name = field.slice(7);
      const requirement = item.connectionSecretRequirements[name];
      const value = row.secrets[name] ?? "";
      if (value && value !== value.trim()) return `${requirement?.displayName ?? name} must not begin or end with whitespace.`;
      if (!value && requirement?.required && requiresConnection(key))
        return `${label} ${requirement.displayName} is required for ${item.label}.`;
    }
    if (field === "connection" && requiresConnection(key)) {
      const values = settings(key);
      const issue = schemaValuesIssue(item.connectionSettingsSchema, values);
      if (issue) return issue;
      if (item.suggestedBaseUrl && typeof values.base_url === "string" && values.base_url) {
        try {
          const endpoint = new URL(values.base_url);
          if (["http:", "https:"].includes(endpoint.protocol) && endpoint.hostname &&
              !endpoint.username && !endpoint.password && !endpoint.hash) return undefined;
        } catch { /* Report invalid input on the provider's own connection field. */ }
        return "Enter an HTTP or HTTPS URL without credentials or a fragment.";
      }
    }
    if (field === "modelId") {
      if (!row.modelId.trim()) return `Choose an exact ${role} model before continuing.`;
      const option = row.options.find((candidate) => candidate.modelId === row.modelId.trim());
      const explicitTarget = row.manualModel;
      const unconfirmed = option?.availability === "account_available" || option?.availability === "saved_unavailable";
      if (row.options.length && (!option || !isSelectableModel(option)) && !(explicitTarget && (!option || unconfirmed))) {
        return `Choose an ${role} model confirmed compatible with this provider.`;
      }
    }
    return undefined;
  }

  function fieldsFor(key: string, connectionOnly = false): ProviderField[] {
    return ["connection", ...Object.keys(provider(key)?.connectionSecretRequirements ?? {}).map((name): ProviderField => `secret:${name}`), ...(connectionOnly ? [] : ["modelId" as const])];
  }

  function validate(key: string, connectionOnly = false): string | undefined {
    const fields = fieldsFor(key, connectionOnly);
    patch(key, { checkedFields: fields });
    const issue = fields.map((field) => fieldIssue(key, field)).find(Boolean);
    if (issue) patch(key, { expanded: true });
    return issue;
  }

  function issue(): string | undefined {
    if (!providers().length) return `Select at least one ${role} provider.`;
    if (providers().some((item) => item.supportState !== "supported" || providerId(item) === null)) {
      return `Choose a shipped ${role} provider.`;
    }
    return providers().flatMap((item) => fieldsFor(item.providerKey)
      .map((field) => fieldIssue(item.providerKey, field))).find(Boolean);
  }

  function applyOptions(key: string, options: readonly ProviderModelOption[]) {
    const current = draft(key).modelId.trim();
    const next = current && !options.some((option) => option.modelId === current)
      ? [{ modelId: current, availability: "saved_unavailable" }, ...options] : [...options];
    // A general account catalog can also list adapter-supported native tools.
    // Only a recommendation or a role-specific option can pick an initial model.
    patch(key, { options: next, modelId: current || next.find((option) =>
      ["available", "recommended", "adapter_supported_unconfirmed"].includes(option.availability))?.modelId || "" });
  }

  function clearSecret(key: string) {
    // Consuming a submitted secret is not a user validation failure.
    patch(key, { secrets: {}, checkedFields: draft(key).checkedFields.filter((field) => !field.startsWith("secret:")) });
  }

  return {
    role, label, providerId, suggestions, sharesConnection, requiresConnection,
    selectedKeys, defaultKey, providers, provider, selected, draft, settings, pendingSettings, secretValues, hydrate, toggle, chooseOne, patch,
    setDefault: (key: string) => { if (selected(key)) setDefaultKey(key); },
    setField: (key: string, field: ProviderField, value: string) => field.startsWith("secret:")
      ? patch(key, { secrets: { ...draft(key).secrets, [field.slice(7)]: value } })
      : patch(key, { modelId: value }),
    touch: (key: string, field: ProviderField) => patch(key, { checkedFields: [...draft(key).checkedFields, field] }),
    error: (key: string, field: ProviderField) => draft(key).checkedFields.includes(field) ? fieldIssue(key, field) : undefined,
    validate, issue, applyOptions,
    clearSecret,
    clearSecrets: () => { for (const key of Object.keys(drafts())) clearSecret(key); },
    acknowledgeSettings: (key: string, submitted: Readonly<Record<string, JsonValue>>) => {
      // Acknowledge only the submitted snapshot; keep any newer edits pending.
      patch(key, { savedSettings: submitted });
    },
  };
}

export type ProviderSelection = ReturnType<typeof createProviderSelection>;

function sameJson(left: JsonValue, right: JsonValue): boolean {
  if (left === right) return true;
  if (left === null || right === null || typeof left !== "object" || typeof right !== "object" ||
    Array.isArray(left) !== Array.isArray(right)) return false;
  const entries = Object.entries(left);
  return entries.length === Object.keys(right).length && entries.every(([key, value]) =>
    Object.hasOwn(right, key) && sameJson(value, (right as Record<string, JsonValue>)[key]!));
}

export function isSelectableModel(option: ModelOption): boolean {
  return ["available", "recommended", "adapter_supported", "adapter_supported_unconfirmed", "account_available"].includes(option.availability);
}

export function providerModelLabel(option: ProviderModelOption): string {
  const descriptions: Record<string, string> = {
    recommended: "recommended", adapter_supported: "listed by adapter · inference compatibility unconfirmed",
    account_available: "compatibility unconfirmed",
    adapter_supported_unconfirmed: "supported by adapter · account availability unconfirmed",
    saved_unavailable: "saved model unavailable",
  };
  const name = option.dimensions ? `${option.modelId} · ${option.dimensions}d` : option.modelId;
  return option.availability === "available" ? name :
    `${name} · ${descriptions[option.availability] ?? "unavailable"}`;
}
