import { Button, DialogWindow } from "@brane-uikit";
import { For, Show } from "solid-js";
import type { UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { UiAlert } from "../../ui/UiPrimitives";
import { canReview, type UpdateSetupController } from "./controller";
import { PermissionReview, PermissionReviewActions } from "./PermissionReview";
import "./update-setup.css";

export function FinishUpdateSetup(props: { controller: UpdateSetupController }) {
  const state = props.controller;
  let heading: HTMLHeadingElement | undefined;
  const complete = () => state.snapshot()?.complete === true;
  const choosing = () => state.scope() === "choose";
  const title = () => state.permissions.opened() ? "Review permissions" : state.scope() === "all" ? "Check all setup" : choosing() ? "Review setup" : "Finish update setup";
  const summary = () => state.busy() ? "Checking current setup…" : choosing() ? "No update selected"
    : complete() ? "Setup is ready" : state.needsReview().length ? "Changes to review" : "Some checks could not be completed";
  return <DialogWindow open={state.opened() && !state.navigating()} title={title()}
    description={state.permissions.opened() ? "Choose the profiles and services whose access you want to allow. Existing permissions are kept."
      : state.scope() === "all" ? "Check all saved settings and permissions, including items unrelated to a plugin update."
      : "Review what changed, then continue with your profiles."}
    size="large" onClose={state.close} closeLabel="Finish setup later" dismissOnOutside={false}
    initialFocus={() => heading}
    footer={<Show when={state.permissions.opened()} fallback={<div class="update-setup__actions">
      <Show when={!choosing()}><Button variant="quiet" disabled={state.busy()} onClick={() => void state.refresh()}>Refresh setup</Button></Show>
      <div class="update-setup__primary-actions">
        <Button variant={complete() ? "primary" : "secondary"} onClick={state.close}>{complete() ? "Done" : "Later"}</Button>
        <Show when={choosing()}><Button variant="primary" onClick={state.openAll}>Check all setup</Button></Show>
        <Show when={!state.busy() && state.permissions.available() && state.needsReview().some(item => item.state === "permissions")}>
          <Button variant="primary" onClick={() => void state.permissions.startReview()}>Review permissions together</Button>
        </Show>
        <Show when={!state.busy() ? state.selected() : undefined}>{item =>
          <Button variant={state.permissions.available() && state.needsReview().some(row => row.state === "permissions") ? "secondary" : "primary"} onClick={() => canReview(item()) ? void state.review() : void state.refresh()}>
            {actionLabel(item())}
          </Button>
        }</Show>
      </div>
    </div>}><PermissionReviewActions controller={state.permissions} onBack={state.backFromPermissions} /></Show>}>
    <Show when={state.permissions.opened()} fallback={<div class="update-setup">
      <h3 ref={heading} tabIndex={-1}>{summary()}</h3>
      <Show when={choosing()}><p>To review an earlier update, open Plugins and choose Review update setup for that plugin. Or choose Check all setup to inspect all saved settings and permissions.</p></Show>
      <Show when={state.scope() === "update"}><p class="update-setup__hint">Only the selected plugin updates and the profiles and services that depend on them are checked.</p></Show>
      <Show when={state.busy()}><p role="status">Checking saved settings and permissions with their owners.</p></Show>
      <Show when={state.error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
      <Show when={state.snapshot()}>{snapshot => <>
        <Show when={complete()} fallback={<>
          <p>{state.needsReview().length} {state.needsReview().length === 1 ? "item needs" : "items need"} review. {snapshot().items.filter(item => item.state === "ready").length} already current.</p>
          <Show when={state.needsReview().length > 0}><section class="update-setup__group" aria-label="Required reviews">
            <p class="update-setup__hint">Each step opens its existing review. When you close it, you’ll return here and its status will be checked again.</p>
            <ol class="update-setup__steps" aria-label="Setup steps">
              <For each={state.needsReview()}>{(item, index) => <li>
                <SetupRow item={item} number={index() + 1} selected={state.selected() === item} onSelect={() => state.select(item)} />
              </li>}</For>
            </ol>
          </section></Show>
          <Show when={state.unavailable().length > 0}><section class="update-setup__group update-setup__unavailable" aria-label="Unavailable checks">
            <h4>Checks unavailable ({state.unavailable().length})</h4>
            <p class="update-setup__hint">These checks could not be completed. This does not mean additional permission is needed.
              {state.needsReview().length > 0 ? " Completing the reviews above may make these checks available." : " You can check again or open the available details."}</p>
            <ul class="update-setup__steps" aria-label="Unavailable checks list">
              <For each={state.unavailable()}>{item => <li>
                <SetupRow item={item} selected={state.selected() === item} onSelect={() => state.select(item)} />
              </li>}</For>
            </ul>
          </section></Show>
          <Show when={state.selected()}>{item => <section class="update-setup__detail" aria-label="Selected setup step">
            <h4>{item().displayName}</h4><p>{instruction(item())}</p>
          </section>}</Show>
        </>}><UiAlert severity="success" role="status">The checked settings and permissions are current. You can continue your work.</UiAlert></Show>
      </>}</Show>
      <Show when={!complete() && !choosing()}><p class="update-setup__hint">{state.scope() === "update"
        ? "You can return through Plugins → Resume update setup."
        : "You can run Check all setup again from Plugins."} Permission changes still require your approval.</p></Show>
    </div>}><PermissionReview controller={state.permissions} onOpen={entry => void state.reviewPermissionAttention(entry)} /></Show>
  </DialogWindow>;
}

function SetupRow(props: { item: UpdateSetupItem; number?: number; selected: boolean; onSelect: () => void }) {
  return <Button variant="quiet" class="update-setup__step" aria-current={props.selected ? "step" : undefined} onClick={props.onSelect}>
    <Show when={props.number !== undefined}><span class="update-setup__number" aria-hidden="true">{props.number}</span></Show>
    <span><strong>{props.item.displayName}</strong><span class="update-setup__state">{ownerLabel(props.item)} · {statusLabel(props.item)}</span></span>
  </Button>;
}

function actionLabel(item: UpdateSetupItem): string {
  if (item.state === "unavailable") return canReview(item) ? "Open details" : "Check again";
  if (item.state === "settings_review") return "Review module settings";
  if (item.state === "connection_review") return "Review connection";
  if (item.state === "profile_review") return "Review saved profile";
  return "Review permissions";
}
function ownerLabel(item: UpdateSetupItem): string {
  return ({ plugin_settings: "Module settings", connection: "Connection", basic_profile: "Basic profile", agent_profile: "Agent profile",
    routing_profile: "Routing profile", semantic_indexing: "Semantic indexing", conversation_relevance: "Conversation relevance" })[item.ownerKind];
}
function statusLabel(item: UpdateSetupItem): string {
  if (item.state === "unavailable") return "Could not check";
  if (item.state === "settings_review") return "Settings need review";
  if (item.state === "connection_review") return "Settings need review";
  if (item.state === "profile_review") return "Saved choices need review";
  if (item.ownerKind === "basic_profile") return "Text access needs review";
  return "Access needs review";
}
function instruction(item: UpdateSetupItem): string {
  if (item.state === "unavailable") return canReview(item)
    ? "Open the existing review to check this owner’s current setup. Its permissions have not been confirmed here."
    : "This check is unavailable. Check again before making changes; this does not mean permission was denied.";
  if (item.state === "settings_review") return "Review this module’s saved settings against the updated version, then save your choices.";
  if (item.state === "connection_review") return "Review and save this connection’s settings for the updated plugin. Existing saved credential references are retained. Then continue with profile permissions.";
  if (item.state === "profile_review") return item.ownerKind === "routing_profile"
    ? "Review the router’s saved destinations after their profiles are updated. Confirm your choices and save the routing profile."
    : "Review this profile’s saved providers and tools, then save the profile with your current choices.";
  if (item.ownerKind === "basic_profile") return "Review model and conversation access for text conversations. Access with selected files is reviewed separately in the profile’s details.";
  return "Review the requested access and allow only what you want this profile or module to use.";
}
