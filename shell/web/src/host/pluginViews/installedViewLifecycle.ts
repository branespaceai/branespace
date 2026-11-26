import { createSignal } from "solid-js";

import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type {
  PluginViewOperations,
  PluginViewTypeDescriptor,
} from "../../contracts/plugins/pluginViews";
import { DomainRecordPresentationHost } from "../recordPresentations/domainRecordPresentationHost";
import type { PluginWorkspaceViewInstance } from "./PluginWorkspaceView";
import type { LiveAppDocument } from "../workspace/appAgent/liveAppDocument";
import { PluginOperationHost } from "./pluginOperationHost";
import {
  SandboxedPluginViewController,
  type SandboxedPluginPresentationGateway,
} from "./sandboxedPluginView";

interface InstalledViewLifecycleOptions {
  readonly pluginViews: () => PluginViewOperations | undefined;
  readonly domainRecords: () => DomainRecordOperations | undefined;
  readonly pluginName?: (pluginId: string) => string | undefined;
  readonly safeMode: () => boolean;
  readonly onRecordsChanged: () => void;
  readonly onAgentConversation?: (instanceId: string, document: LiveAppDocument) => void;
}

export type InstalledViewOpenResult =
  | { readonly kind: "opened"; readonly instanceId: string }
  | { readonly kind: "unavailable" };

export interface InstalledViewClosed {
  readonly kind: "closed";
  readonly instanceId: string;
}

const PLUGIN_VIEW_CATALOG_REFRESH_MS = 5_000;

/** Disposable installed-view consent and resources; workspace navigation stays with its caller. */
export function createInstalledViewLifecycle(options: InstalledViewLifecycleOptions) {
  const [pluginViewCatalog, setPluginViewCatalog] = createSignal<
    readonly PluginViewTypeDescriptor[]
  >([]);
  const [pluginViewCatalogLoading, setPluginViewCatalogLoading] = createSignal(false);
  const [pluginViewCatalogError, setPluginViewCatalogError] = createSignal<string>();
  const [pluginViewInstances, setPluginViewInstances] = createSignal<
    ReadonlyMap<string, PluginWorkspaceViewInstance>
  >(new Map());
  const pluginViewControllers = new Map<string, SandboxedPluginViewController>();
  const pluginViewMountTargets = new Map<string, HTMLDivElement>();
  const retryControllers = new Map<string, AbortController>();
  let pluginViewCatalogController: AbortController | undefined;
  let pluginViewCatalogTimer: number | undefined;
  let pluginRecordPresentationHost: DomainRecordPresentationHost | undefined;
  let previousPluginViews = options.pluginViews();
  let destroyed = false;
  const [pendingRevision, setPendingRevision] = createSignal(0);
  const operationHost = new PluginOperationHost({
    authority: options.pluginViews,
    onPendingChanged: () => setPendingRevision((value) => value + 1),
  });

  const pluginPresentations: SandboxedPluginPresentationGateway = {
    async presentCreate(reference, signal) {
      return pluginRecordPresentationHost?.presentCreate(
        reference,
        undefined,
        signal,
      ) ?? "unavailable";
    },
    async presentUpdate(reference, recordId, signal) {
      return pluginRecordPresentationHost?.presentUpdate(
        reference,
        recordId,
        undefined,
        signal,
      ) ?? "unavailable";
    },
    async presentDelete(reference, recordId, signal) {
      return pluginRecordPresentationHost?.presentDelete(
        reference,
        recordId,
        undefined,
        signal,
      ) ?? "unavailable";
    },
  };

  function stopPluginViewCatalogRefresh(): void {
    pluginViewCatalogController?.abort();
    pluginViewCatalogController = undefined;
    if (pluginViewCatalogTimer !== undefined) {
      window.clearTimeout(pluginViewCatalogTimer);
      pluginViewCatalogTimer = undefined;
    }
  }

  function schedulePluginViewCatalogRefresh(): void {
    if (
      destroyed ||
      options.safeMode() ||
      options.pluginViews() === undefined ||
      pluginViewInstances().size === 0 ||
      pluginViewCatalogTimer !== undefined
    ) {
      return;
    }
    pluginViewCatalogTimer = window.setTimeout(() => {
      pluginViewCatalogTimer = undefined;
      void refreshPluginViewCatalog();
    }, PLUGIN_VIEW_CATALOG_REFRESH_MS);
  }

  async function refreshPluginViewCatalog(): Promise<void> {
    const operations = options.pluginViews();
    if (destroyed || options.safeMode() || operations === undefined) {
      setPluginViewCatalog([]);
      setPluginViewCatalogError(undefined);
      return;
    }
    pluginViewCatalogController?.abort();
    const controller = new AbortController();
    pluginViewCatalogController = controller;
    setPluginViewCatalogLoading(true);
    setPluginViewCatalogError(undefined);
    try {
      const response = await operations.listPluginViewTypes({
        signal: controller.signal,
      });
      if (
        destroyed ||
        controller.signal.aborted ||
        pluginViewCatalogController !== controller ||
        options.pluginViews() !== operations
      ) {
        return;
      }
      setPluginViewCatalog(response.viewTypes);
      reconcilePluginViewCatalog(response.viewTypes);
    } catch {
      if (!controller.signal.aborted && !destroyed) {
        setPluginViewCatalog([]);
        setPluginViewCatalogError(
          "Installed app views could not be read from Core.",
        );
      }
    } finally {
      if (pluginViewCatalogController === controller) {
        pluginViewCatalogController = undefined;
        setPluginViewCatalogLoading(false);
      }
      schedulePluginViewCatalogRefresh();
    }
  }

  function reconcilePluginViewCatalog(
    currentViews: readonly PluginViewTypeDescriptor[],
  ): void {
    operationHost.reconcile(currentViews);
    for (const instance of pluginViewInstances().values()) {
      const current = currentViews.find(
        (candidate) =>
          candidate.declaringPluginId === instance.view.declaringPluginId &&
          candidate.viewTypeId === instance.view.viewTypeId,
      );
      if (
        current === undefined ||
        !samePluginViewCoordinate(current, instance.view)
      ) {
        failPluginView(
          instance.id,
          "This installed view release is no longer current. Close it and choose the current release from + View.",
        );
      }
    }
  }

  function openConsent(view: PluginViewTypeDescriptor): InstalledViewOpenResult {
    if (
      destroyed ||
      options.safeMode() ||
      options.pluginViews() === undefined ||
      (view.recordAccess.length > 0 && options.domainRecords() === undefined)
    ) {
      return { kind: "unavailable" };
    }
    const id = `installed-view-${crypto.randomUUID()}`;
    setPluginViewInstances((current) => {
      const next = new Map(current);
      next.set(id, { id, view, state: "consent" });
      return next;
    });
    schedulePluginViewCatalogRefresh();
    return { kind: "opened", instanceId: id };
  }

  async function authorizePluginView(instanceId: string): Promise<void> {
    const instance = pluginViewInstances().get(instanceId);
    const pluginViews = options.pluginViews();
    const domainRecords = options.domainRecords();
    const mountTarget = pluginViewMountTargets.get(instanceId);
    if (
      destroyed ||
      options.safeMode() ||
      instance?.state !== "consent" ||
      pluginViews === undefined ||
      (instance.view.recordAccess.length > 0 && domainRecords === undefined) ||
      mountTarget === undefined ||
      (instance.view.recordAccess.length > 0 && pluginRecordPresentationHost === undefined)
    ) {
      failPluginView(
        instanceId,
        "The exact installed view could not be authorized in the current Shell.",
      );
      return;
    }
    updatePluginViewInstance(instanceId, { state: "loading", error: undefined });
    const controller = new SandboxedPluginViewController({
      view: instance.view,
      pluginViews,
      domainRecords,
      presentations: pluginPresentations,
      operations: operationHost.forView(instance.view),
      onAgentDocument: (document) => {
        if (pluginViewControllers.get(instanceId) === controller) updatePluginViewInstance(instanceId, { document });
      },
      onAgentConversation: document => {
        if (pluginViewControllers.get(instanceId) === controller) options.onAgentConversation?.(instanceId, document);
      },
      onTerminated: (message) => failPluginView(instanceId, message),
    });
    pluginViewControllers.set(instanceId, controller);
    try {
      await controller.mount(mountTarget);
      if (
        destroyed ||
        pluginViewControllers.get(instanceId) !== controller
      ) {
        controller.dispose();
        return;
      }
      updatePluginViewInstance(instanceId, {
        state: "mounted",
        error: undefined,
      });
    } catch (error) {
      if (pluginViewControllers.get(instanceId) === controller) {
        failPluginView(
          instanceId,
          error instanceof Error
            ? error.message
            : "The installed view could not be opened.",
        );
      }
    }
  }

  function updatePluginViewInstance(
    instanceId: string,
    update: Partial<Pick<PluginWorkspaceViewInstance, "state" | "error" | "document">>,
  ): void {
    setPluginViewInstances((current) => {
      const instance = current.get(instanceId);
      if (instance === undefined) return current;
      const next = new Map(current);
      next.set(instanceId, { ...instance, ...update });
      return next;
    });
  }

  function failPluginView(instanceId: string, message: string): void {
    const instance = pluginViewInstances().get(instanceId);
    if (instance === undefined) return;
    retryControllers.get(instanceId)?.abort();
    retryControllers.delete(instanceId);
    const controller = pluginViewControllers.get(instanceId);
    pluginViewControllers.delete(instanceId);
    controller?.dispose();
    updatePluginViewInstance(instanceId, { state: "failed", error: message, document: undefined });
  }

  function close(instanceId: string): InstalledViewClosed | undefined {
    if (!pluginViewInstances().has(instanceId)) return undefined;
    retryControllers.get(instanceId)?.abort();
    retryControllers.delete(instanceId);
    pluginViewControllers.get(instanceId)?.dispose();
    pluginViewControllers.delete(instanceId);
    pluginViewMountTargets.delete(instanceId);
    setPluginViewInstances((current) => {
      const next = new Map(current);
      next.delete(instanceId);
      return next;
    });
    schedulePluginViewCatalogRefresh();
    return { kind: "closed", instanceId };
  }

  function closeAll(): readonly string[] {
    for (const controller of retryControllers.values()) controller.abort();
    retryControllers.clear();
    stopPluginViewCatalogRefresh();
    for (const controller of pluginViewControllers.values()) controller.dispose();
    pluginViewControllers.clear();
    pluginViewMountTargets.clear();
    const closedIds = [...pluginViewInstances().keys()];
    setPluginViewInstances(new Map());
    return closedIds;
  }

  function suspendPrivilegedPluginViews(): void {
    for (const controller of retryControllers.values()) controller.abort();
    retryControllers.clear();
    stopPluginViewCatalogRefresh();
    for (const controller of pluginViewControllers.values()) {
      controller.dispose();
    }
    pluginViewControllers.clear();
    setPluginViewInstances((current) => {
      const next = new Map(current);
      for (const [instanceId, instance] of current) {
        next.set(instanceId, {
          ...instance,
          state: "consent",
          document: undefined,
          error: undefined,
        });
      }
      return next;
    });
  }

  function operationsChanged(): readonly string[] {
    const operations = options.pluginViews();
    if (operations === previousPluginViews) return [];
    stopPluginViewCatalogRefresh();
    setPluginViewCatalog([]);
    setPluginViewCatalogError(undefined);
    const closedIds = previousPluginViews === undefined ? [] : closeAll();
    previousPluginViews = operations;
    operationHost.clear();
    return closedIds;
  }

  function mountPresentations(toolbar: HTMLDivElement): void {
    if (destroyed || pluginRecordPresentationHost !== undefined) return;
    pluginRecordPresentationHost = new DomainRecordPresentationHost({
      toolbar,
      overlayOwner: document.body,
      operations: options.domainRecords,
      pluginName: options.pluginName,
      onRecordsChanged: () => {
        options.onRecordsChanged();
        void pluginRecordPresentationHost?.refreshCatalog();
      },
    });
  }

  function dispose(): void {
    if (destroyed) return;
    destroyed = true;
    closeAll();
    operationHost.clear();
    pluginRecordPresentationHost?.dispose();
    pluginRecordPresentationHost = undefined;
  }

  return {
    catalog: pluginViewCatalog,
    catalogLoading: pluginViewCatalogLoading,
    catalogError: pluginViewCatalogError,
    instances: pluginViewInstances,
    pending(view: PluginViewTypeDescriptor) { pendingRevision(); return operationHost.pending(view); },
    async retry(instanceId: string, key: string) {
      const instance = pluginViewInstances().get(instanceId);
      if (options.safeMode() || instance?.state !== "mounted") return;
      if (retryControllers.has(instanceId)) return;
      const controller = new AbortController();
      retryControllers.set(instanceId, controller);
      const timer = window.setTimeout(() => controller.abort(), 30 * 60_000);
      // This is an explicit host action using the retained provider-private id.
      try { return await operationHost.retry(instance.view, key, controller.signal); }
      finally { window.clearTimeout(timer); retryControllers.delete(instanceId); }
    },
    openConsent,
    authorize: authorizePluginView,
    close,
    closeAll,
    suspend: suspendPrivilegedPluginViews,
    refreshCatalog: refreshPluginViewCatalog,
    operationsChanged,
    mountPresentations,
    refreshPresentations: () => pluginRecordPresentationHost?.refreshCatalog(),
    setMountTarget(instanceId: string, target: HTMLDivElement | undefined): void {
      if (target === undefined) pluginViewMountTargets.delete(instanceId);
      else pluginViewMountTargets.set(instanceId, target);
    },
    dispose,
  };
}
