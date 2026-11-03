import { Badge, Icon, RadioGroup, SegmentedControl } from "@brane-uikit";
import { For, Show } from "solid-js";
import type { StorageSetupChoice, StorageSetupProfile } from "../../../contracts/onboarding/storageSetup";

export const choiceKey = (choice: StorageSetupChoice) => `${choice.id}/${choice.provider_id}/${choice.artifact_digest}`;
const databaseLabel = (choice: StorageSetupChoice) => choice.label.replace(/^(?:Personal Core|Managed model service) · /, "");

export function StorageChoices(props: {
  profiles: readonly StorageSetupChoice[];
  selected?: StorageSetupChoice;
  mode: StorageSetupProfile;
  disabled: boolean;
  onMode: (mode: StorageSetupProfile) => void;
  onSelect: (choice: StorageSetupChoice) => void;
}) {
  return <div class="storage-setup__selection">
    <SegmentedControl class="br-segmented" aria-label="Who is this Core for?" value={props.mode} disabled={props.disabled}
      onChange={value => props.onMode(value as StorageSetupProfile)}>
      <For each={[{ id: "personal-core.v1", label: "Personal" }, { id: "managed-core.model-only.v1", label: "Managed team service" }]}>{mode =>
        <SegmentedControl.Item class="br-segmented__item" value={mode.id}>
          <SegmentedControl.ItemInput /><SegmentedControl.ItemLabel class="br-segmented__label">{mode.label}</SegmentedControl.ItemLabel>
        </SegmentedControl.Item>
      }</For><SegmentedControl.Indicator class="br-segmented__indicator" />
    </SegmentedControl>
    <Show when={props.mode === "personal-core.v1"} fallback={
      <p>For the administrator setting up a team service. Teammates join its service address without database credentials. Conversations remain private; the current managed profile supports model-only conversations.</p>
    }><p>Your personal Branespace. No braneID registration required. Keep data on this computer, or connect to your own database.</p></Show>
    <RadioGroup class="storage-setup__databases" aria-label="Database options" value={props.selected ? choiceKey(props.selected) : ""}
      disabled={props.disabled} onChange={key => { const option = props.profiles.find(option => choiceKey(option) === key); if (option?.available) props.onSelect(option); }}>
      <For each={props.profiles.filter(option => option.id === props.mode)}>{option =>
        <RadioGroup.Item class="storage-setup__database" value={choiceKey(option)} disabled={!option.available}>
          <RadioGroup.ItemInput aria-label={databaseLabel(option)} />
          <RadioGroup.ItemControl class="br-radio__control"><RadioGroup.ItemIndicator class="br-radio__indicator" /></RadioGroup.ItemControl>
          <div class="storage-setup__database-details">
            <RadioGroup.ItemLabel class="storage-setup__database-label">
              <span class="storage-setup__database-title"><Icon name={option.destination_kind === "local-path" ? "folder" : "layers"} /><strong>{databaseLabel(option)}</strong></span>
              <span class="storage-setup__database-description">{option.destination_kind === "local-path" ? "On this computer · no connection details" : "Your database server · connection details required"}</span>
              <Show when={option.is_default}><Badge class="br-badge">Recommended</Badge></Show>
              <Show when={!option.available}><span class="storage-setup__requirement">Setup unavailable. {option.unavailable_reason ?? "This adapter is not available on this computer."}</span></Show>
            </RadioGroup.ItemLabel>
            <Show when={!option.available && option.provider_id === "branespace.storage.sqlserver.bundled"}>
              <a class="storage-setup__driver-link"
                href="https://learn.microsoft.com/en-us/sql/connect/odbc/download-odbc-driver-for-sql-server"
                target="_blank" rel="noopener noreferrer">Get ODBC Driver 18</a>
            </Show>
          </div>
        </RadioGroup.Item>
      }</For>
    </RadioGroup>
  </div>;
}
