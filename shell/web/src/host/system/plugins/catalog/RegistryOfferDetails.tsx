import { Button, DialogWindow } from "@brane-uikit";
import { For, Show, createMemo, createSignal } from "solid-js";
import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import type { PluginRegistryOperations } from "../../../../contracts/plugins/pluginRegistry";
import { RegistryRootReview } from "../registries/RegistryPresentation";
import { createRegistryManagerController } from "../registries/registryManagerController";
import { RegistryPluginDetailsDialog, type PluginCatalogDetail } from "../manager/PluginDetailsDialog";
import type { PluginOffer } from "./pluginRegistryOffers";

export function RegistryOfferDetails(props: {
  offer: PluginOffer;
  operations?: PluginRegistryOperations;
  inventory?: PluginInventory;
  onReady(plugin: PluginLifecycleProjection): void;
  canInstall(detail: PluginCatalogDetail): boolean;
  onInstalled(id: string): void;
  onClose(): void;
}) {
  const [sourceId, setSourceId] = createSignal(props.offer.releases.length === 1 ? props.offer.releases[0].source.sourceId : undefined);
  const manager = createRegistryManagerController({
    get operations() { return props.operations; }, context: "system",
    get inventory() { return props.inventory; }, onInstalled: props.onInstalled, onReady: props.onReady,
  });
  const release = createMemo(() => props.offer.releases.find(row => row.source.sourceId === sourceId()));
  const current = createMemo(() => manager.sources().find(source => source.enabled && source.status === "active" &&
    source.sourceId === release()?.source.sourceId && source.identityDigest === release()?.source.identityDigest));
  return <Show when={release()} fallback={
    <DialogWindow size="small" title="Choose an install source" closeLabel="Close plugin details" onClose={props.onClose}>
      <p>These registries publish separate releases for {props.offer.pluginId}. Choose the source you want to review.</p>
      <For each={props.offer.releases}>{row =>
        <p><Button onClick={() => setSourceId(row.source.sourceId)}>{row.source.displayName} · {row.item.displayName} v{row.item.currentVersion}</Button> {row.source.baseUrl}</p>
      }</For>
    </DialogWindow>
  }>{row =>
    <RegistryPluginDetailsDialog detail={{ item: row().item, source: current() ?? row().source }}
      busy={manager.busy()} status={manager.status()}
      error={manager.error() ?? (!manager.loadingSources() && !current() ? "This registry is unavailable or disabled. Refresh Plugins to check its releases." : undefined)}
      onInstall={current() && props.canInstall(row()) && manager.canInstall() && props.operations?.acquireRegistryPlugin ? () => {
        const source = current();
        if (source && props.canInstall(row())) void manager.installCatalogPlugin(source, row().item);
      } : undefined}
      onClose={() => { if (!manager.busy()) props.onClose(); }}>
      <Show when={props.operations && manager.canInstall() && current()}>{source => <RegistryRootReview manager={manager} source={source()} />}</Show>
    </RegistryPluginDetailsDialog>
  }</Show>;
}
