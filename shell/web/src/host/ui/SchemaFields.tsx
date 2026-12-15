import { Button, Checkbox, Icon, NumberField, Select, TextField } from "@brane-uikit";
import { For, Index, Show, createSignal, onMount, type JSX } from "solid-js";
import type { JsonValue } from "../../contracts/plugins/pluginSettings";
import { CapabilityModelSelector, modelSelectorCapability, type CapabilityModelOptionsOperations } from "./CapabilityModelSelector";
import { UiTooltip } from "./UiPrimitives";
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
      .filter(([name, field]) => field.default !== undefined && !inheritedTextDefault(schema, name, field))
      .map(([name, field]) => [name, field.default!]),
  );
}

function inheritedTextDefault(schema: JsonValue, name: string, field: Record<string, JsonValue>): boolean {
  return field.type === "string" && field["x-branespace-ui"] === "multiline" && typeof field.default === "string" &&
    !(jsonObject(schema) && Array.isArray(schema.required) && schema.required.includes(name));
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
    if (field.type === "object") {
      if (!jsonObject(value)) return `${label} has an invalid value.`;
      const issue = schemaValuesIssue(field, value);
      if (issue) return `${label}: ${issue}`;
    }
    if (field.type === "array") {
      if (!Array.isArray(value)) return `${label} must be a list.`;
      if ((typeof field.minItems === "number" && value.length < field.minItems) ||
          (typeof field.maxItems === "number" && value.length > field.maxItems))
        return `Check the number of entries in ${label.toLowerCase()}.`;
      if (jsonObject(field.items) && field.items.type === "object") {
        for (const [index, row] of value.entries()) {
          if (!jsonObject(row)) return `${label}, entry ${index + 1} has an invalid value.`;
          const issue = schemaValuesIssue(field.items, row);
          if (issue) return `${label}, entry ${index + 1}: ${issue}`;
        }
      }
    }
    if (
      typeof field.type === "string" &&
      ["string", "boolean", "number", "integer"].includes(field.type) &&
      typeof value !== (field.type === "integer" ? "number" : field.type)
    )
      return `${label} has an invalid value.`;
    if (typeof value === "string") {
      if (/[\uD800-\uDFFF]/u.test(value)) return `${label} contains an invalid character.`;
      const length = Array.from(value).length;
      if ((typeof field.minLength === "number" && length < field.minLength) ||
          (typeof field.maxLength === "number" && length > field.maxLength))
        return `Check the length of ${label.toLowerCase()}.`;
    }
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

const numericBound = (value: JsonValue | undefined) => typeof value === "number" ? value : undefined;
const objectValues = (value: JsonValue | undefined) => jsonObject(value) ? value : {};

/** Renders supplied declarations; inherited text defaults remain absent from the document. */
export function SchemaFields(props: {
  schema: JsonValue;
  values: Record<string, JsonValue>;
  disabled?: boolean;
  showDefaultHints?: boolean;
  compactHelp?: boolean;
  modelOptions?: CapabilityModelOptionsOperations;
  onChange: (values: Record<string, JsonValue>) => void;
}) {
  const fields = () => schemaFields(props.schema);
  const supported = (field: Record<string, JsonValue>): boolean =>
    field["x-branespace-options"] !== undefined ? !!props.modelOptions && !!modelSelectorCapability(field) :
    ["string", "boolean", "number", "integer"].includes(String(field.type)) ||
    (field.type === "object" && jsonObject(field.properties) && schemaFields(field).every(([, child]) => supported(child))) ||
    (field.type === "array" && jsonObject(field.items) && field.items.type === "object" && supported(field.items));
  const simple = () => fields().every(([, field]) => supported(field));
  function change(name: string, value: JsonValue | undefined) {
    const next = { ...props.values };
    if (value === undefined) delete next[name];
    else next[name] = value;
    props.onChange(next);
  }
  return <Show when={simple()} fallback={<p>This schema contains structured fields. Use the complete document editor.</p>}>
    <For each={fields()}>{([name, field]) => {
      let selectRoot: HTMLDivElement | undefined;
      const [popupOwner, setPopupOwner] = createSignal<HTMLElement>();
      // Keep options within the containing modal's focus and accessibility boundary.
      onMount(() => setPopupOwner(selectRoot?.closest<HTMLElement>('[role="dialog"], [role="alertdialog"]') ?? undefined));
      const [touched, setTouched] = createSignal(false);
      const label = fieldLabel(name, field);
      const required = () => jsonObject(props.schema) && Array.isArray(props.schema.required) && props.schema.required.includes(name);
      const issue = () => schemaValuesIssue({ properties: { [name]: field }, required: required() ? [name] : [] }, props.values);
      const invalid = () => (touched() || props.values[name] !== undefined) && !!issue();
      const description = typeof field.description === "string" ? field.description : undefined;
      const descriptionClass = () => props.compactHelp ? "br-sr-only" : "schema-field__description";
      const heading = (title: JSX.Element) => props.compactHelp && description
        ? <div class="schema-field__heading">{title}
            <UiTooltip label={description} material="glass">
              {id => <Button type="button" class="br-icon-button" size="small" variant="quiet"
                aria-label={`About ${label}`} aria-describedby={id}><Icon name="info" /></Button>}
            </UiTooltip>
          </div>
        : title;
      const defaultHint = () => props.showDefaultHints &&
        (typeof field.default === "number" || (typeof field.default === "string" && field.default !== ""))
        ? `Default: ${field.default}` : undefined;
      const options = () => (Array.isArray(field.enum) ? field.enum : []).map(value => ({ value: String(value), label: String(value) }));
      const multiline = field.type === "string" && field["x-branespace-ui"] === "multiline";
      const inheritsDefault = () => inheritedTextDefault(props.schema, name, field);
      const custom = () => props.values[name] !== undefined;
      const textValue = () => String(props.values[name] ?? (inheritsDefault() ? field.default : ""));
      const capability = modelSelectorCapability(field);
      if (capability && props.modelOptions) return <CapabilityModelSelector label={label} description={description} capability={capability}
        required={required()} value={props.values[name]} operations={props.modelOptions} disabled={props.disabled} onChange={value => change(name, value)} />;
      if (field.type === "array" && jsonObject(field.items)) {
        const itemSchema = field.items;
        const rows = () => Array.isArray(props.values[name]) ? props.values[name] as JsonValue[] : [];
        return <fieldset class="schema-field-list" disabled={props.disabled}>
          <legend class="br-label">{label}{required() ? " *" : ""}</legend>
          <Show when={description}>{text => <p class="schema-field__description">{text()}</p>}</Show>
          <Index each={rows()}>{(row, index) => <fieldset class="schema-model-selector">
            <legend class="br-label">Entry {index + 1}</legend>
            <SchemaFields schema={itemSchema} values={objectValues(row())}
              modelOptions={props.modelOptions} disabled={props.disabled} showDefaultHints={props.showDefaultHints}
              onChange={value => change(name, rows().map((item, position) => position === index ? value : item))} />
            <Button variant="quiet" size="small" type="button" disabled={props.disabled || (typeof field.minItems === "number" && rows().length <= field.minItems)}
              aria-label={`Remove ${label.toLowerCase()} entry ${index + 1}`}
              onClick={() => change(name, rows().filter((_, position) => position !== index))}>Remove entry</Button>
          </fieldset>}</Index>
          <Button variant="secondary" size="small" type="button" disabled={props.disabled || (typeof field.maxItems === "number" && rows().length >= field.maxItems)}
            aria-label={`Add ${label.toLowerCase()} entry`}
            onClick={() => change(name, [...rows(), schemaDefaults(itemSchema)])}>Add entry</Button>
        </fieldset>;
      }
      if (field.type === "object") return <fieldset class="schema-model-selector" disabled={props.disabled}>
        <legend class="br-label">{label}{required() ? " *" : ""}</legend>
        <Show when={description}>{text => <p class="schema-field__description">{text()}</p>}</Show>
        <SchemaFields schema={field} values={objectValues(props.values[name])}
          modelOptions={props.modelOptions} disabled={props.disabled} showDefaultHints={props.showDefaultHints} onChange={value => change(name, value)} />
      </fieldset>;
      return <Show when={Array.isArray(field.enum)} fallback={
        field.type === "boolean" ?
          <Checkbox class="br-field" checked={props.values[name] === true} disabled={props.disabled}
            validationState={invalid() ? "invalid" : "valid"} onChange={value => change(name, value)}>
            {heading(<div class="br-checkbox">
              <Checkbox.Input aria-label={label} onBlur={() => setTouched(true)} />
              <Checkbox.Control class="br-checkbox__control"><Checkbox.Indicator><Icon name="check" /></Checkbox.Indicator></Checkbox.Control>
              <Checkbox.Label>{label}{required() ? " *" : ""}</Checkbox.Label>
            </div>)}
            <Show when={description}>{text => <Checkbox.Description class={descriptionClass()}>{text()}</Checkbox.Description>}</Show>
            <Checkbox.ErrorMessage class="br-error">{issue()}</Checkbox.ErrorMessage>
          </Checkbox> :
        field.type === "string" ?
          <TextField class="br-field" value={textValue()}
            onChange={value => change(name, !multiline && value === "" ? undefined : value)} disabled={props.disabled} required={required()}
            validationState={invalid() ? "invalid" : "valid"}>
            {heading(<TextField.Label class="br-label">{label}{required() ? " *" : ""}</TextField.Label>)}
            <Show when={multiline} fallback={<TextField.Input class="br-input" aria-label={label} placeholder={defaultHint()} onBlur={() => setTouched(true)} />}>
              <TextField.TextArea class="br-input schema-field__multiline" rows={6} aria-label={label} placeholder={defaultHint()} onBlur={() => setTouched(true)} />
            </Show>
            <Show when={description}>{text => <TextField.Description class={descriptionClass()}>{text()}</TextField.Description>}</Show>
            <Show when={inheritsDefault()}>
              <div class="schema-field__default-actions">
                <span class="schema-field__description">{custom() ? "Custom" : "Plugin default"}</span>
                <Button variant="quiet" size="small" disabled={props.disabled || !custom()}
                  aria-label={`Use plugin default for ${label.toLowerCase()}`} onClick={() => change(name, undefined)}>
                  Use plugin default
                </Button>
              </div>
            </Show>
            <TextField.ErrorMessage class="br-error">{issue()}</TextField.ErrorMessage>
          </TextField> :
          <NumberField class="br-field br-number" value={String(props.values[name] ?? "")} format={false}
            required={required()} disabled={props.disabled} validationState={invalid() ? "invalid" : "valid"}
            minValue={numericBound(field.minimum)} maxValue={numericBound(field.maximum)}
            step={field.type === "integer" ? 1 : undefined}
            onChange={value => change(name, value === "" ? undefined : Number(value))}>
            {heading(<NumberField.Label class="br-label">{label}{required() ? " *" : ""}</NumberField.Label>)}
            <div class="br-number__control">
              <NumberField.DecrementTrigger class="br-number__step" aria-label={`Decrease ${label.toLowerCase()}`}><Icon name="minus" /></NumberField.DecrementTrigger>
              <NumberField.Input class="br-number__input" aria-label={label} value={String(props.values[name] ?? "")} placeholder={defaultHint()} onBlur={() => setTouched(true)} />
              <NumberField.IncrementTrigger class="br-number__step" aria-label={`Increase ${label.toLowerCase()}`}><Icon name="plus" /></NumberField.IncrementTrigger>
            </div>
            <Show when={description}>{text => <NumberField.Description class={descriptionClass()}>{text()}</NumberField.Description>}</Show>
            <NumberField.ErrorMessage class="br-error">{issue()}</NumberField.ErrorMessage>
          </NumberField>
      }>
        <Select ref={selectRoot} class="br-field" options={options()} optionValue="value" optionTextValue="label"
          value={options().find(option => option.value === String(props.values[name] ?? "")) ?? null}
          onChange={option => change(name, (field.enum as JsonValue[]).find(item => String(item) === option?.value))}
          disabled={props.disabled} required={required()} placeholder={!required() && defaultHint() ? "Use default" : "Choose…"} validationState={invalid() ? "invalid" : "valid"}
          placement="bottom-start" sameWidth disallowEmptySelection={Boolean(required() || !defaultHint())}
          itemComponent={item => <Select.Item item={item.item} class="br-menu-item" data-value={item.item.rawValue.value}>
            <Select.ItemLabel>{item.item.rawValue.label}</Select.ItemLabel>
            <Select.ItemIndicator><Icon name="check" /></Select.ItemIndicator>
          </Select.Item>}>
          {heading(<Select.Label class="br-label">{label}{required() ? " *" : ""}</Select.Label>)}
          <Select.Trigger class="br-select" aria-label={label} onBlur={() => setTouched(true)}>
            <Select.Value<{ value: string; label: string }>>{state => state.selectedOption()?.label}</Select.Value>
            <Select.Icon><Icon name="chevron" /></Select.Icon>
          </Select.Trigger>
          <Show when={description}>{text => <Select.Description class={descriptionClass()}>{text()}</Select.Description>}</Show>
          <Select.ErrorMessage class="br-error">{issue()}</Select.ErrorMessage>
          <Select.Portal mount={popupOwner()}><Select.Content class="br-popup br-select-popup"><Select.Listbox class="br-listbox" /></Select.Content></Select.Portal>
        </Select>
      </Show>;
    }}</For>
  </Show>;
}

function fieldLabel(name: string, field: Record<string, JsonValue>): string {
  return typeof field.title === "string" ? field.title : name.replaceAll("_", " ").replace(/^[a-z]/, letter => letter.toUpperCase());
}
