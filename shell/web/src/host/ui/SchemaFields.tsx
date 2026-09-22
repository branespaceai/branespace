import { Checkbox, Icon, NumberField, Select, TextField } from "@brane-uikit";
import { For, Show, createSignal } from "solid-js";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { CapabilityModelSelector, modelSelectorCapability, type CapabilityModelOptionsOperations } from "./CapabilityModelSelector";
import "./schema-fields.css";

export function jsonObject(
  value: JsonValue | undefined,
): value is Record<string, JsonValue> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function schemaFields(
  schema: JsonValue,
): [string, Record<string, JsonValue>][] {
  if (!jsonObject(schema) || !jsonObject(schema.properties)) return [];
  return Object.entries(schema.properties).filter(
    (entry): entry is [string, Record<string, JsonValue>] =>
      jsonObject(entry[1]),
  );
}

export function schemaDefaults(
  schema: JsonValue,
): Record<string, JsonValue> {
  return Object.fromEntries(
    schemaFields(schema)
      .filter(([, field]) => field.default !== undefined)
      .map(([name, field]) => [name, field.default!]),
  );
}

export function schemaValuesIssue(
  schema: JsonValue,
  settings: Record<string, JsonValue>,
): string | undefined {
  if (!jsonObject(schema)) return;
  const required = Array.isArray(schema.required) ? schema.required : [];
  for (const [name, field] of schemaFields(schema)) {
    const value = settings[name];
    const label = fieldLabel(name, field);
    if (required.includes(name) && (value === undefined || value === ""))
      return `${label} is required.`;
    if (value === undefined) continue;
    if (
      typeof field.type === "string" &&
      ["string", "boolean", "number", "integer"].includes(field.type) &&
      typeof value !== (field.type === "integer" ? "number" : field.type)
    )
      return `${label} has an invalid value.`;
    if (
      typeof value === "string" &&
      ((typeof field.minLength === "number" &&
        value.length < field.minLength) ||
        (typeof field.maxLength === "number" && value.length > field.maxLength))
    )
      return `Check the length of ${label.toLowerCase()}.`;
    if (
      typeof value === "number" &&
      (!Number.isFinite(value) ||
        (field.type === "integer" && !Number.isInteger(value)) ||
        (typeof field.minimum === "number" && value < field.minimum) ||
        (typeof field.maximum === "number" && value > field.maximum))
    )
      return `Check the value of ${label.toLowerCase()}.`;
    if (Array.isArray(field.enum) && !field.enum.includes(value))
      return `Choose a value for ${label.toLowerCase()}.`;
  }
}

/** Renders only supplied schema declarations; defaults are applied by the owning form. */
export function SchemaFields(props: {
  schema: JsonValue;
  values: Record<string, JsonValue>;
  disabled?: boolean;
  modelOptions?: CapabilityModelOptionsOperations;
  onChange: (values: Record<string, JsonValue>) => void;
}) {
  const fields = () => schemaFields(props.schema);
  const supported = (field: Record<string, JsonValue>): boolean =>
    field["x-branespace-options"] !== undefined ? !!props.modelOptions && !!modelSelectorCapability(field) :
    ["string", "boolean", "number", "integer"].includes(String(field.type)) ||
    (field.type === "object" && jsonObject(field.properties) && schemaFields(field).every(([, child]) => supported(child)));
  const simple = () => fields().every(([, field]) => supported(field));
  function change(name: string, value: JsonValue | undefined) {
    const next = { ...props.values };
    if (value === undefined) delete next[name];
    else next[name] = value;
    props.onChange(next);
  }
  return <Show when={simple()} fallback={<p>This schema contains structured fields. Use the complete document editor.</p>}>
    <For each={fields()}>{([name, field]) => {
      const [touched, setTouched] = createSignal(false);
      const label = fieldLabel(name, field);
      const required = () => jsonObject(props.schema) && Array.isArray(props.schema.required) && props.schema.required.includes(name);
      const issue = () => schemaValuesIssue({ properties: { [name]: field }, required: required() ? [name] : [] }, props.values);
      const invalid = () => (touched() || props.values[name] !== undefined) && !!issue();
      const description = () => typeof field.description === "string" ? field.description : undefined;
      const options = () => (Array.isArray(field.enum) ? field.enum : []).map(value => ({ value: String(value), label: String(value) }));
      const capability = modelSelectorCapability(field);
      if (capability && props.modelOptions) return <CapabilityModelSelector label={label} description={description()} capability={capability}
        required={required()} value={props.values[name]} operations={props.modelOptions} disabled={props.disabled} onChange={value => change(name, value)} />;
      if (field.type === "object") return <fieldset class="schema-model-selector" disabled={props.disabled}>
        <legend class="br-label">{label}{required() ? " *" : ""}</legend>
        <Show when={description()}>{text => <p class="schema-field__description">{text()}</p>}</Show>
        <SchemaFields schema={field} values={jsonObject(props.values[name]) ? props.values[name] as Record<string, JsonValue> : {}}
          modelOptions={props.modelOptions} disabled={props.disabled} onChange={value => change(name, value)} />
      </fieldset>;
      return <Show when={Array.isArray(field.enum)} fallback={
        field.type === "boolean" ?
          <Checkbox class="br-field" checked={props.values[name] === true} disabled={props.disabled}
            validationState={invalid() ? "invalid" : "valid"} onChange={value => change(name, value)}>
            <div class="br-checkbox">
              <Checkbox.Input aria-label={label} onBlur={() => setTouched(true)} />
              <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
              <Checkbox.Label>{label}{required() ? " *" : ""}</Checkbox.Label>
            </div>
            <Show when={description()}>{text => <Checkbox.Description class="schema-field__description">{text()}</Checkbox.Description>}</Show>
            <Checkbox.ErrorMessage class="br-error">{issue()}</Checkbox.ErrorMessage>
          </Checkbox> :
        field.type === "string" ?
          <TextField class="br-field" value={String(props.values[name] ?? "")}
            onChange={value => change(name, value === "" ? undefined : value)} disabled={props.disabled} required={required()}
            validationState={invalid() ? "invalid" : "valid"}>
            <TextField.Label class="br-label">{label}{required() ? " *" : ""}</TextField.Label>
            <TextField.Input class="br-input" aria-label={label} onBlur={() => setTouched(true)} />
            <Show when={description()}>{text => <TextField.Description class="schema-field__description">{text()}</TextField.Description>}</Show>
            <TextField.ErrorMessage class="br-error">{issue()}</TextField.ErrorMessage>
          </TextField> :
          <NumberField class="br-field br-number" value={String(props.values[name] ?? "")} format={false}
            required={required()} disabled={props.disabled} validationState={invalid() ? "invalid" : "valid"}
            minValue={typeof field.minimum === "number" ? field.minimum : undefined}
            maxValue={typeof field.maximum === "number" ? field.maximum : undefined}
            step={field.type === "integer" ? 1 : undefined}
            onChange={value => change(name, value === "" ? undefined : Number(value))}>
            <NumberField.Label class="br-label">{label}{required() ? " *" : ""}</NumberField.Label>
            <div class="br-number__control">
              <NumberField.DecrementTrigger class="br-number__step" aria-label={`Decrease ${label.toLowerCase()}`}><Icon name="minus" /></NumberField.DecrementTrigger>
              <NumberField.Input class="br-number__input" aria-label={label} value={String(props.values[name] ?? "")} onBlur={() => setTouched(true)} />
              <NumberField.IncrementTrigger class="br-number__step" aria-label={`Increase ${label.toLowerCase()}`}><Icon name="plus" /></NumberField.IncrementTrigger>
            </div>
            <Show when={description()}>{text => <NumberField.Description class="schema-field__description">{text()}</NumberField.Description>}</Show>
            <NumberField.ErrorMessage class="br-error">{issue()}</NumberField.ErrorMessage>
          </NumberField>
      }>
        <Select class="br-field" options={options()} optionValue="value" optionTextValue="label"
          value={options().find(option => option.value === String(props.values[name] ?? "")) ?? null}
          onChange={option => change(name, (field.enum as JsonValue[]).find(item => String(item) === option?.value))}
          disabled={props.disabled} required={required()} placeholder="Choose…" validationState={invalid() ? "invalid" : "valid"}
          placement="bottom-start" sameWidth disallowEmptySelection
          itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
            <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
            <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
          </Select.Item>}>
          <Select.Label class="br-label">{label}{required() ? " *" : ""}</Select.Label>
          <Select.Trigger class="br-select" aria-label={label} onBlur={() => setTouched(true)}>
            <Select.Value<{ value: string; label: string }>>{state => state.selectedOption()?.label}</Select.Value>
            <Select.Icon><Icon name="chevron" /></Select.Icon>
          </Select.Trigger>
          <Show when={description()}>{text => <Select.Description class="schema-field__description">{text()}</Select.Description>}</Show>
          <Select.ErrorMessage class="br-error">{issue()}</Select.ErrorMessage>
          <Select.Portal><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
        </Select>
      </Show>;
    }}</For>
  </Show>;
}

function fieldLabel(name: string, field: Record<string, JsonValue>): string {
  return typeof field.title === "string" ? field.title : name.replaceAll("_", " ").replace(/^[a-z]/, letter => letter.toUpperCase());
}
