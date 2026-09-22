import type { NativeStatsOperations } from "../../../contracts/statistics/tokenUsage";
import { SystemTokenUsageCard } from "./SystemTokenUsageCard";
import { Card, PieChart, Tooltip, formatChartValue, type PieDatum } from "@brane-uikit";
import { Show, createMemo } from "solid-js";

import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
} from "../../../contracts/plugins/pluginSystem";
import { UiLoadingIndicator } from "../../ui/UiPrimitives";

interface SystemOverviewPanelProps {
  nativeStats?: NativeStatsOperations;
  refreshKey?: number;
  active?: boolean;
  inventory: PluginInventory | undefined;
  inventoryError: string | undefined;
  settingsCatalog: ActivatedSettingsCatalog | undefined;
  profiles: ContractProfileCatalog | undefined;
  loading: boolean;
}

export function SystemOverviewPanel(props: SystemOverviewPanelProps) {
  const discovered = () => props.inventory?.sourceDiscoveredCount;
  const installed = () => countInventory(props.inventory, "installed");
  const activated = () => countInventory(props.inventory, "activated");
  const runtimeLoaded = () => countInventory(props.inventory, "runtimeLoaded");
  const schemaCount = () => props.settingsCatalog?.settingsSchemaCount;
  const profileCount = () => props.profiles?.profiles.length;
  const pluginStates = createMemo(() => pluginStateData(props.inventory));
  const capabilityPublishers = createMemo(() => capabilityPublisherData(props.profiles, props.inventory));
  const runtimeRestartRequired = () =>
    props.inventory?.runtimeStarted === true &&
    props.inventory.entries.some(
      (entry) =>
        (entry.activated &&
          !entry.runtimeLoaded &&
          entry.runtimeState === "skipped_not_activated") ||
        (!entry.activated && entry.runtimeLoaded),
    );

  return (
    <>
      <Show when={props.loading}>
        <UiLoadingIndicator
          class="system-empty"
          label="Refreshing overview…"
        />
      </Show>
      <div class="system-overview-layout">
        <Card title="Plugins" icon="layers" class="system-overview-card">
          <div class="system-overview-stats system-overview-stats--plugins" aria-label="Plugin totals">
            <Metric label="Discovered" value={discovered()} detail="Plugins currently found in your configured sources. Previously installed plugins can remain listed even when their source is no longer present." />
            <Metric label="Installed" value={installed()} detail="Plugins installed in this Branespace workspace, including activated and running plugins." />
            <Metric label="Activated" value={activated()} detail="Installed plugins activated for use. Some plugins provide definitions without a runtime." />
            <Metric label="Running" value={runtimeLoaded()} detail="Plugin runtimes loaded in the current Branespace process." />
          </div>
          <Show when={props.inventory} fallback={<ChartUnavailable loading={props.loading} label="Plugin data" />}>
            <PieChart label="Known plugins by state" data={pluginStates()} totalLabel="known plugins" />
          </Show>
        </Card>

        <Card title="Published capabilities" icon="orbit" class="system-overview-card">
          <div class="system-overview-stats" aria-label="Capability totals">
            <Metric label="Settings schemas" value={schemaCount()} detail="Settings forms published by activated plugins." />
            <Metric label="Capability profiles" value={profileCount()} detail="Capability definitions published by plugins. These describe the operations plugins support, rather than your saved run profiles." />
          </div>
          <Show when={props.profiles} fallback={<ChartUnavailable loading={props.loading} label="Capability data" />}>
            <PieChart label="Capability profiles by plugin" data={capabilityPublishers()} totalLabel="profiles" />
          </Show>
        </Card>
        <SystemTokenUsageCard operations={props.nativeStats} refreshKey={props.refreshKey} active={props.active} />
      </div>
      <Show when={props.inventoryError}>
        {(message) => <OverviewError message={message()} />}
      </Show>
      <Show when={props.inventory?.lifecycleError}>
        {(message) => (
          <OverviewError message={`Lifecycle projection: ${message()}`} />
        )}
      </Show>
      <Show when={props.inventory?.activationError}>
        {(message) => (
          <OverviewError message={`Activation projection: ${message()}`} />
        )}
      </Show>
      <Show when={runtimeRestartRequired()}>
        <div class="system-note system-note--attention" role="status">
          Branespace restart required. Plugin activation changed after this
          session started. Restart Branespace, or restart{" "}
          <code>branespace serve</code> when running from source, to load the
          current runtimes; refreshing the browser does not restart them.
        </div>
      </Show>
    </>
  );
}

function Metric(props: {
  label: string;
  value: number | undefined;
  detail: string;
}) {
  return (
    <Tooltip openDelay={140} closeDelay={80} placement="top" gutter={8} flip slide>
      <Tooltip.Trigger type="button" class="system-overview-stat"
        aria-label={`${props.label}: ${displayValue(props.value)}`}>
        <span class="br-caption">{props.label}</span>
        <strong>{displayValue(props.value)}</strong>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content class="br-tooltip br-chart-tooltip" data-kb-top-layer="">
          <span class="br-chart-tooltip__label">{props.label}</span>
          <strong>{displayValue(props.value)}</strong>
          <span class="br-chart-tooltip__detail">{props.detail}</span>
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip>
  );
}

function ChartUnavailable(props: { loading: boolean; label: string }) {
  return <p class="br-chart-empty" role="status">
    {props.loading ? `Loading ${props.label.toLowerCase()}…` : `${props.label} is unavailable.`}
  </p>;
}

function pluginStateData(inventory: PluginInventory | undefined): PieDatum[] {
  const states: PieDatum[] = [
    { id: "running", label: "Running", value: 0, tone: 1 },
    { id: "activated", label: "Activated without runtime", value: 0, tone: 2 },
    { id: "installed", label: "Installed, inactive", value: 0, tone: 3 },
    { id: "not-installed", label: "Not installed", value: 0, tone: 4 },
    { id: "unknown", label: "Status unavailable", value: 0, tone: 4 },
  ];
  // Classify each known plugin once; cumulative lifecycle totals overlap.
  for (const entry of inventory?.entries ?? []) {
    const index = entry.runtimeLoaded ? 0 : entry.activated ? 1 :
      entry.installed === true ? 2 : entry.installed === false ? 3 : 4;
    states[index]!.value += 1;
  }
  return states.filter((state) => state.id !== "unknown" || state.value > 0);
}

function capabilityPublisherData(
  catalog: ContractProfileCatalog | undefined,
  inventory: PluginInventory | undefined,
): PieDatum[] {
  const names = new Map(inventory?.entries.map((entry) => [entry.pluginId, entry.name]));
  const counts = new Map<string, number>();
  for (const profile of catalog?.profiles ?? []) {
    counts.set(profile.stewardPluginId, (counts.get(profile.stewardPluginId) ?? 0) + 1);
  }
  const publishers = [...counts].map(([id, value]) => ({ id, value, label: names.get(id) ?? id }))
    .sort((left, right) => right.value - left.value || left.id.localeCompare(right.id));
  if (publishers.length <= 4) return publishers;
  return [...publishers.slice(0, 3), {
    id: "other-plugins", label: "Other plugins",
    value: publishers.slice(3).reduce((total, publisher) => total + publisher.value, 0),
  }];
}

function countInventory(
  inventory: PluginInventory | undefined,
  field: "installed" | "activated" | "runtimeLoaded",
): number | undefined {
  return inventory?.entries.filter((entry) => entry[field] === true).length;
}

function displayValue(value: number | undefined): string {
  return value === undefined ? "—" : formatChartValue(value);
}

function OverviewError(props: { message: string }) {
  return (
    <p class="system-error" role="alert">
      {props.message}
    </p>
  );
}
