import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import type { ResolvedFrontendViewDescriptor } from "../../../composition/contracts";
import type { PluginViewTypeDescriptor } from "../../../contracts/plugins/pluginViews";
import { AGENTIC_FRONTEND_MODULE_ID } from "../../../modules/agentic/workspace/descriptor";
import { createWorkspaceViewMenu } from "./workspaceViewMenu";

const builtIn: ResolvedFrontendViewDescriptor = {
  id: "records", title: "Records", description: "Browse local records.",
  hostId: "native-dom", moduleId: "example.records", moduleTitle: "Records",
};
const installed: PluginViewTypeDescriptor = {
  declaringPluginId: "example.installed", pluginName: "Example installed", pluginVersion: "1.0.0",
  viewTypeId: "example.installed.view", title: "Installed records", description: "Browse installed records.",
  declarationDigest: `sha256:${"a".repeat(64)}`, manifestDigest: `sha256:${"b".repeat(64)}`,
  activationLifecycleRevision: 1, runtimeArtifactRevision: `sha256:${"c".repeat(64)}`,
  assets: [], recordAccess: [],
};
const disposers: (() => void)[] = [];
beforeEach(() => vi.spyOn(window, "scrollTo").mockImplementation(() => undefined));
afterEach(() => {
  for (const dispose of disposers.splice(0)) dispose();
  document.body.replaceChildren();
  vi.restoreAllMocks();
});

function mount(overrides: Partial<Parameters<typeof createWorkspaceViewMenu>[0]> = {}) {
  const options = {
    builtInAvailableViews: [
      { ...builtIn, moduleId: AGENTIC_FRONTEND_MODULE_ID, title: "Agentic Workspace" }, builtIn,
    ],
    openAgenticView: vi.fn(async () => undefined),
    createView: vi.fn(() => "new-view"),
    busy: () => false, safeMode: () => false, sessionChanging: () => false,
    pluginViewCatalogLoading: () => false, pluginViewCatalogError: () => undefined,
    pluginViewCatalog: () => [installed], openPluginViewConsent: vi.fn(),
    refreshCatalog: vi.fn(async () => undefined), installedAvailable: () => true,
    ...overrides,
  };
  const host = document.createElement("div");
  document.body.append(host);
  let controller!: ReturnType<typeof createWorkspaceViewMenu>;
  const disposeSolid = render(() => {
    controller = createWorkspaceViewMenu(options);
    return <controller.View toolbar />;
  }, host);
  const dispose = () => { disposeSolid(); host.remove(); };
  disposers.push(dispose);
  const trigger = host.querySelector<HTMLButtonElement>('button[aria-label="Choose a view type"]')!;
  const open = () => {
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    return document.getElementById(trigger.getAttribute("aria-controls")!)!;
  };
  return { options, host, trigger, open, controller, dispose };
}

function item(menu: HTMLElement, label: string): HTMLElement {
  const result = Array.from(menu.querySelectorAll<HTMLElement>('[role="menuitem"]'))
    .find(entry => (entry.querySelector("strong")?.textContent ?? entry.textContent) === label);
  if (result === undefined) throw new Error(`Missing ${label} menu item.`);
  return result;
}

function select(entry: HTMLElement): void {
  entry.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}

describe("workspace View dropdown", () => {
  test("opens a portaled menu, refreshes its catalog, and routes built-in choices exactly", () => {
    const { open, host, trigger, options } = mount();
    expect(options.refreshCatalog).not.toHaveBeenCalled();
    const menu = open();
    expect(host.contains(menu)).toBe(false);
    expect(menu.getAttribute("role")).toBe("menu");
    expect(options.refreshCatalog).toHaveBeenCalledTimes(1);
    expect(item(menu, "Records").getAttribute("aria-describedby")).toBeTruthy();
    select(item(menu, "Records"));
    expect(options.createView).toHaveBeenCalledExactlyOnceWith(builtIn);
    expect(options.openAgenticView).not.toHaveBeenCalled();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    select(item(open(), "Conversation"));
    expect(options.openAgenticView).toHaveBeenCalledTimes(1);
    expect(options.refreshCatalog).toHaveBeenCalledTimes(2);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
  });

  test("hands the exact installed descriptor to consent and closes", () => {
    const { open, trigger, options } = mount();
    const menu = open();
    expect(menu.textContent).toContain("Example installed · 1.0.0");
    select(item(menu, installed.title));
    expect(options.openPluginViewConsent).toHaveBeenCalledExactlyOnceWith(installed);
    expect(options.createView).not.toHaveBeenCalled();
    expect(options.openAgenticView).not.toHaveBeenCalled();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
  });

  test.each(["busy", "safeMode"] as const)("blocks built-in and installed choices when %s changes", (guard) => {
    const [blocked, setBlocked] = createSignal(false);
    const { open, options } = mount({ [guard]: blocked });
    const menu = open();
    setBlocked(true);
    for (const label of ["Conversation", "Records", installed.title]) {
      const choice = item(menu, label);
      expect(choice.getAttribute("aria-disabled")).toBe("true");
      select(choice);
    }
    expect(options.createView).not.toHaveBeenCalled();
    expect(options.openAgenticView).not.toHaveBeenCalled();
    expect(options.openPluginViewConsent).not.toHaveBeenCalled();
  });

  test("preserves session-changing and installed-availability guards", () => {
    const { open, options } = mount({ sessionChanging: () => true, installedAvailable: () => false });
    const menu = open();
    select(item(menu, "Conversation"));
    select(item(menu, "Records"));
    select(item(menu, installed.title));
    expect(options.createView).not.toHaveBeenCalled();
    expect(options.openAgenticView).not.toHaveBeenCalled();
    expect(options.openPluginViewConsent).not.toHaveBeenCalled();
  });

  test("shows catalog progress and errors, keeps Retry open, and recovers the installed choices", () => {
    const [loading, setLoading] = createSignal(true);
    const [error, setError] = createSignal<string>();
    const [catalog, setCatalog] = createSignal<readonly PluginViewTypeDescriptor[]>([]);
    const { open, trigger, options } = mount({
      pluginViewCatalogLoading: loading, pluginViewCatalogError: error, pluginViewCatalog: catalog,
    });
    const menu = open();
    expect(menu.querySelector('[role="status"]')?.textContent).toContain("Checking installed app views…");
    setLoading(false);
    setError("Catalog temporarily unavailable.");
    expect(menu.querySelector('[role="alert"]')?.textContent).toBe("Catalog temporarily unavailable.");
    select(item(menu, "Retry"));
    expect(options.refreshCatalog).toHaveBeenCalledTimes(2);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    setLoading(true);
    select(item(menu, "Retry"));
    expect(options.refreshCatalog).toHaveBeenCalledTimes(2);
    setError(undefined);
    setLoading(false);
    setCatalog([installed]);
    expect(item(menu, installed.title).getAttribute("aria-disabled")).not.toBe("true");
    expect(menu.querySelector('[role="alert"]')).toBeNull();
  });

  test("dismisses with Escape and outside pointer, supports controller close, and cleans up its portal", async () => {
    const { open, trigger, controller, dispose } = mount();
    open();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
    await vi.waitFor(() => expect(document.activeElement).toBe(trigger));
    open();
    // Kobalte registers its outside-pointer listener after the opening event.
    await new Promise(resolve => setTimeout(resolve, 0));
    document.body.dispatchEvent(new MouseEvent("pointerdown", { button: 0, bubbles: true }));
    await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("false"));
    open();
    controller.close();
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    open();
    dispose();
    expect(document.querySelector('[role="menu"]')).toBeNull();
  });
});
