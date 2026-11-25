import { Accordion, Button, Checkbox, Combobox, Icon, Select, TextField, type IconName } from "@brane-uikit";
import { Show, createEffect, createMemo, createSignal, onMount, type JSX } from "solid-js";
import { UiTooltip } from "../../../ui/UiPrimitives";

export interface ProfileOption { value: string; label: string; description?: string; disabled?: boolean }

export function ProfileSelect(props: {
  label: string; ariaLabel?: string; value: string; options: readonly ProfileOption[]; placeholder?: string;
  disabled?: boolean; required?: boolean; description?: string; onChange: (value: string) => void;
}) {
  let root!: HTMLDivElement;
  const [owner, setOwner] = createSignal<HTMLElement>();
  onMount(() => setOwner(root.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? undefined));
  return <Select ref={root} class="br-field" options={[...props.options]} optionValue={option => `profile:${encodeURIComponent(option.value)}`} optionTextValue="label"
    optionDisabled="disabled" value={props.options.find(item => item.value === props.value) ?? null}
    onChange={item => { if (item) props.onChange(item.value); }}
    disabled={props.disabled} required={props.required} placeholder={props.placeholder ?? "Choose…"}
    placement="bottom-start" sameWidth disallowEmptySelection
    itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
      <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">{props.label}{props.required ? " *" : ""}</Select.Label>
    <Select.Trigger class="br-select" data-value={props.value} aria-label={props.ariaLabel ?? props.label}>
      <Select.Value<ProfileOption>>{state => state.selectedOption()?.label}</Select.Value>
      <Select.Icon><Icon name="chevron" /></Select.Icon>
    </Select.Trigger>
    <Show when={props.description}>{text => <Select.Description class="profile-wizard__hint">{text()}</Select.Description>}</Show>
    <Select.Portal mount={owner()}><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}

/** Keep saved model choices visible; discovering choices never changes a draft. */
export function ProfileModelCombobox(props: {
  label: string; ariaLabel?: string; value: string; options: readonly ProfileOption[]; disabled?: boolean;
  allowCustom?: boolean; required?: boolean; disallowEmptySelection?: boolean;
  placeholder?: string; onChange: (value: string) => void;
}) {
  let root!: HTMLDivElement;
  let interactedOutside = false;
  const [owner, setOwner] = createSignal<HTMLElement>();
  const [touched, setTouched] = createSignal(false);
  const [query, setQuery] = createSignal<string>();
  const required = () => props.required ?? true;
  const error = () => required() && touched() && !props.value.trim() ? `${props.label} is required.` : undefined;
  onMount(() => setOwner(root.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? root));
  const options = createMemo(() => {
    const choices = [...props.options];
    if (props.value && !choices.some(item => item.value === props.value)) choices.unshift({ value: props.value, label: props.value });
    const custom = props.allowCustom ? query()?.trim() : undefined;
    if (props.allowCustom && custom && !choices.some(item => item.value === custom)) choices.push({ value: custom, label: custom });
    return choices;
  });
  const matches = (item: ProfileOption, input: string) =>
    input === options().find(option => option.value === props.value)?.label || item.label.toLowerCase().includes(input.toLowerCase());
  return <div ref={root} class="profile-model-picker">
    <Combobox<ProfileOption> class="br-field" options={options()} optionValue={option => `profile:${encodeURIComponent(option.value)}`} optionTextValue="label"
      optionLabel="label" optionDisabled="disabled" value={options().find(item => item.value === props.value) ?? null}
      onChange={item => {
        if (item) props.onChange(item.value);
        else if (!props.allowCustom && !props.disallowEmptySelection) props.onChange("");
      }} onInputChange={setQuery}
      onOpenChange={open => { if (open) interactedOutside = false; }}
      disabled={props.disabled} required={required()} disallowEmptySelection={props.disallowEmptySelection}
      validationState={error() ? "invalid" : "valid"}
      placeholder={props.placeholder ?? "Search available models…"} triggerMode="focus" allowsEmptyCollection
      defaultFilter={matches}
      placement="bottom-start" gutter={6} fitViewport sameWidth
      itemComponent={item => <Combobox.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
        <Combobox.ItemLabel>{item.item.rawValue.label}<Show when={item.item.rawValue.description}>{description => <> · {description()}</>}</Show></Combobox.ItemLabel>
        <Combobox.ItemIndicator><Icon name="check" /></Combobox.ItemIndicator>
      </Combobox.Item>}>
      <Combobox.Label class="br-label">{props.label}{required() ? " *" : ""}</Combobox.Label>
      <Combobox.Control class="br-combobox" data-invalid={error() ? "" : undefined}>
        <Combobox.Input class="br-combobox__input" data-value={props.value} aria-label={props.ariaLabel ?? props.label} onBlur={() => setTouched(true)} onInput={event => { if (props.allowCustom) props.onChange(event.currentTarget.value); }}
          onKeyDown={event => {
            if (event.key === "Escape" && event.currentTarget.getAttribute("aria-expanded") === "true") {
              event.preventDefault(); event.stopPropagation();
            }
          }} />
        <Combobox.Trigger class="br-combobox__trigger" aria-label={`Show ${props.label.toLowerCase()} choices`}><Icon name="chevron" /></Combobox.Trigger>
      </Combobox.Control>
      <Combobox.ErrorMessage class="br-error">{error()}</Combobox.ErrorMessage>
      <Combobox.Portal mount={owner()}><Combobox.Content class="br-popup br-select-popup"
        onInteractOutside={event => { if (!event.defaultPrevented) interactedOutside = true; }}
        onCloseAutoFocus={event => { if (interactedOutside) event.preventDefault(); }}>
        <Combobox.Listbox class="br-listbox" />
        <Show when={options().length === 0}><p class="profile-picker-empty">Fetch models to see available choices.</p></Show>
        <Show when={options().length > 0 && !options().some(item => matches(item, query() ?? ""))}>
          <p role="status" class="profile-picker-empty">No matching models.</p>
        </Show>
      </Combobox.Content></Combobox.Portal>
    </Combobox>
  </div>;
}

export function ProfileCheckbox(props: {
  label: string; checked: boolean; disabled?: boolean; indeterminate?: boolean; hideLabel?: boolean;
  onChange: (checked: boolean) => void;
}) {
  return <Checkbox class="br-checkbox" checked={props.checked} disabled={props.disabled}
    indeterminate={props.indeterminate} onChange={props.onChange}>
    <Checkbox.Input aria-label={props.label} />
    <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
    <Checkbox.Label class={props.hideLabel ? "system-visually-hidden" : undefined}>{props.label}</Checkbox.Label>
  </Checkbox>;
}

export function ProfileTextField(props: {
  label: string; ariaLabel?: string; value: string; onChange: (value: string) => void; placeholder?: string;
  disabled?: boolean; required?: boolean; maxLength?: number; search?: boolean;
}) {
  const [touched, setTouched] = createSignal(false);
  const issue = () => touched() && props.required && !props.value.trim() ? `${props.label} is required.` : undefined;
  return <TextField class="br-field" value={props.value} onChange={props.onChange} disabled={props.disabled}
    required={props.required} validationState={issue() ? "invalid" : "valid"}>
    <TextField.Label class={props.search ? "system-visually-hidden" : "br-label"}>{props.label}{props.required ? " *" : ""}</TextField.Label>
    <TextField.Input class="br-input" aria-label={props.ariaLabel ?? props.label} type={props.search ? "search" : "text"}
      placeholder={props.placeholder} maxLength={props.maxLength} onBlur={() => setTouched(true)} />
    <TextField.ErrorMessage class="br-error">{issue()}</TextField.ErrorMessage>
  </TextField>;
}

export function ProfileDisclosure(props: { title: string; children: JSX.Element; open?: boolean; class?: string }) {
  const [value, setValue] = createSignal<string[]>(props.open ? ["details"] : []);
  createEffect(() => { if (props.open) setValue(["details"]); });
  return <Accordion class={`br-accordion profile-disclosure ${props.class ?? ""}`} collapsible
    value={value()} onChange={setValue}>
    <Accordion.Item class="br-accordion__item" value="details" forceMount>
      <Accordion.Header class="br-accordion__heading">
        <Accordion.Trigger class="br-accordion__trigger">{props.title}<Icon name="plus" /></Accordion.Trigger>
      </Accordion.Header>
      <Accordion.Content class="br-accordion__content"><div class="profile-disclosure__body">{props.children}</div></Accordion.Content>
    </Accordion.Item>
  </Accordion>;
}

export function ProfileIconAction(props: {
  label: string; tooltip?: string; icon: IconName; primary?: boolean; danger?: boolean;
  disabled?: boolean; busy?: boolean; "aria-expanded"?: boolean; "aria-controls"?: string; onClick?: (event: MouseEvent) => void;
}) {
  return <UiTooltip material="glass" label={props.tooltip ?? props.label}>{id =>
    <Button class="br-icon-button profile-icon-action" size="small" variant={props.primary ? "primary" : "quiet"}
      data-danger={props.danger ? "" : undefined} type="button" aria-label={props.label} aria-describedby={id}
      aria-expanded={props["aria-expanded"]} aria-controls={props["aria-controls"]}
      aria-busy={props.busy} disabled={props.disabled} onClick={props.onClick}>
      <Show when={props.busy} fallback={<Icon name={props.icon} />}><span class="ui-async-button__spinner" aria-hidden="true" /></Show>
    </Button>
  }</UiTooltip>;
}

export function ProfileFetchButton(props: { label?: string; variant?: "primary" | "secondary"; busy?: boolean; disabled?: boolean; onClick: () => void }) {
  return <Button type="button" variant={props.variant ?? "secondary"} class="system-action ui-async-button"
    disabled={props.disabled || props.busy} aria-busy={props.busy} onClick={props.onClick}>
    {props.label ?? "Fetch models"}<span class="ui-async-button__spinner" aria-hidden="true" hidden={!props.busy} />
  </Button>;
}
