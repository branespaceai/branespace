import { Button, DialogWindow } from "@brane-uikit";
import { For, Show, createMemo, createSignal, onCleanup } from "solid-js";
import type { PluginInventory, PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import type { PluginRegistryOperations, PluginRegistrySource, PluginStarterReplacement } from "../../../../contracts/plugins/pluginRegistry";
import { RegistryRootReview } from "../registries/RegistryPresentation";
import { createRegistryManagerController } from "../registries/registryManagerController";
import { RegistryPluginDetailsDialog, type PluginCatalogDetail } from "../manager/PluginDetailsDialog";
import { installedReleaseKey } from "../manager/pluginReleasePresentation";
import { sameSourceRevision, type PluginOffer } from "./pluginRegistryOffers";

export function RegistryOfferDetails(props: {
  offer: PluginOffer;
  operations?: PluginRegistryOperations;
  inventory?: PluginInventory;
  onReady(plugin: PluginLifecycleProjection): void;
  canInstall(detail: PluginCatalogDetail): boolean;
  onInstalled(id: string): void;
  onSourceChanged(previous: PluginRegistrySource, next: PluginRegistrySource): void;
  onClose(): void;
}) {
  const [sourceId, setSourceId] = createSignal(props.offer.releases.length === 1 ? props.offer.releases[0].source.sourceId : undefined);
  const installedStarter = () => props.inventory?.entries.find(plugin => plugin.pluginId === props.offer.pluginId && plugin.installed && plugin.bundledStarter);
  const starter = installedStarter();
  const release = createMemo(() => props.offer.releases.find(row => row.source.sourceId === sourceId()));
  let latest: PluginRegistrySource | undefined;
  const manager = createRegistryManagerController({
    get operations() { return props.operations; }, context: "system",
    get inventory() { return props.inventory; }, onInstalled: props.onInstalled,
    onSourceChanged(previous, next) {
      const reviewed = latest ?? release()?.source;
      if (sameSourceRevision(reviewed, previous)) latest = next;
    },
    onReady(plugin) { if (!starter || plugin.bundledStarter === false) props.onReady(plugin); },
  });
  // Keep the open review pinned. Only the next review sees our own trust and install receipts.
  onCleanup(() => {
    const original = release()?.source;
    if (original && latest) props.onSourceChanged(original, latest);
  });
  const review = createMemo(() => {
    const row = release();
    if (!row || !manager.canInstall()) return {};
    const source = manager.sources().find(s => s.enabled && s.sourceId === row.source.sourceId && s.identityDigest === row.source.identityDigest);
    if (!source) return { error: manager.loadingSources() ? undefined : "This registry is unavailable or disabled. Refresh Plugins to check its releases." };
    const available = props.canInstall(row);
    const now = installedStarter();
    let identity: PluginStarterReplacement | undefined;
    if (starter || now) {
      if (source.kind !== "official") return { error: "Only the official Branespace Registry can replace a bundled starter." };
      const state = starter?.lifecycleState;
      if (!now?.sourceDiscovered || !starter?.sourceVersion || !starter.sourceManifestDigest || !starter.lifecycleVersion ||
          (state !== "installed" && state !== "enabled" && state !== "disabled") || installedReleaseKey(now) !== installedReleaseKey(starter) ||
          (source.revision !== row.source.revision && source.revision !== manager.confirmedRevision())) {
        return { error: "The installed release or registry changed. Refresh Plugins and review the release again." };
      }
      if (!available) return { error: "This registry release is unavailable for replacement. Refresh Plugins and review the current releases." };
      identity = { expectedSourceVersion: starter.sourceVersion, expectedSourceManifestDigest: starter.sourceManifestDigest,
        expectedLifecycleVersion: starter.lifecycleVersion, expectedLifecycleState: state };
    }
    return { source, identity, installable: available && !!props.operations?.acquireRegistryPlugin };
  });
  function install() {
    const { source, identity, installable } = review();
    const row = release();
    if (installable && source && row) void manager.installCatalogPlugin(source, row.item, identity);
  }
  return <Show when={release()} fallback={
    <DialogWindow size="small" title="Choose an install source" closeLabel="Close plugin details" onClose={props.onClose}>
      <p>These registries publish separate releases for {props.offer.pluginId}. Choose the source you want to review.</p>
      <For each={props.offer.releases}>{row =>
        <p><Button onClick={() => setSourceId(row.source.sourceId)}>{row.source.displayName} · {row.item.displayName} v{row.item.currentVersion}</Button> {row.source.baseUrl}</p>
      }</For>
    </DialogWindow>
  }>{row =>
    <RegistryPluginDetailsDialog detail={{ item: row().item, source: review().source ?? row().source }}
      starterVersion={review().identity?.expectedLifecycleVersion} busy={manager.busy()} status={manager.status()}
      error={manager.error() ?? review().error} onInstall={review().installable ? install : undefined}
      onClose={() => { if (!manager.busy()) props.onClose(); }}>
      <Show when={review().source}>{source => <RegistryRootReview manager={manager} source={source()} />}</Show>
    </RegistryPluginDetailsDialog>
  }</Show>;
}
