import { Accordion, Badge, Button, Checkbox, Icon, Select, TextField, type IconName } from "@brane-uikit";
import { Show, createSignal, type JSX } from "solid-js";
import { UiTooltip } from "../../ui/UiPrimitives";

/** Shared UIKit recipes for the connection editor and sign-in/tool setup. */
export function ConnectionSelect(props: {
  label: string; ariaLabel?: string; value: string;
  options: { value: string; label: string }[];
  placeholder?: string; disabled?: boolean; required?: boolean;
  onChange: (value: string) => void;
}) {
  return <Select class="br-field" options={props.options} optionValue="value" optionTextValue="label"
    value={props.options.find(option => option.value === props.value) ?? null}
    onChange={option => props.onChange(option?.value ?? "")}
    disabled={props.disabled} required={props.required} placeholder={props.placeholder ?? "Choose…"}
    placement="bottom-start" sameWidth disallowEmptySelection
    itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
      <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">{props.label}{props.required ? " *" : ""}</Select.Label>
    <Select.Trigger class="br-select" aria-label={props.ariaLabel ?? props.label}>
      <Select.Value<{ value: string; label: string }>>{state => state.selectedOption()?.label}</Select.Value>
      <Select.Icon><Icon name="chevron" /></Select.Icon>
    </Select.Trigger>
    <Select.Portal><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}

export function ConnectionCheckbox(props: {
  label: string; checked: boolean; disabled?: boolean; onChange: (checked: boolean) => void;
}) {
  return <Checkbox class="br-checkbox" checked={props.checked} disabled={props.disabled} onChange={props.onChange}>
    <Checkbox.Input />
    <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
    <Checkbox.Label>{props.label}</Checkbox.Label>
  </Checkbox>;
}

export function ConnectionTextField(props: {
  label: string; value: string; onChange: (value: string) => void;
  type?: "text" | "password" | "url" | "search"; placeholder?: string; maxLength?: number;
  disabled?: boolean; required?: boolean; error?: string; help?: string;
}) {
  const [touched, setTouched] = createSignal(false);
  const issue = () => touched() || props.value.length > 0
    ? props.error ?? (props.required && !props.value.trim() ? `${props.label} is required.` : undefined)
    : undefined;
  return <TextField class="br-field" value={props.value} onChange={props.onChange} disabled={props.disabled}
    required={props.required} validationState={issue() ? "invalid" : "valid"}>
    <div class="connection-field__label">
      <TextField.Label class="br-label">{props.label}{props.required ? " *" : ""}</TextField.Label>
      <Show when={props.help}>{help => <ConnectionIconAction label={`About ${props.label.toLowerCase()}`} tooltip={help()} icon="info" />}</Show>
    </div>
    <TextField.Input class="br-input" aria-label={props.label} type={props.type ?? "text"}
      autocomplete={props.type === "password" ? "new-password" : undefined} maxLength={props.maxLength}
      placeholder={props.placeholder} onBlur={() => setTouched(true)} />
    <TextField.ErrorMessage class="br-error">{issue()}</TextField.ErrorMessage>
  </TextField>;
}

export function ConnectionDisclosure(props: { title: string; children: JSX.Element }) {
  return <Accordion class="br-accordion connection-disclosure" collapsible>
    <Accordion.Item class="br-accordion__item" value="details" forceMount>
      <Accordion.Header class="br-accordion__heading">
        <Accordion.Trigger class="br-accordion__trigger">{props.title}<Icon name="plus" /></Accordion.Trigger>
      </Accordion.Header>
      <Accordion.Content class="br-accordion__content">
        <div class="connection-disclosure__body">{props.children}</div>
      </Accordion.Content>
    </Accordion.Item>
  </Accordion>;
}

export function ConnectionIconAction(props: {
  label: string; tooltip?: string; icon: IconName; primary?: boolean; danger?: boolean;
  disabled?: boolean; busy?: boolean; onClick?: () => void;
}) {
  return <UiTooltip material="glass" label={props.tooltip ?? props.label}>{id =>
    <Button class="br-icon-button connection-icon-action" size="small" variant={props.primary ? "primary" : "quiet"}
      data-danger={props.danger ? "" : undefined} type="button" aria-label={props.label} aria-describedby={id}
      aria-busy={props.busy} disabled={props.disabled} onClick={props.onClick}>
      <Show when={props.busy} fallback={<Icon name={props.icon} />}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
    </Button>
  }</UiTooltip>;
}

export function ConnectionStatus(props: { status: string }) {
  const label = () => ({ active: "Saved", disabled: "Disabled", deleted: "Deleted" }[props.status] ?? props.status);
  return <Badge class="br-badge connection-status" data-tone={props.status === "active" ? "success" : props.status === "deleted" ? "danger" : "warning"}>{label()}</Badge>;
}
