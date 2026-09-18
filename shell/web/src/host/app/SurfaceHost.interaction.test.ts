import { render } from "solid-js/web";
import { createSignal } from "solid-js";
import { afterEach, describe, expect, test, vi } from "vitest";

import type { OnboardingApplyResult } from "../../contracts/onboarding/onboarding";
import type { PluginInventory } from "../../contracts/plugins/pluginSystem";
import type { BundledSystemModuleRegistration } from "../../composition/systemModules";
import type { FunctionToolProfileDetailsRequest, OpenFunctionToolProfileDetails } from "../../contracts/functionTools/profileNavigation";
import { NATIVE_DOM_HOST_ID } from "../../composition/hostRegistry";

const captured = vi.hoisted(() => ({
  onboardingProps: undefined as Record<string, unknown> | undefined,
  systemProps: undefined as Record<string, unknown> | undefined,
  workspaceProps: undefined as Record<string, unknown> | undefined,
}));

vi.mock("../onboarding/OnboardingWizard", () => ({
  OnboardingWizard: (props: Record<string, unknown>) => {
    captured.onboardingProps = props;
    const marker = document.createElement("div");
    marker.dataset.onboardingSurface = "";
    return marker;
  },
}));

vi.mock("../workspace/composition/ShellCompositionWorkspace", () => ({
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

vi.mock("../system/composition/SystemSurface", () => ({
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
    document.documentElement.removeAttribute("data-theme");
    window.localStorage.clear();
    captured.onboardingProps = undefined;
    captured.systemProps = undefined;
    captured.workspaceProps = undefined;
  });

  test("keeps recovery feedback inside the themed product viewport", () => {
    const host = document.createElement("div");
    const recoveryRegion = document.createElement("div");
    recoveryRegion.className = "shell-recovery-region";
    recoveryRegion.textContent = "Recovery feedback";
    document.body.append(host);
    activeDisposers.push(
      render(
        () => ProductSurfaceHost({ ...emptyOperations, recoveryRegion }),
        host,
      ),
    );

    const product = host.querySelector("[data-shell-surface-host]");
    expect(product?.firstElementChild).toBe(recoveryRegion);
    expect(recoveryRegion.closest(".product-shell")).toBe(product);
    expect(product?.textContent).toContain("Recovery feedback");
  });

  test("composes branded tabs with one System menu, theme selection, and routed settings", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );

    const product = host.querySelector("[data-shell-surface-host]");
    expect(product).not.toBeNull();
    expect(document.documentElement.dataset.theme).toBe(
      product?.getAttribute("data-theme"),
    );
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
    const publishWorkspaceState = captured.workspaceProps?.onUtilityStateChange;
    expect(publishWorkspaceState).toBeTypeOf("function");
    (
      publishWorkspaceState as (state: {
        activeSessionId?: string;
        archiveDialogOpen: boolean;
        archivedSessionCount: number;
        busy: boolean;
        safeMode: boolean;
        spatialEnabled: boolean;
      }) => void
    )({
      activeSessionId: "11111111-1111-4111-8111-111111111111",
      archiveDialogOpen: false,
      archivedSessionCount: 3,
      busy: false,
      safeMode: false,
      spatialEnabled: false,
    });
    await Promise.resolve();
    systemSummary?.click();
    expect(systemMenu?.open).toBe(true);
    const systemOptions = systemMenu?.querySelector<HTMLElement>(
      ":scope > .system-menu__popover",
    );
    expect(systemOptions?.getAttribute("role")).toBe("group");
    expect(systemOptions?.getAttribute("aria-label")).toBe("System options");
    expect(
      systemMenu?.querySelector(
        '[role="menu"], [role="menuitem"], [role="menuitemradio"]',
      ),
    ).toBeNull();
    expect(product?.textContent).toContain("Plugins Manager");
    expect(product?.textContent).toContain("Onboarding Wizard");
    expect(product?.textContent).toContain("Archived conversations (3)");
    expect(product?.textContent).toContain("Windows 98 (Nostalgic)");
    const settings = submenu(product, "Settings");
    const settingsOptions = settings.querySelector(
      ":scope > .system-menu__submenu-options",
    );
    expect(settingsOptions?.getAttribute("role")).toBe("group");
    expect(settingsOptions?.getAttribute("aria-label")).toBe(
      "Settings sections",
    );
    expect(
      settings.querySelector(":scope > summary")?.getAttribute("role"),
    ).toBeNull();
    expect(
      Array.from(settingsOptions?.querySelectorAll(":scope > button") ?? []).map(
        (item) => item.textContent?.trim(),
      ),
    ).toEqual([
      "Registries",
      "Plugins Manager",
      "Connections",
      "Paired Browsers",
      "Data Authority",
      "Permissions",
      "Provider Settings",
      "Profiles",
      "All settings",
    ]);
    expect(settingsOptions?.lastElementChild?.textContent?.trim()).toBe(
      "All settings",
    );
    expect(captured.systemProps?.relevanceAuthorizationFocus).toEqual({
      sessionId: "11111111-1111-4111-8111-111111111111",
    });
    expect(
      settingsOptions?.lastElementChild?.previousElementSibling?.getAttribute(
        "role",
      ),
    ).toBe("separator");
    const themeOptions = product?.querySelector<HTMLElement>(
      ".system-menu__theme-options",
    );
    expect(themeOptions?.getAttribute("role")).toBe("group");
    expect(themeOptions?.getAttribute("aria-label")).toBe("Theme choices");
    const themeButtons = Array.from(
      themeOptions?.querySelectorAll<HTMLButtonElement>("button") ?? [],
    );
    expect(
      themeButtons.find((item) => item.textContent?.includes("Dark"))
        ?.getAttribute("aria-pressed"),
    ).toBe("true");
    expect(
      themeButtons.find((item) => item.textContent?.includes("Light"))
        ?.getAttribute("aria-pressed"),
    ).toBe("false");
    const about = submenu(product, "About");
    expect(about.open).toBe(false);
    expect(
      Array.from(
        systemMenu?.querySelector(".system-menu__popover")?.children ?? [],
      ).some((element) => element.matches("a")),
    ).toBe(false);
    about.querySelector<HTMLElement>(":scope > summary")?.click();
    expect(about.open).toBe(true);
    expect(about.textContent).toContain(
      "local-first, plugin-native personal AI operating space",
    );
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
    const sourceLink = link(product, "Source code");
    sourceLink.addEventListener("click", (event) => event.preventDefault(), {
      once: true,
    });
    sourceLink.click();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(systemMenu?.open).toBe(false);
    expect(about.open).toBe(false);
    expect(document.activeElement).toBe(systemSummary);

    systemSummary?.click();
    button(product, "Onboarding Wizard").click();
    expect(captured.onboardingProps?.openRequest).toBe(1);
    expect(workspaceView?.hidden).toBe(false);
    expect(systemView?.open).toBe(false);
    expect(systemMenu?.open).toBe(false);

    systemSummary?.click();
    settings.querySelector<HTMLElement>(":scope > summary")?.click();
    button(product, "All settings").click();
    expect(workspaceView?.hidden).toBe(false);
    expect(systemView?.open).toBe(true);
    expect(
      (captured.systemProps?.sectionRequest as { section?: string } | undefined)
        ?.section,
    ).toBe("overview");

    button(product, "Close settings").click();
    expect(systemView?.open).toBe(false);

    const openRelevancePermissions =
      captured.workspaceProps?.onOpenRelevancePermissions;
    expect(openRelevancePermissions).toBeTypeOf("function");
    (openRelevancePermissions as () => void)();
    await Promise.resolve();
    expect(systemView?.open).toBe(true);
    expect(
      (captured.systemProps?.sectionRequest as { section?: string } | undefined)
        ?.section,
    ).toBe("permissions");
    button(product, "Close settings").click();

    systemSummary?.click();
    button(product, "Archived conversations (3)").click();
    expect(
      (captured.workspaceProps?.utilityRequest as { command?: string } | undefined)
        ?.command,
    ).toBe("open-archive");
    expect(systemMenu?.open).toBe(false);
    const onArchiveDialogClose = captured.workspaceProps?.onArchiveDialogClose;
    expect(onArchiveDialogClose).toBeTypeOf("function");
    (onArchiveDialogClose as () => void)();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(systemSummary);

    systemSummary?.click();
    button(product, "Enable spatial").click();
    expect(
      (captured.workspaceProps?.utilityRequest as { command?: string } | undefined)
        ?.command,
    ).toBe("toggle-spatial");

    systemSummary?.click();
    const themes = submenu(product, "Themes");
    themes?.querySelector<HTMLElement>("summary")?.click();
    button(product, "Light").click();
    expect(product?.getAttribute("data-theme")).toBe("light");
    expect(document.documentElement.dataset.theme).toBe("light");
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
      expect(document.documentElement.dataset.theme).toBe(expected);
      expect(window.localStorage.getItem("branespace.shell.theme.v1")).toBe(
        expected,
      );
      expect(systemMenu?.open).toBe(false);
      expect(themes?.open).toBe(false);
    }
  });

  test("restores a pre-existing document theme after the product surface unmounts", async () => {
    document.documentElement.dataset.theme = "host-owned-theme";
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => ProductSurfaceHost(emptyOperations), host);

    await Promise.resolve();
    expect(document.documentElement.dataset.theme).toBe("dark");

    dispose();
    expect(document.documentElement.dataset.theme).toBe("host-owned-theme");
  });

  test("invalidates run-profile catalogs without reusing an onboarding inference preference", async () => {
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

    const onRunProfilesChanged = captured.systemProps?.onRunProfilesChanged;
    expect(onRunProfilesChanged).toBeTypeOf("function");
    (onRunProfilesChanged as () => void)();
    await Promise.resolve();

    expect(captured.workspaceProps?.coreConfigurationRevision).toBe(2);
    expect(captured.workspaceProps?.preferredInferencePresetId).toBeUndefined();
    expect(captured.systemProps?.coreConfigurationRevision).toBe(2);

    const onRelevanceAuthorizationChanged =
      captured.systemProps?.onRelevanceAuthorizationChanged;
    expect(onRelevanceAuthorizationChanged).toBeTypeOf("function");
    expect(captured.workspaceProps?.relevanceAuthorizationRevision).toBe(0);
    (onRelevanceAuthorizationChanged as () => void)();
    await Promise.resolve();
    expect(captured.workspaceProps?.relevanceAuthorizationRevision).toBe(1);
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

  test("routes nested Settings sections through a dismissible modal and restores System focus", async () => {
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
    const settings = submenu(product, "Settings");
    const settingsSummary = settings.querySelector<HTMLElement>(
      ":scope > summary",
    );
    const dialog = product?.querySelector<HTMLDialogElement>(".system-modal");
    const routes = [
      ["Registries", "registries", "close"],
      ["Plugins Manager", "plugins", "cancel"],
      ["Connections", "connections", "close"],
      ["Data Authority", "data-authority", "close"],
      ["Provider Settings", "settings", "backdrop"],
      ["Profiles", "profiles", "escape"],
      ["All settings", "overview", "close"],
    ] as const;

    for (const [label, section, dismissal] of routes) {
      systemSummary?.click();
      settingsSummary?.click();
      expect(settings.open).toBe(true);
      button(product, label).click();
      expect(dialog?.open).toBe(true);
      expect(settings.open).toBe(false);
      expect(
        (captured.systemProps?.sectionRequest as
          | { section?: string }
          | undefined)?.section,
      ).toBe(section);

      if (dismissal === "cancel") {
        const cancel = new Event("cancel", { cancelable: true });
        dialog?.dispatchEvent(cancel);
        expect(cancel.defaultPrevented).toBe(true);
      } else if (dismissal === "backdrop") {
        dialog?.click();
      } else if (dismissal === "escape") {
        dialog?.dispatchEvent(
          new KeyboardEvent("keydown", {
            key: "Escape",
            bubbles: true,
            cancelable: true,
          }),
        );
      } else {
        button(product, "Close settings").click();
      }

      expect(dialog?.open).toBe(false);
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(document.activeElement).toBe(systemSummary);
    }
  });

  test("opens exact profile details without replacing the composer and restores its action focus", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const workspace = host.querySelector<HTMLElement>("[data-workspace-surface]")!;
    const draft = document.createElement("textarea");
    draft.value = "Preserve this unsent message and its context.";
    draft.setSelectionRange(8, 12);
    const action = document.createElement("button");
    action.textContent = "Review tool permissions";
    workspace.append(draft, action);
    const target: FunctionToolProfileDetailsRequest = {
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    };
    const open = captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails;
    expect(open).toBeTypeOf("function");
    action.focus();
    const completed = vi.fn();
    const completion = open(target).then(completed);
    await Promise.resolve();
    expect(completed).not.toHaveBeenCalled();
    const request = captured.systemProps?.sectionRequest as {
      id: number; section: string; profileDetails: FunctionToolProfileDetailsRequest;
    };
    expect(request).toMatchObject({ section: "profiles", profileDetails: target });
    expect(request.profileDetails).not.toBe(target);
    expect(host.querySelector<HTMLDialogElement>(".system-modal")?.open).toBe(true);
    button(host, "Close settings").click();
    await completion;
    expect(completed).toHaveBeenCalledExactlyOnceWith("closed");
    button(host, "Close settings").click();
    await Promise.resolve();
    expect(completed).toHaveBeenCalledTimes(1);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(captured.systemProps?.sectionRequest).toBeUndefined();
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    expect(draft.value).toBe("Preserve this unsent message and its context.");
    expect([draft.selectionStart, draft.selectionEnd]).toEqual([8, 12]);
    expect(document.activeElement).toBe(action);
    void open(target);
    expect((captured.systemProps?.sectionRequest as { id: number }).id).toBeGreaterThan(request.id);
  });

  test("completes only the current direct profile review and cancels superseded navigation", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const open = captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails;
    const target: FunctionToolProfileDetailsRequest = {
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    };
    const first = open(target);
    const second = open({ ...target, presetId: `preset_${"3".repeat(32)}` });
    await expect(first).resolves.toBe("cancelled");
    button(host, "Close settings").click();
    await expect(second).resolves.toBe("closed");

    const replacedBySettings = open(target);
    button(host, "Profiles").click();
    await expect(replacedBySettings).resolves.toBe("cancelled");
    button(host, "Close settings").click();
  });

  test("cancels direct profile review on authority replacement and disposal", async () => {
    const [authorityState, setAuthorityState] = createSignal<"active" | "locked">("active");
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => ProductSurfaceHost({
      ...emptyOperations, get workspaceAuthorityState() { return authorityState(); },
    }), host);
    activeDisposers.push(dispose);
    const open = captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails;
    const target: FunctionToolProfileDetailsRequest = {
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    };
    const retired = open(target);
    setAuthorityState("locked");
    button(host, "Close settings").click();
    await expect(retired).resolves.toBe("cancelled");
    await expect(open(target)).resolves.toBe("cancelled");
    expect(host.querySelector<HTMLDialogElement>(".system-modal")?.open).toBe(false);
    setAuthorityState("active");
    const pending = open(target);
    dispose();
    await expect(pending).resolves.toBe("cancelled");
    await expect(open(target)).resolves.toBe("cancelled");
  });

  test("native dialog close completes its review without closing a subsequently opened review", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const open = captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails;
    const target: FunctionToolProfileDetailsRequest = {
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    };
    const first = open(target);
    const dialog = host.querySelector<HTMLDialogElement>(".system-modal")!;
    dialog.removeAttribute("open");
    dialog.dispatchEvent(new Event("close"));
    await expect(first).resolves.toBe("closed");
    const second = open(target);
    const completed = vi.fn();
    void second.then(completed);
    dialog.dispatchEvent(new Event("close"));
    await Promise.resolve();
    expect(dialog.open).toBe(true);
    expect(completed).not.toHaveBeenCalled();
    button(host, "Close settings").click();
    await expect(second).resolves.toBe("closed");
  });

  test.each(["composer", "profile details"])("opens registered Agentic settings from %s and returns focus without changing its draft", async (origin) => {
    const runtimeDisposed = vi.fn();
    const registered = systemModuleRegistration(runtimeDisposed);
    const defaults = {
      getSnapshot: vi.fn(), refresh: vi.fn(), subscribe: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({
      ...emptyOperations, agenticRunDefaults: defaults,
      systemModules: [{ ...registered, descriptor: {
        ...registered.descriptor, id: "ai.branespace.shell.agentic-settings",
        views: [{ ...registered.descriptor.views[0]!, id: "settings", title: "Agentic Engine settings" }],
      } }],
    }), host));
    (captured.systemProps?.onInventoryStateChange as (value: unknown) => void)({
      inventory: memoryInventory(), loading: false, error: undefined,
    });
    const workspace = host.querySelector<HTMLElement>("[data-workspace-surface]")!;
    const draft = document.createElement("textarea");
    draft.value = "Keep my draft.";
    const trigger = document.createElement("button");
    trigger.textContent = "Run settings";
    workspace.append(draft, trigger);
    trigger.focus();
    expect(captured.workspaceProps?.agenticRunDefaults).toBe(defaults);
    expect(captured.systemProps?.agenticRunDefaults).toBe(defaults);
    if (origin === "profile details") {
      void (captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails)({
        presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
        computerAllowance: 3, delegationLifetimeSeconds: 420,
      });
      expect(host.querySelector<HTMLDialogElement>(".system-modal")?.open).toBe(true);
    }
    const open = (origin === "composer" ? captured.workspaceProps : captured.systemProps)?.onOpenAgenticSettings as () => void;
    expect(open).toBeTypeOf("function");
    open();
    await waitFor(() => document.body.querySelector(".system-module-dialog__mount")?.textContent?.includes("Memory manager content") === true);
    expect(document.body.querySelector<HTMLDialogElement>(".system-module-dialog")?.open).toBe(true);
    expect(host.querySelector<HTMLDialogElement>(".system-modal")?.open).toBe(false);
    document.body.querySelector<HTMLButtonElement>('button[aria-label="Close module manager"]')?.click();
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(trigger);
    expect(draft.value).toBe("Keep my draft.");
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    expect(defaults.refresh).not.toHaveBeenCalled();
  });

  test("explains unavailable Agentic settings without replacing the workspace", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    expect(captured.systemProps?.agenticRunDefaults).toBeUndefined();
    (captured.systemProps?.onInventoryStateChange as (value: unknown) => void)({
      inventory: memoryInventory(), loading: false, error: undefined,
    });
    (captured.workspaceProps?.onOpenAgenticSettings as () => void)();
    expect(host.textContent).toContain("Agentic Engine settings are unavailable");
    expect(host.querySelector("[data-workspace-surface]")).not.toBeNull();
    button(host, "Dismiss").click();
    expect(host.textContent).not.toContain("Agentic Engine settings are unavailable");
  });

  test("dismisses an open nested System submenu with Escape and restores root focus", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );
    await Promise.resolve();

    const product = host.querySelector<HTMLElement>(
      "[data-shell-surface-host]",
    );
    const systemMenu = product?.querySelector<HTMLDetailsElement>(".system-menu");
    const systemSummary = systemMenu?.querySelector<HTMLElement>(
      ":scope > summary",
    );
    const about = submenu(product, "About");
    const aboutSummary = about.querySelector<HTMLElement>(":scope > summary");
    systemSummary?.click();
    aboutSummary?.click();
    aboutSummary?.focus();
    expect(systemMenu?.open).toBe(true);
    expect(about.open).toBe(true);

    aboutSummary?.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(systemMenu?.open).toBe(false);
    expect(about.open).toBe(false);
    expect(document.activeElement).toBe(systemSummary);
  });

  test("surfaces local release differences and routes the review action to Plugins", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(() => ProductSurfaceHost(emptyOperations), host),
    );
    const publishInventory = captured.systemProps?.onInventoryStateChange;
    expect(publishInventory).toBeTypeOf("function");
    (publishInventory as (state: {
      inventory: PluginInventory;
      error: undefined;
      loading: false;
    }) => void)({
      inventory: localReleaseDifferenceInventory(),
      error: undefined,
      loading: false,
    });
    await Promise.resolve();

    const product = host.querySelector<HTMLElement>("[data-shell-surface-host]");
    const releaseCount = product?.querySelector<HTMLElement>(
      ".system-menu__release-count",
    );
    expect(releaseCount?.textContent).toBe("1");
    expect(releaseCount?.getAttribute("aria-label")).toBe(
      "1 local plugin release difference ready for review",
    );

    const systemMenu = product?.querySelector<HTMLDetailsElement>(".system-menu");
    systemMenu?.querySelector<HTMLElement>(":scope > summary")?.click();
    button(product, "Review local release differences (1)").click();

    expect(systemMenu?.open).toBe(false);
    expect(product?.querySelector<HTMLDialogElement>(".system-modal")?.open).toBe(
      true,
    );
    expect(
      (captured.systemProps?.sectionRequest as
        | { section?: string }
        | undefined)?.section,
    ).toBe("plugins");
  });

  test("routes an installed bundled module through System and restores visible System focus", async () => {
    const runtimeDisposed = vi.fn();
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(
      render(
        () =>
          ProductSurfaceHost({
            ...emptyOperations,
            systemModules: [systemModuleRegistration(runtimeDisposed)],
          }),
        host,
      ),
    );
    const publishInventory = captured.systemProps?.onInventoryStateChange;
    expect(publishInventory).toBeTypeOf("function");
    (publishInventory as (state: {
      inventory: PluginInventory;
      error: undefined;
      loading: false;
    }) => void)({
      inventory: memoryInventory(),
      error: undefined,
      loading: false,
    });
    await Promise.resolve();

    const product = host.querySelector<HTMLElement>("[data-shell-surface-host]");
    const systemMenu = product?.querySelector<HTMLDetailsElement>(".system-menu");
    const systemSummary = systemMenu?.querySelector<HTMLElement>(":scope > summary");
    systemSummary?.click();
    const modulesSummary = Array.from(
      systemMenu?.querySelectorAll<HTMLElement>(".system-menu__submenu > summary") ?? [],
    ).find((summary) => summary.textContent?.includes("Modules"));
    modulesSummary?.click();
    button(product, "Memory manager").click();
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Memory manager content") === true,
    );
    expect(systemMenu?.open).toBe(false);

    const close = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Close module manager"]',
    );
    close?.click();
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(systemSummary);
  });
});

function systemModuleRegistration(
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

function memoryInventory(): PluginInventory {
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

function localReleaseDifferenceInventory(): PluginInventory {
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

function button(root: Element | null, label: string): HTMLButtonElement {
  const match = Array.from(root?.querySelectorAll("button") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Button ${label} was not found.`);
  }
  return match;
}

function submenu(root: Element | null, label: string): HTMLDetailsElement {
  const match = Array.from(
    root?.querySelectorAll<HTMLDetailsElement>(".system-menu__submenu") ?? [],
  ).find(
    (candidate) =>
      candidate
        .querySelector<HTMLElement>(":scope > summary > span:first-child")
        ?.textContent?.trim() === label,
  );
  if (!(match instanceof HTMLDetailsElement)) {
    throw new Error(`Submenu ${label} was not found.`);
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

async function waitFor(predicate: () => boolean, timeoutMs = 1_000) {
  const deadline = performance.now() + timeoutMs;
  while (!predicate()) {
    if (performance.now() > deadline) {
      throw new Error("Timed out waiting for SurfaceHost state.");
    }
    await new Promise((resolve) => window.setTimeout(resolve, 2));
  }
}
