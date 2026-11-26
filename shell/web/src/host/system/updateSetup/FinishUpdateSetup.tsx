import { Accordion, Button, DialogWindow, Icon, Progress } from "@brane-uikit";
import { For, Show, createMemo, type JSX } from "solid-js";
import type { UpdateSetupItem } from "../../../contracts/plugins/updateSetup";
import { UiAlert } from "../../ui/UiPrimitives";
import { canReview, type UpdateSetupController } from "./controller";
import { PermissionReview, PermissionReviewActions } from "./PermissionReview";
import { needsToolSelectionReview } from "./profileRenewal";
import "./update-setup.css";

export function FinishUpdateSetup(props: { controller: UpdateSetupController }) {
  const state = props.controller;
  const permissions = state.permissions;
  let heading: HTMLHeadingElement | undefined;
  const complete = () => state.snapshot()?.complete === true && !state.pendingIndexes().length && !state.indexCheckIncomplete();
  const choosing = () => state.scope() === "choose";
  const permissionItems = createMemo(() => state.permissions.available()
    ? state.needsReview().filter(item => item.state === "permissions" || needsToolSelectionReview(item) ||
      item.ownerKind === "routing_profile" && item.state === "profile_review") : []);
  const steps = createMemo(() => state.needsReview().filter(item => !permissionItems().includes(item)));
  const summary = () => {
    if (choosing()) return "No update selected";
    if (state.busy()) return "Checking setup…";
    if (complete()) return "Setup is ready";
    if (!state.snapshot()) return "Setup could not be checked";
    const count = state.needsReview().length;
    if (count) return `${count} ${count === 1 ? "item needs" : "items need"} review`;
    return state.pendingIndexes().length ? "Search index rebuilds" : "Some checks could not be completed";
  };
  return <DialogWindow open={state.opened() && !state.navigating()}
    title={state.permissions.opened() ? (state.scope() === "update" ? "Review update changes" : "Review setup changes") : state.scope() === "all" ? "Check all setup" : choosing() ? "Review setup" : "Finish update setup"}
    description={state.permissions.opened() ? "Approve the selected changes together. Each profile and service checks its own access as the changes are applied."
      : state.scope() === "all" ? "Check all saved settings and permissions, including items unrelated to a plugin update."
      : state.scope() === "update" && !complete() ? "You can resume this review later from Plugins." : undefined}
    size={state.permissions.opened() ? "large" : "medium"} onClose={state.close} closeLabel="Finish setup later"
    bodyClass={permissions.opened() ? "update-setup__review-body" : undefined}
    dismissOnOutside={false} initialFocus={() => heading}
    footer={<Show when={state.permissions.opened()} fallback={<div class="update-setup__actions">
      <Show when={!choosing() && !complete()}>
        <Button variant={state.snapshot() && !state.needsReview().length ? "primary" : "quiet"}
          disabled={state.busy()} onClick={() => void state.refresh()}>
          {state.unavailable().length && !state.needsReview().length ? "Check again" : "Refresh setup"}
        </Button>
      </Show>
      <div class="update-setup__primary-actions">
        <Button variant={complete() ? "primary" : "secondary"} onClick={state.close}>{complete() ? "Done" : "Later"}</Button>
        <Show when={choosing()}><Button variant="primary" onClick={state.openAll}>Check all setup</Button></Show>
      </div>
    </div>}><PermissionReviewActions controller={state.permissions} onBack={state.backFromPermissions} onClose={state.finishReview} /></Show>}>
    <Show when={permissions.opened() && permissions.phase() === "applying"}>
      <Progress class="br-progress update-setup__review-progress" value={permissions.completedCount()} maxValue={permissions.selected().length}>
        <Progress.Label aria-live="polite">
          <span class="update-setup__progress-item">{permissions.activeLabel()}</span>
          {" · "}{permissions.completedCount()} of {permissions.selected().length} complete{permissions.stopRequested() ? " · Stopping after this item" : ""}
        </Progress.Label>
        <Progress.Track class="br-progress__track"><Progress.Fill class="br-progress__fill" /></Progress.Track>
      </Progress>
    </Show>
    <Show when={state.permissions.opened()} fallback={<div class="update-setup">
      <h3 ref={heading} tabIndex={-1} aria-live="polite">{summary()}</h3>
      <Show when={choosing()}><p>Open a plugin’s update review in Plugins, or check all saved settings and permissions.</p></Show>
      <Show when={state.error()}>{message => <UiAlert severity="warning" role="alert">{message()}</UiAlert>}</Show>
      <Show when={state.snapshot() && !complete()}>
        <Show when={(state.pendingIndexes().length || state.indexCheckIncomplete()) && state.permissions.available() && !permissionItems().length}>
          <Button variant="secondary" onClick={() => void state.permissions.startReview()}>Review search indexes</Button>
        </Show>
        <Show when={state.needsReview().length > 0}>
          <ul class="update-setup__steps" aria-label="Setup steps">
            <For each={steps()}>{(item, index) => <li>
              <ReviewRow item={item} primary={index() === 0} onReview={() => void state.review(item)} />
            </li>}</For>
            <Show when={permissionItems().length > 0}><li class="update-setup__permissions">
              <div class="update-setup__row">
                <div><strong>Profiles and permissions</strong><p>Choose which updates and access requests to approve.</p></div>
                <Button variant={steps().length ? "secondary" : "primary"} onClick={() => void state.permissions.startReview()}>{permissionItems().some(item => item.state === "profile_review") ? "Review changes together" : "Review permissions together"}</Button>
              </div>
              <SetupDisclosure title={`Review individually (${permissionItems().length})`}>
                <ul class="update-setup__steps" aria-label="Individual permission reviews">
                  <For each={permissionItems()}>{item => <li><ReviewRow item={item} onReview={() => void state.review(item)} /></li>}</For>
                </ul>
              </SetupDisclosure>
            </li></Show>
          </ul>
        </Show>
        <Show when={state.unavailable().length > 0}>
          <SetupDisclosure title={`Checks unavailable (${state.unavailable().length})`} expanded={!state.needsReview().length}>
            <p class="update-setup__hint">{state.needsReview().length
              ? "Branespace will check these again when you return from a review."
              : "These checks are still pending. You can check again now or come back later."}</p>
            <ul class="update-setup__steps" aria-label="Unavailable checks list">
              <For each={state.unavailable()}>{item => <li class="update-setup__row">
                <div><strong>{item.displayName}</strong><p>{ownerLabel(item)}{item.reasonCodes.includes("settings_review_required") && " · Waiting for module settings"}</p></div>
                <Show when={canReview(item) && !item.reasonCodes.includes("settings_review_required")}><Button variant="secondary" onClick={() => void state.review(item)}>Open details</Button></Show>
              </li>}</For>
            </ul>
          </SetupDisclosure>
        </Show>
      </Show>
    </div>}><PermissionReview controller={state.permissions} onOpen={entry => void state.reviewPermissionAttention(entry)} /></Show>
  </DialogWindow>;
}

function SetupDisclosure(props: { title: string; expanded?: boolean; children: JSX.Element }) {
  return <Accordion class="br-accordion" collapsible defaultValue={props.expanded ? ["details"] : []}>
    <Accordion.Item value="details" class="br-accordion__item">
      <Accordion.Header class="br-accordion__heading"><Accordion.Trigger class="br-accordion__trigger">
        {props.title}<Icon name="plus" />
      </Accordion.Trigger></Accordion.Header>
      <Accordion.Content class="br-accordion__content"><div class="update-setup__group">{props.children}</div></Accordion.Content>
    </Accordion.Item>
  </Accordion>;
}

function ReviewRow(props: { item: UpdateSetupItem; primary?: boolean; onReview: () => void }) {
  const action = () => {
    switch (props.item.state) {
      case "connection_review": return "Review connection";
      case "settings_review": return "Review module settings";
      case "profile_review": return needsToolSelectionReview(props.item)
        ? "Review tools" : "Review saved profile";
      default: return "Review permissions";
    }
  };
  return <div class="update-setup__row">
    <div><strong>{props.item.displayName}</strong><p>{instruction(props.item)}</p></div>
    <Button variant={props.primary ? "primary" : "secondary"} onClick={props.onReview}>{action()}</Button>
  </div>;
}

function ownerLabel(item: UpdateSetupItem): string {
  return ({ plugin_settings: "Module settings", connection: "Connection", basic_profile: "Basic profile", agent_profile: "Agent profile",
    routing_profile: "Routing profile", semantic_indexing: "Semantic indexing", conversation_relevance: "Conversation relevance" })[item.ownerKind];
}

function instruction(item: UpdateSetupItem): string {
  if (item.state === "connection_review" && item.reasonCodes.includes("indexing_connection_definition_changed"))
    return "The plugin changed this connection’s settings. Review them so Branespace can check semantic indexing.";
  if (item.state === "connection_review") return item.reasonCodes.includes("connection_definition_changed")
    ? "The plugin changed its connection settings. Review your saved choices."
    : "Check the settings and credentials this connection needs.";
  if (item.state === "settings_review") return "Check the settings this module will use.";
  if (item.state === "profile_review" && needsToolSelectionReview(item))
    return "Review the selected tools, save the profile, then check its permissions before sending another prompt.";
  if (item.state === "profile_review") return item.ownerKind === "routing_profile"
    ? "Check which profiles this router can send tasks to."
    : "Check the providers and tools this profile will use.";
  if (item.ownerKind === "basic_profile") return "Review text access. You can review file access separately in the profile.";
  return `Choose what this ${ownerLabel(item).toLowerCase()} can access.`;
}
