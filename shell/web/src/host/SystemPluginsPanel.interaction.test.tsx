import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../contracts/pluginSystem";
import type {
  PluginRegistryOperations,
  PluginRegistrySource,
} from "../contracts/pluginRegistry";
import { SystemPluginsPanel } from "./SystemPluginsPanel";

const disposers: Array<() => void> = [];

describe("SystemPluginsPanel dense inventory projection", () => {
  afterEach(() => {
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test("searches the complete inventory while rendering a bounded first page", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    renderPanel(
      host,
      inventory(
        Array.from({ length: 60 }, (_, index) =>
          plugin(index, { installed: true }),
        ),
      ),
    );

    expect(host.querySelectorAll(".plugin-card")).toHaveLength(48);
    expect(host.textContent).toContain("Show 12 more");

    const search = host.querySelector<HTMLInputElement>('input[type="search"]');
    expect(search?.getAttribute("placeholder")).toBe(
      "Search installed plugins",
    );
    setInput(search, "Plugin 59");
    await Promise.resolve();

    expect(host.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(host.textContent).toContain("Plugin 59");
    expect(host.textContent).toContain("1 of 60");

    setInput(search, "");
    await Promise.resolve();
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(48);

    button(host, "Show 12 more").click();
    await Promise.resolve();
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(60);
  });

  test("filters installed and available plugins before applying search", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    renderPanel(
      host,
      inventory([
        plugin(0, { installed: true, enabled: true, activated: true, runtimeLoaded: true }),
        plugin(1, { installed: true }),
        plugin(2),
        plugin(3),
        plugin(4, { installed: null }),
      ]),
    );

    expect(selectedTab(host)?.textContent).toContain("Installed");
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(2);
    expect(host.textContent).toContain("Plugin 0");
    expect(host.textContent).not.toContain("Plugin 2");
    expect(host.querySelector(".plugin-phases")).toBeNull();
    expect(host.querySelector(".system-section-heading")).toBeNull();

    button(host, "Available 2").click();
    await Promise.resolve();

    expect(selectedTab(host)?.textContent).toContain("Available");
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(2);
    expect(host.textContent).toContain("Plugin 2");
    expect(host.textContent).not.toContain("Plugin 0");
    expect(host.textContent).not.toContain("Plugin 4");

    const search = host.querySelector<HTMLInputElement>('input[type="search"]');
    expect(search?.getAttribute("placeholder")).toBe(
      "Search available plugins",
    );
    setInput(search, "Plugin 3");
    await Promise.resolve();
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(host.textContent).toContain("1 of 2");

    setInput(search, "");
    await Promise.resolve();
    button(host, "All 5").click();
    await Promise.resolve();
    expect(host.querySelectorAll(".plugin-card")).toHaveLength(5);
    expect(host.textContent).toContain("Plugin 4");
  });

  test("opens accessible plugin details from the card and keeps lifecycle actions in the menu", async () => {
    const dialog = document.createElement("dialog");
    dialog.setAttribute("open", "");
    document.body.append(dialog);
    const onAction = vi.fn();
    renderPanel(
      dialog,
      inventory([plugin(0, { installed: true })]),
      onAction,
    );

    const card = dialog.querySelector<HTMLElement>(".plugin-card");
    const summary = card?.querySelector<HTMLElement>(".plugin-card__summary");
    expect(summary?.textContent).toBe("Installed but disabled.");

    const openDetails = buttonByAriaLabel(dialog, "Open details for Plugin 0");
    openDetails.focus();
    openDetails.click();
    await Promise.resolve();

    const details = dialog.querySelector<HTMLDialogElement>(
      ".plugin-detail-dialog",
    );
    expect(details).not.toBeNull();
    expect(details?.getAttribute("aria-labelledby")).not.toBeNull();
    expect(details?.textContent).toContain("About");
    expect(details?.textContent).toContain("Installed but disabled.");
    expect(details?.textContent).toContain("SourceYes");
    expect(details?.textContent).toContain("InstalledYes");
    expect(details?.textContent).toContain("RuntimeNot loaded");
    expect(details?.textContent).toContain("Lifecycle actions are validated");

    buttonByAriaLabel(details!, "Close plugin details").click();
    await Promise.resolve();
    await Promise.resolve();
    expect(dialog.querySelector(".plugin-detail-dialog")).toBeNull();
    expect(document.activeElement).toBe(openDetails);

    buttonByAriaLabel(dialog, "Actions and details for Plugin 0").click();
    await Promise.resolve();

    const menu = dialog.querySelector<HTMLElement>('[role="menu"]');
    expect(menu).not.toBeNull();
    expect(card?.contains(menu ?? null)).toBe(false);
    expect(menu?.textContent).toContain("Open details");
    expect(menu?.textContent).not.toContain("SourceYes");
    expect(menu?.textContent).toContain("Lifecycle Actions");

    button(menu!, "Open details").click();
    await Promise.resolve();
    const detailsFromMenu = dialog.querySelector<HTMLDialogElement>(
      ".plugin-detail-dialog",
    );
    expect(detailsFromMenu).not.toBeNull();
    const parentEscape = vi.fn();
    dialog.addEventListener("keydown", parentEscape);
    const escapeEvent = new KeyboardEvent("keydown", {
      key: "Escape",
      bubbles: true,
      cancelable: true,
    });
    detailsFromMenu?.dispatchEvent(escapeEvent);
    await Promise.resolve();
    await Promise.resolve();
    expect(escapeEvent.defaultPrevented).toBe(true);
    expect(parentEscape).not.toHaveBeenCalled();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector(".plugin-detail-dialog")).toBeNull();
    expect(document.activeElement).toBe(openDetails);

    buttonByAriaLabel(dialog, "Actions and details for Plugin 0").click();
    await Promise.resolve();
    const reopenedMenu = dialog.querySelector<HTMLElement>('[role="menu"]');
    button(reopenedMenu!, "Enable").click();
    await Promise.resolve();
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ pluginId: "ai.branespace.example.0" }),
      "enable",
    );
    expect(dialog.querySelector('[role="menu"]')).toBeNull();

    openDetails.click();
    await Promise.resolve();
    const actionDetails = dialog.querySelector<HTMLDialogElement>(
      ".plugin-detail-dialog",
    );
    button(actionDetails!, "Enable").click();
    await Promise.resolve();
    expect(onAction).toHaveBeenCalledTimes(2);
    expect(onAction).toHaveBeenLastCalledWith(
      expect.objectContaining({ pluginId: "ai.branespace.example.0" }),
      "enable",
    );
    button(actionDetails!, "Close").click();
    await Promise.resolve();

    openDetails.click();
    await Promise.resolve();
    const backdropDetails = dialog.querySelector<HTMLDialogElement>(
      ".plugin-detail-dialog",
    );
    backdropDetails?.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    await Promise.resolve();
    await Promise.resolve();
    expect(dialog.open).toBe(true);
    expect(dialog.querySelector(".plugin-detail-dialog")).toBeNull();
  });

  test("enriches details through Core's registry projection without rendering HTML", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const source = registrySource();
    const listPluginRegistryCatalog = vi.fn<
      PluginRegistryOperations["listPluginRegistryCatalog"]
    >().mockResolvedValue({
      sourceId: source.sourceId,
      registryId: source.registryId,
      page: 1,
      pageSize: 50,
      total: 1,
      totalPages: 1,
      acquisitionAvailable: false,
      items: [
        {
          pluginId: "ai.branespace.example.0",
          displayName: "Plugin 0",
          summary: "A longer publisher description with <strong>literal markup</strong>.",
          currentVersion: "1.0.0",
          releaseChannel: "stable",
          publisherId: "ai.branespace.publisher",
          publisherName: "Branespace",
          publisherVerification: "official",
          trustMode: "sandbox-only",
          verification: "official",
          categories: ["Productivity", "AI & Models"],
        },
      ],
    });
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Not available in this milestone.",
        sources: [source],
      }),
      listPluginRegistryCatalog,
    });
    renderPanel(host, inventory([plugin(0)]), vi.fn(), operations);

    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    await vi.waitFor(() => {
      expect(host.textContent).toContain("A longer publisher description");
    });

    const details = host.querySelector(".plugin-detail-dialog");
    expect(details?.textContent).toContain("<strong>literal markup</strong>");
    expect(details?.querySelector("strong")?.textContent).not.toBe(
      "literal markup",
    );
    expect(details?.textContent).toContain("PublisherBranespace");
    expect(details?.textContent).toContain("Publisher claimofficial");
    expect(details?.textContent).toContain("Local registry");
    expect(details?.textContent).toContain("Productivity");
    expect(listPluginRegistryCatalog).toHaveBeenCalledWith(
      expect.objectContaining({
        sourceId: source.sourceId,
        page: 1,
        pageSize: 50,
        query: "ai.branespace.example.0",
      }),
    );
  });

  test("ignores a stale catalog response after details are closed and reopened", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const source = registrySource();
    const firstCatalog = deferred<
      Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>>
    >();
    const secondCatalog = deferred<
      Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>>
    >();
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockImplementationOnce(() => firstCatalog.promise)
      .mockImplementationOnce(() => secondCatalog.promise);
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Not available in this milestone.",
        sources: [source],
      }),
      listPluginRegistryCatalog,
    });
    renderPanel(
      host,
      inventory([plugin(0), plugin(1)]),
      vi.fn(),
      operations,
    );

    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    await vi.waitFor(() => expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1));
    buttonByAriaLabel(host, "Close plugin details").click();
    await Promise.resolve();
    buttonByAriaLabel(host, "Open details for Plugin 1").click();
    await vi.waitFor(() => expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(2));

    secondCatalog.resolve(catalogPage(source, "ai.branespace.example.1", "Second publisher detail."));
    await vi.waitFor(() => expect(host.textContent).toContain("Second publisher detail."));
    firstCatalog.resolve(catalogPage(source, "ai.branespace.example.0", "Stale first detail."));
    await Promise.resolve();
    await Promise.resolve();

    expect(host.textContent).toContain("Second publisher detail.");
    expect(host.textContent).not.toContain("Stale first detail.");
  });
});

function inventory(entries: PluginLifecycleProjection[]): PluginInventory {
  return {
    sourceDiscoveredCount: entries.filter((entry) => entry.sourceDiscovered)
      .length,
    sourceErrorCount: 0,
    sourceConflictCount: 0,
    lifecycleRecordCount: entries.filter((entry) => entry.installed === true)
      .length,
    lifecycleError: null,
    activationError: null,
    runtimeStarted: true,
    entries,
  };
}

function renderPanel(
  host: HTMLElement,
  pluginInventory: PluginInventory,
  onAction = vi.fn(),
  registryOperations?: PluginRegistryOperations,
): void {
  const dispose = render(
    () => (
      <SystemPluginsPanel
        authorityAvailable
        registryOperations={registryOperations}
        inventory={pluginInventory}
        error={undefined}
        loading={false}
        busyPluginId={undefined}
        lifecycleError={undefined}
        lifecycleStatus={undefined}
        activationConfirmation={undefined}
        onAction={onAction}
      />
    ),
    host,
  );
  disposers.push(dispose);
}

function registryOperations(
  overrides: Partial<PluginRegistryOperations>,
): PluginRegistryOperations {
  const unexpected = async (): Promise<never> => {
    throw new Error("Unexpected registry operation.");
  };
  return {
    listPluginRegistries: overrides.listPluginRegistries ?? unexpected,
    inspectPluginRegistry: overrides.inspectPluginRegistry ?? unexpected,
    probePluginRegistry: overrides.probePluginRegistry ?? unexpected,
    addPluginRegistry: overrides.addPluginRegistry ?? unexpected,
    updatePluginRegistry: overrides.updatePluginRegistry ?? unexpected,
    deletePluginRegistry: overrides.deletePluginRegistry ?? unexpected,
    listPluginRegistryCatalog:
      overrides.listPluginRegistryCatalog ?? unexpected,
  };
}

function registrySource(): PluginRegistrySource {
  return {
    sourceId: "source-local",
    kind: "custom",
    registryId: "ai.branespace.registry.local",
    displayName: "Local registry",
    baseUrl: "http://127.0.0.1:5179",
    apiBaseUrl: "http://127.0.0.1:5179/api/registry/v1",
    protocolVersion: "1.0",
    anonymousAccess: true,
    enabled: true,
    priority: 10,
    allowInsecureHttp: true,
    identityDigest: `sha256:${"b".repeat(64)}`,
    revision: "revision-1",
    status: "active",
    createdAt: "2026-01-01T00:00:00Z",
    updatedAt: "2026-01-01T00:00:00Z",
    deletedAt: null,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason: "Not available in this milestone.",
    trustedKeys: [],
  };
}

function catalogPage(
  source: PluginRegistrySource,
  pluginId: string,
  summary: string,
): Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>> {
  return {
    sourceId: source.sourceId,
    registryId: source.registryId,
    page: 1,
    pageSize: 50,
    total: 1,
    totalPages: 1,
    acquisitionAvailable: false,
    items: [
      {
        pluginId,
        displayName: pluginId,
        summary,
        currentVersion: "1.0.0",
        releaseChannel: "stable",
        publisherId: "ai.branespace.publisher",
        publisherName: "Branespace",
        publisherVerification: "official",
        trustMode: "sandbox-only",
        verification: "official",
        categories: [],
      },
    ],
  };
}

function deferred<T>(): {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
} {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((settle) => {
    resolve = settle;
  });
  return { promise, resolve };
}

function plugin(
  index: number,
  options: {
    installed?: boolean | null;
    enabled?: boolean;
    activated?: boolean;
    runtimeLoaded?: boolean;
  } = {},
): PluginLifecycleProjection {
  const installed = options.installed === undefined ? false : options.installed;
  const enabled = installed === true ? (options.enabled ?? false) : null;
  const activated = installed === true && (options.activated ?? false);
  const runtimeLoaded = activated && (options.runtimeLoaded ?? false);
  return {
    pluginId: `ai.branespace.example.${index}`,
    name: `Plugin ${index}`,
    version: "1.0.0",
    sourceDiscovered: true,
    sourceVersion: "1.0.0",
    sourceManifestDigest: `sha256:${"a".repeat(64)}`,
    installed,
    lifecycleVersion: installed ? "1.0.0" : null,
    lifecycleState:
      installed === true ? (enabled ? "enabled" : "installed") : null,
    enabled,
    activated,
    runtimeLoaded,
    preflightState: installed && enabled ? "eligible" : "blocked",
    preflightBlockers:
      installed && enabled
        ? []
        : [
            {
              code: installed ? "not_enabled" : "not_installed",
              detail: installed
                ? "Plugin is not enabled."
                : "Plugin is not installed.",
            },
          ],
    runtimeState: runtimeLoaded ? "loaded" : null,
    runtimeDetail: runtimeLoaded ? "Runtime provider registered." : null,
  };
}

function setInput(element: HTMLInputElement | null, value: string): void {
  if (element === null) throw new Error("Search input was not found.");
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label,
  );
  if (found === undefined) throw new Error(`Button not found: ${label}`);
  return found;
}

function buttonByAriaLabel(root: ParentNode, label: string): HTMLButtonElement {
  const found = root.querySelector<HTMLButtonElement>(
    `button[aria-label="${label}"]`,
  );
  if (found === null) throw new Error(`Button not found: ${label}`);
  return found;
}

function selectedTab(root: ParentNode): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]');
}
