import { Tabs } from "@brane-uikit";
import { createSignal } from "solid-js";
import type { CoreStorageOperations } from "../../../contracts/onboarding/coreStorage";
import type { ManagedContextOperations } from "../../../contracts/onboarding/managedContexts";
import { SystemManagedWorkspacesPanel } from "./SystemManagedWorkspacesPanel";
import { SystemBraneIdPanel } from "./SystemBraneIdPanel";
import { SystemDatabasePanel } from "./SystemDatabasePanel";
import "./managed-hosts.css";

export function SystemManagedHostsPanel(props: {
  operations?: ManagedContextOperations;
  storage?: CoreStorageOperations;
  active: boolean;
  refreshKey?: number;
  onWorkspaceSelectorMount?: (element: HTMLElement | undefined) => void;
  onOpenRegistries: () => void;
}) {
  const [tab, setTab] = createSignal("hosts");
  return <Tabs class="br-tabs managed-hosts" value={tab()} onChange={setTab}>
    <Tabs.List class="br-tab-list" aria-label="Managed host settings">
      <Tabs.Trigger class="br-tab" value="hosts">Hosts</Tabs.Trigger>
      <Tabs.Trigger class="br-tab" value="braneid">braneID</Tabs.Trigger>
      <Tabs.Trigger class="br-tab" value="database">Database</Tabs.Trigger>
      <Tabs.Indicator class="br-tab-indicator" />
    </Tabs.List>
    <Tabs.Content class="br-tab-panel" value="hosts" forceMount hidden={tab() !== "hosts"}>
      <SystemManagedWorkspacesPanel operations={props.operations} active={props.active && tab() === "hosts"}
        refreshKey={props.refreshKey} onWorkspaceSelectorMount={props.onWorkspaceSelectorMount} />
    </Tabs.Content>
    <Tabs.Content class="br-tab-panel" value="braneid" forceMount hidden={tab() !== "braneid"}>
      <SystemBraneIdPanel operations={props.operations} active={props.active && tab() === "braneid"}
        refreshKey={props.refreshKey} onOpenHosts={() => setTab("hosts")} onOpenRegistries={props.onOpenRegistries} />
    </Tabs.Content>
    <Tabs.Content class="br-tab-panel" value="database" forceMount hidden={tab() !== "database"}>
      <SystemDatabasePanel operations={props.storage} active={props.active && tab() === "database"} refreshKey={props.refreshKey}
        onOpenHosts={() => setTab("hosts")} />
    </Tabs.Content>
  </Tabs>;
}
