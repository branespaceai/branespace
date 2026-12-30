import { createMemo, createSignal, type Accessor } from "solid-js";
import type { ModelOption } from "../../../contracts/agents/agentic";
import type { OnboardingDefaultSelection, OnboardingSnapshot } from "../../../contracts/onboarding/onboarding";
import type { JsonValue } from "../../../contracts/plugins/pluginSettings";
import { schemaDefaults, schemaValuesIssue } from "../../ui/SchemaFields";
import { agentModelHint, suggestAgentModel } from "../../ui/providerLabels";

export type ProviderRole = "inference" | "embedding";
export const ollamaSetupHint = "On this computer, open Set up local Ollama, enter a model ID and choose Check and review setup. For another address, start Ollama there and choose Fetch models.";
export type ProviderField = "connection" | "modelId" | `secret:${string}`;
export interface ProviderModelOption extends ModelOption {
  dimensions?: number | null;
  vectorSpaceDigest?: string | null;
}
export interface ProviderDraft {
  settings: Record<string, JsonValue>;
  savedSettings: Readonly<Record<string, JsonValue>>;
  settingsEdited: boolean;
  secrets: Record<string, string>;
  modelId: string;
  modelEdited: boolean;
  manualModel: boolean;
  options: readonly ProviderModelOption[];
  expanded: boolean;
  explicitlySelected: boolean;
  checkedFields: readonly ProviderField[];
}

const emptyDraft = (): ProviderDraft => ({
  settings: {}, savedSettings: {}, settingsEdited: false, secrets: {}, modelId: "", modelEdited: false, manualModel: false, options: [],
  expanded: true, explicitlySelected: false, checkedFields: [],
});

/** Transient form state only; connections and profiles are persisted by Core. */
export function createProviderSelection(snapshot: Accessor<OnboardingSnapshot | undefined>, role: ProviderRole,
  sharedConnections?: { selected: (key: string) => boolean }) {
  const label = role === "inference" ? "Inference" : "Embedding";
  const [selectedKeys, setSelectedKeys] = createSignal<readonly string[]>([]);
  const [defaultKey, setDefaultKey] = createSignal("");
  let suggestedDefault: string | undefined;
  const [unresolvedSaved, setUnresolvedSaved] = createSignal<OnboardingDefaultSelection | null>(null);
  let hydrated = false;
  const [drafts, setDrafts] = createSignal<Record<string, ProviderDraft>>({});
  const providers = createMemo(() => (snapshot()?.providers ?? [])
    .filter((provider) => selectedKeys().includes(provider.providerKey)));
  const provider = (key: string) => snapshot()?.providers.find((item) => item.providerKey === key);
  const draft = (key: string): ProviderDraft => drafts()[key] ?? emptyDraft();
  const withoutDiscovery = (key: string) => ({ options: [], modelId: modelChosen(key) ? draft(key).modelId : "" });
  const patch = (key: string, update: Partial<ProviderDraft>) =>
    setDrafts((current) => {
      const previous = current[key] ?? emptyDraft();
      const settingsEdited = "settingsEdited" in update
        ? Boolean(update.settingsEdited)
        : update.settings !== undefined
          ? true
          : previous.settingsEdited;
      // Discovery describes the connection that produced the options only.
      const changed = (update.settings && !sameJson(previous.settings, update.settings)) ||
        (update.secrets && !sameJson(previous.secrets, update.secrets));
      const reset = changed && role === "inference" && provider(key)?.kind === "local"
        ? withoutDiscovery(key) : {};
      return { ...current, [key]: { ...previous, ...reset, ...update, settingsEdited } };
    });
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

  function isSupportedProvider(item: OnboardingSnapshot["providers"][number]): boolean {
    return item.supportState === "supported" && providerId(item) !== null;
  }

  function resolveSavedProvider(
    next: OnboardingSnapshot,
    saved: OnboardingDefaultSelection | null,
  ): OnboardingSnapshot["providers"][number] | undefined {
    if (saved === null || saved.providerKey === null) return undefined;
    return next.providers.find(
      (item) =>
        isSupportedProvider(item) &&
        item.providerKey === saved.providerKey &&
        providerId(item) === saved.providerId &&
        item.pluginId === saved.providerPluginId,
    );
  }

  function localEmbeddingReady(
    next: OnboardingSnapshot,
    item: OnboardingSnapshot["providers"][number],
  ): boolean {
    return (
      next.ollamaCliAvailable ||
      item.defaultConnectionAvailable ||
      item.suggestedEmbeddingModelIds.length > 0
    );
  }

  function firstVisitChoice(
    next: OnboardingSnapshot,
  ): OnboardingSnapshot["providers"][number] | undefined {
    const available = next.providers.filter(isSupportedProvider);
    const policyKey =
      role === "inference"
        ? next.suggestedInferenceProviderKey
        : next.suggestedEmbeddingProviderKey;
    if (policyKey !== undefined) return available.find((item) => item.providerKey === policyKey);
    if (role === "embedding") {
      return (
        available.find((item) => item.kind === "local" && localEmbeddingReady(next, item)) ??
        available.find((item) => item.kind !== "local") ??
        available[0]
      );
    }
    return available.find((item) => item.kind === "cloud") ?? available[0];
  }

  function reset() {
    hydrated = false;
    suggestedDefault = undefined;
    setDrafts({});
    setSelectedKeys([]);
    setDefaultKey("");
    setUnresolvedSaved(null);
  }

  function hydrate(next: OnboardingSnapshot, preserveSelection = false) {
    const saved = role === "inference" ? next.defaultInference : next.defaultEmbedding;
    const savedProvider = resolveSavedProvider(next, saved);
    const unavailable = saved !== null && savedProvider === undefined;
    setUnresolvedSaved(unavailable ? saved : null);

    // Rebuild only from bindings that still exist. A key alone cannot carry draft
    // credentials, account options or consent across a change of provider.
    const rows: Record<string, ProviderDraft> = {};
    const retained = new Set<string>();
    for (const item of next.providers) {
      const key = item.providerKey;
      const prior = provider(key);
      const previous = drafts()[key];
      const same = previous && prior && isSupportedProvider(item) &&
        prior.pluginId === item.pluginId && prior.connectionTypeId === item.connectionTypeId &&
        providerId(prior) === providerId(item);
      const keep = same && (!unavailable || previous.explicitlySelected);
      if (keep && selected(key)) retained.add(key);
      const row = keep ? previous : emptyDraft();
      const useSavedSettings = item.defaultConnectionAvailable &&
        !row.settingsEdited && !Object.keys(row.savedSettings).length;
      rows[key] = {
        ...row,
        modelId: savedProvider === item && (!preserveSelection || !keep || !row.modelEdited)
          ? saved!.modelId : row.modelId || (role === "inference" && item.kind === "local" ? "" : suggestions(item)[0] || ""),
        settings: useSavedSettings ? {} : Object.keys(row.settings).length ? row.settings :
          item.defaultConnectionAvailable ? {} : schemaDefaults(item.connectionSettingsSchema),
      };
    }
    setDrafts(rows);
    const keys = selectedKeys().filter((key) => retained.has(key));
    const choice = !hydrated && saved === null ? firstVisitChoice(next) :
      preserveSelection ? undefined : savedProvider;
    if (!hydrated || saved) suggestedDefault = saved ? undefined : choice?.providerKey;
    if (choice && !keys.includes(choice.providerKey)) keys.push(choice.providerKey);
    setSelectedKeys(keys);
    setDefaultKey(choice?.providerKey ?? (keys.includes(defaultKey()) ? defaultKey() : keys[0] ?? ""));
    hydrated = true;
  }
  function toggle(key: string, checked: boolean) {
    const item = provider(key);
    if (!item || item.supportState !== "supported" || !providerId(item)) return;
    if (checked) {
      if (!selected(key)) {
        patch(key, { explicitlySelected: true });
        setSelectedKeys((keys) => [...keys, key]);
      }
      patch(key, { expanded: true });
      if (!selected(defaultKey())) setDefaultKey(key);
    } else {
      setSelectedKeys((keys) => keys.filter((candidate) => candidate !== key));
      patch(key, { explicitlySelected: false, secrets: {}, checkedFields: [] });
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

  function useVerifiedModel(key: string, modelId: string) {
    const previous = defaultKey();
    toggle(key, true);
    if (!selected(key)) return;
    patch(key, { modelId, modelEdited: true });
    // An untouched first-visit suggestion must not create an extra profile or require a key.
    const row = draft(previous);
    if (previous !== key && previous === suggestedDefault && !row.explicitlySelected &&
        !row.manualModel && !row.settingsEdited) {
      setDefaultKey(key);
      toggle(previous, false);
    }
  }

  function keepProvider(key: string) {
    if (suggestedDefault === key) suggestedDefault = undefined;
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
    if (!providers().length) {
      return unresolvedSaved()
        ? `Saved ${role} selection is unavailable. Select at least one ${role} provider.`
        : `Select at least one ${role} provider.`;
    }
    if (providers().some((item) => item.supportState !== "supported" || providerId(item) === null)) {
      return `Choose a shipped ${role} provider.`;
    }
    return providers().flatMap((item) => fieldsFor(item.providerKey)
      .map((field) => fieldIssue(item.providerKey, field))).find(Boolean);
  }

  function modelChosen(key: string) {
    const row = draft(key);
    const saved = role === "inference" ? snapshot()?.defaultInference : snapshot()?.defaultEmbedding;
    const id = row.modelId.trim();
    return id !== "" && (row.modelEdited || (saved?.providerKey === key && saved.modelId === id));
  }

  function applyOptions(key: string, options: readonly ProviderModelOption[], chatOnly = false) {
    const row = draft(key);
    const current = row.modelId.trim();
    const chosen = modelChosen(key);
    const matched = Boolean(current) && options.some((option) => option.modelId === current);
    const localInference = role === "inference" && provider(key)?.kind === "local";
    const keepUnlisted = Boolean(current) && !matched &&
      (chosen || row.manualModel || (!localInference && options.length === 0));
    const next = keepUnlisted
      ? [{ modelId: current, availability: "saved_unavailable" }, ...options] : [...options];
    // Refresh suggestions alongside a manual entry, even while the user is
    // clearing the field. Only a deliberate selection may fill it again.
    if (localInference && row.manualModel) {
      patch(key, { options: next });
      return;
    }
    // A general account catalog can also list adapter-supported native tools.
    // Only a recommendation or a role-specific option can pick an initial model.
    const initialChoice = next.find(option =>
      ["available", "recommended", "adapter_supported_unconfirmed"].includes(option.availability));
    const modelId = localInference && !chatOnly && !chosen
      ? suggestAgentModel(options.filter(o => o.availability === "available"))
      : matched || keepUnlisted ? current : initialChoice?.modelId ?? "";
    // Refilling a cleared field does not make the suggestion a user choice.
    patch(key, { options: next, modelId, modelEdited: row.modelEdited && (!localInference || current === modelId) });
  }

  function modelHint(key: string) {
    if (role !== "inference" || provider(key)?.kind !== "local") return "";
    const { modelId, options } = draft(key);
    return agentModelHint(options.find(o => o.availability === "available" && o.modelId === modelId.trim())?.modelAdvice);
  }

  function clearSecret(key: string) {
    // Consuming a submitted secret is not a user validation failure.
    patch(key, { secrets: {}, checkedFields: draft(key).checkedFields.filter((field) => !field.startsWith("secret:")) });
  }

  return {
    role, label, providerId, suggestions, sharesConnection, requiresConnection,
    mayAutoDiscover(key: string) {
      const current = snapshot();
      return (
        draft(key).explicitlySelected ||
        (current !== undefined &&
          resolveSavedProvider(
            current,
            role === "inference" ? current.defaultInference : current.defaultEmbedding,
          )?.providerKey === key)
      );
    },
    selectedKeys, defaultKey, unresolvedSaved, providers, provider, selected, draft, settings, pendingSettings, secretValues,
    reset, hydrate, reconcileSnapshot: (next: OnboardingSnapshot) => hydrate(next, true), toggle, chooseOne, patch,
    useVerifiedModel, keepProvider, modelChosen, modelHint,
    refreshLocalSuggestions(chatOnly: boolean) {
      // Chat and Full setup use the same catalog with different suggestion rules.
      for (const { kind, providerKey } of snapshot()?.providers ?? []) {
        if (kind !== "local" || modelChosen(providerKey)) continue;
        const { options } = draft(providerKey);
        if (options.length) applyOptions(providerKey, options, chatOnly);
      }
    },
    setDefault: (key: string) => {
      if (selected(key)) {
        suggestedDefault = undefined;
        setDefaultKey(key);
      }
    },
    setField: (key: string, field: ProviderField, value: string) => {
      keepProvider(key);
      if (field.startsWith("secret:")) patch(key, { secrets: { ...draft(key).secrets, [field.slice(7)]: value } });
      else patch(key, { modelId: value, modelEdited: true });
    },
    touch: (key: string, field: ProviderField) => patch(key, { checkedFields: [...draft(key).checkedFields, field] }),
    error: (key: string, field: ProviderField) => draft(key).checkedFields.includes(field) ? fieldIssue(key, field) : undefined,
    validate, issue, applyOptions,
    clearDiscovery: (key: string) => patch(key, withoutDiscovery(key)),
    clearSecret,
    clearSecrets: () => { for (const key of Object.keys(drafts())) clearSecret(key); },
    acknowledgeSettings: (key: string, submitted: Readonly<Record<string, JsonValue>>) => {
      // Acknowledge the submitted snapshot; keep independent user edits pending on the other role.
      const row = draft(key);
      patch(
        key,
        row.settingsEdited
          ? { savedSettings: submitted }
          : { savedSettings: submitted, settings: { ...submitted }, settingsEdited: false },
      );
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
