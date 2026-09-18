import { createSignal } from "solid-js";

import { samePluginViewCoordinate } from "../../bridge/plugins/pluginViewClient";
import type { DomainRecordOperations } from "../../contracts/records/domainRecords";
import type {
  PluginViewOperations,
  PluginViewTypeDescriptor,
} from "../../contracts/plugins/pluginViews";
import { DomainRecordPresentationHost } from "../../modules/spatial/records/domainRecordPresentationHost";
import type { PluginWorkspaceViewInstance } from "./PluginWorkspaceView";
import {
  SandboxedPluginViewController,
  type SandboxedPluginPresentationGateway,
} from "./sandboxedPluginView";

interface InstalledViewLifecycleOptions {
  readonly pluginViews: () => PluginViewOperations | undefined;
  readonly domainRecords: () => DomainRecordOperations | undefined;
  readonly safeMode: () => boolean;
  readonly onRecordsChanged: () => void;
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
  let pluginViewCatalogController: AbortController | undefined;
  let pluginViewCatalogTimer: number | undefined;
  let pluginRecordPresentationHost: DomainRecordPresentationHost | undefined;
  let previousPluginViews = options.pluginViews();
  let destroyed = false;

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
      options.domainRecords() === undefined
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
      domainRecords === undefined ||
      mountTarget === undefined ||
      pluginRecordPresentationHost === undefined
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
    update: Pick<PluginWorkspaceViewInstance, "state" | "error">,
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
    const controller = pluginViewControllers.get(instanceId);
    pluginViewControllers.delete(instanceId);
    controller?.dispose();
    updatePluginViewInstance(instanceId, { state: "failed", error: message });
  }

  function close(instanceId: string): InstalledViewClosed | undefined {
    if (!pluginViewInstances().has(instanceId)) return undefined;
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
    stopPluginViewCatalogRefresh();
    for (const controller of pluginViewControllers.values()) controller.dispose();
    pluginViewControllers.clear();
    pluginViewMountTargets.clear();
    const closedIds = [...pluginViewInstances().keys()];
    setPluginViewInstances(new Map());
    return closedIds;
  }

  function suspendPrivilegedPluginViews(): void {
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
    return closedIds;
  }

  function mountPresentations(toolbar: HTMLDivElement): void {
    if (destroyed || pluginRecordPresentationHost !== undefined) return;
    pluginRecordPresentationHost = new DomainRecordPresentationHost({
      toolbar,
      overlayOwner: document.body,
      operations: options.domainRecords,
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
    pluginRecordPresentationHost?.dispose();
    pluginRecordPresentationHost = undefined;
  }

  return {
    catalog: pluginViewCatalog,
    catalogLoading: pluginViewCatalogLoading,
    catalogError: pluginViewCatalogError,
    instances: pluginViewInstances,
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
