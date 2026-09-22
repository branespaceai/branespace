import { Button, DialogWindow, DropdownMenu } from "@brane-uikit";
import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
  type JSX,
} from "solid-js";

import { FrontendModuleCatalog } from "../../../composition/catalog";
import type {
  FrontendModuleSnapshot,
  FrontendViewSnapshot,
  ResolvedFrontendViewDescriptor,
} from "../../../composition/contracts";
import { ExtensionRegistry } from "../../../composition/extensionRegistry";
import {
  FrontendHostRegistry,
  nativeDomHost,
} from "../../../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../../../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../../../composition/moduleRuntime";
import { PresentationRegistry } from "../../../composition/presentationRegistry";
import type { BundledSystemModuleRegistration } from "../../../composition/systemModules";
import type { SystemModuleOpenRequest } from "../../../composition/systemModules";
import type {
  BundledSystemModuleHostActions,
  HostDestructiveConfirmationRequest,
} from "../../../composition/systemModules";
import { FrontendViewManager } from "../../../composition/viewManager";
import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../contracts/plugins/pluginSystem";
import { UiAlert, UiLoadingIndicator } from "../../ui/UiPrimitives";

interface SystemModuleHostProps {
  /** Keep the runtime/dialog owner alive when the menu's portal unmounts. */
  readonly renderMenu: (items: () => JSX.Element, empty: () => boolean) => JSX.Element;
  readonly registrations: readonly BundledSystemModuleRegistration[];
  readonly inventory: PluginInventory | undefined;
  readonly inventoryError: string | undefined;
  readonly inventoryLoading: boolean;
  readonly safeMode: boolean;
  readonly onRequestCloseMenu: () => void;
  readonly onRequestRestoreFocus: () => void;
  readonly moduleRequest?: SystemModuleOpenRequest;
  readonly onModuleRequestUnavailable?: () => void;
}

interface OpenSystemModule {
  readonly viewId: string;
  readonly descriptor: ResolvedFrontendViewDescriptor;
}

interface ModuleMenuEntry {
  readonly descriptor: ResolvedFrontendViewDescriptor;
  readonly visible: boolean;
  readonly ready: boolean;
  readonly reason?: string;
}

interface ActiveHostConfirmation {
  readonly id: number;
  readonly moduleId: string;
  readonly viewId: string;
  readonly request: HostDestructiveConfirmationRequest<unknown>;
  readonly requester: HTMLElement | undefined;
  readonly resolve: (result: unknown | undefined) => void;
  readonly reject: (reason: unknown) => void;
  readonly removeAbortListener: () => void;
  readonly controller?: AbortController;
  readonly executing: boolean;
  readonly hidden: boolean;
}

export function SystemModuleHost(props: SystemModuleHostProps) {
  const initialRegistrations = props.registrations;
  const catalog = new FrontendModuleCatalog(
    initialRegistrations.map(({ descriptor, createLoader }) => ({
      descriptor,
      load: createLoader(createHostActions(descriptor.id)),
    })),
  );
  const extensions = new ExtensionRegistry();
  const modules = new FrontendModuleRuntimeManager(
    catalog,
    extensions,
    new PresentationRegistry(),
    new LocalUiCommandRegistry(),
  );
  const hosts = new FrontendHostRegistry();
  const hostRegistration = hosts.register("ai.branespace.shell", nativeDomHost);
  const views = new FrontendViewManager(modules, hosts, extensions);
  const [viewSnapshots, setViewSnapshots] = createSignal(
    new Map<string, FrontendViewSnapshot>(),
  );
  const [moduleSnapshots, setModuleSnapshots] = createSignal(
    new Map<string, FrontendModuleSnapshot>(),
  );
  const [openModule, setOpenModule] = createSignal<OpenSystemModule>();
  const [lifecycleError, setLifecycleError] = createSignal<string>();
  const [hostConfirmation, setHostConfirmation] =
    createSignal<ActiveHostConfirmation>();
  let viewMount: HTMLDivElement | undefined;
  let disposed = false;
  let confirmationSequence = 0;
  let safeModeObserved = props.safeMode;
  let lifecycle = Promise.resolve();
  let previousModuleRequestId = 0;

  const menuEntries = createMemo<readonly ModuleMenuEntry[]>(() => {
    const inventory = props.inventory;
    const inventoryUnavailable =
      props.inventoryError !== undefined ||
      inventory === undefined ||
      inventory.lifecycleError !== null ||
      inventory.activationError !== null;
    const registrationByModule = new Map(
      props.registrations.map((registration) => [
        registration.descriptor.id,
        registration,
      ]),
    );
    const pluginById = new Map(
      (inventory?.entries ?? []).map((entry) => [entry.pluginId, entry]),
    );
    return catalog.listViews("system.module").map((descriptor) => {
      const dependencies =
        catalog.descriptor(descriptor.moduleId)?.backendPluginDependencies ?? [];
      const dependencyEntries = dependencies.map((pluginId) =>
        pluginById.get(pluginId),
      );
      const visible =
        !inventoryUnavailable &&
        !props.inventoryLoading &&
        inventory?.runtimeStarted === true &&
        dependencyEntries.length === dependencies.length &&
        dependencyEntries.every(
          (entry) => dependencyReadinessBlocker(entry) === undefined,
        );
      if (!visible) return { descriptor, visible: false, ready: false };
      const registration = registrationByModule.get(descriptor.moduleId);
      const reason = props.safeMode
        ? "Unavailable while the Web Shell is in safe mode."
        : registration?.authorityAvailable() !== true
          ? (registration?.authorityUnavailableReason?.() ??
            "Trusted Shell authority is unavailable.")
          : undefined;
      return {
        descriptor,
        visible: true,
        ready: reason === undefined,
        ...(reason === undefined ? {} : { reason }),
      };
    });
  });

  const visibleEntries = createMemo(() =>
    menuEntries().filter((entry) => entry.visible),
  );
  createEffect(() => {
    const request = props.moduleRequest;
    if (
      !request || request.id === previousModuleRequestId || props.inventoryLoading
    ) return;
    previousModuleRequestId = request.id;
    const entry = menuEntries().find(
      (candidate) => candidate.descriptor.moduleId === request.moduleId &&
        candidate.descriptor.id === request.contributionId,
    );
    if (entry?.ready) openSystemModule(entry);
    else props.onModuleRequestUnavailable?.();
  });
  const openSnapshot = createMemo(() => {
    const current = openModule();
    return current === undefined ? undefined : viewSnapshots().get(current.viewId);
  });
  const openModuleSnapshot = createMemo(() => {
    const current = openModule();
    return current === undefined
      ? undefined
      : moduleSnapshots().get(current.descriptor.moduleId);
  });

  onMount(() => {
    const viewSubscription = views.subscribe((snapshots) => {
      setViewSnapshots(new Map(snapshots.map((item) => [item.instance.id, item])));
    });
    const moduleSubscription = modules.subscribe((snapshots) => {
      setModuleSnapshots(new Map(snapshots.map((item) => [item.moduleId, item])));
    });
    onCleanup(() => {
      void viewSubscription.dispose();
      void moduleSubscription.dispose();
    });
  });

  createEffect(() => {
    const safeMode = props.safeMode;
    if (safeMode === safeModeObserved) return;
    safeModeObserved = safeMode;
    enqueueLifecycle(async () => {
      if (safeMode) {
        await closeOpenModule(true);
        await modules.enterSafeMode();
      } else {
        modules.leaveSafeMode();
      }
    });
  });

  createEffect(() => {
    const current = openModule();
    if (current === undefined) return;
    const availability = menuEntries().find(
      (entry) =>
        entry.descriptor.moduleId === current.descriptor.moduleId &&
        entry.descriptor.id === current.descriptor.id,
    );
    if (availability?.ready !== true) {
      const registration = props.registrations.find(
        (candidate) => candidate.descriptor.id === current.descriptor.moduleId,
      );
      if (registration?.authorityAvailable() !== true) {
        registration?.releaseRetainedState?.();
      }
      enqueueLifecycle(() => closeOpenModule(true));
    }
  });

  onCleanup(() => {
    disposed = true;
    dismissHostConfirmation(false);
    for (const registration of initialRegistrations) {
      registration.releaseRetainedState?.();
    }
    const currentMount = viewMount;
    currentMount?.replaceChildren();
    lifecycle = lifecycle
      .then(() => views.closeAll())
      .then(() => modules.disposeAll())
      .finally(() => hostRegistration.dispose());
    void lifecycle.catch(() => undefined);
  });

  function enqueueLifecycle(operation: () => Promise<void>): void {
    lifecycle = lifecycle.then(operation).catch(() => {
      if (!disposed) {
        setLifecycleError("The bundled module view could not be reconciled.");
      }
    });
  }

  function createHostActions(moduleId: string): BundledSystemModuleHostActions {
    return Object.freeze({
      requestDestructiveConfirmation<Result>(
        request: HostDestructiveConfirmationRequest<Result>,
      ): Promise<Result | undefined> {
        return requestHostConfirmation(moduleId, request);
      },
    });
  }

  function requestHostConfirmation<Result>(
    moduleId: string,
    request: HostDestructiveConfirmationRequest<Result>,
  ): Promise<Result | undefined> {
    const currentView = openModule();
    if (
      disposed ||
      request.signal?.aborted ||
      hostConfirmation() !== undefined ||
      currentView === undefined ||
      currentView.descriptor.moduleId !== moduleId ||
      !moduleReady(moduleId, currentView.descriptor.id)
    ) return Promise.resolve(undefined);
    const requester =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : undefined;
    const id = confirmationSequence + 1;
    confirmationSequence = id;
    return new Promise<Result | undefined>((resolve, reject) => {
      const onAbort = () => dismissHostConfirmation(false, id);
      request.signal?.addEventListener("abort", onAbort, { once: true });
      setHostConfirmation({
        id,
        moduleId,
        viewId: currentView.viewId,
        request: request as HostDestructiveConfirmationRequest<unknown>,
        requester,
        resolve: resolve as (result: unknown | undefined) => void,
        reject,
        removeAbortListener: () =>
          request.signal?.removeEventListener("abort", onAbort),
        executing: false,
        hidden: false,
      });
    });
  }

  function dismissHostConfirmation(
    restoreFocus: boolean,
    expectedId?: number,
  ): void {
    const current = hostConfirmation();
    if (current === undefined || (expectedId !== undefined && current.id !== expectedId)) {
      return;
    }
    if (current.executing) {
      current.controller?.abort();
      setHostConfirmation({ ...current, hidden: true });
      return;
    }
    current.removeAbortListener();
    setHostConfirmation(undefined);
    current.resolve(undefined);
    if (restoreFocus && !disposed) restoreConfirmationFocus(current.requester);
  }

  async function confirmHostAction(): Promise<void> {
    const current = hostConfirmation();
    if (current === undefined || current.executing || disposed) return;
    const currentView = openModule();
    if (
      currentView?.viewId !== current.viewId ||
      currentView.descriptor.moduleId !== current.moduleId ||
      !moduleReady(current.moduleId, currentView.descriptor.id)
    ) {
      dismissHostConfirmation(true, current.id);
      return;
    }
    let actionId: string;
    try {
      actionId = crypto.randomUUID();
    } catch {
      dismissHostConfirmation(true, current.id);
      return;
    }
    const controller = new AbortController();
    setHostConfirmation({ ...current, controller, executing: true });
    try {
      const result = await current.request.perform(actionId, controller.signal);
      if (hostConfirmation()?.id !== current.id) return;
      current.removeAbortListener();
      setHostConfirmation(undefined);
      current.resolve(result);
      if (!disposed) restoreConfirmationFocus(current.requester);
    } catch (error) {
      if (hostConfirmation()?.id !== current.id) return;
      current.removeAbortListener();
      setHostConfirmation(undefined);
      current.reject(error);
      if (!disposed) restoreConfirmationFocus(current.requester);
    }
  }

  function moduleReady(moduleId: string, contributionId: string): boolean {
    return (
      menuEntries().find(
        (entry) =>
          entry.descriptor.moduleId === moduleId &&
          entry.descriptor.id === contributionId,
      )?.ready === true
    );
  }

  function openSystemModule(entry: ModuleMenuEntry): void {
    if (!entry.ready || disposed) return;
    setLifecycleError(undefined);
    props.onRequestCloseMenu();
    enqueueLifecycle(async () => {
      await closeOpenModule(false);
      if (
        disposed ||
        !moduleReady(entry.descriptor.moduleId, entry.descriptor.id)
      ) {
        return;
      }
      const viewId = views.createView(
        entry.descriptor.moduleId,
        entry.descriptor.id,
      );
      setOpenModule({ viewId, descriptor: entry.descriptor });
      await Promise.resolve();
      if (
        viewMount === undefined ||
        disposed ||
        !moduleReady(entry.descriptor.moduleId, entry.descriptor.id)
      ) {
        if (openModule()?.viewId === viewId) setOpenModule(undefined);
        await views.closeView(viewId);
        return;
      }
      views.attachView(viewId, viewMount);
    });
  }

  async function closeOpenModule(restoreFocus: boolean): Promise<void> {
    const current = openModule();
    if (current === undefined) return;
    dismissHostConfirmation(false);
    setOpenModule(undefined);
    viewMount?.replaceChildren();
    await views.closeView(current.viewId);
    await modules.disposeModule(current.descriptor.moduleId);
    if (restoreFocus && !disposed) {
      window.setTimeout(() => props.onRequestRestoreFocus(), 0);
    }
  }

  const inventoryUnavailable = () =>
    props.inventoryError !== undefined ||
    props.inventory === undefined ||
    props.inventory.lifecycleError !== null ||
    props.inventory.activationError !== null;

  return (
    <>
      {props.renderMenu(() => <>
        <Show when={props.inventoryLoading}>
          <p class="system-menu__module-status" role="status">Checking installed modules…</p>
        </Show>
        <Show when={!props.inventoryLoading && inventoryUnavailable()}>
          <p class="system-menu__module-status" role="status">Module availability cannot be verified. Core plugin inventory is unavailable.</p>
        </Show>
        <Show when={!inventoryUnavailable()}>
          <For each={visibleEntries()}>{entry => <DropdownMenu.Item class="br-menu-item"
            disabled={!entry.ready} aria-haspopup="dialog" aria-controls="system-module-dialog"
            title={entry.reason} aria-description={entry.reason} onSelect={() => openSystemModule(entry)}>
            {entry.descriptor.title}
          </DropdownMenu.Item>}</For>
        </Show>
      </>, () => !props.inventoryLoading && !inventoryUnavailable() && visibleEntries().length === 0)}

      <DialogWindow id="system-module-dialog" class="system-module-dialog" size="large"
        open={openModule() !== undefined} title={openModule()?.descriptor.title ?? "Module manager"}
        closeLabel="Close module manager" onClose={() => enqueueLifecycle(() => closeOpenModule(true))}
        restoreFocus={false}>
              <Show
                when={
                  openSnapshot()?.state === "created" ||
                  openSnapshot()?.state === "loading" ||
                  openModuleSnapshot()?.state === "loading"
                }
              >
                <UiLoadingIndicator
                  class="system-module-dialog__loading"
                  label="Opening module manager…"
                  variant="linear"
                />
              </Show>
              <Show when={openSnapshot()?.state === "failed" || lifecycleError() !== undefined}>
                <UiAlert severity="error" title="Module manager unavailable">
                  {lifecycleError() ?? openSnapshot()?.error ?? "The bundled module view could not be opened."}
                </UiAlert>
              </Show>
              <div
                class="system-module-dialog__mount"
                ref={(element) => {
                  viewMount = element;
                }}
              />
      </DialogWindow>
      <DialogWindow id="system-module-confirmation-dialog" class="system-module-confirmation-dialog"
        role="alertdialog" size="small" open={hostConfirmation()?.hidden === false}
        title={hostConfirmation()?.request.title ?? "Confirm this action"}
        description={hostConfirmation()?.request.explanation} closeLabel="Cancel confirmation"
        closeDisabled={hostConfirmation()?.executing === true} onClose={() => dismissHostConfirmation(true)}
        initialFocus={() => document.getElementById("system-module-confirmation-dialog")?.querySelector<HTMLButtonElement>("[autofocus]") ?? undefined}
        restoreFocus={false}>
              <p class="system-module-confirmation-dialog__subject">
                {hostConfirmation()?.request.subject}
              </p>
              <div class="system-module-confirmation-dialog__actions">
                <Button variant="secondary"
                  class="ui-action"
                  type="button"
                  autofocus
                  disabled={hostConfirmation()?.executing === true}
                  onClick={() => dismissHostConfirmation(true)}
                >
                  Cancel
                </Button>
                <Button variant="danger"
                  class="ui-action ui-action--danger"
                  type="button"
                  disabled={hostConfirmation()?.executing === true}
                  onClick={() => void confirmHostAction()}
                >
                  {hostConfirmation()?.executing === true
                    ? hostConfirmation()?.request.pendingLabel
                    : hostConfirmation()?.request.confirmLabel}
                </Button>
              </div>
      </DialogWindow>
    </>
  );
}

function restoreConfirmationFocus(requester: HTMLElement | undefined): void {
  window.setTimeout(() => {
    const requesterDisabled =
      requester instanceof HTMLButtonElement && requester.disabled;
    if (requester?.isConnected && !requesterDisabled) {
      requester.focus();
      return;
    }
    document
      .querySelector<HTMLButtonElement>(
        '.system-module-dialog[data-expanded] button[aria-label="Close module manager"]',
      )
      ?.focus();
  }, 0);
}

function dependencyReadinessBlocker(
  plugin: PluginLifecycleProjection | undefined,
): string | undefined {
  if (plugin === undefined || plugin.installed !== true) {
    return "The backend plugin is not installed.";
  }
  if (plugin.enabled !== true || plugin.lifecycleState !== "enabled") {
    return "The backend plugin is disabled.";
  }
  if (!plugin.activated) return "Activate the backend plugin to use this manager.";
  if (
    plugin.preflightState !== "eligible" ||
    plugin.preflightBlockers.length > 0
  ) {
    return "Resolve backend plugin lifecycle blockers to use this manager.";
  }
  if (!plugin.runtimeLoaded || plugin.runtimeState !== "loaded") {
    return "Restart Branespace so the activated backend runtime can load.";
  }
  return undefined;
}
