import { For, Show, createEffect, createMemo, createSignal, onCleanup, onMount, untrack } from "solid-js";
import { Portal } from "solid-js/web";
import { fetchActivatedSettingsCatalog } from "../../../bridge/plugins/pluginSystemClient";
import type { DefaultConnectionCredentialOperations } from "../../../contracts/connections/defaultConnectionCredential";
import type { JsonValue, PluginSettingsOperations } from "../../../contracts/plugins/pluginSettings";
import type { PluginViewOperations } from "../../../contracts/plugins/pluginViews";
import type { DomainRecordOperations } from "../../../contracts/records/domainRecords";
import { createInstalledViewLifecycle } from "../../pluginViews/installedViewLifecycle";
import { PluginWorkspaceViewPane } from "../../pluginViews/PluginWorkspaceView";
import type { ActivatedSettingsCatalog, PluginInventory, PluginLifecycleProjection } from "../../../contracts/plugins/pluginSystem";
import { ModuleCredentialForm } from "./ModuleCredentialForm";
import { ModuleSettingsForm } from "./ModuleSettingsForm";
import { moduleDeadline } from "./moduleDeadline";
import "./module-settings.css";

interface OpenModule {
  readonly plugin: PluginLifecycleProjection;
  readonly coordinate: string;
  readonly controller: AbortController;
}

export function DeclaredModuleHost(props: {
  inventory: PluginInventory | undefined;
  inventoryError?: string;
  inventoryLoading: boolean;
  safeMode: boolean;
  settings: PluginSettingsOperations | undefined;
  credentials: DefaultConnectionCredentialOperations | undefined;
  pluginViews?: PluginViewOperations;
  domainRecords?: DomainRecordOperations;
  onOpenConnections(): void;
  onRequestCloseMenu(): void;
  onRequestRestoreFocus(): void;
}) {
  const [catalog, setCatalog] = createSignal<ActivatedSettingsCatalog>();
  const [catalogError, setCatalogError] = createSignal<string>();
  const [loading, setLoading] = createSignal(false);
  const [opened, setOpened] = createSignal<OpenModule>();
  const installedViews = createInstalledViewLifecycle({
    pluginViews: () => props.pluginViews, domainRecords: () => props.domainRecords,
    safeMode: () => props.safeMode, onRecordsChanged: () => {},
  });
  onMount(() => installedViews.mountPresentations(document.createElement("div")));
  createEffect(() => {
    props.pluginViews;
    inventoryCoordinate();
    untrack(() => { installedViews.operationsChanged(); void installedViews.refreshCatalog(); });
  });
  onCleanup(() => installedViews.dispose());
  let dialog: HTMLDialogElement | undefined;
  const inventoryCoordinate = createMemo(() => JSON.stringify([
    props.inventory?.runtimeGenerationId,
    props.inventory?.activatedRuntimeIdentities,
    props.inventory?.entries.map((entry) => [entry.pluginId, entry.activated, entry.enabled, entry.runtimeLoaded]),
  ]));
  const current = () => !props.inventoryError &&
    props.inventory?.runtimeStarted === true &&
    props.inventory.lifecycleError === null && props.inventory.activationError === null &&
    props.inventory.runtimeLifecycleError === null && props.inventory.runtimeActivationError === null;
  const entries = createMemo(() => current() && catalog()?.lifecycleError === null && catalog()?.activationError === null
    ? props.inventory!.entries.filter((entry) => ready(entry) && (
      catalog()!.schemas.some((schema) => schema.pluginId === entry.pluginId && hasSettings(schema.schema)) ||
      catalog()!.connectionTypes.some((type) => type.pluginId === entry.pluginId) ||
      installedViews.catalog().some((view) => view.declaringPluginId === entry.pluginId && view.placement === "system.module")
    )) : []);

  createEffect(() => {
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
    if (!selected) return;
    if (props.safeMode || !current() || selected.coordinate !== inventoryCoordinate() ||
      !entries().some((entry) => entry.pluginId === selected.plugin.pluginId)) close(false);
    onCleanup(() => {
      if (settings !== props.settings || credentials !== props.credentials) close(false);
    });
  });
  onCleanup(() => { opened()?.controller.abort(); });

  function close(restoreFocus = true) {
    installedViews.closeAll();
    opened()?.controller.abort();
    setOpened(undefined);
    if (dialog?.open && typeof dialog.close === "function") dialog.close();
    else dialog?.removeAttribute("open");
    if (restoreFocus) props.onRequestRestoreFocus();
  }
  function open(plugin: PluginLifecycleProjection) {
    if (props.safeMode || props.inventoryLoading || !current()) return;
    close(false);
    setOpened({ plugin, coordinate: inventoryCoordinate(), controller: new AbortController() });
    props.onRequestCloseMenu();
    if (typeof dialog?.showModal === "function") dialog.showModal();
    else dialog?.setAttribute("open", "");
  }

  return <>
    <Show when={loading()}><p class="system-menu__module-status">Reading module settings…</p></Show>
    <Show when={catalogError()}>{(error) => <p class="system-menu__module-status" role="status">{error()}</p>}</Show>
    <For each={entries()}>{(plugin) => <div class="system-menu__module-entry">
      <button type="button" aria-haspopup="dialog" disabled={props.safeMode || props.inventoryLoading || (!props.settings && !props.credentials && !props.pluginViews)} onClick={() => open(plugin)}>{plugin.name}</button>
    </div>}</For>
    <Portal mount={document.body}>
      <dialog class="system-module-dialog" aria-label={opened()?.plugin.name ?? "Module settings"} ref={dialog}
        onCancel={(event) => { event.preventDefault(); close(); }}
        onClick={(event) => { if (event.target === event.currentTarget) close(); }}>
        <div class="system-module-dialog__surface">
          <header class="system-module-dialog__header"><h2>{opened()?.plugin.name}</h2>
            <button class="system-module-dialog__close" type="button" aria-label="Close module settings" autofocus onClick={() => close()}>×</button>
          </header>
          <div class="system-module-dialog__body">
            <Show when={opened()} keyed>{(selected) => {
              const schema = () => catalog()?.schemas.find((item) => item.pluginId === selected.plugin.pluginId && hasSettings(item.schema));
              const connections = () => catalog()?.connectionTypes.filter((item) => item.pluginId === selected.plugin.pluginId) ?? [];
              return <div class="module-settings">
                <For each={installedViews.catalog().filter((view) => view.declaringPluginId === selected.plugin.pluginId && view.placement === "system.module")}>
                  {(view) => <button class="ui-action" type="button" onClick={() => {
                    installedViews.closeAll(); installedViews.openConsent(view);
                  }}>Open {view.title}</button>}
                </For>
                <For each={[...installedViews.instances().keys()]}>{(id) => {
                  const instance = () => installedViews.instances().get(id)!;
                  return <PluginWorkspaceViewPane
                    instance={instance()} active={true} pending={installedViews.pending(instance().view)}
                    onRetry={(key) => void installedViews.retry(id, key)}
                    onAuthorize={() => void installedViews.authorize(id)}
                    onClose={() => installedViews.close(id)}
                    onMountTarget={(target) => installedViews.setMountTarget(id, target)}
                  />;
                }}</For>
                <Show when={schema() && props.settings}>{(operations) => <ModuleSettingsForm
                  pluginId={selected.plugin.pluginId} schema={schema()!.schema} operations={operations()} signal={selected.controller.signal} />}</Show>
                <For each={connections()}>{(connection) => <>
                  <Show when={props.credentials}><For each={connection.secretRequirements.filter((item) => item.required)}>{(requirement) =>
                    <ModuleCredentialForm connection={connection} requirement={requirement} operations={props.credentials!} signal={selected.controller.signal} />
                  }</For></Show>
                </>}</For>
                <Show when={connections().length > 0}><button class="ui-action" type="button" onClick={() => {
                  close(false); props.onOpenConnections();
                }}>Manage connections and required fields</button></Show>
              </div>;
            }}</Show>
          </div>
        </div>
      </dialog>
    </Portal>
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
