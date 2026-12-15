import { Accordion, Badge, Button, Checkbox, Icon } from "@brane-uikit";
import { For, Show, onMount } from "solid-js";
import type { UpdatePermissionEntry, UpdatePermissionRequirement } from "../../../contracts/plugins/updateSetup";
import { UiAlert, UiAsyncButton, UiTooltip } from "../../ui/UiPrimitives";
import type { PermissionResult, UpdatePermissionsController } from "./permissionsController";
import { needsToolSelectionReview, renewsProfileAccess, unconfirmedGatewayAccess, type ProfileRenewal } from "./profileRenewal";
import type { ConnectionRenewal } from "./connectionRenewal";
import { schemaFields } from "../../ui/SchemaFields";
import { functionToolInputLabel } from "../profiles/configuration/functionToolInputSupport";
import { nativeCheckDisclosure } from "../profiles/nativeTools/nativeToolSelections";
import { IndexRebuildReview } from "./IndexRebuildReview";

export function PermissionReview(props: { controller: UpdatePermissionsController }) {
  const state = props.controller;
  let heading: HTMLHeadingElement | undefined;
  onMount(() => heading?.focus());
  return <div class="update-setup update-setup--permissions">
    <h3 ref={heading} tabIndex={-1} class="br-sr-only">Affected profiles and services</h3>
    <Show when={state.phase() === "reviewing"}><p role="status">Checking saved profiles, connections and permissions…</p></Show>
    <Show when={state.message()}>{message => <UiAlert severity={state.phase() === "stopped" || state.phase() === "review" && !!state.eligibleCount() ? "warning" : "success"} role="status">{message()}</UiAlert>}</Show>
    <Show when={state.review()}>
      <div class="update-setup__permission-summary">
        <p class="update-setup__hint">
          <Show when={state.eligibleCount()}>{state.selected().length} of {state.eligibleCount()} selected · </Show>
          {state.readyCount()} already current
          <Show when={state.attention().length}> · <strong class="update-setup__attention">{state.attention().length === 1 ? "1 needs" : state.attention().length + " need"} attention</strong></Show>
        </p>
        <Show when={state.phase() === "review"}><UiTooltip label="If this review expires or the requested access changes, review again.">{id =>
          <span class="update-setup__hint" tabIndex={0} aria-describedby={id}>Review window: up to {reviewLifetime(state.review()!.expiresInSeconds)}</span>
        }</UiTooltip></Show>
      </div>
      <Show when={state.review()!.entries.length > 0} fallback={<Show when={!state.rebuilds().length && !state.indexReadFailed()}><p>No additional access is available to approve in this review.</p></Show>}>
        <div class="update-setup__permission-scroll">
          <table class="update-setup__permission-table" aria-label="Reviewed permissions" role="table">
            <thead role="rowgroup"><tr role="row">
              <th scope="col" role="columnheader">Change or access</th>
              <th scope="col" role="columnheader">Recipient</th>
              <th scope="col" role="columnheader">Risk</th>
              <th scope="col" role="columnheader">Permission</th>
              <th scope="col" role="columnheader"><span class="br-sr-only">Details</span></th>
            </tr></thead>
            <For each={state.review()!.entries}>{entry => <tbody role="rowgroup" aria-label={`${entry.displayName} · ${ownerLabel(entry)}`}>
              <tr class="update-setup__permission-owner" role="row"><th scope="rowgroup" colSpan={5} role="rowheader">
                <div class="update-setup__permission-heading">
                  <Show when={state.isEligible(entry)} fallback={<div class="update-setup__permission-owner-label"><strong>{entry.displayName}</strong><span class="update-setup__state">{ownerLabel(entry)}</span></div>}>
                  <Checkbox class="br-checkbox" checked={state.selected().includes(entry.ownerKey)} disabled={state.phase() !== "review" || state.waitsForDestination(entry)} onChange={checked => state.select(entry, checked === true)}>
                    <Checkbox.Input /><Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
                    <Checkbox.Label class="update-setup__permission-owner-label"><strong>{entry.displayName}</strong><span class="update-setup__state">{ownerLabel(entry)}</span></Checkbox.Label>
                  </Checkbox>
                  </Show>
                  <Show when={entry.reasonCode === "routing_profile_renewal" || state.renewingDestinations(entry).length && !state.waitsForDestination(entry)}><span class="update-setup__state">Update routing profile</span></Show>
                  <Show when={state.waitsForDestination(entry)}><span class="update-setup__state">{state.waitsForToolChanges(entry) ? "Waiting for updated tools" : entry.ownerKind === "semantic_indexing" ? "Access current" : "Current"}</span></Show>
                  <Show when={entry.state === "needs_attention" && !state.isEligible(entry)}>
                    <Badge class="br-badge" data-tone="warning">{entry.reasonCode === "settings_review_required" ? "Waiting for settings" : "Needs attention"}</Badge>
                  </Show>
                  <Show when={state.results()[entry.ownerKey]}>{result => <span role="status" class="update-setup__state">{resultLabel(result())}</span>}</Show>
                </div>
                <Show when={state.hasRevoked(entry)}><p class="update-setup__permission-revoked">Includes access you previously revoked. This item is not selected automatically.</p></Show>
              </th></tr>
              <Show when={entry.state === "needs_attention" && !state.isEligible(entry)}><tr><td colSpan={5}>{state.issues().get(entry.ownerKey) ?? attentionLabel(entry)}</td></tr></Show>
              <Show when={state.plans().get(entry.ownerKey)}>{plan => <RenewalRows plan={plan()} />}</Show>
              <Show when={state.renewingDestinations(entry).length}><tr class="update-setup__permission-row update-setup__renewal-row">
                <th scope="row">Use updated destinations</th><td colSpan={4}>
                  <For each={state.renewingDestinations(entry)}>{([, plan]) => <div>{plan.profile.displayName} · {plan.profile.modelId}</div>}</For>
                  <p class="update-setup__permission-disclosure">When a selected destination is saved, update this router to use that version and renew the routing access shown below.</p>
                </td></tr></Show>
              <Show when={state.connectionPlans().get(entry.ownerKey)}>{plan => <ConnectionRow plan={plan()} />}</Show>
              <Show when={state.settingsPlans().get(entry.ownerKey)}>{plan => <tr class="update-setup__permission-row update-setup__renewal-row">
                <th scope="row">Keep saved settings</th><td>{plan().saved.pluginId}</td><td colSpan={3}>
                  Version {plan().saved.pluginVersion} → {plan().release.version}
                  <p class="update-setup__permission-disclosure">{Object.keys(plan().saved.settings).join(", ") || "Default settings"}</p>
                </td></tr>}</Show>
              <For each={entry.requirements}>{requirement => <PermissionRow requirement={requirement} result={state.results()[entry.ownerKey]} />}</For>
            </tbody>}</For>
          </table>
        </div>
      </Show>
      <IndexRebuildReview controller={state} />
      <Show when={state.indexReadFailed() || state.rebuildsChanged()}><UiAlert severity="warning">
        {state.indexReadFailed() ? "Some index owners could not report their status." : "Index details changed since this review."}{" "}
        <Button variant="quiet" disabled={state.busy()} onClick={() => void state.startReview()}>Check indexes again</Button>
      </UiAlert></Show>
    </Show>
  </div>;
}

function ConnectionRow(props: { plan: ConnectionRenewal }) {
  const { saved, definition } = props.plan;
  const retained = definition.secretRequirements.filter(secret => Object.hasOwn(saved.secretRefs, secret.name));
  const fields = new Map(schemaFields(definition.settingsSchema));
  const settingNames = [...new Set([...Object.keys(saved.settings), ...fields.keys()])];
  return <tr class="update-setup__permission-row update-setup__renewal-row">
    <th scope="row">Keep saved connection settings</th>
    <td>{definition.displayName}<span class="update-setup__state">{definition.pluginId}</span></td>
    <td colSpan={3}>
      <Show when={retained.length}><p>Keep credential references for {retained.map(secret => secret.displayName).join(", ")}.</p></Show>
      <Show when={definition.advertisedRoles.length}><p>{definition.advertisedRoles.join(", ")}</p></Show>
      <Show when={settingNames.length}><Accordion class="br-accordion" collapsible>
        <Accordion.Item value="fields" class="br-accordion__item"><Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Connection settings<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header><Accordion.Content class="br-accordion__content"><dl class="update-setup__connection-settings">
          <For each={settingNames}>{name => {
            const field = fields.get(name), hasSaved = Object.hasOwn(saved.settings, name);
            const value = hasSaved ? saved.settings[name] : field?.default;
            return <div><dt>{typeof field?.title === "string" ? field.title : name}</dt><dd>
              {value === undefined ? "Unset" : typeof value === "string" ? value : JSON.stringify(value)}
              <Show when={!hasSaved && value !== undefined}> (provider default)</Show>
            </dd></div>;
          }}</For>
        </dl></Accordion.Content></Accordion.Item>
      </Accordion></Show>
    </td>
  </tr>;
}

function RenewalRows(props: { plan: ProfileRenewal }) {
  const plan = () => props.plan;
  return <>
    <tr class="update-setup__permission-row update-setup__renewal-row"><th scope="row">Renew saved tool selections</th>
      <td colSpan={4}>{plan().profile.modelProviderPluginId} · {plan().profile.modelId} · {plan().modelEgress.replaceAll("_", " ")}
        <p class="update-setup__permission-disclosure">{plan().computerLabel}</p></td></tr>
    <Show when={plan().modelCheck}>{check => <tr class="update-setup__permission-row update-setup__renewal-row">
      <th scope="row">Check tool support</th><td>{check().providerId} · {check().modelId}</td>
      <td colSpan={3}>Ask this model to propose a tool call with “{functionToolInputLabel(plan().profile.executionProfile)}”
        using saved connection <code>{check().connectionId}</code>. Only built-in test data is sent. No tool runs.
        Charges may apply. Save the same selections only if the checks pass and tool access still matches.</td>
    </tr>}</Show>
    <Show when={unconfirmedGatewayAccess(plan())}>
      <tr><td colSpan={5}>Previous access for these tools could not be confirmed. This profile starts unchecked.</td></tr>
    </Show>
    <Show when={renewsProfileAccess(plan())}>
      <tr class="update-setup__permission-row update-setup__renewal-row"><th scope="row">Renew profile access</th>
        <td colSpan={4}>Allow {plan().profile.agentProviderPluginId} to send tool definitions, conversation history (including failed or cancelled turns) and selected files to {plan().profile.modelProviderId} · {plan().profile.modelId} (high risk).
          <Show when={plan().profile.memoryMode === "bound"}> This includes current and future memories recalled from {plan().profile.memoryScopeId}.
            Memory retention and embedding use their existing permissions. New recipients require separate review.</Show>
          <Show when={plan().profile.compactionProviderId}> Keep private summaries with {plan().profile.compactionProviderId}. Summary calls to this model may incur charges.</Show>
          <p class="update-setup__permission-disclosure">Let the agent select these tools and invoke the listed remote tools (critical risk). Individual actions still require their usual approvals. New tools or changed access need a fresh review.</p>
        </td></tr>
    </Show>
    <For each={plan().profile.functionToolBindings}>{(saved, index) => {
      const current = () => plan().selection[index()];
      const updated = () => !!current() && current()!.toolScopeDigest !== saved.toolScopeDigest;
      const tool = () => current() ?? saved;
      const descriptionChanged = () => updated() && tool().publicDescription !== saved.publicDescription;
      return <><tr class="update-setup__permission-row update-setup__renewal-row">
        <th scope="row">{tool().publicName}
          <Show when={current() === null}><p>Remove this unavailable tool from the profile</p><p class="update-setup__permission-disclosure">To choose a replacement, edit the profile in Settings.</p></Show>
          <Show when={updated()}><p>Use the updated tool</p></Show>
        </th><td>{plan().catalogs.find(catalog => catalog.sourceId === saved.sourceId && catalog.connectionId === saved.connectionId)?.access.endpoint ?? saved.providerId}</td>
        <td>{tool().riskClass} risk</td><td colSpan={2}>{tool().dataEgressClass.replaceAll("_", " ")} · {tool().effectClass.replaceAll("_", " ")}
          <Show when={updated() && (saved.riskClass !== tool().riskClass || saved.dataEgressClass !== tool().dataEgressClass || saved.effectClass !== tool().effectClass)}>
            <p class="update-setup__permission-disclosure">Previously {saved.riskClass} risk · {saved.dataEgressClass.replaceAll("_", " ")} · {saved.effectClass.replaceAll("_", " ")}</p>
          </Show>
        </td></tr>
        <Show when={descriptionChanged()}><tr class="update-setup__permission-row update-setup__renewal-row">
          <th scope="row">Updated description from the server</th>
          <td colSpan={4} class="update-setup__tool-description">{tool().publicDescription || "Description removed"}</td>
        </tr></Show></>;
    }}</For>
    <For each={plan().catalogs}>{catalog => <tr class="update-setup__permission-row update-setup__renewal-row"><th scope="row">MCP tool catalog</th>
      <td>{catalog.access.endpoint}</td><td>{catalog.access.riskClass} risk</td>
      <td colSpan={2}>{catalog.gateway || catalog.access.grantStatus !== "active"
        ? `Renew ${catalog.gateway?.name ?? catalog.access.providerPluginId} and allow it to read the tool list`
        : catalog.operation ? "Use current catalog" : "Read the tool list with existing catalog access"}
        <Show when={catalog.gateway || catalog.access.grantStatus !== "active"}>
          <p class="update-setup__permission-disclosure">{catalog.access.dataEgressClass.replaceAll("_", " ")} · {catalog.access.authenticationClass.replaceAll("_", " ")}</p>
        </Show></td></tr>}</For>
    <Show when={plan().catalogs.length && (renewsProfileAccess(plan()) || plan().catalogs.some(c => !c.operation))}><tr class="update-setup__permission-row update-setup__renewal-row">
      <th scope="row">Connection access</th><td colSpan={4}>The gateway requests the tool list using the saved sign-in when required. Only allow servers you trust with your credentials. Servers can return misleading instructions. Tool descriptions and results can reach the selected model.</td>
    </tr></Show>
    <For each={plan().native}>{option => <tr class="update-setup__permission-row update-setup__renewal-row">
      <th scope="row">{option.capabilityName === "image.generate" ? "Image generation" : "Web search"}</th>
      <td>{option.providerPluginId} · {option.modelId}</td>
      <td colSpan={3}>{option.compatibility === "unverified" ? nativeCheckDisclosure(option.capabilityName) : "Model support confirmed"}</td>
    </tr>}</For>
  </>;
}

function PermissionRow(props: { requirement: UpdatePermissionRequirement; result?: PermissionResult }) {
  const row = () => props.requirement;
  const permission = () => {
    if (row().grantStatus === "active" || props.result === "already_active") return "Already allowed";
    if (props.result === "authorized") return "Allowed";
    if (props.result === "unknown") return "Result unconfirmed";
    return row().grantStatus === "revoked" ? "Previously revoked" : "Needs approval";
  };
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
    <td class="update-setup__permission-status" data-label="Permission" data-status={props.result === "authorized" || props.result === "already_active" ? "active" : row().grantStatus} role="cell">
      {permission()}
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

export function PermissionReviewActions(props: {
  controller: UpdatePermissionsController; onOpen(entry: UpdatePermissionEntry): void; onBack(): void; onClose(): Promise<void>;
}) {
  const state = props.controller;
  const blocked = () => state.attention().find(row => row.reasonCode !== "settings_review_required") ?? state.attention()[0];
  const incomplete = () => state.phase() === "review" && state.review()?.setupComplete === false;
  const pending = () => state.phase() === "review" && state.eligibleCount() > 0;
  async function approve() {
    await state.allow();
    if (state.phase() === "review" && state.review()?.setupComplete && !state.eligibleCount() &&
      !state.attention().length && !state.rebuilds().length && !state.indexReadFailed()) await props.onClose();
  }
  return <div class="update-setup__actions">
    <Show when={state.phase() === "applying"}>
      <Button variant="secondary" disabled={state.stopRequested()} onClick={state.cancelRemaining}>Stop after current item</Button>
    </Show>
    <Show when={state.phase() === "review" || state.phase() === "complete"}>
      <Show when={pending() && !state.selected().length}>
        <span class="update-setup__attention" role="status">Check a profile or change above to approve it.</span>
      </Show>
      <Show when={blocked()}>{row =>
        <span class="update-setup__attention" role="status">{row().displayName} needs your input{pending() ? " after approval" : ""}.</span>
      }</Show>
      <div class="update-setup__primary-actions">
        <Show when={pending()} fallback={<Show when={blocked()} fallback={<UiAsyncButton variant="primary" onClick={props.onClose}>{incomplete() ? "Check current setup" : "Done"}</UiAsyncButton>}>{row =>
          <Button variant="primary" onClick={() => props.onOpen(row())}>{repairLabel(row())}</Button>
        }</Show>}>
          <Button variant="primary" disabled={!state.canAllow()} onClick={() => void approve()}>Approve selected changes</Button>
        </Show>
      </div>
    </Show>
    <Show when={state.phase() === "stopped"}>
      <Button variant="quiet" onClick={props.onBack}>Check current setup</Button>
      <Button variant="primary" disabled={!state.available()} onClick={() => void state.startReview()}>Review again</Button>
    </Show>
  </div>;
}
function repairLabel(entry: UpdatePermissionEntry) {
  if (needsToolSelectionReview(entry)) return "Review tools";
  if (entry.ownerKind === "connection") return "Review connection";
  if (entry.ownerKind.endsWith("profile")) return "Review profile";
  return "Review settings";
}
function resultLabel(value: PermissionResult) {
  return ({ pending: "Not started", applying: "Applying…", authorized: "Allowed", already_active: "Already allowed", renewed: "Renewed",
    rejected: "Needs review", unknown: "Result unconfirmed", started: "Start confirmed", running: "Already running", current: "Already current" })[value];
}
function reviewLifetime(seconds: number): string {
  const minutes = seconds / 60;
  return Number.isInteger(minutes) ? `${minutes} ${minutes === 1 ? "minute" : "minutes"}` : `${seconds} seconds`;
}
function attentionLabel(entry: UpdatePermissionEntry): string {
  if (entry.reasonCode === "routing_destination_tools_changed")
    return "This router will be ready to review here once its destination tools are updated.";
  if (needsToolSelectionReview(entry))
    return "Review the selected tools, save the profile, then check its permissions before sending another prompt.";
  if (entry.reasonCode === "settings_review_required") {
    if (entry.ownerKind === "semantic_indexing") return "Save the reviewed module settings to check this index.";
    if (entry.ownerKind === "conversation_relevance") return "Save the reviewed module settings to check related items.";
    return "Review the updated module settings to check access for this profile.";
  }
  if (entry.reasonCode === "settings_incomplete") return "The updated module requires a change to its saved settings.";
  if (entry.reasonCode === "connection_definition_changed") return "The provider changed this connection’s definition. Review the saved settings and credential references.";
  if (entry.reasonCode === "connection_settings_incomplete") return "This connection needs updated settings or a credential before it can be used.";
  if (entry.reasonCode === "connection_owner_unavailable") return "The module that provides this connection is unavailable.";
  if (entry.ownerKind === "routing_profile") return "Open this router to review its provider and choose any unavailable destinations.";
  if (entry.ownerKind === "plugin_settings") return "Review saved module settings.";
  if (entry.ownerKind === "connection") return "Review the connection’s settings, sign-in and tool list.";
  if (entry.reasonCode?.includes("control")) return "Review saved Run controls, then check this profile again.";
  if (entry.reasonCode?.includes("tool") || entry.reasonCode?.includes("connection")) return "Review this profile’s connections and current tool lists.";
  if (entry.ownerKind.endsWith("profile")) return "Review this profile’s saved choices and current access.";
  return "Check this service’s current settings and access.";
}
