import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import type { AgenticHostOperations, AgenticViewOperations, LegacyModelOnlyRunAuthorityInput, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileSelect } from "../configuration/ProfileControls";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";
import { createDestinationInputChoice } from "./destinationInputChoice";

interface Review { readonly selection: LegacyModelOnlyRunAuthorityInput; readonly authority: ModelOnlyRunAuthority; }

/** Existing Basic inference authority, independently reviewed from any router. */
export function BasicProfileAccess(props: {
  readonly profile: CompositionPreset;
  readonly host?: AgenticHostOperations;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onGrantStart?: () => void;
  readonly onAccessReview?: (review: ProfileAccessReview) => void;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly returnLabel?: string;
  /** A calling review can require one exact input scope, without granting another. */
  readonly inputScope?: "text" | "text_and_files";
}) {
  const [selectedFiles, setFiles] = createDestinationInputChoice(() => props.profile);
  const files = () => props.inputScope ? props.inputScope === "text_and_files" : selectedFiles();
  const inputLabel = () => files() ? "Text and selected files" : "Text";
  const [review, setReview] = createSignal<readonly Review[]>();
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  let view: AgenticViewOperations | undefined;
  let request: AbortController | undefined;
  let generation = 0;
  let disposed = false;
  function releaseView() { view?.functionTools?.clear(); view?.routing?.clear(); view?.responseConstruction?.clear(); view = undefined; }
  function working(value: boolean) { setBusy(value); props.onBusyChange?.(value); }
  createEffect(() => {
    const host = props.host; props.profile; files();
    generation += 1; request?.abort(); releaseView(); setReview(undefined); setError(undefined); working(false);
    if (!host) { setError("Reconnect to review this destination’s model and conversation access."); return; }
    try { view = host.bindAgenticView({ moduleId: "ai.branespace.shell.system", viewId: `basic-profile-access-${props.profile.presetId}` }); }
    catch { setError("This destination’s permission controls are unavailable. Reconnect and refresh."); return; }
    untrack(() => void refresh());
  });
  onCleanup(() => { disposed = true; generation += 1; request?.abort(); releaseView(); props.onBusyChange?.(false); });
  const selection = (withFiles: boolean): LegacyModelOnlyRunAuthorityInput => ({
    ...(props.profile.compactionProviderId ? { presetId: props.profile.presetId, expectedPresetRevision: props.profile.revision } : {}),
    agentProviderId: props.profile.agentProviderId, expectedAgentProviderPluginId: props.profile.agentProviderPluginId,
    modelProviderId: props.profile.modelProviderId, expectedModelProviderPluginId: props.profile.modelProviderPluginId,
    modelId: props.profile.modelId, executionProfile: withFiles
      ? "agent.run.single_move.conversation_history.contextual.v1"
      : "agent.run.single_move.conversation_history.model_only.v1",
  });
  const selections = () => (files() && !props.inputScope ? [false, true] : [files()]).map(selection);
  const complete = (value: ModelOnlyRunAuthority) => ["leaf_model", "conversation_history",
    ...(props.profile.compactionProviderId ? ["context_compaction", "compaction_summary"] : []),
  ].every(kind => value.requiredGrants.some(item => item.kind === kind));
  const isAllowed = (value: Review) => complete(value.authority) && value.authority.conjunctionActive && value.authority.requiredGrants.every(item => item.state === "active");
  const allowed = () => !error() && !busy() && !!review()?.length && review()!.every(isAllowed);
  createEffect(() => {
    const result: ProfileAccessReview = {
      presetId: props.profile.presetId, presetRevision: props.profile.revision,
      scope: files() ? "text_and_files" : "text",
      state: busy() ? "checking" : error() ? "unavailable" : allowed() ? "allowed" : review() ? "needs_permission" : "not_reviewed",
    };
    untrack(() => props.onAccessReview?.(result));
  });
  async function inspect(operations: AgenticViewOperations, exacts: readonly LegacyModelOnlyRunAuthorityInput[], profile: CompositionPreset, signal: AbortSignal): Promise<readonly Review[]> {
    const catalog = await withDeadline(operations.listModelOnlyCompositionPresets({ signal }), 8_000, "Read Basic profile");
    if (signal.aborted) throw new Error("cancelled review");
    const exact = exacts[0]!;
    const current = catalog.presets.find(item => item.presetId === profile.presetId);
    if (!current || current.revision !== profile.revision || current.availability !== "available" ||
      current.agentProviderId !== exact.agentProviderId || current.agentProviderPluginId !== exact.expectedAgentProviderPluginId ||
      current.modelProviderId !== exact.modelProviderId || current.modelProviderPluginId !== exact.expectedModelProviderPluginId || current.modelId !== exact.modelId) throw new Error("stale destination");
    const reviews: Review[] = [];
    for (const selection of exacts) {
      if (signal.aborted) throw new Error("cancelled review");
      const authority = await withDeadline(operations.inspectModelOnlyRunAuthority({ selection, signal }), 8_000, "Review Basic permissions");
      if (!complete(authority) || authority.executionProfile !== selection.executionProfile) throw new Error("incomplete destination authority");
      reviews.push({ selection, authority });
    }
    return reviews;
  }
  async function refresh() {
    const operations = view;
    if (!operations || busy()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selections(), profile = props.profile;
    working(true); setReview(undefined); setError(undefined);
    try {
      const value = await inspect(operations, exact, profile, active.signal);
      if (!disposed && current === generation && !active.signal.aborted) setReview(value);
    } catch { active.abort(); if (!disposed && current === generation) setError("This exact destination could not be reviewed. Refresh profiles if it changed, then reopen its details."); }
    finally { if (!disposed && current === generation) working(false); }
  }
  async function authorize() {
    const operations = view, displayed = review();
    if (!operations || !displayed || busy() || allowed()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selections(), profile = props.profile;
    working(true); setError(undefined);
    try {
      let latest = await inspect(operations, exact, profile, active.signal);
      if (disposed || current !== generation || active.signal.aborted) return;
      if (reviewIdentity(latest) !== reviewIdentity(displayed)) {
        setReview(latest); setError("The destination’s exact permissions changed. Review the updated recipient before allowing access."); return;
      }
      setReview(latest);
      for (let index = 0; index < latest.length; index += 1) {
        if (isAllowed(latest[index]!)) continue;
        const compaction = latest[index]!.authority.requiredGrants.find(item => item.kind === "context_compaction");
        props.onGrantStart?.();
        await withDeadline(operations.grantModelOnlyRunAuthority({ selection: { ...latest[index]!.selection,
          ...(compaction ? { expectedCompactionScopeDigest: compaction.authorityScopeDigest } : {}),
        }, signal: active.signal }), 12_000, "Allow Basic profile access");
        if (disposed || current !== generation || active.signal.aborted) return;
        // Confirm each outcome before another exact grant. Uncertainty stops the batch.
        const confirmed = await inspect(operations, exact, profile, active.signal);
        if (disposed || current !== generation || active.signal.aborted) return;
        setReview(confirmed);
        if (reviewIdentity(confirmed) !== reviewIdentity(latest) || !isAllowed(confirmed[index]!)) {
          setError("Access could not be confirmed. Refresh this review before allowing remaining permissions."); return;
        }
        latest = confirmed;
      }
    } catch { active.abort(); if (!disposed && current === generation) { setReview(undefined); setError("Access could not be confirmed. Refresh this review to inspect current permissions; the command was not repeated."); } }
    finally { if (!disposed && current === generation) working(false); }
  }
  const Actions = () => <div class="profile-subdialog__actions">
    <Show when={props.onReturn}><Button variant={allowed() ? "primary" : "quiet"} disabled={busy()} onClick={() => props.onReturn?.()}>{props.returnLabel ?? "Done"}</Button></Show>
    <Button variant={!review() ? "primary" : "quiet"} type="button" disabled={busy()} onClick={() => void refresh()}>{busy() ? "Checking destination access…" : "Refresh destination permissions"}</Button>
    <Show when={review() && !allowed()}><Button variant="primary" type="button" disabled={busy()} onClick={() => void authorize()}>Allow model and conversation access</Button></Show>
  </div>;
  return <section aria-label="Basic Inference permissions">
    <h3>Destination permissions</h3>
    <p>Review this profile’s model and conversation access. Allowing access does not start a turn.</p>
    <Show when={!props.inputScope} fallback={<p><strong>Conversation input: {inputLabel()}</strong></p>}>
      <ProfileSelect label="Conversation input" value={files() ? "files" : "text"} disabled={busy()} options={[{ value: "text", label: "Text" }, { value: "files", label: "Text and selected files" }]} onChange={value => setFiles(value === "files")} />
    </Show>
    <Show when={files() && !props.inputScope}><p class="profile-wizard__hint">The permissions below cover messages both with and without selected files.</p></Show>
    <p class="profile-wizard__hint">The selected model receives your message and conversation context{files() ? ", including the files selected for the prompt" : ""}.</p>
    <Show when={props.profile.compactionProviderId}><p>Compaction provider: {props.profile.compactionProviderId}. This allows private summaries and settled tool exchanges to be retained in the conversation’s database. Summarization uses this profile’s model in separate calls and may incur usage charges. Original messages remain unchanged.</p></Show>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={review()}>{value => <>
      <UiKeyValueTable label="Basic destination access" compact>
        <tr><th scope="row">Model provider</th><td>{value()[0]!.authority.modelProviderId}</td></tr>
        <tr><th scope="row">Model</th><td>{value()[0]!.authority.modelId}</td></tr>
        <tr><th scope="row">Data destination</th><td>{value()[0]!.authority.dataEgressClass}</td></tr>
        <For each={value()}>{(item, index) => <For each={item.authority.requiredGrants.filter(grant => index() === 0 || grant.kind === "conversation_history")}>{grant => <tr><th scope="row">{grant.kind === "leaf_model" ? "Model access" : grant.kind === "context_compaction" ? "Retain and compact context" : grant.kind === "compaction_summary" ? "Generate context summaries" : value().length > 1 ? `Conversation context · ${index() ? "With selected files" : "Text"}` : "Conversation context"}</th><td>{grant.state === "active" ? "Allowed" : "Needs permission"}</td></tr>}</For>}</For>
      </UiKeyValueTable>
      <Show when={allowed()}><p role="status">Model and conversation access is allowed for {inputLabel()}.</p></Show>
    </>}</Show>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}

function reviewIdentity(reviews: readonly Review[]): string {
  return JSON.stringify(reviews.map(review => [review.selection, review.authority.bindingDigest,
    review.authority.requiredGrants.map(({ state: _state, ...scope }) => scope)]));
}
