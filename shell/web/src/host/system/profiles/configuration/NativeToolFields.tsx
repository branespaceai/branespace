import { For, Show, batch, createEffect, createSignal, onCleanup } from "solid-js";
import type { NativeToolCompatibilityState, NativeToolOption, OnboardingOperations, SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileFetchButton, ProfileModelCombobox } from "./ProfileControls";

export type NativeToolBindings = Pick<SequentialCompositionPreset,
  "imageGenerationProviderId" | "imageGenerationProviderPluginId" | "imageGenerationModelId" |
  "webSearchProviderId" | "webSearchProviderPluginId" | "webSearchModelId">;

export function nativeToolBindings(value?: NativeToolBindings): NativeToolBindings {
  return {
    imageGenerationProviderId: value?.imageGenerationProviderId ?? null,
    imageGenerationProviderPluginId: value?.imageGenerationProviderPluginId ?? null,
    imageGenerationModelId: value?.imageGenerationModelId ?? null,
    webSearchProviderId: value?.webSearchProviderId ?? null,
    webSearchProviderPluginId: value?.webSearchProviderPluginId ?? null,
    webSearchModelId: value?.webSearchModelId ?? null,
  };
}

export function nativeToolLabel(value: NativeToolBindings, role: "image" | "web"): string {
  const provider = role === "image" ? value.imageGenerationProviderId : value.webSearchProviderId;
  const plugin = role === "image" ? value.imageGenerationProviderPluginId : value.webSearchProviderPluginId;
  const model = role === "image" ? value.imageGenerationModelId : value.webSearchModelId;
  return provider && plugin && model ? `${providerDisplayName(provider, plugin)} · ${model}` : "Off";
}

const roles = [
  { capability: "image.generate", label: "Image generation", provider: "imageGenerationProviderId", plugin: "imageGenerationProviderPluginId", model: "imageGenerationModelId" },
  { capability: "web.search", label: "Web search", provider: "webSearchProviderId", plugin: "webSearchProviderPluginId", model: "webSearchModelId" },
] as const;
const key = (provider: string, plugin: string, model: string) => JSON.stringify([provider, plugin, model]);
const optionKey = (option: NativeToolOption) => `${option.capabilityName}:${key(option.providerId, option.providerPluginId, option.modelId)}:${option.checkScopeDigest ?? ""}`;
const checkable = (option: NativeToolOption) => typeof option.checkScopeDigest === "string" && /^sha256:[0-9a-f]{64}$/.test(option.checkScopeDigest);
type NativeRole = (typeof roles)[number];
const checkMessages: Record<Exclude<NativeToolCompatibilityState, "supported">, string> = {
  not_confirmed: "This model did not confirm support for the tool. Your current selection has been kept.",
  unavailable: "The compatibility check is unavailable. Your current selection has been kept.",
  access_denied: "The provider did not allow this check. Review its connection and permissions; your current selection has been kept.",
  outcome_unknown: "The check's outcome is unknown. It will not be repeated. Fetch choices later to inspect compatibility, or choose another model.",
};

export function NativeToolFields(props: {
  operations?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility">;
  value: NativeToolBindings;
  disabled: boolean;
  onChange: (value: NativeToolBindings) => void;
  onBusy?: (busy: boolean) => void;
  onWorking?: (working: boolean) => void;
  requireCurrentOptions?: boolean;
}) {
  const [options, setOptions] = createSignal<readonly NativeToolOption[]>([]);
  const [loading, setLoading] = createSignal(false);
  const [fetched, setFetched] = createSignal(false);
  const [catalogDigest, setCatalogDigest] = createSignal<string>();
  const [nextCursor, setNextCursor] = createSignal<string | null>(null);
  const [optionsOperations, setOptionsOperations] = createSignal<typeof props.operations>();
  const [error, setError] = createSignal<string>();
  const [pending, setPending] = createSignal<Partial<Record<NativeRole["capability"], NativeToolOption>>>({});
  const [outcomes, setOutcomes] = createSignal<Record<string, NativeToolCompatibilityState>>({});
  const [checking, setChecking] = createSignal(false);
  let request: AbortController | undefined;
  let disposed = false;
  const hasSelection = (role: NativeRole) => Boolean(props.value[role.provider] || props.value[role.plugin] || props.value[role.model]);
  const currentChoice = (role: NativeRole) => options().find(item => item.capabilityName === role.capability &&
    item.providerId === props.value[role.provider] && item.providerPluginId === props.value[role.plugin] && item.modelId === props.value[role.model]);
  const currentCatalog = () => fetched() && optionsOperations() === props.operations;
  const reviewRequired = () => props.requireCurrentOptions && roles.some(role => hasSelection(role) &&
    (!currentCatalog() || !currentChoice(role) || currentChoice(role)?.compatibility === "unverified"));
  createEffect(() => props.onBusy?.(loading() || checking() || Object.values(pending()).some(Boolean) || Boolean(reviewRequired())));
  createEffect(() => props.onWorking?.(loading() || checking()));
  onCleanup(() => { disposed = true; request?.abort(); request = undefined; props.onBusy?.(false); props.onWorking?.(false); });
  function select(role: NativeRole, candidate?: NativeToolOption) {
    setPending(values => ({ ...values, [role.capability]: undefined }));
    props.onChange({ ...props.value, [role.provider]: candidate?.providerId ?? null,
      [role.plugin]: candidate?.providerPluginId ?? null, [role.model]: candidate?.modelId ?? null });
  }
  async function check(role: NativeRole) {
    const candidate = pending()[role.capability], operations = props.operations;
    const operation = operations?.checkNativeToolCompatibility;
    if (!candidate || !checkable(candidate) || !operation || request || disposed || props.disabled || outcomes()[optionKey(candidate)] === "outcome_unknown") return;
    const selectedBefore = JSON.stringify(nativeToolBindings(props.value));
    const operationId = crypto.randomUUID();
    const active = new AbortController(); request = active;
    // Waiting expires locally; a lost response never authorizes another billable check.
    const timeout = window.setTimeout(() => active.abort(), 330_000);
    setChecking(true); setError(undefined);
    let state: NativeToolCompatibilityState = "outcome_unknown";
    try {
      const result = await operation({ capabilityName: candidate.capabilityName, providerId: candidate.providerId,
        providerPluginId: candidate.providerPluginId, modelId: candidate.modelId, operationId,
        expectedScopeDigest: candidate.checkScopeDigest!, allowBillableCheck: true, signal: active.signal });
      if (result.operationId === operationId && !active.signal.aborted) state = result.state;
    } catch { /* Delivery may have produced a billable effect; never repeat it automatically. */ }
    finally {
      window.clearTimeout(timeout);
      if (request === active) { request = undefined; setChecking(false); }
    }
    if (disposed) return;
    setOutcomes(values => ({ ...values, [optionKey(candidate)]: state }));
    if (props.operations !== operations || pending()[role.capability] !== candidate ||
      JSON.stringify(nativeToolBindings(props.value)) !== selectedBefore) return;
    if (state === "supported") {
      batch(() => {
        select(role, { ...candidate, compatibility: "supported" });
        setOptions(values => values.map(item => optionKey(item) === optionKey(candidate) ? { ...item, compatibility: "supported" } : item));
        if (nextCursor()) {
          setNextCursor(null);
          setError("Compatibility was confirmed. Fetch image and Web tools again to load the remaining choices.");
        }
      });
    }
  }
  async function fetchOptions(loadMore = false) {
    const operations = props.operations;
    const operation = operations?.listNativeToolOptions;
    if (!operation || request || disposed || props.disabled) return;
    const cursor = loadMore ? nextCursor() : null;
    const previousDigest = catalogDigest();
    const previousOptions = options();
    if (loadMore && (!cursor || !currentCatalog())) return;
    const active = new AbortController();
    request = active;
    const timeout = window.setTimeout(() => active.abort(), 30_000);
    setLoading(true); setError(undefined);
    if (!loadMore) { setFetched(false); setNextCursor(null); }
    try {
      const page = await operation({ signal: active.signal, ...(cursor ? { cursor } : {}) });
      if (request !== active || active.signal.aborted || props.operations !== operations) return;
      if (loadMore && page.catalogDigest !== previousDigest) throw new TypeError("Tool choices changed.");
      const result = loadMore ? [...previousOptions, ...page.options] : page.options;
      const identities = result.map(item => `${item.capabilityName}:${key(item.providerId, item.providerPluginId, item.modelId)}`);
      if (new Set(identities).size !== identities.length) throw new TypeError("Tool choices repeat an identity.");
      const unverified: Partial<Record<NativeRole["capability"], NativeToolOption>> = loadMore ? { ...pending() } : {};
      for (const role of roles) {
        const current = result.find(item => item.capabilityName === role.capability &&
          item.providerId === props.value[role.provider] && item.providerPluginId === props.value[role.plugin] &&
          item.modelId === props.value[role.model]);
        if (current?.compatibility === "unverified" && !unverified[role.capability]) unverified[role.capability] = current;
      }
      // A saved tuple is not compatibility evidence. Surface a fresh check for
      // that exact selection without requiring an Off/On detour or changing it.
      batch(() => {
        setOptions(result); setOptionsOperations(operations); setFetched(true); setPending(unverified);
        setCatalogDigest(page.catalogDigest); setNextCursor(page.nextCursor);
      });
    } catch {
      if (request === active && props.operations === operations) {
        setNextCursor(null); setFetched(false);
        setError(loadMore
          ? "More tool choices could not be loaded. Fetch image and Web tools again to refresh the choices. Your selections have been kept."
          : "Tool choices could not be fetched. Your selected image and Web providers have been kept.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined; setLoading(false);
      }
    }
  }
  return <section class="profile-editor-fields" aria-label="Image and Web tools">
    <div class="profile-editor-fields__wide">
      <p class="profile-wizard__hint">Image generation and Web search are separate tools. Choose their provider and model explicitly; access is reviewed when you authorize the saved profile.</p>
      <Show when={reviewRequired() && !currentCatalog()}>
        <p class="profile-wizard__hint">Click “Fetch image and Web tools”, then click “Check compatibility” for each unchecked tool. Turn off any tools you don’t want to check before saving.</p>
      </Show>
      <ProfileFetchButton label="Fetch image and Web tools" busy={loading()} disabled={props.disabled || checking() || !props.operations?.listNativeToolOptions} onClick={() => void fetchOptions()} />
      <Show when={currentCatalog() && nextCursor()}>
        <ProfileFetchButton label="Load more image and Web tools" disabled={props.disabled || loading() || checking()} onClick={() => void fetchOptions(true)} />
      </Show>
    </div>
    <For each={roles}>{role => {
      const currentKey = () => props.value[role.provider] && props.value[role.plugin] && props.value[role.model]
        ? key(props.value[role.provider]!, props.value[role.plugin]!, props.value[role.model]!) : "";
      const candidates = () => options().filter(item => item.capabilityName === role.capability);
      const choices = () => {
        const entries = [{ value: "", label: "Off" }, ...candidates().map(item => ({
          value: key(item.providerId, item.providerPluginId, item.modelId),
          label: `${providerDisplayName(item.providerId, item.providerPluginId)} · ${item.modelId}${item.compatibility === "unverified" ? " · Compatibility not checked" : ""}`,
        }))];
        if (currentKey() && !entries.some(item => item.value === currentKey())) entries.push({
          value: currentKey(), label: `${providerDisplayName(props.value[role.provider]!, props.value[role.plugin]!)} · ${props.value[role.model]} · saved selection`,
        });
        return entries;
      };
      return <div>
        <ProfileModelCombobox label={role.label} required={false} disallowEmptySelection placeholder="Search providers or models…"
          value={pending()[role.capability] ? key(pending()[role.capability]!.providerId, pending()[role.capability]!.providerPluginId, pending()[role.capability]!.modelId) : currentKey()} options={choices()} disabled={props.disabled || loading() || checking()}
          onChange={value => {
            if (checking() || loading() || props.disabled) return;
            const candidate = candidates().find(item => key(item.providerId, item.providerPluginId, item.modelId) === value);
            if (value && !candidate && value !== currentKey()) return;
            if (candidate?.compatibility === "unverified") setPending(values => ({ ...values, [role.capability]: candidate }));
            else if (value === currentKey()) setPending(values => ({ ...values, [role.capability]: undefined }));
            else select(role, candidate);
          }} />
        <Show when={pending()[role.capability]}>{candidate => <div aria-label={`${role.label} compatibility`}>
          <p class="profile-wizard__hint">Compatibility not checked. Checking sends one real, potentially billable request with synthetic content to this provider. It does not send your profile or conversation content.</p>
          <Show when={!checkable(candidate())}><p role="status">A current provider scope is unavailable. Fetch choices again before checking compatibility.</p></Show>
          <Show when={outcomes()[optionKey(candidate())] && outcomes()[optionKey(candidate())] !== "supported"}>
            <p role="status">{checkMessages[outcomes()[optionKey(candidate())] as Exclude<NativeToolCompatibilityState, "supported">]}</p>
          </Show>
          <ProfileFetchButton label="Check compatibility" busy={checking()} disabled={props.disabled || loading() || !checkable(candidate()) || !props.operations?.checkNativeToolCompatibility || outcomes()[optionKey(candidate())] === "outcome_unknown"} onClick={() => void check(role)} />
          <Show when={key(candidate().providerId, candidate().providerPluginId, candidate().modelId) === currentKey()}
            fallback={<ProfileFetchButton label="Keep current selection" disabled={props.disabled || loading() || checking()} onClick={() => {
              const current = candidates().find(item => key(item.providerId, item.providerPluginId, item.modelId) === currentKey());
              setPending(values => ({ ...values, [role.capability]: current?.compatibility === "unverified" ? current : undefined }));
            }} />}>
            <ProfileFetchButton label="Turn this tool off" disabled={props.disabled || loading() || checking()} onClick={() => select(role)} />
          </Show>
        </div>}</Show>
        <Show when={props.requireCurrentOptions && currentCatalog() && hasSelection(role) && !currentChoice(role)}>
          <p role="status" class="profile-wizard__hint">{nextCursor()
            ? "The saved selection has not been loaded yet. Load more image and Web tools to find it before saving."
            : "The saved selection is not in the current choices. Compatibility cannot be confirmed. Fetch again, choose another model, or turn this tool off before saving."}</p>
        </Show>
        <Show when={currentCatalog() && !nextCursor() && candidates().length === 0 && !(props.requireCurrentOptions && hasSelection(role))}>
          <p class="profile-wizard__hint">No ready provider is available. Install a plugin that supplies this tool and configure its connection in System settings, then fetch again.</p>
        </Show>
      </div>;
    }}</For>
    <Show when={error()}>{message => <p role="alert" class="br-error profile-editor-fields__wide">{message()}</p>}</Show>
  </section>;
}
