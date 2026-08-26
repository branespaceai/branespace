import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { OnboardingApplyResult } from "../contracts/onboarding";

const captured = vi.hoisted(() => ({
  onboardingProps: undefined as Record<string, unknown> | undefined,
  systemProps: undefined as Record<string, unknown> | undefined,
  workspaceProps: undefined as Record<string, unknown> | undefined,
}));

vi.mock("./OnboardingWizard", () => ({
  OnboardingWizard: (props: Record<string, unknown>) => {
    captured.onboardingProps = props;
    const marker = document.createElement("div");
    marker.dataset.onboardingSurface = "";
    return marker;
  },
}));

vi.mock("./ShellCompositionWorkspace", () => ({
  ShellCompositionWorkspace: (props: Record<string, unknown>) => {
    captured.workspaceProps = props;
    const marker = document.createElement("div");
    marker.dataset.workspaceSurface = "";
    const menu = document.createElement("details");
    menu.className = "workspace-tab-menu";
    const summary = document.createElement("summary");
    summary.className = "workspace-tab-menu__summary";
    summary.textContent = "Session options";
    const items = document.createElement("div");
    items.className = "workspace-tab-menu__items";
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = "Mock session action";
    items.append(action);
    menu.append(summary, items);
    marker.append(menu);
    marker.addEventListener("click", () => {
      const onActivate = props.onActivate;
      if (typeof onActivate === "function") onActivate();
    });
    return marker;
  },
}));

vi.mock("./SystemSurface", () => ({
  SystemSurface: (props: Record<string, unknown>) => {
    captured.systemProps = props;
    const marker = document.createElement("div");
    marker.dataset.systemSurface = "";
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "Close settings";
    close.addEventListener("click", () => {
      const onClose = props.onClose;
      if (typeof onClose === "function") onClose();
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
    marker.append(close, info, entityMenu);
    return marker;
  },
}));

import { ProductSurfaceHost } from "./SurfaceHost";

const activeDisposers: Array<() => void> = [];
const emptyOperations = {
  agenticHost: undefined,
  onboarding: undefined,
  pluginLifecycle: undefined,
  pluginRegistries: undefined,
  pluginSettings: undefined,
};

describe("Shell application surface composition", () => {
  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) {
      dispose();
    }
    document.body.replaceChildren();
    window.localStorage.clear();
    captured.onboardingProps = undefined;
    captured.systemProps = undefined;
    captured.workspaceProps = undefined;
  });

  test("composes branded tabs with one System menu, theme selection, and routed settings", () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );

    const product = host.querySelector("[data-shell-surface-host]");
    expect(product).not.toBeNull();
    expect(product?.querySelector(".product-toolbar-tabs")).not.toBeNull();
    expect(product?.querySelector(".product-workspace-tab")).toBeNull();
    expect(
      product?.querySelector<HTMLImageElement>(".product-brand__mark")?.src,
    ).toContain("/brane-manifold-logo.png");
    expect(product?.textContent).toContain("modular intelligence");
    expect(product?.textContent).not.toContain("personal AI space");
    expect(product?.querySelector("[data-onboarding-surface]")).not.toBeNull();
    expect(product?.querySelector("[data-workspace-surface]")).not.toBeNull();
    expect(product?.querySelector("[data-system-surface]")).not.toBeNull();

    const workspaceView = product?.querySelector<HTMLElement>(
      "#product-workspace-surface",
    );
    const systemView = product?.querySelector<HTMLDialogElement>(
      ".system-modal",
    );
    expect(workspaceView?.hidden).toBe(false);
    expect(systemView?.open).toBe(false);
    expect(systemView?.getAttribute("aria-modal")).toBe("true");
    expect(
      workspaceView?.querySelector("[data-onboarding-surface]"),
    ).toBeNull();

    const systemMenu = product?.querySelector<HTMLDetailsElement>(".system-menu");
    const systemSummary = systemMenu?.querySelector<HTMLElement>("summary");
    systemSummary?.click();
    expect(systemMenu?.open).toBe(true);
    expect(product?.textContent).toContain("Plugins Manager");
    expect(product?.textContent).toContain("Onboarding Wizard");
    expect(product?.textContent).toContain("Windows 98 (Nostalgic)");
    expect(link(product, "Source code")).toMatchObject({
      href: "https://github.com/branespaceai/branespace",
      rel: "noopener noreferrer",
      target: "_blank",
    });
    expect(link(product, "License (AGPL-3.0-only)")).toMatchObject({
      href: "https://github.com/branespaceai/branespace/blob/main/LICENSE",
      rel: "noopener noreferrer",
      target: "_blank",
    });

    button(product, "Onboarding Wizard").click();
    expect(captured.onboardingProps?.openRequest).toBe(1);
    expect(workspaceView?.hidden).toBe(false);
    expect(systemView?.open).toBe(false);
    expect(systemMenu?.open).toBe(false);

    systemSummary?.click();

    button(product, "System Settings").click();
    expect(workspaceView?.hidden).toBe(false);
    expect(systemView?.open).toBe(true);
    expect(
      (captured.systemProps?.sectionRequest as { section?: string } | undefined)
        ?.section,
    ).toBe("overview");

    button(product, "Close settings").click();
    expect(systemView?.open).toBe(false);

    systemSummary?.click();
    button(product, "Enable spatial").click();
    expect(
      (captured.workspaceProps?.utilityRequest as { command?: string } | undefined)
        ?.command,
    ).toBe("toggle-spatial");

    systemSummary?.click();
    const themes = Array.from(
      product?.querySelectorAll<HTMLDetailsElement>(".system-menu__submenu") ?? [],
    )[0];
    themes?.querySelector<HTMLElement>("summary")?.click();
    button(product, "Light").click();
    expect(product?.getAttribute("data-theme")).toBe("light");
    expect(window.localStorage.getItem("branespace.shell.theme.v1")).toBe(
      "light",
    );
    expect(systemMenu?.open).toBe(false);
    expect(themes?.open).toBe(false);

    for (const [label, expected] of [
      ["Dark", "dark"],
      ["Windows 98 (Nostalgic)", "windows98"],
    ] as const) {
      systemSummary?.click();
      themes?.querySelector<HTMLElement>("summary")?.click();
      expect(themes?.open).toBe(true);
      button(product, label).click();
      expect(product?.getAttribute("data-theme")).toBe(expected);
      expect(window.localStorage.getItem("branespace.shell.theme.v1")).toBe(
        expected,
      );
      expect(systemMenu?.open).toBe(false);
      expect(themes?.open).toBe(false);
    }
  });

  test("propagates the exact configured inference preset to the workspace", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );

    expect(captured.workspaceProps?.coreConfigurationRevision).toBe(0);
    expect(captured.workspaceProps?.preferredInferencePresetId).toBeUndefined();

    const result: OnboardingApplyResult = {
      state: "configured",
      completedSteps: [],
      inferencePresetId: "preset_11111111111111111111111111111111",
      embeddingPresetId: "embed_preset_22222222222222222222222222222222",
      restartRequired: false,
    };
    const onConfigured = captured.onboardingProps?.onConfigured;
    expect(onConfigured).toBeTypeOf("function");
    (onConfigured as (value: OnboardingApplyResult) => void)(result);
    await Promise.resolve();

    expect(captured.workspaceProps?.coreConfigurationRevision).toBe(1);
    expect(captured.workspaceProps?.preferredInferencePresetId).toBe(
      result.inferencePresetId,
    );
    expect(captured.systemProps?.coreConfigurationRevision).toBe(1);
  });

  test("light-dismisses popup menus and keeps only one open", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );
    await Promise.resolve();

    const product = host.querySelector<HTMLElement>(
      "[data-shell-surface-host]",
    );
    const tabMenu = product?.querySelector<HTMLDetailsElement>(
      ".workspace-tab-menu",
    );
    const tabSummary = tabMenu?.querySelector<HTMLElement>(
      ":scope > summary",
    );
    const systemMenu = product?.querySelector<HTMLDetailsElement>(
      ".system-menu",
    );
    const systemSummary = systemMenu?.querySelector<HTMLElement>(
      ":scope > summary",
    );
    const pluginInfo = product?.querySelector<HTMLDetailsElement>(
      ".plugin-info-popover",
    );
    const pluginInfoSummary = pluginInfo?.querySelector<HTMLElement>(
      ":scope > summary",
    );
    const entityMenu = product?.querySelector<HTMLDetailsElement>(
      ".entity-card-menu",
    );
    const entitySummary = entityMenu?.querySelector<HTMLElement>(
      ":scope > summary",
    );

    tabSummary?.click();
    expect(tabMenu?.open).toBe(true);
    systemSummary?.click();
    expect(systemMenu?.open).toBe(true);
    expect(tabMenu?.open).toBe(false);

    product?.querySelector<HTMLElement>(".product-stage")?.click();
    expect(systemMenu?.open).toBe(false);

    pluginInfoSummary?.click();
    expect(pluginInfo?.open).toBe(true);
    systemSummary?.click();
    expect(systemMenu?.open).toBe(true);
    expect(pluginInfo?.open).toBe(false);
    product?.querySelector<HTMLElement>(".product-stage")?.click();

    entitySummary?.click();
    expect(entityMenu?.open).toBe(true);
    pluginInfoSummary?.click();
    expect(pluginInfo?.open).toBe(true);
    expect(entityMenu?.open).toBe(false);
    product?.querySelector<HTMLElement>(".product-stage")?.click();

    tabSummary?.click();
    button(product, "Mock session action").click();
    expect(tabMenu?.open).toBe(false);

    systemSummary?.click();
    expect(systemMenu?.open).toBe(true);
    document.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(systemMenu?.open).toBe(false);
    expect(document.activeElement).toBe(systemSummary);
  });

  test("opens Settings as a dismissible modal and restores System focus", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );
    await Promise.resolve();

    const product = host.querySelector<HTMLElement>(
      "[data-shell-surface-host]",
    );
    const systemSummary = product?.querySelector<HTMLElement>(
      ".system-menu > summary",
    );
    systemSummary?.click();
    button(product, "Profiles").click();

    const dialog = product?.querySelector<HTMLDialogElement>(".system-modal");
    expect(dialog?.open).toBe(true);
    expect(
      (captured.systemProps?.sectionRequest as { section?: string } | undefined)
        ?.section,
    ).toBe("profiles");

    const cancel = new Event("cancel", { cancelable: true });
    dialog?.dispatchEvent(cancel);
    expect(cancel.defaultPrevented).toBe(true);
    expect(dialog?.open).toBe(false);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(systemSummary);

    systemSummary?.click();
    button(product, "System Settings").click();
    expect(dialog?.open).toBe(true);
    dialog?.click();
    expect(dialog?.open).toBe(false);

    systemSummary?.click();
    button(product, "System Settings").click();
    expect(dialog?.open).toBe(true);
    dialog?.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(dialog?.open).toBe(false);
  });
});

function button(root: Element | null, label: string): HTMLButtonElement {
  const match = Array.from(root?.querySelectorAll("button") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Button ${label} was not found.`);
  }
  return match;
}

function link(root: Element | null, label: string): HTMLAnchorElement {
  const match = Array.from(root?.querySelectorAll("a") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLAnchorElement)) {
    throw new Error(`Link ${label} was not found.`);
  }
  return match;
}
