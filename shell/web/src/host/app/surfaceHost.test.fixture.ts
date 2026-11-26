import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";
import type { BundledSystemModuleRegistration } from "../../composition/systemModules";
import type { PluginInventory } from "../../contracts/plugins/pluginSystem";

export function systemModuleRegistration(
  runtimeDisposed: () => void,
): BundledSystemModuleRegistration {
  return {
    authorityAvailable: () => true,
    descriptor: {
      id: "ai.branespace.shell.memory",
      title: "Memory",
      version: "1.0.0",
      apiVersion: 1,
      trust: "bundled-trusted",
      backendPluginDependencies: ["ai.branespace.memory.local_vector"],
      views: [
        {
          id: "manager",
          title: "Memory manager",
          description: "Manage retained memories.",
          hostId: NATIVE_DOM_HOST_ID,
          placement: "system.module",
        },
      ],
    },
    createLoader: () => async () => ({
      apiVersion: 1,
      activate: () => ({
        createView: () => ({
          kind: "dom",
          mount(container: HTMLElement) {
            container.textContent = "Memory manager content";
            return { dispose: () => container.replaceChildren() };
          },
          dispose() {},
        }),
        dispose: runtimeDisposed,
      }),
    }),
  };
}

export function memoryInventory(): PluginInventory {
  return {
    runtimeGenerationId: "10000000-0000-4000-8000-000000000001",
    sourceDiscoveredCount: 1,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: 1,
    lifecycleError: null,
    activationError: null,
    runtimeSourceErrorCount: 0,
    runtimeSourceConflictCount: 0,
    runtimeLifecycleError: null,
    runtimeActivationError: null,
    runtimeStarted: true,
    activatedRuntimeIdentityOmittedCount: 0,
    activatedRuntimeIdentities: [],
    entries: [
      {
        pluginId: "ai.branespace.memory.local_vector",
        name: "Memory",
        version: "0.2.2",
        sourceDiscovered: true,
        sourceVersion: "0.2.2",
        sourceManifestDigest: `sha256:${"1".repeat(64)}`,
        installed: true,
        lifecycleVersion: "0.2.2",
        lifecycleState: "enabled",
        enabled: true,
        activated: true,
        runtimeLoaded: true,
        preflightState: "eligible",
        preflightBlockers: [],
        runtimeState: "loaded",
        runtimeDetail: "Runtime provider registered.",
      },
    ],
  };
}

export function localReleaseDifferenceInventory(): PluginInventory {
  const current = memoryInventory();
  const plugin = current.entries[0];
  if (plugin === undefined) {
    throw new Error("Expected the memory inventory fixture to contain a plugin.");
  }
  return {
    ...current,
    entries: [
      {
        ...plugin,
        version: "0.2.4",
        sourceVersion: "0.2.4",
        lifecycleVersion: "0.2.3",
      },
    ],
  };
}

export function workspaceSurfaceMarker(props: Record<string, unknown>) {
  const marker = document.createElement("div");
  marker.dataset.workspaceSurface = "";
  const menu = document.createElement("details");
  menu.className = "entity-card-menu";
  const summary = document.createElement("summary");
  summary.textContent = "Entity options";
  const items = document.createElement("div");
  items.className = "entity-card-menu__items";
  const action = document.createElement("button");
  action.type = "button";
  action.textContent = "Mock entity action";
  items.append(action);
  menu.append(summary, items);
  marker.append(menu);
  marker.addEventListener("click", () => {
    const onActivate = props.onActivate;
    if (typeof onActivate === "function") onActivate();
  });
  return marker;
}

export function systemSurfaceMarker(props: Record<string, unknown>) {
  const marker = document.createElement("div");
  marker.dataset.systemSurface = "";
  const close = document.createElement("button");
  close.type = "button";
  close.textContent = "Close settings";
  close.addEventListener("click", () => {
    const onClose = props.onClose;
    if (typeof onClose === "function") onClose();
  });
  const operationalStatus = document.createElement("button");
  operationalStatus.type = "button";
  operationalStatus.textContent = "Open operational status";
  operationalStatus.addEventListener("click", () => {
    const open = props.onOpenOperationalStatus;
    if (typeof open === "function") open();
  });
  const info = document.createElement("details");
  info.className = "plugin-info-popover";
  const infoSummary = document.createElement("summary");
  infoSummary.textContent = "Plugin information";
  info.append(infoSummary);
  const entityMenu = document.createElement("details");
  entityMenu.className = "entity-card-menu";
  const entitySummary = document.createElement("summary");
  entitySummary.textContent = "Registry actions";
  entityMenu.append(entitySummary);
  marker.append(close, operationalStatus, info, entityMenu);
  return marker;
}

export const emptyOperations = {
  agenticHost: undefined,
  onboarding: undefined,
  pluginLifecycle: undefined,
  pluginRegistries: undefined,
  pluginSettings: undefined,
};

export function button(root: Element | null, label: string): HTMLButtonElement {
  const match = Array.from(root?.querySelectorAll("button") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label || candidate.getAttribute("aria-label") === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Button ${label} was not found.`);
  }
  return match;
}

export function key(target: HTMLElement, value: string) {
  target.dispatchEvent(new KeyboardEvent("keydown", {key:value,bubbles:true,cancelable:true}));
}
export function openSystemMenu(root: Element): HTMLButtonElement {
  const trigger = root.querySelector<HTMLButtonElement>(".system-menu__trigger")!;
  if (trigger.getAttribute("aria-expanded") !== "true") trigger.dispatchEvent(new MouseEvent("pointerdown", {button:0,bubbles:true}));
  return trigger;
}
export function menuItem(label: string): HTMLElement {
  const item = [...document.querySelectorAll<HTMLElement>('[role^="menuitem"]')].find(item => item.textContent?.trim() === label ||
    (item.getAttribute("aria-haspopup") === "true" && item.firstElementChild?.textContent === label));
  if (!item) throw new Error(`Menu item ${label} was not found.`);
  return item;
}
export function openSubmenu(label: string): HTMLElement {
  const trigger = menuItem(label);
  trigger.focus();
  key(trigger, "ArrowRight");
  const menu = document.getElementById(trigger.getAttribute("aria-controls") ?? "");
  if (!menu) throw new Error(`Submenu ${label} did not open.`);
  return menu;
}
export function selectMenuItem(label: string) { key(menuItem(label), "Enter"); }

export function link(root: Element | null, label: string): HTMLAnchorElement {
  const match = Array.from(root?.querySelectorAll("a") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLAnchorElement)) {
    throw new Error(`Link ${label} was not found.`);
  }
  return match;
}

export async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for SurfaceHost state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}
