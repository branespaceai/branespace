import { Checkbox, Icon, Select } from "@brane-uikit";
import { createSignal, onMount } from "solid-js";

interface Choice { readonly value: string; readonly label: string }
export function ChannelSelect(props: {
  label: string; value: string; options: readonly Choice[]; disabled?: boolean; onChange(value: string): void;
}) {
  let root!: HTMLDivElement;
  const [owner, setOwner] = createSignal<HTMLElement>();
  onMount(() => setOwner(root.closest<HTMLElement>('[role="dialog"]') ?? undefined));
  return <Select ref={root} class="br-field" options={[...props.options]} optionValue="value" optionTextValue="label"
    value={props.options.find(option => option.value === props.value) ?? null}
    onChange={option => { if (option) props.onChange(option.value); }} disabled={props.disabled}
    placeholder="Choose…" placement="bottom-start" sameWidth disallowEmptySelection
    itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
      <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">{props.label}</Select.Label>
    <Select.Trigger class="br-select" aria-label={props.label} data-value={props.value}>
      <Select.Value<Choice>>{state => state.selectedOption()?.label}</Select.Value>
      <Select.Icon><Icon name="chevron" /></Select.Icon>
    </Select.Trigger>
    <Select.Portal mount={owner()}><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}
export function ChannelConsent(props: { label: string; description: string; checked: boolean; disabled?: boolean; onChange(value: boolean): void }) {
  return <Checkbox class="br-field" checked={props.checked} disabled={props.disabled} onChange={props.onChange}>
    <div class="br-checkbox">
      <Checkbox.Input aria-label={props.label} />
      <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
      <Checkbox.Label>{props.label}</Checkbox.Label>
    </div>
    <Checkbox.Description class="channel-setup__hint">{props.description}</Checkbox.Description>
  </Checkbox>;
}
