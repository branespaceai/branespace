import { createSignal } from "solid-js";
import { render } from "solid-js/web";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";

import type {
  PluginInventory,
  PluginLifecycleProjection,
} from "../../../../contracts/plugins/pluginSystem";
import type {
  PluginRegistryOperations,
  PluginRegistrySource,
} from "../../../../contracts/plugins/pluginRegistry";
import { SystemPluginsPanel } from "./SystemPluginsPanel";
import type { PluginLifecycleNotice } from "./pluginLifecyclePresentation";
import {
  button, buttonByAriaLabel, catalogPage, deferred, disposers, filterInput, inventory, openMenu, plugin,
  registryOperations, registrySource, renderPanel, selectMenuItem, selectedFilter, setInput, choosePluginOption,
  pluginOption,
} from "./pluginManager.test.fixture";

describe("SystemPluginsPanel dense inventory projection", () => {
  beforeEach(() => vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} }));
  afterEach(() => {
    vi.unstubAllGlobals();
    for (const dispose of disposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test.each([
    ["enabled", { installed: true, enabled: true }, null, "Ready to activate", "accent", "attention", "Ready to activate"],
    ["disabled", { installed: true, enabled: false }, null, "Disabled", "muted", "rest", "Disabled"],
    ["unavailable without preflight", { installed: true, enabled: false, sourceDiscovered: false, sourceVersion: null, sourceManifestDigest: null, preflightState: "skipped" }, null, "Source unavailable", "warning", "attention", "Source unavailable"],
    ["blocked", { installed: true, enabled: true, preflightState: "blocked" }, null, "Can't activate yet", "warning", "attention", "Can't activate yet"],
    ["activated without runtime", { installed: true, activated: true }, null, "Waiting for reconnect", "warning", "attention", "Waiting for reconnect"],
    ["unreadable activation", { installed: true }, "Unavailable", "Activation unknown", "muted", "attention", "Activation unknown"],
    ["unknown installation", { installed: null }, null, "Status unknown", "muted", "attention", "Status unknown"],
    ["source definitions", { installed: true, sourceOnly: true }, null, null, null, null, "Shared contracts"],
    ["not installed", { installed: false }, null, null, null, null, "Not installed"],
  ] as const)("shows a truthful status for %s without running actions", (_name, changes, activationError, label, tone, group, chip) => {
    const host = document.createElement("div");
    document.body.append(host);
    const onAction = vi.fn();
    const entry = { ...plugin(0, changes), ...changes };
    renderPanel(host, { ...inventory([entry]), activationError }, onAction);
    const status = host.querySelector(".plugin-card .plugin-status");
    expect(status?.textContent ?? null).toBe(label);
    expect(status?.getAttribute("data-tone") ?? null).toBe(tone);
    // The group styles Disabled apart from the other muted statuses, on the card and in details.
    expect(status?.getAttribute("data-group") ?? null).toBe(group);
    const open = buttonByAriaLabel(host, "Open details for Plugin 0");
    expect(open.getAttribute("aria-describedby")?.split(" ").some((id) => document.getElementById(id)?.contains(status ?? null))).toBe(label !== null);
    open.click();
    const statusChip = document.body.querySelector(".plugin-detail-dialog .plugin-status-chip");
    expect(statusChip?.textContent).toBe(chip);
    expect(statusChip?.getAttribute("data-group") ?? null).toBe(group);
    expect(onAction).not.toHaveBeenCalled();
  });

  test.each([
    ["source_manifest_conflict", "Source conflict"],
    ["source_manifest_missing", "Source missing"],
  ] as const)("guides review of %s without changing the installed plugin", (code, label) => {
    const host = document.createElement("div");
    document.body.append(host);
    const onAction = vi.fn();
    const entry: PluginLifecycleProjection = {
      ...plugin(0, { installed: true, enabled: true }),
      sourceDiscovered: false, sourceVersion: null, sourceManifestDigest: null,
      preflightState: "blocked", preflightBlockers: [{ code, detail: "Source unavailable" }],
    };
    renderPanel(host, { ...inventory([entry]), sourceConflictCount: 1 }, onAction);
    expect(host.querySelector(".plugin-card .plugin-status")?.textContent).toBe(label);
    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    const details = document.querySelector(".plugin-detail-dialog")!;
    expect(details.querySelector(".plugin-status-chip")?.textContent).toBe(label);
    if (code === "source_manifest_conflict") {
      expect(details.textContent).toContain("extra plugin folders");
      expect(details.textContent).toContain("Leave bundled and Registry files in place");
      expect(details.textContent).toContain("newer than the bundled version");
    } else {
      expect(details.textContent).toContain("Restore this plugin in its configured source location");
    }
    expect(onAction).not.toHaveBeenCalled();
  });

  test("the first mouse press keeps focus in the card menu when WebKit would focus Settings", async () => {
    const host = document.createElement("div");
    host.tabIndex = -1;
    host.setAttribute("role", "dialog");
    document.body.append(host);
    renderPanel(host, inventory([plugin(0, { installed: true })]));
    const trigger = buttonByAriaLabel(host, "Actions and details for Plugin 0");
    openMenu(host, "Plugin 0");
    const mouseDown = new MouseEvent("mousedown", { button: 0, bubbles: true, cancelable: true });
    if (trigger.dispatchEvent(mouseDown)) host.focus();
    trigger.dispatchEvent(new PointerEvent("pointerup", { pointerType: "mouse", bubbles: true }));
    trigger.click();
    expect(mouseDown.defaultPrevented).toBe(true);
    await vi.waitFor(() => expect(trigger.getAttribute("aria-expanded")).toBe("true"));
    expect(host.querySelector('[role="menu"]')).not.toBeNull();
  });

  test.each(["Enter", " ", "ArrowDown"])("opens the card menu at its first item with %j", async (key) => {
    const host = document.createElement("div");
    document.body.append(host);
    renderPanel(host, inventory([plugin(0, { installed: true })]));
    const trigger = buttonByAriaLabel(host, "Actions and details for Plugin 0");
    trigger.focus();
    trigger.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }));
    await vi.waitFor(() => {
      expect(trigger.getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement?.textContent).toBe("Open details");
    });
  });

  test("uninstall from the card or details requires confirmation for the chosen installation", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const target = { ...plugin(0, { installed: true }), name: "Shumbark Studio 3D scenes", lifecycleState: "disabled" };
    const studio = { ...plugin(1, { installed: true }), name: "Shumbark Studio 3D" };
    const onAction = vi.fn();
    renderPanel(host, inventory([target, studio]), onAction);
    openMenu(host, target.name);
    selectMenuItem(document, "Uninstall");
    const prompt = () => document.querySelector<HTMLElement>('[role="alertdialog"]');
    await vi.waitFor(() => expect(prompt()?.textContent).toContain("Uninstall Shumbark Studio 3D scenes?"));
    expect(prompt()?.textContent).toContain("saved content");
    button(prompt()!, "Cancel").click();
    expect(onAction).not.toHaveBeenCalled();
    buttonByAriaLabel(host, "Open details for Shumbark Studio 3D scenes").click();
    button(document.querySelector(".plugin-detail-dialog")!, "Uninstall").click();
    await vi.waitFor(() => expect(prompt()).not.toBeNull());
    button(prompt()!, "Uninstall").click();
    expect(onAction.mock.calls).toEqual([[target, "uninstall"]]);
  });

  test("opens the exact requested plugin lifecycle details without disabling it", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const onAction = vi.fn();
    const [current, setCurrent] = createSignal<PluginInventory>();
    disposers.push(render(() => <SystemPluginsPanel
      authorityAvailable inventory={current()} loading={false} error={undefined}
      busyPluginId={undefined} lifecycleError={undefined} lifecycleStatus={undefined}
      lifecycleFeedbackPluginId={undefined} runtimeVerificationRetryAvailable={false}
      activationConfirmation={undefined} onRetryRuntimeVerification={vi.fn()}
      onAction={onAction} onDismissLifecycleFeedback={vi.fn()}
      detailsRequest={{ id: 1, pluginId: "ai.branespace.example.1" }}
    />, host));
    setCurrent(inventory([plugin(0, { installed: true }), plugin(1, { installed: true, enabled: true, activated: true, runtimeLoaded: true })]));
    await vi.waitFor(() => expect(document.body.querySelector("[role=\"dialog\"][data-expanded]")?.textContent).toContain("Plugin 1"));
    expect(onAction).not.toHaveBeenCalled();
    expect(document.body.querySelector("[role=\"dialog\"][data-expanded]")?.textContent).toContain("Disable");
    expect(document.body.querySelector("[role=\"dialog\"][data-expanded]")?.textContent).not.toContain("Plugin 0");
    setCurrent(inventory([plugin(1, { installed: true, enabled: true })]));
    await vi.waitFor(() => expect(document.body.querySelector(".plugin-detail-dialog .plugin-status-chip")?.textContent).toBe("Ready to activate"));
    expect(host.querySelector(".plugin-status")?.textContent).toBe("Ready to activate");
    expect(onAction).not.toHaveBeenCalled();
  });

  test("renders the shared loading indicator for a pending Core inventory", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const dispose = render(
      () => (
        <SystemPluginsPanel
          authorityAvailable
          inventory={undefined}
          error={undefined}
          loading
          busyPluginId={undefined}
          lifecycleError={undefined}
          lifecycleStatus={undefined}
          lifecycleFeedbackPluginId={undefined}
          runtimeVerificationRetryAvailable={false}
          activationConfirmation={undefined}
          onRetryRuntimeVerification={vi.fn()}
          onAction={vi.fn()}
          onDismissLifecycleFeedback={vi.fn()}
        />
      ),
      host,
    );
    disposers.push(dispose);

    const indicator = document.body.querySelector<HTMLElement>(".ui-loading-indicator");
    expect(indicator?.getAttribute("role")).toBe("status");
    expect(indicator?.textContent).toBe("Reading Core plugin projections…");
    expect(document.body.textContent).not.toContain("No plugin projections are available");
  });

  test("offers an explicit retry while runtime verification keeps the Shell locked", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const retry = vi.fn();
    const dispose = render(
      () => (
        <SystemPluginsPanel
          authorityAvailable={false}
          inventory={undefined}
          error={undefined}
          loading={false}
          busyPluginId={undefined}
          lifecycleError="The workspace remains locked."
          lifecycleStatus={undefined}
          lifecycleFeedbackPluginId={undefined}
          runtimeVerificationRetryAvailable
          activationConfirmation={undefined}
          onRetryRuntimeVerification={retry}
          onAction={vi.fn()}
          onDismissLifecycleFeedback={vi.fn()}
        />
      ),
      host,
    );
    disposers.push(dispose);

    button(document.body, "Retry runtime verification").click();
    expect(retry).toHaveBeenCalledOnce();
  });

  test("keeps verification with the affected plugin when stepping through details", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const entries = [0, 1].map(id => plugin(id, { installed: true, enabled: true }));
    const retry = vi.fn(), onAction = vi.fn();
    renderPanel(host, inventory(entries), onAction, undefined, {
      authorityAvailable: false, runtimeReconciliationPending: true, runtimeVerificationRetryAvailable: true,
      lifecycleFeedbackPluginId: entries[0].pluginId, onRetryRuntimeVerification: retry,
    });
    buttonByAriaLabel(host, "Open details for Plugin 1").click();
    const details = document.querySelector(".plugin-detail-dialog")!;
    expect(details.textContent).not.toContain("Retry runtime verification");
    buttonByAriaLabel(details, "Previous plugin").click();
    expect(details.querySelector(".plugin-status-chip")?.textContent).toBe("Verification pending");
    button(details, "Retry runtime verification").click();
    expect(retry).toHaveBeenCalledOnce();
    expect(onAction).not.toHaveBeenCalled();
  });

  test("searches the complete inventory while rendering a bounded first page", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    renderPanel(
      host,
      inventory(
        Array.from({ length: 212 }, (_, index) =>
          plugin(index, { installed: true }),
        ),
      ),
    );

    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(200);
    expect(document.body.textContent).toContain("Show 12 more");

    const search = document.body.querySelector<HTMLInputElement>('input[type="search"]');
    expect(search?.getAttribute("placeholder")).toBe(
      "Search installed plugins",
    );
    setInput(search, "Plugin 211");
    await Promise.resolve();

    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(document.body.textContent).toContain("Plugin 211");
    expect(document.body.textContent).toContain("1 of 212");

    setInput(search, "");
    await Promise.resolve();
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(200);
    expect(document.body.textContent).not.toContain(" of 212");

    button(document.body, "Show 12 more").click();
    await Promise.resolve();
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(212);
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

    expect(selectedFilter(host)?.labels?.[0]?.textContent).toContain("Installed");
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(2);
    expect(document.body.textContent).toContain("Plugin 0");
    expect(document.body.textContent).not.toContain("Plugin 2");
    expect(document.body.querySelector(".plugin-phases")).toBeNull();
    expect(document.body.querySelector(".system-section-heading")).toBeNull();

    filterInput(host, "available").click();
    await Promise.resolve();

    expect(selectedFilter(host)?.labels?.[0]?.textContent).toContain("Available");
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(2);
    expect(document.body.textContent).toContain("Plugin 2");
    expect(document.body.textContent).not.toContain("Plugin 0");
    expect(document.body.textContent).not.toContain("Plugin 4");

    const search = document.body.querySelector<HTMLInputElement>('input[type="search"]');
    expect(search?.getAttribute("placeholder")).toBe(
      "Search available plugins",
    );
    setInput(search, "Plugin 3");
    await Promise.resolve();
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(1);
    expect(document.body.textContent).toContain("1 of 2");

    setInput(search, "");
    await Promise.resolve();
    filterInput(host, "all").click();
    await Promise.resolve();
    expect(document.body.querySelectorAll(".plugin-card")).toHaveLength(5);
    expect(document.body.textContent).toContain("Plugin 4");
  });

  test("shows exact local and installed releases without inferring update direction", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const onAction = vi.fn();
    const installed = plugin(0, {
      installed: true,
      enabled: true,
      activated: true,
      runtimeLoaded: true,
    });
    renderPanel(
      host,
      inventory([
        {
          ...installed,
          version: "0.9.0",
          sourceVersion: "0.9.0",
          lifecycleVersion: "1.0.0",
        },
      ]),
      onAction,
    );

    const card = document.body.querySelector<HTMLElement>(".plugin-card");
    expect(card?.querySelector(".plugin-version")?.textContent).toBe("v1.0.0");
    expect(card?.querySelector(".plugin-status")?.textContent).toBe("Local source v0.9.0");
    // The card leads to details for the replacement; the menu keeps the exact Replace release step.
    expect(card?.querySelector(".plugin-card__action")?.textContent).toBe("Review");
    expect(document.body.querySelector(".plugin-group__heading")?.textContent).toBe("Release changes 1");

    openMenu(host, "Plugin 0");
    await Promise.resolve();
    const menu = document.querySelector<HTMLElement>('[role="menu"]');
    expect(menu?.textContent).toContain("Replace release");
    expect(menu?.textContent).not.toContain("Update");
    selectMenuItem(menu!, "Replace release");
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({
        pluginId: "ai.branespace.example.0",
        sourceVersion: "0.9.0",
        lifecycleVersion: "1.0.0",
      }),
      "install",
    );
  });

  test("checks enabled registries only after the user asks and keeps metadata non-installing", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const source = registrySource();
    const pendingCatalog = deferred<
      Awaited<ReturnType<PluginRegistryOperations["listPluginRegistryCatalog"]>>
    >();
    const listPluginRegistries = vi.fn().mockResolvedValue({
      recommended: {
        kind: "official",
        displayName: "Official Branespace Registry",
        baseUrl: "https://registry.branespace.ai",
        allowInsecureHttp: false,
      },
      acquisitionAvailable: false,
      acquisitionUnavailableReason: "Remote acquisition is unavailable.",
      sources: [source],
    });
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockReturnValue(pendingCatalog.promise);
    const installed = plugin(0, { installed: true });
    renderPanel(
      host,
      inventory([
        {
          ...installed,
          version: "1.1.0",
          sourceVersion: "1.1.0",
        },
      ]),
      vi.fn(),
      registryOperations({
        listPluginRegistries,
        listPluginRegistryCatalog,
      }),
    );

    expect(listPluginRegistries).not.toHaveBeenCalled();
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();

    choosePluginOption(document.body, "Check for updates");
    await vi.waitFor(() => {
      expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    });
    expect(
      document.body.querySelector<HTMLElement>(".plugin-update-check__loading")
        ?.textContent,
    ).toBe("Checking enabled registries for installed plugin releases…");
    expect(pluginOption(document.body, "Checking…").getAttribute("aria-disabled")).toBe("true");

    pendingCatalog.resolve({
      ...catalogPage(
        source,
        "ai.branespace.example.0",
        "A higher release claim.",
      ),
      items: [
        {
          ...catalogPage(
            source,
            "ai.branespace.example.0",
            "A higher release claim.",
          ).items[0]!,
          currentVersion: "1.1.0",
        },
      ],
    });

    await vi.waitFor(() => expect(host.querySelector(".plugin-card .br-badge")?.textContent).toBe("New version"));
    expect(button(host, "Registry check details").getAttribute("aria-expanded")).toBe("false");
    expect(host.textContent).not.toContain("Remote acquisition is unavailable.");
    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    const details = document.body.querySelector(".plugin-detail-dialog")!;
    expect(details.textContent).toContain("installed v1.0.0; registry v1.1.0");
    expect(details.textContent).toContain("A local release with this version is available");
    expect(details.textContent).toContain("Matching version labels alone do not verify");
    expect(button(details, "Replace release")).not.toBeNull();
    expect(Array.from(details.querySelectorAll("button")).some((item) => /update now/i.test(item.textContent ?? ""))).toBe(false);
    expect(listPluginRegistryCatalog).toHaveBeenCalledWith(
      expect.objectContaining({
        sourceId: source.sourceId,
        page: 1,
        pageSize: 50,
        query: "ai.branespace.example.0",
      }),
    );
  });

  test("shows conflicting registry versions separately instead of selecting by priority", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const first = registrySource();
    const second: PluginRegistrySource = {
      ...registrySource(),
      sourceId: "source-second",
      registryId: "ai.branespace.registry.second",
      displayName: "Second registry",
      priority: 100,
      revision: "revision-2",
      identityDigest: `sha256:${"c".repeat(64)}`,
    };
    const operations = registryOperations({
      listPluginRegistries: vi.fn().mockResolvedValue({
        recommended: {
          kind: "official",
          displayName: "Official Branespace Registry",
          baseUrl: "https://registry.branespace.ai",
          allowInsecureHttp: false,
        },
        acquisitionAvailable: false,
        acquisitionUnavailableReason: "Remote acquisition is unavailable.",
        sources: [second, first],
      }),
      listPluginRegistryCatalog: vi.fn(async (input) => ({
        ...catalogPage(
          input.sourceId === first.sourceId ? first : second,
          "ai.branespace.example.0",
          "Conflicting release claim.",
        ),
        items: [
          {
            ...catalogPage(
              input.sourceId === first.sourceId ? first : second,
              "ai.branespace.example.0",
              "Conflicting release claim.",
            ).items[0]!,
            currentVersion:
              input.sourceId === first.sourceId ? "1.1.0" : "2.0.0",
          },
        ],
      })),
    });
    const action = vi.fn();
    renderPanel(host, inventory([plugin(0, { installed: true })]), action, operations);

    choosePluginOption(document.body, "Check for updates");
    await vi.waitFor(() => expect(document.body.textContent).toContain("Registry conflict"));

    expect(host.querySelector(".plugin-card .br-badge")?.textContent).toBe("Registry conflict");
    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    expect(document.body.textContent).toContain("registry v1.1.0");
    expect(document.body.textContent).toContain("registry v2.0.0");
    expect(document.body.textContent).toContain("Local registry");
    expect(document.body.textContent).toContain("Second registry");
    const details = document.querySelector(".plugin-detail-dialog")!;
    button(details.querySelector("header")!, "Review registry release").click();
    await vi.waitFor(() => expect(document.body.textContent).toContain("Choose an install source"));
    expect(action).not.toHaveBeenCalled();
  });

  test("shows source-owned purpose and setup separately from lifecycle status, as literal text", () => {
    const host = document.createElement("div");
    document.body.append(host);
    const entry = { ...plugin(0), summary: "Connect your tool server.",
      description: "Install the connection and gateway plugins. <script>no execution</script>" };
    renderPanel(host, inventory([entry]), vi.fn());
    expect(host.querySelector(".plugin-card__summary")?.textContent).toBe(entry.summary);
    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    const details = document.body.querySelector('[role="dialog"]')!;
    expect(details.querySelector('[aria-label="About"]')?.textContent).toContain(entry.description);
    expect(details.querySelector('script')).toBeNull();
    expect(details.querySelector(".plugin-status-chip")?.textContent).toBe("Not installed");
    expect(details.querySelector('[aria-label="Core plugin status"] [aria-label="Lifecycle"]')?.textContent).toContain("Installed");
  });

  test("opens accessible plugin details from the card and keeps lifecycle actions in the menu", async () => {
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.append(dialog);
    const onAction = vi.fn();
    renderPanel(
      dialog,
      inventory([plugin(0, { installed: true })]),
      onAction,
    );

    const card = dialog.querySelector<HTMLElement>(".plugin-card");
    expect(card?.querySelector(".plugin-card__summary")).toBeNull();
    expect(card?.querySelector(".plugin-status")?.textContent).toBe("Disabled");

    const openDetails = buttonByAriaLabel(dialog, "Open details for Plugin 0");
    openDetails.focus();
    openDetails.click();
    await Promise.resolve();

    const details = document.querySelector<HTMLDivElement>(
      ".plugin-detail-dialog",
    );
    expect(details).not.toBeNull();
    expect(details?.getAttribute("aria-labelledby")).not.toBeNull();
    expect(details?.querySelector(".plugin-detail-dialog__status-note")?.textContent).toBe("Installed but disabled.");
    expect(details?.textContent).toContain("Lifecycle actions are validated");
    const footer = details!.querySelector("footer")!;
    expect(button(footer, "Uninstall").dataset.variant).toBe("danger-quiet");
    expect(footer.querySelector('[data-variant="primary"]')?.textContent).toBe("Enable");
    const technical = button(details!, "Technical details");
    expect(technical.getAttribute("aria-expanded")).toBe("false");
    technical.click();
    expect(technical.getAttribute("aria-expanded")).toBe("true");
    const facts = details?.querySelector('table[aria-label="Technical details"]')?.textContent;
    for (const fact of ["ai.branespace.example.0", "SourceYes", "InstalledYes", "RuntimeNot loaded"]) expect(facts).toContain(fact);
    technical.click();
    expect(technical.getAttribute("aria-expanded")).toBe("false");

    buttonByAriaLabel(details!, "Close plugin details").click();
    await Promise.resolve();
    await Promise.resolve();
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
    await vi.waitFor(() => expect(document.activeElement).toBe(openDetails));

    openMenu(dialog, "Plugin 0");
    await Promise.resolve();

    const menu = dialog.querySelector<HTMLElement>('[role="menu"]');
    expect(menu).not.toBeNull();
    expect(card?.contains(menu ?? null)).toBe(false);
    expect(menu?.textContent).toContain("Open details");
    expect(menu?.textContent).not.toContain("SourceYes");
    expect(menu?.querySelector('[role="group"][aria-label="Lifecycle actions"]')).not.toBeNull();

    selectMenuItem(menu!, "Open details");
    await Promise.resolve();
    const detailsFromMenu = document.querySelector<HTMLDivElement>(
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
    expect(dialog.isConnected).toBe(true);
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
    await vi.waitFor(() => expect(document.activeElement).toBe(openDetails));

    openMenu(dialog, "Plugin 0");
    await Promise.resolve();
    const reopenedMenu = dialog.querySelector<HTMLElement>('[role="menu"]');
    selectMenuItem(reopenedMenu!, "Enable");
    await Promise.resolve();
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction).toHaveBeenCalledWith(
      expect.objectContaining({ pluginId: "ai.branespace.example.0" }),
      "enable",
    );
    await vi.waitFor(() => expect(dialog.querySelector('[role="menu"]')).toBeNull());

    openDetails.click();
    await Promise.resolve();
    const actionDetails = document.querySelector<HTMLDivElement>(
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
    expect(document.querySelector(".plugin-detail-dialog")).not.toBeNull();
    await new Promise(resolve => setTimeout(resolve, 0));
    document.querySelector(".br-overlay")!.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0 }));
    await Promise.resolve();
    await Promise.resolve();
    expect(dialog.isConnected).toBe(true);
    expect(document.querySelector(".plugin-detail-dialog")).toBeNull();
  });

  test("keeps lifecycle action feedback inside the open plugin details dialog", async () => {
    const host = document.createElement("div");
    document.body.append(host);
    const [lifecycleError, setLifecycleError] = createSignal<string>();
    const [lifecycleStatus, setLifecycleStatus] = createSignal<PluginLifecycleNotice>();
    const [lifecycleFeedbackPluginId, setLifecycleFeedbackPluginId] =
      createSignal<string>();
    const dismissLifecycleFeedback = vi.fn((pluginId: string) => {
      if (lifecycleFeedbackPluginId() !== pluginId) return;
      setLifecycleFeedbackPluginId(undefined);
      setLifecycleError(undefined);
      setLifecycleStatus(undefined);
    });
    const onAction = vi.fn((plugin: PluginLifecycleProjection) => {
      setLifecycleFeedbackPluginId(plugin.pluginId);
      setLifecycleError("Core rejected this exact plugin release.");
    });
    const dispose = render(
      () => (
        <SystemPluginsPanel
          authorityAvailable
          inventory={inventory([
            plugin(0, { installed: true }),
            plugin(1, { installed: true }),
          ])}
          error={undefined}
          loading={false}
          busyPluginId={undefined}
          lifecycleError={lifecycleError()}
          lifecycleStatus={lifecycleStatus()}
          lifecycleFeedbackPluginId={lifecycleFeedbackPluginId()}
          runtimeVerificationRetryAvailable={false}
          activationConfirmation={undefined}
          onRetryRuntimeVerification={vi.fn()}
          onAction={onAction}
          onDismissLifecycleFeedback={dismissLifecycleFeedback}
        />
      ),
      host,
    );
    disposers.push(dispose);

    buttonByAriaLabel(host, "Open details for Plugin 0").click();
    await Promise.resolve();
    const details = document.body.querySelector<HTMLDivElement>(
      ".plugin-detail-dialog",
    );
    expect(details).not.toBeNull();
    expect(dismissLifecycleFeedback).toHaveBeenCalledTimes(1);

    button(details!, "Enable").click();
    await Promise.resolve();
    const errorMessage = "Core rejected this exact plugin release.";
    const matchingErrors = Array.from(
      document.body.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).filter((alert) => alert.textContent?.trim() === errorMessage);
    expect(matchingErrors).toHaveLength(1);
    expect(details?.contains(matchingErrors[0]!)).toBe(true);

    setLifecycleError(undefined);
    setLifecycleStatus({ kind: "success", message: "Plugin enabled." });
    await Promise.resolve();
    const matchingStatuses = Array.from(
      document.body.querySelectorAll<HTMLElement>('[role="status"]'),
    ).filter((status) => status.textContent?.trim() === "Plugin enabled.");
    expect(matchingStatuses).toHaveLength(1);
    expect(details?.contains(matchingStatuses[0]!)).toBe(true);

    button(details!, "Close").click();
    await Promise.resolve();
    await Promise.resolve();
    expect(dismissLifecycleFeedback).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).not.toContain("Plugin enabled.");

    buttonByAriaLabel(host, "Open details for Plugin 1").click();
    await Promise.resolve();
    const otherDetails = document.body.querySelector<HTMLDivElement>(
      ".plugin-detail-dialog",
    );
    expect(otherDetails).not.toBeNull();
    setLifecycleFeedbackPluginId("ai.branespace.example.0");
    setLifecycleError("Plugin 0 failed while Plugin 1 was open.");
    await Promise.resolve();
    const otherPluginError = Array.from(
      document.body.querySelectorAll<HTMLElement>('[role="alert"]'),
    ).find(
      (alert) => alert.textContent?.trim() ===
        "Plugin 0 failed while Plugin 1 was open.",
    );
    expect(otherPluginError).not.toBeUndefined();
    expect(otherDetails?.contains(otherPluginError!)).toBe(false);

    button(otherDetails!, "Close").click();
    await Promise.resolve();
    expect(document.body.textContent).toContain(
      "Plugin 0 failed while Plugin 1 was open.",
    );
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
      expect(document.body.textContent).toContain("A longer publisher description");
    });

    const details = document.body.querySelector(".plugin-detail-dialog");
    expect(details?.textContent).toContain("<strong>literal markup</strong>");
    expect(details?.querySelector("strong")?.textContent).not.toBe(
      "literal markup",
    );
    const listing = button(details!, "Registry listing");
    expect(listing.getAttribute("aria-expanded")).toBe("false");
    listing.click();
    const rows = details?.querySelector('table[aria-label="Registry listing"]')?.textContent;
    // Registry values are the registry's own claims, worded as claims and never toned as verified.
    for (const fact of ["PublisherBranespace", "Publisher claimOfficial", "Release1.0.0 · Stable", "Trust claimSandbox only",
      "Verification claimOfficial", "RegistryLocal registry", "Productivity"]) expect(rows).toContain(fact);
    expect(details?.querySelector('table[aria-label="Registry listing"] .br-badge')).toBeNull();
    expect(details?.textContent).toContain("Core does not check them against the installed files.");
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
    expect(
      document.body.querySelector<HTMLElement>(
        ".plugin-detail-dialog__loading.ui-loading-indicator",
      )?.textContent,
    ).toBe("Loading publisher information from Core…");
    buttonByAriaLabel(document.body, "Close plugin details").click();
    await Promise.resolve();
    buttonByAriaLabel(host, "Open details for Plugin 1").click();
    await vi.waitFor(() => expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(2));

    secondCatalog.resolve(catalogPage(source, "ai.branespace.example.1", "Second publisher detail."));
    await vi.waitFor(() => expect(document.body.textContent).toContain("Second publisher detail."));
    firstCatalog.resolve(catalogPage(source, "ai.branespace.example.0", "Stale first detail."));
    await Promise.resolve();
    await Promise.resolve();

    expect(document.body.textContent).toContain("Second publisher detail.");
    expect(document.body.textContent).not.toContain("Stale first detail.");
  });
});
