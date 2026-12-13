import { Button, Card, Icon, NumberField, RadioGroup, TextField, Tooltip } from "@brane-uikit";
import { For, Show } from "solid-js";
import { StorageCertificate } from "./StorageCertificate";
import type { StorageSetupDestination, StorageSetupField } from "../../../contracts/onboarding/storageSetup";

export function StorageFieldHelp(props: { label: string; help: string }) {
  return <Tooltip openDelay={150} placement="top">
    <Tooltip.Trigger as={Button} variant="quiet" class="storage-setup__info" aria-label={`About ${props.label}`}><Icon name="info" /></Tooltip.Trigger>
    <Tooltip.Portal><Tooltip.Content class="br-tooltip storage-setup__tooltip">{props.help}</Tooltip.Content></Tooltip.Portal>
  </Tooltip>;
}

const SECTIONS = [
  { id: "connection", title: "Connection", icon: "link", description: "Use the connection details for your database server. Optional fields are marked." },
  { id: "accounts", title: "Database accounts", icon: "lock", description: "Use two existing accounts: one for everyday access, and one for setup and schema updates. These are database accounts, not braneID accounts. Ask your database administrator to provision them first." },
  { id: "security", title: "Connection security", icon: "lock", description: "Choose how to protect the database connection. Your account password is required in addition to these settings." },
] as const;

export function StorageFields(props: {
  fields: readonly StorageSetupField[];
  destination: StorageSetupDestination;
  disabled: boolean;
  onChange: (key: string, value: string | number) => void;
}) {
  const bound = (field: StorageSetupField, key: "minimum" | "maximum") => field.kind === "integer" ? field[key] : 0;
  const fieldsFor = (section: string) => props.fields.filter(field => (field.section ?? "connection") === section && (!field.when || props.destination[field.when.key] === field.when.value));
  const help = (field: StorageSetupField) => field.help || `Enter ${field.label.toLowerCase()} from the connection details supplied for this database adapter.`;
  return <div class="storage-setup__connection">
    <For each={SECTIONS}>{section => <Show when={fieldsFor(section.id).length}>
      <Card title={section.title} icon={section.icon} class="storage-setup__section">
        <p>{section.description}</p>
        <div class="storage-setup__fields" classList={{ "storage-setup__fields--security": section.id === "security" }}>
          <For each={fieldsFor(section.id)}>{field => <Show when={field.kind === "choice" || field.kind === "certificate"} fallback={<Show when={field.kind === "text"} fallback={
            <NumberField class="br-field br-number" value={String(props.destination[field.key] ?? "")}
              onChange={value => props.onChange(field.key, Number(value))}
              minValue={bound(field, "minimum")} maxValue={bound(field, "maximum")}
              step={1} format={false} disabled={props.disabled}>
              <div class="storage-setup__label"><NumberField.Label class="br-label">{field.label}</NumberField.Label><StorageFieldHelp label={field.label} help={help(field)} /></div>
              <div class="br-number__control"><NumberField.DecrementTrigger class="br-number__step" aria-label={`Decrease ${field.label}`}><Icon name="minus" /></NumberField.DecrementTrigger>
                <NumberField.Input class="br-number__input" required /><NumberField.IncrementTrigger class="br-number__step" aria-label={`Increase ${field.label}`}><Icon name="plus" /></NumberField.IncrementTrigger></div>
            </NumberField>
          }>
            <TextField class="br-field" value={String(props.destination[field.key] ?? "")} onChange={value => props.onChange(field.key, value)} disabled={props.disabled}>
              <div class="storage-setup__label"><TextField.Label class="br-label">{field.label}</TextField.Label><StorageFieldHelp label={field.label} help={help(field)} /></div>
              <TextField.Input class="br-input" maxlength={field.kind === "text" ? field.limit : undefined} required={!field.optional} autocomplete="off" spellcheck={false} />
              <Show when={section.id === "security"}><TextField.Description class="storage-setup__field-help">{help(field)}</TextField.Description></Show>
            </TextField>
          </Show>}>
            <Show when={field.kind === "choice" ? field : undefined}>{choice => <RadioGroup class="br-field" aria-label={choice().label} value={String(props.destination[field.key])} disabled={props.disabled} onChange={value => props.onChange(field.key, value)}>
              <RadioGroup.Label class={section.id === "security" ? "br-sr-only" : "br-label"}>{choice().label}</RadioGroup.Label>
              <For each={choice().choices}>{option => <RadioGroup.Item class="br-radio" value={option.value}>
                <RadioGroup.ItemInput aria-label={option.label} /><RadioGroup.ItemControl class="br-radio__control"><RadioGroup.ItemIndicator class="br-radio__indicator" /></RadioGroup.ItemControl><RadioGroup.ItemLabel>{option.label}</RadioGroup.ItemLabel>
              </RadioGroup.Item>}</For>
              <RadioGroup.Description class="storage-setup__field-help">{help(field)}</RadioGroup.Description>
            </RadioGroup>}</Show>
            <Show when={field.kind === "certificate" ? field : undefined}>{certificate => <StorageCertificate help={help(field)} value={String(props.destination[field.key] ?? "")} limit={certificate().limit} disabled={props.disabled} onChange={value => props.onChange(field.key, value)} />}</Show>
          </Show>}</For>
        </div>
      </Card>
    </Show>}</For>
  </div>;
}
