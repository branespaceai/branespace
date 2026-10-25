import { Badge, Button, Icon } from "@brane-uikit";
import { For, Show, createEffect, createSignal, on, onCleanup, onMount } from "solid-js";
import { Portal } from "solid-js/web";
import { withDeadline } from "../../../../composition/lifecycle";
import { RoutingProfileReviewError, type RoutingCandidate, type RoutingProfile, type RoutingProfileOperations, type RoutingProfileReview as Review } from "../../../../contracts/routing/routingProfiles";
import { ProfileDisclosure } from "../configuration/ProfileControls";
import { UiAlert, UiAsyncButton, UiKeyValueTable, UiLoadingIndicator } from "../../../ui/UiPrimitives";
import { providerDisplayName } from "../../../ui/providerLabels";
import { egressLabel } from "../../../permissions/RelevancePermissionPresentation";
import { profileAccessScopeLabel, type ProfileAccessReview } from "../../../permissions/profileAccessReview";

export function RoutingProfileReview(props: {
  readonly profile: RoutingProfile;
  readonly operations: RoutingProfileOperations;
  readonly onBusyChange?: (busy: boolean) => void;
  readonly onChanged?: () => void;
  readonly onOpenDestination?: (candidate: RoutingCandidate) => void;
  readonly actionHost?: HTMLElement;
  readonly onReturn?: () => void;
  readonly onEdit?: () => void;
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
    if (!snapshot || busy() || expired()) return;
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
  const allowed = () => !!review() && !missing() && !expired() && !error();
  const needsReview = () => !review() || expired() || !!error();
  const needsEdit = () => recovery() === "router_changed" || !!review()?.destinations.some(item => item.state !== "current");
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
    const separator = item.destination.indexOf(":");
    if (separator < 1) return item.destination;
    const provider = item.destination.slice(0, separator);
    return `${providerDisplayName(provider, provider)} (${item.destination.slice(separator + 1)})`;
  };
  const Actions = () => <div class="routing-access__actions">
    <Show when={error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
    <Show when={expired() && !error()}><UiAlert severity="info">This review expired. Refresh it before allowing access.</UiAlert></Show>
    <Show when={!allowed()}><p class="profile-wizard__hint">This review also covers the listed compaction permissions for your exact destination profiles. It starts no Run and grants no tool or computer access.</p></Show>
    <div class="routing-access__action-row">
      <Show when={props.onReturn && !allowed()}><Button variant="quiet" type="button" disabled={busy()} onClick={() => props.onReturn?.()}>Close</Button></Show>
      <UiAsyncButton variant={needsReview() && !recoveryAction() ? "primary" : "quiet"} disabled={busy()} onClick={refresh}>
        {busy() && !allowing() ? "Checking routing access…" : "Refresh routing review"}
      </UiAsyncButton>
      <Show when={needsEdit() && props.onEdit}><Button variant="primary" type="button" disabled={busy()} onClick={() => props.onEdit?.()}>Edit routing profile</Button></Show>
      <Show when={recovery() === "profile_changed" && props.onReload}><Button variant="primary" type="button" disabled={busy()} onClick={() => props.onReload?.()}>Reload saved profile</Button></Show>
      <Show when={missing() && !needsReview() && !recoveryAction()}><UiAsyncButton variant="primary" disabled={busy()} onClick={authorize}>
        {allowing() ? "Allowing routing access…" : "Allow reviewed access"}
      </UiAsyncButton></Show>
      <Show when={props.onReturn && allowed()}><Button variant={recoveryAction() ? "quiet" : "primary"} type="button" disabled={busy()} onClick={() => props.onReturn?.()}>Done</Button></Show>
    </div>
  </div>;
  return <section class="routing-access" aria-label="Routing access" aria-busy={busy()}>
    <ol class="function-tool-grants__steps" aria-label="Routing permission review steps">
      <li aria-current={needsReview() ? "step" : undefined}><span>1</span>Review access</li>
      <li aria-current={!needsReview() && missing() ? "step" : undefined}><span>2</span>Allow routing</li>
      <li aria-current={allowed() ? "step" : undefined}><Icon name="check" />Router access allowed</li>
    </ol>
    <div class="routing-access__summary">
      <h3 ref={heading} tabIndex={-1}>{needsEdit() ? "Update this routing profile" : recovery() === "profile_changed" ? "Reload this routing profile" : allowed() ? "Router access is allowed" : needsReview() ? "Review router access" : "Allow this router’s permissions"}</h3>
      <p>{needsEdit() ? "Choose Edit routing profile to review the current router and destination choices. Saving does not grant permissions or send your message."
        : recovery() === "profile_changed" ? "Choose Reload saved profile to review its current saved version. No permission will be granted automatically."
        : allowed() ? "No further routing approval is needed. Destination profiles have their own permissions, which you can review below."
        : needsReview() ? busy() ? "Checking who receives your routing context and which permissions are needed…" : "Choose Refresh routing review below to check current access before continuing."
        : "Review who receives your routing context, then choose Allow routing access below."}</p>
    </div>
    <Show when={busy() && !review()}><UiLoadingIndicator label="Checking routing permissions…" /></Show>
    <Show when={review()}>{snapshot => <>
      <section class="routing-access__section" aria-label="Router permissions">
        <p>The router receives the current request and destination definitions. Core prepares canonical conversation history for its classifier using this Profile’s selected strategy. Compaction and summary recipients for the router and destination profiles are listed below. Attachment contents and Memory are excluded from routing.</p>
        <ul class="routing-access__list" aria-label="Routing access requirements"><For each={snapshot().requirements}>{item => <li>
          <div class="routing-access__row">
            <div><strong>{item.role === "routing_disclosure" ? "Choose a destination profile" : item.role === "context_compaction" ? "Prepare and retain conversation context" : item.role === "compaction_summary" ? "Summarize context when needed" : "Use the routing model"}</strong>
              <p>{recipient(item)}</p><Show when={item.profileDisplayName}><p>Profile: {item.profileDisplayName}</p></Show><small>{egressLabel(item.dataEgressClass)} · High risk</small></div>
            <Badge class="br-badge" data-tone={expired() ? "neutral" : item.grantStatus === "active" ? "success" : "warning"}>
              {expired() ? "Refresh needed" : item.grantStatus === "active" ? "Allowed" : "Needs permission"}
            </Badge>
          </div>
        </li>}</For></ul>
      </section>
      <section class="routing-access__section" aria-label="Destination profile permissions">
        <h3>Destination profile permissions</h3>
        <p>Use <strong>Review permissions</strong> to check each profile’s model, context and tools, then return here to see the result. Results show the last review; individual actions may still need approval.</p>
        <ul class="routing-access__list"><For each={snapshot().destinations}>{item => <li class="routing-access__row">
          <div><strong>{item.displayName}</strong><p class="profile-wizard__hint">{item.state !== "current" ? "This saved profile changed or is unavailable. Update the router’s destination selection."
            : !destinationReview(item) ? "Open to check permissions" : profileAccessScopeLabel(destinationReview(item)!.scope)}</p></div>
          <div class="routing-access__destination-actions">
            <Badge class="br-badge" data-tone={item.state !== "current" || destinationReview(item)?.state === "unavailable" || destinationReview(item)?.state === "needs_permission" ? "warning" : destinationReview(item)?.state === "allowed" ? "success" : "neutral"}>
              {item.state !== "current" ? "Unavailable" : destinationStatus(destinationReview(item))}
            </Badge>
            <Show when={props.onOpenDestination && props.profile.candidates.find(candidate => candidate.alias === item.alias)}>{candidate =>
              <Button variant="secondary" type="button" aria-label={`Review permissions for ${item.displayName}`} disabled={busy() || item.state !== "current"}
                onClick={() => props.onOpenDestination?.(candidate() as RoutingCandidate)}>Review permissions<Icon name="right" /></Button>
            }</Show>
          </div>
        </li>}</For></ul>
      </section>
    </>}</Show>
    <ProfileDisclosure title="Technical details and saved choices">
      <UiKeyValueTable label="Exact routing configuration" compact>
        <tr><th scope="row">Router provider</th><td>{props.profile.routerProviderId}</td></tr>
        <tr><th scope="row">Plugin</th><td>{props.profile.routerPluginId}</td></tr>
        <tr><th scope="row">Release</th><td><code>{props.profile.routerManifestDigest}</code></td></tr>
        <tr><th scope="row">Runtime</th><td><code>{props.profile.routerRuntimeArtifactRevision}</code></td></tr>
        <tr><th scope="row">Settings revision</th><td>{props.profile.routerSettingsRevision ?? "No settings"}</td></tr>
        <tr><th scope="row">Fallback</th><td>{props.profile.fallbackAlias ?? "Leave unresolved"}</td></tr>
        <For each={props.profile.candidates}>{item => <tr><th scope="row">{item.alias}</th><td>{item.description || "No purpose description"}<br /><code>{item.presetId} · {item.presetRevision}</code></td></tr>}</For>
      </UiKeyValueTable>
      <Show when={review()}>{snapshot => <UiKeyValueTable label="Exact permission recipients" compact>
        <For each={snapshot().requirements}>{item => <tr><th scope="row">{item.role === "routing_disclosure" ? "Router" : "Routing model"}</th>
          <td><code>{item.destination}</code><br />Scope: <code>{item.authorityScopeSchemaId} · {item.authorityScopeDigest}</code></td></tr>}</For>
      </UiKeyValueTable>}</Show>
    </ProfileDisclosure>
    <Show when={props.actionHost} fallback={<Actions />}>{host => <Portal mount={host()}><Actions /></Portal>}</Show>
  </section>;
}
