import { For, Show } from "solid-js";

import type {
  ActivatedSettingsCatalog,
  ContractProfileCatalog,
  PluginInventory,
} from "../../../contracts/plugins/pluginSystem";
import { UiLoadingIndicator, UiTooltip } from "../../ui/UiPrimitives";

interface SystemOverviewPanelProps {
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
  const lifecycleStages = () => [
    { label: "Discovered", value: discovered(), tone: "cyan" },
    { label: "Installed", value: installed(), tone: "blue" },
    { label: "Activated", value: activated(), tone: "violet" },
    { label: "Runtime", value: runtimeLoaded(), tone: "green" },
  ] as const;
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
          label="Refreshing Core system projections…"
          variant="linear"
        />
      </Show>
      <div class="system-overview-layout">
        <div class="system-metrics" aria-label="Core snapshot metrics">
          <Metric label="Discovered" value={discovered()} detail="Plugin manifests currently discovered from the configured local source roots." />
          <Metric label="Installed" value={installed()} detail="Discovered plugins with a durable installed lifecycle record." />
          <Metric label="Activated" value={activated()} detail="Installed plugins admitted for activation by the current Core state." />
          <Metric label="Runtime loaded" value={runtimeLoaded()} detail="Activated plugin runtimes loaded into this Core process." />
          <Metric label="Settings schemas" value={schemaCount()} detail="Activated plugins that publish a user-configurable settings schema." />
          <Metric label="Contract profiles" value={profileCount()} detail="Capability contract profiles declared by the current plugin catalog; these are not user run profiles." />
        </div>

        <section class="system-chart" aria-labelledby="plugin-lifecycle-chart-title">
          <header>
            <div>
              <p class="system-chart__eyebrow">Current snapshot</p>
              <h3 id="plugin-lifecycle-chart-title">Plugin lifecycle</h3>
            </div>
            <span>{runtimePercent(runtimeLoaded(), discovered())}% running</span>
          </header>
          <div class="system-funnel" role="img" aria-label="Current plugin lifecycle counts">
            <For each={lifecycleStages()}>
              {(stage) => (
                <UiTooltip
                  label={`${stage.label}: ${displayValue(stage.value)} in the current Core projection.`}
                >
                  {(descriptionId) => (
                    <div
                      class="system-funnel__row"
                      data-tone={stage.tone}
                      tabIndex={0}
                      aria-describedby={descriptionId}
                    >
                      <span>{stage.label}</span>
                      <div class="system-funnel__track" aria-hidden="true">
                        <i style={{ width: `${ratio(stage.value, discovered())}%` }} />
                      </div>
                      <strong>{displayValue(stage.value)}</strong>
                    </div>
                  )}
                </UiTooltip>
              )}
            </For>
          </div>
        </section>

        <section class="system-chart" aria-labelledby="composition-chart-title">
          <header>
            <div>
              <p class="system-chart__eyebrow">Configuration surface</p>
              <h3 id="composition-chart-title">Published contracts</h3>
            </div>
            <span>live catalog</span>
          </header>
          <div class="system-composition-chart">
            <CompositionDatum
              label="Settings schemas"
              value={schemaCount()}
              maximum={Math.max(schemaCount() ?? 0, profileCount() ?? 0, 1)}
              detail="Schemas exposed by active plugins for provider and plugin configuration."
            />
            <CompositionDatum
              label="Capability profiles"
              value={profileCount()}
              maximum={Math.max(schemaCount() ?? 0, profileCount() ?? 0, 1)}
              detail="Semantic capability profiles declared by plugins, distinct from saved user compositions."
            />
          </div>
        </section>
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
      <div class="system-note">
        Browser state is a disposable projection. Reloading Core state reads
        lifecycle and settings state back from the current process.
      </div>
    </>
  );
}

function Metric(props: {
  label: string;
  value: number | undefined;
  detail: string;
}) {
  return (
    <UiTooltip label={props.detail}>
      {(descriptionId) => (
        <div
          class="system-metric"
          tabIndex={0}
          aria-describedby={descriptionId}
        >
          <strong>{displayValue(props.value)}</strong>
          <span>{props.label}</span>
          <i aria-hidden="true" />
        </div>
      )}
    </UiTooltip>
  );
}

function CompositionDatum(props: {
  label: string;
  value: number | undefined;
  maximum: number;
  detail: string;
}) {
  return (
    <UiTooltip label={props.detail}>
      {(descriptionId) => (
        <div
          class="system-composition-datum"
          tabIndex={0}
          aria-describedby={descriptionId}
        >
          <div>
            <span>{props.label}</span>
            <strong>{displayValue(props.value)}</strong>
          </div>
          <svg viewBox="0 0 120 22" role="img" aria-label={`${props.label}: ${displayValue(props.value)}`}>
            <rect x="1" y="7" width="118" height="8" rx="4" class="system-chart__track" />
            <rect
              x="1"
              y="7"
              width={Math.max(0, Math.min(118, ((props.value ?? 0) / props.maximum) * 118))}
              height="8"
              rx="4"
              class="system-chart__value"
            />
          </svg>
        </div>
      )}
    </UiTooltip>
  );
}

function countInventory(
  inventory: PluginInventory | undefined,
  field: "installed" | "activated" | "runtimeLoaded",
): number | undefined {
  return inventory?.entries.filter((entry) => entry[field] === true).length;
}

function displayValue(value: number | undefined): number | string {
  return value ?? "—";
}

function ratio(value: number | undefined, maximum: number | undefined): number {
  if (value === undefined || maximum === undefined || maximum <= 0) return 0;
  return Math.max(3, Math.min(100, (value / maximum) * 100));
}

function runtimePercent(
  runtimeLoaded: number | undefined,
  discovered: number | undefined,
): number {
  if (runtimeLoaded === undefined || discovered === undefined || discovered <= 0) {
    return 0;
  }
  return Math.round((runtimeLoaded / discovered) * 100);
}

function OverviewError(props: { message: string }) {
  return (
    <p class="system-error" role="alert">
      {props.message}
    </p>
  );
}
