import { Badge, Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, on, onCleanup, onMount } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import { RoutingProfileReviewError, type RoutingCandidate, type RoutingProfile, type RoutingProfileOperations, type RoutingProfileReview as Review } from "../../../../contracts/routing/routingProfiles";
import type { ProfileReasoningOperations } from "../../../../contracts/onboarding/onboarding";
import { ProfileReasoningEffort } from "../configuration/ProfileReasoningEffort";
import { ProfileDisclosure } from "../configuration/ProfileControls";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator, UiTooltip } from "../../../ui/UiPrimitives";
import { providerDisplayName } from "../../../ui/providerLabels";
import { egressLabel } from "../../../permissions/RelevancePermissionPresentation";
import { profileAccessScopeLabel, type ProfileAccessReview } from "../../../permissions/profileAccessReview";

export function RoutingProfileReview(props: {
  readonly profile: RoutingProfile;
  readonly profileReasoning?: ProfileReasoningOperations;
  readonly operations: RoutingProfileOperations;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onChanged?: () => void;
  readonly onOpenDestination?: (candidate: RoutingCandidate, initialStep?: "tools") => void;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly onEdit?: (step: "basics" | "destinations") => void;
  readonly onReload?: () => void;
  readonly destinationReviews?: Readonly<Record<string, ProfileAccessReview>>;
  readonly refreshRevision?: number;
}) {
  const [review, setReview] = createSignal<Review>();
  const [busy, setBusy] = createSignal(false);
  const [expired, setExpired] = createSignal(false);
  const [error, setError] = createSignal<string>();
  const [recovery, setRecovery] = createSignal<RoutingProfileReviewError["reason"]>();
  const [allowing, setAllowing] = createSignal(false);
  let heading!: HTMLHeadingElement;
  let active: AbortController | undefined;
  let timer: number | undefined;
  let disposed = false;
  onMount(() => void refresh());
  createEffect(on(() => props.refreshRevision, () => void refresh(), { defer: true }));
  onCleanup(() => { disposed = true; active?.abort(); window.clearTimeout(timer); props.onBusyChange?.(false); });
  function setWorking(value: boolean) { setBusy(value); props.onBusyChange?.(value); }
  async function refresh() {
    if (busy()) return;
    active?.abort(); window.clearTimeout(timer);
    const request = active = new AbortController();
    setWorking(true); setError(undefined); setRecovery(undefined); setReview(undefined); setExpired(false);
    try {
      const result = await withDeadline(props.operations.review({ profileId: props.profile.profileId, expectedRevision: props.profile.revision, signal: request.signal }), 8_000, "Routing access review");
      if (disposed || request.signal.aborted) return;
      if (result.profile.profileId !== props.profile.profileId || result.profile.revision !== props.profile.revision) throw new Error("stale");
      setReview(result);
      timer = window.setTimeout(() => setExpired(true), result.expiresInSeconds * 1_000);
    } catch (cause) { request.abort(); if (!disposed) {
      if (cause instanceof RoutingProfileReviewError) { setError(cause.message); setRecovery(cause.reason); }
      else setError("Routing access could not be reviewed. Refresh this exact saved profile before continuing.");
    } }
    finally { if (!disposed) setWorking(false); }
  }
  async function authorize() {
    const snapshot = review();
    if (!snapshot || busy() || expired() || needsEdit() || needsTools()) return;
    const request = active = new AbortController();
    setWorking(true); setAllowing(true); setError(undefined); setRecovery(undefined);
    let confirmed = false;
    try {
      await withDeadline(props.operations.authorize({ profileId: props.profile.profileId, expectedRevision: props.profile.revision, reviewId: snapshot.reviewId, signal: request.signal }), 30_000, "Authorize routing");
      if (!disposed && !request.signal.aborted) {
        setReview(undefined); confirmed = true; props.onChanged?.();
      }
    } catch { request.abort(); if (!disposed) { setReview(undefined); setError("The authorization result could not be confirmed. Refresh the review to inspect current access; no action was retried."); } }
    finally { if (!disposed) {
      setWorking(false); setAllowing(false);
      if (confirmed) await refresh();
      if (!disposed) heading.focus();
    } }
  }
  const missing = () => review()?.requirements.some(item => item.grantStatus !== "active");
  const needsTools = () => !!review()?.destinations.some(item => item.reason === "routing_destination_tools_changed");
  const needsEdit = () => recovery() === "router_changed" || !!review()?.destinations.some(item => item.state !== "current" && item.reason !== "routing_destination_tools_changed");
  const allowed = () => !!review() && !missing() && !expired() && !error() && !needsEdit() && !needsTools();
  const needsReview = () => !review() || expired() || !!error();
  const recoveryAction = () => (needsEdit() && !!props.onEdit) || (recovery() === "profile_changed" && !!props.onReload);
  const destinationReview = (item: Review["destinations"][number]) => {
    const result = props.destinationReviews?.[item.alias];
    return item.state === "current" && result?.presetId === item.presetId && result.presetRevision === item.presetRevision ? result : undefined;
  };
  const destinationStatus = (result?: ProfileAccessReview) => !result || result.state === "not_reviewed" ? "Not reviewed"
    : result.state === "allowed" ? "Allowed at last review" : result.state === "needs_permission" ? "Needs permission"
    : result.state === "checking" ? "Checking…" : "Review unavailable";
  const recipient = (item: Review["requirements"][number]) => {
    if (item.role === "routing_disclosure") return item.destination === props.profile.routerProviderId
      ? providerDisplayName(props.profile.routerProviderId, props.profile.routerPluginId) : item.destination;
    if (item.role === "context_compaction") return providerDisplayName(item.destination, item.destination);
    const separator = item.destination.indexOf(":");
    if (separator < 1) return item.destination;
    const provider = item.destination.slice(0, separator);
    return `${providerDisplayName(provider, provider)} (${item.destination.slice(separator + 1)})`;
  };
  const requirementGroups = createMemo(() => {
    const groups = new Map<string, { profileId?: string; name?: string; requirements: Review["requirements"][number][] }>();
    for (const item of review()?.requirements ?? []) {
      // Group only exact profile identities; keep legacy rows without identity separate by label.
      const key = item.profileId ? `id:${item.profileId}` : `label:${item.profileDisplayName ?? ""}`;
      const group = groups.get(key) ?? { profileId: item.profileId, name: item.profileDisplayName, requirements: [] };
      group.requirements.push(item); groups.set(key, group);
    }
    return [...groups.values()];
  });
  const Actions = () => <div class="routing-access__actions">
    <Show when={error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
    <Show when={expired() && !error() && !needsEdit()}><UiAlert severity="info">This review expired. Refresh it before allowing access.</UiAlert></Show>
    <Show when={!allowed() && !needsEdit() && !needsTools()}><p class="profile-wizard__hint">This review also covers the listed compaction permissions for your exact destination profiles. It starts no Run and grants no tool or computer access.</p></Show>
    <div class="routing-access__action-row">
      <Show when={props.onReturn && !allowed()}><Button variant="quiet" type="button" disabled={busy()} onClick={() => props.onReturn?.()}>Close</Button></Show>
      <UiAsyncButton variant={needsReview() && !recoveryAction() ? "primary" : "quiet"} disabled={busy()} onClick={refresh}>
        {busy() && !allowing() ? "Checking routing access…" : "Refresh routing review"}
      </UiAsyncButton>
      <Show when={needsEdit() && props.onEdit}><Button variant="primary" type="button" disabled={busy()} onClick={() => props.onEdit?.("basics")}>Edit routing profile</Button></Show>
      <Show when={recovery() === "profile_changed" && props.onReload}><Button variant="primary" type="button" disabled={busy()} onClick={() => props.onReload?.()}>Reload saved profile</Button></Show>
      <Show when={missing() && !needsReview() && !needsEdit() && !needsTools()}><UiAsyncButton variant="primary" disabled={busy()} onClick={authorize}>
        {allowing() ? "Allowing routing access…" : "Allow reviewed access"}
      </UiAsyncButton></Show>
      <Show when={props.onReturn && allowed()}><Button variant="primary" type="button" disabled={busy()} onClick={() => props.onReturn?.()}>Done</Button></Show>
    </div>
  </div>;
  return <section class="routing-access" aria-label="Routing access" aria-busy={busy()}>
    <Show when={!needsEdit() && !needsTools()}><ol class="function-tool-grants__steps" aria-label="Routing permission review steps">
      <li aria-current={needsReview() ? "step" : undefined}><span>1</span>Review access</li>
      <li aria-current={!needsReview() && missing() ? "step" : undefined}><span>2</span>Allow routing</li>
      <li aria-current={allowed() ? "step" : undefined}><Icon name="check" />Router access allowed</li>
    </ol></Show>
    <div class="routing-access__summary">
      <h3 ref={heading} tabIndex={-1}>{needsTools() ? "Review destination tools" : needsEdit() ? "Update this routing profile" : recovery() === "profile_changed" ? "Reload this routing profile" : allowed() ? "Router access is allowed" : needsReview() ? "Review router access" : "Allow this router’s permissions"}</h3>
      <p>{needsTools() ? "Open the marked profile to review its updated tools. Once saved, review its permissions and use the new version in this router."
        : needsEdit() && review() ? "Save the updated destinations first. Then review each profile’s permissions."
        : needsEdit() ? "Edit the routing profile to review the current router settings."
        : recovery() === "profile_changed" ? "Choose Reload saved profile to review its current saved version. No permission will be granted automatically."
        : allowed() ? "No further routing approval is needed. Review the required destination permissions below before using this router."
        : needsReview() ? busy() ? "Checking who receives your routing context and which permissions are needed…" : "Choose Refresh routing review below to check current access before continuing."
        : "Review destination permissions and routing recipients below, then choose Allow reviewed access."}</p>
    </div>
    <Show when={busy() && !review()}><UiLoadingIndicator label="Checking routing permissions…" /></Show>
    <Show when={review()}>{snapshot => <>
      <section class="routing-access__section" aria-label="Destination profile permissions">
        <div class="routing-access__section-heading"><h3>Destination profile permissions</h3><Badge class="br-badge">Required</Badge></div>
        <p>Each destination needs permissions before it can run. Results show the last review. Individual actions may still need approval.</p>
        <div class="routing-access__table-wrap"><table class="system-inventory__table routing-access__table routing-access__destinations" aria-label="Destination permission reviews" role="table">
          <thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">Destination profile</th><th scope="col" role="columnheader">Status</th><th scope="col" role="columnheader"><span class="br-sr-only">Actions</span></th></tr></thead>
          <tbody role="rowgroup"><For each={snapshot().destinations}>{(item, index) => {
            // Older Core reviews used the routing alias as the name of every unresolved destination.
            const name = () => item.state === "unavailable" && item.reason === "routing_destination_changed" && item.displayName === item.alias
              ? `Destination ${index() + 1}` : item.displayName;
            const access = () => destinationReview(item);
            const toolsChanged = item.reason === "routing_destination_tools_changed";
            const newVersion = item.reason === "routing_destination_revision_changed";
            const repairStatus = toolsChanged ? "Tools changed" : newVersion ? "New version" : "Unavailable";
            const needsUpdate = item.state !== "current" && !toolsChanged;
            const action = needsUpdate && props.onEdit ? (newVersion ? "Review new version" : "Edit destinations")
              : toolsChanged ? "Review tools" : "Review permissions";
            return <tr class="routing-access__destination" role="row">
              <th scope="row" role="rowheader"><strong>{name()}</strong><p class="routing-access__detail">{item.state !== "current" ? destinationRepair(item.reason)
                : access() ? profileAccessScopeLabel(access()!.scope) : "Model, context and tools"}</p></th>
              <td data-label="Status" role="cell"><Badge class="br-badge" data-tone={access()?.state === "allowed" ? "success" : access()?.state === "checking" ? "neutral" : "warning"}>
                {item.state === "current" ? destinationStatus(access()) : repairStatus}
              </Badge></td>
              <td class="routing-access__destination-action" role="cell"><Show when={props.onOpenDestination && props.profile.candidates.find(candidate => candidate.alias === item.alias)}>{candidate =>
                <Button variant={access()?.state === "allowed" ? "secondary" : "primary"} size="small" type="button" aria-label={`${action} for ${name()}`} disabled={busy() || (needsUpdate && !props.onEdit)}
                  onClick={() => needsUpdate ? props.onEdit?.("destinations") : toolsChanged ? props.onOpenDestination?.(candidate(), "tools") : props.onOpenDestination?.(candidate())}>{action}<Icon name="right" /></Button>
              }</Show></td>
            </tr>;
          }}</For></tbody>
        </table></div>
      </section>
      <Show when={snapshot().requirements.some(item => item.role === "classifier_model") && props.profileReasoning}>{operations =>
        <ProfileReasoningEffort operations={operations()} scope={{ family: "routing", profileId: props.profile.profileId, revision: props.profile.revision }} />
      }</Show>
      <section class="routing-access__section" aria-label="Router permissions">
        <h3>Routing and context permissions</h3>
        <p>The router receives the current request and destination definitions. Core prepares canonical conversation history for its classifier using this Profile’s selected strategy. Compaction and summary recipients for the router and destination profiles are listed below. Attachment contents and Memory are excluded from routing.</p>
        <div class="routing-access__table-wrap"><table class="system-inventory__table routing-access__table routing-access__requirements" aria-label="Routing access requirements" role="table">
          <thead role="rowgroup"><tr role="row"><th scope="col" role="columnheader">Requested access</th><th scope="col" role="columnheader">Recipient</th><th scope="col" role="columnheader">Risk</th><th scope="col" role="columnheader">Permission</th></tr></thead>
          <For each={requirementGroups()}>{group => <tbody role="rowgroup" aria-label={group.name ? `${group.name} permissions` : "Routing permissions"}>
            <Show when={group.name}><tr class="routing-access__owner" role="row"><th colSpan={4} scope="rowgroup" role="rowheader">
              <div class="routing-access__section-heading"><UiTooltip label={group.profileId ? `Saved profile: ${group.profileId}` : group.name!}>{id =>
                <strong tabIndex={0} aria-describedby={id}>{group.name}</strong>
              }</UiTooltip><Show when={group.profileId}><span class="routing-access__detail">{group.profileId === props.profile.profileId ? "Router" : "Destination profile"}</span></Show></div>
            </th></tr></Show>
            <For each={group.requirements}>{item => <tr class="routing-access__requirement" role="row">
              <th scope="row" role="rowheader"><strong>{requirementLabel(item.role)}</strong></th>
              <td data-label="Recipient" role="cell"><UiTooltip label={item.destination}>{id => <span class="routing-access__recipient" tabIndex={0} aria-describedby={id}>{recipient(item)}</span>}</UiTooltip>
                <span class="routing-access__detail">{item.dataEgressClass === "none" ? "No external transfer" : egressLabel(item.dataEgressClass)}</span></td>
              <td class="routing-access__risk" data-label="Risk" role="cell"><Badge class="br-badge" data-tone="warning">High risk</Badge></td>
              <td data-label="Permission" role="cell"><Badge class="br-badge" data-tone={expired() ? "neutral" : item.grantStatus === "active" ? "success" : "warning"}>
                {expired() ? "Refresh needed" : item.grantStatus === "active" ? "Allowed" : item.grantStatus === "revoked" ? "Previously revoked" : "Needs permission"}
              </Badge></td>
            </tr>}</For>
          </tbody>}</For>
        </table></div>
      </section>
    </>}</Show>
    <ProfileDisclosure title="Technical details and saved choices">
      <UiKeyValueTable label="Exact routing configuration" compact>
        <tr><th scope="row">Router provider</th><td>{props.profile.routerProviderId}</td></tr>
        <tr><th scope="row">Plugin</th><td>{props.profile.routerPluginId}</td></tr>
        <tr><th scope="row">Release</th><td><code>{props.profile.routerManifestDigest}</code></td></tr>
        <tr><th scope="row">Runtime</th><td><code>{props.profile.routerRuntimeArtifactRevision}</code></td></tr>
        <tr><th scope="row">Settings revision</th><td>{props.profile.routerSettingsRevision ?? "No settings"}</td></tr>
        <tr><th scope="row">Fallback alias</th><td>{props.profile.fallbackAlias ?? "Leave unresolved"}</td></tr>
        <For each={props.profile.candidates}>{item => <tr><th scope="row">Routing alias <code>{item.alias}</code></th><td>{item.description || "No purpose description"}<br /><code>{item.presetId} · {item.presetRevision}</code></td></tr>}</For>
      </UiKeyValueTable>
      <Show when={review()}>{snapshot => <UiKeyValueTable label="Exact permission recipients" compact>
        <For each={snapshot().requirements}>{item => <tr><th scope="row">{requirementLabel(item.role)}</th>
          <td><code>{item.destination}</code><br />Scope: <code>{item.authorityScopeSchemaId} · {item.authorityScopeDigest}</code></td></tr>}</For>
      </UiKeyValueTable>}</Show>
    </ProfileDisclosure>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}

function destinationRepair(reason: string | null): string {
  switch (reason) {
    case "routing_destination_tools_changed": return "A plugin providing a selected tool changed or is unavailable.";
    case "routing_destination_revision_changed": return "This router uses an older version. Review the current version before saving.";
    case "routing_destination_unavailable": return "This destination is no longer available. Remove or replace it in the routing profile.";
    case "routing_destination_companion_unavailable": return "This agent needs a compatible Basic Inference profile for conversation access.";
    default: return "Check this saved destination in the routing profile.";
  }
}

function requirementLabel(role: Review["requirements"][number]["role"]): string {
  return ({ routing_disclosure: "Choose a destination profile", classifier_model: "Use the routing model",
    context_compaction: "Prepare and retain conversation context", compaction_summary: "Summarize context when needed" })[role];
}
