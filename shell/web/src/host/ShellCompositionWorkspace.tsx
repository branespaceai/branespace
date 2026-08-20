import {
  For,
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onMount,
} from "solid-js";

import { agenticRuntimeOperations } from "../bridge/agenticClient";
import { FrontendModuleCatalog } from "../composition/catalog";
import type {
  FrontendModuleSnapshot,
  FrontendViewSnapshot,
  ResolvedFrontendViewDescriptor,
} from "../composition/contracts";
import { ExtensionRegistry } from "../composition/extensionRegistry";
import {
  FrontendHostRegistry,
  nativeDomHost,
} from "../composition/hostRegistry";
import { LocalUiCommandRegistry } from "../composition/localUiCommandRegistry";
import { FrontendModuleRuntimeManager } from "../composition/moduleRuntime";
import { PresentationRegistry } from "../composition/presentationRegistry";
import { FrontendViewManager } from "../composition/viewManager";
import type { AgenticHostOperations } from "../contracts/agentic";
import {
  AGENTIC_FRONTEND_MODULE_ID,
  AGENTIC_WORKSPACE_CONTRIBUTION_ID,
  agenticModuleDescriptor,
} from "../modules/agentic/descriptor";
import {
  SPATIAL_FRONTEND_MODULE_ID,
  spatialModuleDescriptor,
} from "../modules/spatial/descriptor";

interface ShellCompositionWorkspaceProps {
  agenticHost: AgenticHostOperations | undefined;
}

export function ShellCompositionWorkspace(
  props: ShellCompositionWorkspaceProps,
) {
  const extensions = new ExtensionRegistry();
  const presentations = new PresentationRegistry();
  const uiCommands = new LocalUiCommandRegistry();
  const catalog = new FrontendModuleCatalog([
    {
      descriptor: agenticModuleDescriptor,
      load: async () => {
        const { createAgenticModule } = await import(
          "../modules/agentic/module"
        );
        return createAgenticModule({
          runtime: agenticRuntimeOperations,
          commands: props.agenticHost,
        });
      },
    },
    {
      descriptor: spatialModuleDescriptor,
      load: async () => {
        const { createSpatialModule } = await import("../modules/spatial/module");
        return createSpatialModule();
      },
    },
  ]);
  const modules = new FrontendModuleRuntimeManager(
    catalog,
    extensions,
    presentations,
    uiCommands,
  );
  const hosts = new FrontendHostRegistry();
  const hostRegistration = hosts.register(
    "ai.branespace.shell",
    nativeDomHost,
  );
  const views = new FrontendViewManager(modules, hosts, extensions);
  const [viewSnapshots, setViewSnapshots] = createSignal(
    new Map<string, FrontendViewSnapshot>(),
  );
  const [moduleSnapshots, setModuleSnapshots] = createSignal(
    new Map<string, FrontendModuleSnapshot>(),
  );
  const [safeMode, setSafeMode] = createSignal(false);
  const [busy, setBusy] = createSignal(false);
  const [message, setMessage] = createSignal<string>();
  const viewIds = createMemo(() => [...viewSnapshots().keys()]);
  const availableViews = catalog.listViews();
  const tabElements = new Map<string, HTMLButtonElement>();
  let viewMenu: HTMLDetailsElement | undefined;
  let destroyed = false;
  let previousAgenticHost = props.agenticHost;

  function replaceViewSnapshots(snapshots: readonly FrontendViewSnapshot[]) {
    setViewSnapshots(
      new Map(snapshots.map((snapshot) => [snapshot.instance.id, snapshot])),
    );
  }

  function replaceModuleSnapshots(
    snapshots: readonly FrontendModuleSnapshot[],
  ) {
    setModuleSnapshots(
      new Map(snapshots.map((snapshot) => [snapshot.moduleId, snapshot])),
    );
  }

  const viewSubscription = views.subscribe(replaceViewSnapshots);
  const moduleSubscription = modules.subscribe(replaceModuleSnapshots);
  replaceViewSnapshots(views.snapshot());
  replaceModuleSnapshots(modules.snapshot());

  function openView(
    descriptor: ResolvedFrontendViewDescriptor,
    focusTab = true,
  ): void {
    if (destroyed || busy() || safeMode()) {
      return;
    }
    setMessage(undefined);
    try {
      const viewId = views.createView(descriptor.moduleId, descriptor.id);
      viewMenu?.removeAttribute("open");
      if (focusTab) {
        queueMicrotask(() => tabElements.get(viewId)?.focus());
      }
    } catch {
      setMessage("The bundled view could not be created.");
    }
  }

  function openAgenticView(focusTab = true): void {
    const descriptor = catalog.findView(
      AGENTIC_FRONTEND_MODULE_ID,
      AGENTIC_WORKSPACE_CONTRIBUTION_ID,
    );
    if (descriptor !== undefined) {
      openView(descriptor, focusTab);
    }
  }

  async function toggleSpatialModule(): Promise<void> {
    if (busy() || safeMode()) {
      return;
    }
    setBusy(true);
    setMessage(undefined);
    try {
      const state = moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID)?.state;
      if (state === "loaded") {
        await modules.disposeModule(SPATIAL_FRONTEND_MODULE_ID);
        setMessage(
          "Spatial presentation was removed without reconstructing Agentic views.",
        );
      } else {
        await modules.load(SPATIAL_FRONTEND_MODULE_ID);
        setMessage(
          "Spatial presentation is active. Its status reports WebGPU, WebGL, or the accessible DOM fallback actually in use.",
        );
      }
    } catch {
      setMessage("The bundled spatial presentation could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  async function closeView(viewId: string): Promise<void> {
    if (busy()) {
      return;
    }
    const orderedBeforeClose = viewIds();
    const index = orderedBeforeClose.indexOf(viewId);
    try {
      await views.closeView(viewId);
      const remaining = viewIds();
      const nextId = remaining[Math.min(index, remaining.length - 1)];
      if (nextId !== undefined) {
        queueMicrotask(() => tabElements.get(nextId)?.focus());
      }
    } catch {
      setMessage("The view closed with a bounded cleanup failure.");
    }
  }

  function activateAndFocus(viewId: string): void {
    views.activateView(viewId);
    tabElements.get(viewId)?.focus();
  }

  function handleTabKey(event: KeyboardEvent, viewId: string): void {
    const ordered = viewIds();
    const index = ordered.indexOf(viewId);
    if (index < 0 || ordered.length === 0) {
      return;
    }
    let target: string | undefined;
    if (event.key === "ArrowRight") {
      target = ordered[(index + 1) % ordered.length];
    } else if (event.key === "ArrowLeft") {
      target = ordered[(index - 1 + ordered.length) % ordered.length];
    } else if (event.key === "Home") {
      target = ordered[0];
    } else if (event.key === "End") {
      target = ordered.at(-1);
    } else if (event.key === "Delete") {
      event.preventDefault();
      void closeView(viewId);
      return;
    }
    if (target !== undefined) {
      event.preventDefault();
      activateAndFocus(target);
    }
  }

  async function toggleSafeMode(): Promise<void> {
    if (busy()) {
      return;
    }
    setBusy(true);
    setMessage(undefined);
    let reopenAgentic = false;
    try {
      if (safeMode()) {
        modules.leaveSafeMode();
        setSafeMode(false);
        setMessage("Feature-module loading is available again.");
        reopenAgentic = true;
      } else {
        await views.closeAll();
        await modules.enterSafeMode();
        setSafeMode(true);
        setMessage(
          "Safe mode is active. Host-owned status and System controls remain available.",
        );
      }
    } catch {
      setMessage("Safe-mode transition completed with a cleanup failure.");
    } finally {
      setBusy(false);
    }
    if (reopenAgentic) {
      openAgenticView();
    }
  }

  async function retireAuthorityViews(): Promise<void> {
    if (destroyed) {
      return;
    }
    setBusy(true);
    try {
      await views.closeAll();
      await modules.disposeModule(AGENTIC_FRONTEND_MODULE_ID);
      setMessage(
        "Command authority ended, so command-capable feature views were closed. A newly opened Agentic view is read-only.",
      );
    } catch {
      setMessage("Command authority ended; feature cleanup reported a failure.");
    } finally {
      setBusy(false);
    }
  }

  createEffect(() => {
    const currentAgenticHost = props.agenticHost;
    if (
      previousAgenticHost !== undefined &&
      currentAgenticHost === undefined
    ) {
      void retireAuthorityViews();
    }
    previousAgenticHost = currentAgenticHost;
  });

  onMount(() => {
    openAgenticView(false);
  });

  onCleanup(() => {
    destroyed = true;
    viewSubscription.dispose();
    moduleSubscription.dispose();
    tabElements.clear();
    void views
      .closeAll()
      .catch(() => undefined)
      .then(() => modules.disposeAll())
      .catch(() => undefined)
      .finally(() => hostRegistration.dispose());
  });

  return (
    <section
      class="contribution-workspace"
      data-frontend-contribution-host=""
      aria-labelledby="workspace-title"
    >
      <header class="workspace-header">
        <div>
          <p class="workspace-eyebrow">Bundled contribution host</p>
          <h2 id="workspace-title">Workspaces</h2>
          <p>
            Independent views run through the Shell catalog and lifecycle
            boundary. Opening a view is what loads its module.
          </p>
        </div>
        <div class="workspace-actions">
          <details
            class="workspace-view-menu"
            ref={(element) => {
              viewMenu = element;
            }}
          >
            <summary
              class="workspace-action workspace-action--primary"
              aria-label="Open a bundled view"
            >
              + View
            </summary>
            <div class="workspace-view-menu__items" role="menu">
              <For each={availableViews}>
                {(descriptor) => (
                  <button
                    type="button"
                    role="menuitem"
                    disabled={busy() || safeMode()}
                    onClick={() => openView(descriptor)}
                  >
                    <strong>{descriptor.title}</strong>
                    <span>{descriptor.description}</span>
                  </button>
                )}
              </For>
            </div>
          </details>
          <button
            class="workspace-action"
            type="button"
            disabled={busy() || safeMode()}
            onClick={() => void toggleSpatialModule()}
          >
            {spatialActionLabel(
              moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID),
            )}
          </button>
          <button
            class="workspace-action"
            type="button"
            disabled={busy()}
            onClick={() => void toggleSafeMode()}
          >
            {safeMode() ? "Leave safe mode" : "Enter safe mode"}
          </button>
        </div>
      </header>

      <div class="workspace-runtime" aria-live="polite">
        <span>
          Module: {moduleStateLabel(moduleSnapshots().get(AGENTIC_FRONTEND_MODULE_ID))}
        </span>
        <span>
          Spatial: {moduleStateLabel(moduleSnapshots().get(SPATIAL_FRONTEND_MODULE_ID))}
        </span>
        <span>{viewIds().length} open view{viewIds().length === 1 ? "" : "s"}</span>
        <span>{props.agenticHost === undefined ? "Read-only" : "Command authority active"}</span>
      </div>

      <Show when={message()}>
        {(current) => (
          <p class="workspace-message" role="status">
            {current()}
          </p>
        )}
      </Show>

      <Show
        when={viewIds().length > 0}
        fallback={
          <div class="workspace-empty">
            <h3>{safeMode() ? "Feature modules paused" : "No workspace is open"}</h3>
            <p>
              {safeMode()
                ? "Leave safe mode to load a bundled feature module."
                : "Use + View to open an independent Agentic workspace."}
            </p>
          </div>
        }
      >
        <div class="workspace-tabs" role="tablist" aria-label="Open workspaces">
          <For each={viewIds()}>
            {(viewId, index) => {
              const snapshot = () => viewSnapshots().get(viewId);
              const tabId = `workspace-tab-${viewId}`;
              const panelId = `workspace-panel-${viewId}`;
              return (
                <div class="workspace-tab-wrap" role="presentation">
                  <button
                    ref={(element) => tabElements.set(viewId, element)}
                    id={tabId}
                    class="workspace-tab"
                    classList={{
                      "workspace-tab--active": snapshot()?.active === true,
                    }}
                    type="button"
                    role="tab"
                    aria-selected={snapshot()?.active === true}
                    aria-controls={panelId}
                    tabIndex={snapshot()?.active === true ? 0 : -1}
                    onClick={() => views.activateView(viewId)}
                    onKeyDown={(event) => handleTabKey(event, viewId)}
                  >
                    <span>{snapshot()?.instance.title ?? "Workspace"}</span>
                    <small>{index() + 1}</small>
                  </button>
                  <button
                    class="workspace-tab-close"
                    type="button"
                    aria-label={`Close ${snapshot()?.instance.title ?? "workspace"} ${index() + 1}`}
                    disabled={busy()}
                    onClick={() => void closeView(viewId)}
                  >
                    <span aria-hidden="true">×</span>
                  </button>
                </div>
              );
            }}
          </For>
        </div>
        <div class="workspace-deck">
          <For each={viewIds()}>
            {(viewId) => (
              <WorkspaceViewPane
                viewId={viewId}
                snapshot={viewSnapshots().get(viewId)}
                views={views}
              />
            )}
          </For>
        </div>
      </Show>
    </section>
  );
}

interface WorkspaceViewPaneProps {
  readonly viewId: string;
  readonly snapshot: FrontendViewSnapshot | undefined;
  readonly views: FrontendViewManager;
}

function WorkspaceViewPane(props: WorkspaceViewPaneProps) {
  let mountTarget: HTMLDivElement | undefined;

  onMount(() => {
    if (mountTarget !== undefined) {
      props.views.attachView(props.viewId, mountTarget);
    }
  });

  return (
    <section
      id={`workspace-panel-${props.viewId}`}
      class="workspace-pane"
      role="tabpanel"
      aria-labelledby={`workspace-tab-${props.viewId}`}
      hidden={props.snapshot?.active !== true}
    >
      <Show when={props.snapshot?.state !== "mounted"}>
        <div
          class="workspace-pane__status"
          classList={{
            "workspace-pane__status--error": props.snapshot?.state === "failed",
          }}
          role={props.snapshot?.state === "failed" ? "alert" : "status"}
        >
          {viewStateLabel(props.snapshot)}
        </div>
      </Show>
      <div
        class="workspace-pane__mount"
        ref={(element) => {
          mountTarget = element;
        }}
      />
    </section>
  );
}

function moduleStateLabel(snapshot: FrontendModuleSnapshot | undefined): string {
  if (snapshot === undefined) {
    return "unloaded";
  }
  return snapshot.state === "failed" && snapshot.error !== undefined
    ? `${snapshot.state} · ${snapshot.error}`
    : snapshot.state;
}

function viewStateLabel(snapshot: FrontendViewSnapshot | undefined): string {
  if (snapshot === undefined || snapshot.state === "created") {
    return "Preparing workspace…";
  }
  if (snapshot.state === "loading") {
    return "Loading bundled workspace…";
  }
  if (snapshot.state === "failed") {
    return snapshot.error ?? "Bundled workspace unavailable.";
  }
  if (snapshot.state === "closing") {
    return "Closing workspace…";
  }
  return "";
}

function spatialActionLabel(snapshot: FrontendModuleSnapshot | undefined): string {
  if (snapshot?.state === "loaded") {
    return "Disable spatial";
  }
  if (snapshot?.state === "loading" || snapshot?.state === "disposing") {
    return "Spatial changing…";
  }
  return "Enable spatial";
}
