import type { IndexingController } from "../../indexing/controller";
import { Button, DropdownMenu } from "@brane-uikit";
import { type JSX, For, Show, createEffect, createMemo, createSignal, onCleanup, onMount, untrack } from "solid-js";
import { fetchActivatedSettingsCatalog } from "../../../bridge/plugins/pluginSystemClient";
import type { DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { JsonValue, PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import type { ChannelModule, ChannelSetupCatalog, ChannelSetupOperations } from "../../../contracts/channels/channelSetup";
import { ChannelSetupPanel } from "../channels/ChannelSetupPanel";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import { createInstalledViewLifecycle } from "../../pluginViews/installedViewLifecycle";
import { PluginModuleViewDialog } from "../../pluginViews/PluginWorkspaceView";
import type { ActivatedSettingsCatalog, PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { ModuleSettingsDialog } from "./ModuleSettingsDialog";
import type { CapabilityModelOptionsOperations } from "../../ui/CapabilityModelSelector";
import { moduleDeadline } from "./moduleDeadline";
import "./module-settings.css";

export interface DeclaredModuleOpenRequest {
  readonly id: number;
  readonly pluginId: string;
}

interface OpenModule {
  readonly plugin: PluginLifecycleProjection;
  readonly coordinate: string;
  readonly controller: AbortController;
}

export function DeclaredModuleHost(props: {
  indexing?: IndexingController;
  menuOpen?: boolean;
  /** Render only the menu entries inside the dropdown's disposable portal. */
  renderMenu: (items: () => JSX.Element, empty: () => boolean) => JSX.Element;
  moduleRequest?: DeclaredModuleOpenRequest;
  onModuleRequestUnavailable?: (pluginId: string) => void;
  inventory: PluginInventory | undefined;
  inventoryError?: string;
  inventoryLoading: boolean;
  safeMode: boolean;
  settings: PluginSettingsOperations | undefined;
  modelOptions?: CapabilityModelOptionsOperations;
  credentials: DefaultConnectionCredentialOperations | undefined;
  pluginViews?: PluginViewOperations;
  channels?: ChannelSetupOperations;
  domainRecords?: DomainRecordOperations;
  onOpenConnections(): void;
  onRequestCloseMenu(): void;
  onRequestRestoreFocus(): void;
}) {
  const [catalog, setCatalog] = createSignal<ActivatedSettingsCatalog>();
  const [catalogError, setCatalogError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [opened, setOpened] = createSignal<OpenModule>();
  const [channelCatalog, setChannelCatalog] = createSignal<ChannelSetupCatalog>();
  const [channelsLoading, setChannelsLoading] = createSignal(false);
  let previousModuleRequestId = 0;
  const observing = createMemo(() => props.menuOpen !== false || opened() !== undefined ||
    (props.moduleRequest?.id ?? 0) > previousModuleRequestId);
  const installedViews = createInstalledViewLifecycle({
    pluginViews: () => props.pluginViews, domainRecords: () => props.domainRecords,
    safeMode: () => props.safeMode, onRecordsChanged: () => {},
  });
  onMount(() => installedViews.mountPresentations(document.createElement("div")));
  createEffect(() => {
    props.pluginViews;
    inventoryCoordinate();
    const observe = observing();
    untrack(() => {
      installedViews.operationsChanged();
      if (observe) void installedViews.refreshCatalog();
    });
  });
  onCleanup(() => installedViews.dispose());
  const inventoryCoordinate = createMemo(() => JSON.stringify([
    props.inventory?.runtimeGenerationId,
    props.inventory?.activatedRuntimeIdentities,
    props.inventory?.entries.map((entry) => [entry.pluginId, entry.activated, entry.enabled, entry.runtimeLoaded]),
  ]));
  const current = () => moduleInventoryCurrent(props.inventory, props.inventoryError);
  function channelModule(pluginId: string): ChannelModule | undefined {
    const identity = props.inventory?.activatedRuntimeIdentities.find(item => item.pluginId === pluginId);
    return channelCatalog()?.modules.find(module => module.plugin_id === pluginId &&
      module.manifest_digest === identity?.manifestDigest && module.runtime_revision === identity?.runtimeArtifactRevision);
  }
  const entries = createMemo(() => current() && catalog()?.lifecycleError === null && catalog()?.activationError === null
    ? props.inventory!.entries.filter((entry) => ready(entry) && (
      catalog()!.schemas.some((schema) => schema.pluginId === entry.pluginId && hasSettings(schema.schema)) ||
      (props.indexing?.forOwner(entry.pluginId).length ?? 0) > 0 ||
      catalog()!.connectionTypes.some((type) => type.pluginId === entry.pluginId) ||
      channelModule(entry.pluginId) !== undefined ||
      installedViews.catalog().some((view) => view.declaringPluginId === entry.pluginId && view.placement === "system.module")
    )) : []);

  createEffect(() => {
    if (!observing()) return;
    inventoryCoordinate();
    const operations = props.channels;
    const controller = new AbortController();
    const execution = moduleDeadline(controller.signal);
    setChannelCatalog(undefined);
    setChannelsLoading(!!operations);
    if (operations) void operations.listChannelSetup({ signal: execution.signal }).then(value => {
      if (!controller.signal.aborted) setChannelCatalog(value);
    }).catch(() => {}).finally(() => {
      execution.dispose();
      if (!controller.signal.aborted) setChannelsLoading(false);
    });
    onCleanup(() => { controller.abort(); execution.dispose(); });
  });

  createEffect(() => {
    if (!observing()) return;
    inventoryCoordinate();
    const controller = new AbortController();
    const execution = moduleDeadline(controller.signal);
    setCatalog(undefined);
    setCatalogError(undefined);
    setLoading(true);
    void fetchActivatedSettingsCatalog({ signal: execution.signal }).then((value) => {
      if (!controller.signal.aborted) setCatalog(value);
    }).catch(() => {
      if (!controller.signal.aborted) setCatalogError("Module declarations are unavailable.");
    }).finally(() => {
      execution.dispose();
      if (!controller.signal.aborted) setLoading(false);
    });
    onCleanup(() => { controller.abort(); execution.dispose(); });
  });

  createEffect(() => {
    const selected = opened();
    // A new authority object is a new session; retained forms never cross it.
    const settings = props.settings;
    const credentials = props.credentials;
    const modelOptions = props.modelOptions;
    const channels = props.channels;
    if (!selected) return;
    if (props.safeMode || !current() || selected.coordinate !== inventoryCoordinate() ||
      !entries().some((entry) => entry.pluginId === selected.plugin.pluginId)) close(false);
    onCleanup(() => {
      if (settings !== props.settings || credentials !== props.credentials || modelOptions !== props.modelOptions || channels !== props.channels) close(false);
    });
  });
  onCleanup(() => { opened()?.controller.abort(); });

  // Catalogs kept after observation stops are reset and reread when it resumes, and this effect can
  // run before that reset. Every observation starts with a settings read, so a request waits for it.
  let observedSettingsRead = false;
  createEffect(() => {
    if (!observing()) observedSettingsRead = false;
    else if (loading()) observedSettingsRead = true;
    const request = props.moduleRequest;
    if (!request || request.id === previousModuleRequestId || !observedSettingsRead || props.inventoryLoading ||
        loading() || channelsLoading() || installedViews.catalogLoading()) return;
    previousModuleRequestId = request.id;
    const plugin = entries().find((entry) => entry.pluginId === request.pluginId);
    if (!plugin || props.safeMode || (!props.settings && !props.credentials && !props.pluginViews && !props.channels)) {
      props.onModuleRequestUnavailable?.(request.pluginId);
      return;
    }
    untrack(() => open(plugin));
  });

  function close(restoreFocus = true) {
    installedViews.closeAll();
    opened()?.controller.abort();
    setOpened(undefined);
    if (restoreFocus) props.onRequestRestoreFocus();
  }
  function open(plugin: PluginLifecycleProjection) {
    if (props.safeMode || props.inventoryLoading || !current()) return;
    close(false);
    setOpened({ plugin, coordinate: inventoryCoordinate(), controller: new AbortController() });
    props.onRequestCloseMenu();
  }

  return <>
    {props.renderMenu(() => <>
    <Show when={loading()}><p class="system-menu__module-status">Reading module settings…</p></Show>
    <Show when={catalogError()}>{(error) => <p class="system-menu__module-status" role="status">{error()}</p>}</Show>
    <For each={entries()}>{(plugin) => <DropdownMenu.Item class="br-menu-item" aria-haspopup="dialog"
      disabled={props.safeMode || props.inventoryLoading || (!props.settings && !props.credentials && !props.pluginViews && !props.channels)}
      onSelect={() => open(plugin)}>{plugin.name}</DropdownMenu.Item>}</For>
    </>, () => !loading() && !catalogError() && entries().length === 0)}
    <Show when={opened()} keyed>{(selected) => {
      const schema = () => catalog()?.schemas.find((item) => item.pluginId === selected.plugin.pluginId && hasSettings(item.schema));
      const connections = () => catalog()?.connectionTypes.filter((item) => item.pluginId === selected.plugin.pluginId) ?? [];
      const views = createMemo(() => new Map(installedViews.catalog()
        .filter(view => view.declaringPluginId === selected.plugin.pluginId && view.placement === "system.module")
        .map(view => [view.viewTypeId, view])));
      return <ModuleSettingsDialog title={selected.plugin.name} pluginId={selected.plugin.pluginId}
        activeManifestDigest={props.inventory?.activatedRuntimeIdentities.find(item => item.pluginId === selected.plugin.pluginId)?.manifestDigest}
        schema={schema()?.schema} connections={connections()} settings={props.settings} credentials={props.credentials}
        modelOptions={props.modelOptions} signal={selected.controller.signal} onClose={() => close()}
        onSaved={() => { void props.indexing?.refresh(); }}
        onOpenConnections={() => { close(false); props.onOpenConnections(); }}>
        <Show when={props.channels && channelModule(selected.plugin.pluginId)}>{module =>
          <ChannelSetupPanel module={module()} operations={props.channels!} signal={selected.controller.signal} />
        }</Show>
        <Show when={props.indexing?.forOwner(selected.plugin.pluginId).length}>
          <Button variant="secondary" onClick={() => props.indexing?.open(selected.plugin.pluginId)}>
            {props.indexing?.forOwner(selected.plugin.pluginId).some(item => item.needsReindex) ? "Reindexing needed" : "Reindex"}
          </Button>
        </Show>
        <For each={[...views().keys()]}>
          {viewId => <Button variant="secondary" class="ui-action" type="button" onClick={() => {
            const view = views().get(viewId);
            if (view) { installedViews.closeAll(); installedViews.openConsent(view); }
          }}>Open {views().get(viewId)?.title}</Button>}
        </For>
        <For each={[...installedViews.instances().keys()]}>{(id) => {
          const instance = () => installedViews.instances().get(id)!;
          return <PluginModuleViewDialog
            instance={instance()} pending={installedViews.pending(instance().view)}
            onRetry={(key) => void installedViews.retry(id, key)}
            onAuthorize={() => void installedViews.authorize(id)}
            onClose={() => installedViews.close(id)}
            onMountTarget={(target) => installedViews.setMountTarget(id, target)}
          />;
        }}</For>
      </ModuleSettingsDialog>;
    }}</Show>
  </>;
}

function ready(entry: PluginLifecycleProjection): boolean {
  return entry.installed === true && entry.enabled === true && entry.lifecycleState === "enabled" &&
    entry.activated && entry.runtimeLoaded && entry.runtimeState === "loaded" &&
    entry.preflightState === "eligible" && entry.preflightBlockers.length === 0;
}

function hasSettings(schema: JsonValue): boolean {
  if (schema === null || typeof schema !== "object" || Array.isArray(schema)) return false;
  const properties = (schema as Record<string, JsonValue>).properties;
  return properties !== null && typeof properties === "object" && !Array.isArray(properties) && Object.keys(properties).length > 0;
}

/** Module settings open only over an inventory Core read completely. */
function moduleInventoryCurrent(inventory: PluginInventory | undefined, inventoryError: string | undefined): boolean {
  return !inventoryError && inventory?.runtimeStarted === true &&
    inventory.lifecycleError === null && inventory.activationError === null &&
    inventory.runtimeLifecycleError === null && inventory.runtimeActivationError === null;
}

/** The rules above, shared so plugin details offer settings only where this host can open them. */
export { hasSettings as schemaHasSettings, moduleInventoryCurrent, ready as moduleSettingsReady };
