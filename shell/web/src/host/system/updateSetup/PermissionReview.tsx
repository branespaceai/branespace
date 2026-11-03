import { Accordion, Badge, Button, Checkbox, Icon } from "@brane-uikit";
import { For, Show, onMount } from "solid-js";
import type { UpdatePermissionEntry } from "../../../contracts/plugins/updateSetup";
import { UiAlert } from "../../ui/UiPrimitives";
import type { PermissionResult, UpdatePermissionsController } from "./permissionsController";

export function PermissionReview(props: { controller: UpdatePermissionsController; onOpen(entry: UpdatePermissionEntry): void }) {
  const state = props.controller;
  let heading: HTMLHeadingElement | undefined;
  onMount(() => heading?.focus());
  return <div class="update-setup">
    <h3 ref={heading} tabIndex={-1}>Review permissions together</h3>
    <p>Select the profiles and services whose access you want to allow. Existing permissions are kept. Settings, tool lists and service sign-in are reviewed separately.</p>
    <Show when={state.phase() === "reviewing"}><p role="status">Reading the exact access requested by each profile and service…</p></Show>
    <Show when={state.message()}>{message => <UiAlert severity={state.phase() === "complete" ? "success" : "warning"} role="status">{message()}</UiAlert>}</Show>
    <Show when={state.review()}>
      <p class="update-setup__hint">{state.readyCount()} already current. File access not listed here requires a separate review in the profile’s details.</p>
      <Show when={state.phase() === "review"}><p class="update-setup__hint">Review window: up to {reviewLifetime(state.review()!.expiresInSeconds)}. If this review expires or the requested access changes, review again.</p></Show>
      <Show when={state.phase() === "applying"}><p role="status">Allowing access · {state.completedCount()} of {state.selected().length} completed.{state.stopRequested() ? " Stopping after the current request…" : ""}</p></Show>
      <section class="update-setup__group" aria-label="Reviewed permissions">
        <For each={state.eligible()}>{entry => <section class="update-setup__permission-owner" aria-label={entry.displayName}>
          <div class="update-setup__permission-heading">
            <Checkbox class="br-checkbox" checked={state.selected().includes(entry.ownerKey)} disabled={state.phase() !== "review"} onChange={checked => state.select(entry, checked === true)}>
              <Checkbox.Input /><Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
              <Checkbox.Label><strong>{entry.displayName}</strong></Checkbox.Label>
            </Checkbox>
            <Show when={state.results()[entry.ownerKey]}>{result => <span role="status" class="update-setup__state">{resultLabel(result())}</span>}</Show>
          </div>
          <Show when={entry.requirements.some(row => row.grantStatus === "revoked")}><p class="update-setup__hint">Includes access you previously revoked. This item is not selected automatically.</p></Show>
          <div class="update-setup__permission-scroll"><table class="update-setup__permission-table">
            <thead><tr><th scope="col">Requested access</th><th scope="col">Recipient</th><th scope="col">Permission</th></tr></thead>
            <tbody><For each={entry.requirements}>{requirement => <tr>
              <td><div class="update-setup__permission-heading"><strong>{requirement.label}</strong>
                <Badge class="br-badge" data-tone={requirement.riskClass === "critical" ? "danger" : requirement.riskClass === "high" ? "warning" : undefined}>{requirement.riskClass} risk</Badge></div>
                <Show when={requirement.effectClass}><p class="update-setup__state">{requirement.effectClass!.replaceAll("_", " ")}</p></Show>
                <For each={requirement.disclosures}>{disclosure => <p class="update-setup__permission-disclosure">{disclosure}</p>}</For>
              </td><td>{requirement.recipient}<Show when={requirement.dataEgressClass}><span class="update-setup__state">{requirement.dataEgressClass!.replaceAll("_", " ")}</span></Show></td>
              <td>{requirement.grantStatus === "active" ? "Already allowed" : requirement.grantStatus === "revoked" ? "Previously revoked" : "Needs approval"}</td>
            </tr>}</For></tbody>
          </table></div>
          <Accordion class="br-accordion" collapsible>
            <Accordion.Item class="br-accordion__item" value="details"><Accordion.Header class="br-accordion__heading">
              <Accordion.Trigger class="br-accordion__trigger">Permission details<Icon name="plus" /></Accordion.Trigger>
            </Accordion.Header><Accordion.Content class="br-accordion__content">
              <ul class="update-setup__permission-details"><For each={entry.requirements}>{requirement => <li>
                <strong>{requirement.label}</strong><span class="update-setup__state">Requested by {requirement.callerPluginId} · {requirement.capabilityName}</span>
              </li>}</For></ul>
            </Accordion.Content></Accordion.Item>
          </Accordion>
        </section>}</For>
        <Show when={state.eligible().length === 0}><p>No additional access is available to approve in this review.</p></Show>
      </section>
      <Show when={state.attention().length > 0}><section class="update-setup__group update-setup__unavailable" aria-label="Setup needs attention">
        <h4>Setup needs attention</h4><p class="update-setup__hint">Complete these steps in their existing setup screens. Allowing permissions above does not repair a service sign-in or change saved settings.</p>
        <For each={state.attention()}>{entry => <div class="update-setup__permission-heading">
          <div><strong>{entry.displayName}</strong><p class="update-setup__hint">{attentionLabel(entry)}</p></div>
          <Button variant="secondary" disabled={state.busy()} onClick={() => props.onOpen(entry)}>Open setup</Button>
        </div>}</For>
      </section></Show>
    </Show>
  </div>;
}
export function PermissionReviewActions(props: { controller: UpdatePermissionsController; onBack(): void }) {
  const state = props.controller;
  return <div class="update-setup__actions">
    <Show when={state.phase() === "applying"} fallback={<Button variant="secondary" onClick={props.onBack}>Check current setup</Button>}>
      <Button variant="secondary" disabled={state.stopRequested()} onClick={state.cancelRemaining}>Stop after current request</Button>
    </Show>
    <Show when={state.phase() === "review"}><Button variant="primary" disabled={!state.canAllow()} onClick={() => void state.allow()}>Allow reviewed permissions</Button></Show>
    <Show when={state.phase() === "stopped"}><Button variant="primary" disabled={!state.available()} onClick={() => void state.startReview()}>Review again</Button></Show>
  </div>;
}
function resultLabel(value: PermissionResult) {
  return ({ pending: "Not started", applying: "Allowing…", authorized: "Allowed", already_active: "Already allowed", rejected: "Review changed", unknown: "Result unconfirmed" })[value];
}
function reviewLifetime(seconds: number): string {
  const minutes = seconds / 60;
  return Number.isInteger(minutes) ? `${minutes} ${minutes === 1 ? "minute" : "minutes"}` : `${seconds} seconds`;
}
function attentionLabel(entry: UpdatePermissionEntry): string {
  if (entry.ownerKind === "plugin_settings") return "Review saved module settings.";
  if (entry.ownerKind === "connection") return "Review the connection’s settings, sign-in and tool list.";
  if (entry.reasonCode?.includes("control")) return "Review saved Run controls, then check this profile again.";
  if (entry.reasonCode?.includes("tool") || entry.reasonCode?.includes("connection")) return "Review this profile’s connections and current tool lists.";
  if (entry.ownerKind.endsWith("profile")) return "Review this profile’s saved choices and current access.";
  return "Check this service’s current settings and access.";
}
