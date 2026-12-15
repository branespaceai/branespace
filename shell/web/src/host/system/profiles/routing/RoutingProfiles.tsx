import { Button } from "@brane-uikit";
import { For, Show, createEffect, createMemo, createSignal, onCleanup } from "solid-js";
import { withDeadline } from "../../../../composition/lifecycle";
import type { RoutingCandidate, RoutingProfile, RoutingProfileOperations } from "../../../../contracts/routing/routingProfiles";
import type { RoutingProfileNavigationRequest } from "../../../../contracts/routing/profileNavigation";
import { ProfileDialog, ProfileError, providerDisplayName } from "../catalog/SystemProfilePresentation";
import { ProfileIconAction } from "../configuration/ProfileControls";
import type { ProfileRunType } from "../configuration/ProfileWizard";
import { RoutingProfileEditor } from "./RoutingProfileEditor";
import { RoutingProfileReview } from "./RoutingProfileReview";
import { createRoutingAvailability, RoutingProfileStatus } from "./RoutingProfileStatus";
import { createRoutingProfilesController } from "./routingProfilesController";
import type { ProfileAccessReview } from "../../../permissions/profileAccessReview";

type ReviewStep = "basics" | "destinations";
type Recovery = { profile: RoutingProfile; mode: "review" | ReviewStep };

/** Presentation of router configuration; execution and destination authority remain separate. */
export function createRoutingProfiles(props: {
  readonly operations?: RoutingProfileOperations;
  readonly profileReasoning?: import("../../../../contracts/onboarding/onboarding").ProfileReasoningOperations;
  readonly query?: string;
  readonly request?: RoutingProfileNavigationRequest;
  readonly requestMode?: "edit" | "permissions";
  readonly onNavigationClose?: () => void;
  readonly onChanged?: () => void;
  readonly onOpenDestination: (candidate: RoutingCandidate, onAccessReview: (review: ProfileAccessReview) => void, initialStep?: "tools") => void;
  readonly onOpenModuleSettings?: (pluginId: string) => void;
  readonly onSelectFamily: (family: Exclude<ProfileRunType, "routing">, name: string) => void;
}) {
  const controller = createRoutingProfilesController({ get operations() { return props.operations; }, onChanged: props.onChanged });
  const [editor, setEditor] = createSignal<{ profile?: RoutingProfile; name?: string; reviewStep?: ReviewStep }>();
  const [details, setDetails] = createSignal<RoutingProfile>();
  const [deleting, setDeleting] = createSignal<RoutingProfile>();
  const [busy, setBusy] = createSignal(false);
  const [navigationError, setNavigationError] = createSignal<string>();
  const [loadingDetails, setLoadingDetails] = createSignal(false);
  const [recovery, setRecovery] = createSignal<Recovery>();
  const [actionHost, setActionHost] = createSignal<HTMLElement>();
  const [destinationReviews, setDestinationReviews] = createSignal<Readonly<Record<string, ProfileAccessReview>>>({});
  const [destinationRefresh, setDestinationRefresh] = createSignal(0);
  createEffect(() => { details(); setDestinationReviews({}); });
  let origin: HTMLElement | undefined;
  let active: AbortController | undefined;
  let generation = 0;
  const profiles = createMemo(() => controller.presets().filter(item => `${item.displayName} Router ${item.routerProviderId}`.toLowerCase().includes((props.query ?? "").trim().toLowerCase())));
  function remember(event?: MouseEvent) {
    const target = event?.currentTarget instanceof HTMLElement ? event.currentTarget : document.activeElement instanceof HTMLElement ? document.activeElement : undefined;
    origin = target?.closest(".profile-inventory__status-action")
      ? target.closest("tr")?.querySelector<HTMLButtonElement>(".profile-inventory__row-actions button") ?? target : target;
  }
  function close() { setEditor(undefined); setDetails(undefined); setDeleting(undefined); setNavigationError(undefined); setRecovery(undefined); const target = origin; origin = undefined; queueMicrotask(() => target?.focus()); }
  createEffect(() => {
    const request = props.request;
    const mode = props.requestMode;
    const operations = props.operations;
    const current = ++generation;
    active?.abort(); close(); setLoadingDetails(false);
    if (!request) return;
    if (!operations) { setNavigationError("Reconnect to review routing access."); return; }
    const pending = active = new AbortController();
    setLoadingDetails(true);
    void withDeadline(operations.inspectProfile({ profileId: request.target.profileId, signal: pending.signal }), 8_000, "Routing profile details").then(profile => {
      if (current !== generation || pending.signal.aborted) return;
      if (profile.profileId !== request.target.profileId || profile.revision !== request.target.expectedRevision || profile.status !== "active") { setNavigationError("This routing profile changed. Refresh profiles and select its saved revision again."); return; }
      if (mode === "edit") setEditor({ profile }); else setDetails(profile);
    }).catch(() => { pending.abort(); if (current === generation) setNavigationError("The routing profile could not be read. Refresh profiles to try again."); }).finally(() => { if (current === generation) setLoadingDetails(false); });
  });
  onCleanup(() => { generation += 1; active?.abort(); });
  function closeDetails() { generation += 1; active?.abort(); setLoadingDetails(false); close(); if (props.request) props.onNavigationClose?.(); }
  async function recoverReview(target: Recovery) {
    const operations = props.operations;
    if (!operations || busy() || loadingDetails()) return;
    const current = ++generation;
    active?.abort();
    const pending = active = new AbortController();
    const { profileId, revision } = target.profile;
    setRecovery(target); setDetails(undefined); setNavigationError(undefined); setLoadingDetails(true);
    try {
      const profile = await withDeadline(operations.inspectProfile({ profileId, signal: pending.signal }), 8_000, "Current routing profile");
      if (current !== generation || pending.signal.aborted) return;
      if (profile.profileId !== profileId || profile.status !== "active") throw new Error("Routing profile is unavailable.");
      setRecovery(undefined);
      if (target.mode === "review") setDetails(profile);
      else setEditor({ profile, reviewStep: profile.revision === revision ? target.mode : "basics" });
    } catch {
      pending.abort();
      if (current === generation) setNavigationError("The saved routing profile could not be loaded. Try loading it again before making changes.");
    } finally { if (current === generation) setLoadingDetails(false); }
  }
  function cancelEditor() {
    const current = editor();
    if (current?.reviewStep && current.profile) { setEditor(undefined); setDetails(current.profile); }
    else closeDetails();
  }
  function savedEditor(profile: RoutingProfile) {
    controller.saved(profile);
    setEditor(undefined); setDetails(profile);
  }
  function openDestination(candidate: RoutingCandidate, initialStep?: "tools") {
    const profile = details();
    props.onOpenDestination(candidate, review => {
      if (details() !== profile || review.presetId !== candidate.presetId || review.presetRevision !== candidate.presetRevision) return;
      setDestinationReviews(previous => ({ ...previous, [candidate.alias]: review }));
    }, initialStep);
  }
  return {
    controller,
    count: () => profiles().length,
    total: () => controller.presets().length,
    destinationReturned(profileChanged = false) { if (profileChanged && details()) setDestinationRefresh(value => value + 1); },
    create(name = "") { remember(); if (!props.operations) { setNavigationError("Routing profiles are unavailable. Reconnect before creating a router."); return; } setEditor({ name }); },
    rows: () => {
      const availability = createRoutingAvailability(controller, () => props.operations, () => !!details());
      return <For each={profiles()}>{profile => {
        const review = (event: MouseEvent) => { remember(event); setDetails(profile); };
        const edit = (event: MouseEvent) => { remember(event); setEditor({ profile }); };
        return <tr data-profile-id={profile.profileId}>
          <th scope="row"><strong class="profile-inventory__name">{profile.displayName}</strong><span class="profile-inventory__secondary">Router</span></th>
          <td>{providerDisplayName(profile.routerProviderId, profile.routerPluginId)}<span class="profile-inventory__secondary">{profile.candidates.length} destinations</span></td>
          <RoutingProfileStatus state={availability(profile)} name={profile.displayName} busy={controller.busy()}
            onCheck={review} onEdit={edit} onRetry={() => void controller.refresh()} />
          <td><span class="system-muted">—</span></td>
          <td><div class="profile-inventory__row-actions">
            <ProfileIconAction icon="eye" label={`View details for ${profile.displayName}`} onClick={review} />
            <ProfileIconAction icon="edit" primary label={`Edit ${profile.displayName}`} disabled={controller.busy()} onClick={edit} />
            <ProfileIconAction icon="trash" danger label={`Delete ${profile.displayName}`} disabled={controller.busy()} onClick={event => { remember(event); setDeleting(profile); }} />
          </div></td>
        </tr>;
      }}</For>;
    },
    dialogs: () => <>
      <Show when={controller.error()}>{message => <ProfileError message={message()} />}</Show>
      <Show when={controller.nextAfter()}><Button variant="quiet" disabled={controller.loading()} onClick={() => void controller.refresh(true)}>Load more Router profiles</Button></Show>
      <Show when={editor() && props.operations}>{_operations => <ProfileDialog title={editor()?.profile ? "Edit routing profile" : "Create routing profile"} description="Choose a router and exact saved destination profiles." closeLabel="Cancel profile changes" wizard locked={busy()} onClose={cancelEditor}>
        <RoutingProfileEditor operations={props.operations!} profile={editor()?.profile} name={editor()?.name} initialStep={editor()?.reviewStep} onBusyChange={setBusy}
          onSaved={savedEditor} onCancel={cancelEditor} onInspectSaved={() => { controller.inspectUncertainSave(); closeDetails(); }}
          onOpenModuleSettings={props.onOpenModuleSettings}
          onSelectFamily={editor()?.profile ? undefined : (family, name) => { if (family !== "routing") { close(); props.onSelectFamily(family, name); } }} />
      </ProfileDialog>}</Show>
      <Show when={details() || navigationError() || loadingDetails()}><ProfileDialog title={details()?.displayName ?? "Routing profile"} description="Review routing access and the required destination profile permissions." size="large" closeLabel="Close routing profile details" locked={busy()} onClose={closeDetails}
        footer={<div class="profile-access-footer" ref={setActionHost}><Show when={!details() || !props.operations}><Button variant="quiet" disabled={busy()} onClick={closeDetails}>Close</Button>
          <Show when={recovery()}>{target => <Button variant="primary" disabled={loadingDetails()} onClick={() => void recoverReview(target())}>{loadingDetails() ? "Loading saved profile…" : "Reload saved profile"}</Button>}</Show>
        </Show></div>}>
        <Show when={navigationError()}>{message => <ProfileError message={message()} />}</Show>
        <Show when={loadingDetails()}><p role="status">Reading routing profile…</p></Show>
        <Show when={props.operations && details()} keyed>{profile => <RoutingProfileReview profileReasoning={props.profileReasoning} profile={profile} operations={props.operations!} onBusyChange={setBusy} onChanged={props.onChanged} actionHost={actionHost()} onReturn={closeDetails}
          onEdit={mode => void recoverReview({ profile, mode })} onReload={() => void recoverReview({ profile, mode: "review" })}
          destinationReviews={destinationReviews()} refreshRevision={destinationRefresh()} onOpenDestination={openDestination} />}</Show>
      </ProfileDialog></Show>
      <Show when={deleting()}>{profile => <ProfileDialog danger title={`Delete ${profile().displayName}?`} description="This removes the router from active selection. Conversation history is preserved." closeLabel="Cancel profile deletion" locked={controller.busy()} onClose={close} alertMessage={controller.error()}>
        <div class="profile-subdialog__actions"><Button variant="quiet" disabled={controller.busy()} onClick={close}>Cancel</Button><Button variant="quiet" class="profile-danger-action" disabled={controller.busy()} onClick={() => void controller.remove(profile()).then(removed => { if (removed) close(); })}>Delete profile</Button></div>
      </ProfileDialog>}</Show>
    </>,
  };
}
