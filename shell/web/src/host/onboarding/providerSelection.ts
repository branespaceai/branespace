import { createMemo, createSignal, type Accessor } from "solid-js";
import type { ModelOption } from "../../contracts/agents/agentic";
import type { OnboardingSnapshot } from "../../contracts/onboarding/onboarding";
import { initialBaseUrl, providerSettings, validateApiKey } from "./onboardingHelpers";

export type ProviderRole = "inference" | "embedding";
export type ProviderField = "apiKey" | "organizationId" | "baseUrl" | "modelId";
export interface ProviderModelOption extends ModelOption {
  dimensions?: number | null;
  vectorSpaceDigest?: string | null;
}
export interface ProviderDraft {
  apiKey: string;
  organizationId: string;
  baseUrl: string;
  modelId: string;
  options: readonly ProviderModelOption[];
  expanded: boolean;
  checkedFields: readonly ProviderField[];
}

const emptyDraft = (): ProviderDraft => ({
  apiKey: "", organizationId: "", baseUrl: "", modelId: "", options: [],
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
  const settings = (key: string) => {
    const row = draft(key);
    return providerSettings(key, row.organizationId, row.baseUrl);
  };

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
        baseUrl: initialBaseUrl(item),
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
      patch(key, { apiKey: "", checkedFields: [] });
      if (defaultKey() === key) setDefaultKey(selectedKeys()[0] ?? "");
    }
  }

  function fieldIssue(key: string, field: ProviderField): string | undefined {
    const item = provider(key);
    if (!item) return "This provider is unavailable.";
    const row = draft(key);
    if (field !== "modelId" && sharesConnection(key)) return undefined;
    if (field === "apiKey") return validateApiKey(label, item, settings(key), row.apiKey);
    if (field === "baseUrl" && key === "ollama") {
      if (!row.baseUrl.trim()) return item.defaultConnectionAvailable ? undefined : "Enter the Ollama base URL.";
      try {
        const url = new URL(row.baseUrl.trim());
        if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
          return "Use an HTTP or HTTPS URL without credentials, a query, or a fragment.";
        }
      } catch { return "Enter a valid HTTP or HTTPS URL."; }
    }
    if (field === "modelId") {
      if (!row.modelId.trim()) return `Choose an exact ${role} model before continuing.`;
      const option = row.options.find((candidate) => candidate.modelId === row.modelId.trim());
      if (row.options.length && (!option || !isSelectableModel(option))) {
        return `Choose an ${role} model confirmed compatible with this provider.`;
      }
    }
    return undefined;
  }

  function validate(key: string, connectionOnly = false): string | undefined {
    const fields: ProviderField[] = connectionOnly ? ["apiKey", "baseUrl"] : ["apiKey", "baseUrl", "modelId"];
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
    return providers().flatMap((item) => ["apiKey", "baseUrl", "modelId"]
      .map((field) => fieldIssue(item.providerKey, field as ProviderField))).find(Boolean);
  }

  function applyOptions(key: string, options: readonly ProviderModelOption[]) {
    const current = draft(key).modelId.trim();
    const next = current && !options.some((option) => option.modelId === current)
      ? [{ modelId: current, availability: "saved_unavailable" }, ...options] : [...options];
    patch(key, { options: next, modelId: current || next.find(isSelectableModel)?.modelId || "" });
  }

  function clearSecret(key: string) {
    // Consuming a submitted secret is not a user validation failure.
    patch(key, { apiKey: "", checkedFields: draft(key).checkedFields.filter((field) => field !== "apiKey") });
  }

  return {
    role, label, providerId, suggestions, sharesConnection,
    selectedKeys, defaultKey, providers, provider, selected, draft, settings, hydrate, toggle, patch,
    setDefault: (key: string) => { if (selected(key)) setDefaultKey(key); },
    setField: (key: string, field: ProviderField, value: string) => patch(key, { [field]: value }),
    touch: (key: string, field: ProviderField) => patch(key, { checkedFields: [...draft(key).checkedFields, field] }),
    error: (key: string, field: ProviderField) => draft(key).checkedFields.includes(field) ? fieldIssue(key, field) : undefined,
    validate, issue, applyOptions,
    clearSecret,
    clearSecrets: () => { for (const key of Object.keys(drafts())) clearSecret(key); },
    clearConnection: (key: string) => patch(key, { apiKey: "", organizationId: "", baseUrl: "" }),
  };
}

export type ProviderSelection = ReturnType<typeof createProviderSelection>;

export function isSelectableModel(option: ModelOption): boolean {
  return ["available", "recommended", "adapter_supported", "adapter_supported_unconfirmed"].includes(option.availability);
}

export function providerModelLabel(option: ProviderModelOption): string {
  const descriptions: Record<string, string> = {
    recommended: "recommended", adapter_supported: "supported by adapter",
    account_available: "compatibility unconfirmed",
    adapter_supported_unconfirmed: "supported by adapter · account availability unconfirmed",
    saved_unavailable: "saved model unavailable",
  };
  const name = option.dimensions ? `${option.modelId} · ${option.dimensions}d` : option.modelId;
  return option.availability === "available" ? name :
    `${name} · ${descriptions[option.availability] ?? "unavailable"}`;
}
