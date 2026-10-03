import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import type { AgenticHostOperations, AgenticViewOperations, LegacyModelOnlyRunAuthorityInput, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileSelect } from "../configuration/ProfileControls";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";

/** Existing Basic inference authority, independently reviewed from any router. */
export function BasicProfileAccess(props: {
  readonly profile: CompositionPreset;
  readonly host?: AgenticHostOperations;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onAccessReview?: (review: ProfileAccessReview) => void;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly returnLabel?: string;
  /** A calling review can require one exact input scope, without granting another. */
  readonly inputScope?: "text" | "text_and_files";
}) {
  const [selectedFiles, setFiles] = createSignal(false);
  const files = () => props.inputScope ? props.inputScope === "text_and_files" : selectedFiles();
  const inputLabel = () => files() ? "Text and selected files" : "Text";
  const [review, setReview] = createSignal<ModelOnlyRunAuthority>();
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
  const selection = (): LegacyModelOnlyRunAuthorityInput => ({
    agentProviderId: props.profile.agentProviderId, expectedAgentProviderPluginId: props.profile.agentProviderPluginId,
    modelProviderId: props.profile.modelProviderId, expectedModelProviderPluginId: props.profile.modelProviderPluginId,
    modelId: props.profile.modelId, executionProfile: files()
      ? "agent.run.single_move.conversation_history.contextual.v1"
      : "agent.run.single_move.conversation_history.model_only.v1",
  });
  const complete = (value: ModelOnlyRunAuthority) => ["leaf_model", "conversation_history"].every(kind => value.requiredGrants.some(item => item.kind === kind));
  const allowed = () => !!review() && complete(review()!) && review()!.conjunctionActive && review()!.requiredGrants.every(item => item.state === "active");
  createEffect(() => {
    const result: ProfileAccessReview = {
      presetId: props.profile.presetId, presetRevision: props.profile.revision,
      scope: files() ? "text_and_files" : "text",
      state: busy() ? "checking" : error() ? "unavailable" : allowed() ? "allowed" : review() ? "needs_permission" : "not_reviewed",
    };
    untrack(() => props.onAccessReview?.(result));
  });
  async function inspect(operations: AgenticViewOperations, exact: LegacyModelOnlyRunAuthorityInput, profile: CompositionPreset, signal: AbortSignal) {
    const catalog = await operations.listModelOnlyCompositionPresets({ signal });
    const current = catalog.presets.find(item => item.presetId === profile.presetId);
    if (!current || current.revision !== profile.revision || current.availability !== "available" ||
      current.agentProviderId !== exact.agentProviderId || current.agentProviderPluginId !== exact.expectedAgentProviderPluginId ||
      current.modelProviderId !== exact.modelProviderId || current.modelProviderPluginId !== exact.expectedModelProviderPluginId || current.modelId !== exact.modelId) throw new Error("stale destination");
    const authority = await operations.inspectModelOnlyRunAuthority({ selection: exact, signal });
    if (!complete(authority)) throw new Error("incomplete destination authority");
    return authority;
  }
  async function refresh() {
    const operations = view;
    if (!operations || busy()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selection(), profile = props.profile;
    working(true); setReview(undefined); setError(undefined);
    try {
      const value = await withDeadline(inspect(operations, exact, profile, active.signal), 8_000, "Basic profile access");
      if (!disposed && current === generation && !active.signal.aborted) setReview(value);
    } catch { active.abort(); if (!disposed && current === generation) setError("This exact destination could not be reviewed. Refresh profiles if it changed, then reopen its details."); }
    finally { if (!disposed && current === generation) working(false); }
  }
  async function authorize() {
    const operations = view, displayed = review();
    if (!operations || !displayed || busy() || allowed()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selection(), profile = props.profile;
    working(true); setError(undefined);
    try {
      const latest = await withDeadline(inspect(operations, exact, profile, active.signal), 8_000, "Confirm Basic profile access");
      if (disposed || current !== generation || active.signal.aborted) return;
      if (latest.bindingDigest !== displayed.bindingDigest || JSON.stringify(latest.requiredGrants.map(item => [item.kind, item.authorityScopeSchemaId, item.authorityScopeDigest])) !== JSON.stringify(displayed.requiredGrants.map(item => [item.kind, item.authorityScopeSchemaId, item.authorityScopeDigest]))) {
        setReview(latest); setError("The destination’s exact permissions changed. Review the updated recipient before allowing access."); return;
      }
      await withDeadline(operations.grantModelOnlyRunAuthority({ selection: exact, signal: active.signal }), 12_000, "Allow Basic profile access");
      if (disposed || current !== generation || active.signal.aborted) return;
      // Confirm through an ordinary read. Never repeat a grant after uncertainty.
      const confirmed = await withDeadline(inspect(operations, exact, profile, active.signal), 8_000, "Confirm allowed access");
      if (!disposed && current === generation && !active.signal.aborted) setReview(confirmed);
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
    <p class="profile-wizard__hint">Messages with files and messages without files need separate conversation permissions. Allowing one does not allow the other.</p>
    <p class="profile-wizard__hint">The selected model receives your message and bounded conversation history{files() ? ", including the files selected for the prompt" : ""}.</p>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={review()}>{value => <>
      <UiKeyValueTable label="Basic destination access" compact>
        <tr><th scope="row">Model provider</th><td>{value().modelProviderId}</td></tr>
        <tr><th scope="row">Model</th><td>{value().modelId}</td></tr>
        <tr><th scope="row">Data destination</th><td>{value().dataEgressClass}</td></tr>
        <For each={value().requiredGrants}>{grant => <tr><th scope="row">{grant.kind === "leaf_model" ? "Model access" : "Conversation context"}</th><td>{grant.state === "active" ? "Allowed" : "Needs permission"}</td></tr>}</For>
      </UiKeyValueTable>
      <Show when={allowed()}><p role="status">Model and conversation access is allowed for {inputLabel()}.</p></Show>
    </>}</Show>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}
