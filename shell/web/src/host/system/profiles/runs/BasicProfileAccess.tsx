import { basicProfileAuthoritySelection, completeBasicAuthority } from "../../../../modules/agentic/profiles/basicAuthority";
import { reviewedAuthoritySelection, summaryCallDisclosure } from "../../../../modules/agentic/profiles/presentation";
import { Button } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import type { AgentRunAuthorityGrantKind, AgenticHostOperations, AgenticViewOperations, LegacyModelOnlyRunAuthorityInput, ModelOnlyRunAuthority } from "../../../../contracts/agents/agentic";
import type { CompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { egressLabel } from "../../../permissions/RelevancePermissionPresentation";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { ProfileDisclosure, ProfileSelect } from "../configuration/ProfileControls";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";
import { createDestinationInputChoice } from "./destinationInputChoice";

interface Review { readonly selection: LegacyModelOnlyRunAuthorityInput; readonly authority: ModelOnlyRunAuthority; }

function permissionName(row: Review, kind: AgentRunAuthorityGrantKind): string {
  if (kind === "leaf_model") return "model";
  if (kind === "context_compaction") return "compaction";
  if (kind === "compaction_summary") return "summary";
  return row.selection.executionProfile === "agent.run.single_move.conversation_history.contextual.v1"
    ? "conversation with selected files" : "text conversation";
}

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
  const [notice, setNotice] = createSignal<string>();
  let view: AgenticViewOperations | undefined;
  let request: AbortController | undefined;
  let generation = 0;
  let disposed = false;
  function releaseView() { view?.functionTools?.clear(); view?.routing?.clear(); view?.responseConstruction?.clear(); view = undefined; }
  function working(value: boolean) { setBusy(value); props.onBusyChange?.(value); }
  createEffect(() => {
    const host = props.host; props.profile; files();
    generation += 1; request?.abort(); releaseView(); setReview(undefined); setError(undefined); setNotice(undefined); working(false);
    if (!host) { setError("Reconnect to review this destination’s model and conversation access."); return; }
    try { view = host.bindAgenticView({ moduleId: "ai.branespace.shell.system", viewId: `basic-profile-access-${props.profile.presetId}` }); }
    catch { setError("This destination’s permission controls are unavailable. Reconnect and refresh."); return; }
    untrack(() => void refresh());
  });
  onCleanup(() => { disposed = true; generation += 1; request?.abort(); releaseView(); props.onBusyChange?.(false); });
  const selections = () => (files() && !props.inputScope ? [false, true] : [files()]).map(withFiles => basicProfileAuthoritySelection(props.profile, withFiles));
  const complete = (value: ModelOnlyRunAuthority) => completeBasicAuthority(props.profile, value);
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
    working(true); setReview(undefined); setError(undefined); setNotice(undefined);
    try {
      const value = await inspect(operations, exact, profile, active.signal);
      if (!disposed && current === generation && !active.signal.aborted) setReview(value);
    } catch { active.abort(); if (!disposed && current === generation) setError("This exact destination could not be reviewed. Refresh profiles if it changed, then reopen its details."); }
    finally { if (!disposed && current === generation) working(false); }
  }
  async function revokePrevious(index: number, kind: AgentRunAuthorityGrantKind) {
    const operations = view, displayed = review();
    if (!operations || !displayed || busy() || !displayed[index]?.selection.presetId) return;
    const state = (items: readonly Review[]) => items[index]?.authority.requiredGrants.find(item => item.kind === kind)?.state;
    if (state(displayed) !== "missing") return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selections(), profile = props.profile;
    const stale = () => disposed || current !== generation || active.signal.aborted;
    working(true); setError(undefined); setNotice(undefined);
    try {
      const latest = await inspect(operations, exact, profile, active.signal);
      if (stale()) return;
      if (reviewIdentity(latest) !== reviewIdentity(displayed) || state(latest) !== "missing") {
        setReview(latest); setError("Permissions changed. Review the current destination before revoking access."); return;
      }
      const target = latest[index]!;
      props.onGrantStart?.();
      const result = await withDeadline(operations.revokeModelOnlyRunAuthority({
        selection: reviewedAuthoritySelection(target.selection, target.authority), grantKind: kind, signal: active.signal,
      }), 12_000, "Revoke a previous Basic permission");
      if (stale()) return;
      const confirmed = await inspect(operations, exact, profile, active.signal);
      if (stale()) return;
      if (reviewIdentity(confirmed) !== reviewIdentity(latest) || state(confirmed) !== (result.grantFound ? "revoked" : "missing"))
        throw new Error("Unconfirmed revocation");
      setReview(confirmed);
      const name = permissionName(target, kind);
      setNotice(result.grantFound
        ? `Permission revoked for ${name}. Check any remaining approvals before allowing access.`
        : `No prior approval was found for ${name}. You can skip this permission.`);
    } catch {
      active.abort();
      if (!disposed && current === generation) {
        setReview(undefined); setError("Revocation could not be confirmed. Refresh destination permissions before taking another action.");
      }
    } finally { if (!disposed && current === generation) working(false); }
  }
  async function authorize() {
    const operations = view, displayed = review();
    if (!operations || !displayed || busy() || allowed()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const exact = selections(), profile = props.profile;
    working(true); setError(undefined); setNotice(undefined);
    try {
      let latest = await inspect(operations, exact, profile, active.signal);
      if (disposed || current !== generation || active.signal.aborted) return;
      if (reviewIdentity(latest) !== reviewIdentity(displayed)) {
        setReview(latest); setError("The destination’s exact permissions changed. Review the updated recipient before allowing access."); return;
      }
      setReview(latest);
      for (let index = 0; index < latest.length; index += 1) {
        if (isAllowed(latest[index]!)) continue;
        const target = latest[index]!;
        props.onGrantStart?.();
        await withDeadline(operations.grantModelOnlyRunAuthority({
          selection: reviewedAuthoritySelection(target.selection, target.authority), signal: active.signal,
        }), 12_000, "Allow Basic profile access");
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
    <Show when={props.profile.compactionProviderId}><p>Compaction provider: {props.profile.compactionProviderId}. This allows private summaries and settled tool exchanges to be retained in the conversation’s database. {summaryCallDisclosure(review()?.[0]?.authority.dataEgressClass)} Original messages remain unchanged.</p></Show>
    <Show when={notice()}>{message => <p role="status">{message()}</p>}</Show>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={review()}>{value => <>
      <UiKeyValueTable label="Basic destination access" compact>
        <tr><th scope="row">Model provider</th><td>{value()[0]!.authority.modelProviderId}</td></tr>
        <tr><th scope="row">Model</th><td>{value()[0]!.authority.modelId}</td></tr>
        <tr><th scope="row">Data destination</th><td>{egressLabel(value()[0]!.authority.dataEgressClass)}</td></tr>
        <For each={value()}>{(item, index) => <For each={item.authority.requiredGrants.filter(grant => index() === 0 || grant.kind === "conversation_history")}>{grant => <tr><th scope="row">{grant.kind === "leaf_model" ? "Model access" : grant.kind === "context_compaction" ? "Retain and compact context" : grant.kind === "compaction_summary" ? "Generate context summaries" : value().length > 1 ? `Conversation context · ${index() ? "With selected files" : "Text"}` : "Conversation context"}</th><td>{grant.state === "active" ? "Allowed" : grant.state === "revoked" ? "Revoked" : "Needs permission"}</td></tr>}</For>}</For>
      </UiKeyValueTable>
      <Show when={value().some(row => row.selection.presetId && row.authority.requiredGrants.some(item => item.state === "missing"))}>
        <ProfileDisclosure title="After restoring a backup">
          <p>If you restored this profile, revoke any saved approvals before allowing access again. Revocation affects all profiles that share the permission, including any new approval for it.</p>
          <For each={value()}>{(row, index) => <For each={row.authority.requiredGrants.filter(grant =>
            grant.state === "missing" && (index() === 0 || grant.kind === "conversation_history"))}>{grant =>
            <Button type="button" size="small" variant="quiet" disabled={busy()} onClick={() => void revokePrevious(index(), grant.kind)}>
              Revoke shared access for {permissionName(row, grant.kind)}
            </Button>
          }</For>}</For>
        </ProfileDisclosure>
      </Show>
      <Show when={allowed()}><p role="status">Model and conversation access is allowed for {inputLabel()}.</p></Show>
    </>}</Show>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}

function reviewIdentity(reviews: readonly Review[]): string {
  return JSON.stringify(reviews.map(review => [review.selection, review.authority.bindingDigest,
    review.authority.requiredGrants.map(({ state: _state, ...scope }) => scope)]));
}
