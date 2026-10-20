import { Badge, Button, Icon, Select, type IconName } from "@brane-uikit";
import { Show } from "solid-js";
import type { BrowserBindingInventoryItem, BrowserPairingTarget } from "../../../bridge/governance/authority/browserBindingClient";
import { UiKeyValueTable, UiTooltip } from "../../ui/UiPrimitives";

export const PAIRING_TARGETS: { value: BrowserPairingTarget; label: string }[] = [
  { value: "default", label: "Another browser profile" },
  { value: "safari", label: "Safari" },
  { value: "chrome", label: "Chrome" },
  { value: "firefox", label: "Firefox" },
  { value: "edge", label: "Edge" },
];

export function PairingTargetSelect(props: {
  value: BrowserPairingTarget; disabled: boolean; onChange: (value: BrowserPairingTarget) => void;
}) {
  return <Select class="br-field" options={PAIRING_TARGETS} optionValue="value" optionTextValue="label"
    value={PAIRING_TARGETS.find(option => option.value === props.value)}
    onChange={option => { if (option) props.onChange(option.value); }}
    disabled={props.disabled} disallowEmptySelection sameWidth placement="bottom-start"
    itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
      <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">Pairing target</Select.Label>
    <Select.Trigger class="br-select" aria-label="Pairing target">
      <Select.Value<{ value: BrowserPairingTarget; label: string }>>{state => state.selectedOption()?.label}</Select.Value>
      <Select.Icon><Icon name="chevron" /></Select.Icon>
    </Select.Trigger>
    <Select.Portal><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}

export function BrowserIconAction(props: {
  label: string; tooltip?: string; icon: IconName; danger?: boolean;
  disabled?: boolean; busy?: boolean; onClick?: () => void;
}) {
  return <UiTooltip material="glass" label={props.tooltip ?? props.label}>{id =>
    <Button class="br-icon-button browser-binding-icon-action" size="small" variant="quiet"
      type="button" data-danger={props.danger ? "" : undefined} aria-label={props.label}
      aria-describedby={id} aria-busy={props.busy} disabled={props.disabled} onClick={props.onClick}>
      <Show when={props.busy} fallback={<Icon name={props.icon} />}>
        <span class="ui-async-button__spinner" aria-hidden="true" />
      </Show>
    </Button>
  }</UiTooltip>;
}

export function BrowserBindingStatus(props: { state: BrowserBindingInventoryItem["lifecycleState"] }) {
  return <Badge class="br-badge" data-tone={props.state === "active" ? "success" : undefined}>
    {props.state === "active" ? "Active" : "Revoked"}
  </Badge>;
}

export function BrowserBindingFacts(props: { binding: BrowserBindingInventoryItem; current: boolean }) {
  return <UiKeyValueTable label="Browser details" compact>
    <tr><th scope="row">Browser profile</th><td>{props.current ? "This browser" : "Other browser profile"}</td></tr>
    <tr><th scope="row">Status</th><td><BrowserBindingStatus state={props.binding.lifecycleState} /></td></tr>
    <tr><th scope="row">Paired</th><td>{formatTimestamp(props.binding.registeredAt)}</td></tr>
    <tr><th scope="row">Last used</th><td>{formatTimestamp(props.binding.lastUsedAt)}</td></tr>
    <Show when={props.binding.revokedAt}>{date => <tr><th scope="row">Revoked</th><td>{formatTimestamp(date())}</td></tr>}</Show>
    <tr><th scope="row">Shell address</th><td class="browser-binding-details__identifier">{props.binding.shellOrigin}</td></tr>
    <tr><th scope="row">Binding ID</th><td class="browser-binding-details__identifier">{props.binding.bindingId}</td></tr>
    <tr><th scope="row">Credential format</th><td class="browser-binding-details__identifier">{props.binding.credentialSchema}</td></tr>
  </UiKeyValueTable>;
}

export function shortIdentity(value: string): string {
  return `${value.slice(0, 8)}…${value.slice(-4)}`;
}

export function formatTimestamp(value: string | undefined): string {
  if (value === undefined) return "Never";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "Unavailable" : parsed.toLocaleString();
}
