import { Accordion, Badge, Button, Checkbox, Icon } from "@brane-uikit";
import { For, Show } from "solid-js";
import type { DomainRecordAuthority, DomainRecordAuthorityMode } from "../../../contracts/records/domainRecordAuthorities";
import { UiAlert, UiAsyncButton, UiKeyValueTable } from "../../ui/UiPrimitives";
import { AuthorityReadiness } from "./AuthorityControls";
import {
  CONNECTION_BLOCKER_CODES, DISCLOSURES, authorityModeKey, blockerMessage,
  canAuthorizeExternal, modeLabel, pluginLocalBlockerMessage, selectedModeLabel,
} from "./authorityPresentation";

interface AuthorityDetailsProps {
  authority: DomainRecordAuthority;
  moduleName: string;
  disabled: boolean;
  busy: boolean;
  consents: Readonly<Record<string, boolean>>;
  onChecked: (mode: DomainRecordAuthorityMode, checked: boolean) => void;
  onSelectExternal: (mode: DomainRecordAuthorityMode) => Promise<void>;
  onSelectLocal: () => Promise<void>;
  onOpenConnections: () => void;
  onOpenModuleSettings: () => void;
}

export function AuthorityDetails(props: AuthorityDetailsProps) {
  const selected = () => props.authority.modes.find(mode => mode.modeId === props.authority.selectedModeId);
  return <div class="domain-authority-details">
    <UiKeyValueTable label="Data location details" compact>
      <tr><th scope="row">Module</th><td>{props.moduleName}</td></tr>
      <tr><th scope="row">Release</th><td>{props.authority.pluginVersion}</td></tr>
      <tr><th scope="row">Current location</th><td>{selectedModeLabel(props.authority)}</td></tr>
      <tr><th scope="row">Status</th><td><AuthorityReadiness mode={selected()} /></td></tr>
    </UiKeyValueTable>
    <Accordion class="br-accordion domain-authority-disclosures" multiple collapsible>
      <Accordion.Item class="br-accordion__item" value="records">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Record types ({props.authority.recordTypeIds.length})<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <ul class="domain-authority-record-types"><For each={props.authority.recordTypeIds}>{id => <li><code>{id}</code></li>}</For></ul>
        </Accordion.Content>
      </Accordion.Item>
      <Accordion.Item class="br-accordion__item" value="technical">
        <Accordion.Header class="br-accordion__heading">
          <Accordion.Trigger class="br-accordion__trigger">Technical details<Icon name="plus" /></Accordion.Trigger>
        </Accordion.Header>
        <Accordion.Content class="br-accordion__content">
          <UiKeyValueTable label="Data authority technical details" compact>
            <tr><th scope="row">Module ID</th><td><code>{props.authority.pluginId}</code></td></tr>
            <tr><th scope="row">Manifest digest</th><td><code>{props.authority.manifestDigest}</code></td></tr>
            <tr><th scope="row">Settings revision</th><td><code>{props.authority.settingsRevision ?? "Not configured"}</code></td></tr>
            <tr><th scope="row">Current mode ID</th><td><code>{props.authority.selectedModeId}</code></td></tr>
          </UiKeyValueTable>
        </Accordion.Content>
      </Accordion.Item>
    </Accordion>
    <section aria-label="Record locations">
      <h3 class="domain-authority-details__heading">Record locations</h3>
      <Accordion class="br-accordion domain-authority-locations" multiple collapsible
        defaultValue={[props.authority.selectedModeId]}>
        <For each={props.authority.modes}>{mode =>
          <Accordion.Item class="br-accordion__item domain-authority-mode" value={mode.modeId} data-kind={mode.kind} disabled={props.busy}>
            <Accordion.Header class="br-accordion__heading">
              <Accordion.Trigger class="br-accordion__trigger">
                <span class="domain-authority-mode__title">
                  <span>{modeLabel(mode)}</span>
                  <Show when={props.authority.modes.filter(item => item.kind === mode.kind).length > 1}><code>{mode.modeId}</code></Show>
                  <Show when={mode.selected}><Badge class="br-badge" data-tone="accent">Current</Badge></Show>
                  <Show when={!mode.selected}><AuthorityReadiness mode={mode} /></Show>
                </span>
                <Icon name="plus" />
              </Accordion.Trigger>
            </Accordion.Header>
            <Accordion.Content class="br-accordion__content">
              <div class="domain-authority-mode__body">
                <Show when={mode.kind === "core_local"}>
                  <p>The official records stay in this local Branespace home. Switching locations copies or deletes nothing; it changes which dataset you see.</p>
                  <Show when={!mode.selected}>
                    <UiAsyncButton variant="primary" disabled={props.disabled} onClick={props.onSelectLocal}>Use local records</UiAsyncButton>
                  </Show>
                </Show>
                <Show when={mode.kind === "plugin_local_provider"}>
                  <p>This same-host, connectionless mode keeps one separate canonical dataset in the module's private local database. It grants no network or remote-disclosure authority.</p>
                  <Show when={!mode.ready && mode.blockerCodes.length === 0}>
                    <UiAlert severity="warning" title="Local storage unavailable">This exact plugin-local mode is not ready on this host.</UiAlert>
                  </Show>
                </Show>
                <Show when={mode.kind === "external_provider"}>
                  <dl class="domain-authority-effects" aria-label="Remote mode effects">
                    <For each={props.authority.disclosureCodes}>{code => <div>
                      <dt>{DISCLOSURES[code].title}</dt><dd>{DISCLOSURES[code].detail}</dd>
                    </div>}</For>
                  </dl>
                </Show>
                <ModeBlockers mode={mode} disabled={props.disabled}
                  onOpenConnections={props.onOpenConnections} onOpenModuleSettings={props.onOpenModuleSettings} />
                <Show when={mode.kind === "external_provider" && (!mode.selected || !mode.ready)}>
                  <Checkbox class="br-checkbox domain-authority-consent"
                    checked={props.consents[authorityModeKey(props.authority.pluginId, mode.modeId)] === true}
                    disabled={props.disabled || !canAuthorizeExternal(mode)} onChange={checked => props.onChecked(mode, checked)}>
                    <Checkbox.Input />
                    <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
                    <Checkbox.Label>I authorize this exact release, connection binding, record set, and closed remote-operation scope.</Checkbox.Label>
                  </Checkbox>
                  <UiAsyncButton variant="primary" disabled={props.disabled || !canAuthorizeExternal(mode)
                    || props.consents[authorityModeKey(props.authority.pluginId, mode.modeId)] !== true}
                    onClick={() => props.onSelectExternal(mode)}>
                    {mode.selected ? "Authorize exact remote scope" : "Use remote records"}
                  </UiAsyncButton>
                </Show>
              </div>
            </Accordion.Content>
          </Accordion.Item>
        }</For>
      </Accordion>
    </section>
  </div>;
}

function ModeBlockers(props: {
  mode: DomainRecordAuthorityMode; disabled: boolean;
  onOpenConnections: () => void; onOpenModuleSettings: () => void;
}) {
  return <Show when={props.mode.blockerCodes.length > 0}>
    <UiAlert severity="warning" title="Setup needed" actions={<>
      <Show when={props.mode.kind === "external_provider" && props.mode.blockerCodes.some(code => CONNECTION_BLOCKER_CODES.has(code))}>
        <Button variant="secondary" disabled={props.disabled} onClick={props.onOpenConnections}>Open connections</Button>
      </Show>
      <Show when={props.mode.blockerCodes.includes("settings_required")}>
        <Button variant="secondary" disabled={props.disabled} onClick={props.onOpenModuleSettings}>Open module settings</Button>
      </Show>
    </>}>
      <ul class="domain-authority-blocker-list"><For each={props.mode.blockerCodes}>{code => <li>
        {props.mode.kind === "plugin_local_provider" ? pluginLocalBlockerMessage(code) : blockerMessage(code)}
      </li>}</For></ul>
    </UiAlert>
  </Show>;
}
