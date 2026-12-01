import { render } from "solid-js/web";
import { afterEach, describe, expect, test, vi } from "vitest";

import { ApiClientError } from "../../../../bridge/transport/apiClient";
import type {
  PluginRegistryCatalogPage,
  PluginRegistryList,
  PluginRegistryOperations,
  PluginRegistryProbe,
  PluginRegistrySource,
} from "../../../../contracts/plugins/pluginRegistry";
import { RegistryManager } from "./RegistryManager";

const IDENTITY = `sha256:${"a".repeat(64)}`;
const FINGERPRINT = `sha256:${"b".repeat(64)}`;
const activeDisposers: Array<() => void> = [];

describe("RegistryManager trusted interaction boundary", () => {
  afterEach(() => {
    for (const dispose of activeDisposers.splice(0)) dispose();
    document.body.replaceChildren();
  });

  test("keeps official Check disabled until Core supplies the recommendation", async () => {
    let resolveListing: ((value: PluginRegistryList) => void) | undefined;
    const pendingListing = new Promise<PluginRegistryList>((resolve) => {
      resolveListing = resolve;
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockReturnValue(pendingListing);
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>();
    const { host: _host } = renderManager(
      operations({ listPluginRegistries, probePluginRegistry }),
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    expect(button(document.body, "Check registry").disabled).toBe(true);
    expect(
      document.body.querySelector<HTMLElement>(".ui-loading-indicator")?.textContent,
    ).toBe("Loading registry sources from Core…");
    expect(
      document.body.querySelector<HTMLElement>(".registry-manager")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");
    expect(document.body.textContent).toContain("Waiting for Core's local recommendation");
    expect(document.body.textContent).not.toContain("https://registry.branespace.ai");
    expect(probePluginRegistry).not.toHaveBeenCalled();

    resolveListing?.(listing([]));
    await waitFor(() => !button(document.body, "Check registry").disabled);
    expect(document.body.querySelector(".ui-loading-indicator")).toBeNull();
    expect(
      document.body.querySelector<HTMLElement>(".registry-manager")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("false");
    expect(document.body.textContent).toContain("https://registry.branespace.ai");
  });

  test("keeps an animated status visible while refreshing an existing source list", async () => {
    let resolveRefresh: ((value: PluginRegistryList) => void) | undefined;
    const pendingRefresh = new Promise<PluginRegistryList>((resolve) => {
      resolveRefresh = resolve;
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockReturnValueOnce(pendingRefresh);
    const { host: _host } = renderSystemManager(
      operations({ listPluginRegistries }),
    );

    await waitFor(() => document.body.textContent?.includes(source().displayName));
    const refresh = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Refresh registry sources"]',
    );
    expect(refresh).not.toBeNull();
    refresh?.click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    const indicator = document.body.querySelector<HTMLElement>(
      '.ui-loading-indicator[role="status"]',
    );
    expect(indicator?.textContent).toBe("Loading registry sources from Core…");
    expect(indicator?.classList.contains("ui-loading-indicator--linear")).toBe(
      true,
    );
    expect(
      document.body.querySelector<HTMLElement>(".registry-agenda")?.getAttribute(
        "aria-busy",
      ),
    ).toBe("true");
    expect(document.body.textContent).toContain(source().displayName);

    resolveRefresh?.(listing([source()]));
    await waitFor(() => document.body.querySelector(".ui-loading-indicator") === null);
    expect(refresh?.disabled).toBe(false);
  });

  test("does not contact a registry until Check, then pins the checked identity on add", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([source()]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockResolvedValue({ source: source(), changed: true });
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>();
    const onEnabledStateChange = vi.fn();
    const { host: _host } = renderManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
        listPluginRegistryCatalog,
      }),
      onEnabledStateChange,
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    expect(document.body.textContent).toContain("https://registry.branespace.ai");
    const help = button(document.body, "About plugin sources").closest("[data-ui-tooltip]");
    expect(help?.getAttribute("data-ui-tooltip")).toContain("install signed plugins");
    expect(probePluginRegistry).not.toHaveBeenCalled();
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();

    button(document.body, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    const proof = document.body.querySelector<HTMLElement>(".registry-proof");
    expect(proof?.textContent).toContain("ai.branespace.registry.official");
    expect(proof?.textContent).toContain(IDENTITY);
    expect(proof?.textContent).toContain("Core-validated endpoint");
    expect(proof?.textContent).toContain("https://registry.branespace.ai");
    expect(proof?.textContent).toContain("Core-validated catalog API");
    expect(proof?.textContent).toContain(
      "https://registry.branespace.ai/api/registry/v1",
    );
    expect(proof?.textContent).toContain("Presented key fingerprints");
    expect(proof?.textContent).not.toContain("Trusted key fingerprints");
    expect(proof?.textContent).toContain(FINGERPRINT);
    expect(proof?.textContent).toContain("exact registry identity for browsing");
    expect(proof?.textContent).toContain("confirm the package signing root separately");
    expect(document.body.textContent).toContain("Browsing only");

    button(document.body, "Confirm and add registry").click();
    await waitFor(() => addPluginRegistry.mock.calls.length === 1);
    expect(addPluginRegistry).toHaveBeenCalledWith({
      kind: "official",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
      displayName: "Official Branespace Registry",
      enabled: true,
      priority: 0,
      expectedRegistryId: "ai.branespace.registry.official",
      expectedIdentityDigest: IDENTITY,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(onEnabledStateChange).toHaveBeenLastCalledWith(true);
  });

  test("recognizes an exact configured registry instead of attempting a duplicate add", async () => {
    const configured = source();
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>();
    const { host: _host } = renderManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([configured])),
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => document.body.textContent?.includes(configured.displayName));
    button(document.body, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);

    const alreadyAdded = button(document.body, "Registry already added and enabled");
    expect(alreadyAdded.disabled).toBe(true);
    expect(addPluginRegistry).not.toHaveBeenCalled();
  });

  test("recognizes an exact registry created during an add conflict", async () => {
    const configured = source();
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([configured]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source identity conflict.", "http", 409),
      );
    const { host: _host } = renderManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => listPluginRegistries.mock.calls.length === 1);
    button(document.body, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    button(document.body, "Confirm and add registry").click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(addPluginRegistry).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain("already added and enabled");
    expect(document.body.textContent).not.toContain("newer registry-source revision");
  });

  test("rejects a registry without anonymous catalog access", async () => {
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>();
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue({ ...probe(), anonymousAccess: false });
    const { host: _host } = renderManager(
      operations({ probePluginRegistry, addPluginRegistry }),
    );

    await waitFor(() => document.body.textContent?.includes("Official Branespace Registry"));
    button(document.body, "Check registry").click();
    await waitFor(() => document.body.textContent?.includes("requires authentication"));
    expect(button(document.body, "Confirm and add registry").disabled).toBe(true);
    expect(addPluginRegistry).not.toHaveBeenCalled();
  });

  test("describes custom confirmation as metadata-only trust on first use", async () => {
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const { host: _host } = renderManager(operations({ probePluginRegistry }));

    await waitFor(() => document.body.textContent?.includes("Custom registry"));
    document.body.querySelector<HTMLInputElement>('input[value="custom"]')?.click();
    setInput(
      document.body.querySelector<HTMLInputElement>('input[type="url"]'),
      "https://registry.company.example",
    );
    button(document.body, "Check registry").click();

    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    const proof = document.body.querySelector<HTMLElement>(".registry-proof");
    expect(proof?.textContent).toContain("trust on first use");
    expect(proof?.textContent).toContain("metadata browsing only");
    expect(proof?.textContent).toContain(
      "not publisher, release, or package authentication",
    );
    expect(proof?.textContent).not.toContain("out-of-band release pin");
  });

  test("replaces the complete mutable source document at its current revision", async () => {
    const current = source();
    const updated = source({
      displayName: "Renamed registry",
      enabled: false,
      priority: 42,
      revision: "rev_00000000000000000000000000000002",
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([current]))
      .mockResolvedValueOnce(listing([updated]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockResolvedValue({ source: updated, changed: true });
    const { host } = renderManager(
      operations({ listPluginRegistries, updatePluginRegistry }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    await openRegistryMenu(host);
    selectMenuItem("Edit source");
    setInput(input(document.body, "Registry display name"), "Renamed registry");
    setInput(input(document.body, "Priority"), "42");
    input(document.body, "Registry enabled").click();
    button(document.body, "Save source revision").click();

    await waitFor(() => updatePluginRegistry.mock.calls.length === 1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: current.sourceId,
      expectedRevision: current.revision,
      displayName: "Renamed registry",
      enabled: false,
      priority: 42,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => document.body.textContent?.includes("saved at a new Core revision"));
    expect(listPluginRegistries).toHaveBeenCalledTimes(2);
    expect(document.body.textContent).toContain("Renamed registry");
  });

  test("preserves an edit draft after a stale CAS conflict without retry", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source revision conflict.", "http", 409),
      );
    const inspectPluginRegistry = vi
      .fn<PluginRegistryOperations["inspectPluginRegistry"]>();
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        inspectPluginRegistry,
        updatePluginRegistry,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    await openRegistryMenu(host);
    selectMenuItem("Edit source");
    setInput(input(document.body, "Registry display name"), "My preserved draft");
    setInput(input(document.body, "Priority"), "17");
    button(document.body, "Save source revision").click();

    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(inspectPluginRegistry).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain("command was not retried");
    expect(input(document.body, "Registry display name").value).toBe("My preserved draft");
    expect(input(document.body, "Priority").value).toBe("17");
  });

  test("refetches a CAS conflict without retry and browses only on explicit action", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Registry source revision conflict.", "http", 409),
      );
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockResolvedValue(catalog());
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        updatePluginRegistry,
        listPluginRegistryCatalog,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    await openRegistryMenu(host);
    selectMenuItem("Disable");
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(document.body.textContent).toContain("command was not retried");

    await waitFor(() => registryMenuTrigger(host)?.getAttribute("aria-expanded") === "false");
    await openRegistryMenu(host);
    await waitFor(() => document.body.textContent?.includes("Browse catalog"));
    selectMenuItem("Browse catalog");
    await waitFor(() => document.body.textContent?.includes("Example memory"));
    button(document.body, "Open details for Example memory").click();
    await waitFor(() => document.body.querySelector('.plugin-detail-dialog') !== null);
    const metadata = document.body.querySelector('table[aria-label="Registry listing"]');
    expect(metadata?.textContent).toContain("Publisher");
    expect(metadata?.textContent).toContain("Trust claim");
    expect(metadata?.textContent).toContain("Verification claim");
    expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    expect(listPluginRegistryCatalog).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      page: 1,
      pageSize: 24,
      query: "",
      signal: expect.any(AbortSignal),
    });
    expect(
      Array.from(document.body.querySelectorAll("button")).find((item) =>
        /^Install$/.test(item.textContent ?? ""),
      )?.disabled,
    ).toBe(true);
  });

  test("inspects and refetches an ambiguous edit without replaying the command", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValue(listing([source()]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockRejectedValue(
        new ApiClientError("Unable to reach the local branespace node.", "network"),
      );
    const inspectPluginRegistry = vi
      .fn<PluginRegistryOperations["inspectPluginRegistry"]>()
      .mockResolvedValue({
        ...source(),
        displayName: "Core-observed name",
        priority: 33,
        revision: "rev_00000000000000000000000000000002",
      });
    const { host } = renderManager(
      operations({
        listPluginRegistries,
        inspectPluginRegistry,
        updatePluginRegistry,
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    await openRegistryMenu(host);
    selectMenuItem("Edit source");
    setInput(input(document.body, "Registry display name"), "Uncertain edit");
    setInput(input(document.body, "Priority"), "33");
    button(document.body, "Save source revision").click();
    await waitFor(() => listPluginRegistries.mock.calls.length === 2);
    expect(updatePluginRegistry).toHaveBeenCalledTimes(1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      expectedRevision: source().revision,
      displayName: "Uncertain edit",
      enabled: true,
      priority: 33,
      signal: expect.any(AbortSignal),
    });
    expect(inspectPluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
    });
    expect(document.body.textContent).toContain("revision rev_00000000000000000000000000000002");
    expect(document.body.textContent).toContain("outcome may be unknown");
    expect(document.body.textContent).toContain("command was not retried");
  });

  test("presents saved sources in a table with row actions, ordered by priority then source identity", async () => {
    const later = source({
      sourceId: "registry_source_00000000000000000000000000000002",
      displayName: "Later registry",
      priority: 10,
    });
    const earlier = source({
      sourceId: "registry_source_00000000000000000000000000000001",
      displayName: "Earlier registry",
      priority: 10,
    });
    const lastPriority = source({
      sourceId: "registry_source_00000000000000000000000000000000",
      displayName: "Last priority",
      priority: 20,
    });
    const { host: _host } = renderManager(
      operations({
        listPluginRegistries: vi
          .fn()
          .mockResolvedValue(listing([lastPriority, later, earlier])),
      }),
    );

    await waitFor(() => document.body.textContent?.includes("Later registry"));
    expect(
      Array.from(document.body.querySelectorAll(".onboarding-registry-table .registry-inventory__identity strong")).map(
        (heading) => heading.textContent,
      ),
    ).toEqual(["Earlier registry", "Later registry", "Last priority"]);
    expect(document.body.querySelector("caption")?.textContent).toBe("Found registry sources");
    expect(document.body.querySelector(".onboarding-registry-table .registry-source-icon")).toBeNull();
    expect(Array.from(document.body.querySelectorAll("thead th")).map((cell) => cell.textContent))
      .toEqual(["Registry", "Endpoint", "Priority", "Status", "Actions"]);
    for (const registry of [earlier, later, lastPriority]) {
      const row = document.body.querySelector(`[data-registry-source-id="${registry.sourceId}"]`)!;
      expect(row.querySelector('th[scope="row"]')?.textContent).toContain(registry.displayName);
      expect(row.querySelector("td:last-child button")?.getAttribute("aria-label"))
        .toBe(`Actions and details for ${registry.displayName}`);
    }
  });

  test("ports the registry menu outside the scrolling table and light-dismisses it", async () => {
    const { host } = renderManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([source()])),
      }),
    );

    await waitFor(() => registryMenuTrigger(host) !== null);
    const trigger = registryMenuTrigger(host);
    const scroll = trigger?.closest(".registry-inventory__scroll");
    expect(scroll).not.toBeNull();
    trigger?.dispatchEvent(new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }));
    await waitFor(() => document.body.querySelector('[role="menu"]') !== null);

    const panel = document.body.querySelector<HTMLElement>('[role="menu"]');
    expect(panel).not.toBeNull();
    expect(scroll?.contains(panel ?? null)).toBe(false);
    expect(trigger?.getAttribute("aria-expanded")).toBe("true");

    await new Promise((resolve) => setTimeout(resolve, 0));
    document.body.dispatchEvent(new PointerEvent("pointerdown", { pointerType: "mouse", bubbles: true }));
    await waitFor(() => document.body.querySelector('[role="menu"]') === null);
    expect(trigger?.getAttribute("aria-expanded")).toBe("false");
  });

  test("renders System Settings as a compact sorted inventory instead of the onboarding form", async () => {
    const later = source({
      sourceId: "registry_source_00000000000000000000000000000002",
      displayName: "Later registry",
      priority: 20,
    });
    const earlier = source({
      sourceId: "registry_source_00000000000000000000000000000001",
      displayName: "Earlier registry",
      priority: 10,
    });
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>();
    const { host: _host } = renderSystemManager(
      operations({
        listPluginRegistries: vi
          .fn()
          .mockResolvedValue(listing([later, earlier])),
        probePluginRegistry,
      }),
    );

    await waitFor(() => document.body.querySelectorAll("tbody tr").length === 2);
    expect(document.body.querySelector(".registry-agenda")).not.toBeNull();
    expect(document.body.querySelector(".registry-manager__heading")).toBeNull();
    expect(document.body.querySelector('input[type="radio"]')).toBeNull();
    expect(document.body.querySelector("caption")?.textContent).toBe(
      "Configured registry sources",
    );
    expect(
      document.body
        .querySelector(".registry-inventory__scroll")
        ?.classList.contains("system-inventory__scroll"),
    ).toBe(true);
    expect(
      document.body
        .querySelector(".registry-inventory__table")
        ?.classList.contains("system-inventory__table"),
    ).toBe(true);
    expect(
      Array.from(document.body.querySelectorAll<HTMLTableRowElement>("tbody tr")).map(
        (row) => row.dataset.registrySourceId,
      ),
    ).toEqual([earlier.sourceId, later.sourceId]);
    expect(button(document.body, "Add registry")).not.toBeNull();
    expect(document.body.querySelector(".registry-agenda-summary")?.textContent).toBe("Registry sources:2");
    expect(document.body.querySelector(".registry-inventory__identity .registry-source-icon")).toBeNull();
    for (const registry of [earlier, later]) {
      for (const label of ["Registry details", "Edit registry", "Disable registry", "Browse catalog", "Delete registry"]) {
        const action = button(document.body, `${label}: ${registry.displayName}`);
        expect(action.textContent).toBe("");
        expect(action.querySelector("svg.br-icon")).not.toBeNull();
        expect(document.getElementById(action.getAttribute("aria-describedby")!)?.textContent).toBe(label);
        expect(action.getAttribute("data-variant")).toBe(label === "Edit registry" ? "primary" : "quiet");
      }
    }
    expect(probePluginRegistry).not.toHaveBeenCalled();
  });

  test("keeps System registry addition inert until explicit Check and pins the checked identity", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([]))
      .mockResolvedValueOnce(listing([source()]));
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const addPluginRegistry = vi
      .fn<PluginRegistryOperations["addPluginRegistry"]>()
      .mockResolvedValue({ source: source(), changed: true });
    const { host: _host } = renderSystemManager(
      operations({
        listPluginRegistries,
        probePluginRegistry,
        addPluginRegistry,
      }),
    );

    await waitFor(() => !button(document.body, "Add registry").disabled);
    button(document.body, "Add registry").click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') !== null);
    expect(probePluginRegistry).not.toHaveBeenCalled();

    button(document.body, "Check registry").click();
    await waitFor(() => probePluginRegistry.mock.calls.length === 1);
    expect(document.body.textContent).toContain("exact registry identity for browsing");
    expect(document.body.textContent).toContain("confirm the package signing root separately");
    button(document.body, "Confirm and add").click();

    await waitFor(() => addPluginRegistry.mock.calls.length === 1);
    expect(addPluginRegistry).toHaveBeenCalledWith({
      kind: "official",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
      displayName: "Official Branespace Registry",
      enabled: true,
      priority: 0,
      expectedRegistryId: "ai.branespace.registry.official",
      expectedIdentityDigest: IDENTITY,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
    expect(document.body.textContent).toContain("was added and enabled");
  });

  test("discards a checked identity when the System add dialog is dismissed", async () => {
    const probePluginRegistry = vi
      .fn<PluginRegistryOperations["probePluginRegistry"]>()
      .mockResolvedValue(probe());
    const { host: _host } = renderSystemManager(
      operations({ probePluginRegistry }),
    );

    await waitFor(() => !button(document.body, "Add registry").disabled);
    button(document.body, "Add registry").click();
    button(document.body, "Check registry").click();
    await waitFor(() => document.body.textContent?.includes("Confirm and add"));
    document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Close Add plugin registry"]',
    )?.click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);

    button(document.body, "Add registry").click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') !== null);
    expect(document.body.textContent).toContain("Check registry");
    expect(document.body.textContent).not.toContain("Confirm and add");
    expect(probePluginRegistry).toHaveBeenCalledTimes(1);
  });

  test("keeps focus inside the System registry dialog and restores its trigger", async () => {
    const { host: _host } = renderSystemManager(
      operations({
        listPluginRegistries: vi.fn().mockResolvedValue(listing([source()])),
      }),
    );

    await waitFor(() => document.body.querySelector("tbody tr") !== null);
    const trigger = button(document.body, `Registry details: ${source().displayName}`);
    trigger.focus();
    trigger.click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') !== null);
    const dialog = document.body.querySelector<HTMLElement>('[role="dialog"]');
    const closeButton = document.body.querySelector<HTMLButtonElement>(
      'button[aria-label="Close Official Branespace Registry"]',
    );
    const footerButton = button(document.body, "Close");
    await waitFor(() => document.activeElement === closeButton);

    trigger.focus();
    expect(dialog?.contains(document.activeElement)).toBe(true);
    footerButton.focus();
    expect(document.activeElement).toBe(footerButton);

    dialog?.dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
    await waitFor(() => document.activeElement === trigger);
  });

  test("updates a System registry through its exact-revision edit dialog", async () => {
    const current = source();
    const updated = source({
      displayName: "Private engineering registry",
      enabled: false,
      priority: 30,
      revision: "rev_00000000000000000000000000000002",
    });
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([current]))
      .mockResolvedValueOnce(listing([updated]));
    const updatePluginRegistry = vi
      .fn<PluginRegistryOperations["updatePluginRegistry"]>()
      .mockResolvedValue({ source: updated, changed: true });
    const { host: _host } = renderSystemManager(
      operations({ listPluginRegistries, updatePluginRegistry }),
    );

    await waitFor(() => document.body.querySelector("tbody tr") !== null);
    button(document.body, `Edit registry: ${source().displayName}`).click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') !== null);
    setInput(input(document.body, "Registry display name"), "Private engineering registry");
    const priority = input(document.body, "Priority");
    expect(priority.getAttribute("role")).toBe("spinbutton");
    setInput(priority, "0");
    expect(button(document.body, "Decrease registry priority").disabled).toBe(true);
    setInput(priority, "999");
    button(document.body, "Increase registry priority").click();
    expect(priority.value).toBe("1000");
    expect(button(document.body, "Increase registry priority").disabled).toBe(true);
    button(document.body, "Decrease registry priority").click();
    expect(priority.value).toBe("999");
    setInput(priority, "29");
    priority.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true }));
    expect(priority.value).toBe("30");
    input(document.body, "Registry enabled").click();
    button(document.body, "Save changes").click();

    await waitFor(() => updatePluginRegistry.mock.calls.length === 1);
    expect(updatePluginRegistry).toHaveBeenCalledWith({
      sourceId: current.sourceId,
      expectedRevision: current.revision,
      displayName: "Private engineering registry",
      enabled: false,
      priority: 30,
      signal: expect.any(AbortSignal),
    });
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
    expect(document.body.textContent).toContain("Private engineering registry");
  });

  test("requires explicit System delete confirmation and browses without offering acquisition", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockResolvedValueOnce(listing([]));
    const deletePluginRegistry = vi
      .fn<PluginRegistryOperations["deletePluginRegistry"]>()
      .mockResolvedValue({ source: source({ status: "deleted" }), changed: true });
    const listPluginRegistryCatalog = vi
      .fn<PluginRegistryOperations["listPluginRegistryCatalog"]>()
      .mockResolvedValue(catalog());
    const { host: _host } = renderSystemManager(
      operations({
        listPluginRegistries,
        deletePluginRegistry,
        listPluginRegistryCatalog,
      }),
    );

    await waitFor(() => document.body.querySelector("tbody tr") !== null);
    expect(listPluginRegistryCatalog).not.toHaveBeenCalled();
    button(document.body, `Browse catalog: ${source().displayName}`).click();
    await waitFor(() => document.body.textContent?.includes("Example memory"));
    expect(listPluginRegistryCatalog).toHaveBeenCalledTimes(1);
    const catalogCard = button(document.body, "Open details for Example memory");
    catalogCard.focus(); catalogCard.click();
    await waitFor(() => document.body.querySelector('.plugin-detail-dialog') !== null);
    expect(document.body.querySelector('.plugin-detail-dialog')?.textContent).toContain(source().acquisitionUnavailableReason);
    button(document.body, "Close plugin details").click();
    await waitFor(() => document.body.querySelector('.plugin-detail-dialog') === null);
    await waitFor(() => document.activeElement === catalogCard);
    expect(
      Array.from(document.body.querySelectorAll("button")).some((item) =>
        /install|acquire/i.test(item.textContent ?? ""),
      ),
    ).toBe(false);
    button(document.body, "Close").click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);

    button(document.body, `Delete registry: ${source().displayName}`).click();
    await waitFor(() => document.body.querySelector('[role="dialog"]') !== null);
    expect(deletePluginRegistry).not.toHaveBeenCalled();
    button(document.body, "Delete registry").click();
    await waitFor(() => deletePluginRegistry.mock.calls.length === 1);
    expect(deletePluginRegistry).toHaveBeenCalledWith({
      sourceId: source().sourceId,
      expectedRevision: source().revision,
      signal: expect.any(AbortSignal),
    });
  });

  test("surfaces an uncertain delete after reconciliation removes its source", async () => {
    const listPluginRegistries = vi
      .fn<PluginRegistryOperations["listPluginRegistries"]>()
      .mockResolvedValueOnce(listing([source()]))
      .mockResolvedValueOnce(listing([]));
    const deletePluginRegistry = vi
      .fn<PluginRegistryOperations["deletePluginRegistry"]>()
      .mockRejectedValue(new Error("transport interrupted"));
    const { host: _host } = renderSystemManager(
      operations({ listPluginRegistries, deletePluginRegistry }),
    );

    await waitFor(() => document.body.querySelector("tbody tr") !== null);
    button(document.body, `Delete registry: ${source().displayName}`).click();
    button(document.body, "Delete registry").click();

    await waitFor(() => document.body.querySelector('[role="dialog"]') === null);
    expect(document.body.textContent).toContain("The outcome may be unknown");
    expect(document.body.textContent).toContain("command was not retried");
  });
});

function renderManager(
  registryOperations: PluginRegistryOperations,
  onEnabledStateChange?: (ready: boolean) => void,
  context: "onboarding" | "system" = "onboarding",
) {
  const host = document.createElement("div");
  document.body.append(host);
  const disposeSolid = render(
    () => (
      <RegistryManager
        operations={registryOperations}
        context={context}
        onEnabledStateChange={onEnabledStateChange}
      />
    ),
    host,
  );
  activeDisposers.push(() => {
    disposeSolid();
    host.remove();
  });
  return { host };
}

function renderSystemManager(registryOperations: PluginRegistryOperations) {
  return renderManager(registryOperations, undefined, "system");
}

function operations(
  overrides: Partial<PluginRegistryOperations>,
): PluginRegistryOperations {
  const unexpected = vi.fn(() => Promise.reject(new Error("unexpected operation")));
  return {
    listPluginRegistries:
      overrides.listPluginRegistries ?? vi.fn().mockResolvedValue(listing([])),
    inspectPluginRegistry: overrides.inspectPluginRegistry ?? unexpected,
    probePluginRegistry: overrides.probePluginRegistry ?? unexpected,
    addPluginRegistry: overrides.addPluginRegistry ?? unexpected,
    updatePluginRegistry: overrides.updatePluginRegistry ?? unexpected,
    deletePluginRegistry: overrides.deletePluginRegistry ?? unexpected,
    listPluginRegistryCatalog:
      overrides.listPluginRegistryCatalog ?? unexpected,
  };
}

function listing(sources: readonly PluginRegistrySource[]): PluginRegistryList {
  return {
    recommended: {
      kind: "official",
      displayName: "Official Branespace Registry",
      baseUrl: "https://registry.branespace.ai",
      allowInsecureHttp: false,
    },
    acquisitionAvailable: false,
    acquisitionUnavailableReason: "Browsing only; acquisition is unavailable.",
    sources,
  };
}

function source(
  overrides: Partial<PluginRegistrySource> = {},
): PluginRegistrySource {
  return {
    sourceId: "registry_source_00000000000000000000000000000001",
    kind: "official",
    registryId: "ai.branespace.registry.official",
    displayName: "Official Branespace Registry",
    baseUrl: "https://registry.branespace.ai",
    apiBaseUrl: "https://registry.branespace.ai/api/registry/v1",
    protocolVersion: "1.0",
    anonymousAccess: true,
    enabled: true,
    priority: 0,
    allowInsecureHttp: false,
    identityDigest: IDENTITY,
    revision: "rev_00000000000000000000000000000001",
    status: "active",
    createdAt: "2026-08-20T00:00:00.000Z",
    updatedAt: "2026-08-20T00:00:00.000Z",
    deletedAt: null,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason:
      "Browsing only: plugin acquisition and installation are not available yet.",
    trustedKeys: [
      {
        keyId: "official-2026",
        algorithm: "ed25519",
        fingerprint: FINGERPRINT,
        status: "active",
      },
    ],
    ...overrides,
  };
}

function probe(): PluginRegistryProbe {
  const current = source();
  return {
    registryId: current.registryId,
    registryName: current.displayName,
    baseUrl: current.baseUrl,
    apiBaseUrl: current.apiBaseUrl,
    protocolVersion: current.protocolVersion,
    anonymousAccess: current.anonymousAccess,
    identityDigest: current.identityDigest,
    acquisitionReady: false,
    acquisitionAvailable: false,
    acquisitionUnavailableReason:
      "Browsing only: plugin acquisition and installation are not available yet.",
    trustedKeys: current.trustedKeys,
  };
}

function catalog(): PluginRegistryCatalogPage {
  return {
    sourceId: source().sourceId,
    registryId: source().registryId,
    page: 1,
    pageSize: 24,
    total: 1,
    totalPages: 1,
    acquisitionAvailable: false,
    items: [
      {
        pluginId: "ai.branespace.memory.example",
        displayName: "Example memory",
        summary: "A bounded catalog fixture.",
        currentVersion: "1.0.0",
        releaseChannel: "stable",
        publisherId: "ai.branespace",
        publisherName: "Branespace",
        publisherVerification: "official",
        trustMode: "sandbox-only",
        verification: "verified",
        categories: ["memory"],
      },
    ],
  };
}

function button(root: ParentNode, label: string): HTMLButtonElement {
  const found = Array.from(root.querySelectorAll("button")).find(
    (item) => item.textContent?.trim() === label || item.getAttribute("aria-label") === label,
  );
  if (found === undefined) throw new Error(`Button not found: ${label}`);
  return found;
}

function registryMenuTrigger(root: ParentNode): HTMLButtonElement | null {
  return root.querySelector<HTMLButtonElement>(
    'button[aria-label^="Actions and details for"]',
  );
}

async function openRegistryMenu(root: ParentNode): Promise<void> {
  const trigger = registryMenuTrigger(root);
  if (trigger === null) throw new Error("Registry menu trigger was not found.");
  trigger.dispatchEvent(new PointerEvent("pointerdown", { button: 0, pointerType: "mouse", bubbles: true }));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

function selectMenuItem(label: string): void {
  const found = Array.from(document.body.querySelectorAll<HTMLElement>('[role="menuitem"]'))
    .find((item) => item.textContent?.trim() === label);
  if (found === undefined) throw new Error(`Menu item not found: ${label}`);
  found.focus();
  found.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
}

function input(root: ParentNode, label: string): HTMLInputElement {
  const found = root.querySelector<HTMLInputElement>(`input[aria-label="${label}"]`)
    ?? Array.from(root.querySelectorAll<HTMLInputElement>("input")).find((field) =>
      Array.from(field.labels ?? []).some((element) => element.textContent?.trim() === label));
  if (found == null) throw new Error(`Input not found: ${label}`);
  return found;
}

function setInput(element: HTMLInputElement | null, value: string): void {
  if (element === null) throw new Error("Input was not found.");
  element.value = value;
  element.dispatchEvent(new Event("input", { bubbles: true }));
}

async function waitFor(assertion: () => boolean | undefined): Promise<void> {
  for (let attempt = 0; attempt < 40; attempt += 1) {
    if (assertion()) return;
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  throw new Error("Timed out waiting for registry interaction state.");
}
