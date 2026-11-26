import type { IndexingNoticeSource } from "../../contracts/relevance/recovery";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import {
  afterEach,
  describe,
  expect,
  test,
  vi,
} from "vitest";

import {
  localReleaseDifferenceInventory,
  memoryInventory,
  systemModuleRegistration,
} from "./surfaceHost.test.fixture";
import type {
  FunctionToolProfileDetailsRequest,
  OpenFunctionToolProfileDetails,
} from "../../contracts/functionTools/profileNavigation";
import type { OnboardingApplyResult } from "../../contracts/onboarding/onboarding";
import type { PluginInventory } from "../../contracts/plugins/pluginSystem";
import type { RelevanceIndex } from "../../contracts/relevance/reindex";
import type { OperationalFailureOperations, OperationalStatusSnapshot } from "../../bridge/operational/types";
import { ProductSurfaceHost } from "./SurfaceHost";
import { createProfileLoadNotice } from "../../modules/agentic/profiles/ProfileLoadNotice";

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
  },
}));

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
    document.documentElement.removeAttribute("data-skin");
    window.localStorage.clear();
    captured.onboardingProps = undefined;
    captured.systemProps = undefined;
    captured.workspaceProps = undefined;
  });

  test("status refresh retains the mounted workspace and settings dialogs", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const read = vi.fn().mockResolvedValue({ mode: "normal", unresolvedCount: 0, failures: [], observedAt: "2026-09-24T12:00:00Z", nextCursor: null });
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, operationalFailures: {
      acknowledgeReportingGap: vi.fn(), readOperationalStatus: read, readOperationalFailureHistory: vi.fn(), requestOperationalRecovery: vi.fn(),
    } }), host));
    await waitFor(() => captured.systemProps?.operationalStatusUnavailable === false);
    const workspace = host.querySelector('[data-workspace-surface]');
    const settings = document.body.querySelector('[data-system-surface]');
    for (let refresh = 0; refresh < 3; refresh++) {
      const calls = read.mock.calls.length;
      window.dispatchEvent(new Event("focus"));
      await waitFor(() => read.mock.calls.length > calls);
      await Promise.resolve();
      expect(host.querySelector('[data-workspace-surface]')).toBe(workspace);
      expect(document.body.querySelector('[data-system-surface]')).toBe(settings);
    }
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

  test("composes the Kobalte System menu with routed settings and persistent appearance choices", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const product = host.querySelector<HTMLElement>("[data-shell-surface-host]")!;
    expect(product.querySelector<HTMLImageElement>(".product-brand__mark")?.src).toContain("/branespace-mark.png");
    expect(product.querySelector('.product-brand[role="img"][aria-label="Branespace"]')?.textContent).toBe("");
    expect(product.querySelector(".product-toolbar-tabs")).not.toBeNull();
    expect(product.querySelector('[aria-label="Choose workspace"]')).toBeNull();
    expect(product.querySelector('[data-workspace-surface]')).not.toBeNull();
    expect(product.querySelector('details.system-menu')).toBeNull();
    const workspace = product.querySelector<HTMLElement>("#product-workspace-surface")!;
    expect(workspace.hidden).toBe(false);
    expect(document.querySelector(".system-modal")).toBeNull();

    expect(workspace.querySelector("[data-onboarding-surface]")).toBeNull();
    (captured.workspaceProps?.onUtilityStateChange as (state: unknown) => void)({
      activeSessionId: "11111111-1111-4111-8111-111111111111", archiveDialogOpen: false,
      archivedSessionCount: 3, busy: false, safeMode: false, spatialEnabled: false,
    });
    expect(captured.systemProps?.relevanceAuthorizationFocus).toEqual({sessionId: "11111111-1111-4111-8111-111111111111"});
    const trigger = openSystemMenu(product);
    expect(trigger.getAttribute("aria-haspopup")).toBe("true");
    expect(document.querySelector('[role="menu"]')).not.toBeNull();
    expect(menuItem("Operational status").querySelector("svg")?.getAttribute("data-tone")).toBe("warning");
    expect([...document.querySelectorAll('[role="menuitem"]')].map(item => item.textContent?.trim())).toEqual([
      "Notification Center", "Modules", "Settings", "ThemesLunar", "Operational status", "Restart", "About",
    ]);
    const settings = openSubmenu("Settings");
    expect([...settings.querySelectorAll('[role="menuitem"], hr, [role="separator"]')]
      .map(item => item.matches('hr, [role="separator"]') ? "separator" : item.textContent?.trim())).toEqual([
      "All settings", "separator", "Registries", "Plugins Manager", "Connections", "Paired Browsers", "Data Authority",
      "Permissions", "Profiles", "Managed Hosts", "separator", "Archived conversations (3)",
      "Enable spatial", "Enter safe mode", "separator", "Onboarding Wizard",
    ]);
    selectMenuItem("All settings");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector(".system-modal")).not.toBeNull();
    expect((captured.systemProps?.sectionRequest as {section: string}).section).toBe("overview");
    button(document.body, "Close settings").click();
    expect(document.querySelector(".system-modal")).toBeNull();

    openSystemMenu(product);
    openSubmenu("Themes");
    expect(menuItem("Lunar").getAttribute("aria-checked")).toBe("true");
    const retainedWorkspace = product.querySelector("[data-workspace-surface]");
    for (const [label, skin] of [["Pearl", "pearl"], ["Eclipse", "eclipse"], ["Lunar", "lunar"]]) {
      selectMenuItem(label!);
      expect(document.documentElement.dataset.skin).toBe(skin);
      expect(JSON.parse(window.localStorage.getItem("branespace.shell.theme.v1")!)).toMatchObject({skin});
      expect(product.querySelector("[data-workspace-surface]")).toBe(retainedWorkspace);
      expect(trigger.getAttribute("aria-expanded")).toBe("true");
      expect(menuItem(label!).getAttribute("aria-checked")).toBe("true");
    }
    selectMenuItem("Comfortable");
    selectMenuItem("A touch of glass");
    selectMenuItem("Reduce motion");
    expect(JSON.parse(window.localStorage.getItem("branespace.shell.theme.v1")!)).toMatchObject({density:"comfortable",glass:true,motion:"reduced"});
    expect(menuItem("A touch of glass").getAttribute("aria-checked")).toBe("true");
    key(menuItem("Lunar"), "ArrowLeft");
    key(menuItem("About"), "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
    openSystemMenu(product);
    openSubmenu("Settings");
    selectMenuItem("Onboarding Wizard");
    expect(captured.onboardingProps?.openRequest).toBe(1);
    expect(document.querySelector(".system-modal")).toBeNull();
    expect(workspace.hidden).toBe(false);

    (captured.workspaceProps?.onOpenOperationalStatus as () => void)();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer[data-expanded]") !== null);
    const statusDialog = document.querySelector<HTMLDivElement>(".system-agenda-dialog-layer")!;
    expect(document.getElementById(statusDialog.getAttribute("aria-labelledby")!)?.textContent).toBe("Operational status");
    button(statusDialog, "Close operational status").click();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") === null);
    expect(document.querySelector(".system-modal")).toBeNull();

    (captured.workspaceProps?.onOpenRelevancePermissions as () => void)();
    expect(document.querySelector(".system-modal")).not.toBeNull();
    expect((captured.systemProps?.sectionRequest as {section: string}).section).toBe("permissions");
    expect(captured.systemProps?.sectionRequest).toMatchObject({ permissionCategory: "query" });
    button(document.body, "Close settings").click();
    (captured.workspaceProps?.onOpenPlugins as () => void)();
    expect(document.querySelector(".system-modal")).not.toBeNull();
    expect(captured.systemProps?.sectionRequest).toMatchObject({ section: "plugins" });
    button(document.body, "Close settings").click();
    openSystemMenu(product);
    openSubmenu("Settings");
    selectMenuItem("Archived conversations (3)");
    expect((captured.workspaceProps?.utilityRequest as {command:string}).command).toBe("open-archive");
    (captured.workspaceProps?.onArchiveDialogClose as () => void)();
    await waitFor(() => document.activeElement === trigger);
    openSystemMenu(product);
    openSubmenu("Settings");
    selectMenuItem("Enable spatial");
    expect((captured.workspaceProps?.utilityRequest as {command:string}).command).toBe("toggle-spatial");
  });

  test("opens Notification Center first in System and restores keyboard focus without effects", async () => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const trigger = openSystemMenu(host);
    expect(document.querySelector('[role="menuitem"]')?.textContent).toBe("Notification Center");
    expect(menuItem("Notification Center").getAttribute("aria-haspopup")).toBe("dialog");
    selectMenuItem("Notification Center");
    await waitFor(() => document.querySelector('[role="tablist"][aria-label="Notification Center sections"]') !== null);
    const center = document.querySelector<HTMLDivElement>('[role="dialog"]')!;
    expect(document.getElementById(center.getAttribute("aria-labelledby")!)?.textContent).toBe("Notification Center");
    expect(center.textContent).toContain("Notifications are unavailable");
    const close = button(center, "Close Notification Center");
    await waitFor(() => document.activeElement === close);
    key(close, "Escape");
    await waitFor(() => !center.isConnected && document.activeElement === trigger);
    vi.unstubAllGlobals();
  });

  test("opens About as a modal with release details and project links, then returns focus to System", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const workspace = host.querySelector("[data-workspace-surface]");
    const trigger = openSystemMenu(host);
    expect(menuItem("About").getAttribute("aria-haspopup")).toBe("dialog");
    selectMenuItem("About");

    await waitFor(() => document.querySelector(".system-agenda-dialog-layer[data-expanded]") !== null);
    const about = document.querySelector<HTMLDivElement>(".system-agenda-dialog-layer")!;
    expect(about.getAttribute("data-expanded")).toBe("");
    expect(about.getAttribute("aria-modal")).toBe("true");
    expect(document.getElementById(about.getAttribute("aria-labelledby")!)?.textContent).toBe("About branespace.ai");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    expect([...about.querySelectorAll<HTMLImageElement>(".about-dialog__logo img")].map(img => [img.getAttribute("src"), img.alt]))
      .toEqual([["/branespace-unified-gradient-on-dark.svg", "branespace.ai"], ["/branespace-unified-gradient-on-light.svg", ""]]);
    const displayedVersion = about.querySelector("td")?.textContent;
    const releaseIdentity = readFileSync(resolve(process.cwd(), "../../branespace/release_identity/__init__.py"), "utf8");
    expect(displayedVersion).toBeTruthy();
    expect(releaseIdentity).toContain(`__version__ = "${displayedVersion}"`);
    expect(about.textContent).not.toContain("Coming soon");
    for (const [label, href] of [
      ["AGPL-3.0-only", "https://github.com/branespaceai/branespace/blob/main/LICENSE"],
      ["GitHub organization", "https://github.com/branespaceai"],
      ["Source code", "https://github.com/branespaceai/branespace"],
      ["Website", "https://branespace.ai/"],
      ["Documentation", "https://docs.branespace.ai/"],
      ["Plugin registry", "https://registry.branespace.ai/"],
    ]) {
      expect(link(about, label!)).toMatchObject({ href, rel: "noopener noreferrer", target: "_blank" });
    }
    const close = button(about, "Close About");
    await waitFor(() => document.activeElement === close);
    key(close, "Escape");
    await waitFor(() => !about.isConnected && document.activeElement === trigger);

    openSystemMenu(host);
    selectMenuItem("About");
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer[data-expanded]") !== null);
    button(document.body, "Close About").click();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") === null && document.activeElement === trigger);
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
  });

  test("shows operational issues on System and opens status between Themes and About", async () => {
    const normal: OperationalStatusSnapshot = { mode: "normal", unresolvedCount: 0, failures: [],
      observedAt: "2026-09-21T09:00:00Z", nextCursor: null };
    const operations: OperationalFailureOperations = {
      acknowledgeReportingGap: vi.fn(), readOperationalStatus: vi.fn().mockResolvedValue(normal),
      readOperationalFailureHistory: vi.fn(),
      requestOperationalRecovery: vi.fn(),
    };
    const read = vi.mocked(operations.readOperationalStatus);
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, operationalFailures: operations }), host));
    await waitFor(() => read.mock.calls.length === 1);
    await Promise.resolve();
    const trigger = button(host, "Open System menu");
    const workspace = host.querySelector("[data-workspace-surface]");
    expect(host.querySelector(".operational-status")).toBeNull();
    expect(trigger.querySelector(".system-menu__issue-count")).toBeNull();
    expect(captured.systemProps?.operationalIssueCount).toBe(0);
    expect(captured.systemProps?.operationalStatusUnavailable).toBe(false);
    openSystemMenu(host);
    expect(menuItem("Operational status").getAttribute("aria-label")).toBe("Operational status: Normal");
    expect(menuItem("Operational status").querySelector("svg")?.getAttribute("data-tone")).toBe("success");
    key(menuItem("Operational status"), "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");

    // The global total must stay visible even with the menu closed and an empty page.
    read.mockResolvedValue({ ...normal, mode: "alternate", unresolvedCount: 51 });
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => trigger.querySelector(".system-menu__issue-count")?.textContent === "51");
    const badge = trigger.querySelector<HTMLElement>(".system-menu__issue-count")!;
    expect(captured.systemProps?.operationalIssueCount).toBe(51);
    expect(badge.getAttribute("aria-label")).toBe("51 operational issues need attention");
    expect(trigger.getAttribute("aria-describedby")).toBe(badge.id);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);

    openSystemMenu(host);
    const statusItem = menuItem("Operational status");
    expect(statusItem.getAttribute("aria-haspopup")).toBe("dialog");
    expect(statusItem.getAttribute("aria-label")).toBe("Operational status: Alternate · 51");
    expect(statusItem.querySelector("svg")?.getAttribute("data-tone")).toBe("danger");
    expect(statusItem.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
    expect(statusItem.previousElementSibling?.matches("hr, [role='separator']")).toBe(true);
    expect(statusItem.previousElementSibling?.previousElementSibling?.textContent).toContain("Themes");
    expect(statusItem.nextElementSibling?.matches("hr, [role='separator']")).toBe(true);
    expect(statusItem.nextElementSibling?.nextElementSibling?.textContent).toBe("Restart");
    expect(menuItem("Restart").nextElementSibling?.matches("hr, [role='separator']")).toBe(true);
    expect(menuItem("Restart").nextElementSibling?.nextElementSibling?.textContent).toBe("About");
    const menu = statusItem.closest("[role='menu']");
    read.mockResolvedValue({ ...normal, mode: "alternate", unresolvedCount: 1 });
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => badge.textContent === "1");
    expect(badge.getAttribute("aria-label")).toBe("1 operational issue needs attention");
    expect(menuItem("Operational status")).toBe(statusItem);
    expect(statusItem.closest("[role='menu']")).toBe(menu);
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    expect(statusItem.getAttribute("aria-label")).toBe("Operational status: Alternate · 1");
    selectMenuItem("Operational status");
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer[data-expanded]") !== null);
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    const dialog = document.querySelector<HTMLDivElement>(".system-agenda-dialog-layer")!;
    expect(document.getElementById(dialog.getAttribute("aria-labelledby")!)?.textContent).toBe("Operational status");
    await new Promise(resolve => setTimeout(resolve, 0));
    key(button(dialog, "Close operational status"), "Escape");
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") === null);
    await waitFor(() => document.activeElement === trigger);

    // A failed read must not clear known issues or imply a return to Normal law.
    read.mockRejectedValue(new Error("status unavailable"));
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => badge.getAttribute("aria-label")?.startsWith("Last known:") === true);
    expect(badge.textContent).toBe("1");
    expect(captured.systemProps?.operationalIssueCount).toBe(1);
    expect(captured.systemProps?.operationalStatusUnavailable).toBe(true);
    openSystemMenu(host);
    expect(menuItem("Operational status").getAttribute("aria-label")).toBe("Operational status: Status unavailable");
    expect(menuItem("Operational status").querySelector("svg")?.getAttribute("data-tone")).toBe("warning");
    key(menuItem("Operational status"), "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");

    read.mockResolvedValue(normal);
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => trigger.querySelector(".system-menu__issue-count") === null);
    expect(trigger.hasAttribute("aria-describedby")).toBe(false);
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    expect(operations.requestOperationalRecovery).not.toHaveBeenCalled();
  });

  test("clears the System menu warning when the last issue is dismissed and shows it on a new revision", async () => {
    const observedAt = "2026-11-24T12:00:00Z";
    const issue = {
      id: "issue-one", revision: 1, status: "unresolved" as const, pluginId: "example.relevance",
      operation: "lookup", scopeLabel: "Related items", title: "Lookup unavailable", detail: "The lookup failed.",
      firstObservedAt: observedAt, lastObservedAt: observedAt, actions: [], pendingRecovery: null,
    };
    const secondIssue = { ...issue, id: "issue-two", title: "Index unavailable" };
    const page = {
      mode: "alternate", unresolvedCount: 2, observedAt, nextCursor: null,
      projection: { historyId: "a".repeat(64), revision: 2 },
      failures: [issue, secondIssue],
    } satisfies OperationalStatusSnapshot;
    const read = vi.fn<OperationalFailureOperations["readOperationalStatus"]>().mockResolvedValue(page);
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, operationalFailures: {
      readOperationalStatus: read, acknowledgeReportingGap: vi.fn(),
      readOperationalFailureHistory: vi.fn(), requestOperationalRecovery: vi.fn(),
    } }), host));

    const trigger = button(host, "Open System menu");
    const badge = () => trigger.querySelector(".system-menu__issue-count");
    const icon = () => menuItem("Operational status").querySelector(".system-menu__status-icon");
    await waitFor(() => badge()?.textContent === "2");
    openSystemMenu(host);
    selectMenuItem("Operational status");
    await waitFor(() => document.querySelector("[data-operational-failure]") !== null);
    button(document.body, "Dismiss warning: Lookup unavailable").click();
    expect(badge()?.textContent).toBe("1");
    button(document.body, "Dismiss warning: Index unavailable").click();
    expect(badge()).toBeNull();
    button(document.body, "Continue").click();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") === null);
    openSystemMenu(host);
    expect(icon()).toBeNull();
    expect(menuItem("Operational status").getAttribute("aria-label")).toBe("Operational status: All warnings dismissed");
    expect(captured.systemProps?.operationalIssueCount).toBe(2);

    read.mockResolvedValue({ ...page, mode: "incomplete", reportingCoverage: {
      gapId: "b".repeat(64), historyDigest: "c".repeat(64), acknowledged: false, acknowledgedAt: null,
      acknowledgementEventId: null, stage: "unknown", reportDigest: null,
      diagnostics: ["unavailable", "unavailable", "unavailable"],
    } });
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => icon()?.getAttribute("data-tone") === "warning");
    expect(badge()).toBeNull();

    read.mockResolvedValue({ ...page, projection: { ...page.projection, revision: 3 },
      failures: [{ ...issue, revision: 2 }, secondIssue] });
    window.dispatchEvent(new Event("focus"));
    await waitFor(() => badge()?.textContent === "1");
    expect(icon()?.getAttribute("data-tone")).toBe("danger");
  });

  test("opens operational status from Health and restores focus after closing it", async () => {
    const operations: OperationalFailureOperations = {
      acknowledgeReportingGap: vi.fn(), readOperationalStatus: vi.fn().mockResolvedValue({ mode: "normal", unresolvedCount: 0,
        observedAt: "2026-09-21T09:00:00Z", failures: [], nextCursor: null }),
      readOperationalFailureHistory: vi.fn(), requestOperationalRecovery: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, operationalFailures: operations }), host));
    const trigger = openSystemMenu(host);
    openSubmenu("Settings");
    selectMenuItem("All settings");
    await waitFor(() => document.querySelector(".system-modal") !== null);
    button(document.body, "Open operational status").click();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") !== null);
    expect(document.querySelector(".system-modal")).toBeNull();
    expect(document.querySelectorAll('[role="dialog"]')).toHaveLength(1);
    expect(document.querySelector(".system-agenda-dialog-layer")?.textContent)
      .toContain("No unresolved observed failures");
    expect(operations.readOperationalStatus).toHaveBeenCalledTimes(2);
    expect(operations.requestOperationalRecovery).not.toHaveBeenCalled();
    button(document.body, "Close operational status").click();
    await waitFor(() => document.querySelector(".system-agenda-dialog-layer") === null);
    await waitFor(() => document.activeElement === trigger);
  });

  test("preserves workspace action guards while the System menu is open", () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const publish = captured.workspaceProps?.onUtilityStateChange as (state: unknown) => void;
    const state = { archiveDialogOpen: false, archivedSessionCount: 2, busy: true, safeMode: false, spatialEnabled: false };
    publish(state);
    openSystemMenu(host);
    openSubmenu("Settings");
    for (const label of ["Archived conversations (2)", "Enable spatial", "Enter safe mode"]) {
      expect(menuItem(label).getAttribute("aria-disabled")).toBe("true");
      selectMenuItem(label);
    }
    expect(captured.workspaceProps?.utilityRequest).toBeUndefined();
    publish({ ...state, busy: false, safeMode: true });
    expect(menuItem("Enable spatial").getAttribute("aria-disabled")).toBe("true");
    expect(menuItem("Archived conversations (2)").getAttribute("aria-disabled")).not.toBe("true");
    selectMenuItem("Leave safe mode");
    expect((captured.workspaceProps?.utilityRequest as { command: string }).command).toBe("toggle-safe-mode");
  });

  test("keeps document-owned preferences after a surface unmount", async () => {
    window.localStorage.setItem("branespace.shell.theme.v1", "light");
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(() => ProductSurfaceHost(emptyOperations), host);
    await Promise.resolve();
    expect(document.documentElement.dataset.skin).toBe("pearl");
    dispose();
    expect(document.documentElement.dataset.skin).toBe("pearl");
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

  test("routes conversation indexing review to the rebuild dialog and publishes completed index changes", async () => {
    let index: RelevanceIndex = { sourcePluginId: "example.conversations", ownerPluginId: "example.relevance",
      embeddingProviderId: "example.embedding", embeddingModelId: "model-b", externalEgress: false,
      state: "needs_reindex", needsReindex: true, targetKey: "target", confirmationDigest: "confirmation",
      jobId: "old-job", completedRevisions: null, totalRevisions: null, canReindex: true };
    const blocked: RelevanceIndex = { ...index, sourcePluginId: "example.blocked_records",
      state: "outcome_unknown", needsReindex: false, canReindex: false };
    const relevanceIndexes = { inspectRelevanceIndexes: vi.fn(async () => [index, blocked]), startRelevanceReindex: vi.fn() };
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, relevanceIndexes }), host));
    await waitFor(() => (captured.workspaceProps?.indexingNotice as IndexingNoticeSource)?.neededCount() === 1);
    expect(host.querySelector(".indexing-notice")).toBeNull();
    const previousIndexRevision = captured.workspaceProps?.relevanceIndexRevision as number;
    const previousAuthorizationRevision = captured.workspaceProps?.relevanceAuthorizationRevision;
    (captured.workspaceProps?.indexingNotice as IndexingNoticeSource).review(true);
    expect(document.body.textContent).toContain("example.blocked_records");
    expect(document.body.textContent).toContain("The model or plugin setup has changed.");
    expect(document.querySelector(".system-modal")?.getAttribute("aria-hidden")).not.toBe("false");
    expect(relevanceIndexes.startRelevanceReindex).not.toHaveBeenCalled();
    index = { ...index, state: "ready", needsReindex: false, jobId: "new-job" };
    [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent === "Refresh status")!.click();
    await waitFor(() => (captured.workspaceProps?.relevanceIndexRevision as number) > previousIndexRevision);
    expect(captured.workspaceProps?.relevanceAuthorizationRevision).toBe(previousAuthorizationRevision);
    expect((captured.workspaceProps?.indexingNotice as IndexingNoticeSource).neededCount()).toBe(0);
  });

  test("local profile and permission changes immediately reconcile index inventory", async () => {
    const relevanceIndexes = { inspectRelevanceIndexes: vi.fn(async () => []), startRelevanceReindex: vi.fn() };
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({ ...emptyOperations, relevanceIndexes }), host));
    await waitFor(() => relevanceIndexes.inspectRelevanceIndexes.mock.calls.length === 1);
    (captured.systemProps?.onRunProfilesChanged as () => void)();
    await waitFor(() => relevanceIndexes.inspectRelevanceIndexes.mock.calls.length === 2);
    (captured.systemProps?.onRelevanceAuthorizationChanged as () => void)();
    await waitFor(() => relevanceIndexes.inspectRelevanceIndexes.mock.calls.length === 3);
    expect(relevanceIndexes.startRelevanceReindex).not.toHaveBeenCalled();
  });

  test("light-dismisses System, restores keyboard focus, and closes other shell popups", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const product = host.querySelector<HTMLElement>("[data-shell-surface-host]")!;
    const tab = product.querySelector<HTMLDetailsElement>("[data-workspace-surface] .entity-card-menu")!;
    tab.querySelector<HTMLElement>("summary")!.click();
    expect(tab.open).toBe(true);
    const trigger = openSystemMenu(product);
    expect(tab.open).toBe(false);
    await new Promise(resolve => setTimeout(resolve, 0));
    product.querySelector(".product-stage")!.dispatchEvent(new MouseEvent("pointerdown", {button:0,bubbles:true}));
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
    openSystemMenu(product);
    key(trigger, "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
    await waitFor(() => document.activeElement === trigger);
    key(trigger, "ArrowDown");
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    key(menuItem("Modules"), "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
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
    const systemSummary = product!.querySelector<HTMLButtonElement>(".system-menu__trigger")!;
    const routes = [
      ["Registries", "registries", "close"],
      ["Plugins Manager", "plugins", "cancel"],
      ["Connections", "connections", "backdrop"],
      ["Data Authority", "data-authority", "close"],
      ["Profiles", "profiles", "escape"],
      ["Managed Hosts", "managed-hosts", "close"],
      ["All settings", "overview", "close"],
    ] as const;

    for (const [label, section, dismissal] of routes) {
      openSystemMenu(product!);
      openSubmenu("Settings");
      selectMenuItem(label);
      const dialog = document.querySelector<HTMLDivElement>(".system-modal")!;
      expect(dialog.getAttribute("aria-modal")).toBe("true");
      await new Promise(resolve => setTimeout(resolve, 0));
      expect(systemSummary.getAttribute("aria-expanded")).toBe("false");
      expect(
        (captured.systemProps?.sectionRequest as
          | { section?: string }
          | undefined)?.section,
      ).toBe(section);

      if (dismissal === "cancel") {
        const cancel = new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true });
        dialog?.dispatchEvent(cancel);
      } else if (dismissal === "backdrop") {
        document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
      } else if (dismissal === "escape") {
        dialog?.dispatchEvent(
          new KeyboardEvent("keydown", {
            key: "Escape",
            bubbles: true,
            cancelable: true,
          }),
        );
      } else {
        button(document.body, "Close settings").click();
      }

      expect(document.querySelector(".system-modal")).toBeNull();
      await new Promise((resolve) => window.setTimeout(resolve, 0));
      expect(document.activeElement).toBe(systemSummary);
    }
  });

  test("the composer recovery link opens Run profiles in place and receives focus when Settings closes", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const workspace = host.querySelector<HTMLElement>("[data-workspace-surface]")!;
    const draft = document.createElement("textarea");
    draft.value = "Finish writing this later";
    const notice = createProfileLoadNotice(vi.fn(), captured.workspaceProps!.onOpenProfiles as (origin: HTMLAnchorElement) => void);
    activeDisposers.push(notice.dispose);
    workspace.append(draft, notice.element);
    notice.showProfileIssue("Profile unavailable");
    const link = notice.element.querySelector("a")!;
    expect(notice.element.querySelector(".br-collapsible")).toBeNull();
    link.focus();
    link.click();
    expect(captured.systemProps?.sectionRequest).toMatchObject({ section: "profiles", profileCategory: "run" });
    expect(document.querySelector(".system-modal")).not.toBeNull();
    button(document.body, "Close settings").click();
    await new Promise(resolve => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(link);
    expect(draft.isConnected).toBe(true);
    expect(draft.value).toBe("Finish writing this later");
  });

  test("opening the Profiles link as a URL consumes only the settings request", () => {
    const original = window.location.href;
    const state = window.history.state;
    try {
      window.history.replaceState({ test: "draft" }, "", "?session=existing&settings=profiles");
      const host = document.createElement("div");
      document.body.append(host);
      activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
      expect(captured.systemProps?.sectionRequest).toMatchObject({ section: "profiles", profileCategory: "run" });
      expect(window.location.search).toBe("?session=existing");
      expect(window.history.state).toEqual({ test: "draft" });
    } finally {
      window.history.replaceState(state, "", original);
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
    expect(document.querySelector<HTMLDivElement>(".system-modal")?.hasAttribute("data-expanded") ?? false).toBe(true);
    button(document.body, "Close settings").click();
    await completion;
    expect(completed).toHaveBeenCalledExactlyOnceWith("closed");
    expect(document.querySelector(".system-modal")).toBeNull();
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
    button(document.body, "Close settings").click();
    await expect(second).resolves.toBe("closed");

    const replacedBySettings = open(target);
    openSystemMenu(host);
    openSubmenu("Settings");
    selectMenuItem("Profiles");
    await expect(replacedBySettings).resolves.toBe("cancelled");
    button(document.body, "Close settings").click();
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
    button(document.body, "Close settings").click();
    await expect(retired).resolves.toBe("cancelled");
    await expect(open(target)).resolves.toBe("cancelled");
    expect(document.querySelector<HTMLDivElement>(".system-modal")?.hasAttribute("data-expanded") ?? false).toBe(false);
    setAuthorityState("active");
    const pending = open(target);
    dispose();
    await expect(pending).resolves.toBe("cancelled");
    await expect(open(target)).resolves.toBe("cancelled");
  });

  test("Escape completes its review and reopening creates a fresh modal", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const open = captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails;
    const target: FunctionToolProfileDetailsRequest = {
      presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
      computerAllowance: 3, delegationLifetimeSeconds: 420,
    };
    const first = open(target);
    const dialog = document.querySelector<HTMLDivElement>(".system-modal")!;
    key(button(dialog, "Close system settings"), "Escape");
    await expect(first).resolves.toBe("closed");
    const second = open(target);
    const completed = vi.fn();
    void second.then(completed);
    expect(document.querySelector(".system-modal")).not.toBe(dialog);
    await Promise.resolve();
    expect(document.querySelector(".system-modal")).not.toBeNull();
    expect(completed).not.toHaveBeenCalled();
    button(document.body, "Close settings").click();
    await expect(second).resolves.toBe("closed");
  });

  test.each(["composer", "profile details"])("opens generic run controls from %s and returns focus without changing its draft", async (origin) => {
    const defaults = {
      getSnapshot: vi.fn(), refresh: vi.fn(), subscribe: vi.fn(),
    };
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost({
      ...emptyOperations, runControls: defaults,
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
    expect(captured.workspaceProps?.runControls).toBe(defaults);
    expect(captured.systemProps?.runControls).toBe(defaults);
    if (origin === "profile details") {
      void (captured.workspaceProps?.onOpenFunctionToolProfileDetails as OpenFunctionToolProfileDetails)({
        presetId: `preset_${"1".repeat(32)}`, expectedRevision: `rev_${"2".repeat(32)}`,
        computerAllowance: 3, delegationLifetimeSeconds: 420,
      });
      expect(document.querySelector<HTMLDivElement>(".system-modal")?.hasAttribute("data-expanded") ?? false).toBe(true);
    }
    const open = (origin === "composer" ? captured.workspaceProps : captured.systemProps)?.onOpenRunControls as () => void;
    expect(open).toBeTypeOf("function");
    open();
    await waitFor(() => document.querySelector('[aria-label="Response construction selection"]') !== null);
    expect(document.querySelector<HTMLDivElement>(".system-modal")?.hasAttribute("data-expanded") ?? false).toBe(false);
    document.body.querySelector<HTMLButtonElement>('button[aria-label="Close run controls"]')?.click();
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(trigger);
    expect(draft.value).toBe("Keep my draft.");
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    expect(defaults.refresh).not.toHaveBeenCalled();
  });

  test("explains unavailable run controls without replacing the workspace", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    expect(captured.systemProps?.runControls).toBeUndefined();
    (captured.systemProps?.onInventoryStateChange as (value: unknown) => void)({
      inventory: memoryInventory(), loading: false, error: undefined,
    });
    (captured.workspaceProps?.onOpenRunControls as () => void)();
    expect(document.body.textContent).toContain("Run controls are unavailable");
    expect(host.querySelector("[data-workspace-surface]")).not.toBeNull();
    button(document.body, "Close run controls").click();
    expect(document.body.textContent).not.toContain("Run controls are unavailable");
  });

  test("run controls opens Capability contracts without choosing a concrete module", async () => {
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    (captured.workspaceProps?.onOpenRunControls as () => void)();
    button(document.body, "Capability contracts").click();
    expect(captured.systemProps?.sectionRequest).toMatchObject({ section: "profiles", profileCategory: "contracts" });
    expect(document.querySelector('[aria-label="Response construction selection"]')).toBeNull();
    expect(document.querySelector<HTMLDivElement>(".system-modal")?.hasAttribute("data-expanded")).toBe(true);
  });

  test("supports top-level Modules keyboard navigation and restores System focus on Escape", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const trigger = openSystemMenu(host);
    openSubmenu("Modules");
    const moduleMenu = document.querySelector<HTMLElement>('[role="menu"][aria-label="Modules"]')!;
    key(moduleMenu, "ArrowLeft");
    expect(menuItem("Modules").getAttribute("aria-expanded")).toBe("false");
    expect(trigger.getAttribute("aria-expanded")).toBe("true");
    key(menuItem("Modules"), "Escape");
    await waitFor(() => trigger.getAttribute("aria-expanded") === "false");
    await waitFor(() => document.activeElement === trigger);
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
    expect(product?.querySelector(".system-menu__issue-count")).toBeNull();

    const trigger = openSystemMenu(product!);
    selectMenuItem("Plugin updates (1)");
    expect(trigger.getAttribute("aria-expanded")).toBe("false");
    expect(document.querySelector<HTMLDivElement>(".system-modal")?.isConnected ?? false).toBe(
      true,
    );
    expect(
      (captured.systemProps?.sectionRequest as
        | { section?: string }
        | undefined)?.section,
    ).toBe("plugins");
  });

  test("opens the exact onboarding repair plugin without disposing setup or the conversation", async () => {
    const host = document.createElement("div"); document.body.append(host);
    activeDisposers.push(render(() => ProductSurfaceHost(emptyOperations), host));
    const setup = host.querySelector("[data-onboarding-surface]");
    const workspace = host.querySelector("[data-workspace-surface]");
    const repairButton = document.createElement("button");
    repairButton.textContent = "Review plugin";
    setup!.append(repairButton);
    repairButton.focus();
    (captured.onboardingProps?.onOpenPluginRepair as (id: string) => void)("ai.example.provider");
    expect(captured.systemProps?.sectionRequest).toMatchObject({
      section: "plugins", pluginId: "ai.example.provider",
    });
    button(document.body, "Close settings").click();
    expect(host.querySelector("[data-onboarding-surface]")).toBe(setup);
    expect(host.querySelector("[data-workspace-surface]")).toBe(workspace);
    await waitFor(() => document.activeElement === repairButton);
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
    const systemSummary = openSystemMenu(product!);
    openSubmenu("Modules");
    selectMenuItem("Memory manager");
    await waitFor(
      () =>
        document.body
          .querySelector(".system-module-dialog__mount")
          ?.textContent?.includes("Memory manager content") === true,
    );
    expect(systemSummary.getAttribute("aria-expanded")).toBe("false");

    const close = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Close module manager"]',
    );
    close?.click();
    await waitFor(() => runtimeDisposed.mock.calls.length === 1);
    await new Promise((resolve) => window.setTimeout(resolve, 0));
    expect(document.activeElement).toBe(systemSummary);
  });
});

function button(root: Element | null, label: string): HTMLButtonElement {
  const match = Array.from(root?.querySelectorAll("button") ?? []).find(
    (candidate) => candidate.textContent?.trim() === label || candidate.getAttribute("aria-label") === label,
  );
  if (!(match instanceof HTMLButtonElement)) {
    throw new Error(`Button ${label} was not found.`);
  }
  return match;
}

function key(target: HTMLElement, value: string) {
  target.dispatchEvent(new KeyboardEvent("keydown", {key:value,bubbles:true,cancelable:true}));
}
function openSystemMenu(root: Element): HTMLButtonElement {
  const trigger = root.querySelector<HTMLButtonElement>(".system-menu__trigger")!;
  if (trigger.getAttribute("aria-expanded") !== "true") trigger.dispatchEvent(new MouseEvent("pointerdown", {button:0,bubbles:true}));
  return trigger;
}
function menuItem(label: string): HTMLElement {
  const item = [...document.querySelectorAll<HTMLElement>('[role^="menuitem"]')].find(item => item.textContent?.trim() === label ||
    (item.getAttribute("aria-haspopup") === "true" && item.firstElementChild?.textContent === label));
  if (!item) throw new Error(`Menu item ${label} was not found.`);
  return item;
}
function openSubmenu(label: string): HTMLElement {
  const trigger = menuItem(label);
  trigger.focus();
  key(trigger, "ArrowRight");
  const menu = document.getElementById(trigger.getAttribute("aria-controls") ?? "");
  if (!menu) throw new Error(`Submenu ${label} did not open.`);
  return menu;
}
function selectMenuItem(label: string) { key(menuItem(label), "Enter"); }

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
