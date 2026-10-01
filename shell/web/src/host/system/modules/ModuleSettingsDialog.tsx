import { Button, DialogWindow, Tabs } from "@brane-uikit";
import { For, Show, createMemo, createSignal, type JSX } from "solid-js";
import type { JsonValue, PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { ActivatedPluginConnectionType } from "../../../contracts/plugins/pluginSystem";
import type { DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { CapabilityModelOptionsOperations } from "../../ui/CapabilityModelSelector";
import { ModuleSettingsForm } from "./ModuleSettingsForm";
import { ModuleCredentialForm } from "./ModuleCredentialForm";

/** One presentation for any activated module declaration; no plugin-specific fields. */
export function ModuleSettingsDialog(props: {
  title: string;
  pluginId: string;
  activeManifestDigest?: string;
  schema?: JsonValue;
  connections: readonly ActivatedPluginConnectionType[];
  settings?: PluginSettingsOperations;
  credentials?: DefaultConnectionCredentialOperations;
  modelOptions?: CapabilityModelOptionsOperations;
  signal: AbortSignal;
  onClose(): void;
  onSaved?(): void;
  onOpenConnections(): void;
  children?: JSX.Element;
}) {
  const hasSettings = () => props.schema !== undefined && props.settings !== undefined;
  const requirements = createMemo(() => props.credentials ? props.connections.flatMap(connection =>
    connection.secretRequirements.filter(item => item.required).map(requirement => ({
      connection, requirement, id: encodeURIComponent(JSON.stringify([connection.connectionTypeId, requirement.name])),
    }))) : []);
  const [active, setActive] = createSignal(hasSettings() ? "settings" : requirements()[0]?.id ?? "");
  const [header, setHeader] = createSignal<HTMLDivElement>();
  const [footer, setFooter] = createSignal<HTMLDivElement>();
  const hasTabs = () => (hasSettings() ? 1 : 0) + requirements().length > 1;

  return <DialogWindow class="system-module-dialog" size="medium" title={props.title}
    closeLabel="Close module settings" onClose={props.onClose} restoreFocus={false}
    headerActions={<div class="module-settings__header-actions" ref={setHeader} />}
    footer={<Show when={hasSettings() || requirements().length > 0}><div ref={setFooter} /></Show>}>
    <div class="module-settings">
      {props.children}
      <Tabs class="br-tabs module-settings__tabs" value={active()} onChange={setActive}>
        <Show when={hasTabs()}>
          <Tabs.List class="br-tab-list" aria-label="Module configuration">
            <Show when={hasSettings()}><Tabs.Trigger class="br-tab" value="settings">Settings</Tabs.Trigger></Show>
            <For each={requirements()}>{item => <Tabs.Trigger class="br-tab" value={item.id}>
              {requirements().length === 1 ? "Credentials" : `${item.connection.displayName} · ${item.requirement.displayName}`}
            </Tabs.Trigger>}</For>
            <Tabs.Indicator class="br-tab-indicator" />
          </Tabs.List>
        </Show>
        <Show when={hasSettings()}>
          <Tabs.Content class="br-tab-panel module-settings__panel" value="settings" forceMount hidden={active() !== "settings"}>
            <ModuleSettingsForm pluginId={props.pluginId} schema={props.schema!} operations={props.settings!}
              activeManifestDigest={props.activeManifestDigest}
              onSaved={props.onSaved}
              modelOptions={props.modelOptions} signal={props.signal} header={header()} footer={footer()}
              active={active() === "settings"} />
          </Tabs.Content>
        </Show>
        <For each={requirements()}>{item =>
          <Tabs.Content class="br-tab-panel module-settings__panel" value={item.id} forceMount hidden={active() !== item.id}>
            <ModuleCredentialForm connection={item.connection} requirement={item.requirement}
              operations={props.credentials!} signal={props.signal} header={header()} footer={footer()}
              active={active() === item.id} />
          </Tabs.Content>
        }</For>
      </Tabs>
      <Show when={props.connections.length > 0}>
        <div class="module-settings__connections">
          <Button variant="secondary" onClick={props.onOpenConnections}>Manage connections and required fields</Button>
        </div>
      </Show>
    </div>
  </DialogWindow>;
}
