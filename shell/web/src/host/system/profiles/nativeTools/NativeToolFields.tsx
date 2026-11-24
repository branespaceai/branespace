import { Button } from "@brane-uikit";
import { ProfileToolRow } from "../configuration/ProfileToolRow";
import { For, Show, batch, createEffect, createMemo, createSignal, on, onCleanup, untrack } from "solid-js";
import type { NativeToolCompatibilityState, NativeToolOption, OnboardingOperations } from "../../../../contracts/onboarding/onboarding";
import { providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileFetchButton, ProfileModelCombobox } from "../configuration/ProfileControls";

import { nativeRoles as roles, nativeCheckDisclosure, nativeToolBindings, savedNativeSelections, type NativeToolBindings } from "./nativeToolSelections";
export { nativeToolBindings, type NativeToolBindings } from "./nativeToolSelections";

export function nativeToolLabel(value: NativeToolBindings, role: "image" | "web"): string {
  const provider = role === "image" ? value.imageGenerationProviderId : value.webSearchProviderId;
  const plugin = role === "image" ? value.imageGenerationProviderPluginId : value.webSearchProviderPluginId;
  const model = role === "image" ? value.imageGenerationModelId : value.webSearchModelId;
  return provider && plugin && model ? `${providerDisplayName(provider, plugin)} · ${model}` : "Off";
}

const key = (provider: string, plugin: string, model: string) => JSON.stringify([provider, plugin, model]);
const optionKey = (option: NativeToolOption) => `${option.capabilityName}:${key(option.providerId, option.providerPluginId, option.modelId)}:${option.checkScopeDigest ?? ""}`;
const checkable = (option: NativeToolOption) => typeof option.checkScopeDigest === "string" && /^sha256:[0-9a-f]{64}$/.test(option.checkScopeDigest);
type NativeRole = (typeof roles)[number];
const checkMessages: Record<Exclude<NativeToolCompatibilityState, "supported">, string> = {
  not_confirmed: "The provider did not confirm support for this model. You can choose another model.",
  unavailable: "The provider could not complete the check. You can choose another model.",
  access_denied: "The provider denied access. Review its connection or choose another model.",
  outcome_unknown: "The check has no confirmed result. The provider may have charged for it. Refresh models to look for a result.",
};

export function NativeToolFields(props: {
  operations?: Pick<OnboardingOperations, "listNativeToolOptions" | "checkNativeToolCompatibility">;
  value: NativeToolBindings;
  chatModel?: { providerId: string; modelId: string };
  disabled: boolean;
  onChange: (value: NativeToolBindings) => void;
  onBusy?: (busy: boolean) => void;
  onWorking?: (working: boolean) => void;
  onReviewIssue?: (issue: { message: string; open(): void } | undefined) => void;
  requireCurrentOptions?: boolean;
}) {
  const [options, setOptions] = createSignal<readonly NativeToolOption[]>([]);
  const [loading, setLoading] = createSignal(false);
  const [fetched, setFetched] = createSignal(false);
  const [savedOnly, setSavedOnly] = createSignal(false);
  const [catalogDigest, setCatalogDigest] = createSignal<string>();
  const [nextCursor, setNextCursor] = createSignal<string | null>(null);
  const [optionsOperations, setOptionsOperations] = createSignal<typeof props.operations>();
  const [error, setError] = createSignal<string>();
  const [pending, setPending] = createSignal<Partial<Record<NativeRole["capability"], NativeToolOption>>>({});
  const [outcomes, setOutcomes] = createSignal<Record<string, NativeToolCompatibilityState>>({});
  const [checking, setChecking] = createSignal<NativeRole["capability"]>();
  const [expanded, setExpanded] = createSignal<Partial<Record<NativeRole["capability"], boolean>>>({});
  let request: AbortController | undefined;
  let disposed = false;
  const hasSelection = (role: NativeRole) => Boolean(props.value[role.provider] || props.value[role.plugin] || props.value[role.model]);
  const currentChoice = (role: NativeRole) => options().find(item => item.capabilityName === role.capability &&
    item.providerId === props.value[role.provider] && item.providerPluginId === props.value[role.plugin] && item.modelId === props.value[role.model]);
  const currentCatalog = () => fetched() && optionsOperations() === props.operations;
  const unresolved = () => roles.find(role => pending()[role.capability] || (props.requireCurrentOptions && hasSelection(role) &&
    (!currentCatalog() || !currentChoice(role) || currentChoice(role)?.compatibility === "unverified")));
  const reviewRequired = () => !!unresolved();
  let section!: HTMLDivElement;
  createEffect(() => {
    const role = unresolved();
    props.onReviewIssue?.(role ? {
      message: `${role.label} needs a model review for ${pending()[role.capability]?.modelId ?? props.value[role.model] ?? "the selected model"}.`,
      open() {
        setExpanded(values => ({ ...values, [role.capability]: true }));
        if (!currentCatalog()) void fetchOptions(false, !!props.requireCurrentOptions && savedNativeSelections(props.value).length > 0);
        const target = section.querySelector<HTMLElement>(`[data-native-role="${role.capability}"]`);
        target?.scrollIntoView?.({ block: "center" });
        target?.querySelector<HTMLElement>('button')?.focus();
      },
    } : undefined);
  });
  createEffect(on([() => props.operations, () => props.requireCurrentOptions], () => {
    if (request) request.abort();
    if (!checking()) { request = undefined; setLoading(false); }
    setFetched(false); setPending({}); setError(undefined);
    if (props.requireCurrentOptions && !checking() && savedNativeSelections(props.value).length) {
      untrack(() => void fetchOptions(false, true));
    }
  }));
  createEffect(() => props.onBusy?.(loading() || Boolean(checking()) || Object.values(pending()).some(Boolean) || Boolean(reviewRequired())));
  createEffect(() => props.onWorking?.(loading() || Boolean(checking())));
  onCleanup(() => { disposed = true; request?.abort(); request = undefined; props.onBusy?.(false); props.onWorking?.(false); });
  function select(role: NativeRole, candidate?: NativeToolOption) {
    setPending(values => ({ ...values, [role.capability]: undefined }));
    props.onChange({ ...props.value, [role.provider]: candidate?.providerId ?? null,
      [role.plugin]: candidate?.providerPluginId ?? null, [role.model]: candidate?.modelId ?? null });
  }
  async function check(role: NativeRole, candidate: NativeToolOption) {
    const operations = props.operations;
    const operation = operations?.checkNativeToolCompatibility;
    if (!currentCatalog() || !options().includes(candidate) || !checkable(candidate) || !operation || request || disposed || props.disabled || outcomes()[optionKey(candidate)] === "outcome_unknown") return;
    setPending(values => ({ ...values, [role.capability]: candidate }));
    const selectedBefore = JSON.stringify(nativeToolBindings(props.value));
    const operationId = crypto.randomUUID();
    const active = new AbortController(); request = active;
    // Waiting expires locally; a lost response never authorizes another billable check.
    const timeout = window.setTimeout(() => active.abort(), 330_000);
    setChecking(role.capability); setError(undefined);
    let state: NativeToolCompatibilityState = "outcome_unknown";
    try {
      const result = await operation({ capabilityName: candidate.capabilityName, providerId: candidate.providerId,
        providerPluginId: candidate.providerPluginId, modelId: candidate.modelId, operationId,
        expectedScopeDigest: candidate.checkScopeDigest!, allowBillableCheck: true, signal: active.signal });
      if (result.operationId === operationId && !active.signal.aborted) state = result.state;
    } catch { /* Delivery may have produced a billable effect; never repeat it automatically. */ }
    finally {
      window.clearTimeout(timeout);
      if (request === active) { request = undefined; setChecking(undefined); }
    }
    if (disposed) return;
    setOutcomes(values => ({ ...values, [optionKey(candidate)]: state }));
    if (props.operations !== operations || pending()[role.capability] !== candidate ||
      JSON.stringify(nativeToolBindings(props.value)) !== selectedBefore) return;
    if (state === "supported") {
      batch(() => {
        select(role, candidate);
        setExpanded(values => ({ ...values, [role.capability]: false }));
        setOptions(values => values.map(item => optionKey(item) === optionKey(candidate) ? { ...item, compatibility: "supported", evidence: "checked" } : item));
        if (nextCursor()) {
          setNextCursor(null);
          setError("Compatibility was confirmed. Refresh models to load the remaining choices.");
        }
      });
    }
  }
  async function fetchOptions(loadMore = false, exactSaved = false) {
    const operations = props.operations;
    const operation = operations?.listNativeToolOptions;
    if (!operation || request || disposed || (props.disabled && !exactSaved)) return;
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
      const page = await operation({ signal: active.signal, ...(cursor ? { cursor } : {}),
        ...(exactSaved ? { selections: savedNativeSelections(props.value) } : {}) });
      if (request !== active || active.signal.aborted || props.operations !== operations) return;
      if (loadMore && page.catalogDigest !== previousDigest) throw new TypeError("Tool choices changed.");
      const result = loadMore ? [...previousOptions, ...page.options] : page.options;
      const identities = result.map(item => `${item.capabilityName}:${key(item.providerId, item.providerPluginId, item.modelId)}`);
      if (new Set(identities).size !== identities.length) throw new TypeError("Tool choices repeat an identity.");
      const unverified: Partial<Record<NativeRole["capability"], NativeToolOption>> = {};
      for (const role of roles) {
        const prior = pending()[role.capability];
        if (prior && optionsOperations() === operations && !(currentChoice(role) === prior && hasSelection(role))) {
          unverified[role.capability] = result.find(item => optionKey(item) === optionKey(prior));
        }
        const current = result.find(item => item.capabilityName === role.capability &&
          item.providerId === props.value[role.provider] && item.providerPluginId === props.value[role.plugin] &&
          item.modelId === props.value[role.model]);
        if (current?.compatibility === "unverified" && !unverified[role.capability]) unverified[role.capability] = current;
      }
      // A saved tuple is not compatibility evidence. Surface a fresh check for
      // that exact selection without requiring an Off/On detour or changing it.
      batch(() => {
        setOptions(result); setOptionsOperations(operations); setFetched(true); setPending(unverified); setSavedOnly(exactSaved);
        setCatalogDigest(page.catalogDigest); setNextCursor(page.nextCursor);
      });
    } catch {
      if (request === active && props.operations === operations) {
        setNextCursor(null); setFetched(false);
        setError(loadMore
          ? "More models could not be loaded. Refresh models to try again. Your selections are saved."
          : "Models could not be loaded. Refresh models to try again. Your selections are saved.");
      }
    } finally {
      window.clearTimeout(timeout);
      if (request === active) {
        request = undefined; setLoading(false);
      }
    }
  }
  const working = () => loading() || Boolean(checking());
  return <div ref={section} aria-label="Image and Web tools">
    <For each={roles}>{role => {
      const currentKey = () => hasSelection(role) ? key(props.value[role.provider] ?? "", props.value[role.plugin] ?? "", props.value[role.model] ?? "") : "";
      const candidates = () => currentCatalog() ? options().filter(item => item.capabilityName === role.capability) : [];
      const isChatModel = (item: NativeToolOption) => Boolean(props.chatModel && item.catalogProviderId === props.chatModel.providerId && item.modelId === props.chatModel.modelId);
      const rank = (item: NativeToolOption) => item.evidence === "checked" ? 0 : item.compatibility !== "unverified" ? 1 :
        item.evidence === "suggested" ? 2 : isChatModel(item) ? 3 : 4;
      const ranked = createMemo(() => candidates().slice().sort((a, b) =>
        rank(a) - rank(b) || Number(isChatModel(b)) - Number(isChatModel(a))));
      const draft = () => {
        if (!currentCatalog()) return undefined;
        if (pending()[role.capability] || hasSelection(role)) return pending()[role.capability];
        return ranked().find(item => item.evidence === "checked" || item.evidence === "declared" ||
          item.evidence === "suggested" || isChatModel(item));
      };
      const choices = () => {
        const entries = ranked().map(item => ({
          value: key(item.providerId, item.providerPluginId, item.modelId),
          label: providerDisplayName(item.providerId, item.providerPluginId) + " · " + item.modelId,
          description: [item.evidence === "checked" ? "Previously checked" : item.compatibility !== "unverified" ? "Confirmed for this tool" :
            item.evidence === "suggested" ? "Provider lists this tool" : "Account model", isChatModel(item) ? "your chat model" : ""].filter(Boolean).join(" · "),
        }));
        if (currentKey() && !entries.some(item => item.value === currentKey())) entries.push({
          value: currentKey(), label: nativeToolLabel(props.value, role.capability === "web.search" ? "web" : "image") + " · saved selection", description: "",
        });
        return [{ value: "", label: "Off" }, ...entries];
      };
      const state = () => { const item = draft(); return item ? outcomes()[optionKey(item)] : undefined; };
      const review = () => hasSelection(role) && (currentChoice(role)?.compatibility === "unverified" || (props.requireCurrentOptions && (!currentCatalog() || !currentChoice(role))));
      function cancel() {
        const saved = currentChoice(role);
        setPending(values => ({ ...values, [role.capability]: saved?.compatibility === "unverified" ? saved : undefined }));
        setExpanded(values => ({ ...values, [role.capability]: false }));
      }
      function toggle() {
        if (expanded()[role.capability]) { cancel(); return; }
        setExpanded(values => ({ ...values, [role.capability]: true }));
        if (!currentCatalog() || (savedOnly() && !review())) void fetchOptions();
      }
      return <div data-native-role={role.capability}><ProfileToolRow title={role.title} icon={role.icon}
        summary={nativeToolLabel(props.value, role.capability === "web.search" ? "web" : "image")}
        action={expanded()[role.capability] ? "Close choices" : review() ? "Review model" : hasSelection(role) ? "Change model" : "Choose model"}
        expanded={Boolean(expanded()[role.capability])} disabled={props.disabled || working()} onToggle={toggle}>
        <Show when={expanded()[role.capability]}>
          <ProfileModelCombobox label={role.label} required={false} disallowEmptySelection placeholder="Search provider models…"
            value={draft() ? key(draft()!.providerId, draft()!.providerPluginId, draft()!.modelId) : currentKey()}
            options={choices()} disabled={props.disabled || working() || !currentCatalog()}
            onChange={value => {
              if (props.disabled || working() || !currentCatalog()) return;
              if (!value) { select(role); setExpanded(values => ({ ...values, [role.capability]: false })); return; }
              const item = candidates().find(candidate => key(candidate.providerId, candidate.providerPluginId, candidate.modelId) === value);
              if (item) setPending(values => ({ ...values, [role.capability]: item }));
            }} />
          <Show when={loading()}><p role="status" class="profile-wizard__hint">Loading provider models…</p></Show>
          <Show when={!props.operations?.listNativeToolOptions}><p role="status">Model discovery is unavailable on this connection.</p></Show>
          <Show when={draft()}>{candidate => <div class="profile-tool-row__decision" aria-label={role.label + " compatibility"}>
            <Show when={candidate().compatibility === "unverified"} fallback={<p class="profile-wizard__hint">Confirmed for this tool.</p>}>
              <Show when={state()} fallback={<p class="profile-wizard__hint">{candidate().evidence === "suggested" ?
                "The provider lists this tool for this model. Check it on this connection before using it." :
                "This model needs a compatibility check on this connection."}</p>}>
                {outcome => <p role="status">{checkMessages[outcome() as keyof typeof checkMessages]}</p>}
              </Show>
              <Show when={!checkable(candidate())}><p role="status">Refresh models to get a current compatibility check.</p></Show>
              <Show when={checkable(candidate()) && state() !== "outcome_unknown"}>
                <p class="profile-wizard__hint">{nativeCheckDisclosure(candidate().capabilityName)}</p>
              </Show>
            </Show>
            <div class="profile-tool-row__actions">
              <Show when={candidate().compatibility === "unverified"} fallback={
                <Button type="button" disabled={props.disabled || working()} onClick={() => { select(role, candidate()); setExpanded(values => ({ ...values, [role.capability]: false })); }}>Use model</Button>}>
                <ProfileFetchButton label="Check and use model" variant="primary" busy={checking() === role.capability}
                  disabled={props.disabled || working() || !checkable(candidate()) || !props.operations?.checkNativeToolCompatibility || state() === "outcome_unknown"}
                  onClick={() => void check(role, candidate())} />
              </Show>
              <Button type="button" variant="quiet" disabled={props.disabled || working()} onClick={cancel}>{hasSelection(role) ? "Cancel" : "Keep off"}</Button>
            </div>
          </div>}</Show>
          <Show when={review() && currentCatalog() && !currentChoice(role)}>
            <p role="status">{nextCursor() ? "Load more models to find the saved selection." : "The saved selection is absent from the current choices. Choose another model or turn this tool off."}</p>
          </Show>
          <Show when={currentCatalog() && !nextCursor() && !candidates().length && !hasSelection(role)}>
            <p class="profile-wizard__hint">No models are available for this tool. Check the provider in Settings → Connections.</p>
          </Show>
          <div class="profile-tool-row__actions">
            <Show when={nextCursor() && currentCatalog()}><ProfileFetchButton label="Load more models" disabled={props.disabled || working()} onClick={() => void fetchOptions(true)} /></Show>
            <Button type="button" variant="quiet" disabled={props.disabled || working() || !props.operations?.listNativeToolOptions} onClick={() => void fetchOptions()}>{savedOnly() ? "Browse provider models" : "Refresh models"}</Button>
            <Show when={hasSelection(role)}><Button type="button" variant="quiet" disabled={props.disabled || working()} onClick={() => {
              select(role); setExpanded(values => ({ ...values, [role.capability]: false }));
            }}>Turn off</Button></Show>
          </div>
        </Show>
      </ProfileToolRow></div>;
    }}</For>
    <Show when={error()}>{message => <p role="alert" class="br-error">{message()}</p>}</Show>
  </div>;
}
