import { Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, onCleanup, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import type { AgenticHostOperations, AgenticViewOperations, ModelOnlyRunAuthority, ToolAwareRunAuthorityInput } from "../../../../contracts/agents/agentic";
import type { SequentialCompositionPreset } from "../../../../contracts/onboarding/onboarding";
import { profileSupportsSequentialRun, selectableSequentialProfiles } from "../../../../modules/agentic/profiles/catalog";
import { authorityGrantLabel, authorityIsActiveForExecutionProfile, authoritySelection, reviewedAuthoritySelection } from "../../../../modules/agentic/profiles/presentation";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";
import { UiAlert, UiKeyValueTable } from "../../../ui/UiPrimitives";
import { providerDisplayName } from "../../../ui/providerLabels";
import { ProfileDisclosure, ProfileSelect } from "../configuration/ProfileControls";
import { createDestinationInputChoice } from "./destinationInputChoice";

interface Review {
  readonly selection: ToolAwareRunAuthorityInput;
  readonly authority: ModelOnlyRunAuthority;
}

/** Review the same exact native Agent authority used by ordinary conversations. */
export function AgentProfileAccess(props: {
  readonly profile: SequentialCompositionPreset;
  readonly host?: AgenticHostOperations;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onGrantStart?: () => void;
  readonly onAccessReview?: (review: ProfileAccessReview) => void;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly returnLabel?: string;
}) {
  const [files, setFiles] = createDestinationInputChoice(() => props.profile);
  const [review, setReview] = createSignal<readonly Review[]>();
  const [busy, setBusy] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const inputLabel = () => files() ? "Text and selected files" : "Text";
  const allowed = () => !error() && !busy() && !!review()?.length && review()!.every(isAllowed);
  let view: AgenticViewOperations | undefined;
  let request: AbortController | undefined;
  let generation = 0;
  let disposed = false;
  let heading: HTMLHeadingElement | undefined;
  let returnButton: HTMLButtonElement | undefined;
  function releaseView() { view?.functionTools?.clear(); view?.routing?.clear(); view?.responseConstruction?.clear(); view = undefined; }
  function working(value: boolean) { setBusy(value); props.onBusyChange?.(value); }
  createEffect(() => {
    const host = props.host; props.profile; files();
    generation += 1; request?.abort(); releaseView(); setReview(undefined); setError(undefined); working(false);
    if (!host) { setError("Reconnect to review this Agent’s permissions."); return; }
    try { view = host.bindAgenticView({ moduleId: "ai.branespace.shell.system", viewId: `agent-profile-access-${props.profile.presetId}` }); }
    catch { setError("This Agent’s permission controls are unavailable. Reconnect and refresh."); return; }
    untrack(() => void refresh());
  });
  onCleanup(() => { disposed = true; generation += 1; request?.abort(); releaseView(); props.onBusyChange?.(false); });
  createEffect(() => {
    const result: ProfileAccessReview = {
      presetId: props.profile.presetId, presetRevision: props.profile.revision,
      scope: files() ? "agent_text_and_files" : "agent_text",
      state: busy() ? "checking" : error() ? "unavailable" : allowed() ? "allowed" : review() ? "needs_permission" : "not_reviewed",
    };
    untrack(() => props.onAccessReview?.(result));
  });

  async function inspect(operations: AgenticViewOperations, saved: SequentialCompositionPreset, withFiles: boolean, signal: AbortSignal): Promise<readonly Review[]> {
    if (!operations.listSequentialCompositionPresets || saved.family !== "agent.run.composition_preset.sequential_trusted_host.v5") throw new Error("unsupported destination");
    const [companions, catalog] = await withDeadline(Promise.all([
      operations.listModelOnlyCompositionPresets({ signal }), operations.listSequentialCompositionPresets({ signal }),
    ]), 8_000, "Read Agent profile");
    if (signal.aborted) throw new Error("cancelled review");
    const current = selectableSequentialProfiles(companions, catalog).find(item => item.preset.presetId === saved.presetId);
    if (!current || !profileSupportsSequentialRun(current) || current.preset.revision !== saved.revision ||
        current.preset.family !== saved.family || current.preset.computerSelectionId !== saved.computerSelectionId ||
        current.preset.executionProfile !== saved.executionProfile) throw new Error("stale destination");
    const reviews: Review[] = [];
    // Each inspection uses the selected storage provider. Avoid competing reads
    // exhausting the same per-request deadline on a slower local database.
    for (const attachmentCount of withFiles ? [0, 1] : [0]) {
      if (signal.aborted) throw new Error("cancelled review");
      const selection = authoritySelection(current.companion, current.preset, attachmentCount);
      if (!("conversationAuthorityAgentProviderId" in selection) ||
          JSON.stringify(selection) !== JSON.stringify(authoritySelection(current.companion, saved, attachmentCount))) throw new Error("changed destination");
      const authority = await withDeadline(operations.inspectModelOnlyRunAuthority({ selection, signal }), 8_000, "Review Agent permissions");
      const kinds = ["leaf_model", "conversation_history",
        ...(selection.memoryMode === "bound" ? ["memory_retention", "memory_embedding"] : []),
        ...(selection.imageGenerationProviderId ? ["image_generation"] : []),
        ...(selection.webSearchProviderId ? ["web_search"] : []),
        ...(selection.presetId ? ["context_compaction", "compaction_summary"] : [])];
      if (authority.executionProfile !== selection.executionProfile || authority.requiredGrants.length !== kinds.length ||
          kinds.some((kind, index) => authority.requiredGrants[index]?.kind !== kind) ||
          authority.requiredGrants.some(grant => !("providerId" in grant))) throw new Error("incomplete Agent authority");
      reviews.push({ selection, authority });
    }
    return reviews;
  }
  async function refresh() {
    const operations = view;
    if (!operations || busy()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const saved = props.profile, withFiles = files();
    working(true); setReview(undefined); setError(undefined);
    try {
      const value = await inspect(operations, saved, withFiles, active.signal);
      if (!disposed && current === generation && !active.signal.aborted) setReview(value);
    } catch { active.abort(); if (!disposed && current === generation) setError("This Agent could not be reviewed. Refresh profiles if it changed, then reopen its details. Check that its providers and conversation profile are available."); }
    finally { if (!disposed && current === generation) { working(false); heading?.focus(); } }
  }
  async function authorize() {
    const operations = view, displayed = review();
    if (!operations || !displayed || busy() || allowed()) return;
    const current = ++generation; request?.abort(); const active = request = new AbortController();
    const saved = props.profile, withFiles = files();
    working(true); setError(undefined);
    try {
      let latest = await inspect(operations, saved, withFiles, active.signal);
      if (disposed || current !== generation || active.signal.aborted) return;
      if (reviewIdentity(latest) !== reviewIdentity(displayed)) {
        setReview(latest); setError("The Agent’s exact permissions changed. Review the updated recipients before allowing access."); return;
      }
      setReview(latest);
      for (let index = 0; index < latest.length; index += 1) {
        if (isAllowed(latest[index]!)) continue;
        props.onGrantStart?.();
        await withDeadline(operations.grantModelOnlyRunAuthority({ selection: reviewedAuthoritySelection(latest[index]!.selection, latest[index]!.authority), signal: active.signal }), 12_000, "Allow Agent permissions");
        if (disposed || current !== generation || active.signal.aborted) return;
        // Read back every outcome before another exact grant; uncertainty stops the batch.
        const confirmed = await inspect(operations, saved, withFiles, active.signal);
        if (disposed || current !== generation || active.signal.aborted) return;
        setReview(confirmed);
        if (reviewIdentity(confirmed) !== reviewIdentity(latest)) {
          setError("The Agent’s permissions changed while confirming access. Refresh and review the current recipients."); return;
        }
        if (!isAllowed(confirmed[index]!)) {
          setError("Access could not be confirmed. Refresh this review before allowing remaining permissions."); return;
        }
        latest = confirmed;
      }
    } catch { active.abort(); if (!disposed && current === generation) { setReview(undefined); setError("Access could not be confirmed. Refresh this review to inspect current permissions; the command was not repeated."); } }
    finally { if (!disposed && current === generation) { working(false); (allowed() && returnButton ? returnButton : heading)?.focus(); } }
  }
  const Actions = () => <div class="profile-subdialog__actions">
    <Show when={props.onReturn}><Button ref={returnButton} variant={allowed() ? "primary" : "quiet"} disabled={busy()} onClick={() => props.onReturn?.()}>{props.returnLabel ?? "Done"}</Button></Show>
    <Button variant={!review() ? "primary" : "quiet"} type="button" disabled={busy() || !view} onClick={() => void refresh()}>{busy() ? "Checking Agent permissions…" : "Refresh destination permissions"}</Button>
    <Show when={review() && !allowed()}><Button variant="primary" type="button" disabled={busy()} onClick={() => void authorize()}>Allow model, context and native tools</Button></Show>
  </div>;
  return <section aria-label="Agent permissions" aria-busy={busy()}>
    <ol class="function-tool-grants__steps" aria-label="Agent permission review steps">
      <li aria-current={!review() ? "step" : undefined}><span>1</span>Review access</li>
      <li aria-current={review() && !allowed() ? "step" : undefined}><span>2</span>Allow permissions</li>
      <li aria-current={allowed() ? "step" : undefined}><Icon name="check" />Done</li>
    </ol>
    <h3 ref={heading} tabIndex={-1}>Destination permissions</h3>
    <p>Review the recipients used by this Agent. Allowing access does not start a turn.</p>
    <ProfileSelect label="Conversation input" value={files() ? "files" : "text"} disabled={busy()} options={[{ value: "text", label: "Text" }, { value: "files", label: "Text and selected files" }]} onChange={value => setFiles(value === "files")} />
    <p class="profile-wizard__hint">The model receives your message and bounded conversation history{files() ? ", including the files selected for the prompt" : ""}.</p>
    <Show when={files()}><p class="profile-wizard__hint">The permissions below cover messages both with and without selected files.</p></Show>
    <Show when={props.profile.memoryMode === "bound"}><p class="profile-wizard__hint">Memory processing uses the recipients below for collection {props.profile.memoryScopeId}.</p></Show>
    <p class="profile-wizard__hint">Configured native tools receive image-generation requests or Web-search queries. Computer actions and other effects retain their normal run-time approvals.</p>
    <Show when={error()}>{message => <UiAlert severity="warning">{message()}</UiAlert>}</Show>
    <Show when={review()}>{value => <>
      <UiKeyValueTable label="Agent destination access" compact>
        <For each={displayGrants(value())}>{({ grant, label }) => <tr>
          <th scope="row">{label}</th>
          <td><Show when={"providerId" in grant ? grant : undefined}>{recipient => <>
            <strong>{providerDisplayName(recipient().providerId, recipient().providerPluginId)} · {recipient().modelId}</strong><br />
            <span>{egressLabel(recipient().dataEgressClass)} · High risk</span><br />
          </>}</Show>{grant.state === "active" ? "Allowed" : grant.state === "revoked" ? "Revoked" : "Needs permission"}</td>
        </tr>}</For>
      </UiKeyValueTable>
      <Show when={allowed()}><p role="status">Access is allowed for {inputLabel()}. Individual actions may still need approval.</p></Show>
      <ProfileDisclosure title="Exact permission identities"><UiKeyValueTable label="Exact Agent permission identities" compact>
        <For each={displayGrants(value())}>{({ grant, label }) => <tr><th scope="row">{label}</th><td>
          <Show when={"providerId" in grant ? grant : undefined}>{recipient => <>{recipient().providerId}<br />{recipient().providerPluginId}<br /></>}</Show>
          {grant.authorityScopeSchemaId}<br /><code>{grant.authorityScopeDigest}</code>
        </td></tr>}</For>
      </UiKeyValueTable></ProfileDisclosure>
    </>}</Show>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}

function reviewIdentity(reviews: readonly Review[]): string {
  return JSON.stringify(reviews.map(review => [review.selection, review.authority.bindingDigest,
    review.authority.requiredGrants.map(({ state: _state, ...scope }) => scope)]));
}

function isAllowed(review: Review): boolean {
  return authorityIsActiveForExecutionProfile(review.authority, review.selection.executionProfile);
}

function displayGrants(reviews: readonly Review[]) {
  const seen = new Set<string>();
  return reviews.flatMap((review, index) => review.authority.requiredGrants.flatMap(grant => {
    const identity = JSON.stringify([grant.kind, grant.authorityScopeSchemaId, grant.authorityScopeDigest, grant.state]);
    if (grant.kind !== "conversation_history" && seen.has(identity)) return [];
    seen.add(identity);
    const label = grant.kind === "leaf_model" ? "Model access" : authorityGrantLabel(grant.kind);
    return [{ grant, label: grant.kind === "conversation_history" && reviews.length > 1 ? `${label} · ${index ? "With selected files" : "Text"}` : label }];
  }));
}

function egressLabel(value: string): string {
  if (["none", "local_only", "local_process"].includes(value)) return "This device";
  if (["external_provider", "cloud_api", "external"].includes(value)) return "External provider";
  return value;
}
