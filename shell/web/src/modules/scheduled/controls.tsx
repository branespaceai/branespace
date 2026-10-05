import { Icon, Select, TextField } from "@brane-uikit";
import { createSignal, onMount } from "solid-js";

export function ScheduleSelect(props: {
  label: string; value: string; options: readonly { value: string; label: string }[];
  disabled?: boolean; onChange(value: string): void;
}) {
  let root!: HTMLDivElement;
  const [portal, setPortal] = createSignal<HTMLElement>();
  onMount(() => setPortal(root.closest<HTMLElement>('[role="dialog"]') ?? undefined));
  return <Select ref={root} class="br-field" options={[...props.options]} optionValue="value" optionTextValue="label"
    value={props.options.find(item => item.value === props.value) ?? null} disabled={props.disabled}
    onChange={item => { if (item) props.onChange(item.value); }} placeholder="Choose…" sameWidth disallowEmptySelection
    itemComponent={item => <Select.Item item={item.item} class="br-menu-item">
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel><Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">{props.label}</Select.Label>
    <Select.Trigger class="br-select" aria-label={props.label}><Select.Value<{ value: string; label: string }>>
      {state => state.selectedOption()?.label}</Select.Value><Select.Icon><Icon name="chevron" /></Select.Icon></Select.Trigger>
    <Select.Portal mount={portal()}><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}

export function ScheduleInput(props: {
  label: string; value: string; type?: "text" | "time" | "number" | "datetime-local";
  maxLength?: number; disabled?: boolean; min?: string; max?: string; onChange(value: string): void;
}) {
  return <TextField class="br-field" value={props.value} onChange={props.onChange} disabled={props.disabled}>
    <TextField.Label class="br-label">{props.label}</TextField.Label>
    <TextField.Input class="br-input" type={props.type ?? "text"} maxLength={props.maxLength} min={props.min} max={props.max} />
  </TextField>;
}
