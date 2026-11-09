import { Badge, Button, Checkbox, Icon } from "@brane-uikit";
import { For, Show, onMount } from "solid-js";
import type { UpdatePermissionEntry, UpdatePermissionRequirement } from "../../../contracts/plugins/updateSetup";
import { UiAlert, UiTooltip } from "../../ui/UiPrimitives";
import type { PermissionResult, UpdatePermissionsController } from "./permissionsController";

export function PermissionReview(props: { controller: UpdatePermissionsController; onOpen(entry: UpdatePermissionEntry): void }) {
  const state = props.controller;
  let heading: HTMLHeadingElement | undefined;
  onMount(() => heading?.focus());
  return <div class="update-setup update-setup--permissions">
    <h3 ref={heading} tabIndex={-1} class="br-sr-only">Review permissions together</h3>
    <Show when={state.phase() === "reviewing"}><p role="status">Reading the exact access requested by each profile and service…</p></Show>
    <Show when={state.message()}>{message => <UiAlert severity={state.phase() === "complete" ? "success" : "warning"} role="status">{message()}</UiAlert>}</Show>
    <Show when={state.review()}>
      <div class="update-setup__permission-summary">
        <p class="update-setup__hint">{state.selected().length} of {state.eligible().length} selected · {state.readyCount()} already current.</p>
        <Show when={state.phase() === "review"}><UiTooltip label="If this review expires or the requested access changes, review again.">{id =>
          <span class="update-setup__hint" tabIndex={0} aria-describedby={id}>Review window: up to {reviewLifetime(state.review()!.expiresInSeconds)}</span>
        }</UiTooltip></Show>
      </div>
      <p class="update-setup__hint">File access not listed here requires a separate review in the profile’s details. Settings, tool lists and service sign-in are reviewed separately.</p>
      <Show when={state.phase() === "applying"}><p role="status">Allowing access · {state.completedCount()} of {state.selected().length} completed.{state.stopRequested() ? " Stopping after the current request…" : ""}</p></Show>
      <Show when={state.eligible().length > 0} fallback={<p>No additional access is available to approve in this review.</p>}>
        <div class="update-setup__permission-scroll">
          <table class="update-setup__permission-table" aria-label="Reviewed permissions" role="table">
            <thead role="rowgroup"><tr role="row">
              <th scope="col" role="columnheader">Requested access</th>
              <th scope="col" role="columnheader">Recipient</th>
              <th scope="col" role="columnheader">Risk</th>
              <th scope="col" role="columnheader">Permission</th>
              <th scope="col" role="columnheader"><span class="br-sr-only">Details</span></th>
            </tr></thead>
            <For each={state.eligible()}>{entry => <tbody role="rowgroup" aria-label={`${entry.displayName} · ${ownerLabel(entry)}`}>
              <tr class="update-setup__permission-owner" role="row"><th scope="rowgroup" colSpan={5} role="rowheader">
                <div class="update-setup__permission-heading">
                  <Checkbox class="br-checkbox" checked={state.selected().includes(entry.ownerKey)} disabled={state.phase() !== "review"} onChange={checked => state.select(entry, checked === true)}>
                    <Checkbox.Input /><Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
                    <Checkbox.Label class="update-setup__permission-owner-label"><strong>{entry.displayName}</strong><span class="update-setup__state">{ownerLabel(entry)}</span></Checkbox.Label>
                  </Checkbox>
                  <Show when={state.results()[entry.ownerKey]}>{result => <span role="status" class="update-setup__state">{resultLabel(result())}</span>}</Show>
                </div>
                <Show when={entry.requirements.some(row => row.grantStatus === "revoked")}><p class="update-setup__permission-revoked">Includes access you previously revoked. This item is not selected automatically.</p></Show>
              </th></tr>
              <For each={entry.requirements}>{requirement => <PermissionRow requirement={requirement} />}</For>
            </tbody>}</For>
          </table>
        </div>
      </Show>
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

function PermissionRow(props: { requirement: UpdatePermissionRequirement }) {
  const row = () => props.requirement;
  const details = () => [
    `Requested by ${row().callerPluginId}`,
    `Capability: ${row().capabilityName}`,
    row().effectClass ? `Effect: ${row().effectClass!.replaceAll("_", " ")}` : undefined,
  ].filter(Boolean).join("\n");
  return <tr class="update-setup__permission-row" role="row">
    <th scope="row" class="update-setup__permission-access" role="rowheader">
      <strong>{row().label}</strong>
      <For each={row().disclosures}>{disclosure => <p class="update-setup__permission-disclosure">{disclosure}</p>}</For>
    </th>
    <td class="update-setup__permission-destination" data-label="Recipient" role="cell">
      <UiTooltip label={row().recipient}>{id => <span class="update-setup__permission-recipient" tabIndex={0} aria-describedby={id}><bdi>{row().recipient}</bdi></span>}</UiTooltip>
      <Show when={row().dataEgressClass}><span class="update-setup__state">{row().dataEgressClass!.replaceAll("_", " ")}</span></Show>
    </td>
    <td class="update-setup__permission-risk" data-label="Risk" role="cell">
      <Badge class="br-badge" data-tone={row().riskClass === "critical" ? "danger" : row().riskClass === "high" ? "warning" : undefined}>{row().riskClass} risk</Badge>
    </td>
    <td class="update-setup__permission-status" data-label="Permission" data-status={row().grantStatus} role="cell">
      {row().grantStatus === "active" ? "Already allowed" : row().grantStatus === "revoked" ? "Previously revoked" : "Needs approval"}
    </td>
    <td class="update-setup__permission-info" role="cell">
      <UiTooltip label={details()}>{id => <Button variant="quiet" size="small" class="br-icon-button" aria-label={`Permission details: ${row().label}`} aria-describedby={id}>
        <Icon name="info" />
      </Button>}</UiTooltip>
    </td>
  </tr>;
}

function ownerLabel(entry: UpdatePermissionEntry): string {
  return ({ plugin_settings: "Module settings", connection: "Connection", basic_profile: "Basic profile", agent_profile: "Agent profile",
    routing_profile: "Routing profile", semantic_indexing: "Semantic indexing", conversation_relevance: "Related items" })[entry.ownerKind];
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
