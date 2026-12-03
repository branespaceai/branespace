import { Button } from "@brane-uikit";
import { For, Show, createMemo, createUniqueId } from "solid-js";

import type { PluginRegistryOperations } from "../../../../contracts/plugins/pluginRegistry";
import type { PluginLifecycleProjection } from "../../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator } from "../../../ui/UiPrimitives";
import { RegistryCatalogDialog } from "./RegistryPresentation";
import { createRegistryManagerController } from "./registryManagerController";

/** Reading configured sources is local. Only a named source button submits the search to Core. */
export function PluginRegistryDiscovery(props: {
  operations: PluginRegistryOperations;
  query: string;
  localPlugins: readonly PluginLifecycleProjection[];
  onManageRegistries?: () => void;
}) {
  const manager = createRegistryManagerController({ operations: props.operations, context: "system" });
  const enabled = createMemo(() => manager.sources().filter((source) => source.enabled));
  const localInstalls = createMemo(() => {
    const labels = new Map<string, string>();
    for (const plugin of props.localPlugins) {
      if (plugin.installed !== true) continue;
      const version = plugin.lifecycleVersion ? ` · v${plugin.lifecycleVersion}` : "";
      labels.set(plugin.pluginId, `Installed on this device${version}`);
    }
    return labels;
  });
  const search = () => props.query.trim();
  return <section class="plugin-registry-discovery" aria-label="Registry catalog">
    <div class="plugin-discovery-bar">
      <h3>Enabled registries</h3>
      <div class="plugin-registry-discovery__actions">
        <Button type="button" variant="quiet" size="small" disabled={manager.busy()}
          onClick={() => void manager.refreshSources()}>Refresh sources</Button>
        <Show when={props.onManageRegistries}>
          <Button type="button" variant="quiet" size="small" onClick={() => props.onManageRegistries?.()}>Manage registries</Button>
        </Show>
      </div>
    </div>
    <Show when={manager.loadingSources()}><UiLoadingIndicator label="Reading configured registries…" variant="linear" /></Show>
    <Show when={!manager.dialogKind() && manager.error()}>{(error) => <UiAlert severity="error" role="alert">{error()}</UiAlert>}</Show>
    <Show when={!manager.loadingSources() && manager.listing()}>
      <Show when={enabled().length > 0} fallback={<p>No enabled registries. Add or enable a source in Registries.</p>}>
        <Show when={search()}>{(value) => <p>Search for “{value()}” in a registry.</p>}</Show>
        <ul class="plugin-registry-discovery__sources">
          <For each={enabled()}>{(source) => {
            const originId = createUniqueId();
            return <li>
              <Button type="button" variant="secondary" size="small" aria-describedby={originId} disabled={manager.busy()}
                onClick={(event) => {
                  event.currentTarget.focus();
                  manager.openCatalog(source, search());
                }}>{search() ? "Search" : "Browse"} {source.displayName}</Button>
              <span id={originId}>{source.baseUrl}{source.allowInsecureHttp ? " · Insecure HTTP allowed" : ""}</span>
            </li>;
          }}</For>
        </ul>
      </Show>
    </Show>
    <RegistryCatalogDialog manager={manager} localInstallLabels={localInstalls()} />
  </section>;
}
