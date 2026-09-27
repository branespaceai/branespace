import { Icon, NumberField, Select, TextField } from "@brane-uikit";
import { createSignal, Show } from "solid-js";
import { render } from "solid-js/web";
import type {
  DomainRecordPresentationField,
  DomainRecordType,
  DomainRecordTypeField,
} from "../../contracts/records/domainRecords";
import type { DomainRecordReferenceOption } from "./domainRecordFields";

export interface MountedDomainRecordField {
  readonly element: HTMLElement;
  dispose(): void;
}

/** The imperative dialog owns the lifetime of each isolated Solid control root. */
export function renderField(
  recordType: DomainRecordType,
  field: DomainRecordPresentationField,
  value: unknown,
  referenceOptions: readonly DomainRecordReferenceOption[],
): MountedDomainRecordField {
  const schema = recordType.fields.find(candidate => candidate.fieldId === field.name);
  if (schema === undefined) throw new TypeError("Presentation field schema is unavailable.");
  const element = document.createElement("div");
  element.className = "domain-record-field";
  element.dataset.control = field.control;
  const dispose = render(() => {
    const props = { field, schema, value };
    if (field.control === "integer") return <IntegerControl {...props} />;
    if (field.control === "select" || field.control === "record_reference") {
      return <ChoiceControl {...props} host={element} referenceOptions={referenceOptions} />;
    }
    return <TextControl {...props} />;
  }, element);
  return { element, dispose() { dispose(); element.remove(); } };
}

interface FieldProps {
  readonly field: DomainRecordPresentationField;
  readonly schema: DomainRecordTypeField;
  readonly value: unknown;
}

function TextControl(props: FieldProps) {
  const tags = props.field.control === "tags";
  const multiline = tags || props.field.control === "multiline_text";
  const initial = tags && Array.isArray(props.value)
    ? props.value.filter((item): item is string => typeof item === "string").join("\n")
    : typeof props.value === "string" ? props.value : "";
  const [value, setValue] = createSignal(initial);
  const maxLength = tags
    ? Math.min(32_768, props.schema.maxLength * (props.schema.maxItems ?? 1))
    : props.schema.maxLength;
  return <TextField class="br-field" name={props.field.name} value={value()}
    onChange={setValue} required={props.schema.required}>
    <TextField.Label class="br-label">{props.field.label}</TextField.Label>
    <Show when={multiline} fallback={<TextField.Input class="br-input"
      type={props.field.control === "email" ? "email" : props.field.control === "tel" ? "tel" : "text"}
      maxLength={maxLength} />}>
      <TextField.TextArea class="br-input" rows={tags ? 3 : 5} maxLength={maxLength}
        aria-description={tags ? "Enter one value per line." : undefined} />
    </Show>
    <Show when={tags}><TextField.Description class="br-caption">One value per line</TextField.Description></Show>
  </TextField>;
}

function IntegerControl(props: FieldProps) {
  const [value, setValue] = createSignal(typeof props.value === "number" ? String(props.value) : "");
  const minimum = props.schema.minimum ?? Number.MIN_SAFE_INTEGER;
  const maximum = props.schema.maximum ?? Number.MAX_SAFE_INTEGER;
  let input: HTMLInputElement | undefined;
  const validity = (raw: string) => {
    const number = Number(raw);
    return raw === "" || (raw.trim() !== "" && Number.isSafeInteger(number) && number >= minimum && number <= maximum)
      ? "" : `${props.field.label} must be a whole number in range.`;
  };
  function update(raw: string) { setValue(raw); input?.setCustomValidity(validity(raw)); }
  return <NumberField class="br-field br-number" name={props.field.name} value={value()} onChange={update}
    required={props.schema.required} format={false} changeOnWheel={false}
    minValue={minimum} maxValue={maximum} step={1}>
    <NumberField.Label class="br-label">{props.field.label}</NumberField.Label>
    <div class="br-number__control">
      <NumberField.DecrementTrigger class="br-number__step" aria-label={`Decrease ${props.field.label.toLowerCase()}`}><Icon name="minus" /></NumberField.DecrementTrigger>
      <NumberField.Input class="br-number__input" name={props.field.name} value={value()}
        ref={element => { input = element; input.setCustomValidity(validity(value())); }}
        onInput={event => {
          // Preserve the exact draft, including invalid digits. The parser and
          // native validity must reject it, never round or clamp it on submit.
          update(event.currentTarget.value);
          event.preventDefault();
        }} />
      <NumberField.IncrementTrigger class="br-number__step" aria-label={`Increase ${props.field.label.toLowerCase()}`}><Icon name="plus" /></NumberField.IncrementTrigger>
    </div>
  </NumberField>;
}

function ChoiceControl(props: FieldProps & {
  readonly host: HTMLElement;
  readonly referenceOptions: readonly DomainRecordReferenceOption[];
}) {
  const declared = props.field.control === "record_reference" ? [...props.referenceOptions]
    : (props.schema.enumValues ?? []).map(value => ({ value, label: value }));
  const options = props.schema.required ? declared : [{ value: "", label: "None" }, ...declared];
  // A stale reference or enum must never silently replace stored data with the
  // first current choice. Keep it visible until the user deliberately changes it.
  if (typeof props.value === "string" && props.value !== "" && !options.some(option => option.value === props.value)) {
    options.unshift({ value: props.value, label: `Unavailable current value: ${props.value}` });
  }
  const [value, setValue] = createSignal<DomainRecordReferenceOption | undefined>(options.find(option => option.value === props.value) ?? options[0]);
  const [invalid, setInvalid] = createSignal(false);
  const [portalMount, setPortalMount] = createSignal<HTMLElement>(props.host);
  let trigger: HTMLButtonElement | undefined;
  return <Select<DomainRecordReferenceOption> class="br-field" name={props.field.name}
    options={options} optionValue="value" optionTextValue="label"
    value={value()} onChange={next => { setValue(next ?? undefined); setInvalid(false); }} disallowEmptySelection
    validationState={invalid() ? "invalid" : "valid"}
    placeholder="None" placement="bottom-start" sameWidth onOpenChange={open => {
      if (open) setPortalMount(props.host.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? props.host);
    }} itemComponent={item => <Select.Item class="br-menu-item" item={item.item}>
      <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
      <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
    </Select.Item>}>
    <Select.Label class="br-label">{props.field.label}</Select.Label>
    {/* Kobalte 0.13.14 leaves its unnamed focus proxy empty. Require only the
        actual single-choice select; size=1 preserves empty-placeholder validity. */}
    <Select.HiddenSelect required={props.schema.required} size={1} onInvalid={event => {
      event.preventDefault(); setInvalid(true); trigger?.focus();
    }} />
    <Select.Trigger class="br-select" ref={trigger} aria-required={props.schema.required || undefined}
      aria-invalid={invalid() || undefined}><Select.Value<DomainRecordReferenceOption>>{state => state.selectedOption()?.label ?? "None"}</Select.Value>
      <Select.Icon><Icon name="chevron" /></Select.Icon></Select.Trigger>
    <Select.ErrorMessage class="br-error">Choose a value for {props.field.label.toLowerCase()}.</Select.ErrorMessage>
    <Select.Portal mount={portalMount()}><Select.Content class="br-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
  </Select>;
}
